#!/usr/bin/env bash
set -euo pipefail

PRODUCT_NAME="workspace-mcp-manager"
PRODUCTION_REPOSITORY="https://github.com/noobAIcoder/workspace-mcp-manager.git"
PRODUCTION_REF="refs/heads/release"
SUPPORTED_OS_ID="ubuntu"
SUPPORTED_OS_VERSION="24.04"
SUPPORTED_ARCH="x86_64"
MIN_BOOTSTRAP_PYTHON_MAJOR=3
MIN_BOOTSTRAP_PYTHON_MINOR=11
LOCK_TIMEOUT_SECONDS=5
JOURNAL_SCHEMA_VERSION=1
RECEIPT_SCHEMA_VERSION=1
INSTALL_SCHEMA_VERSION=3

die() {
  printf '%s installer: %s\n' "$PRODUCT_NAME" "$*" >&2
  exit 2
}

usage() {
  cat <<'EOF'
Usage: scripts/install.sh [options]

Modes:
  (default)              Install a new standalone distribution
  --upgrade              Upgrade an existing standalone distribution
  --recover-only         Recover unfinished local distribution state only
  --check                Read-only local/candidate inspection

Options:
  --maintenance-status   Read-only offline maintenance status
  --maintenance-preview ACTION  Preview rollback, uninstall or prune (JSON)
  --maintenance-apply    Apply a preview read from stdin
  --maintenance-target ID  Retained release for rollback
  --confirmation TEXT   Explicit maintenance confirmation
  --configure            Launch the installed TUI after a successful commit/NOOP
  --repo PATH            Source checkout (default: parent of scripts/)
  --account-home PATH    Target account home (default: $HOME)
  --prefix PATH          Install prefix (default: <account-home>/.local)
  --repository URL       Acquisition repository provenance
  --release-ref REF      Acquisition ref provenance
  --release-commit SHA   Exact acquired checkout commit

Qualification/development only:
  --qualification
  --qualification-artifact-dir PATH
  --qualification-failpoint NAME

Production repository/ref are fixed. Overrides are rejected unless
--qualification is explicit.
EOF
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || die "required command is unavailable: $1"
}

absolute_path() {
  realpath -m -- "$1"
}

is_sha256() {
  [[ "$1" =~ ^[0-9a-f]{64}$ ]]
}

is_git_sha() {
  [[ "$1" =~ ^[0-9a-f]{40}$ ]]
}

fsync_path() {
  local path=$1
  [[ -e "$path" || -L "$path" ]] || return 0
  "$BOOTSTRAP_PYTHON" - "$path" <<'PY'
import os
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
flags = os.O_RDONLY
if path.is_dir():
    flags |= getattr(os, "O_DIRECTORY", 0)
fd = os.open(path, flags)
try:
    os.fsync(fd)
finally:
    os.close(fd)
PY
}

fsync_tree() {
  local root=$1 python=$2
  "$python" - "$root" <<'PY'
import os
import pathlib
import stat
import sys

root = pathlib.Path(sys.argv[1])
directories = []
for base, dirs, files in os.walk(root, topdown=True, followlinks=False):
    base_path = pathlib.Path(base)
    directories.append(base_path)
    for name in files:
        path = base_path / name
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            raise SystemExit(f"candidate changed during fsync: {path}")
        if stat.S_ISREG(mode):
            fd = os.open(path, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
for path in reversed(directories):
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
PY
}

atomic_symlink() {
  local path=$1 target=$2
  local directory temporary
  directory=$(dirname -- "$path")
  mkdir -p -- "$directory"
  temporary="$directory/.${path##*/}.$$.$RANDOM.tmp"
  rm -f -- "$temporary"
  ln -s -- "$target" "$temporary"
  mv -Tf -- "$temporary" "$path"
  fsync_path "$directory"
}

atomic_file_from_stdin() {
  local path=$1 mode=$2
  local directory temporary
  directory=$(dirname -- "$path")
  mkdir -p -- "$directory"
  temporary=$(mktemp "$directory/.${path##*/}.XXXXXX.tmp")
  cat >"$temporary"
  chmod "$mode" "$temporary"
  fsync_path "$temporary"
  mv -Tf -- "$temporary" "$path"
  fsync_path "$directory"
}

bootstrap_python_check() {
  local minimum=11
  [[ "${MAINTENANCE:-}" != status && "${RECOVER_ONLY:-false}" != true ]] || minimum=10
  source "$SCRIPT_DIR/bootstrap-python.sh"
  select_bootstrap_python "$minimum" || die "Python 3.$minimum or newer is required; local checks never download runtimes"
  BOOTSTRAP_PYTHON="$WORKSPACE_MCP_BOOTSTRAP_PYTHON"
}

strict_lock_validate() {
  local lock=$1
  [[ -f "$lock" && ! -L "$lock" ]] || die "install-versions.lock is missing/not regular"
  local helper="$SCRIPT_DIR/lock_validate.py"
  [[ -f "$helper" ]] || helper="$REPO/scripts/lock_validate.py"
  "$BOOTSTRAP_PYTHON" "$helper" "$lock" "$REPO/requirements-coding-tools.lock" "${HOST_ARCH:-}" || die "install-versions.lock validation failed"
}

lock_get() {
  local component=$1 field=$2
  "$BOOTSTRAP_PYTHON" - "${INSTALL_LOCK:-$REPO/install-versions.lock}" "$component" "$field" <<'PY'
import json, sys
data=json.load(open(sys.argv[1], encoding="utf-8"))
value=data["components"][sys.argv[2]][sys.argv[3]]
if value is None:
    raise SystemExit(0)
if not isinstance(value, str):
    raise SystemExit("requested lock value is not scalar")
print(value)
PY
}

product_version() {
  "$BOOTSTRAP_PYTHON" - "$REPO/pyproject.toml" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    data=tomllib.load(handle)
value=data.get("project", {}).get("version")
if not isinstance(value, str) or not value:
    raise SystemExit("project.version is unavailable")
print(value)
PY
}

validate_candidate_source() {
  local required
  for required in \
    pyproject.toml \
    requirements-coding-tools.lock \
    requirements-tui.lock \
    install-versions.lock \
    scripts/install.sh \
    scripts/upgrade.sh \
    scripts/bootstrap-python.sh \
    scripts/lock_validate.py \
    tests/verify_mcp.py \
    bootstrap.sh \
    src/workspace_mcp_manager/maintenance.py \
    src/workspace_mcp_manager/upgrade_state.py; do
    [[ -f "$REPO/$required" && ! -L "$REPO/$required" ]] || die "candidate file is missing/not regular: $required"
  done
  [[ -d "$REPO/src/workspace_mcp_manager" && ! -L "$REPO/src/workspace_mcp_manager" ]] || die "candidate source package is missing/not regular"
  if find "$REPO/src/workspace_mcp_manager" -type l -print -quit | grep -q .; then
    die "candidate source package contains symlinks"
  fi
  if ! PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$REPO/src" "$BOOTSTRAP_PYTHON" -c \
      'from workspace_mcp_manager.cli import build_parser; from workspace_mcp_manager.domain import DesiredInstance; build_parser()' \
      >/dev/null 2>&1; then
    die "candidate manager source validation failed"
  fi
}

manager_source_digest() {
  "$BOOTSTRAP_PYTHON" - "$REPO" <<'PY'
import hashlib, pathlib, sys
root=pathlib.Path(sys.argv[1])
paths=[root/"pyproject.toml", root/"requirements-tui.lock", root/"requirements-coding-tools.lock"]
paths.extend(sorted((root/"src/workspace_mcp_manager").rglob("*.py")))
paths.extend(sorted((root/"src/workspace_mcp_manager/patches").glob("*.patch")))
h=hashlib.sha256()
for path in paths:
    rel=path.relative_to(root).as_posix().encode()
    body=path.read_bytes()
    h.update(len(rel).to_bytes(8,"big")); h.update(rel)
    h.update(len(body).to_bytes(8,"big")); h.update(body)
print(h.hexdigest())
PY
}

validate_checkout_provenance() {
  [[ -n "$RELEASE_COMMIT" ]] || die "--release-commit is required"
  is_git_sha "$RELEASE_COMMIT" || die "release commit must be a 40-character lowercase Git SHA"

  if ! $QUALIFICATION; then
    [[ "$REPOSITORY" == "$PRODUCTION_REPOSITORY" ]] || die "production repository is fixed to $PRODUCTION_REPOSITORY"
    [[ "$RELEASE_REF" == "$PRODUCTION_REF" ]] || die "production ref is fixed to $PRODUCTION_REF"
  fi

  if git -C "$REPO" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    local head remote fetched dirty
    head=$(git -C "$REPO" rev-parse HEAD) || die "cannot resolve checkout HEAD"
    [[ "$head" == "$RELEASE_COMMIT" ]] || die "checkout HEAD disagrees with release commit provenance"
    dirty=$(git -C "$REPO" status --porcelain=v1 --untracked-files=all) || die "cannot inspect checkout worktree state"
    [[ -z "$dirty" ]] || die "acquired checkout is not clean; release commit would not identify candidate content exactly"
    remote=$(git -C "$REPO" config --get remote.origin.url || true)
    if [[ -n "$remote" ]]; then
      [[ "$remote" == "$REPOSITORY" ]] || die "checkout remote.origin.url disagrees with repository provenance"
    elif ! $QUALIFICATION; then
      die "production checkout has no origin repository provenance"
    fi
    if ! $QUALIFICATION; then
      fetched=$(git -C "$REPO" rev-parse 'refs/remotes/origin/workspace-mcp-manager-distribution^{commit}' 2>/dev/null || true)
      [[ "$fetched" == "$RELEASE_COMMIT" ]] || die "production checkout does not retain the verified fetched-ref provenance"
    fi
  elif ! $QUALIFICATION; then
    die "production installation requires a Git checkout with acquisition provenance"
  fi
}

preflight_read_only() {
  local command os_id os_version kernel arch
  for command in bash git curl python3 sha256sum realpath mktemp flock stat find sort grep awk cat cp mv ln readlink chmod dirname tar date systemctl; do
    require_command "$command"
  done
  bootstrap_python_check
  os_id=""; os_version=""
  if [[ -f /etc/os-release ]]; then
    os_id=$(grep -E '^ID=' /etc/os-release | head -1 | cut -d= -f2- | tr -d '"')
    os_version=$(grep -E '^VERSION_ID=' /etc/os-release | head -1 | cut -d= -f2- | tr -d '"')
  fi
  kernel=$(uname -r)
  arch=$(uname -m)
  HOST_ARCH=$arch
  case "$os_id:$os_version:$arch" in
    ubuntu:22.04:aarch64|ubuntu:24.04:aarch64)
      [[ "${kernel,,}" != *microsoft* && "${kernel,,}" != *wsl* ]] || die "Ubuntu ARM64 support requires a native host" ;;
    ubuntu:24.04:x86_64)
      [[ "${kernel,,}" == *microsoft* || "${kernel,,}" == *wsl* ]] || die "Ubuntu 24.04 x86_64 requires WSL2" ;;
    *) die "supported hosts: native Ubuntu 22.04/24.04 aarch64 or WSL2 Ubuntu 24.04 x86_64; observed $os_id $os_version $arch" ;;
  esac
  systemctl --user show-environment >/dev/null 2>&1 || die "systemd --user is unavailable"
}

current_target() {
  local current="$TOOLKIT_ROOT/current"
  [[ -L "$current" ]] || return 0
  readlink -- "$current"
}

expected_entrypoint_target() {
  printf '../lib/workspace-mcp-manager/current/bin/%s' "$1"
}

entrypoint_exact() {
  local name=$1 path="$PREFIX/bin/$1" expected
  expected=$(expected_entrypoint_target "$name")
  [[ -L "$path" ]] || return 1
  [[ "$(readlink -- "$path")" == "$expected" ]] || return 1
  return 0
}

setup_entrypoint_valid() {
  local path="$PREFIX/bin/workspace-mcp-manager-setup" target release
  [[ -L "$path" ]] || return 1
  target=$(readlink -- "$path")
  [[ "$target" =~ ^\.\./lib/workspace-mcp-manager/releases/(dist-[0-9a-f]{40})/bin/workspace-mcp-manager-setup$ ]] || return 1
  release="$TOOLKIT_ROOT/releases/${BASH_REMATCH[1]}"
  release_validate "$release" || return 1
  [[ -x "$release/bin/workspace-mcp-manager-setup" ]]
}

ensure_setup_entrypoint() {
  local path="$PREFIX/bin/workspace-mcp-manager-setup" target
  # Older rollback targets predate setup. Retain a validated maintenance anchor.
  if [[ -e "$path" || -L "$path" ]]; then
    setup_entrypoint_valid || die "foreign setup entry point: $path"
  fi
  [[ -x "$TOOLKIT_ROOT/$(current_target)/bin/workspace-mcp-manager-setup" ]] || return 0
  target="../lib/workspace-mcp-manager/$(current_target)/bin/workspace-mcp-manager-setup"
  if [[ ! -L "$path" || "$(readlink -- "$path")" != "$target" ]]; then
    atomic_symlink "$path" "$target"
  fi
}

stable_entrypoints_standalone_valid() {
  if [[ -x "$TOOLKIT_ROOT/current/bin/workspace-mcp-manager-setup" ]]; then
    setup_entrypoint_valid || return 1
  fi
  if [[ -e "$PREFIX/bin/workspace-mcp-manager-setup" || -L "$PREFIX/bin/workspace-mcp-manager-setup" ]]; then
    setup_entrypoint_valid || return 1
  fi
  local name
  for name in workspace-mcp-manager workspace-mcp-manager-tui workspace-mcp-reboot workspace-mcp-manager-upgrade; do
    entrypoint_exact "$name" || return 1
  done
  if [[ -L "$TOOLKIT_ROOT/current/bin/coding-tools-mcp" ]]; then
    for name in coding-tools-mcp tunnel-client; do
      entrypoint_exact "$name" && [[ -x "$PREFIX/bin/$name" ]] || return 1
    done
  fi
  return 0
}

stable_entrypoints_predecessor_valid() {
  local name path
  for name in workspace-mcp-manager workspace-mcp-manager-tui workspace-mcp-reboot; do
    entrypoint_exact "$name" || return 1
  done
  path="$PREFIX/bin/workspace-mcp-manager-upgrade"
  [[ ! -e "$path" && ! -L "$path" ]] || return 1
  return 0
}

predecessor_release_valid() {
  local release=$1
  [[ -d "$release" && ! -L "$release" ]] || return 1
  [[ -d "$release/src/workspace_mcp_manager" ]] || return 1
  [[ -f "$release/requirements-tui.lock" && ! -L "$release/requirements-tui.lock" ]] || return 1
  [[ -f "$release/install.json" && ! -L "$release/install.json" ]] || return 1
  [[ -x "$release/bin/workspace-mcp-manager" ]] || return 1
  [[ -x "$release/bin/workspace-mcp-manager-tui" ]] || return 1
  [[ -x "$release/bin/workspace-mcp-reboot" ]] || return 1
  [[ -d "$release/tui-runtime/site-packages/textual" ]] || return 1
  "$BOOTSTRAP_PYTHON" - "$release/install.json" <<'PY' >/dev/null 2>&1 || return 1
import json,sys
data=json.load(open(sys.argv[1], encoding="utf-8"))
raise SystemExit(0 if data.get("schema_version") == 2 else 1)
PY
  return 0
}

release_validate() {
  local release=$1 expected_commit=${2-} cache_recovery_state=${3-}
  [[ -d "$release" && ! -L "$release" ]] || return 1
  [[ -f "$release/install.json" && ! -L "$release/install.json" ]] || return 1
  "$BOOTSTRAP_PYTHON" -IBS - "$release" "$expected_commit" "$cache_recovery_state" <<'PY' >/dev/null 2>&1
import hashlib
import json
import os
import pathlib
import stat
import sys

root=pathlib.Path(sys.argv[1])
expected_commit=sys.argv[2]
try:
    data=json.loads((root/"install.json").read_text(encoding="utf-8"))
except Exception:
    raise SystemExit(1)
required={
    "schema_version","product_version","repository","release_ref","release_commit",
    "distribution_id","manager_source_digest","locked_inputs","components",
    "manifest_scope","content_manifest",
}
schema=data.get("schema_version")
if schema == 3:
    if set(data) != required:
        raise SystemExit(1)
elif schema == 4:
    if set(data) != required | {"distribution_profile"}:
        raise SystemExit(1)
    if data["distribution_profile"] != "manager-only":
        raise SystemExit(1)
    if not isinstance(data["components"], dict) or set(data["components"]) != {"python", "uv"}:
        raise SystemExit(1)
    if not isinstance(data["locked_inputs"], dict) or set(data["locked_inputs"]) != {"install_versions_sha256", "requirements_tui_sha256"}:
        raise SystemExit(1)
    if not (root/"runtimes/python/bin/python3").is_file() or not (root/"tools/uv/uv").is_file():
        raise SystemExit(1)
    if any(isinstance(item, dict) and str(item.get("path", "")).startswith(("runtimes/coding-tools-mcp/", "runtimes/tunnel-client/"))
           for item in data["content_manifest"]):
        raise SystemExit(1)
else:
    raise SystemExit(1)
if not isinstance(data["release_commit"], str) or not __import__("re").fullmatch(r"[0-9a-f]{40}", data["release_commit"]):
    raise SystemExit(1)
if expected_commit and data["release_commit"] != expected_commit:
    raise SystemExit(1)
if data["distribution_id"] != f"dist-{data['release_commit']}" or root.name != data["distribution_id"]:
    raise SystemExit(1)
if data["manifest_scope"] != "all-immutable-files-except-install.json; install.json-sha256-is-anchored-by-receipt":
    raise SystemExit(1)
manifest=data["content_manifest"]
if not isinstance(manifest, list):
    raise SystemExit(1)
expected={}
for item in manifest:
    if not isinstance(item, dict) or item.get("path") in expected:
        raise SystemExit(1)
    path=item.get("path")
    if not isinstance(path, str) or not path or path.startswith("/") or ".." in pathlib.PurePosixPath(path).parts:
        raise SystemExit(1)
    expected[path]=item

actual={}
for base, dirs, files in os.walk(root, topdown=True, followlinks=False):
    base_path=pathlib.Path(base)
    names=list(files)+[name for name in dirs if (base_path/name).is_symlink()]
    for name in names:
        path=base_path/name
        rel=path.relative_to(root).as_posix()
        if rel == "install.json":
            continue
        st=path.lstat()
        mode=f"{stat.S_IMODE(st.st_mode):04o}"
        if stat.S_ISREG(st.st_mode):
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            actual[rel]={"path":rel,"type":"file","sha256":digest,"mode":mode}
        elif stat.S_ISLNK(st.st_mode):
            actual[rel]={"path":rel,"type":"symlink","target":os.readlink(path),"mode":mode}
        else:
            raise SystemExit(1)
if actual != expected:
    # Only committed upgrade recovery can supply the state directory.
    # Check every recorded file and every extra before moving anything.
    if not sys.argv[3] or any(actual.get(k) != v for k, v in expected.items()):
        raise SystemExit(1)
    import importlib.util, struct, tempfile
    stdlib = root / "runtimes/python/lib" / f"python{sys.version_info.major}.{sys.version_info.minor}"
    extras = actual.keys() - expected.keys()
    for name in extras:
        path = root / name
        if (actual[name]["type"] != "file" or not path.is_relative_to(stdlib)
                or path.parent.name != "__pycache__" or path.lstat().st_nlink != 1
                or path.lstat().st_uid != os.geteuid()):
            raise SystemExit(1)
        source = pathlib.Path(importlib.util.source_from_cache(str(path)))
        if (expected.get(source.relative_to(root).as_posix(), {}).get("type") != "file"
                or importlib.util.cache_from_source(str(source)) != str(path)):
            raise SystemExit(1)
        info = source.stat()
        header = importlib.util.MAGIC_NUMBER + struct.pack("<III", 0, int(info.st_mtime) & 0xffffffff, info.st_size)
        with path.open("rb") as stream:
            if stream.read(16) != header or not stream.read(1):
                raise SystemExit(1)
    backup = pathlib.Path(tempfile.mkdtemp(prefix="bytecode-", dir=sys.argv[3]))
    for name in extras:
        destination = backup / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        (root / name).rename(destination)
PY
}

root_release_names_valid() {
  local releases="$TOOLKIT_ROOT/releases" name
  [[ -d "$releases" && ! -L "$releases" ]] || return 1
  while IFS= read -r name; do
    [[ -z "$name" ]] && continue
    if [[ "$name" =~ ^dist-[0-9a-f]{40}$ || "$name" =~ ^[0-9a-f]{64}$ ]]; then
      continue
    fi
    return 1
  done < <(find "$releases" -mindepth 1 -maxdepth 1 -printf '%f\n' | LC_ALL=C sort)
  return 0
}

legacy_reboot_entrypoint() {
  local path="$PREFIX/bin/workspace-mcp-reboot" toolkit="$PREFIX/lib/workspace-mcp"
  [[ -L "$path" && -d "$toolkit" && ! -L "$toolkit" && -f "$toolkit/VERSION" && ! -L "$toolkit/VERSION" ]] || return 1
  [[ "$(realpath -- "$path")" == "$toolkit/workspace-mcp-reboot" && "$(cat "$toolkit/VERSION")" == 0.3.2 ]] || return 1
  [[ -f "$toolkit/workspace-mcp-reboot" && ! -L "$toolkit/workspace-mcp-reboot" ]]
}

classify_ownership() {
  local root="$TOOLKIT_ROOT" target release entry name
  local stable=(workspace-mcp-manager workspace-mcp-manager-tui workspace-mcp-reboot workspace-mcp-manager-upgrade workspace-mcp-manager-setup)
  if [[ ! -e "$root" && ! -L "$root" ]]; then
    for name in "${stable[@]}"; do
      entry="$PREFIX/bin/$name"
      if [[ -e "$entry" || -L "$entry" ]]; then
        if [[ "$name" == workspace-mcp-reboot ]] && legacy_reboot_entrypoint; then continue; fi
        printf 'foreign_or_ambiguous'
        return 0
      fi
    done
    printf 'absent'
    return 0
  fi
  [[ -d "$root" && ! -L "$root" ]] || { printf 'foreign_or_ambiguous'; return 0; }
  for entry in "$root"/* "$root"/.[!.]* "$root"/..?*; do
    [[ -e "$entry" || -L "$entry" ]] || continue
    case "${entry##*/}" in
      releases|current) ;;
      *) printf 'foreign_or_ambiguous'; return 0 ;;
    esac
  done
  [[ -L "$root/current" ]] || { printf 'foreign_or_ambiguous'; return 0; }
  root_release_names_valid || { printf 'foreign_or_ambiguous'; return 0; }
  target=$(readlink -- "$root/current") || { printf 'foreign_or_ambiguous'; return 0; }
  if [[ "$target" =~ ^releases/dist-([0-9a-f]{40})$ ]]; then
    release="$root/$target"
    release_validate "$release" "${BASH_REMATCH[1]}" && stable_entrypoints_standalone_valid \
      && { printf 'standalone_distribution'; return 0; }
    printf 'foreign_or_ambiguous'
    return 0
  fi
  if [[ "$target" =~ ^releases/([0-9a-f]{64})$ ]]; then
    release="$root/$target"
    predecessor_release_valid "$release" && stable_entrypoints_predecessor_valid \
      && { printf 'recognized_existing'; return 0; }
    printf 'foreign_or_ambiguous'
    return 0
  fi
  printf 'foreign_or_ambiguous'
}

created_entrypoint_contains() {
  local created=$1 wanted=$2 item
  while IFS= read -r item; do
    [[ "$item" == "$wanted" ]] && return 0
  done <<<"$created"
  return 1
}

classify_ownership_for_check() {
  local journal="$STATE_ROOT/distribution-transaction.json"
  if [[ ! -f "$journal" ]]; then
    classify_ownership
    return 0
  fi
  journal_validate || { printf 'foreign_or_ambiguous'; return 0; }
  local previous_class previous_current candidate_id candidate_commit candidate_release actual created name path
  previous_class=$(journal_get previous.classification)
  previous_current=$(journal_get previous.current_target || true)
  candidate_id=$(journal_get candidate.distribution_id)
  candidate_commit=$(journal_get candidate.release_commit)
  candidate_release=$(journal_get candidate.release_path)
  created=$(journal_get previous.transaction_created_entrypoints || true)
  actual=$(current_target || true)
  if [[ "$actual" == "releases/$candidate_id" ]]; then
    if release_validate "$candidate_release" "$candidate_commit" && stable_entrypoints_standalone_valid; then
      printf 'standalone_distribution'
    else
      printf 'foreign_or_ambiguous'
    fi
    return 0
  fi
  [[ "$actual" == "$previous_current" ]] || { printf 'foreign_or_ambiguous'; return 0; }
  case "$previous_class" in
    absent)
      [[ -z "$actual" ]] || { printf 'foreign_or_ambiguous'; return 0; }
      for name in workspace-mcp-manager workspace-mcp-manager-tui workspace-mcp-reboot workspace-mcp-manager-upgrade; do
        path="$PREFIX/bin/$name"
        if created_entrypoint_contains "$created" "$name"; then
          entrypoint_exact "$name" || { printf 'foreign_or_ambiguous'; return 0; }
        elif [[ -e "$path" || -L "$path" ]]; then
          printf 'foreign_or_ambiguous'; return 0
        fi
      done
      printf 'absent'
      ;;
    recognized_existing)
      predecessor_release_valid "$TOOLKIT_ROOT/$previous_current" \
        || { printf 'foreign_or_ambiguous'; return 0; }
      for name in workspace-mcp-manager workspace-mcp-manager-tui workspace-mcp-reboot; do
        entrypoint_exact "$name" || { printf 'foreign_or_ambiguous'; return 0; }
      done
      path="$PREFIX/bin/workspace-mcp-manager-upgrade"
      if created_entrypoint_contains "$created" workspace-mcp-manager-upgrade; then
        entrypoint_exact workspace-mcp-manager-upgrade || { printf 'foreign_or_ambiguous'; return 0; }
      elif [[ -e "$path" || -L "$path" ]]; then
        printf 'foreign_or_ambiguous'; return 0
      fi
      printf 'recognized_existing'
      ;;
    standalone_distribution)
      release_validate "$TOOLKIT_ROOT/$previous_current" && stable_entrypoints_standalone_valid \
        && printf 'standalone_distribution' || printf 'foreign_or_ambiguous'
      ;;
    *) printf 'foreign_or_ambiguous' ;;
  esac
}

receipt_distribution_id() {
  local receipt="$STATE_ROOT/distribution.json"
  [[ -f "$receipt" && ! -L "$receipt" ]] || return 0
  "$BOOTSTRAP_PYTHON" - "$receipt" <<'PY' 2>/dev/null || true
import json,sys
try: data=json.load(open(sys.argv[1], encoding="utf-8"))
except Exception: raise SystemExit(1)
value=data.get("distribution_id")
if isinstance(value,str): print(value)
PY
}

receipt_consistent_with_release() {
  local release=$1 receipt="$STATE_ROOT/distribution.json"
  [[ -f "$receipt" && ! -L "$receipt" ]] || return 1
  "$BOOTSTRAP_PYTHON" - "$release" "$receipt" <<'PY' >/dev/null 2>&1
import hashlib,json,pathlib,sys
release=pathlib.Path(sys.argv[1]); receipt=pathlib.Path(sys.argv[2])
try:
    install=json.loads((release/"install.json").read_text(encoding="utf-8"))
    evidence=json.loads(receipt.read_text(encoding="utf-8"))
except Exception: raise SystemExit(1)
if evidence.get("schema_version") != 1: raise SystemExit(1)
checks={
    "distribution_id": install.get("distribution_id"),
    "release_commit": install.get("release_commit"),
    "product_version": install.get("product_version"),
    "install_json_sha256": hashlib.sha256((release/"install.json").read_bytes()).hexdigest(),
}
raise SystemExit(0 if all(evidence.get(k)==v for k,v in checks.items()) else 1)
PY
}

artifact_filename() {
  "$BOOTSTRAP_PYTHON" - "$1" <<'PY'
import pathlib,sys,urllib.parse
path=urllib.parse.urlparse(sys.argv[1]).path
name=pathlib.PurePosixPath(urllib.parse.unquote(path)).name
if not name: raise SystemExit(1)
print(name)
PY
}

acquire_artifact() {
  local url=$1 expected_sha=$2 destination_dir=$3
  local name destination actual source
  name=$(artifact_filename "$url") || die "cannot derive artifact filename"
  destination="$destination_dir/$name"
  mkdir -p -- "$destination_dir"
  if [[ -n "$QUALIFICATION_ARTIFACT_DIR" ]]; then
    source="$QUALIFICATION_ARTIFACT_DIR/$name"
    [[ -f "$source" && ! -L "$source" ]] || die "qualification artifact is missing: $name"
    cp -- "$source" "$destination"
  else
    curl --proto '=https' --tlsv1.2 -fsSL -o "$destination" "$url" \
      || die "cannot acquire locked artifact: $name"
  fi
  actual=$(sha256sum -- "$destination" | awk '{print $1}')
  [[ "$actual" == "$expected_sha" ]] || die "artifact digest mismatch: $name"
  printf '%s' "$destination"
}

validate_tar_paths() {
  local archive=$1 prefix=$2
  local member
  while IFS= read -r member; do
    [[ "$member" == "$prefix"* ]] || die "archive member escapes expected prefix: $member"
    [[ "$member" != /* && "$member" != *'/../'* && "$member" != '../'* && "$member" != *'/..' ]] \
      || die "unsafe archive member: $member"
  done < <(tar -tzf "$archive")
}

provision_python() {
  local stage=$1 artifact_dir=$2 artifact url sha expected output
  url=$(lock_get python acquisition_location)
  sha=$(lock_get python sha256)
  expected=$(lock_get python expected_observable_identity)
  artifact=$(acquire_artifact "$url" "$sha" "$artifact_dir")
  mkdir -p -- "$stage/runtimes/python"
  validate_tar_paths "$artifact" 'python/'
  tar -xzf "$artifact" -C "$stage/runtimes/python" --strip-components=1
  [[ -x "$stage/runtimes/python/bin/python3" ]] || die "distribution Python executable is missing"
  output=$("$stage/runtimes/python/bin/python3" --version 2>&1) || die "distribution Python validation failed"
  [[ "$output" == "$expected" ]] || die "distribution Python identity mismatch: $output"
}

provision_uv() {
  local stage=$1 artifact_dir=$2 artifact url sha expected extract_root uv_path uvx_path output
  url=$(lock_get uv acquisition_location)
  sha=$(lock_get uv sha256)
  expected=$(lock_get uv expected_observable_identity)
  artifact=$(acquire_artifact "$url" "$sha" "$artifact_dir")
  local triple
  triple=$(lock_get uv architecture)
  validate_tar_paths "$artifact" "uv-$triple-unknown-linux-gnu/"
  "$BOOTSTRAP_PYTHON" - "$artifact" "uv-$triple-unknown-linux-gnu" <<'PYUV' || die "uv archive layout is unexpected"
import sys,tarfile
root=sys.argv[2]
with tarfile.open(sys.argv[1]) as archive:
 entries=archive.getmembers()
 expected={root,root+'/uv',root+'/uvx'}
 if len(entries)!=3 or {p.name.rstrip('/') for p in entries}!=expected:
  raise SystemExit(1)
 for entry in entries:
  if entry.name.rstrip('/')==root:
   if not entry.isdir(): raise SystemExit(1)
  elif not entry.isfile(): raise SystemExit(1)
PYUV
  extract_root="$artifact_dir/uv-extract"
  mkdir -p -- "$extract_root" "$stage/tools/uv"
  tar -xzf "$artifact" -C "$extract_root"
  uv_path="$extract_root/uv-$triple-unknown-linux-gnu/uv"
  uvx_path="$extract_root/uv-$triple-unknown-linux-gnu/uvx"
  [[ -x "$uv_path" && -x "$uvx_path" ]] || die "uv archive is incomplete"
  cp -- "$uv_path" "$stage/tools/uv/uv"
  cp -- "$uvx_path" "$stage/tools/uv/uvx"
  chmod 0755 "$stage/tools/uv/uv" "$stage/tools/uv/uvx"
  output=$("$stage/tools/uv/uv" --version 2>&1) || die "uv validation failed"
  [[ "$output" == "$expected" ]] || die "uv identity mismatch: $output"
}

write_manager_wrappers() {
  local stage=$1 final=$2
  mkdir -p -- "$stage/bin"
  cat <<EOF | atomic_file_from_stdin "$stage/bin/workspace-mcp-manager" 0755
#!/usr/bin/env bash
set -euo pipefail
PYTHON=$(printf '%q' "$final/runtimes/python/bin/python3")
SRC=$(printf '%q' "$final/manager/src")
export WORKSPACE_MCP_MANAGER_SRC="\$SRC"
exec "\$PYTHON" -B -I -S -c 'import os,sys; sys.path.insert(0,os.environ["WORKSPACE_MCP_MANAGER_SRC"]); from workspace_mcp_manager.cli import main; raise SystemExit(main())' "\$@"
EOF
  cat <<EOF | atomic_file_from_stdin "$stage/bin/workspace-mcp-manager-tui" 0755
#!/usr/bin/env bash
set -euo pipefail
PYTHON=$(printf '%q' "$final/runtimes/python/bin/python3")
SRC=$(printf '%q' "$final/manager/src")
SITE=$(printf '%q' "$final/manager/tui-runtime/site-packages")
export WORKSPACE_MCP_MANAGER_SRC="\$SRC" WORKSPACE_MCP_MANAGER_TUI_SITE="\$SITE"
exec "\$PYTHON" -B -I -S -c 'import os,sys; sys.path[:0]=[os.environ["WORKSPACE_MCP_MANAGER_TUI_SITE"],os.environ["WORKSPACE_MCP_MANAGER_SRC"]]; from workspace_mcp_manager.tui import main; raise SystemExit(main())' "\$@"
EOF
  cat <<EOF | atomic_file_from_stdin "$stage/bin/workspace-mcp-reboot" 0755
#!/usr/bin/env bash
set -euo pipefail
PYTHON=$(printf '%q' "$final/runtimes/python/bin/python3")
SRC=$(printf '%q' "$final/manager/src")
export WORKSPACE_MCP_MANAGER_SRC="\$SRC"
exec "\$PYTHON" -B -I -S -c 'import os,sys; sys.path.insert(0,os.environ["WORKSPACE_MCP_MANAGER_SRC"]); from workspace_mcp_manager.reboot import reboot_bridge_main; raise SystemExit(reboot_bridge_main())' "\$@"
EOF
  cat <<EOF | atomic_file_from_stdin "$stage/bin/workspace-mcp-manager-upgrade" 0755
#!/usr/bin/env bash
set -euo pipefail
exec $(printf '%q' "$final/distribution/upgrade.sh") --account-home $(printf '%q' "$ACCOUNT_HOME") --prefix $(printf '%q' "$PREFIX") "\$@"
EOF
}

write_setup_wrapper() {
  local stage=$1 final=$2
  cat <<EOF | atomic_file_from_stdin "$stage/bin/workspace-mcp-manager-setup" 0755
#!/usr/bin/env bash
set -euo pipefail
exec bash $(printf '%q' "$final/distribution/setup.sh") --account-home $(printf '%q' "$ACCOUNT_HOME") --prefix $(printf '%q' "$PREFIX") "\$@"
EOF
}

provision_manager() {
  local stage=$1 final=$2
  local python="$stage/runtimes/python/bin/python3" uv="$stage/tools/uv/uv" site output
  mkdir -p -- "$stage/manager"
  cp -a -- "$REPO/src" "$stage/manager/src"
  cp -- "$REPO/pyproject.toml" "$stage/manager/pyproject.toml"
  cp -- "$REPO/requirements-tui.lock" "$stage/manager/requirements-tui.lock"
  cp -- "$REPO/requirements-coding-tools.lock" "$stage/manager/requirements-coding-tools.lock"
  site="$stage/manager/tui-runtime/site-packages"
  mkdir -p -- "$site"
  UV_CACHE_DIR="$stage/.artifacts/uv-cache" "$uv" pip install \
    --python "$python" --target "$site" --no-cache --require-hashes \
    --only-binary=:all: -r "$stage/manager/requirements-tui.lock" \
    >/dev/null || die "cannot provision hash-locked TUI runtime"
  output=$(WORKSPACE_MCP_TUI_SITE="$site" "$python" -I -S -c \
    'import os,sys; sys.path.insert(0,os.environ["WORKSPACE_MCP_TUI_SITE"]); import textual; print(textual.__version__)' 2>&1) \
    || die "TUI runtime validation failed"
  [[ "$output" == "8.2.8" ]] || die "TUI runtime identity mismatch: $output"
  write_manager_wrappers "$stage" "$final"
  write_setup_wrapper "$stage" "$final"
  ln -s ../runtimes/coding-tools-mcp/bin/coding-tools-mcp "$stage/bin/coding-tools-mcp"
  ln -s ../runtimes/tunnel-client/tunnel-client "$stage/bin/tunnel-client"
}

provision_coding_tools() {
  local stage=$1 artifact_dir=$2 final=$3
  local python="$stage/runtimes/python/bin/python3" uv="$stage/tools/uv/uv"
  local wheel_dir="$artifact_dir/coding-tools-wheels" artifact url sha expected output
  local dep_url dep_sha
  mkdir -p -- "$wheel_dir" "$stage/runtimes/coding-tools-mcp/site-packages" "$stage/runtimes/coding-tools-mcp/bin"
  url=$(lock_get coding_tools_mcp acquisition_location)
  sha=$(lock_get coding_tools_mcp sha256)
  expected=$(lock_get coding_tools_mcp expected_observable_identity)
  acquire_artifact "$url" "$sha" "$wheel_dir" >/dev/null
  while IFS=$'\t' read -r dep_url dep_sha; do
    acquire_artifact "$dep_url" "$dep_sha" "$wheel_dir" >/dev/null
  done < <("$BOOTSTRAP_PYTHON" -IBS - "$INSTALL_LOCK" <<'PYDEPS'
import json, sys
for dep in json.load(open(sys.argv[1]))["components"]["coding_tools_mcp"]["dependencies"]:
    print(dep["acquisition_location"], dep["sha256"], sep="\t")
PYDEPS
)
  cp -- "$REPO/requirements-coding-tools.lock" "$stage/runtimes/coding-tools-mcp/requirements.lock"
  UV_CACHE_DIR="$artifact_dir/uv-cache" "$uv" pip install \
    --python "$python" --target "$stage/runtimes/coding-tools-mcp/site-packages" \
    --no-config --no-cache --no-index --no-deps --link-mode copy --find-links "$wheel_dir" --require-hashes \
    --only-binary=:all: -r "$stage/runtimes/coding-tools-mcp/requirements.lock" \
    >/dev/null || die "cannot provision coding-tools-mcp from locked local wheels"
  "$python" -IBS - "$stage" <<'PYPATCH' || die "coding-tools-mcp patch verification failed"
import os, pathlib, subprocess, sys
stage = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(stage / "manager/src"))
from workspace_mcp_manager.managed_mcp import _patch

def run(argv, **kwargs):
    subprocess.run(argv, check=True, env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": os.devnull,
                   "GIT_CONFIG_NOSYSTEM": "1", "GIT_CEILING_DIRECTORIES": str(stage)}, **kwargs)

_patch(stage / "runtimes/coding-tools-mcp/site-packages", run)
PYPATCH
  output=$(CODING_SITE="$stage/runtimes/coding-tools-mcp/site-packages" "$python" -IBS -c \
    'import importlib.metadata,os,sys; sys.path.insert(0,os.environ["CODING_SITE"]); print(importlib.metadata.version("coding-tools-mcp"))' 2>&1) \
    || die "coding-tools-mcp package identity validation failed"
  [[ "$output" == "$expected" ]] || die "coding-tools-mcp identity mismatch: $output"
  cat <<EOF | atomic_file_from_stdin "$stage/runtimes/coding-tools-mcp/bin/coding-tools-mcp" 0755
#!/usr/bin/env bash
set -euo pipefail
PYTHON=$(printf '%q' "$final/runtimes/python/bin/python3")
SITE=$(printf '%q' "$final/runtimes/coding-tools-mcp/site-packages")
export WORKSPACE_MCP_CODING_TOOLS_SITE="\$SITE"
exec "\$PYTHON" -B -I -S -c 'import os,sys; sys.path.insert(0,os.environ["WORKSPACE_MCP_CODING_TOOLS_SITE"]); from coding_tools_mcp.server import main; raise SystemExit(main())' "\$@"
EOF
}

provision_tunnel_client() {
  local stage=$1 artifact_dir=$2 artifact url sha expected output
  local python="$stage/runtimes/python/bin/python3"
  url=$(lock_get tunnel_client acquisition_location)
  sha=$(lock_get tunnel_client sha256)
  expected=$(lock_get tunnel_client expected_observable_identity)
  artifact=$(acquire_artifact "$url" "$sha" "$artifact_dir")
  "$python" -IBS - "$artifact" "$stage/runtimes/tunnel-client" "$(lock_get tunnel_client architecture)" <<'PYZIP' || die "unexpected tunnel-client archive"
import stat, sys, zipfile
archive, target, architecture = sys.argv[1:]
arch = {"aarch64": "arm64", "x86_64": "amd64"}[architecture]
base = "tunnel-client-v0.0.15-linux-" + arch
expected = ["LICENSE", "NOTICE", "cloudflared", "cloudflared-manifest.json",
            "tunnel-client", base + "-licenses.txt", base + ".spdx.json"]
with zipfile.ZipFile(archive) as z:
    if sorted(z.namelist()) != sorted(expected) or any(
            stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG) for i in z.infolist()):
        raise SystemExit(1)
    z.extractall(target)
PYZIP
  chmod 0755 "$stage/runtimes/tunnel-client/tunnel-client" "$stage/runtimes/tunnel-client/cloudflared"
  output=$("$stage/runtimes/tunnel-client/tunnel-client" --version 2>&1) || die "tunnel-client validation failed"
  [[ "$output" == "$expected" ]] || die "tunnel-client identity mismatch: $output"
}

stage_distribution_frontends() {
  local stage=$1
  mkdir -p -- "$stage/distribution"
  if [[ -f "$REPO/scripts/source_snapshot.py" ]]; then cp -- "$REPO/scripts/source_snapshot.py" "$stage/distribution/"; fi
  cp -- "$REPO/tests/verify_mcp.py" "$stage/distribution/verify_mcp.py"
  cp -- "$REPO/scripts/install.sh" "$stage/distribution/install.sh"
  cp -- "$REPO/scripts/upgrade.sh" "$stage/distribution/upgrade.sh"
  cp -- "$REPO/scripts/bootstrap-python.sh" "$REPO/scripts/lock_validate.py" "$stage/distribution/"
  if [[ -f "$REPO/source-provenance.json" ]]; then cp -- "$REPO/source-provenance.json" "$stage/distribution/"; fi
  cp -- "$REPO/bootstrap.sh" "$stage/distribution/setup.sh"
  cp -- "$REPO/src/workspace_mcp_manager/maintenance.py" "$stage/distribution/maintenance.py"
  cp -- "$REPO/src/workspace_mcp_manager/upgrade_state.py" "$stage/distribution/upgrade_state.py"
  chmod 0755 "$stage/distribution/setup.sh"
  cp -- "${INSTALL_LOCK:-$REPO/install-versions.lock}" "$stage/distribution/install-versions.lock"
  chmod 0755 "$stage/distribution/install.sh" "$stage/distribution/upgrade.sh"
}

write_install_json() {
  local stage=$1 source_digest=$2 product=$3
  local lock_sha tui_sha
  lock_sha=$(sha256sum -- "${INSTALL_LOCK:-$REPO/install-versions.lock}" | awk '{print $1}')
  tui_sha=$(sha256sum -- "$REPO/requirements-tui.lock" | awk '{print $1}')
  "$stage/runtimes/python/bin/python3" -IBS - \
    "$stage" "$source_digest" "$product" "$REPOSITORY" "$RELEASE_REF" "$RELEASE_COMMIT" "$DIST_ID" \
    "${INSTALL_LOCK:-$REPO/install-versions.lock}" "$lock_sha" "$tui_sha" <<'PY'
import hashlib
import json
import os
import pathlib
import stat
import sys

stage=pathlib.Path(sys.argv[1])
source_digest, product, repository, release_ref, release_commit, distribution_id=sys.argv[2:8]
lock_path=pathlib.Path(sys.argv[8])
lock_sha,tui_sha=sys.argv[9:11]
lock=json.loads(lock_path.read_text(encoding="utf-8"))
sys.path.insert(0,str(stage/"manager/src"))
from workspace_mcp_manager.managed_mcp import patch_revision
lock["components"]["coding_tools_mcp"]["patch_revision"]=patch_revision()
manifest=[]
for base, dirs, files in os.walk(stage, topdown=True, followlinks=False):
    base_path=pathlib.Path(base)
    dirs[:] = [d for d in dirs if (base_path/d).name != ".artifacts"]
    names=list(files)+[name for name in dirs if (base_path/name).is_symlink()]
    for name in names:
        path=base_path/name
        rel=path.relative_to(stage).as_posix()
        if rel == "install.json" or rel.startswith(".artifacts/"):
            continue
        st=path.lstat(); mode=f"{stat.S_IMODE(st.st_mode):04o}"
        if stat.S_ISREG(st.st_mode):
            manifest.append({"path":rel,"type":"file","sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"mode":mode})
        elif stat.S_ISLNK(st.st_mode):
            manifest.append({"path":rel,"type":"symlink","target":os.readlink(path),"mode":mode})
        else:
            raise SystemExit(f"unsupported immutable content type: {rel}")
manifest.sort(key=lambda item:item["path"])
payload={
    "schema_version":3,
    "product_version":product,
    "repository":repository,
    "release_ref":release_ref,
    "release_commit":release_commit,
    "distribution_id":distribution_id,
    "manager_source_digest":source_digest,
    "locked_inputs":{
        "install_versions_sha256":lock_sha,
        "requirements_tui_sha256":tui_sha,
        "requirements_coding_tools_sha256":hashlib.sha256((stage/"manager/requirements-coding-tools.lock").read_bytes()).hexdigest(),
    },
    "components":lock["components"],
    "manifest_scope":"all-immutable-files-except-install.json; install.json-sha256-is-anchored-by-receipt",
    "content_manifest":manifest,
}
path=stage/"install.json"
path.write_text(json.dumps(payload,sort_keys=True,indent=2)+"\n",encoding="utf-8")
os.chmod(path,0o644)
PY
  fsync_path "$stage/install.json"
}

validate_release_runtime() {
  local release=$1 output expected site python
  python="$release/runtimes/python/bin/python3"
  expected=$(lock_get python expected_observable_identity)
  output=$("$python" --version 2>&1) || die "candidate Python cannot execute"
  [[ "$output" == "$expected" ]] || die "candidate Python identity changed after finalization"
  expected=$(lock_get uv expected_observable_identity)
  output=$("$release/tools/uv/uv" --version 2>&1) || die "candidate uv cannot execute"
  [[ "$output" == "$expected" ]] || die "candidate uv identity changed after finalization"
  "$release/runtimes/coding-tools-mcp/bin/coding-tools-mcp" --help >/dev/null || die "bundled MCP validation failed"
  output=$("$release/runtimes/tunnel-client/tunnel-client" --version 2>&1) || die "bundled tunnel validation failed"
  [[ "$output" == "$(lock_get tunnel_client expected_observable_identity)" ]] || die "tunnel-client identity changed"
  "$release/bin/workspace-mcp-manager" --help >/dev/null || die "candidate manager wrapper validation failed"
  "$release/bin/workspace-mcp-manager-tui" --help >/dev/null || die "candidate TUI wrapper validation failed"
  set +e
  "$release/bin/workspace-mcp-reboot" --invalid >/dev/null 2>&1
  local reboot_status=$?
  set -e
  [[ "$reboot_status" == 2 ]] || die "candidate reboot wrapper validation failed"
  "$release/bin/workspace-mcp-manager-upgrade" --help >/dev/null || die "candidate upgrade wrapper validation failed"
}

INSTANCE_COUNT=0
INSTANCES_VALID=true
VALIDATION_ERROR=""

validate_declarations_with_python() {
  local python=$1 source=$2
  local registry="$ACCOUNT_HOME/.config/workspace-mcp-manager/instances" declaration output
  INSTANCE_COUNT=0; INSTANCES_VALID=true; VALIDATION_ERROR=""
  [[ -d "$registry" ]] || return 0
  while IFS= read -r -d '' declaration; do
    INSTANCE_COUNT=$((INSTANCE_COUNT + 1))
    if ! output=$(MANAGER_SRC="$source" "$python" -B -I -S -c \
        'import os,sys; sys.path.insert(0,os.environ["MANAGER_SRC"]); from workspace_mcp_manager.domain import DesiredInstance; DesiredInstance.from_json(sys.stdin.read())' \
        <"$declaration" 2>&1); then
      INSTANCES_VALID=false
      VALIDATION_ERROR="cannot validate declaration $declaration: ${output: -1600}"
      return 1
    fi
  done < <(find "$registry" -maxdepth 1 -type f -name '*.json' -print0 | LC_ALL=C sort -z)
}

validate_declarations_source() {
  validate_declarations_with_python "$BOOTSTRAP_PYTHON" "$REPO/src"
}

validate_declarations_release() {
  local release=$1
  validate_declarations_with_python "$release/runtimes/python/bin/python3" "$release/manager/src"
}

journal_write() {
  local phase=$1
  local journal="$STATE_ROOT/distribution-transaction.json" temporary
  temporary="$STATE_ROOT/.distribution-transaction.$TRANSACTION_ID.tmp"
  "$BOOTSTRAP_PYTHON" - "$temporary" "$TRANSACTION_ID" "$OPERATION" "$phase" \
    "$PREVIOUS_CLASSIFICATION" "$PREVIOUS_CURRENT" "$PREVIOUS_RECEIPT_ID" "$CREATED_ENTRYPOINTS" \
    "$REPOSITORY" "$RELEASE_REF" "$RELEASE_COMMIT" "$DIST_ID" "$FINAL_RELEASE" "$STAGE_PATH" \
    "$CANDIDATE_PREEXISTING" "$RECEIPT_TEMP" "${LEGACY_REBOOT_TARGET:-}" <<'PY'
import json,os,sys
(
 path, transaction_id, operation, phase,
 previous_classification, previous_current, previous_receipt, created,
 repository, release_ref, release_commit, distribution_id, release_path, staging_path,
 preexisting, receipt_temp, legacy_reboot,
)=sys.argv[1:18]
payload={
 "schema_version":1,
 "transaction_id":transaction_id,
 "operation":operation,
 "phase":phase,
 "previous":{
   "classification":previous_classification,
   "current_target":previous_current or None,
   "receipt_identity":previous_receipt or None,
   "transaction_created_entrypoints":[x for x in created.split(",") if x],
 },
 "candidate":{
   "repository":repository,
   "release_ref":release_ref,
   "release_commit":release_commit,
   "distribution_id":distribution_id,
   "release_path":release_path,
   "staging_path":staging_path,
   "preexisting":preexisting == "true",
   "receipt_temp":receipt_temp or None,
 },
}
if legacy_reboot:
 payload["previous"]["legacy_reboot_target"] = legacy_reboot
with open(path,"w",encoding="utf-8") as handle:
 json.dump(payload,handle,sort_keys=True,indent=2); handle.write("\n"); handle.flush(); os.fsync(handle.fileno())
os.chmod(path,0o600)
PY
  mv -Tf -- "$temporary" "$journal"
  fsync_path "$STATE_ROOT"
}

journal_validate() {
  local journal="$STATE_ROOT/distribution-transaction.json"
  "$BOOTSTRAP_PYTHON" - "$journal" <<'PY' >/dev/null 2>&1
import json,re,sys
try: data=json.load(open(sys.argv[1],encoding="utf-8"))
except Exception: raise SystemExit(1)
if set(data)!={"schema_version","transaction_id","operation","phase","previous","candidate"} or data["schema_version"]!=1: raise SystemExit(1)
if set(data["previous"]) - {"legacy_reboot_target"}!={"classification","current_target","receipt_identity","transaction_created_entrypoints"}: raise SystemExit(1)
if "legacy_reboot_target" in data["previous"] and not isinstance(data["previous"]["legacy_reboot_target"],str): raise SystemExit(1)
if set(data["candidate"])!={"repository","release_ref","release_commit","distribution_id","release_path","staging_path","preexisting","receipt_temp"}: raise SystemExit(1)
if not re.fullmatch(r"[0-9a-f]{40}",data["candidate"]["release_commit"]): raise SystemExit(1)
if data["candidate"]["distribution_id"]!=f"dist-{data['candidate']['release_commit']}": raise SystemExit(1)
if data["previous"]["classification"] not in {"absent","recognized_existing","standalone_distribution"}: raise SystemExit(1)
if not isinstance(data["previous"]["transaction_created_entrypoints"],list): raise SystemExit(1)
PY
}

journal_get() {
  local key=$1 journal="$STATE_ROOT/distribution-transaction.json"
  "$BOOTSTRAP_PYTHON" - "$journal" "$key" <<'PY'
import json,sys
data=json.load(open(sys.argv[1],encoding="utf-8"))
value=data
for part in sys.argv[2].split("."):
 if not isinstance(value,dict) or part not in value: raise SystemExit(0)
 value=value[part]
if value is None: raise SystemExit(0)
if isinstance(value,bool): print("true" if value else "false")
elif isinstance(value,list): print("\n".join(str(x) for x in value))
elif isinstance(value,(str,int)): print(value)
else: raise SystemExit(1)
PY
}

resolve_journal() {
  local journal="$STATE_ROOT/distribution-transaction.json"
  rm -f -- "$journal"
  fsync_path "$STATE_ROOT"
}

prepare_receipt() {
  local release=$1 temp=$2
  "$BOOTSTRAP_PYTHON" - "$release" "$temp" <<'PY'
import datetime,hashlib,json,os,pathlib,sys
release=pathlib.Path(sys.argv[1]); path=pathlib.Path(sys.argv[2])
install_path=release/"install.json"
install=json.loads(install_path.read_text(encoding="utf-8"))
payload={
 "schema_version":1,
 "distribution_id":install["distribution_id"],
 "product_version":install["product_version"],
 "repository":install["repository"],
 "release_ref":install["release_ref"],
 "release_commit":install["release_commit"],
 "release_path":str(release),
 "install_json_sha256":hashlib.sha256(install_path.read_bytes()).hexdigest(),
 "verified_at":datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00","Z"),
}
with open(path,"w",encoding="utf-8") as handle:
 json.dump(payload,handle,sort_keys=True,indent=2); handle.write("\n"); handle.flush(); os.fsync(handle.fileno())
os.chmod(path,0o600)
PY
}

publish_receipt() {
  local temp=$1 receipt="$STATE_ROOT/distribution.json"
  [[ -f "$temp" && ! -L "$temp" ]] || die "prepared distribution receipt is unavailable"
  mv -Tf -- "$temp" "$receipt"
  fsync_path "$STATE_ROOT"
}

repair_receipt_for_release() {
  local release=$1 temp="$STATE_ROOT/.distribution-recovery.$$.tmp"
  prepare_receipt "$release" "$temp"
  publish_receipt "$temp"
}

remove_transaction_entrypoints() {
  local names=$1 name path expected
  while IFS= read -r name; do
    [[ -n "$name" ]] || continue
    case "$name" in
      workspace-mcp-manager|workspace-mcp-manager-tui|workspace-mcp-reboot|workspace-mcp-manager-upgrade|coding-tools-mcp|tunnel-client) ;;
      *) die "journal contains unsafe entrypoint name" ;;
    esac
    path="$PREFIX/bin/$name"; expected=$(expected_entrypoint_target "$name")
    if [[ -L "$path" && "$(readlink -- "$path")" == "$expected" ]]; then
      rm -f -- "$path"
    elif [[ -e "$path" || -L "$path" ]]; then
      if [[ "$name" == workspace-mcp-reboot && -L "$path" && "$(readlink -- "$path")" == "$(journal_get previous.legacy_reboot_target || true)" ]]; then continue; fi
      die "cannot remove changed transaction-created entrypoint: $path"
    fi
  done <<<"$names"
  local legacy_target
  legacy_target=$(journal_get previous.legacy_reboot_target || true)
  if [[ -n "$legacy_target" ]]; then
    path="$PREFIX/bin/workspace-mcp-reboot"
    [[ "$(realpath -m -- "$PREFIX/bin/$legacy_target")" == "$PREFIX/lib/workspace-mcp/workspace-mcp-reboot" ]] || die "unsafe legacy reboot recovery target"
    if [[ -e "$path" || -L "$path" ]]; then
      [[ -L "$path" && "$(readlink -- "$path")" == "$legacy_target" ]] || die "legacy reboot recovery conflict"
    else
      atomic_symlink "$path" "$legacy_target"
    fi
  fi
  [[ ! -d "$PREFIX/bin" ]] || fsync_path "$PREFIX/bin"
}

recover_transaction() {
  local journal="$STATE_ROOT/distribution-transaction.json"
  [[ ! -L "$journal" ]] || die "distribution journal is a symlink"
  [[ -f "$journal" ]] || return 0
  RECOVERING=true
  journal_validate || die "distribution transaction journal is malformed"
  local previous_class previous_current candidate_commit candidate_id candidate_release staging preexisting receipt_temp created actual candidate_target current_temp
  previous_class=$(journal_get previous.classification)
  previous_current=$(journal_get previous.current_target || true)
  candidate_commit=$(journal_get candidate.release_commit)
  candidate_id=$(journal_get candidate.distribution_id)
  candidate_release=$(journal_get candidate.release_path)
  staging=$(journal_get candidate.staging_path)
  preexisting=$(journal_get candidate.preexisting)
  receipt_temp=$(journal_get candidate.receipt_temp || true)
  created=$(journal_get previous.transaction_created_entrypoints || true)
  actual=$(current_target || true)
  candidate_target="releases/$candidate_id"
  current_temp="$TOOLKIT_ROOT/.current.$(journal_get transaction_id).tmp"

  [[ "$candidate_release" == "$TOOLKIT_ROOT/releases/$candidate_id" ]] || die "journal candidate release path is outside authority"
  [[ "$staging" == "$TOOLKIT_ROOT/releases/.stage-$candidate_id-"* ]] || die "journal staging path is outside authority"
  if [[ -n "$receipt_temp" ]]; then
    [[ "$receipt_temp" == "$STATE_ROOT/.distribution.json."*".tmp" ]] || die "journal receipt temp path is outside authority"
  fi

  if [[ "$actual" == "$candidate_target" ]]; then
    release_validate "$candidate_release" "$candidate_commit" || die "committed candidate is invalid during recovery"
    # Older upgraders could cache standard library imports in the previous
    # release after preflight. Its receipt still anchors the setup launcher.
    local setup="$PREFIX/bin/workspace-mcp-manager-setup" prior="$TOOLKIT_ROOT/$previous_current"
    if [[ "$previous_class" == standalone_distribution && "$previous_current" =~ ^releases/dist-[0-9a-f]{40}$ &&
          "$previous_current" != "$actual" && -L "$setup" &&
          "$(readlink -- "$setup")" == "../lib/workspace-mcp-manager/$previous_current/bin/workspace-mcp-manager-setup" &&
          "$(journal_get previous.receipt_identity)" == "${previous_current#releases/}" &&
          "$(journal_get phase)" == current_committed ]] &&
       receipt_consistent_with_release "$prior" && ! release_validate "$prior"; then
      BOOTSTRAP_PYTHON="$candidate_release/runtimes/python/bin/python3" release_validate "$prior" "" "$STATE_ROOT" \
        || die "previous setup release failed integrity verification: $prior"
      printf 'Preserved unlisted Python caches under %s/bytecode-*\n' "$STATE_ROOT" >&2
    fi
    ensure_stable_entrypoints_postcommit
    if ! receipt_consistent_with_release "$candidate_release"; then
      repair_receipt_for_release "$candidate_release"
    fi
    [[ -z "$receipt_temp" ]] || rm -f -- "$receipt_temp"
    [[ ! -e "$staging" && ! -L "$staging" ]] || { [[ -d "$staging" && ! -L "$staging" ]] || die "unsafe staging state during recovery"; rm -rf -- "$staging"; }
    rm -f -- "$current_temp"
    resolve_journal
    RECOVERY_RESULT="committed_candidate"
    RECOVERING=false
    return 0
  fi

  if [[ "$actual" == "$previous_current" ]]; then
    if [[ -e "$staging" || -L "$staging" ]]; then
      [[ -d "$staging" && ! -L "$staging" ]] || die "unsafe staging state during rollback"
      rm -rf -- "$staging"
    fi
    if [[ "$preexisting" == false && ( -e "$candidate_release" || -L "$candidate_release" ) ]]; then
      [[ -d "$candidate_release" && ! -L "$candidate_release" ]] || die "unsafe candidate release state during rollback"
      release_validate "$candidate_release" "$candidate_commit" || die "transaction-created finalized candidate is corrupt"
      rm -rf -- "$candidate_release"
    fi
    [[ -z "$receipt_temp" ]] || rm -f -- "$receipt_temp"
    rm -f -- "$current_temp"
    remove_transaction_entrypoints "$created"
    case "$previous_class" in
      absent)
        [[ -z "$actual" ]] || die "rollback did not restore absent current"
        if [[ -d "$TOOLKIT_ROOT/releases" ]]; then rmdir "$TOOLKIT_ROOT/releases" 2>/dev/null || true; fi
        if [[ -d "$TOOLKIT_ROOT" ]]; then rmdir "$TOOLKIT_ROOT" 2>/dev/null || true; fi
        ;;
      recognized_existing)
        [[ -n "$previous_current" && -L "$TOOLKIT_ROOT/current" ]] || die "recognized predecessor current was not restored"
        predecessor_release_valid "$TOOLKIT_ROOT/$previous_current" || die "recognized predecessor is invalid after rollback"
        ;;
      standalone_distribution)
        [[ -n "$previous_current" && -L "$TOOLKIT_ROOT/current" ]] || die "previous standalone current was not restored"
        release_validate "$TOOLKIT_ROOT/$previous_current" || die "previous standalone distribution is invalid after rollback"
        ;;
      *) die "unsupported previous classification during recovery" ;;
    esac
    resolve_journal
    RECOVERY_RESULT="previous_distribution"
    RECOVERING=false
    return 0
  fi

  die "transaction recovery found ambiguous current authority: ${actual:-<absent>}"
}

ensure_stable_entrypoints_postcommit() {
  ensure_setup_entrypoint
  local name path expected
  local commands=(workspace-mcp-manager workspace-mcp-manager-tui workspace-mcp-reboot workspace-mcp-manager-upgrade)
  if [[ -L "$TOOLKIT_ROOT/current/bin/coding-tools-mcp" ]]; then commands+=(coding-tools-mcp tunnel-client); fi
  for name in "${commands[@]}"; do
    path="$PREFIX/bin/$name"; expected=$(expected_entrypoint_target "$name")
    if entrypoint_exact "$name"; then
      continue
    fi
    if [[ -e "$path" || -L "$path" ]]; then
      die "foreign/changed stable entrypoint blocks recovery: $path"
    fi
    atomic_symlink "$path" "$expected"
  done
}

prepare_stable_entrypoints_precommit() {
  local name path expected
  for name in workspace-mcp-manager workspace-mcp-manager-tui workspace-mcp-reboot workspace-mcp-manager-upgrade coding-tools-mcp tunnel-client; do
    path="$PREFIX/bin/$name"; expected=$(expected_entrypoint_target "$name")
    if entrypoint_exact "$name"; then
      continue
    fi
    if [[ -e "$path" || -L "$path" ]]; then
      [[ "$name" == workspace-mcp-reboot && -n "${LEGACY_REBOOT_TARGET:-}" ]] && legacy_reboot_entrypoint \
        || die "foreign stable entrypoint collision: $path"
      printf '%s\n' "$LEGACY_REBOOT_TARGET" | atomic_file_from_stdin "$STATE_ROOT/legacy-reboot-target.saved" 0600
    fi
    if [[ -n "$CREATED_ENTRYPOINTS" ]]; then CREATED_ENTRYPOINTS+=","; fi
    CREATED_ENTRYPOINTS+="$name"
    journal_write "stable_entrypoints_prepared"
    atomic_symlink "$path" "$expected"
  done
}

maybe_failpoint() {
  local point=$1
  [[ -n "$QUALIFICATION_FAILPOINT" && "$QUALIFICATION_FAILPOINT" == "$point" ]] || return 0
  printf '%s installer: qualification failpoint: %s\n' "$PRODUCT_NAME" "$point" >&2
  kill -KILL $$
}

construct_candidate() {
  local source_digest product artifact_dir
  if [[ "$CANDIDATE_PREEXISTING" == true ]]; then
    release_validate "$FINAL_RELEASE" "$RELEASE_COMMIT" || die "pre-existing immutable release is corrupt"
    return 0
  fi
  mkdir -p -- "$TOOLKIT_ROOT/releases"
  [[ ! -e "$STAGE_PATH" && ! -L "$STAGE_PATH" ]] || die "candidate staging collision"
  mkdir -m 0700 -- "$STAGE_PATH"
  journal_write "candidate_construction"
  artifact_dir="$STAGE_PATH/.artifacts"
  mkdir -m 0700 -- "$artifact_dir"
  provision_python "$STAGE_PATH" "$artifact_dir"
  maybe_failpoint during_candidate_construction
  provision_uv "$STAGE_PATH" "$artifact_dir"
  provision_manager "$STAGE_PATH" "$FINAL_RELEASE"
  provision_coding_tools "$STAGE_PATH" "$artifact_dir" "$FINAL_RELEASE"
  provision_tunnel_client "$STAGE_PATH" "$artifact_dir"
  stage_distribution_frontends "$STAGE_PATH"
  rm -rf -- "$artifact_dir"
  source_digest=$(manager_source_digest)
  product=$(product_version)
  write_install_json "$STAGE_PATH" "$source_digest" "$product"
  fsync_tree "$STAGE_PATH" "$STAGE_PATH/runtimes/python/bin/python3"
  mv -T -- "$STAGE_PATH" "$FINAL_RELEASE"
  fsync_path "$TOOLKIT_ROOT/releases"
  journal_write "candidate_finalized"
  maybe_failpoint after_candidate_finalization
}

commit_current() {
  local temp="$TOOLKIT_ROOT/.current.$TRANSACTION_ID.tmp"
  rm -f -- "$temp"
  ln -s -- "releases/$DIST_ID" "$temp"
  maybe_failpoint during_current_commit
  mv -Tf -- "$temp" "$TOOLKIT_ROOT/current"
  fsync_path "$TOOLKIT_ROOT"
}

check_active_authority() {
  local classification=$1 target release
  case "$classification" in
    absent) return 0 ;;
    recognized_existing)
      target=$(current_target); predecessor_release_valid "$TOOLKIT_ROOT/$target" || return 1; stable_entrypoints_predecessor_valid || return 1
      ;;
    standalone_distribution)
      target=$(current_target); release="$TOOLKIT_ROOT/$target"; release_validate "$release" || return 1; stable_entrypoints_standalone_valid || return 1
      ;;
    *) return 1 ;;
  esac
}

check_report() {
  local classification=$1 recovery_required=$2 candidate_known=$3 candidate_id=$4 installed_id=$5 install_required=$6 upgrade_required=$7 receipt_ok=$8 instances_valid=$9
  "$BOOTSTRAP_PYTHON" - "$classification" "$recovery_required" "$candidate_known" "$candidate_id" "$installed_id" "$install_required" "$upgrade_required" "$receipt_ok" "$INSTANCE_COUNT" "$instances_valid" "${10:-}" "${11:-}" "${12:-}" "${13:-}" "${workflow:-}" <<'PY'
import json,sys
classification,recovery,candidate_known,candidate_id,installed_id,install_required,upgrade_required,receipt_ok,count,instances_valid=sys.argv[1:11]
def b(v): return v=="true"
payload={
 "ok": classification != "foreign_or_ambiguous" and b(instances_valid),
 "mode":"check",
 "ownership":classification,
 "recovery_required":b(recovery),
 "candidate_distribution_id":candidate_id or None if b(candidate_known) else None,
 "installed_distribution_id":installed_id or None,
 "installed_product_version":sys.argv[11] or None,
 "candidate_product_version":sys.argv[12] or None,
 "installed_component_versions":json.loads(sys.argv[13]) if sys.argv[13] else None,
 "candidate_component_versions":json.loads(sys.argv[14]) if sys.argv[14] else None,
 "install_required":b(install_required),
 "upgrade_required": None if upgrade_required=="unknown" else b(upgrade_required),
 "receipt_consistent": None if receipt_ok=="unknown" else b(receipt_ok),
 "instance_count":int(count),
 "instances_valid":b(instances_valid),
}
if sys.argv[15]:
    w=payload["workflow"]=json.loads(sys.argv[15])
    # Earlier Setup versions render the preserved field but do not know
    # how to present the workflow object.
    payload["preserved"]=["settings, workspaces, credentials and inactive intent.\n"
                          "Migrate: "+(", ".join(w["migrate"]) or "none")+"\n"
                          "Restart sequentially: "+(", ".join(w["restart"]) or "none")+"\n"
                          "Retire: "+(", ".join(w["candidates"]+w["managed_mcp"]+w["archive"]) or "none")]
print(json.dumps(payload,sort_keys=True,separators=(",",":")))
PY
}

run_check() {
  local classification recovery_required=false candidate_known=false candidate_id="" installed_id="" install_required=false upgrade_required=unknown receipt_ok=unknown target release
  local workflow="" installed_product_version="" candidate_product_version="" installed_components="" candidate_components=""
  if [[ -e "$STATE_ROOT/maintenance-transaction.json" || -L "$STATE_ROOT/maintenance-transaction.json" || -e "$STATE_ROOT/distribution-transaction.json" || -L "$STATE_ROOT/distribution-transaction.json" || -e "$STATE_ROOT/instance-upgrade.json" || -L "$STATE_ROOT/instance-upgrade.json" ]] || compgen -G "$STATE_ROOT/imports/*.json" >/dev/null; then recovery_required=true; fi
  classification=$(classify_ownership_for_check)
  if [[ "$classification" == standalone_distribution ]]; then
    target=$(current_target); release="$TOOLKIT_ROOT/$target"
    installed_id=${target#releases/}
    installed_product_version=$("$BOOTSTRAP_PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["product_version"])' "$release/install.json")
    installed_components=$("$BOOTSTRAP_PYTHON" -c 'import json,sys; print(json.dumps({k:v["version"] for k,v in json.load(open(sys.argv[1]))["components"].items()}))' "$release/install.json")
    if receipt_consistent_with_release "$release"; then receipt_ok=true; else receipt_ok=false; fi
    validate_declarations_release "$release" || true
  elif [[ "$classification" == recognized_existing ]]; then
    validate_declarations_source || true
  elif [[ "$classification" == absent ]]; then
    validate_declarations_source || true
  else
    INSTANCE_COUNT=0; INSTANCES_VALID=false
  fi

  if [[ -n "$RELEASE_COMMIT" && -f "${INSTALL_LOCK:-$REPO/install-versions.lock}" && -f "$REPO/pyproject.toml" && -d "$REPO/src/workspace_mcp_manager" ]]; then
    validate_candidate_source
    strict_lock_validate "${INSTALL_LOCK:-$REPO/install-versions.lock}"
    validate_checkout_provenance
    candidate_known=true
    candidate_id="dist-$RELEASE_COMMIT"
    candidate_product_version=$(product_version)
    candidate_components=$("$BOOTSTRAP_PYTHON" -c 'import json,sys; print(json.dumps({k:v["version"] for k,v in json.load(open(sys.argv[1]))["components"].items()}))' "${INSTALL_LOCK:-$REPO/install-versions.lock}")
    case "$classification" in
      absent|recognized_existing) install_required=true; upgrade_required=false ;;
      standalone_distribution)
        if [[ "$installed_id" == "$candidate_id" ]]; then install_required=false; upgrade_required=false
        else install_required=true; upgrade_required=true; fi
        ;;
      *) install_required=false; upgrade_required=unknown ;;
    esac
  fi
  if ! $candidate_known && [[ -n "$installed_id" && -L "$release/bin/coding-tools-mcp" ]]; then
    candidate_id="$installed_id"
  fi
  if [[ -n "$candidate_id" ]] && ! $recovery_required && $INSTANCES_VALID; then
    workflow=$(MAINTENANCE_TARGET="$candidate_id" maintenance_run review) || { printf '%s\n' "$workflow"; exit 2; }
  fi
  check_report "$classification" "$recovery_required" "$candidate_known" "$candidate_id" "$installed_id" "$install_required" "$upgrade_required" "$receipt_ok" "$INSTANCES_VALID" "$installed_product_version" "$candidate_product_version" "$installed_components" "$candidate_components"
  [[ "$classification" != foreign_or_ambiguous && "$INSTANCES_VALID" == true ]]
}

finish_installation() {
  # The current selector and receipt are durable. Run the remaining work
  # with the new interpreter and services while retaining the account lock.
  BOOTSTRAP_PYTHON="$FINAL_RELEASE/runtimes/python/bin/python3"
  export WORKSPACE_MCP_BOOTSTRAP_PYTHON="$BOOTSTRAP_PYTHON"
  SCRIPT_DIR="$FINAL_RELEASE/distribution"
  MAINTENANCE_TARGET="$DIST_ID" MAINTENANCE_OPERATION="$1" CONFIRMATION="$WORKFLOW_FINGERPRINT" maintenance_run finish
  release_mutation_lock
  if $CONFIGURE; then exec "$PREFIX/bin/workspace-mcp-manager-tui"; fi
  exit 0
}

acquire_mutation_lock() {
  mkdir -p -- "$STATE_ROOT"
  chmod 0700 "$STATE_ROOT"
  exec 9>"$STATE_ROOT/distribution.lock"
  if ! flock -w "$LOCK_TIMEOUT_SECONDS" 9; then
    die "another distribution mutation holds the account-level lock"
  fi
  LOCK_HELD=true
}

release_mutation_lock() {
  if $LOCK_HELD; then
    flock -u 9 || true
    exec 9>&-
    LOCK_HELD=false
  fi
}

on_exit() {
  local status=$?
  trap - EXIT
  if ((status != 0)) && $IN_MUTATION && ! $RECOVERING && [[ -f "$STATE_ROOT/distribution-transaction.json" ]]; then
    set +e
    RECOVERING=true
    recover_transaction
    local recovery_status=$?
    if ((recovery_status != 0)); then
      printf '%s installer: rollback/recovery also failed (status %d)\n' "$PRODUCT_NAME" "$recovery_status" >&2
    fi
    set -e
  fi
  release_mutation_lock
  exit "$status"
}
trap on_exit EXIT

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ -f "$SCRIPT_DIR/../install.json" && -d "$SCRIPT_DIR/../manager" ]]; then
  INSTALLED_CONTEXT=true
  REPO=$(cd -- "$SCRIPT_DIR/.." && pwd -P)
else
  INSTALLED_CONTEXT=false
  REPO=$(cd -- "$SCRIPT_DIR/.." && pwd -P)
fi
ACCOUNT_HOME=${HOME:-}
PREFIX=""
REPOSITORY="$PRODUCTION_REPOSITORY"
RELEASE_REF="$PRODUCTION_REF"
RELEASE_COMMIT=""
UPGRADE=false
RECOVER_ONLY=false
CHECK=false
MAINTENANCE=""
MAINTENANCE_OPERATION=""
MAINTENANCE_TARGET=""
CONFIRMATION=""
EXPECTED_SETUP_FINGERPRINT=""
CONFIGURE=false
QUALIFICATION=false
QUALIFICATION_ARTIFACT_DIR=""
QUALIFICATION_FAILPOINT=""
LOCK_HELD=false
IN_MUTATION=false
RECOVERING=false
RECOVERY_RESULT="none"
MAINTENANCE_RECOVERY_RESULT=""

# Validate option values before dispatch can inspect or mutate the target.
validation_args=("$@")
for ((validation_index=0; validation_index<${#validation_args[@]}; validation_index++)); do
  validation_option=${validation_args[validation_index]}
  case "$validation_option" in
    --local-repo|--review-result-file|--account-home|--prefix|--repository|--ref|--release-ref|--release-commit|--repo|--qualification-artifact-dir|--qualification-failpoint|--expected-setup-fingerprint|--maintenance-preview|--maintenance-target|--confirmation)
      validation_value=${validation_args[validation_index+1]-}
      [[ -n "$validation_value" && "$validation_value" != --* ]] || die "$validation_option requires a value"
      ((validation_index+=1)) ;;
  esac
done
while (($#)); do
  case "$1" in
    --expected-setup-fingerprint) (($#>=2)) || die "expected preview fingerprint is required"; EXPECTED_SETUP_FINGERPRINT=$2; shift 2 ;;
    --maintenance-status) [[ -z "$MAINTENANCE" ]] || die "maintenance modes are mutually exclusive"; MAINTENANCE=status; shift ;;
    --maintenance-preview) (($#>=2)) || die "--maintenance-preview requires an action"; [[ -z "$MAINTENANCE" ]] || die "maintenance modes are mutually exclusive"; MAINTENANCE=preview; MAINTENANCE_OPERATION=$2; shift 2 ;;
    --maintenance-apply) [[ -z "$MAINTENANCE" ]] || die "maintenance modes are mutually exclusive"; MAINTENANCE=apply; shift ;;
    --maintenance-target) (($#>=2)) || die "--maintenance-target requires an ID"; MAINTENANCE_TARGET=$2; shift 2 ;;
    --confirmation) (($#>=2)) || die "--confirmation requires text"; CONFIRMATION=$2; shift 2 ;;
    --repo) (($#>=2)) || die "--repo requires a path"; REPO=$2; shift 2 ;;
    --account-home) (($#>=2)) || die "--account-home requires a path"; ACCOUNT_HOME=$2; shift 2 ;;
    --prefix) (($#>=2)) || die "--prefix requires a path"; PREFIX=$2; shift 2 ;;
    --repository) (($#>=2)) || die "--repository requires a URL"; REPOSITORY=$2; shift 2 ;;
    --release-ref) (($#>=2)) || die "--release-ref requires a ref"; RELEASE_REF=$2; shift 2 ;;
    --release-commit) (($#>=2)) || die "--release-commit requires a SHA"; RELEASE_COMMIT=$2; shift 2 ;;
    --upgrade) UPGRADE=true; shift ;;
    --recover-only) RECOVER_ONLY=true; shift ;;
    --check) CHECK=true; shift ;;
    --configure) CONFIGURE=true; shift ;;
    --qualification) QUALIFICATION=true; shift ;;
    --qualification-artifact-dir) (($#>=2)) || die "--qualification-artifact-dir requires a path"; QUALIFICATION_ARTIFACT_DIR=$2; shift 2 ;;
    --qualification-failpoint) (($#>=2)) || die "--qualification-failpoint requires a name"; QUALIFICATION_FAILPOINT=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done

[[ -n "$ACCOUNT_HOME" ]] || die "account home is unavailable"
if $RECOVER_ONLY && $UPGRADE; then die "--recover-only cannot be combined with --upgrade"; fi
if [[ -n "$MAINTENANCE" ]] && { $CHECK || $RECOVER_ONLY || $CONFIGURE || $UPGRADE; }; then die "maintenance modes cannot be combined with installation modes"; fi
if $CHECK && $RECOVER_ONLY; then die "--check and --recover-only are mutually exclusive"; fi
if $CHECK && $CONFIGURE; then die "--check cannot be combined with --configure"; fi
if $RECOVER_ONLY && $CONFIGURE; then die "--recover-only cannot be combined with --configure"; fi
if [[ -n "$QUALIFICATION_ARTIFACT_DIR" || -n "$QUALIFICATION_FAILPOINT" ]]; then
  $QUALIFICATION || die "qualification artifact/failpoint options require --qualification"
fi

for command in realpath; do require_command "$command"; done
bootstrap_python_check
REPO=$(absolute_path "$REPO")
ACCOUNT_HOME=$(absolute_path "$ACCOUNT_HOME")
if [[ -z "$PREFIX" ]]; then PREFIX="$ACCOUNT_HOME/.local"; fi
PREFIX=$(absolute_path "$PREFIX")
INSTALL_LOCK="$REPO/install-versions.lock"
if [[ "$(uname -m)" == aarch64 && -f "$REPO/install-versions.aarch64.lock" ]]; then
  INSTALL_LOCK="$REPO/install-versions.aarch64.lock"
fi
if [[ -n "$QUALIFICATION_ARTIFACT_DIR" ]]; then QUALIFICATION_ARTIFACT_DIR=$(absolute_path "$QUALIFICATION_ARTIFACT_DIR"); fi
TOOLKIT_ROOT="$PREFIX/lib/workspace-mcp-manager"
STATE_ROOT="$ACCOUNT_HOME/.local/state/workspace-mcp-manager"

installation_state_fingerprint() {
  "$BOOTSTRAP_PYTHON" - "$ACCOUNT_HOME" "$PREFIX" <<'PYFINGERPRINT'
import hashlib,json,pathlib,sys,os
home,prefix=[pathlib.Path(p).resolve() for p in sys.argv[1:]]
registry=home/'.config/workspace-mcp-manager/instances'
current=prefix/'lib/workspace-mcp-manager/current'
state=home/'.local/state/workspace-mcp-manager'
files=sorted(registry.glob('*.json'))
files.extend(p for p in [state/'distribution.json', state/'distribution-transaction.json', state/'maintenance-transaction.json', state/'instance-upgrade.json'] if p.exists() or p.is_symlink())
entries={}
for name in ['workspace-mcp-manager','workspace-mcp-manager-tui','workspace-mcp-reboot','workspace-mcp-manager-upgrade','workspace-mcp-manager-setup']:
 p=prefix/'bin'/name
 if p.is_symlink(): entries[name]={'symlink':os.readlink(p)}
 elif p.exists(): entries[name]={'file':hashlib.sha256(p.read_bytes()).hexdigest()}
payload={'current':os.readlink(current) if current.is_symlink() else None,
         'files':[(str(p),hashlib.sha256(p.read_bytes()).hexdigest()) for p in files], 'entrypoints':entries}
print(hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest())
PYFINGERPRINT
}

enforce_setup_preview() {
  [[ -n "$EXPECTED_SETUP_FINGERPRINT" ]] || return 0
  [[ "$(installation_state_fingerprint)" == "${EXPECTED_SETUP_FINGERPRINT%%:*}" ]] \
    || die "installation state changed after preview; inspect again"
}

prepare_setup_recovery() {
  local destination="$STATE_ROOT/setup-recovery" source name
  [[ ! -L "$destination" ]] || die "foreign recovery capsule"
  mkdir -p -- "$destination"
  chmod 0700 "$destination"
  for name in install.sh setup.sh maintenance.py upgrade_state.py bootstrap-python.sh lock_validate.py; do
    case "$name" in
      bootstrap-python.sh|lock_validate.py) source="$REPO/scripts/$name" ;;
      install.sh) source="$REPO/scripts/install.sh" ;;
      setup.sh) source="$REPO/bootstrap.sh" ;;
      maintenance.py) source="$REPO/src/workspace_mcp_manager/maintenance.py" ;;
      upgrade_state.py) source="$REPO/src/workspace_mcp_manager/upgrade_state.py" ;;
    esac
    [[ -f "$source" && ! -L "$source" && ! -L "$destination/$name" ]] || die "unsafe recovery capsule input"
    atomic_file_from_stdin "$destination/$name" 0700 <"$source"
  done
}

maintenance_run() {
  local action=$1 helper
  if [[ -f "$SCRIPT_DIR/maintenance.py" ]]; then
    helper="$SCRIPT_DIR/maintenance.py"
  else
    helper="$REPO/src/workspace_mcp_manager/maintenance.py"
  fi
  [[ -f "$helper" && ! -L "$helper" ]] || die "maintenance backend is unavailable"
  local args=(--action "$action" --account-home "$ACCOUNT_HOME" --prefix "$PREFIX")
  $LOCK_HELD && args+=(--lock-held)
  [[ -z "$MAINTENANCE_OPERATION" ]] || args+=(--operation "$MAINTENANCE_OPERATION")
  [[ -z "$MAINTENANCE_TARGET" ]] || args+=(--target "$MAINTENANCE_TARGET")
  [[ -z "$CONFIRMATION" ]] || args+=(--confirmation "$CONFIRMATION")
  "$BOOTSTRAP_PYTHON" -B -I -S "$helper" "${args[@]}"
}

if [[ -n "$MAINTENANCE" ]]; then
  ! $CHECK && ! $RECOVER_ONLY && ! $CONFIGURE && ! $UPGRADE || die "maintenance modes cannot be combined with installation modes"
  case "$MAINTENANCE" in
    status) maintenance_run status; exit $? ;;
    preview) maintenance_run preview; exit $? ;;
    apply)
      preflight_read_only
      acquire_mutation_lock
      [[ ! -e "$STATE_ROOT/instance-upgrade.json" && ! -L "$STATE_ROOT/instance-upgrade.json" ]] || die "resume the pending instance upgrade through Setup Maintenance first"
      [[ ! -e "$STATE_ROOT/distribution-transaction.json" && ! -L "$STATE_ROOT/distribution-transaction.json" && ! -e "$STATE_ROOT/maintenance-transaction.json" && ! -L "$STATE_ROOT/maintenance-transaction.json" ]] || die "recover the pending transaction before applying maintenance"
      if compgen -G "$STATE_ROOT/imports/*.json" >/dev/null; then die "recover pending legacy imports first"; fi
      maintenance_run apply
      exit $?
      ;;
  esac
fi

if $CHECK; then
  preflight_read_only
  run_check
  exit $?
fi

if ! $RECOVER_ONLY && [[ -z "$RELEASE_COMMIT" ]]; then
  die "installation requires acquisition provenance. For the remote release run: bash bootstrap.sh. For this clean checkout run: bash scripts/setup-local.sh"
fi
for command in flock sha256sum stat find sort grep awk cat cp mv ln readlink chmod dirname date; do require_command "$command"; done
acquire_mutation_lock
enforce_setup_preview
if [[ -e "$STATE_ROOT/instance-upgrade.json" || -L "$STATE_ROOT/instance-upgrade.json" ]]; then
  [[ -z "$EXPECTED_SETUP_FINGERPRINT" ]] || die "pending instance work changed after review"
  [[ "$(classify_ownership)" == standalone_distribution ]] || die "cannot establish instance recovery authority"
  active="$TOOLKIT_ROOT/$(current_target)"
  receipt_consistent_with_release "$active" || die "instance recovery requires a verified active receipt"
  if [[ -L "$active/bin/coding-tools-mcp" ]]; then
    if recovered=$(BOOTSTRAP_PYTHON="$active/runtimes/python/bin/python3" SCRIPT_DIR="$active/distribution" maintenance_run resume); then :
    else printf '%s\n' "$recovered"; exit 2; fi
  else
    # Older releases take their own account lock in the public recovery worker.
    release_mutation_lock
    "$active/bin/workspace-mcp-manager" instance upgrade recover >&2 || die "instance recovery did not complete"
    acquire_mutation_lock
  fi
  [[ ! -e "$STATE_ROOT/instance-upgrade.json" && ! -L "$STATE_ROOT/instance-upgrade.json" ]] || die "instance recovery is incomplete"
  RECOVERY_RESULT=instances_recovered
fi
if [[ -e "$STATE_ROOT/maintenance-transaction.json" || -L "$STATE_ROOT/maintenance-transaction.json" ]] || compgen -G "$STATE_ROOT/imports/*.json" >/dev/null; then
  [[ -z "$EXPECTED_SETUP_FINGERPRINT" ]] || die "pending maintenance changed after review"
  [[ ! -e "$STATE_ROOT/distribution-transaction.json" && ! -L "$STATE_ROOT/distribution-transaction.json" ]] || die "overlapping distribution and maintenance journals require inspection"
  if MAINTENANCE_RECOVERY_RESULT=$(maintenance_run recover); then :
  else printf '%s\n' "$MAINTENANCE_RECOVERY_RESULT"; exit 2; fi
fi
recover_transaction

if $RECOVER_ONLY; then
  classification=$(classify_ownership)
  if [[ "$classification" == standalone_distribution ]]; then
    target=$(current_target); release="$TOOLKIT_ROOT/$target"
    release_validate "$release" || die "active standalone distribution is invalid"
    stable_entrypoints_standalone_valid || ensure_stable_entrypoints_postcommit
    if ! receipt_consistent_with_release "$release"; then repair_receipt_for_release "$release"; fi
  elif [[ "$classification" == recognized_existing ]]; then
    check_active_authority "$classification" || die "recognized predecessor is invalid"
  elif [[ "$classification" != absent ]]; then
    die "cannot recover foreign or ambiguous distribution ownership"
  fi
  release_mutation_lock
  "$BOOTSTRAP_PYTHON" - "$RECOVERY_RESULT" "$classification" "$MAINTENANCE_RECOVERY_RESULT" <<'PY'
import json,sys
payload=json.loads(sys.argv[3]) if sys.argv[3] else {}
result=payload.pop("result", sys.argv[1])
payload.update(ok=True,action="recover",recovery_result=result,ownership=sys.argv[2])
print(json.dumps(payload,sort_keys=True,separators=(",",":")))
PY
  exit 0
fi

preflight_read_only
validate_candidate_source
strict_lock_validate "${INSTALL_LOCK:-$REPO/install-versions.lock}"
validate_checkout_provenance
validate_declarations_source || die "existing declaration validation failed: $VALIDATION_ERROR"

DIST_ID="dist-$RELEASE_COMMIT"
FINAL_RELEASE="$TOOLKIT_ROOT/releases/$DIST_ID"
PREVIOUS_CLASSIFICATION=$(classify_ownership)
LEGACY_REBOOT_TARGET=""
if legacy_reboot_entrypoint; then LEGACY_REBOOT_TARGET=$(readlink -- "$PREFIX/bin/workspace-mcp-reboot"); fi
[[ "$PREVIOUS_CLASSIFICATION" != foreign_or_ambiguous ]] || die "foreign or ambiguous distribution ownership blocks installation"
PREVIOUS_CURRENT=$(current_target || true)
PREVIOUS_RECEIPT_ID=$(receipt_distribution_id || true)
review=$(MAINTENANCE_TARGET="$DIST_ID" maintenance_run review) || { printf '%s\n' "$review"; exit 2; }
WORKFLOW_FINGERPRINT=$("$BOOTSTRAP_PYTHON" -c 'import json,sys; print(json.load(sys.stdin)["fingerprint"])' <<<"$review")
if [[ "$EXPECTED_SETUP_FINGERPRINT" == *:* && "${EXPECTED_SETUP_FINGERPRINT#*:}" != "$WORKFLOW_FINGERPRINT" ]]; then
  die "migration or cleanup changed after preview; inspect again"
fi

if [[ "$PREVIOUS_CLASSIFICATION" == standalone_distribution && "$PREVIOUS_CURRENT" == "releases/$DIST_ID" ]]; then
  release_validate "$FINAL_RELEASE" "$RELEASE_COMMIT" || die "current immutable release is corrupt"
  validate_release_runtime "$FINAL_RELEASE"
  validate_declarations_release "$FINAL_RELEASE" || die "current release cannot parse existing declarations: $VALIDATION_ERROR"
  if receipt_consistent_with_release "$FINAL_RELEASE" && stable_entrypoints_standalone_valid; then
    finish_installation noop
  fi
fi

if [[ "$PREVIOUS_CLASSIFICATION" == standalone_distribution && "$PREVIOUS_CURRENT" != "releases/$DIST_ID" ]] && ! $UPGRADE; then
  die "a different standalone distribution is installed; use workspace-mcp-manager-upgrade"
fi

CANDIDATE_PREEXISTING=false
if [[ -e "$FINAL_RELEASE" || -L "$FINAL_RELEASE" ]]; then
  [[ -d "$FINAL_RELEASE" && ! -L "$FINAL_RELEASE" ]] || die "immutable release path collision: $FINAL_RELEASE"
  release_validate "$FINAL_RELEASE" "$RELEASE_COMMIT" || die "pre-existing immutable release is incomplete/corrupt"
  CANDIDATE_PREEXISTING=true
fi

prepare_setup_recovery

TRANSACTION_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$-$RANDOM"
OPERATION="install"
[[ "$PREVIOUS_CLASSIFICATION" == standalone_distribution ]] && OPERATION="upgrade"
[[ "$PREVIOUS_CLASSIFICATION" == recognized_existing ]] && OPERATION="migration"
STAGE_PATH="$TOOLKIT_ROOT/releases/.stage-$DIST_ID-$TRANSACTION_ID"
RECEIPT_TEMP="$STATE_ROOT/.distribution.json.$TRANSACTION_ID.tmp"
CREATED_ENTRYPOINTS=""
IN_MUTATION=true
journal_write "journal_persisted"
maybe_failpoint after_journal_persistence

construct_candidate
release_validate "$FINAL_RELEASE" "$RELEASE_COMMIT" || die "finalized candidate manifest validation failed"
validate_release_runtime "$FINAL_RELEASE"
validate_declarations_release "$FINAL_RELEASE" || die "candidate release cannot parse existing declarations: $VALIDATION_ERROR"

prepare_receipt "$FINAL_RELEASE" "$RECEIPT_TEMP"
journal_write "receipt_prepared"
maybe_failpoint after_receipt_preparation

prepare_stable_entrypoints_precommit
journal_write "ready_to_commit"
commit_current
journal_write "current_committed"
maybe_failpoint after_current_commit

[[ "$(current_target)" == "releases/$DIST_ID" ]] || die "current commit verification failed"
release_validate "$FINAL_RELEASE" "$RELEASE_COMMIT" || die "committed candidate content validation failed"
ensure_setup_entrypoint
stable_entrypoints_standalone_valid || die "stable entrypoint projection is invalid after commit"
maybe_failpoint during_receipt_publication
publish_receipt "$RECEIPT_TEMP"
journal_write "receipt_published"
maybe_failpoint after_receipt_publication
receipt_consistent_with_release "$FINAL_RELEASE" || die "published receipt does not match committed release"
maybe_failpoint before_journal_resolution
resolve_journal
IN_MUTATION=false
finish_installation "$OPERATION"
