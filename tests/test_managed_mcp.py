"""Offline lifecycle tests. The wheel integration test uses a local mirror."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tests.test_component_inspection import paths_for
from workspace_mcp_manager.cli import build_parser
from workspace_mcp_manager.component_inspection import ComponentInventory
from workspace_mcp_manager.distribution_runtime import runtime_defaults
from workspace_mcp_manager.errors import ManagerError
from workspace_mcp_manager.maintenance import Maintenance


class ManagedMcpTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.paths = paths_for(self.home)
        self.manual = self.home / '.local/opt/coding-tools-mcp/bin/coding-tools-mcp'
        self.manual.parent.mkdir(parents=True)
        self.manual.write_text('manual')
        self.manual.chmod(0o755)

    def test_install_and_selection_are_explicit(self):
        parser = build_parser()
        self.assertEqual(parser.parse_args(['host', 'tools', 'mcp']).tool_action, 'mcp')
        choice = parser.parse_args(['instance', 'upgrade', 'preview', '--mcp',
                                    '--instance', 'one', '--instance', 'two'])
        self.assertEqual(choice.instance_ids, ['one', 'two'])
        self.assertTrue(choice.mcp)

    def test_bundled_inventory_guides_users_to_single_distribution(self):
        from workspace_mcp_manager.distribution_runtime import RuntimeDefaults
        release = self.home / 'release'
        binaries = (release / 'runtimes/coding-tools-mcp/bin/coding-tools-mcp',
                    release / 'runtimes/tunnel-client/tunnel-client')
        for path in binaries:
            path.parent.mkdir(parents=True)
            path.touch()
        defaults = RuntimeDefaults(release, *binaries)
        with patch('workspace_mcp_manager.distribution_runtime.runtime_defaults', return_value=defaults):
            items = ComponentInventory(self.paths).inspect()['components']
        for path in binaries:
            item = items[path.name]
            self.assertEqual(item['manual_commands'], 'workspace-mcp-manager-setup')
            row = next(row for row in item['installations'] if row['path'] == str(path))
            self.assertIn('bundled-default', row['sources'])

    def test_inventory_separates_qualified_and_upstream_versions(self):
        result = ComponentInventory(self.paths).inspect()['components']['coding-tools-mcp']
        self.assertIsNone(result['latest_stable'])
        self.assertEqual(result['qualified_version'], '0.5.0')
        self.assertTrue(result['patch_revision'])

    def provision(self, dest, *args, **kw):
        exe = dest / 'bin/coding-tools-mcp'
        exe.parent.mkdir()
        exe.write_text('#!/bin/sh\nexit 0\n')
        exe.chmod(0o755)
        return {'bin/coding-tools-mcp': hashlib.sha256(exe.read_bytes()).hexdigest()}

    def test_repeat_failure_patch_only_upgrade_and_reference_guard(self):
        from workspace_mcp_manager import managed_mcp as m
        self.assertEqual(runtime_defaults(self.paths).coding_tools_mcp, self.manual)
        with patch.object(m, '_provision', side_effect=self.provision) as provision, \
                patch.object(Maintenance, 'runtime_references', return_value={}) as refs:
            first = m.install(self.paths)
            old = Path(first['binary'])
            self.assertEqual(runtime_defaults(self.paths).coding_tools_mcp, old)
            self.assertFalse(m.install(self.paths)['changed'])
            self.assertEqual(provision.call_count, 1)
            refs.return_value = {'unit:old.service': str(old)}
            with patch.object(m, 'patch_revision', return_value='a' * 64):
                provision.side_effect = ValueError('patch mismatch')
                with self.assertRaises(ManagerError):
                    m.install(self.paths)
                self.assertEqual(runtime_defaults(self.paths).coding_tools_mcp, old)
                provision.side_effect = self.provision
                new = Path(m.install(self.paths)['binary'])
                self.assertNotEqual(new, old)
                self.assertTrue(old.exists())
                self.assertEqual(runtime_defaults(self.paths).coding_tools_mcp, new)
                with patch.object(m, 'patch_revision', return_value='b' * 64):
                    with self.assertRaises(ManagerError):
                        m.install(self.paths)
                self.assertTrue(new.exists())
                refs.return_value = {}
                self.assertFalse(m.install(self.paths)['changed'])
                self.assertFalse(old.exists())
                self.assertTrue(new.exists())
        self.assertEqual(self.manual.read_text(), 'manual')

    def test_unowned_or_symlinked_installation_cannot_be_removed(self):
        from workspace_mcp_manager import managed_mcp as m
        with patch.object(m, '_provision', side_effect=self.provision), \
                patch.object(Maintenance, 'runtime_references', return_value={}):
            binary = Path(m.install(self.paths)['binary'])
            root = binary.parents[2]
            (root / ('9' * 64)).symlink_to(self.manual.parents[1], target_is_directory=True)
            m.install(self.paths)
            self.assertTrue(self.manual.is_file())
            self.assertTrue((root / ('9' * 64)).is_symlink())

    def test_uv_uses_private_temporary_directory_and_leaves_no_partial_build(self):
        from workspace_mcp_manager import managed_mcp as m
        observed = []
        def fail(argv, *, env, **options):
            temp = Path(env['TMPDIR'])
            self.assertTrue(temp.is_relative_to(m.root(self.home)))
            self.assertEqual(temp.stat().st_mode & 0o777, 0o700)
            observed.append(temp)
            raise OSError("simulated download failure")
        with patch.object(subprocess, 'run', side_effect=fail), self.assertRaises(ManagerError):
            m.install(self.paths, uv=Path('/unused'))
        self.assertEqual(len(observed), 1)
        self.assertFalse(observed[0].exists())
        self.assertEqual(list(m.root(self.home).iterdir()), [])
        self.assertEqual(runtime_defaults(self.paths).coding_tools_mcp, self.manual)

    def test_cleanup_preserves_old_build_if_service_inspection_fails(self):
        from workspace_mcp_manager import managed_mcp as m
        with patch.object(m, '_provision', side_effect=self.provision):
            previous = Path(m.install(self.paths)['binary'])
            with patch.object(m, 'patch_revision', return_value='4' * 64), \
                    patch.object(Maintenance, 'runtime_references', side_effect=PermissionError('proc')):
                result = m.install(self.paths)
            self.assertIn('cleanup_deferred', result)
            self.assertTrue(previous.is_file())
            self.assertTrue(Path(result['binary']).is_file())

    def test_unowned_build_is_never_probed(self):
        from workspace_mcp_manager import managed_mcp as m
        with patch.object(m, '_provision', side_effect=self.provision):
            m.install(self.paths)
            unowned = m.root(self.home) / ('7' * 64)
            unowned.mkdir()
            with patch.object(Maintenance, 'runtime_references') as inspect:
                self.assertIn('cleanup_deferred', m.install(self.paths))
                inspect.assert_not_called()
            self.assertTrue(unowned.exists())

    def test_unreadable_same_account_process_blocks_cleanup(self):
        from workspace_mcp_manager.maintenance import MaintenanceError
        service = Maintenance(self.home, self.home / '.local')
        process = self.home / '321'
        process.mkdir()
        with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, '', '')), \
                patch.object(Path, 'iterdir', return_value=iter([process])), \
                patch.object(Path, 'read_bytes', side_effect=PermissionError('cmdline')), \
                self.assertRaisesRegex(MaintenanceError, 'process 321 cmdline'):
            service.runtime_references({}, ['/managed/old'], require_complete=True)

    @unittest.skipUnless(os.environ.get('WMM_WHEELHOUSE'), 'requires the two locked wheels')
    def test_mismatched_patch_does_not_switch_default(self):
        from workspace_mcp_manager import managed_mcp as m
        wheelhouse = Path(os.environ['WMM_WHEELHOUSE']).resolve()
        uv = Path(shutil.which('uv') or '/missing')
        invalid = self.home / 'invalid.patch'
        invalid.write_text('unexpected upstream changes')
        with patch.object(m, 'PATCHES', (invalid,)), self.assertRaises(ManagerError):
            m.install(self.paths, uv=uv, wheelhouse=wheelhouse)
        self.assertEqual(runtime_defaults(self.paths).coding_tools_mcp, self.manual)
        self.assertEqual(list(m.root(self.home).iterdir()), [])

    @unittest.skipUnless(os.environ.get('WMM_WHEELHOUSE'), 'requires the two locked wheels')
    def test_real_wheel_and_venv(self):
        from workspace_mcp_manager import managed_mcp as m
        wheelhouse = Path(os.environ['WMM_WHEELHOUSE']).resolve()
        uv = Path(shutil.which('uv') or '/missing')
        result = m.install(self.paths, uv=uv, wheelhouse=wheelhouse)
        binary = Path(result['binary'])
        self.assertTrue(binary.is_file())
        self.assertFalse(m.install(self.paths, uv=uv, wheelhouse=wheelhouse)['changed'])
        subprocess.run([binary, '--help'], check=True, stdout=subprocess.DEVNULL)
        subprocess.run([binary.parent / 'python', '-I', str(Path(__file__).with_name('verify_mcp.py'))],
                       check=True, timeout=60)
        self.assertEqual(self.manual.read_text(), 'manual')
        self.assertEqual(ComponentInventory(self.paths).inspect()['components']['coding-tools-mcp']
                         ['qualified_version'], result['version'])
        server = next(binary.parents[1].glob("lib/python*/site-packages/coding_tools_mcp/server.py"))
        server.write_text('# changed')
        with self.assertRaises(ManagerError):
            m.managed_binary(self.home, qualified=True)
        with self.assertRaises(ManagerError):
            runtime_defaults(self.paths)
