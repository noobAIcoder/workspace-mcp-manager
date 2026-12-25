"""The setup menu must review cleanup without installing another distribution."""
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ComponentUninstallWorkflowTests(unittest.TestCase):
    def run_cleanup(self, answer, *, blocked=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backend = root / "backend.sh"
            backend.write_text(r"""#!/usr/bin/env bash
set -eu
case "$1" in
  --maintenance-preview)
    test "$2" = prune
    if [[ -e blocked ]]; then echo blocked; exit 2; fi
    echo '{"ok":true,"action":"prune","candidates":["dist-old"],"managed_mcp":["previous-build"]}'
    ;;
  --maintenance-apply)
    test "$2" = --confirmation && test "$3" = PRUNE
    cat > review
    echo '{"ok":true,"action":"prune"}'
    ;;
  *) exit 2 ;;
esac
""")
            if blocked:
                (root / "blocked").touch()
            source = (ROOT / "bootstrap.sh").read_text()
            function = source[source.index("setup_prune_task() {"):source.index("setup_maintenance_task() {")]
            harness = """set -euo pipefail
pending=false
ownership=standalone_distribution
ACCOUNT_HOME="$PWD"
PREFIX="$PWD/.local"
backend="$PWD/backend.sh"
setup_inspect() { true; }
setup_result() { cat; }
setup_read() { read -r "$1"; }
""" + function + "\nsetup_prune_task\n"
            result = subprocess.run(["bash", "-c", harness], cwd=root, input=answer,
                                    text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            review = root / "review"
            return result.stdout, review.read_text() if review.is_file() else None

    def test_removes_only_on_exact_confirmation(self):
        output, review = self.run_cleanup("PRUNE\n")
        self.assertIn("dist-old", output)
        self.assertIn("previous-build", output)
        self.assertEqual(review, '{"ok":true,"action":"prune","candidates":["dist-old"],"managed_mcp":["previous-build"]}\n')

    def test_blank_wrong_word_or_eof_keeps_releases(self):
        for answer in ("\n", "yes\n", ""):
            with self.subTest(answer=answer):
                self.assertIsNone(self.run_cleanup(answer)[1])

    def test_failed_inspection_never_dispatches_removal(self):
        output, review = self.run_cleanup("PRUNE\n", blocked=True)
        self.assertIn("blocked", output)
        self.assertIsNone(review)
