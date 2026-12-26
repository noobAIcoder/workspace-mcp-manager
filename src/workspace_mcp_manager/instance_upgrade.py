"""Reviewed, resumable instance-runtime refresh over the normal reconciler."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys
import uuid

from .distribution_runtime import DistributionRuntimeError, runtime_defaults
from .domain import DesiredInstance
from .errors import ErrorCode, ManagerError
from .lifecycle import HostApplyService
from .managed_mcp import cleanup, managed_binary
from .maintenance import Maintenance, MaintenanceError, atomic_json, digest, read_json, sync_dir, validate_release
from .operator_projection import OperatorProjectionService
from .redaction import redact_text
from .upgrade_state import JOURNAL_NAME, read_upgrade, upgrade_authority


class InstanceUpgradeService:
    def __init__(self, paths, registry, *, projection=None, apply_service=None, lock_held=False):
        self.lock_held = lock_held
        self.paths, self.registry = paths, registry
        self.journal = paths.state_root / JOURNAL_NAME
        self.projection = projection or OperatorProjectionService(paths, registry)
        self.apply_service = apply_service or HostApplyService(paths, registry)

    def blocked(self, message, *, stale=False):
        raise ManagerError(ErrorCode.STALE_STATE if stale else ErrorCode.RECONCILIATION_CONFLICT, message)

    def target(self, *, mcp=False):
        if self.paths.registry_dir != self.paths.account_home / '.config/workspace-mcp-manager/instances':
            self.blocked('instance upgrade requires the canonical account registry')
        try:
            defaults = runtime_defaults(self.paths)
        except (DistributionRuntimeError, OSError) as exc:
            self.blocked(str(exc))
        root = defaults.distribution_root
        if root is None:
            self.blocked('instance upgrade requires an installed, verified distribution')
        prefix = root.parents[3]
        try:
            data = validate_release(root)
            if data.get('schema_version') == 4 and not mcp:
                self.blocked('manager-only distributions do not bundle MCP or tunnel runtimes; use reviewed per-instance configuration')
            status = Maintenance(self.paths.account_home, prefix).status()
            if status['ownership'] != 'standalone_distribution' or status['current'] != root.name:
                self.blocked('the executing instance-upgrade release is no longer current')
            if status['recovery_required'] and not self.journal.exists():
                self.blocked('recover pending distribution maintenance or imports first')
        except (ValueError, OSError, MaintenanceError, TypeError, KeyError) as exc:
            self.blocked(str(exc))
        for name in ('distribution-transaction.json', 'maintenance-transaction.json'):
            p = self.paths.state_root / name
            if p.exists() or p.is_symlink():
                self.blocked('recover pending distribution maintenance first')
        if list((self.paths.state_root / 'imports').glob('*.json')):
            self.blocked('recover pending legacy imports first')
        return defaults, prefix, data

    @staticmethod
    def _mcp_operations(view, *, restoring=False):
        allowed = {
            ('mcp-unit', 'UPDATE'), ('mcp-unit', 'RESTART'), ('tunnel-unit', 'RESTART')
        }
        if restoring:
            allowed.update({('mcp-unit', 'START'), ('tunnel-unit', 'START')})
        return all(item['operation'] == 'NOOP' or (item.get('resource_id'), item['operation']) in allowed
                   for item in view['proposed_plan']['operations'])

    def preview(self, *, mcp=False, selected=None):
        if self.journal.exists() or self.journal.is_symlink():
            self.blocked('recover the pending instance upgrade first')
        defaults, prefix, manifest = self.target(mcp=mcp)
        unified = bool(manifest['components'].get('coding_tools_mcp', {}).get('patch_revision'))
        if unified and mcp:
            self.blocked('the current distribution upgrades both runtimes together; omit --mcp')
        binary = managed_binary(self.paths.account_home, qualified=True) if mcp else defaults.coding_tools_mcp
        if not binary:
            self.blocked('install Coding Tools MCP first with host tools mcp')
        declarations = self.registry.list()
        if selected is None:
            selected = []
        if (not isinstance(selected, list) or not all(isinstance(i, str) for i in selected)
                or len(selected) != len(set(selected)) or (selected and not (mcp or unified))
                or set(selected) - {d.instance_id.value for d in declarations}):
            self.blocked('unknown or duplicate instance selection')
        rows = []
        for desired in declarations:
            if selected and desired.instance_id.value not in selected:
                continue
            original = desired.to_dict()
            if mcp and original['mcp']['binary'] == str(binary):
                continue
            candidate = deepcopy(original)
            candidate['mcp']['binary'] = str(binary)
            if not mcp:
                candidate['tunnel']['binary'] = str(defaults.tunnel_client)
            if unified and candidate == original:
                continue
            proposed = DesiredInstance.from_dict(candidate)
            present = candidate['lifecycle']['deployment'] == 'present'
            view = self.projection.preview(proposed) if present else None
            valid = not present or (view.get('ok', False) and view['proposed_plan']['valid'] and view['collision_result']['clear'])
            if (mcp or unified) and valid and view and not self._mcp_operations(view):
                valid = False
                view['errors'].append('resolve unrelated deployment changes before updating runtimes')
            # Changing the MCP unit already schedules both restarts. A tunnel-only
            # path change is read at service startup and produces no unit diff.
            force = not mcp and (not unified or original['mcp']['binary'] == str(binary))
            rows.append({'instance_id': desired.instance_id.value, 'original': original, 'candidate': candidate,
                         'original_fingerprint': desired.fingerprint(), 'candidate_fingerprint': proposed.fingerprint(),
                         'force_restart': force and candidate['lifecycle'] == {'deployment': 'present', 'runtime': 'running'},
                         'plan_fingerprint': view['plan_fingerprint'] if view else None,
                         'valid': bool(valid), 'errors': view.get('errors', []) if view else [],
                         'operations': view.get('semantic_operations', []) if view else []})
        result = {'schema_version': 1, 'action': 'instance-upgrade', 'ok': all(row['valid'] for row in rows),
                  'account_home': str(self.paths.account_home), 'prefix': str(prefix), 'registry_dir': str(self.paths.registry_dir),
                  'target_root': str(defaults.distribution_root), 'target_release': defaults.distribution_root.name,
                  'product_version': manifest['product_version'], 'components': manifest['components'], 'instances': rows}
        if mcp:
            result.update(schema_version=2, selected=sorted(selected), mcp_binary=str(binary))
        elif unified:
            result.update(schema_version=3, selected=sorted(selected), mcp_binary=str(binary),
                          tunnel_binary=str(defaults.tunnel_client))
        result['fingerprint'] = digest(result)
        return result

    def apply(self, reviewed, expected_fingerprint):
        mcp = reviewed.get('schema_version') == 2
        _, prefix, _ = self.target(mcp=mcp)
        maintenance = Maintenance(self.paths.account_home, prefix, lock_held=self.lock_held)
        try:
            with maintenance.locked():
                with maintenance.quiescent_instances([d.instance_id.value for d in self.registry.list()]):
                    fresh = self.preview(mcp=mcp, selected=reviewed.get('selected'))
                    if not fresh['ok']:
                        self.blocked('instance upgrade preview contains blockers')
                    if fresh != reviewed or expected_fingerprint != fresh['fingerprint']:
                        self.blocked('instance upgrade preview is stale; review again', stale=True)
                    if fresh['schema_version'] >= 2 and not fresh['instances']:
                        return {'ok': True, 'action': 'instance-upgrade', 'completed': [], 'changed': False}
                    token = uuid.uuid4().hex
                    backup_root = self.paths.state_root / 'backups'
                    if backup_root.is_symlink():
                        self.blocked('unsafe instance upgrade backup directory')
                    backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
                    backup = backup_root / ('instance-upgrade-' + token)
                    backup.mkdir(mode=0o700)
                    rows = []
                    for row in fresh['instances']:
                        atomic_json(backup / (row['instance_id'] + '.json'), row['original'])
                        rows.append({key: value for key, value in row.items() if key not in {'valid', 'errors', 'operations'}})
                        rows[-1].update(phase='pending', apply_transaction=None)
                    sync_dir(backup); sync_dir(backup_root)
                    state = {key: fresh[key] for key in ('account_home', 'prefix', 'registry_dir', 'target_root', 'target_release')}
                    state.update(schema_version=fresh['schema_version'], token=token, backup=str(backup), entries=rows, status='running', failed=None, error=None)
                    atomic_json(self.journal, state)
                return self._continue(state)
        except (MaintenanceError, OSError) as exc:
            self.blocked(str(exc))

    def recover(self):
        try:
            state = read_upgrade(self.journal)
        except ValueError as exc:
            self.blocked(str(exc))
        mcp = state['schema_version'] == 2
        defaults, prefix, _ = self.target(mcp=mcp)
        if state['target_root'] != str(defaults.distribution_root) or state['prefix'] != str(prefix):
            self.blocked('resume instance upgrade using its recorded immutable target release')
        try:
            with Maintenance(self.paths.account_home, prefix, lock_held=self.lock_held).locked():
                self.target(mcp=mcp)
                # Re-read under the lock: another recovery may have advanced it.
                state = read_upgrade(self.journal)
                return self._continue(state)
        except (MaintenanceError, ValueError, OSError) as exc:
            self.blocked(str(exc))

    def _verify(self, desired):
        if desired.lifecycle.to_dict()['deployment'] == 'absent':
            return
        view = self.projection.preview(desired)
        if not view['proposed_plan']['valid'] or any(item['operation'] != 'NOOP' for item in view['proposed_plan']['operations']):
            self.blocked('completed instance no longer converges: ' + desired.instance_id.value)
        self.apply_service._qualify(desired)

    def _committed_apply(self, state, row):
        path = self.paths.state_root / 'applied' / (row['instance_id'] + '.json')
        if not path.exists():
            return None
        applied = read_json(path)
        tx = applied.get('transaction_id')
        if not isinstance(tx, str) or not tx or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in tx):
            self.blocked('unsafe applied transaction identity')
        evidence = self.paths.state_root / 'transactions' / row['instance_id'] / (tx + '.json')
        if not evidence.exists():
            return None
        record = read_json(evidence)
        if (applied.get('desired_fingerprint') == row['candidate_fingerprint']
                and record.get('desired_fingerprint') == row['candidate_fingerprint']
                and record.get('instance_id') == row['instance_id']
                and record.get('action') == 'instance-upgrade:' + state['token']):
            return tx
        return None

    def _restore(self, state, row):
        """Persist rollback intent before changing either side of the deployment."""
        iid = row['instance_id']
        row['phase'] = 'restoring'
        atomic_json(self.journal, state)
        original = DesiredInstance.from_dict(row['original'])
        with upgrade_authority(self.paths.state_root, iid):
            current = self.registry.get(iid).fingerprint()
            if current == row['candidate_fingerprint']:
                self.registry.update(original, expected_current_fingerprint=current)
            elif current != row['original_fingerprint']:
                self.blocked('instance changed during recovery: ' + iid)
            if original.lifecycle.to_dict()['deployment'] == 'present':
                view = self.projection.preview(original)
                if (not view['proposed_plan']['valid'] or not view['collision_result']['clear']
                        or not self._mcp_operations(view, restoring=True)):
                    self.blocked('restore blocked by unrelated changes: ' + iid)
                result = self.apply_service.apply(
                    iid, force_restart=original.lifecycle.to_dict()['runtime'] == 'running',
                    action='instance-rollback:' + state['token'], expected_plan_fingerprint=view['plan_fingerprint'])
                if not result.get('ok'):
                    self.blocked('restore failed: ' + iid)
                self._verify(original)
        atomic_json(Path(state['backup']) / 'result.json', state)
        self.journal.unlink()
        sync_dir(self.journal.parent)
        return dict(self._result(state, False), rolled_back=True, recovery_required=False)

    def _continue(self, state):
        current_id = None
        mcp = state['schema_version'] == 2
        reviewed_subset = state['schema_version'] in (2, 3)
        changing = None
        pending_review = False
        try:
            # Validate all saved configuration before performing any resumed work.
            backup = Path(state['backup'])
            if backup.is_symlink() or backup.parent.is_symlink() or not backup.is_dir():
                self.blocked('instance upgrade backup is missing or unsafe')
            actual = {d.instance_id.value: d for d in self.registry.list()}
            names = {row['instance_id'] for row in state['entries']}
            if not names <= set(actual) or (not reviewed_subset and names != set(actual)):
                self.blocked('configured instance set changed during upgrade')
            binary = managed_binary(self.paths.account_home, qualified=True) if mcp else None
            for row in state['entries']:
                current_id = row['instance_id']
                original = DesiredInstance.from_dict(row['original'])
                candidate = DesiredInstance.from_dict(row['candidate'])
                if mcp and (not binary or candidate.mcp.binary != str(binary)):
                    self.blocked('managed MCP target changed during upgrade')
                if original.fingerprint() != row['original_fingerprint'] or candidate.fingerprint() != row['candidate_fingerprint']:
                    self.blocked('saved upgrade declaration fingerprint mismatch')
                if read_json(backup / (current_id + '.json')) != row['original']:
                    self.blocked('instance upgrade backup changed')
                allowed = {row['original_fingerprint']} if row['phase'] == 'pending' else {row['original_fingerprint'], row['candidate_fingerprint']}
                if row['phase'] == 'completed':
                    allowed = {row['candidate_fingerprint']}
                if actual[current_id].fingerprint() not in allowed:
                    self.blocked('instance configuration changed during upgrade: ' + current_id)
                if row['phase'] == 'completed':
                    self._verify(candidate)
            for row in state['entries']:
                current_id = row['instance_id']
                if row['phase'] == 'completed':
                    continue
                if row['phase'] == 'restoring':
                    return self._restore(state, row)
                desired = DesiredInstance.from_dict(row['candidate'])
                pending_review = row['phase'] == 'pending'
                with upgrade_authority(self.paths.state_root, current_id):
                    if reviewed_subset and row['phase'] in {'updating', 'applying'}:
                        changing = row
                    print('Refreshing instance: ' + current_id + '…', file=sys.stderr, flush=True)
                    committed = self._committed_apply(state, row) if row['phase'] == 'applying' else None
                    if committed:
                        row['apply_transaction'] = committed
                        self._verify(desired)
                    else:
                        # Review before replacing the declaration. On resume an
                        # incomplete apply is replanned against actual owned resources.
                        view = self.projection.preview(desired) if desired.lifecycle.to_dict()['deployment'] == 'present' else None
                        if view and (not view['proposed_plan']['valid'] or not view['collision_result']['clear']):
                            self.blocked('instance reconciliation is blocked: ' + current_id)
                        if reviewed_subset and view and not self._mcp_operations(view):
                            self.blocked('unrelated changes during runtime update: ' + current_id)
                        if row['phase'] == 'pending' and view and view['plan_fingerprint'] != row['plan_fingerprint']:
                            self.blocked('instance plan changed since review: ' + current_id, stale=True)
                        current_fingerprint = self.registry.get(current_id).fingerprint()
                        if current_fingerprint not in {row['original_fingerprint'], row['candidate_fingerprint']}:
                            self.blocked('instance changed before runtime update: ' + current_id, stale=True)
                        pending_review = False
                        row['phase'] = 'updating'; atomic_json(self.journal, state)
                        changing = row
                        self.registry.update(desired, expected_current_fingerprint=current_fingerprint)
                        row['phase'] = 'applying'; atomic_json(self.journal, state)
                        if view:
                            result = self.apply_service.apply(current_id, force_restart=row['force_restart'],
                                                             action='instance-upgrade:' + state['token'],
                                                             expected_plan_fingerprint=view['plan_fingerprint'])
                            if not result.get('ok'):
                                self.blocked('instance apply did not complete: ' + current_id)
                            row['apply_transaction'] = result.get('transaction_id')
                    row['phase'] = 'completed'; atomic_json(self.journal, state)
                    changing = None
                    print('Completed instance: ' + current_id, file=sys.stderr, flush=True)
            current = {d.instance_id.value: d.fingerprint() for d in self.registry.list()
                       if not reviewed_subset or d.instance_id.value in names}
            if current != {row['instance_id']: row['candidate_fingerprint'] for row in state['entries']}:
                self.blocked('instance declarations changed before upgrade completion', stale=True)
            state.update(status='completed', failed=None, error=None)
            atomic_json(self.journal, state)
            # Retain the completed record with the backup; never prune releases.
            atomic_json(Path(state['backup']) / 'result.json', state)
            self.journal.unlink(); sync_dir(self.journal.parent)
            result = self._result(state, True)
            if mcp:
                result.update(cleanup(self.paths, Maintenance(self.paths.account_home, state['prefix'])))
            return result
        except Exception as exc:
            state.update(status='failed', failed=current_id, error=redact_text(str(exc)))
            if reviewed_subset and pending_review:
                # No writes were attempted for this row. Discard a stale review
                # so the operator can resolve drift and obtain a new preview.
                atomic_json(Path(state['backup']) / 'result.json', state)
                self.journal.unlink()
                sync_dir(self.journal.parent)
                return dict(self._result(state, False), recovery_required=False)
            if reviewed_subset and changing is not None:
                try:
                    return self._restore(state, changing)
                except Exception as rollback:
                    state['error'] += ' / restoration failed: ' + redact_text(str(rollback))
            atomic_json(self.journal, state)
            return self._result(state, False)

    @staticmethod
    def _result(state, ok):
        return {'ok': ok, 'action': 'instance-upgrade', 'target_release': state['target_release'], 'backup': state['backup'],
                'completed': [r['instance_id'] for r in state['entries'] if r['phase'] == 'completed'],
                'failed': state['failed'], 'remaining': [r['instance_id'] for r in state['entries'] if r['phase'] != 'completed'],
                'error': state['error'], 'recovery_required': not ok}
