"""Run inside a freshly provisioned Coding Tools MCP environment."""
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

if Path(__file__).parent.name == "distribution":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtimes/coding-tools-mcp/site-packages"))

from coding_tools_mcp import server
from coding_tools_mcp.tool_results import render_tool_text


POSTGRES = r"""
import os, signal, subprocess, tempfile, time
from pathlib import Path

# Own all paths and the postmaster process. Never use a default database endpoint.
for key in list(os.environ):
    if key.startswith('PG'):
        del os.environ[key]
user = subprocess.check_output(['id', '-un'], text=True).strip()
assert int(subprocess.check_output(['id', '-u', user])) == os.geteuid()
versions = subprocess.check_output(['dpkg-query', '-W', 'postgresql-17', 'postgresql-client-17'], text=True)
assert len(versions.splitlines()) == 2
for path, flags in ((sibling, os.O_RDONLY), (sibling, os.O_WRONLY), ('/etc', os.O_RDONLY),
                    ('/var/lib/dpkg', os.O_RDONLY), ('/tmp', os.O_RDONLY)):
    try:
        os.close(os.open(path, flags))
    except PermissionError:
        continue
    raise AssertionError('Unexpected access to ' + path)
bindir = Path('/usr/lib/postgresql/17/bin')
with tempfile.TemporaryDirectory(prefix='pg', dir=os.environ['TMPDIR']) as name:
    tmp = Path(name)
    assert tmp.resolve().is_relative_to('/tmp') and tmp.stat().st_mode & 0o777 == 0o700
    data = tmp / 'data'
    subprocess.run([bindir / 'initdb', '-D', data, '--no-locale', '-E', 'UTF8', '--auth-local=trust',
                    '--auth-host=reject'], check=True, stdout=subprocess.DEVNULL, timeout=45)
    with (tmp / 'postgres.log').open('w') as log:
        proc = subprocess.Popen([bindir / 'postgres', '-D', data, '-h', '', '-k', tmp, '-p', '55432',
                                 '-c', 'dynamic_shared_memory_type=mmap'], stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and proc.poll() is None:
                result = subprocess.run([bindir / 'psql', '-XAtqw', '-h', tmp, '-p', '55432', '-U', user,
                    '-d', 'postgres', '-c', "SELECT 42, inet_client_addr() IS NULL, current_setting('listen_addresses') = ''"],
                    text=True, capture_output=True, timeout=4)
                if result.returncode == 0:
                    assert result.stdout.strip() == '42|t|t', result.stdout
                    break
                time.sleep(.2)
            else:
                raise RuntimeError((tmp / 'postgres.log').read_text()[-1500:])
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise
        assert proc.returncode == 0 and not (data / 'postmaster.pid').exists()
assert not tmp.exists()
print(versions.strip())
print('UID round trip, restricted siblings, private temp, socket-only SELECT 42, shutdown and cleanup passed')
"""


class RuntimeTests(unittest.TestCase):
    def runtime(self, mode="trusted"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        runtime = server.Runtime(Path(tmp.name), permission_mode=mode)
        self.addCleanup(runtime.close)
        return runtime

    def test_landlock_helper_disables_bytecode(self):
        argv = server.landlock_exec_argv(42, 'true')
        self.assertTrue(any('B' in arg for arg in argv[1:] if arg.startswith('-')))

    def test_retention_and_diagnostics(self):
        self.assertEqual(server.COMPLETED_COMMAND_TTL_SECONDS, 3600)
        self.assertEqual(server.MAX_RETAINED_OUTPUT_COMMANDS, 32)
        self.assertEqual(server.MAX_RUNTIME_OUTPUT_BYTES, 16 * 1024 * 1024)
        runtime = self.runtime()
        report = runtime.check_exec_environment({})
        self.assertEqual(report["workspace_mutation_policy"]["enforced_by"], "not_applicable")
        self.assertEqual(set(report["toolchain"]["tools"]),
                         {"node", "npm", "python3", "cmake", "nvcc", "trtexec", "tegrastats"})
        for enabled, label in ((True, "enabled"), (False, "available but disabled")):
            text = render_tool_text("check_exec_environment",
                                    dict(report, landlock_enabled=enabled, landlock_abi=5), is_error=False)
            self.assertIn("Landlock: " + label, text)
        with self.assertRaises(server.ToolFailure) as denial:
            runtime._check_command_paths("cat /etc/passwd")
        self.assertEqual(server.permission_failure_diagnostics(denial.exception)[0]["code"],
                         "WORKSPACE_PATH_DENIED")

    def test_trusted_only_file_rules(self):
        expected = {p: server.LANDLOCK_ACCESS_FS_READ_FILE for p in (
            "/etc/passwd", "/var/lib/dpkg/status", "/var/lib/dpkg/triggers/File",
            "/var/lib/dpkg/triggers/Unincorp")}
        expected["/var/lib/dpkg/updates"] = server.LANDLOCK_ACCESS_FS_READ_DIR
        for mode in ("safe", "trusted"):
            runtime = self.runtime(mode)
            with (self.subTest(mode=mode), patch.object(server, "landlock_abi_version", return_value=6),
                  patch.object(server, "libc_syscall", return_value=42),
                  patch.object(server, "add_landlock_path") as add,
                  patch.object(server, "landlock_exec_argv", side_effect=RuntimeError("before spawn"))):
                with self.assertRaisesRegex(RuntimeError, "before spawn"):
                    runtime.exec_command({"cmd": "id -un"})
                rules = {str(c.args[1]): c.args[2] for c in add.call_args_list}
                self.assertFalse(set(rules) & {"/", "/etc", "/etc/shadow", "/tmp", "/var", "/var/lib",
                                               "/var/lib/dpkg", "/var/lib/dpkg/triggers"})
                actual = {p: v for p, v in rules.items() if p in expected or p.startswith("/var/lib/dpkg/")}
                self.assertEqual(actual, expected if mode == "trusted" else {})

    def test_no_redirect_or_directory_substitution(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server, "libc_syscall") as syscall:
            regular = Path(tmp) / "regular"
            regular.touch()
            link = Path(tmp) / "link"
            link.symlink_to(regular)
            for target in (Path(tmp), link, Path(tmp) / "missing"):
                server.add_landlock_path(42, target, server.LANDLOCK_ACCESS_FS_READ_FILE,
                                         required=False, expected_type=stat.S_IFREG)
            syscall.assert_not_called()

    @unittest.skipUnless("--postgres" in sys.argv, "explicit PostgreSQL qualification only")
    def test_postgresql_through_trusted_exec(self):
        runtime = self.runtime()
        self.assertTrue(runtime.check_exec_environment({})["landlock_enabled"], "Landlock required")
        with tempfile.TemporaryDirectory() as other:
            sibling = Path(other) / "unrelated"
            sibling.write_text("must remain private")
            result = runtime.exec_command({
                "cmd": "python3 -I -S -B -", "stdin": f"sibling={str(sibling)!r}\n" + POSTGRES,
                "timeout_ms": 120000, "yield_time_ms": 30000, "verbosity": "full",
            })
            while result.get("status") == "running":
                result = runtime.write_stdin({"command_id": result["command_id"], "chars": "",
                                              "yield_time_ms": 10000, "verbosity": "full"})
            self.assertEqual(result["exit_code"], 0, result)
            self.assertEqual(sibling.read_text(), "must remain private")
            print(result.get("stdout", ""))


if __name__ == "__main__":
    unittest.main(argv=[arg for arg in sys.argv if arg != "--postgres"])
