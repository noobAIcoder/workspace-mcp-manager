from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install.sh"
BOOTSTRAP = ROOT / "bootstrap.sh"

A_COMMIT = "a" * 40
B_COMMIT = "b" * 40
STDLIB = f"lib/python{sys.version_info.major}.{sys.version_info.minor}"
TUNNEL_IDENTITY = (
    "0.0.15+a390c168ff1b2d14e73a95991c186c6aba3ff5a0 "
    "(git sha: a390c168ff1b2d14e73a95991c186c6aba3ff5a0)"
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def add_tar_file(archive: tarfile.TarFile, name: str, body: bytes, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(body)
    info.mode = mode
    archive.addfile(info, io.BytesIO(body))


def make_python_archive(path: Path) -> str:
    identity = subprocess.check_output([sys.executable, "--version"], text=True).strip()
    script = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f'export PYTHONPATH="${{0%/*}}/../{STDLIB}${{PYTHONPATH:+:$PYTHONPATH}}"\n'
        f"exec {shlex_quote(sys.executable)} \"$@\"\n"
    ).encode()
    with tarfile.open(path, "w:gz") as archive:
        add_tar_file(archive, "python/bin/python3", script, 0o755)
        # A real release contains its own standard library. Archive validation
        # first imports this module during the next installed upgrade.
        add_tar_file(archive, f"python/{STDLIB}/tarfile.py", Path(tarfile.__file__).read_bytes())
    return identity


def shlex_quote(value: str) -> str:
    import shlex

    return shlex.quote(value)


def make_uv_archive(path: Path, arch="x86_64") -> None:
    uv_script = r'''#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-}" == "--version" ]]; then
  printf 'uv 0.12.3\n'
  exit 0
fi
if [[ "${1:-}" != "pip" || "${2:-}" != "install" ]]; then
  printf 'fake uv: unsupported argv: %s\n' "$*" >&2
  exit 90
fi
target=""
args=("$@")
for ((i=0; i<${#args[@]}; i++)); do
  if [[ "${args[$i]}" == "--target" ]]; then
    target=${args[$((i+1))]}
    break
  fi
done
[[ -n "$target" ]] || { echo 'fake uv: missing --target' >&2; exit 91; }
if [[ "$target" == *"tui-runtime/site-packages" ]]; then
  mkdir -p "$target/textual"
  printf "__version__ = '8.2.8'\n" > "$target/textual/__init__.py"
  exit 0
fi
if [[ "$target" == *"runtimes/coding-tools-mcp/site-packages" ]]; then
  mkdir -p "$target/coding_tools_mcp" "$target/coding_tools_mcp-0.5.0.dist-info"
  printf '' > "$target/coding_tools_mcp/__init__.py"
  cat > "$target/coding_tools_mcp/server.py" <<'PY'
import argparse

def main():
    parser = argparse.ArgumentParser(prog="coding-tools-mcp")
    parser.parse_args()
    return 0
PY
  cat > "$target/coding_tools_mcp-0.5.0.dist-info/METADATA" <<'EOF'
Metadata-Version: 2.1
Name: coding-tools-mcp
Version: 0.5.0
EOF
  printf 'fixture_0.py,,\nfixture_1.py,,\nfixture_2.py,,\n' > "$target/coding_tools_mcp-0.5.0.dist-info/RECORD"
  exit 0
fi
printf 'fake uv: unknown target: %s\n' "$target" >&2
exit 92
'''
    uvx_script = "#!/usr/bin/env bash\nset -euo pipefail\nprintf 'uvx 0.12.3\\n'\n"
    with tarfile.open(path, "w:gz") as archive:
        directory = tarfile.TarInfo(f"uv-{arch}-unknown-linux-gnu")
        directory.type = tarfile.DIRTYPE; directory.mode = 0o755
        archive.addfile(directory)
        add_tar_file(archive, f"uv-{arch}-unknown-linux-gnu/uv", uv_script.encode(), 0o755)
        add_tar_file(archive, f"uv-{arch}-unknown-linux-gnu/uvx", uvx_script.encode(), 0o755)


def make_tunnel_archive(path: Path, arch="amd64") -> None:
    tunnel = f"#!/usr/bin/env bash\nset -euo pipefail\nif [[ \"${{1:-}}\" == \"--version\" ]]; then printf '%s\\n' {shlex_quote(TUNNEL_IDENTITY)}; exit 0; fi\nexit 0\n"
    cloudflared = "#!/usr/bin/env bash\nexit 0\n"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, body, mode in (
            ("tunnel-client", tunnel.encode(), 0o755),
            ("cloudflared", cloudflared.encode(), 0o755),
            ("cloudflared-manifest.json", b"{}\n", 0o644),
            ("LICENSE", b"qualification fixture\n", 0o644),
            ("NOTICE", b"fixture\n", 0o644),
            (f"tunnel-client-v0.0.15-linux-{arch}-licenses.txt", b"fixture\n", 0o644),
            (f"tunnel-client-v0.0.15-linux-{arch}.spdx.json", b"{}\n", 0o644),
        ):
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            archive.writestr(info, body)


class DistributionFixture:
    def __init__(self, root: Path, *, commit: str = A_COMMIT, arch="x86_64", os_version=None) -> None:
        self.arch = arch
        self.os_version = os_version or ("22.04" if arch == "aarch64" else "24.04")
        self.root = root
        self.repo = root / "repo"
        self.artifacts = root / "artifacts"
        self.home = root / "home"
        self.prefix = self.home / ".local"
        self.commit = commit
        self.artifacts.mkdir(parents=True)
        self._build_artifacts()
        self._build_repo()
        self.host_bin = self.root / 'host-bin'
        self.host_bin.mkdir()
        write_executable(self.host_bin / 'uname', '#!/bin/sh\ncase "$1" in -m) echo ' + self.arch + ';; -r) echo ' + ('6.6-native' if self.arch == 'aarch64' else '6.6-microsoft-standard-WSL2') + ';; *) exec /usr/bin/uname "$@";; esac\n')
        write_executable(self.host_bin / 'grep', '#!/bin/sh\ncase "$*" in *"^ID="*"/etc/os-release") echo ID=ubuntu;; *"^VERSION_ID="*"/etc/os-release") echo VERSION_ID=' + self.os_version + ';; *) exec /usr/bin/grep "$@";; esac\n')
        write_executable(self.host_bin / 'systemctl', '#!/bin/sh\nif [ "$1 $2" = "--user list-units" ]; then exit 0; elif [ "$1 $2" = "--user is-active" ]; then exit 3; elif [ "$*" = "--user show-environment" ]; then printf "HOME=%s\\n" "$HOME"; else echo "fixture rejects service operations" >&2; exit 91; fi\n')

    def _build_artifacts(self) -> None:
        self.python_archive = self.artifacts / "python-test.tar.gz"
        self.python_identity = make_python_archive(self.python_archive)
        self.uv_archive = self.artifacts / "uv-test.tar.gz"
        make_uv_archive(self.uv_archive, self.arch)
        self.coding_wheel = self.artifacts / "coding_tools_mcp-0.5.0-py3-none-any.whl"
        self.coding_wheel.write_bytes(b"qualification coding-tools wheel\n")
        self.pyjwt_wheel = self.artifacts / "PyJWT-2.10.1-py3-none-any.whl"
        self.pyjwt_wheel.write_bytes(b"qualification pyjwt wheel\n")
        self.tunnel_archive = self.artifacts / "tunnel-test.zip"
        make_tunnel_archive(self.tunnel_archive, "arm64" if self.arch == "aarch64" else "amd64")

    def _build_repo(self) -> None:
        self.repo.mkdir(parents=True)
        shutil.copytree(ROOT / "src", self.repo / "src", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(ROOT / "pyproject.toml", self.repo / "pyproject.toml")
        shutil.copy2(ROOT / "requirements-tui.lock", self.repo / "requirements-tui.lock")
        setup = (ROOT / "bootstrap.sh").read_text()
        (self.repo / "bootstrap.sh").write_text(setup.replace("setup_supported_host() {", "setup_supported_host() { return 0;"))
        (self.repo / "scripts").mkdir()
        for name in ("install.sh", "install_toolkit.sh", "upgrade.sh", "bootstrap-python.sh", "lock_validate.py"):
            shutil.copy2(ROOT / "scripts" / name, self.repo / "scripts" / name)

        coding_lock = (
            "coding-tools-mcp==0.5.0 \\\n"
            f"    --hash=sha256:{sha256(self.coding_wheel)}\n"
            "PyJWT==2.10.1 \\\n"
            f"    --hash=sha256:{sha256(self.pyjwt_wheel)}\n"
        )
        (self.repo / "requirements-coding-tools.lock").write_text(coding_lock, encoding="utf-8")
        coding_lock_sha = hashlib.sha256(coding_lock.encode()).hexdigest()
        lock = {
            "schema_version": 1,
            "platform": "linux",
            "architecture": self.arch,
            "components": {
                "python": {
                    "version": self.python_identity.removeprefix("Python "),
                    "source_kind": "github_release_asset",
                    "source_identity": "qualification/python-test.tar.gz",
                    "acquisition_location": "https://qualification.invalid/python-test.tar.gz",
                    "sha256": sha256(self.python_archive),
                    "platform": "linux",
                    "architecture": self.arch,
                    "dependency_lock_identity": None,
                    "dependencies": [],
                    "validator_id": "cpython-3.12",
                    "expected_observable_identity": self.python_identity,
                },
                "uv": {
                    "version": "0.12.3",
                    "source_kind": "github_release_asset",
                    "source_identity": "qualification/uv-test.tar.gz",
                    "acquisition_location": "https://qualification.invalid/uv-test.tar.gz",
                    "sha256": sha256(self.uv_archive),
                    "platform": "linux",
                    "architecture": self.arch,
                    "dependency_lock_identity": None,
                    "dependencies": [],
                    "validator_id": "uv-cli",
                    "expected_observable_identity": "uv 0.12.3",
                },
                "coding_tools_mcp": {
                    "version": "0.5.0",
                    "source_kind": "pypi_wheel",
                    "source_identity": "qualification/coding_tools_mcp-0.5.0-py3-none-any.whl",
                    "acquisition_location": "https://qualification.invalid/coding_tools_mcp-0.5.0-py3-none-any.whl",
                    "sha256": sha256(self.coding_wheel),
                    "platform": "linux",
                    "architecture": self.arch,
                    "dependency_lock_identity": f"requirements-coding-tools.lock@sha256:{coding_lock_sha}",
                    "dependencies": [
                        {
                            "name": "PyJWT",
                            "version": "2.10.1",
                            "source_identity": "qualification/PyJWT-2.10.1-py3-none-any.whl",
                            "acquisition_location": "https://qualification.invalid/PyJWT-2.10.1-py3-none-any.whl",
                            "sha256": sha256(self.pyjwt_wheel),
                        }
                    ],
                    "validator_id": "coding-tools-mcp-0.5",
                    "expected_observable_identity": "0.5.0",
                },
                "tunnel_client": {
                    "version": "0.0.15",
                    "source_kind": "github_release_asset",
                    "source_identity": "qualification/tunnel-test.zip",
                    "acquisition_location": "https://qualification.invalid/tunnel-test.zip",
                    "sha256": sha256(self.tunnel_archive),
                    "platform": "linux",
                    "architecture": self.arch,
                    "dependency_lock_identity": None,
                    "dependencies": [],
                    "validator_id": "tunnel-client-0.0.15",
                    "expected_observable_identity": TUNNEL_IDENTITY,
                },
            },
        }
        # Exercise the production patcher with small deterministic patch fixtures.
        package = self.repo / "src/workspace_mcp_manager"
        outputs = {}
        for i, patch in enumerate(sorted((package / "patches").glob("*.patch"))):
            name = f"fixture_{i}.py"
            patch.write_text(f"--- /dev/null\n+++ b/{name}\n@@ -0,0 +1 @@\n+# {i}\n")
            outputs[name] = hashlib.sha256(f"# {i}\n".encode()).hexdigest()
        with (package / "managed_mcp.py").open("a") as module:
            module.write(f"\nOUTPUTS = {outputs!r}\n")
        (self.repo / "tests").mkdir()
        shutil.copy2(ROOT / "tests/verify_mcp.py", self.repo / "tests")
        (self.repo / "install-versions.lock").write_text(
            json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    def args(self, *extra: str, commit: str | None = None) -> list[str]:
        return [
            "bash",
            str(self.repo / "scripts/install.sh"),
            "--qualification",
            "--repo",
            str(self.repo),
            "--account-home",
            str(self.home),
            "--prefix",
            str(self.prefix),
            "--repository",
            "https://qualification.invalid/workspace-mcp-manager.git",
            "--release-ref",
            "refs/heads/main",
            "--release-commit",
            commit or self.commit,
            "--qualification-artifact-dir",
            str(self.artifacts),
            *extra,
        ]

    def run(self, *extra: str, commit: str | None = None, timeout: int = 60) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["HOME"] = str(self.home)
        env["PATH"] = str(self.host_bin) + os.pathsep + env["PATH"]
        return subprocess.run(
            self.args(*extra, commit=commit),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
            env=env,
            timeout=timeout,
        )

    def recover(self) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["HOME"] = str(self.home)
        env["PATH"] = str(self.host_bin) + os.pathsep + env["PATH"]
        return subprocess.run(
            [
                "bash",
                str(self.repo / "scripts/install.sh"),
                "--recover-only",
                "--account-home",
                str(self.home),
                "--prefix",
                str(self.prefix),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
            env=env,
            timeout=30,
        )

    @property
    def current(self) -> Path:
        return self.prefix / "lib/workspace-mcp-manager/current"

    def current_target(self) -> str | None:
        return os.readlink(self.current) if self.current.is_symlink() else None

    def create_recognized_predecessor(self) -> Path:
        predecessor_id = "c" * 64
        root = self.prefix / "lib/workspace-mcp-manager"
        release = root / "releases" / predecessor_id
        (release / "src/workspace_mcp_manager").mkdir(parents=True)
        (release / "requirements-tui.lock").write_text("# predecessor\n", encoding="utf-8")
        (release / "install.json").write_text('{"schema_version":2}\n', encoding="utf-8")
        (release / "tui-runtime/site-packages/textual").mkdir(parents=True)
        for name in ("workspace-mcp-manager", "workspace-mcp-manager-tui", "workspace-mcp-reboot"):
            write_executable(release / "bin" / name, "#!/usr/bin/env bash\nexit 0\n")
        root.mkdir(parents=True, exist_ok=True)
        (root / "current").symlink_to(Path("releases") / predecessor_id)
        (self.prefix / "bin").mkdir(parents=True, exist_ok=True)
        for name in ("workspace-mcp-manager", "workspace-mcp-manager-tui", "workspace-mcp-reboot"):
            (self.prefix / "bin" / name).symlink_to(
                Path("../lib/workspace-mcp-manager/current/bin") / name
            )
        return release

    def write_release_a_declaration(self) -> tuple[Path, bytes]:
        # External runtimes are deliberately outside the immutable manager
        # distribution. Existing instance declarations must retain these paths.
        mcp = self.home / ".local/opt/coding-tools-mcp/bin/coding-tools-mcp"
        tunnel = self.home / ".local/opt/tunnel-client/tunnel-client"
        write_executable(mcp, "#!/bin/sh\nexit 0\n")
        write_executable(tunnel, "#!/bin/sh\nexit 0\n")
        data = json.loads((ROOT / "examples/manager.json").read_text(encoding="utf-8"))
        data["workspace_path"] = str(self.repo)
        data["mcp"]["binary"] = str(mcp)
        data["tunnel"]["binary"] = str(tunnel)
        registry = self.home / ".config/workspace-mcp-manager/instances"
        registry.mkdir(parents=True, exist_ok=True)
        declaration = registry / "manager.json"
        body = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode()
        declaration.write_bytes(body)
        return declaration, body


def snapshot_tree(path: Path) -> dict[str, tuple[str, str, int, int]]:
    result: dict[str, tuple[str, str, int, int]] = {}
    if not path.exists() and not path.is_symlink():
        return result
    roots = [path]
    while roots:
        current = roots.pop()
        rel = "." if current == path else current.relative_to(path).as_posix()
        st = current.lstat()
        mode = st.st_mode & 0o7777
        if current.is_symlink():
            result[rel] = ("symlink", os.readlink(current), mode, st.st_mtime_ns)
        elif current.is_dir():
            result[rel] = ("dir", "", mode, st.st_mtime_ns)
            roots.extend(sorted(current.iterdir(), reverse=True))
        elif current.is_file():
            result[rel] = ("file", sha256(current), mode, st.st_mtime_ns)
    return result


class DistributionInputTests(unittest.TestCase):
    def test_native_arm_distribution_stages_selected_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory), arch="aarch64")
            result = fixture.run()
            self.assertEqual(result.returncode, 0, result.stderr)
            staged = json.loads((fixture.prefix / "lib/workspace-mcp-manager/current/distribution/install-versions.lock").read_text())
            self.assertEqual(staged['architecture'], 'aarch64')

    def test_native_noble_arm_distribution_installs(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory), arch="aarch64", os_version="24.04")
            result = fixture.run()
            self.assertEqual(result.returncode, 0, result.stderr)
            staged = json.loads((fixture.prefix / "lib/workspace-mcp-manager/current/distribution/install-versions.lock").read_text())
            self.assertEqual(staged['architecture'], 'aarch64')

    def test_platform_locks_pin_all_components(self) -> None:
        for name in ("install-versions.lock", "install-versions.aarch64.lock"):
            with self.subTest(name=name):
                lock = json.loads((ROOT / name).read_text(encoding="utf-8"))
                self.assertEqual(set(lock["components"]), {"python", "uv", "coding_tools_mcp", "tunnel_client"})

    def test_repository_runtime_lock_is_consistent(self) -> None:
        script = INSTALLER.read_text()
        function = script[script.index("strict_lock_validate() {"):script.index("lock_get() {")]
        harness = "set -euo pipefail\ndie() { echo \"$*\" >&2; exit 1; }\n" + function + '\nstrict_lock_validate "$REPO/install-versions.lock"\n'
        result = subprocess.run(
            ["bash", "-c", harness],
            env={**os.environ, "BOOTSTRAP_PYTHON": sys.executable, "REPO": str(ROOT), "SCRIPT_DIR": str(ROOT / 'scripts')},
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_runtime_or_incompatible_patch_blocks_activation(self) -> None:
        for name in ("coding_wheel", "tunnel_archive", "patch"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                fixture = DistributionFixture(Path(directory))
                if name == "patch":
                    patch = fixture.repo / "src/workspace_mcp_manager/patches/landlock.patch"
                    patch.write_text(patch.read_text().replace("+# ", "+# changed "))
                else:
                    getattr(fixture, name).unlink()
                self.assertNotEqual(fixture.run().returncode, 0)
                self.assertFalse((fixture.prefix / "lib/workspace-mcp-manager/current").is_symlink())

    def test_valid_strict_lock_is_accepted_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            completed = fixture.run("--check")
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(completed.stdout)
            self.assertEqual(payload["ownership"], "absent")
            self.assertEqual(payload["candidate_distribution_id"], f"dist-{A_COMMIT}")
            self.assertEqual(payload["candidate_product_version"], "0.2.0")
            self.assertIsNone(payload["installed_product_version"])
            self.assertTrue(payload["install_required"])
            self.assertFalse(fixture.prefix.exists())

    def test_duplicate_key_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            lock = fixture.repo / "install-versions.lock"
            text = lock.read_text(encoding="utf-8")
            lock.write_text(text.replace("{", '{"schema_version": 1,', 1), encoding="utf-8")
            completed = fixture.run("--check")
            self.assertEqual(completed.returncode, 2)
            self.assertIn("lock validation failed", completed.stderr)

    def test_unknown_lock_field_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            lock = fixture.repo / "install-versions.lock"
            data = json.loads(lock.read_text(encoding="utf-8"))
            data["unexpected"] = True
            lock.write_text(json.dumps(data), encoding="utf-8")
            completed = fixture.run("--check")
            self.assertEqual(completed.returncode, 2)

    def test_lock_text_is_inert_data(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            marker = Path(directory) / "executed"
            lock = fixture.repo / "install-versions.lock"
            data = json.loads(lock.read_text(encoding="utf-8"))
            data["components"]["uv"]["source_identity"] = f"$(touch {marker})"
            lock.write_text(json.dumps(data), encoding="utf-8")
            completed = fixture.run("--check")
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertFalse(marker.exists())

    def test_wrong_platform_and_dependency_lock_mismatch_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            lock = fixture.repo / "install-versions.lock"
            data = json.loads(lock.read_text(encoding="utf-8"))
            data["components"]["uv"]["architecture"] = "arm64"
            lock.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(fixture.run("--check").returncode, 2)

            fixture = DistributionFixture(Path(directory) / "second")
            dep_lock = fixture.repo / "requirements-coding-tools.lock"
            dep_lock.write_text(dep_lock.read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
            self.assertEqual(fixture.run("--check").returncode, 2)


class DistributionTransactionTests(unittest.TestCase):
    def test_installed_setup_and_recovery_do_not_require_acquisition_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            installed = fixture.run()
            self.assertEqual(installed.returncode, 0, installed.stderr)
            shutil.rmtree(fixture.repo)
            env = {**os.environ, 'HOME': str(fixture.home),
                   'PATH': str(fixture.host_bin) + os.pathsep + os.environ['PATH']}
            setup = subprocess.run([str(fixture.prefix / 'bin/workspace-mcp-manager-setup'), '--interactive'],
                                   input='0\n', text=True, capture_output=True, env=env, timeout=30)
            self.assertEqual(setup.returncode, 0, setup.stderr)
            self.assertIn('is installed', setup.stdout)
            capsule = fixture.home / '.local/state/workspace-mcp-manager/setup-recovery'
            for name in ('bootstrap-python.sh', 'lock_validate.py'):
                self.assertTrue((capsule / name).is_file())
            recovery = subprocess.run(['bash', str(capsule / 'install.sh'), '--recover-only',
                                       '--account-home', str(fixture.home), '--prefix', str(fixture.prefix)],
                                      text=True, capture_output=True, env=env, timeout=30)
            self.assertEqual(recovery.returncode, 0, recovery.stderr)
            self.assertTrue(json.loads(recovery.stdout)['ok'])

    def test_clean_install_builds_complete_release_and_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            completed = fixture.run()
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(completed.stdout)
            self.assertEqual(payload["action"], "install")
            self.assertEqual(fixture.current_target(), f"releases/dist-{A_COMMIT}")
            release = fixture.prefix / f"lib/workspace-mcp-manager/releases/dist-{A_COMMIT}"
            for relative in (
                "bin/workspace-mcp-manager",
                "bin/workspace-mcp-manager-tui",
                "bin/workspace-mcp-reboot",
                "bin/workspace-mcp-manager-upgrade",
                "manager/src/workspace_mcp_manager/cli.py",
                "manager/requirements-coding-tools.lock",
                "manager/src/workspace_mcp_manager/managed_mcp.py",
                "manager/src/workspace_mcp_manager/patches/landlock.patch",
                "manager/src/workspace_mcp_manager/patches/diagnostics.patch",
                "manager/src/workspace_mcp_manager/patches/retention.patch",
                "manager/tui-runtime/site-packages/textual/__init__.py",
                "runtimes/python/bin/python3",
                "tools/uv/uv",
                "distribution/install.sh",
                "distribution/upgrade.sh",
                "distribution/bootstrap-python.sh",
                "distribution/lock_validate.py",
                "distribution/install-versions.lock",
                "install.json",
            ):
                self.assertTrue((release / relative).exists(), relative)
            data = json.loads((release / "install.json").read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], 3)
            self.assertRegex(data["components"]["coding_tools_mcp"]["patch_revision"], "^[a-f0-9]{64}$")
            self.assertEqual(set(data["components"]), {"python", "uv", "coding_tools_mcp", "tunnel_client"})
            for binary in ("coding-tools-mcp/bin/coding-tools-mcp", "tunnel-client/tunnel-client", "tunnel-client/cloudflared"):
                self.assertTrue(os.access(release / "runtimes" / binary, os.X_OK))
            self.assertTrue((release / "runtimes/coding-tools-mcp/site-packages/fixture_0.py").exists())
            self.assertTrue((release / "distribution/verify_mcp.py").exists())
            receipt = fixture.home / ".local/state/workspace-mcp-manager/distribution.json"
            self.assertTrue(receipt.is_file())
            evidence = json.loads(receipt.read_text(encoding="utf-8"))
            self.assertEqual(evidence["distribution_id"], f"dist-{A_COMMIT}")
            self.assertEqual(evidence["install_json_sha256"], sha256(release / "install.json"))
            for name in (
                "workspace-mcp-manager",
                "workspace-mcp-manager-tui",
                "workspace-mcp-reboot",
                "workspace-mcp-manager-upgrade",
            ):
                link = fixture.prefix / "bin" / name
                self.assertTrue(link.is_symlink())
                self.assertEqual(os.readlink(link), f"../lib/workspace-mcp-manager/current/bin/{name}")

    def test_same_release_reinstall_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            first = fixture.run()
            self.assertEqual(first.returncode, 0, first.stderr + first.stdout)
            receipt = fixture.home / ".local/state/workspace-mcp-manager/distribution.json"
            before = receipt.read_bytes()
            second = fixture.run()
            self.assertEqual(second.returncode, 0, second.stderr + second.stdout)
            self.assertEqual(json.loads(second.stdout)["action"], "noop")
            self.assertEqual(receipt.read_bytes(), before)

    def test_digest_failure_rolls_back_clean_install(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            fixture.python_archive.write_bytes(fixture.python_archive.read_bytes() + b"corrupt")
            completed = fixture.run()
            self.assertEqual(completed.returncode, 2)
            self.assertIn("artifact digest mismatch", completed.stderr)
            self.assertIsNone(fixture.current_target())
            self.assertFalse((fixture.prefix / "bin/workspace-mcp-manager").exists())
            self.assertFalse((fixture.home / ".local/state/workspace-mcp-manager/distribution-transaction.json").exists())

    def test_foreign_entrypoint_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            foreign = fixture.prefix / "bin/workspace-mcp-manager"
            foreign.parent.mkdir(parents=True)
            foreign.write_text("foreign\n", encoding="utf-8")
            completed = fixture.run()
            self.assertEqual(completed.returncode, 2)
            self.assertIn("foreign or ambiguous", completed.stderr)
            self.assertEqual(foreign.read_text(encoding="utf-8"), "foreign\n")

    def test_manifest_tamper_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            installed = fixture.run()
            self.assertEqual(installed.returncode, 0, installed.stderr)
            release = fixture.prefix / f"lib/workspace-mcp-manager/releases/dist-{A_COMMIT}"
            (release / "manager/src/workspace_mcp_manager/cli.py").write_text("tampered\n", encoding="utf-8")
            checked = fixture.run("--check")
            self.assertNotEqual(checked.returncode, 0)
            self.assertIn("foreign_or_ambiguous", checked.stdout)

    def test_three_upgrades_retire_each_previous_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            first = fixture.run()
            self.assertEqual(first.returncode, 0, first.stderr + first.stdout)
            checked = fixture.run("--check", commit=B_COMMIT)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            candidate = json.loads(checked.stdout)
            self.assertEqual(candidate["installed_product_version"], "0.2.0")
            self.assertEqual(candidate["candidate_product_version"], "0.2.0")
            self.assertTrue(candidate["upgrade_required"], "release identity determines upgrades even when product versions match")
            second = fixture.run("--upgrade", commit=B_COMMIT)
            self.assertEqual(second.returncode, 0, second.stderr + second.stdout)
            self.assertEqual(json.loads(second.stdout)["action"], "upgrade")
            self.assertEqual(fixture.current_target(), f"releases/dist-{B_COMMIT}")
            releases = fixture.prefix / "lib/workspace-mcp-manager/releases"
            for commit in (B_COMMIT, "d" * 40, "e" * 40):
                if commit != B_COMMIT:
                    result = fixture.run("--upgrade", commit=commit)
                    self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(list(releases.iterdir()), [fixture.current.resolve()])
                self.assertEqual(fixture.current.resolve().name, "dist-" + commit)
                for name, relative in (("coding-tools-mcp", "coding-tools-mcp/bin/coding-tools-mcp"),
                                       ("tunnel-client", "tunnel-client/tunnel-client")):
                    link = fixture.prefix / "bin" / name
                    self.assertIn("/current/", os.readlink(link))
                    self.assertEqual(link.resolve(strict=True), fixture.current.resolve() / "runtimes" / relative)
                checked = fixture.run("--check", commit=commit)
                self.assertTrue(json.loads(checked.stdout)["receipt_consistent"], checked.stderr)

    def test_legacy_setup_can_finish_using_its_python_before_retirement(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            # Predecessor menus invoke the candidate installer as a child,
            # then parse its result with their own immutable interpreter.
            (fixture.repo / 'bootstrap.sh').write_text("""#!/bin/bash
set -eu
bash "$@"
"$(dirname "$0")/../runtimes/python/bin/python3" --version
""")
            initial = fixture.run()
            self.assertEqual(initial.returncode, 0, initial.stderr + initial.stdout)
            previous = fixture.current.resolve()
            shutil.copy2(BOOTSTRAP, fixture.repo / 'bootstrap.sh')
            result = subprocess.run(['bash', previous / 'distribution/setup.sh',
                                     *fixture.args('--upgrade', commit=B_COMMIT)[1:]],
                                    env=dict(os.environ, HOME=str(fixture.home),
                                             PATH=str(fixture.host_bin) + os.pathsep + os.environ['PATH']),
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn('Python ', result.stdout)
            self.assertFalse(previous.exists(), result.stderr)
            self.assertIn('"stage": "verified"', result.stderr)

    def test_runtime_collision_blocks_activation_and_preserves_independent_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            command = fixture.prefix / "bin/tunnel-client"
            write_executable(command, "manual")
            self.assertNotEqual(fixture.run().returncode, 0)
            self.assertFalse(fixture.current.is_symlink())
            self.assertEqual(command.read_text(), "manual")

    def test_current_target_migrates_absent_without_deployment_and_retries_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            self.assertEqual(fixture.run().returncode, 0)
            declaration, before = fixture.write_release_a_declaration()
            data = json.loads(before)
            data["lifecycle"] = {"deployment": "absent", "runtime": "stopped"}
            declaration.write_text(json.dumps(data))
            previous = fixture.current.resolve()
            blocker = fixture.home / ".config/systemd/user/external.service"
            blocker.parent.mkdir(parents=True)
            blocker.write_text("ExecStart=" + str(previous / "bin/workspace-mcp-manager"))
            failed = fixture.run("--upgrade", commit=B_COMMIT)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(json.loads(failed.stdout)["stage"], "cleanup")
            self.assertTrue(previous.exists())
            self.assertEqual(fixture.current.resolve().name, "dist-" + B_COMMIT)
            # Simulate outstanding migration on the same target after interruption.
            declaration.write_text(json.dumps(data))
            blocker.unlink()
            retried = fixture.run("--upgrade", commit=B_COMMIT)
            self.assertEqual(retried.returncode, 0, retried.stderr + retried.stdout)
            self.assertFalse(previous.exists())
            for component in ("mcp", "tunnel"):
                self.assertTrue(Path(data[component]["binary"]).is_file())
                data[component]["binary"] = str((fixture.prefix / "bin" / (
                    "coding-tools-mcp" if component == "mcp" else "tunnel-client")).resolve())
            from workspace_mcp_manager.domain import DesiredInstance
            self.assertEqual(json.loads(declaration.read_text()), DesiredInstance.from_dict(data).to_dict())
            self.assertEqual(list(blocker.parent.iterdir()), [])

    def test_recognized_predecessor_preserved_in_backup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            predecessor = fixture.create_recognized_predecessor()
            before = snapshot_tree(predecessor)
            migrated = fixture.run()
            self.assertEqual(migrated.returncode, 0, migrated.stderr)
            self.assertEqual(json.loads(migrated.stdout)["action"], "migration")
            self.assertEqual(fixture.current_target(), f"releases/dist-{A_COMMIT}")
            self.assertFalse(predecessor.exists())
            backup = fixture.home / ".local/state/workspace-mcp-manager/backups"
            [saved] = backup.rglob(predecessor.name)
            self.assertEqual(snapshot_tree(saved), before)

    def test_recognized_predecessor_pre_and_postcommit_recovery(self) -> None:
        cases = (
            ("after_candidate_finalization", "previous_distribution", "c" * 64),
            ("after_current_commit", "committed_candidate", f"dist-{A_COMMIT}"),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, (failpoint, recovery_result, expected_name) in enumerate(cases):
                with self.subTest(failpoint=failpoint):
                    fixture = DistributionFixture(root / str(index))
                    predecessor = fixture.create_recognized_predecessor()
                    interrupted = fixture.run("--qualification-failpoint", failpoint)
                    self.assertLess(interrupted.returncode, 0)
                    recovered = fixture.recover()
                    self.assertEqual(recovered.returncode, 0, recovered.stderr)
                    self.assertEqual(json.loads(recovered.stdout)["recovery_result"], recovery_result)
                    self.assertEqual(Path(fixture.current_target() or "").name, expected_name)
                    self.assertTrue(predecessor.is_dir())

    def test_precommit_hard_interruption_recovers_a(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            self.assertEqual(fixture.run().returncode, 0)
            interrupted = fixture.run(
                "--upgrade",
                "--qualification-failpoint",
                "after_candidate_finalization",
                commit=B_COMMIT,
            )
            self.assertLess(interrupted.returncode, 0)
            self.assertEqual(fixture.current_target(), f"releases/dist-{A_COMMIT}")
            recovered = fixture.recover()
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertEqual(json.loads(recovered.stdout)["recovery_result"], "previous_distribution")
            self.assertEqual(fixture.current_target(), f"releases/dist-{A_COMMIT}")
            self.assertFalse((fixture.prefix / f"lib/workspace-mcp-manager/releases/dist-{B_COMMIT}").exists())

    def test_postcommit_hard_interruption_recovers_b(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            self.assertEqual(fixture.run().returncode, 0)
            interrupted = fixture.run(
                "--upgrade",
                "--qualification-failpoint",
                "after_current_commit",
                commit=B_COMMIT,
            )
            self.assertLess(interrupted.returncode, 0)
            self.assertEqual(fixture.current_target(), f"releases/dist-{B_COMMIT}")
            recovered = fixture.recover()
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertEqual(json.loads(recovered.stdout)["recovery_result"], "committed_candidate")
            self.assertEqual(fixture.current_target(), f"releases/dist-{B_COMMIT}")
            receipt = fixture.home / ".local/state/workspace-mcp-manager/distribution.json"
            self.assertEqual(json.loads(receipt.read_text(encoding="utf-8"))["distribution_id"], f"dist-{B_COMMIT}")

    def test_recover_old_setup_only_for_verified_unlisted_bytecode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            self.assertEqual(fixture.run().returncode, 0)
            declaration, before = fixture.write_release_a_declaration()
            old = fixture.current.resolve()
            setup = fixture.prefix / "bin/workspace-mcp-manager-setup"
            anchor = os.readlink(setup)
            state = fixture.prefix / "state/workspace-mcp-manager"
            receipt = state / "distribution.json"
            original_receipt = receipt.read_bytes()
            stopped = fixture.run("--upgrade", "--qualification-failpoint", "after_current_commit", commit=B_COMMIT)
            self.assertLess(stopped.returncode, 0)
            module = old / "runtimes/python" / STDLIB / "tarfile.py"
            cache = Path(py_compile.compile(str(module), doraise=True,
                         invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP))
            cached = cache.read_bytes()

            def blocked():
                self.assertNotEqual(fixture.recover().returncode, 0)
                self.assertTrue(cache.is_file())
                self.assertTrue((state / "distribution-transaction.json").is_file())

            setup.unlink()
            setup.symlink_to("/bin/true")
            blocked()
            self.assertEqual(os.readlink(setup), "/bin/true")
            setup.unlink()
            setup.symlink_to(anchor)
            receipt.write_text("{}")
            blocked()
            receipt.write_bytes(original_receipt)
            original = module.stat()
            module.chmod(original.st_mode ^ 0o100)
            blocked()
            module.chmod(original.st_mode)
            other = old / "unexpected"
            other.touch()
            blocked()
            other.unlink()
            cache.write_bytes(b"unrelated data")
            blocked()
            cache.write_bytes(cached)
            recovered = fixture.recover()
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertFalse(cache.exists())
            self.assertEqual([p.read_bytes() for p in state.rglob(cache.name)], [cached])
            self.assertEqual(declaration.read_bytes(), before)
            self.assertEqual(setup.resolve(), fixture.current.resolve() / "bin" / setup.name)
            self.assertFalse((state / "distribution-transaction.json").exists())
            self.assertEqual(json.loads(receipt.read_text())["distribution_id"], f"dist-{B_COMMIT}")
            self.assertEqual(fixture.recover().returncode, 0)

    def test_all_hard_interruption_boundaries_converge_deterministically(self) -> None:
        cases = (
            ("after_journal_persistence", A_COMMIT, "previous_distribution"),
            ("during_candidate_construction", A_COMMIT, "previous_distribution"),
            ("after_candidate_finalization", A_COMMIT, "previous_distribution"),
            ("after_receipt_preparation", A_COMMIT, "previous_distribution"),
            ("during_current_commit", A_COMMIT, "previous_distribution"),
            ("after_current_commit", B_COMMIT, "committed_candidate"),
            ("during_receipt_publication", B_COMMIT, "committed_candidate"),
            ("after_receipt_publication", B_COMMIT, "committed_candidate"),
            ("before_journal_resolution", B_COMMIT, "committed_candidate"),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, (failpoint, expected_commit, recovery_result) in enumerate(cases):
                with self.subTest(failpoint=failpoint):
                    fixture = DistributionFixture(root / str(index))
                    installed = fixture.run()
                    self.assertEqual(installed.returncode, 0, installed.stderr)
                    interrupted = fixture.run(
                        "--upgrade",
                        "--qualification-failpoint",
                        failpoint,
                        commit=B_COMMIT,
                    )
                    self.assertLess(interrupted.returncode, 0)
                    checked = fixture.run("--check", commit=B_COMMIT)
                    self.assertEqual(checked.returncode, 0, checked.stderr)
                    projection = json.loads(checked.stdout)
                    self.assertTrue(projection["recovery_required"])
                    self.assertEqual(projection["ownership"], "standalone_distribution")
                    recovered = fixture.recover()
                    self.assertEqual(recovered.returncode, 0, recovered.stderr)
                    self.assertEqual(json.loads(recovered.stdout)["recovery_result"], recovery_result)
                    self.assertEqual(fixture.current_target(), f"releases/dist-{expected_commit}")
                    self.assertFalse(
                        (fixture.home / ".local/state/workspace-mcp-manager/distribution-transaction.json").exists()
                    )

    def test_check_is_byte_and_metadata_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            installed = fixture.run()
            self.assertEqual(installed.returncode, 0, installed.stderr)
            # Force the check to import the installed declaration parser.
            fixture.write_release_a_declaration()
            before_prefix = snapshot_tree(fixture.prefix)
            before_state = snapshot_tree(fixture.home / ".local/state/workspace-mcp-manager")
            checked = fixture.run("--check")
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertEqual(json.loads(checked.stdout)["instance_count"], 1)
            self.assertEqual(snapshot_tree(fixture.prefix), before_prefix)
            self.assertEqual(snapshot_tree(fixture.home / ".local/state/workspace-mcp-manager"), before_state)

    def test_configure_failure_occurs_after_commit_and_does_not_roll_back(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            configured = fixture.run("--configure")
            self.assertEqual(configured.returncode, 2)
            self.assertEqual(fixture.current_target(), f"releases/dist-{A_COMMIT}")
            receipt = fixture.home / ".local/state/workspace-mcp-manager/distribution.json"
            self.assertTrue(receipt.is_file())
            self.assertFalse(
                (fixture.home / ".local/state/workspace-mcp-manager/distribution-transaction.json").exists()
            )

    def test_invalid_existing_declaration_prevents_activation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            registry = fixture.home / ".config/workspace-mcp-manager/instances"
            registry.mkdir(parents=True)
            declaration = registry / "broken.json"
            declaration.write_text('{"not":"valid"}\n', encoding="utf-8")
            before = declaration.read_bytes()
            completed = fixture.run()
            self.assertEqual(completed.returncode, 2)
            self.assertIsNone(fixture.current_target())
            self.assertEqual(declaration.read_bytes(), before)

    def test_distribution_mutation_lock_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = DistributionFixture(Path(directory))
            state = fixture.home / ".local/state/workspace-mcp-manager"
            state.mkdir(parents=True)
            lock_path = state / "distribution.lock"
            with lock_path.open("w") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                completed = fixture.run(timeout=15)
                self.assertEqual(completed.returncode, 2)
                self.assertIn("holds the account-level lock", completed.stderr)


class DistributionAcquisitionTests(unittest.TestCase):
    def _git_repository(self, root: Path) -> tuple[DistributionFixture, Path, Path]:
        fixture = DistributionFixture(root / "fixture")
        source = root / "source"
        shutil.copytree(fixture.repo, source)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=source, check=True)
        subprocess.run(["git", "add", "."], cwd=source, check=True)
        subprocess.run(
            ["git", "-c", "user.name=Qualification", "-c", "user.email=qualification@example.invalid", "commit", "-qm", "A"],
            cwd=source,
            check=True,
        )
        remote = root / "remote.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(source), str(remote)], check=True)
        return fixture, source, remote

    def test_bootstrap_establishes_exact_detached_git_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture, _source, remote = self._git_repository(root)
            home = root / "home"
            home.mkdir(parents=True)
            (home / ".gitconfig").write_text(
                '[url "file:///definitely-not-the-qualified-remote/"]\n\tinsteadOf = file://\n',
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["HOME"] = str(home)
            env["PATH"] = str(fixture.host_bin) + os.pathsep + env["PATH"]
            completed = subprocess.run(
                [
                    "bash",
                    str(BOOTSTRAP),
                    "--non-interactive",
                    "--qualification",
                    "--repository",
                    remote.as_uri(),
                    "--ref",
                    "refs/heads/main",
                    "--account-home",
                    str(home),
                    "--qualification-artifact-dir",
                    str(fixture.artifacts),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
                env=env,
                timeout=60,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(completed.stdout)
            remote_sha = subprocess.check_output(["git", "--git-dir", str(remote), "rev-parse", "refs/heads/main"], text=True).strip()
            self.assertEqual(payload["release_commit"], remote_sha)
            current = home / ".local/lib/workspace-mcp-manager/current"
            self.assertEqual(os.readlink(current), f"releases/dist-{remote_sha}")

    def test_installed_setup_migrates_serially_and_retries_only_remaining_instances(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture, source, remote = self._git_repository(root)
            home, prefix = fixture.home, fixture.prefix
            env = dict(os.environ, HOME=str(home), PATH=str(fixture.host_bin) + os.pathsep + os.environ['PATH'])
            options = ['--qualification', '--repository', remote.as_uri(), '--ref', 'refs/heads/main',
                       '--qualification-artifact-dir', str(fixture.artifacts)]

            def run(*args, answers=''):
                return subprocess.run([*args, *options], text=True, capture_output=True, input=answers,
                                      env=env, timeout=120)

            initial = run('bash', BOOTSTRAP, '--non-interactive')
            self.assertEqual(initial.returncode, 0, initial.stderr)
            previous = fixture.current.resolve()
            declaration, original = fixture.write_release_a_declaration()
            declaration.unlink()
            expected = {}
            for index in range(8):
                item = json.loads(original)
                name = 'instance-' + str(index)
                item['instance_id'] = name
                item['mcp']['port'] += index
                item['tunnel']['health_port'] += index
                if index == 7:
                    item['lifecycle']['runtime'] = 'stopped'
                (declaration.parent / (name + '.json')).write_text(json.dumps(item))
                expected[name] = item

            # Only replace host observation and service control in this disposable
            # candidate. Exercise real selection, review, journals and pruning.
            package = source / 'src/workspace_mcp_manager'
            with (package / 'paths.py').open('a') as out:
                out.write('\ndef current_account_home(): return Path.home()\n')
            with (package / 'operator_projection.py').open('a') as out:
                out.write("""
def fixture_view(self, desired):
    return {'ok': True, 'collision_result': {'clear': True}, 'errors': [],
            'proposed_plan': {'valid': True, 'operations': []},
            'plan_fingerprint': desired.fingerprint(), 'semantic_operations': []}
OperatorProjectionService.preview = fixture_view
""")
            with (package / 'lifecycle.py').open('a') as out:
                out.write("""
def fixture_apply(self, iid, *, action, **kwargs):
    desired = self.registry.get(iid)
    transition = 'rollback' if 'rollback' in action else desired.lifecycle.to_dict()['runtime']
    with (self.paths.account_home / 'events').open('a') as log:
        print(transition, iid, file=log)
    if iid == 'instance-3' and transition != 'rollback' and (self.paths.account_home / 'fail').exists():
        raise RuntimeError('simulated health failure')
    self._qualify(desired)
    return {'ok': True}
def fixture_check(self, desired):
    with (self.paths.account_home / 'events').open('a') as log:
        print('checked', desired.instance_id.value, file=log)
HostApplyService.apply = fixture_apply
HostApplyService._qualify = fixture_check
""")
            subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                            'commit', '-qam', 'fixture update'], cwd=source, check=True)
            subprocess.run(['git', 'push', '-q', remote.as_uri(), 'main:main'], cwd=source, check=True)
            setup = prefix / 'bin/workspace-mcp-manager-setup'
            (home / 'fail').touch()
            result = run(setup, '--interactive', answers='1\ny\n0\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.count('[y/N]'), 1, result.stdout)
            self.assertIn('Restart', result.stdout)
            self.assertIn(previous.name, result.stdout)
            self.assertNotEqual(fixture.current.resolve(), previous, result.stdout + result.stderr)
            self.assertTrue(previous.exists())
            events = home / 'events'
            self.assertEqual([s for s in events.read_text().splitlines() if not s.startswith('checked')],
                             [f'running instance-{n}' for n in range(4)] + ['rollback instance-3'])
            for iid in list(expected)[3:]:
                self.assertEqual(json.loads((declaration.parent / (iid + '.json')).read_text())['mcp'],
                                 expected[iid]['mcp'])
            (home / 'fail').unlink()
            result = run(setup, '--interactive', answers='1\ny\n0\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(previous.exists(), result.stderr + result.stdout)
            self.assertEqual([s for s in events.read_text().splitlines() if not s.startswith('checked')][5:],
                             [f'running instance-{n}' for n in range(3, 7)] + ['stopped instance-7'])
            from workspace_mcp_manager.domain import DesiredInstance
            for iid, item in expected.items():
                item['mcp']['binary'] = str((prefix / 'bin/coding-tools-mcp').resolve(strict=True))
                item['tunnel']['binary'] = str((prefix / 'bin/tunnel-client').resolve(strict=True))
                self.assertEqual(json.loads((declaration.parent / (iid + '.json')).read_text()),
                                 DesiredInstance.from_dict(item).to_dict())
            # Interrupt after the last durable completion and before journal
            # removal. Inspection must leave it for the installed command.
            state = home / '.local/state/workspace-mcp-manager'
            journal = state / 'instance-upgrade.json'
            [record] = [p for p in (state / 'backups').glob('instance-upgrade-*/result.json')
                        if json.loads(p.read_text())['status'] == 'completed']
            shutil.copy2(record, journal)
            check = subprocess.run(['bash', fixture.current / 'distribution/install.sh',
                                    '--check', '--account-home', home], env=env,
                                   capture_output=True, text=True, timeout=30)
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertTrue(json.loads(check.stdout)['recovery_required'])
            self.assertEqual(journal.read_bytes(), record.read_bytes())
            again = run(prefix / 'bin/workspace-mcp-manager-upgrade')
            self.assertEqual(again.returncode, 0, again.stderr + again.stdout)
            self.assertFalse(journal.exists())
            self.assertEqual(json.loads(again.stdout)['action'], 'noop')
            self.assertEqual(sum(not s.startswith('checked') for s in events.read_text().splitlines()), 10)

    def test_installed_upgrader_uses_newly_acquired_installer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture, source, remote = self._git_repository(root)
            home = root / "home"
            env = os.environ.copy()
            env["HOME"] = str(home)
            env["PATH"] = str(fixture.host_bin) + os.pathsep + env["PATH"]
            base = [
                "bash",
                str(BOOTSTRAP),
                "--non-interactive",
                "--qualification",
                "--repository",
                remote.as_uri(),
                "--ref",
                "refs/heads/main",
                "--account-home",
                str(home),
                "--qualification-artifact-dir",
                str(fixture.artifacts),
            ]
            first = subprocess.run(base, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False, env=env, timeout=60)
            self.assertEqual(first.returncode, 0, first.stderr + first.stdout)
            a_sha = json.loads(first.stdout)["release_commit"]

            marker = source / "qualification-b.txt"
            marker.write_text("B\n", encoding="utf-8")
            subprocess.run(["git", "add", "qualification-b.txt"], cwd=source, check=True)
            subprocess.run(
                ["git", "-c", "user.name=Qualification", "-c", "user.email=qualification@example.invalid", "commit", "-qm", "B"],
                cwd=source,
                check=True,
            )
            subprocess.run(["git", "push", "-q", remote.as_uri(), "main:main"], cwd=source, check=True)
            b_sha = subprocess.check_output(["git", "--git-dir", str(remote), "rev-parse", "refs/heads/main"], text=True).strip()
            self.assertNotEqual(a_sha, b_sha)

            upgrader = home / ".local/bin/workspace-mcp-manager-upgrade"
            previous = home / f".local/lib/workspace-mcp-manager/releases/dist-{a_sha}"
            env.pop("PYTHONDONTWRITEBYTECODE", None)
            env.pop("PYTHONPYCACHEPREFIX", None)
            upgraded = subprocess.run(
                [
                    str(upgrader),
                    "--qualification",
                    "--repository",
                    remote.as_uri(),
                    "--ref",
                    "refs/heads/main",
                    "--account-home",
                    str(home),
                    "--qualification-artifact-dir",
                    str(fixture.artifacts),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
                env=env,
                timeout=60,
            )
            self.assertEqual(upgraded.returncode, 0, upgraded.stderr)
            self.assertEqual(json.loads(upgraded.stdout)["release_commit"], b_sha)
            current = home / ".local/lib/workspace-mcp-manager/current"
            self.assertEqual(os.readlink(current), f"releases/dist-{b_sha}")
            self.assertFalse(previous.exists())
            self.assertEqual(os.readlink(home / ".local/bin/workspace-mcp-manager-setup"),
                             f"../lib/workspace-mcp-manager/releases/dist-{b_sha}/bin/workspace-mcp-manager-setup")
            receipt = json.loads((home / ".local/state/workspace-mcp-manager/distribution.json").read_text())
            self.assertEqual(receipt["distribution_id"], f"dist-{b_sha}")


if __name__ == "__main__":
    unittest.main()
