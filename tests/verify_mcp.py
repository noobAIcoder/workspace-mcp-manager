"""Run inside a freshly provisioned Coding Tools MCP environment."""
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from coding_tools_mcp import server
from coding_tools_mcp.tool_results import render_tool_text


class RuntimeTests(unittest.TestCase):
    def runtime(self, mode="trusted"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        runtime = server.Runtime(Path(tmp.name), permission_mode=mode)
        self.addCleanup(runtime.close)
        return runtime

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


if __name__ == "__main__":
    unittest.main()
