"""Patch the bundled MCP and support legacy independent environments."""
from __future__ import annotations

import base64
import csv
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .errors import ErrorCode, ManagerError
from .maintenance import Maintenance, MaintenanceError, atomic_json, read_json
from .registry import InstanceRegistry, assert_maintenance_allows

VERSION = "0.5.0"
PACKAGE = Path(__file__).resolve().parent
LOCK = PACKAGE.parents[1] / "requirements-coding-tools.lock"
PATCHES = tuple(PACKAGE / "patches" / (name + ".patch") for name in ("landlock", "retention", "diagnostics"))
# Exact outputs from the hash-locked upstream wheel. Never accept fuzzy ports.
OUTPUTS = {
    "coding_tools_mcp/server.py": "2d670a8e788fcaa2a6a4f2f603633722ed5cc5130ab7cb2ada394b86d3e566ab",
    "coding_tools_mcp/tool_results.py": "74401040ca0a2a2b747ee9ec85c1a7774abde9478cdd65dc3a74dbd8106d5dfc",
}
EXE = "bin/coding-tools-mcp"
RECEIPT = "managed-mcp.json"


def patch_revision():
    digest = hashlib.sha256()
    for path in (LOCK, *PATCHES):
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def root(home):
    return home / ".local/share/workspace-mcp-manager/mcp"


def _receipt(folder):
    if folder.is_symlink() or not re.fullmatch("[a-f0-9]{64}", folder.name):
        raise ValueError("invalid managed MCP directory")
    data = read_json(folder / RECEIPT)
    if (data.get("owner") != "workspace-mcp-manager" or data.get("patch_revision") != folder.name
            or not isinstance(data.get("version"), str)):
        raise ValueError("invalid managed MCP receipt")
    return data


def managed_binary(home, *, qualified=False):
    """Resolve once. Instance declarations never depend on a moving pointer."""
    directory = root(home)
    pointer = directory / "default.json"
    if not os.path.lexists(pointer):
        return None
    try:
        revision = read_json(pointer)["patch_revision"]
        if directory.resolve() != directory or not re.fullmatch("[a-f0-9]{64}", revision):
            raise ValueError("unsafe managed MCP path")
        folder = directory / revision
        data = _receipt(folder)
        if qualified and (data["version"] != VERSION or revision != patch_revision()):
            raise ValueError("install the qualified MCP build first")
        _verify_files(folder, data)
        return folder / EXE
    except (MaintenanceError, OSError, TypeError, KeyError, ValueError) as exc:
        raise ManagerError(ErrorCode.RECONCILIATION_CONFLICT, f"Cannot select managed MCP: {exc}") from exc


def _verify_files(folder, data):
    binary = folder / EXE
    if (binary.resolve() != binary or not binary.is_file() or not os.access(binary, os.X_OK)
            or data.get("executable_sha256") != hashlib.sha256(binary.read_bytes()).hexdigest()):
        raise ValueError("missing or changed managed MCP executable")
    files = data.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("missing managed MCP file hashes")
    for rel, expected in files.items():
        path = folder / rel
        if (path.resolve() != path or not path.is_relative_to(folder)
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected):
            raise ValueError(f"installed MCP file changed: {rel}")


def _patch(site, run):
    run(["git", "apply", "--no-index", "--whitespace=error", *PATCHES], cwd=site)
    # Keep installed package metadata consistent with the patched source.
    record = site / f"coding_tools_mcp-{VERSION}.dist-info/RECORD"
    with record.open(newline="") as stream:
        rows = list(csv.reader(stream))
    changed = set()
    for row in rows:
        if row[0] in OUTPUTS:
            content = (site / row[0]).read_bytes()
            digest = hashlib.sha256(content)
            if digest.hexdigest() != OUTPUTS[row[0]]:
                raise ValueError("MCP patch output mismatch: " + row[0])
            row[1:] = ["sha256=" + base64.urlsafe_b64encode(digest.digest()).decode().rstrip("="), str(len(content))]
            changed.add(row[0])
    if changed != OUTPUTS.keys():
        raise ValueError("unexpected MCP wheel layout")
    with record.open("w", newline="") as stream:
        csv.writer(stream).writerows(rows)


def _provision(dest, uv, wheelhouse, scratch):
    # Use the host interpreter. A venv tied to a prunable Manager release
    # would stop working after a later Manager upgrade.
    env = {"HOME": scratch, "TMPDIR": scratch, "PATH": "/usr/bin:/bin", "GIT_CEILING_DIRECTORIES": str(dest),
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "UV_PYTHON_DOWNLOADS": "never", "UV_NO_CONFIG": "1", "UV_NO_CACHE": "1"}
    def run(argv, **kw):
        return subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, check=True, timeout=90, **kw).stdout.strip()

    run([uv, "venv", "--python", "/usr/bin/python3", dest])
    python = dest / "bin/python"
    source = ["--offline", "--no-index", "--find-links", wheelhouse] if wheelhouse else [
        "--index-url", "https://pypi.org/simple"]
    run([uv, "pip", "install", "--python", python, "--only-binary", ":all:", "--no-deps",
         "--require-hashes", "--link-mode", "copy", *source, "-r", LOCK])
    site = Path(run([python, "-IB", "-c", "import sysconfig;print(sysconfig.get_path('purelib'))"]))
    if not site.resolve().is_relative_to(dest):
        raise ValueError("MCP package directory escaped installation")
    _patch(site, run)
    run([python, "-IB", "-c",
         "from coding_tools_mcp import server as s; from importlib.metadata import version; "
         f"assert version('coding-tools-mcp') == '{VERSION}'; "
         "assert s.COMPLETED_COMMAND_TTL_SECONDS == 3600 and s.TRUSTED_METADATA_READ_FILES; "
         "assert hasattr(s.Runtime, '_toolchain_inventory')"])
    run([dest / EXE, "--help"])
    return {str((site / name).relative_to(dest)): digest for name, digest in OUTPUTS.items()}


def _builds(directory):
    return [p for p in directory.iterdir() if re.fullmatch("[a-f0-9]{64}", p.name)
            and p.is_dir() and not p.is_symlink()]


def retire_unused(paths, maintenance):
    """Called under the distribution lock. Ambiguous ownership blocks removal."""
    directory = root(paths.account_home)
    active = managed_binary(paths.account_home)
    if not active:
        return []
    older = [p for p in _builds(directory) if p != active.parents[1]]
    if not older:
        return []
    assert_maintenance_allows(paths.state_root)
    registry = InstanceRegistry(paths.registry_dir)
    with maintenance.quiescent_instances([item.instance_id.value for item in registry.list()]):
        instances = {item.instance_id.value: item.to_dict() for item in registry.list()}
        # Verify ownership before the scanner can probe a candidate executable.
        for folder in older:
            _verify_files(folder, _receipt(folder))
        refs = maintenance.runtime_references(instances, [str(p) for p in older], require_complete=True)
        retained = []
        for folder in older:
            if any(str(folder) in value for value in refs.values()):
                retained.append(str(folder))
            else:
                _verify_files(folder, _receipt(folder))
                shutil.rmtree(folder)
        return retained


def cleanup(paths, maintenance):
    try:
        preserved = retire_unused(paths, maintenance)
        return {"retained": preserved}
    except (OSError, ValueError, MaintenanceError, ManagerError, subprocess.SubprocessError) as exc:
        return {"cleanup_deferred": str(exc)}


def install(paths, *, uv=None, wheelhouse=None):
    """Install once, without changing a declaration or starting a service."""
    from .distribution_runtime import executing_distribution_root

    try:
        if paths.registry_dir != paths.account_home / ".config/workspace-mcp-manager/instances":
            raise ValueError("managed MCP requires the account registry")
        release = executing_distribution_root()
        if release and read_json(release / "install.json")["schema_version"] == 3:
            from .maintenance import validate_release
            component = validate_release(release)["components"]["coding_tools_mcp"]
            if component.get("patch_revision") != patch_revision():
                raise ValueError("bundled MCP patch revision mismatch")
            return {"ok": True, "changed": False, "binary": str(release / "runtimes/coding-tools-mcp" / EXE),
                    "version": component["version"], "patch_revision": component["patch_revision"]}
        maintenance = Maintenance(paths.account_home, paths.manager_executable.parent.parent)
        directory = root(paths.account_home)
        if directory.resolve() != directory:
            raise ValueError("unsafe managed MCP directory")
        with maintenance.locked():
            assert_maintenance_allows(paths.state_root)
            if (paths.state_root / "distribution-transaction.json").exists() or list(
                    (paths.state_root / "imports").glob("*.json")):
                raise ValueError("finish pending Manager recovery first")
            revision = patch_revision()
            dest = directory / revision
            active = managed_binary(paths.account_home)
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            changed = active != dest / EXE
            if not changed:
                managed_binary(paths.account_home, qualified=True)
            elif dest.exists() or dest.is_symlink():
                receipt = _receipt(dest)
                _verify_files(dest, receipt)
                if receipt["version"] != VERSION:
                    raise ValueError("existing build failed validation")
            else:
                if len(_builds(directory)) >= 2:
                    retire_unused(paths, maintenance)
                    if len(_builds(directory)) >= 2:
                        raise ValueError("finish the previous MCP migration before installing another build")
                if uv is None:
                    uv = release / "tools/uv/uv" if release else "uv"
                dest.mkdir(mode=0o700)
                try:
                    with tempfile.TemporaryDirectory(dir=directory, prefix=".install-") as scratch:
                        files = _provision(dest, uv, wheelhouse, scratch)
                    atomic_json(dest / RECEIPT, {"owner": "workspace-mcp-manager", "version": VERSION,
                                "patch_revision": revision, "files": files,
                                "executable_sha256": hashlib.sha256((dest / EXE).read_bytes()).hexdigest()})
                except BaseException:
                    shutil.rmtree(dest)
                    raise
            if changed:
                atomic_json(directory / "default.json", {"patch_revision": revision})
            return {"ok": True, "changed": changed, "binary": str(dest / EXE), "version": VERSION,
                    "patch_revision": revision, **cleanup(paths, maintenance)}
    except (ValueError, KeyError, OSError, MaintenanceError, subprocess.SubprocessError) as exc:
        detail = str(exc)
        if isinstance(exc, subprocess.CalledProcessError):
            detail = (exc.stderr or exc.stdout or detail)[-800:]
        raise ManagerError(ErrorCode.RECONCILIATION_CONFLICT, f"MCP installation failed: {detail}") from exc
