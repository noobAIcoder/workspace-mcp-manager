"""Offline maintenance backend, dispatched by the distribution installer.

No acquisition or terminal interaction lives here. Distribution mutations share
install.sh's account lock; previews are read-only and checked again under lock.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import errno
import fcntl
import time
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import stat
import subprocess
import sys
import uuid

COMMANDS = ('workspace-mcp-manager', 'workspace-mcp-manager-tui', 'workspace-mcp-reboot', 'workspace-mcp-manager-upgrade')
SETUP = 'workspace-mcp-manager-setup'
RUNTIME_LINKS = {name: '../lib/workspace-mcp-manager/current/bin/' + name
                 for name in ('coding-tools-mcp', 'tunnel-client')}
RELEASE = re.compile(r'dist-[0-9a-f]{40}\Z')


class MaintenanceError(RuntimeError):
    pass


def _busy_executable(root):
    """Check a verified retirement candidate when Linux hides an exe link."""
    def fail(exc):
        raise exc

    try:
        if root.resolve(strict=True) != root or not root.is_dir():
            raise MaintenanceError('unsafe runtime candidate')
        # A running Linux executable refuses a write-open with ETXTBSY.
        # Never create, truncate, write, change permissions or follow links.
        flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        for _, _, files, directory in os.fwalk(root, onerror=fail):
            for name in files:
                mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
                if not stat.S_ISREG(mode) or not mode & 0o111:
                    continue
                try:
                    fd = os.open(name, flags, dir_fd=directory)
                except OSError as exc:
                    if exc.errno == errno.ETXTBSY:
                        return True
                    raise
                os.close(fd)
    except OSError as exc:
        code = errno.errorcode.get(exc.errno, 'OS error')
        raise MaintenanceError(f'cannot verify executable use in {root.name} ({code})') from exc
    return False


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise MaintenanceError(f'duplicate JSON key: {key}')
            result[key] = value
        return result
    if path.is_symlink() or not path.is_file():
        raise MaintenanceError(f'not a regular file: {path}')
    try:
        value = json.loads(path.read_text(), object_pairs_hook=unique)
        if not isinstance(value, dict):
            raise MaintenanceError(f'JSON object required: {path.name}')
        return value
    except (ValueError, OSError) as exc:
        raise MaintenanceError(f'cannot read {path.name}: {exc}') from exc


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8') as stream:
            os.chmod(temporary, 0o600)
            json.dump(value, stream, sort_keys=True, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_dir(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def inventory(root):
    """Include directories and symlinks without following any link."""
    if root.is_symlink() or not root.is_dir():
        raise MaintenanceError(f'not an owned directory: {root}')
    result = {}
    for base, directories, files in os.walk(root, followlinks=False):
        for name in sorted(directories + files):
            path = Path(base) / name
            relative = path.relative_to(root).as_posix()
            mode = path.lstat().st_mode
            item = {'mode': f'{stat.S_IMODE(mode):04o}'}
            if stat.S_ISLNK(mode):
                item.update(type='symlink', target=os.readlink(path))
            elif stat.S_ISREG(mode):
                item.update(type='file', sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            elif stat.S_ISDIR(mode):
                item.update(type='directory')
            else:
                raise MaintenanceError(f'unsupported content: {path}')
            result[relative] = item
    return result


def validate_release(path):
    data = read_json(path / 'install.json')
    required = {'schema_version', 'product_version', 'repository', 'release_ref', 'release_commit', 'distribution_id', 'manager_source_digest', 'locked_inputs', 'components', 'manifest_scope', 'content_manifest'}
    schema = data.get('schema_version')
    if schema == 3:
        fields_valid = set(data) == required
    elif schema == 4:
        fields_valid = set(data) == required | {'distribution_profile'}
        fields_valid = fields_valid and data.get('distribution_profile') == 'manager-only'
        fields_valid = fields_valid and isinstance(data.get('components'), dict) and set(data['components']) == {'python', 'uv'}
        fields_valid = fields_valid and isinstance(data.get('locked_inputs'), dict) and set(data['locked_inputs']) == {'install_versions_sha256', 'requirements_tui_sha256'}
    else:
        fields_valid = False
    if not fields_valid or not RELEASE.fullmatch(path.name):
        raise MaintenanceError(f'unsupported release: {path.name}; migrate historical installations before maintenance')
    if schema == 4:
        if not (path / 'runtimes/python/bin/python3').is_file() or not (path / 'tools/uv/uv').is_file():
            raise MaintenanceError('manager-only release is missing internal runtime')
        if any(
            isinstance(item, dict) and str(item.get('path', '')).startswith(('runtimes/coding-tools-mcp/', 'runtimes/tunnel-client/'))
            for item in data.get('content_manifest', [])
        ):
            raise MaintenanceError('manager-only release incorrectly bundles external runtimes')
    if data['distribution_id'] != path.name or path.name != 'dist-' + data['release_commit']:
        raise MaintenanceError('release identity mismatch')
    if data['manifest_scope'] != 'all-immutable-files-except-install.json; install.json-sha256-is-anchored-by-receipt':
        raise MaintenanceError('unsupported manifest scope')
    if not isinstance(data['content_manifest'], list) or any(not isinstance(item, dict) for item in data['content_manifest']):
        raise MaintenanceError('invalid release manifest')
    if not isinstance(data['components'], dict) or any(not isinstance(item, dict) or not isinstance(item.get('version'), str) for item in data['components'].values()):
        raise MaintenanceError('invalid release components')
    actual = inventory(path)
    actual = {key: {'path': key, **value} for key, value in actual.items() if value['type'] != 'directory' and key != 'install.json'}
    expected = {}
    for item in data['content_manifest']:
        name = item.get('path')
        if not isinstance(name, str) or not name or PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts or name in expected:
            raise MaintenanceError('unsafe/duplicate manifest entry')
        expected[name] = item
    if actual != expected:
        raise MaintenanceError(f'immutable release content changed: {path.name}')
    return data


class Maintenance:
    def __init__(self, home, prefix, *, lock_held=False):
        self.home = Path(home).absolute()
        self.prefix = Path(prefix).absolute()
        self.root = self.prefix / 'lib/workspace-mcp-manager'
        self.state = self.home / '.local/state/workspace-mcp-manager'
        self.config = self.home / '.config/workspace-mcp-manager'
        self.registry = self.config / 'instances'
        self.journal = self.state / 'maintenance-transaction.json'
        self.lock_held = lock_held
        self.waiting_upgrader = None
        if self.state.is_symlink() or self.config.is_symlink() or (self.prefix / 'bin').is_symlink():
            raise MaintenanceError('symlinked manager state/configuration root')

    @contextmanager
    def locked(self):
        if self.lock_held:
            yield
            return
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        if (self.state / 'distribution.lock').is_symlink():
            raise MaintenanceError('symlinked distribution lock')
        with (self.state / 'distribution.lock').open('a') as stream:
            deadline = time.monotonic() + 5
            while True:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise MaintenanceError('another distribution mutation holds the account-level lock')
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def declarations(self):
        if self.registry.is_symlink():
            raise MaintenanceError('registry is a symlink')
        result = {}
        if self.registry.exists():
            for path in sorted(self.registry.glob('*.json')):
                data = read_json(path)
                if data.get('instance_id') != path.stem:
                    raise MaintenanceError('declaration identity mismatch')
                result[path.stem] = data
        return result

    def entrypoints(self, *, predecessor=False):
        result = {}
        for name in (*COMMANDS, SETUP):
            path = self.prefix / 'bin' / name
            if predecessor and name == COMMANDS[3]:
                if path.exists() or path.is_symlink():
                    raise MaintenanceError(f'unexpected predecessor entry point: {name}')
                continue
            if not path.exists() and not path.is_symlink():
                if name != SETUP and self.root.exists():
                    raise MaintenanceError(f'missing entry point: {name}')
                continue
            if name == 'workspace-mcp-reboot' and not self.root.exists() and path.is_symlink():
                toolkit = self.prefix / 'lib/workspace-mcp'
                version = toolkit / 'VERSION'
                helper = toolkit / name
                if not toolkit.is_symlink() and version.is_file() and not version.is_symlink() and version.read_text().strip() == '0.3.2' and helper.is_file() and not helper.is_symlink() and path.resolve() == helper:
                    continue
            if not path.is_symlink():
                raise MaintenanceError(f'foreign entry point: {path}')
            target = os.readlink(path)
            expected = '../lib/workspace-mcp-manager/current/bin/' + name
            if name == SETUP:
                if not re.fullmatch(r'\.\./lib/workspace-mcp-manager/releases/dist-[0-9a-f]{40}/bin/workspace-mcp-manager-setup', target):
                    raise MaintenanceError('foreign setup entry point')
                if not self.journal.exists() and not path.resolve().is_file():
                    raise MaintenanceError('setup entry point is incomplete')
            elif target != expected:
                raise MaintenanceError(f'foreign entry point: {name}')
            result[name] = target
        # Historical installations do not own independent commands.
        for name, target in RUNTIME_LINKS.items():
            path = self.prefix / 'bin' / name
            if path.is_symlink() and os.readlink(path) == target and self.root.is_dir():
                result[name] = target
        return result

    def status(self):
        declarations = self.declarations()
        current = self.root / 'current'
        predecessor = current.is_symlink() and re.fullmatch(r'releases/[0-9a-f]{64}', os.readlink(current)) is not None
        entries = self.entrypoints(predecessor=predecessor)
        pending = any(path.exists() or path.is_symlink() for path in [self.journal, self.state / 'distribution-transaction.json']) or bool(list((self.state / 'imports').glob('*.json')))
        base = {'ok': True, 'ownership': 'absent', 'current': None, 'releases': [], 'retained_legacy': [],
                'instances': declarations, 'recovery_required': pending, 'entrypoints': entries}
        upgrade = self.state / 'instance-upgrade.json'
        if upgrade.exists() or upgrade.is_symlink():
            helper = Path(__file__).with_name('upgrade_state.py')
            if not helper.is_file() or helper.is_symlink():
                raise MaintenanceError('instance upgrade inspector is unavailable')
            spec = importlib.util.spec_from_file_location('workspace_upgrade_state', helper)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            try:
                state = module.read_upgrade(upgrade)
            except ValueError as exc:
                raise MaintenanceError(str(exc)) from exc
            if state['prefix'] != str(self.prefix):
                raise MaintenanceError('instance upgrade belongs to a different prefix')
            base.update(recovery_required=True, instance_upgrade={
                'target_release': state['target_release'], 'target_root': state['target_root'],
                'completed': [r['instance_id'] for r in state['entries'] if r['phase'] == 'completed'],
                'failed': state['failed'], 'remaining': [r['instance_id'] for r in state['entries'] if r['phase'] != 'completed']})
        if not self.root.exists() and not self.root.is_symlink():
            if entries and not self.journal.exists():
                raise MaintenanceError('entry points exist without an owned distribution')
            return base
        if self.root.is_symlink() or set(p.name for p in self.root.iterdir()) != {'current', 'releases'}:
            raise MaintenanceError('foreign or ambiguous installation contents')
        if not current.is_symlink() or not re.fullmatch(r'releases/(?:dist-[0-9a-f]{40}|[0-9a-f]{64})', os.readlink(current)):
            raise MaintenanceError('invalid current release')
        releases = self.root / 'releases'
        if releases.is_symlink() or not releases.is_dir():
            raise MaintenanceError('invalid releases directory')
        items = []
        legacy = []
        for path in sorted(releases.iterdir()):
            if re.fullmatch('[0-9a-f]{64}', path.name):
                # Historical migration retains these without a content manifest.
                # Preserve their complete bytes in the uninstall backup.
                data = read_json(path / 'install.json')
                required = ['src/workspace_mcp_manager', 'tui-runtime/site-packages/textual']
                if path.is_symlink() or data.get('schema_version') != 2 or not all((path / name).is_dir() and not (path / name).is_symlink() for name in required):
                    raise MaintenanceError('unrecognized historical release')
                for name in COMMANDS[:3]:
                    if not (path / 'bin' / name).is_file():
                        raise MaintenanceError('incomplete historical release')
                if not (path / 'requirements-tui.lock').is_file():
                    raise MaintenanceError('incomplete historical dependency lock')
                if predecessor and path.name == current.readlink().name:
                    if (path / 'requirements-tui.lock').is_symlink() or not all(os.access(path / 'bin' / name, os.X_OK) for name in COMMANDS[:3]):
                        raise MaintenanceError('incomplete predecessor release')
                inventory(path)
                legacy.append(path.name)
                continue
            data = validate_release(path)
            items.append({'id': path.name, 'version': data['product_version'],
                          'components': {key: value['version'] for key, value in data['components'].items()}})
        if predecessor:
            if current.readlink().name not in legacy:
                raise MaintenanceError('current predecessor release is missing')
            base.update(ownership='recognized_existing', current=current.readlink().name, retained_legacy=legacy)
            return base
        if not any(item['id'] == current.readlink().name for item in items):
            raise MaintenanceError('current release is missing')
        base.update(ownership='standalone_distribution', current=current.readlink().name, releases=items, retained_legacy=legacy)
        return base

    def manager_paths(self):
        source = Path(__file__).resolve().parents[1]
        if not (source / 'workspace_mcp_manager').is_dir():
            source = source / 'manager/src'
        if not (source / 'workspace_mcp_manager').is_dir():
            source = self.root / 'current/manager/src'
        sys.path.insert(0, str(source))
        from workspace_mcp_manager.paths import ManagerPaths
        return ManagerPaths(self.home, self.config, self.registry, self.state,
                            self.home / '.config/systemd/user', self.config / 'tunnel-profiles',
                            self.prefix / 'bin/workspace-mcp-manager')

    def removal_preview(self):
        from dataclasses import replace
        paths = self.manager_paths()
        from workspace_mcp_manager.domain import DeploymentTarget, RuntimeTarget, LifecycleIntent
        from workspace_mcp_manager.registry import InstanceRegistry
        from workspace_mcp_manager.planning import ReconciliationPlanner
        registry = InstanceRegistry(self.registry)
        result = []
        for desired in registry.list():
            absent = replace(desired, lifecycle=LifecycleIntent(DeploymentTarget.ABSENT, RuntimeTarget.STOPPED))
            plan = ReconciliationPlanner(paths, registry).plan(absent)
            if not plan.valid:
                raise MaintenanceError(f'deployment removal has conflicts: {desired.instance_id.value}')
            result.append({'instance_id': desired.instance_id.value,
                           'operations': [{'operation': item.operation.value, 'target': item.target}
                                          for item in plan.operations if item.operation.value != 'NOOP']})
        return result

    @contextmanager
    def quiescent_instances(self, names):
        # Wait out previously started applies/writes, then keep them excluded
        # across the final inspection and quarantine commit.
        with ExitStack() as stack:
            gate_directory = self.registry / '.locks'
            gate_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            gate = stack.enter_context((gate_directory / '.registry.lock').open('a'))
            deadline = time.monotonic() + 5
            while True:
                try:
                    fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise MaintenanceError('a registry write is still in progress')
                    time.sleep(0.05)
            for name in sorted(names):
                if not re.fullmatch(r'[a-zA-Z0-9_-]+', name):
                    raise MaintenanceError('unsafe instance lock name')
                for directory in (self.state / 'locks', self.registry / '.locks'):
                    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                    stream = stack.enter_context((directory / (name + '.lock')).open('a'))
                    deadline = time.monotonic() + 5
                    while True:
                        try:
                            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            break
                        except BlockingIOError:
                            if time.monotonic() >= deadline:
                                raise MaintenanceError('an instance operation is still in progress')
                            time.sleep(0.05)
            yield

    def remaining_units(self):
        result = []
        directory = self.home / '.config/systemd/user'
        needles = (str(self.root), str(self.prefix / 'bin/workspace-mcp-manager'), str(self.prefix / 'bin/workspace-mcp-reboot'))
        if directory.exists():
            for path in sorted(directory.rglob('*')):
                if path.suffix not in {'.service', '.timer'} or not path.is_file():
                    continue
                text = path.read_text(errors='replace')
                if any(needle in text for needle in needles):
                    result.append(str(path))
        listing = subprocess.run(['systemctl', '--user', 'list-units', '--all', '--type=service', '--no-legend', '--plain'], text=True, capture_output=True, timeout=20)
        if listing.returncode:
            raise MaintenanceError('cannot inspect user services; user systemd must be available')
        names = [line.split()[0] for line in listing.stdout.splitlines() if line.split()]
        if names:
            shown = subprocess.run(['systemctl', '--user', 'show', '--property=Id,ExecStart', '--', *names], text=True, capture_output=True, timeout=20)
            if shown.returncode:
                raise MaintenanceError('cannot inspect loaded user service commands')
            for block in shown.stdout.split('\n\n'):
                if any(needle in block for needle in needles):
                    result.append(next((line[3:] for line in block.splitlines() if line.startswith('Id=')), 'loaded service'))
        return sorted(set(result))

    def _bundled_references(self, status):
        """Collect exact text references to retained release roots, without secrets."""
        roots = [str(self.root / 'releases' / item['id']) for item in status['releases']
                 if item['id'] != status['current']]
        return self.runtime_references(status['instances'], roots)

    def runtime_references(self, instances, roots, *, require_complete=False):
        sources = {}
        for instance_id, declaration in instances.items():
            sources['instance:' + instance_id] = json.dumps(declaration, sort_keys=True)

        setup = self.prefix / 'bin/workspace-mcp-manager-setup'
        if setup.is_symlink():
            sources['setup launcher'] = os.readlink(setup)

        units = self.home / '.config/systemd/user'
        if units.is_dir():
            for path in sorted(units.rglob('*')):
                if path.suffix not in {'.service', '.timer', '.socket'} and not (
                        path.suffix == '.conf' and path.parent.name.endswith('.d')):
                    continue
                if path.is_symlink():
                    sources['unit-link:' + str(path.relative_to(units))] = str(path.resolve())
                    if path.exists() and path.is_file():
                        sources['unit-target:' + str(path.relative_to(units))] = path.read_text(errors='replace')
                elif path.is_file():
                    sources['unit:' + str(path.relative_to(units))] = path.read_text(encoding='utf-8', errors='replace')

        # A unit may remain loaded after its on-disk file has been deleted.
        listing = subprocess.run(
            ['systemctl', '--user', 'list-units', '--all', '--type=service',
             '--no-legend', '--plain'],
            text=True, capture_output=True, timeout=20,
        )
        if listing.returncode:
            raise MaintenanceError('cannot inspect loaded services before removing bundled components')
        names = [line.split()[0] for line in listing.stdout.splitlines() if line.split()]
        if names:
            shown = subprocess.run(
                ['systemctl', '--user', 'show', '--property=Id,ExecStart',
                 '--', *names],
                text=True, capture_output=True, timeout=20,
            )
            if shown.returncode:
                raise MaintenanceError('cannot inspect running services before removing bundled components')
            sources['loaded services'] = shown.stdout

        # Also protect a historical release used by a direct (non-systemd)
        # process. Only record matching paths, never full process arguments.
        proc = Path('/proc')
        if require_complete and not proc.is_dir():
            raise MaintenanceError('process inspection unavailable')
        hidden_exe = False
        if proc.is_dir():
            for process in proc.iterdir():
                if not process.name.isdigit():
                    continue
                field = 'owner'
                try:
                    if process.stat().st_uid != os.getuid():
                        continue
                    field = 'cmdline'
                    argv = (process / field).read_bytes().decode('utf-8', errors='replace')
                    if self.waiting_upgrader and int(process.name) == self.waiting_upgrader[0]:
                        args = argv.split('\0')
                        if len(args) > 1 and args[1] == self.waiting_upgrader[1]:
                            del args[1]  # Retain every other argument and the executable.
                            argv = '\0'.join(args)
                    if require_complete:
                        field = 'exe'
                        try:
                            argv += '\0' + os.readlink(process / field)
                        except PermissionError:
                            # A protected process can still have a readable cmdline.
                            # Check actual candidate binaries once after the scan.
                            hidden_exe = True
                        except (FileNotFoundError, ProcessLookupError):
                            pass  # Keep any reference already observed in cmdline.
                except (FileNotFoundError, ProcessLookupError):
                    continue
                except OSError as exc:
                    if require_complete:
                        code = errno.errorcode.get(exc.errno, 'OS error')
                        raise MaintenanceError(f'cannot inspect process {process.name} {field} ({code})') from exc
                    continue
                matches = [root for root in roots if root in argv]
                if matches:
                    sources['process:' + process.name] = ','.join(matches)
        if hidden_exe:
            for root in roots:
                if any(root in value for value in sources.values()):
                    continue
                if _busy_executable(Path(root)):
                    sources['running executable:' + Path(root).name] = root
        return sources

    def installation_review(self, target):
        """Bind the work that survives the selector change to the single review."""
        if not RELEASE.fullmatch(target):
            raise MaintenanceError('invalid installation target')
        status = self.status()
        if status['recovery_required']:
            raise MaintenanceError('recover pending work first')
        for name, expected in RUNTIME_LINKS.items():
            link = self.prefix / 'bin' / name
            if os.path.lexists(link) and status['entrypoints'].get(name) != expected:
                raise MaintenanceError('independent command blocks installation: ' + str(link))
        paths = self.manager_paths()
        from workspace_mcp_manager import managed_mcp
        from workspace_mcp_manager.domain import DesiredInstance
        from workspace_mcp_manager.paths import current_account_home
        release = self.root / 'releases' / target
        changed, restart = [], []
        for iid, raw in status['instances'].items():
            desired = DesiredInstance.from_dict(raw)
            if self.lock_held and desired.lifecycle.to_dict()['deployment'] == 'present' and paths.account_home != current_account_home():
                raise MaintenanceError('cannot manage services for a different account home')
            if (desired.mcp.binary != str(release / 'runtimes/coding-tools-mcp/bin/coding-tools-mcp')
                    or desired.tunnel.binary != str(release / 'runtimes/tunnel-client/tunnel-client')):
                changed.append(iid)
                if desired.lifecycle.to_dict() == {'deployment': 'present', 'runtime': 'running'}:
                    restart.append(iid)
        candidates = [item['id'] for item in status['releases'] if item['id'] != target]
        manifests = {name: digest(read_json(release.parent / name / 'install.json')) for name in candidates}
        historical = {name: inventory(release.parent / name) for name in status['retained_legacy']}
        store = managed_mcp.root(self.home)
        if os.path.lexists(store) and store.resolve() != store:
            raise MaintenanceError('unsafe legacy MCP store')
        builds = self.managed_builds(store)
        cleanup = digest([manifests, historical, inventory(store) if store.exists() else None])
        return {'target': target, 'migrate': changed, 'restart': restart, 'candidates': candidates,
                'archive': list(historical), 'managed_mcp': builds, 'cleanup': cleanup,
                'fingerprint': digest([target, status['instances'], cleanup])}

    def instance_upgrader(self):
        paths = self.manager_paths()
        from workspace_mcp_manager.instance_upgrade import InstanceUpgradeService
        from workspace_mcp_manager.registry import InstanceRegistry
        return InstanceUpgradeService(paths, InstanceRegistry(self.registry), lock_held=self.lock_held)

    def legacy_launchers(self, candidates):
        """Identify only installer ancestors executing an inventoried Bash frontend."""
        if not candidates:
            return []
        scripts = {self.root / 'releases' / name / 'distribution' / script
                   for name in candidates for script in ('setup.sh', 'upgrade.sh')}
        menus = []
        pid = os.getppid()
        while pid > 1:
            process = Path('/proc') / str(pid)
            try:
                if process.stat().st_uid != os.getuid():
                    break
                args = (process / 'cmdline').read_bytes().split(b'\0')
                script = Path(os.fsdecode(args[1])) if len(args) > 1 else None
                if script in scripts and (process / 'exe').samefile('/bin/bash') and (
                        process / 'fd/255').samefile(script):
                    if script.name == 'setup.sh':
                        menus.append(pid)
                    elif script.read_bytes().rstrip().endswith(b'bash "$CHECKOUT/scripts/install.sh" "${args[@]}"'):
                        # The old upgrader has already read its last command.
                        # It only removes its temporary checkout on return.
                        self.waiting_upgrader = (pid, str(script))
                pid = int((process / 'stat').read_text().rsplit(')', 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                break  # Unproven callers stay protected by the reference scan.
        return menus

    def wait_for_legacy_setup(self, menus, target, review, result):
        """Old menus still need their Python to display the migration result."""
        import select
        snapshot = self.installation_review(target)
        if snapshot['migrate'] or snapshot['cleanup'] != review['cleanup']:
            raise MaintenanceError('installation changed before Setup handoff')
        # The outermost menu waits for its children. The subsequent
        # reference scan also protects any independently open menu.
        handle = os.pidfd_open(menus[-1])
        print('Migration complete. Exit the previous Setup menu to finish cleanup automatically.',
              file=sys.stderr, flush=True)
        if os.fork():
            # This is a phase result. Only the target worker reports final verification.
            return dict(result, ok=True, action='instance-upgrade', stage='awaiting-setup-exit',
                        cleanup_pending=True)
        os.dup2(2, 1)  # Release the old menu's command substitution.
        os.close(9)  # The parent releases the installer lock before returning.
        self.lock_held = False
        ready, _, _ = select.select([handle], [], [], 300)
        os.close(handle)
        if not ready:
            raise MaintenanceError('previous Setup still open. Close it and retry Install or upgrade')
        with self.locked():
            self.lock_held = True
            final = self.finish_installation(target, result['action'], snapshot['fingerprint'])
            final['completed'] = result['completed']
            return final

    def finish_installation(self, target, action, expected):
        """Called by install.sh under its account lock, using the activated Python."""
        release = self.root / 'releases' / target
        result = {'ok': False, 'action': action, 'distribution_id': target, 'stage': 'migration',
                  'completed': [], 'removed': [], 'archived': [], 'receipt': str(self.state / 'distribution.json')}
        try:
            if release != Path(__file__).resolve().parents[1] or (self.root / 'current').resolve() != release:
                raise MaintenanceError('activated release changed during handoff')
            manifest = read_json(release / 'install.json')
            result.update(release_commit=manifest['release_commit'], product_version=manifest['product_version'])
            review = self.installation_review(target)
            if review['fingerprint'] != expected:
                raise MaintenanceError('installation state changed during activation')
            if review['migrate']:
                worker = self.instance_upgrader()
                preview = worker.preview()
                if [row['instance_id'] for row in preview['instances']] != review['migrate']:
                    raise MaintenanceError('instance selection changed during activation')
                migrated = worker.apply(preview, preview['fingerprint'])
                result.update({k: v for k, v in migrated.items() if k not in ('ok', 'action')})
                if not migrated['ok']:
                    return result
            result['stage'] = 'cleanup'
            menus = self.legacy_launchers(review['candidates'])
            if menus:
                return self.wait_for_legacy_setup(menus, target, review, result)
            prune = self.preview_prune()
            if prune['active'] != target:
                raise MaintenanceError('installation changed before cleanup')
            if prune['candidates'] or prune['managed_mcp'] or prune['retained_legacy']:
                if self.installation_review(target)['cleanup'] != review['cleanup']:
                    raise MaintenanceError('retirement candidates changed after review')
                retired = self.apply_prune(prune, 'PRUNE')
                result.update(removed=retired['removed'], archived=retired['archived'])
                result['stage'] = 'verification'
                prune = self.preview_prune()
            if (prune['active'] != target or prune['candidates'] or prune['managed_mcp']
                    or prune['retained_legacy'] or any(not (self.prefix / 'bin' / name).is_symlink()
                    or os.readlink(self.prefix / 'bin' / name) != link for name, link in RUNTIME_LINKS.items())):
                raise MaintenanceError('incomplete final installation')
            if action == 'noop' and (result['completed'] or result['removed'] or result['archived']):
                result['action'] = 'reconcile'
            result.update(ok=True, stage='verified', instances=prune['instances'])
        except Exception as exc:
            result.update(error=str(exc), recovery_required=os.path.lexists(self.journal)
                          or os.path.lexists(self.state / 'instance-upgrade.json'))
        return result

    def managed_builds(self, store):
        from workspace_mcp_manager import managed_mcp
        from workspace_mcp_manager.errors import ManagerError
        builds = []
        if os.path.lexists(store):
            if store.resolve() != store or not store.is_dir():
                raise MaintenanceError('unsafe legacy MCP store')
            try:
                managed_mcp.managed_binary(self.home)
                for folder in sorted(store.iterdir()):
                    if folder.name == 'default.json':
                        continue
                    managed_mcp._verify_files(folder, managed_mcp._receipt(folder))
                    if not (folder / 'pyvenv.cfg').is_file():
                        raise MaintenanceError('unverified legacy MCP environment')
                    builds.append(folder.name)
            except (ValueError, RuntimeError, OSError, ManagerError) as exc:
                raise MaintenanceError('unverified legacy MCP build: ' + str(exc)) from exc
        return builds

    def preview_prune(self):
        status = self.status()
        if status['recovery_required'] or status['ownership'] != 'standalone_distribution':
            raise MaintenanceError('finish installation and pending work before pruning')
        active = self.root / 'releases' / status['current']
        release = validate_release(active)
        receipt = read_json(self.state / 'distribution.json')
        if (not re.fullmatch('[0-9a-f]{64}', release['components'].get('coding_tools_mcp', {}).get('patch_revision', ''))
                or receipt.get('distribution_id') != active.name or receipt.get('release_path') != str(active)
                or receipt.get('install_json_sha256') != hashlib.sha256((active / 'install.json').read_bytes()).hexdigest()):
            raise MaintenanceError('pruning requires a verified active unified distribution')
        self.validate_runtime(active)
        worker = self.instance_upgrader()
        from workspace_mcp_manager import managed_mcp
        from workspace_mcp_manager.domain import DesiredInstance

        for iid, raw in status['instances'].items():
            desired = DesiredInstance.from_dict(raw)
            if (desired.mcp.binary != str(active / 'runtimes/coding-tools-mcp/bin/coding-tools-mcp')
                    or desired.tunnel.binary != str(active / 'runtimes/tunnel-client/tunnel-client')):
                raise MaintenanceError('migrate both runtimes before pruning: ' + iid)
            worker.verify(desired)

        candidates = [item['id'] for item in status['releases'] if item['id'] != active.name]
        roots = [active.parent / item for item in candidates + status['retained_legacy']]
        store = managed_mcp.root(self.home)
        builds = self.managed_builds(store)
        roots.extend(store / name for name in builds)
        refs = self.runtime_references(status['instances'], [str(p) for p in roots], require_complete=True) if roots else {}
        for name in ('coding-tools-mcp', 'tunnel-client'):
            path = self.prefix / 'bin' / name
            if path.is_symlink():
                refs['external launcher ' + name] = str(path.resolve())
        for path in roots:
            users = [label for label, value in refs.items() if str(path) in value or path.name in value]
            if users:
                raise MaintenanceError('still referenced: ' + path.name + ' by ' + ', '.join(sorted(users)))
        payload = {'ok': True, 'action': 'prune', 'active': active.name, 'candidates': candidates,
                   'managed_mcp': builds, 'instances': sorted(status['instances']),
                   'retained_legacy': status['retained_legacy']}
        payload['fingerprint'] = digest([payload, status['instances'], inventory(self.root),
                                         inventory(store) if store.exists() else None])
        return payload

    def apply_prune(self, preview, confirmation):
        if confirmation != 'PRUNE':
            raise MaintenanceError('type PRUNE to confirm removal of obsolete distributions')
        with self.locked(), self.quiescent_instances(self.declarations()):
            fresh = self.preview_prune()
            if fresh != preview:
                raise MaintenanceError('prune preview changed; inspect again')
            from workspace_mcp_manager.managed_mcp import root
            store = root(self.home)
            paths = [self.root / 'releases' / name for name in fresh['candidates']]
            paths.extend(store / name for name in fresh['managed_mcp'])
            pointer = store / 'default.json' if fresh['managed_mcp'] else None
            archived = fresh['retained_legacy']
            if archived:
                backups = self.state / 'backups'
                if backups.is_symlink():
                    raise MaintenanceError('unsafe backup directory')
                destination = backups / ('legacy-releases-' + uuid.uuid4().hex)
                destination.mkdir(parents=True, mode=0o700)
                for name in archived:
                    os.rename(self.root / 'releases' / name, destination / name)
                sync_dir(destination)
                sync_dir(backups)
                sync_dir(self.root / 'releases')
            removed = self.remove_obsolete(paths, pointer=pointer)
            return {'ok': True, 'action': 'prune', 'active': fresh['active'], 'removed': removed,
                    'archived': archived}

    def preview_bundled_uninstall(self, component):
        if component not in {'mcp', 'tunnel'}:
            raise MaintenanceError('unknown bundled component')
        status = self.status()
        if status['recovery_required']:
            raise MaintenanceError('recover pending work before uninstalling bundled components')
        if status['ownership'] != 'standalone_distribution':
            raise MaintenanceError('component cleanup requires a complete installed manager')
        active = self.root / 'releases' / status['current']
        if validate_release(active)['schema_version'] != 4:
            raise MaintenanceError('install the manager-only release using Install/update manager before removing bundled components')

        references = self._bundled_references(status)
        candidates, protected = [], {}
        for item in status['releases']:
            release_id = item['id']
            if release_id == status['current']:
                continue
            path = self.root / 'releases' / release_id
            data = validate_release(path)
            if data['schema_version'] != 3:
                continue
            runtime_dir = (
                'runtimes/coding-tools-mcp' if component == 'mcp'
                else 'runtimes/tunnel-client'
            )
            if not (path / runtime_dir).is_dir():
                continue
            # Do not remove a release referenced by any declaration or unit.
            absolute = str(path)
            references_to_release = [
                label for label, content in references.items()
                if absolute in content or (
                    label == 'setup launcher' and release_id in content
                )
            ]
            if references_to_release:
                protected[release_id] = sorted(references_to_release)
            else:
                candidates.append(release_id)

        # Nothing under the active release, external ~/.local/opt, or
        # managed instance data is included in this removal preview.
        payload = {
            'ok': True, 'action': 'uninstall-' + component,
            'component': component, 'active': status['current'],
            'candidates': candidates, 'protected': protected,
            'preserved': ['active manager and TUI', 'manually installed external runtimes',
                          'instance declarations', 'profiles and credentials',
                          'referenced historical releases'],
            'notice': 'Bundled components belong to immutable releases. Removing one old release also removes the other bundled component in that release.',
        }
        payload['fingerprint'] = digest({
            'preview': payload,
            'inventory': inventory(self.root),
            'declarations': status['instances'],
            'references': references,
        })
        return payload

    def apply_bundled_uninstall(self, preview, confirmation):
        action = preview.get('action')
        component = {'uninstall-mcp': 'mcp', 'uninstall-tunnel': 'tunnel'}.get(action)
        if component is None:
            raise MaintenanceError('invalid bundled component removal operation')
        expected = 'UNINSTALL-MCP' if component == 'mcp' else 'UNINSTALL-TUNNEL'
        if confirmation != expected:
            raise MaintenanceError('type ' + expected + ' to confirm release removal')
        with self.locked():
            fresh = self.preview_bundled_uninstall(component)
            if preview.get('fingerprint') != fresh['fingerprint']:
                raise MaintenanceError('uninstall preview changed; inspect again')
            removed = self.remove_obsolete([self.root / 'releases' / name for name in fresh['candidates']])
            return {
                'ok': True, 'action': action, 'removed': removed,
                'protected': fresh['protected'], 'active': fresh['active'],
            }

    def remove_obsolete(self, paths, *, pointer=None):
        # Validate every destination before the first rename. Never traverse a link.
        pairs = [(path, self.root.parent / ('.workspace-mcp-manager-uninstall-bundle-' + path.name))
                 for path in paths]
        for path, quarantine in pairs:
            if path.is_symlink() or not path.is_dir() or os.path.lexists(quarantine):
                raise MaintenanceError('unsafe removal or existing quarantine: ' + str(quarantine))
            if path.parent == self.root / 'releases':
                validate_release(path)
            if path.stat().st_dev != quarantine.parent.stat().st_dev:
                raise MaintenanceError('cannot quarantine across filesystems')
        if pointer is not None:
            pointer.unlink(missing_ok=True)
            sync_dir(pointer.parent)
        for path, quarantine in pairs:
            # The rename commits removal. The existing maintenance journal
            # protects the remaining inventory if deletion is interrupted.
            self.save_journal({'schema_version': 1, 'operation': 'prune', 'target': path.name,
                               'prefix': str(self.prefix), 'inventory': inventory(path)})
            os.rename(path, quarantine)
            sync_dir(path.parent)
            sync_dir(quarantine.parent)
            try:
                shutil.rmtree(quarantine)
                sync_dir(quarantine.parent)
            except OSError as exc:
                raise MaintenanceError('obsolete installation quarantined at ' + str(quarantine)) from exc
            self.clear_journal()
        return [path.name for path in paths]

    def preview(self, action, target=None):
        if list((self.state / 'imports').glob('*.json')):
            raise MaintenanceError('recover pending legacy imports before distribution maintenance')
        if action == 'prune':
            return self.preview_prune()
        if action in {'uninstall-mcp', 'uninstall-tunnel'}:
            return self.preview_bundled_uninstall(action.removeprefix('uninstall-'))
        if action not in {'rollback', 'uninstall'}:
            raise MaintenanceError('unsupported maintenance action')
        status = self.status()
        if status['recovery_required']:
            raise MaintenanceError('recover the pending transaction first')
        if status['ownership'] != 'standalone_distribution':
            raise MaintenanceError('maintenance requires a validated standalone installation')
        if action == 'rollback':
            if not target or not RELEASE.fullmatch(target) or target == status['current']:
                raise MaintenanceError('choose a different validated retained release')
            path = self.root / 'releases' / target
            validate_release(path)
            self.validate_runtime(path)
            self.validate_compatibility(path)
        snapshot = inventory(self.root)
        receipt = self.state / 'distribution.json'
        if receipt.is_symlink():
            raise MaintenanceError('foreign receipt blocks maintenance')
        receipt_sha = hashlib.sha256(receipt.read_bytes()).hexdigest() if receipt.is_file() and not receipt.is_symlink() else None
        deployment_removal = self.removal_preview() if action == 'uninstall' else []
        units = self.remaining_units() if action == 'uninstall' else []
        expected_units = {prefix + name + suffix for name in status['instances']
                          for prefix, suffix in [('coding-tools-mcp-', '.service'), ('tunnel-client-', '.service'),
                                                 ('workspace-mcp-ssh-agent-', '.service'),
                                                 ('workspace-mcp-admission-guard-', '.service'), ('workspace-mcp-admission-guard-', '.timer')]}
        if any(Path(unit).name not in expected_units for unit in units):
            raise MaintenanceError('unregistered services reference this installation; resolve them before uninstall')
        payload = {'ok': True, 'action': action, 'target': target, 'status': status,
                   'remaining_units': units, 'receipt_sha256': receipt_sha,
                   'deployment_removal': deployment_removal,
                   'recovery_command': shlex.join(['bash', str(self.state / 'setup-recovery/setup.sh'), '--interactive', '--account-home', str(self.home), '--prefix', str(self.prefix)]),
                   'preserved': ['configuration', 'declaration records', 'profiles', 'credentials', 'workspaces', 'logs']}
        payload['fingerprint'] = digest({'preview': payload, 'inventory': snapshot})
        return payload

    def validate_runtime(self, release):
        data = read_json(release / 'install.json')
        commands = {'python': [str(release / 'runtimes/python/bin/python3'), '--version'],
                    'uv': [str(release / 'tools/uv/uv'), '--version']}
        if data['schema_version'] == 3:
            commands['tunnel_client'] = [str(release / 'runtimes/tunnel-client/tunnel-client'), '--version']
        for name, argv in commands.items():
            result = subprocess.run(argv, text=True, capture_output=True, timeout=20)
            if result.returncode or result.stdout.strip() != data['components'][name]['expected_observable_identity']:
                raise MaintenanceError(f'rollback runtime validation failed: {name}')
        if data['schema_version'] == 3:
            code = 'import importlib.metadata,sys; sys.path.insert(0,sys.argv[1]); print(importlib.metadata.version("coding-tools-mcp"))'
            result = subprocess.run([commands['python'][0], '-B', '-I', '-S', '-c', code, str(release / 'runtimes/coding-tools-mcp/site-packages')], text=True, capture_output=True, timeout=20)
            if result.returncode or result.stdout.strip() != data['components']['coding_tools_mcp']['expected_observable_identity']:
                raise MaintenanceError('rollback coding-tools identity mismatch')
        for name in COMMANDS[:2]:
            if subprocess.run([str(release / 'bin' / name), '--help'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20).returncode:
                raise MaintenanceError(f'rollback wrapper validation failed: {name}')

    def validate_compatibility(self, release):
        source = release / 'manager/src'
        code = 'import sys; sys.path.insert(0,sys.argv[1]); from workspace_mcp_manager.domain import DesiredInstance; DesiredInstance.from_json(sys.stdin.read())'
        for declaration in self.declarations().values():
            result = subprocess.run([str(release / 'runtimes/python/bin/python3'), '-B', '-I', '-S', '-c', code, str(source)], input=json.dumps(declaration), text=True, capture_output=True, timeout=20)
            if result.returncode:
                raise MaintenanceError(f'rollback release cannot parse declaration {declaration["instance_id"]}')

    def write_receipt(self, release):
        data = read_json(release / 'install.json')
        # Use the installer's established receipt representation.
        content = {'schema_version': 1, 'distribution_id': data['distribution_id'],
                   'release_commit': data['release_commit'], 'repository': data['repository'],
                   'release_ref': data['release_ref'], 'product_version': data['product_version'],
                   'release_path': str(release),
                   'verified_at': datetime.now(timezone.utc).isoformat(),
                   'install_json_sha256': hashlib.sha256((release / 'install.json').read_bytes()).hexdigest()}
        atomic_json(self.state / 'distribution.json', content)

    def save_journal(self, value):
        atomic_json(self.journal, value)

    def clear_journal(self):
        self.journal.unlink(missing_ok=True)
        sync_dir(self.state)

    def remove_instance(self, name):
        # Invoked on the host by install.sh, using the same lifecycle reconciler.
        # Import before program deletion; all removal is complete before rename.
        paths = self.manager_paths()
        from workspace_mcp_manager.lifecycle import HostLifecycleWorker
        from workspace_mcp_manager.registry import InstanceRegistry
        result = HostLifecycleWorker(paths, InstanceRegistry(self.registry)).run('remove', name)
        if result.get('ok') is False:
            raise MaintenanceError(f'instance removal failed: {name}')

    def prepare_recovery_capsule(self):
        directory = Path(__file__).resolve().parent
        installer = directory / 'install.sh'
        bootstrap = directory / 'setup.sh'
        if not installer.is_file():
            repo = directory.parents[1]
            installer = repo / 'scripts/install.sh'
            bootstrap = repo / 'bootstrap.sh'
        destination = self.state / 'setup-recovery'
        if destination.is_symlink():
            raise MaintenanceError('foreign recovery capsule')
        destination.mkdir(parents=True, exist_ok=True, mode=0o700)
        helpers = [(installer.parent / name, name) for name in ('bootstrap-python.sh', 'lock_validate.py')]
        for source, name in [(installer, 'install.sh'), (bootstrap, 'setup.sh'), (Path(__file__).resolve(), 'maintenance.py'), (directory / 'upgrade_state.py', 'upgrade_state.py')] + helpers:
            if not source.is_file():
                raise MaintenanceError('cannot prepare offline recovery capsule')
            target = destination / name
            if target.is_symlink():
                raise MaintenanceError('foreign recovery capsule file')
            temporary = destination / ('.' + name + '.' + uuid.uuid4().hex)
            shutil.copyfile(source, temporary)
            os.chmod(temporary, 0o700)
            with temporary.open('rb') as stream:
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        sync_dir(destination)

    def backup_user_data(self, backup):
        backup.mkdir(parents=True, mode=0o700)
        # Credentials remain in place. Preserve originals of resources which
        # lifecycle removal may delete, including profiles and runtime logs.
        for label, source in [('declarations', self.registry), ('tunnel-profiles', self.config / 'tunnel-profiles'), ('instances', self.state / 'instances')]:
            if source.is_symlink():
                raise MaintenanceError(f'cannot back up symlinked data directory: {source}')
            if source.is_dir():
                shutil.copytree(source, backup / label, symlinks=True)
        for path in (self.root / 'releases').iterdir():
            if re.fullmatch('[0-9a-f]{64}', path.name):
                shutil.copytree(path, backup / 'legacy-releases' / path.name, symlinks=True)
        # Ensure backups are durable before any deployment removal.
        for base, dirs, files in os.walk(backup):
            for name in files:
                path = Path(base) / name
                if not path.is_symlink():
                    with path.open('rb') as stream:
                        os.fsync(stream.fileno())
            sync_dir(Path(base))
        sync_dir(backup.parent)

    def apply(self, preview, confirmation):
        if preview.get('action') == 'prune':
            return self.apply_prune(preview, confirmation)
        if preview.get('action') in {'uninstall-mcp', 'uninstall-tunnel'}:
            return self.apply_bundled_uninstall(preview, confirmation)
        action = preview.get('action')
        expected = 'UNINSTALL' if action == 'uninstall' else 'yes'
        if confirmation != expected:
            raise MaintenanceError('confirmation required')
        with self.locked():
            fresh = self.preview(action, preview.get('target'))
            if fresh['fingerprint'] != preview.get('fingerprint'):
                raise MaintenanceError('preview is stale; inspect and confirm again')
            token = uuid.uuid4().hex
            journal = {'schema_version': 1, 'operation': action, 'phase': 'prepared',
                       'token': token, 'previous': fresh['status']['current'], 'target': preview.get('target'),
                       'inventory': inventory(self.root), 'entrypoints': fresh['status']['entrypoints'],
                       'receipt_sha256': fresh['receipt_sha256'], 'completed_instances': []}
            self.prepare_recovery_capsule()
            if action == 'rollback':
                with self.quiescent_instances(fresh['status']['instances']):
                    if self.declarations() != fresh['status']['instances']:
                        raise MaintenanceError('instance declarations changed; preview again')
                    self.save_journal(journal)
                    print('Switching the active manager release…', file=sys.stderr)
                    temporary = self.root / ('.maintenance-current-' + token)
                    temporary.symlink_to('releases/' + journal['target'])
                    os.replace(temporary, self.root / 'current')
                    sync_dir(self.root)
                    self.write_receipt(self.root / 'releases' / journal['target'])
                    self.clear_journal()
                return {'ok': True, 'action': action, 'current': journal['target'], 'instances_changed': False}
            backup = self.state / 'backups' / ('uninstall-' + token)
            # Block new instance mutations before taking a durable backup.
            self.save_journal(journal)
            print('Backing up declarations, profiles, and logs…', file=sys.stderr)
            with self.quiescent_instances(fresh['status']['instances']):
                if self.declarations() != fresh['status']['instances']:
                    raise MaintenanceError('instance declarations changed; recover and preview again')
                self.backup_user_data(backup)
            try:
                for name in fresh['status']['instances']:
                    print(f'Removing deployment: {name}…', file=sys.stderr)
                    self.remove_instance(name)
                    journal['completed_instances'].append(name)
                    journal['phase'] = 'removing-instances'
                    self.save_journal(journal)
                with self.quiescent_instances(fresh['status']['instances']):
                    if any(data.get('lifecycle') != {'deployment': 'absent', 'runtime': 'stopped'} for data in self.declarations().values()):
                        raise MaintenanceError('instance deployments remain; manager retained')
                    if self.remaining_units():
                        raise MaintenanceError('services still reference this installation; manager retained')
                    if inventory(self.root) != journal['inventory'] or self.entrypoints() != journal['entrypoints']:
                        raise MaintenanceError('program files changed during removal; manager retained')
                    journal['phase'] = 'ready-to-quarantine'
                    self.save_journal(journal)
                    quarantine = self.quarantine(journal)
                    print('Removing the owned distribution…', file=sys.stderr)
                    os.rename(self.root, quarantine)
                    sync_dir(self.root.parent)
                self.finish_uninstall(journal)
                return {'ok': True, 'action': action, 'backup': str(backup), 'instances': 'absent/stopped', 'completed_instances': journal['completed_instances']}
            except Exception as exc:
                # Journal and backup survive for offline recovery/retry.
                completed = ', '.join(journal['completed_instances']) or 'none'
                remaining = ', '.join(name for name in fresh['status']['instances'] if name not in journal['completed_instances']) or 'none'
                raise MaintenanceError(f'{exc}; completed removals: {completed}; remaining: {remaining}; backup: {backup}; recovery: {fresh["recovery_command"]}') from exc

    def quarantine(self, journal):
        return self.root.with_name('.workspace-mcp-manager-uninstall-' + journal['token'])

    def load_journal(self):
        value = read_json(self.journal)
        if value.get('operation') == 'prune':
            if (set(value) != {'schema_version', 'operation', 'prefix', 'target', 'inventory'}
                    or value['schema_version'] != 1 or value['prefix'] != str(self.prefix)
                    or not isinstance(value['target'], str)
                    or not re.fullmatch(r'dist-[0-9a-f]{40}|[0-9a-f]{64}', value['target'])
                    or not isinstance(value['inventory'], dict) or not value['inventory']):
                raise MaintenanceError('malformed retirement journal')
            return value
        required = {'schema_version', 'operation', 'phase', 'token', 'previous', 'target', 'inventory', 'entrypoints', 'receipt_sha256', 'completed_instances'}
        if set(value) != required or value['schema_version'] != 1 or value['operation'] not in {'rollback', 'uninstall'}:
            raise MaintenanceError('malformed maintenance journal')
        if not isinstance(value['token'], str) or not re.fullmatch('[0-9a-f]{32}', value['token']):
            raise MaintenanceError('unsafe journal token')
        if not isinstance(value['previous'], str) or not RELEASE.fullmatch(value['previous']):
            raise MaintenanceError('unsafe previous release')
        if value['operation'] == 'rollback' and (not isinstance(value['target'], str) or not RELEASE.fullmatch(value['target'])):
            raise MaintenanceError('unsafe rollback target')
        if value['phase'] not in {'prepared', 'removing-instances', 'ready-to-quarantine'}:
            raise MaintenanceError('unknown maintenance phase')
        if not isinstance(value['inventory'], dict) or not isinstance(value['entrypoints'], dict):
            raise MaintenanceError('invalid journal inventory')
        if value['receipt_sha256'] is not None and (not isinstance(value['receipt_sha256'], str) or not re.fullmatch('[0-9a-f]{64}', value['receipt_sha256'])):
            raise MaintenanceError('invalid receipt digest')
        if not isinstance(value['completed_instances'], list) or any(not isinstance(name, str) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name) for name in value['completed_instances']) or len(value['completed_instances']) != len(set(value['completed_instances'])):
            raise MaintenanceError('invalid completed instance list')
        for name in value['inventory']:
            if not name or PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts:
                raise MaintenanceError('unsafe journal path')
        for name, target in value['entrypoints'].items():
            if name not in (*COMMANDS, SETUP, *RUNTIME_LINKS) or not isinstance(target, str):
                raise MaintenanceError('unsafe journal entry point')
            if name != SETUP and target != '../lib/workspace-mcp-manager/current/bin/' + name:
                raise MaintenanceError('unsafe journal entry target')
            if name == SETUP and not re.fullmatch(r'\.\./lib/workspace-mcp-manager/releases/dist-[0-9a-f]{40}/bin/workspace-mcp-manager-setup', target):
                raise MaintenanceError('unsafe setup journal target')
        return value

    @staticmethod
    def check_quarantine(quarantine, journal):
        # A partially removed quarantine is permitted, but every remaining byte
        # must still match the inventory captured before the commit point.
        if quarantine.exists() or quarantine.is_symlink():
            remaining = inventory(quarantine)
            if any(journal['inventory'].get(name) != value for name, value in remaining.items()):
                raise MaintenanceError('quarantine changed; refusing cleanup')

    def finish_uninstall(self, journal):
        quarantine = self.quarantine(journal)
        if self.root.exists() or self.root.is_symlink():
            raise MaintenanceError('new distribution exists; cannot finish old uninstall')
        self.check_quarantine(quarantine, journal)
        receipt = self.state / 'distribution.json'
        if receipt.is_symlink():
            raise MaintenanceError('foreign receipt blocks uninstall')
        if receipt.exists() and hashlib.sha256(receipt.read_bytes()).hexdigest() != journal['receipt_sha256']:
            raise MaintenanceError('receipt changed during uninstall')
        for name, target in journal['entrypoints'].items():
            path = self.prefix / 'bin' / name
            if path.exists() or path.is_symlink():
                if not path.is_symlink() or os.readlink(path) != target:
                    raise MaintenanceError(f'entry point changed during uninstall: {name}')
        for name in journal['entrypoints']:
            (self.prefix / 'bin' / name).unlink(missing_ok=True)
        if (self.prefix / 'bin').is_dir():
            sync_dir(self.prefix / 'bin')
        receipt = self.state / 'distribution.json'
        if receipt.is_symlink():
            raise MaintenanceError('foreign receipt blocks uninstall')
        receipt.unlink(missing_ok=True)
        if quarantine.exists():
            shutil.rmtree(quarantine)
            sync_dir(self.root.parent)
        self.clear_journal()

    def recover_prune(self, value):
        name = value['target']
        quarantine = self.root.parent / ('.workspace-mcp-manager-uninstall-bundle-' + name)
        with self.quiescent_instances(self.declarations()):
            status = self.status()
            if status['ownership'] != 'standalone_distribution' or status['current'] == name:
                raise MaintenanceError('retirement authority changed')
            if os.path.lexists(quarantine):
                self.check_quarantine(quarantine, value)
                refs = self.runtime_references(status['instances'], [str(quarantine)], require_complete=True)
                if any(str(quarantine) in source for source in refs.values()):
                    raise MaintenanceError('retirement quarantine is still referenced')
                shutil.rmtree(quarantine)
                sync_dir(quarantine.parent)
            # Before rename, leave the original for a fresh reviewed prune.
            self.clear_journal()
            return {'ok': True, 'action': 'recover', 'result': 'retirement-recovered'}

    def recover(self):
        with self.locked():
            if not self.journal.exists() and not self.journal.is_symlink():
                if list((self.state / 'imports').glob('*.json')):
                    paths = self.manager_paths()
                    from workspace_mcp_manager.registry import InstanceRegistry
                    from workspace_mcp_manager.legacy_import import LegacyImportService
                    return LegacyImportService(paths, InstanceRegistry(paths.registry_dir), lock_held=True).recover()
                return {'ok': True, 'action': 'recover', 'result': 'no-maintenance-transaction'}
            value = self.load_journal()
            if value['operation'] == 'prune':
                return self.recover_prune(value)
            if value['operation'] == 'uninstall':
                if self.quarantine(value).is_symlink():
                    raise MaintenanceError('foreign uninstall quarantine')
                if (self.quarantine(value).exists() or not self.root.exists()) and value['phase'] != 'ready-to-quarantine':
                    raise MaintenanceError('uninstall commit authority is ambiguous')
                if self.quarantine(value).exists():
                    self.finish_uninstall(value)
                    return {'ok': True, 'action': 'recover', 'result': 'uninstall-completed'}
                if not self.root.exists():
                    # Cleanup may have finished immediately before interruption.
                    self.finish_uninstall(value)
                    return {'ok': True, 'action': 'recover', 'result': 'uninstall-completed'}
                if inventory(self.root) != value['inventory']:
                    raise MaintenanceError('uncommitted distribution changed during uninstall')
                self.entrypoints()
                remaining = [name for name in self.declarations() if name not in value['completed_instances']]
                self.clear_journal()
                return {'ok': True, 'action': 'recover', 'result': 'manager-retained', 'remaining_instances': remaining, 'completed_instances': value['completed_instances'],
                        'backup': str(self.state / 'backups' / ('uninstall-' + value['token']))}
            current = self.root / 'current'
            if not current.is_symlink():
                raise MaintenanceError('ambiguous rollback authority')
            actual = current.readlink().name
            if os.readlink(current) not in {'releases/' + value['previous'], 'releases/' + value['target']}:
                raise MaintenanceError('ambiguous rollback authority')
            expected = dict(value['inventory'])
            expected['current'] = {**expected['current'], 'target': 'releases/' + actual}
            actual_inventory = inventory(self.root)
            actual_inventory.pop('.maintenance-current-' + value['token'], None)
            if actual_inventory != expected:
                raise MaintenanceError('distribution changed during rollback recovery')
            validate_release(self.root / 'releases' / actual)
            self.entrypoints()
            self.write_receipt(self.root / 'releases' / actual)
            (self.root / ('.maintenance-current-' + value['token'])).unlink(missing_ok=True)
            self.clear_journal()
            return {'ok': True, 'action': 'recover', 'result': 'rollback-converged', 'current': actual}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--account-home', required=True)
    parser.add_argument('--prefix', required=True)
    parser.add_argument('--lock-held', action='store_true')
    parser.add_argument('--action', choices=['status', 'preview', 'apply', 'recover', 'review', 'finish', 'resume'], required=True)
    parser.add_argument('--operation', choices=['rollback', 'uninstall', 'uninstall-mcp', 'uninstall-tunnel', 'prune', 'install', 'upgrade', 'migration', 'noop'])
    parser.add_argument('--target')
    parser.add_argument('--confirmation')
    args = parser.parse_args()
    try:
        service = Maintenance(args.account_home, args.prefix, lock_held=args.lock_held)
        if args.action == 'review':
            result = service.installation_review(args.target)
        elif args.action == 'finish':
            result = service.finish_installation(args.target, args.operation, args.confirmation)
        elif args.action == 'resume':
            result = service.instance_upgrader().recover()
        elif args.action == 'status':
            result = service.status()
        elif args.action == 'preview':
            result = service.preview(args.operation, args.target)
        elif args.action == 'apply':
            result = service.apply(json.load(sys.stdin), args.confirmation)
        else:
            result = service.recover()
        print(json.dumps(result, sort_keys=True))
        return 0 if result.get('ok', True) else 2
    except Exception as exc:
        # The installer adapter always returns a structured failure, including
        # domain validation and host lifecycle errors from imported workers.
        print(json.dumps({'ok': False, 'error': str(exc)}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
