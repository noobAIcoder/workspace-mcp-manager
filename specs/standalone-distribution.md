# Standalone GitHub distribution

Status: **NORMATIVE DISTRIBUTION SPECIFICATION**

This specification owns installation, local upgrade, immutable runtime selection,
and GitHub release-channel promotion for `workspace-mcp-manager`. It supersedes
only the shared-toolkit installer portion of P15. P15 remains authoritative for
developer-tool audit/provisioning unrelated to distribution installation.

## Unified distribution, revision 3

This section takes precedence for new installations and upgrades. Existing
unpatched schema 3 and Manager-only schema 4 releases MUST remain readable
for inspection, migration and recovery.

1. The sole installer MUST stage Manager, TUI, Python, uv, patched Coding
   Tools MCP and Tunnel Client together. Use the complete schema 3 layout.
   Record the patch revision in components.coding_tools_mcp.patch_revision.
   The installer MUST verify the platform locks, wheel hashes, patch inputs
   and outputs and both runtime entry points before activation. Runtime use
   MUST NOT add bytecode to an immutable release.
2. Activation MUST preserve declarations and running services. Defaults
   MUST select both executables from this release. A bundled installation
   MUST NOT create or select another independent MCP installation.
3. A reviewed upgrade MUST migrate both executable paths serially, skip
   current instances, preserve all other settings and stopped/absent intent,
   and qualify each changed instance before continuing. It MUST reject
   unrelated changes, restore a failed switch and support interrupted
   recovery without repeating completed switches.
4. One installation request MUST coordinate recovery, candidate validation,
   review, activation, serial migration, verification and cleanup. The
   installer MUST run the last stages with the verified target release.
   It MUST also run them for an already-current target. It MUST use the
   existing instance and maintenance services under account serialization.
   It MUST NOT require a separate migration or cleanup command.
5. Before removal, verify health, immutable runtime paths, ownership and
   references. Recheck the reviewed state under lock. Incomplete inspection,
   drift or uncertainty MUST block unsafe changes. Preserve independent
   software, workspaces, credentials, profiles, isolation and data.
6. Report success only after verifying the selector, manifest, receipt,
   command links, instance state and absence of outstanding retirement work.
   An incomplete result MUST identify the failed stage and committed work.
   A retry MUST skip completed switches and finish remaining work.

## Historical Manager-only releases (managed Coding Tools MCP, revision 1)

For schema 4 this section supersedes the bundled product, runtime defaults,
automatic refresh and guided provisioning rules below. Schema 3 recovery
MUST retain its original interpretation.

1. A Manager release MUST ship the existing wheel lock and compatibility
   patches. Manager installation and upgrade MUST preserve the independent
   MCP and tunnel installations, declarations and live services.
2. The Components screen and host CLI MUST offer the same explicit MCP
   install/update operation. It MUST verify the locked PyPI wheels, apply
   only exact compatible patches and test the result before selection.
   A failed installation MUST preserve the current build. An identical
   build MUST be reusable offline. Show the upstream version and patch
   revision separately from available upstream updates.
3. Preserve the 32-command and 16 MiB limits with 3600-second in-memory
   retention. Report actual Landlock and mutation enforcement, path and
   environment denials and toolchain discovery without changing PATH or
   access. In trusted mode only, add file reads for /etc/passwd,
   /var/lib/dpkg/status and /var/lib/dpkg/triggers/{File,Unincorp} and
   listing for /var/lib/dpkg/updates. Check opened object types without
   following final symlinks. Workspace checks and write rules MUST remain.
4. New instances MUST default to the verified managed executable when
   installed and retain manual selection. Store concrete executable paths.
   Permit one additional managed environment only during replacement.
   Preserve both while referenced. After successful replacement remove
   only an owned superseded build with no declaration, service, process
   or pending recovery reference. Uncertain references MUST block removal.
5. Update MCP MUST support one, several or all instances through the
   existing reviewed upgrade, lock, journal and host reconciler. Revalidate
   the preview before applying. Only mcp.binary MAY change. Skip unchanged
   instances. Preserve stopped and absent intent. Verify each selected
   instance before proceeding. A running instance MAY restart its own
   MCP and dependent tunnel. All other instances MUST remain available.
6. On failure stop the batch, restore and verify the affected declaration
   and deployment, and retain completed migrations. Interrupted work or a
   failed restoration MUST remain recoverable. Leave external runtimes
   and historical distributions alone.

## Product boundary

The atomic installed product is:

```text
workspace-mcp-manager
workspace-mcp-manager-tui
workspace-mcp-reboot
workspace-mcp-manager-upgrade
workspace-mcp-manager-setup
distribution-owned CPython
distribution-owned uv
distribution-owned coding-tools-mcp
distribution-owned tunnel-client
```

Production acquisition is fixed to:

```text
repository = https://github.com/noobAIcoder/workspace-mcp-manager.git
ref        = refs/heads/release
```

Qualification/development code MAY explicitly override the ref/repository. A
receipt, environment variable, Git configuration, or arbitrary local config
MUST NOT redirect the production channel.

## Distribution layout

```text
~/.local/lib/workspace-mcp-manager/
├── releases/
│   └── dist-<release-commit>/
│       ├── bin/
│       ├── manager/
│       ├── runtimes/python/
│       ├── runtimes/coding-tools-mcp/
│       ├── runtimes/tunnel-client/
│       ├── tools/uv/
│       ├── distribution/
│       └── install.json
└── current -> releases/dist-<release-commit>
```

Stable manager commands MUST target `current/bin/<name>` and MUST NOT identify an
individual release. The setup maintenance command uses the retained-release
anchor defined in the interactive setup contract below. Stable
`coding-tools-mcp` and `tunnel-client` command links MUST select the active
bundle through `current`. The installer MUST NOT replace independent commands.
It MUST reject a collision before activation. The bundled uv stays private.

## Normative invariants

### DIST-01 — Sole mutation authority

`scripts/install.sh` is the only distribution transaction authority.
`scripts/install_toolkit.sh`, if retained, MUST do nothing except `exec`
`scripts/install.sh` with the original arguments.

### DIST-02 — Complete immutable release

Every candidate MUST contain all manager files, runtime/tooling inputs, wrappers,
frontends, manifests, and locked dependencies before activation. Installed
manager/TUI execution MUST use the pinned distribution Python and MUST NOT depend
on mutable host Python. A finalized release MUST NOT be modified in place.

### DIST-03 — Atomic commit authority

For installation, update, migration, and deliberate rollback, the sole transaction
commit point is atomic replacement of `current`. Uninstall uses the quarantine
commit defined in the interactive setup contract below. Before the
switch, the previous distribution remains authoritative. After a successful
switch the candidate is authoritative and recovery MUST converge forward.

### DIST-04 — Receipt is evidence

`~/.local/state/workspace-mcp-manager/distribution.json` describes the committed,
verified distribution. It does not select authority. Missing/stale receipt data
after commit is recoverable evidence drift.

### DIST-05 — Deterministic recovery

Every mutating operation MUST recover an unfinished distribution transaction
before beginning a new one. Recovery MUST inspect actual filesystem/current state
and converge to exactly the complete previous distribution or complete committed
candidate; deleting a journal without convergence is forbidden.

### DIST-06 — Fail-closed ownership

Ownership classification is exactly:

```text
absent
recognized_existing
standalone_distribution
foreign_or_ambiguous
```

Foreign, malformed, mixed, partial, or ambiguous resources MUST NOT be adopted,
overwritten, repaired, or re-owned automatically. Only explicitly recognized
predecessor state MAY be migrated.

### DIST-07 — Instance authority

Activation MUST NOT change deployments. After activation the installer MUST
delegate changes to the instance upgrade service and normal reconciler.
They MUST preserve unrelated settings, Git configuration and credentials.

### DIST-08 — Immutable instance paths

The workflow MUST update both runtime paths for all managed declarations,
including custom paths. It MUST NOT store a moving command link in a declaration.

### DIST-09 — Executing-release runtime authority

New or explicitly reconfigured candidates derive bundled runtime defaults from
the immutable distribution containing the executing manager process. They MUST
NOT re-read `current` to choose runtime defaults after process launch. Persisted
paths are canonical absolute release-specific paths and normally MUST NOT contain
`/current/` or `~`.

Source execution outside a valid installed distribution MUST use an explicit,
deterministic fallback and MUST NOT pretend that the source checkout is `current`.

### DIST-10 — Exact acquisition provenance

Production acquisition MUST establish and cross-check canonical repository,
requested canonical ref, exact fetched commit, and detached checkout HEAD.

### DIST-11 — Fixed production channel

Production bootstrap/upgrade uses the fixed repository/ref above. Only explicit
qualification/development flags may override them.

### DIST-12 — Credential isolation

Distribution operations MUST NOT authenticate GitHub/Codex or create, inspect,
copy, import, or persist credentials. Secrets MUST NOT enter release manifests,
receipts, journals, logs, diagnostics, or qualification evidence.

### DIST-13 — Read-only check

`install.sh --check` performs no persistent managed mutation and no remote update
lookup. Remote availability belongs to `workspace-mcp-manager-upgrade --check`.

### DIST-14 — Serialized mutation

Exactly one account-level distribution installation, upgrade, migration, rollback,
uninstall, or recovery operation may mutate state at a time.

### DIST-15 — Offline rollback/recovery

Recovery of an existing transaction and rollback of uncommitted local state MUST
require no network acquisition.

### DIST-16 — Retention

Retain side-by-side distributions only for upgrade or recovery. After a
successful migration, remove verified inactive distributions and superseded
Manager-owned MCP environments. Preserve historical schema 2 toolkit contents
in a private backup. Never delete an unverified or referenced program.
Cleanup failure MUST preserve the active deployments and permit retry.
Interrupted quarantine deletion MUST validate remaining contents before retry.

### DIST-17 — Exact promotion

`release` MUST point to the exact qualified `main` SHA. It contains no release-only
commit, advances by fast-forward only, and published tags never move.

## Transaction contract

Durable journal:

```text
~/.local/state/workspace-mcp-manager/distribution-transaction.json
```

The journal MUST exist before the first persistent manager-owned staging
mutation. It contains only non-secret recovery data for previous authority and
candidate provenance/paths. Candidate construction, immutable finalization, and
prepared receipt occur before `current` replacement.

After commit, completion is:

```text
validate current
→ validate stable entrypoints
→ atomically publish prepared receipt
→ fsync receipt parent
→ durably resolve journal
```

Pre-commit failure recovers the previous authority. Post-commit failure recovers
the candidate. `--recover-only` performs local recovery only and starts no new
network/install transaction.

## Input locking

`install-versions.lock` is strict JSON data. Its parser MUST reject duplicate
keys, unknown/missing fields, unsupported schema versions, malformed identities,
wrong platform/architecture, and digest mismatch. Lock content is never executed.
`validator_id` only selects installer-owned validation logic.

Every external component records exact version/source identity/acquisition
location/SHA-256/platform/architecture and expected observable identity.

## Complete-content manifest anchor

`install.json` MUST contain a deterministic content manifest for every other
distribution-owned immutable regular file and symlink, including SHA-256 and
required mode for regular files and exact target/mode for symlinks. It MUST NOT
attempt to embed the SHA-256 of its own final bytes because that would create an
unsatisfiable cryptographic self-reference.

The pre-commit prepared receipt MUST instead contain the exact SHA-256 of the
final `install.json`. Complete immutable release integrity is therefore anchored
as:

```text
distribution.json
  -> SHA-256 of install.json
  -> deterministic manifest of every other immutable release file/symlink
```

This split does not make the receipt commit authority; `current` remains the sole
authoritative selector under DIST-03/DIST-04.

## Acquisition frontends

`bootstrap.sh` downloads no credentials and performs an isolated Git fetch,
resolves one exact commit, checks it out detached, verifies HEAD, and invokes the
new checkout's `scripts/install.sh` with explicit provenance.

The installed `workspace-mcp-manager-upgrade` first invokes its own immutable
`install.sh --recover-only`, then acquires the fixed production channel and invokes
the newly acquired checkout's `scripts/install.sh --upgrade`. The old installer
does not implement new-candidate upgrade semantics.

Ambient Git configuration capable of redirecting acquisition, including global
or system config and `url.*.insteadOf`, MUST be neutralized for production fetch.

## Supported host profiles and qualification

The original live qualification target (historical evidence remains scoped to it):

```text
WSL2
Ubuntu 24.04
x86_64
systemd --user available
```

Distribution installation never invokes `sudo`. Guided host preparation is a
separate reviewed stage that MAY invoke sudo for packages and WSL configuration.
Host Python >=3.10 validates acquisition locks; a temporary digest-checked locked
Python supplies package validation when needed. Installed product execution uses
the pinned distribution Python. System `pip` and system `uv` are not prerequisites.

## Qualification authority

Qualification MUST cover strict lock parsing, complete immutable manifests,
ownership classification, clean install, predecessor migration, NOOP reinstall,
A→B upgrade, pre/post-commit failure and hard-interruption recovery, digest and
collision failures, declaration compatibility, serialization, read-only check,
receipt/provenance, instance preservation, immutable runtime selection, exact
Git acquisition, exact-main qualification, exact-SHA release promotion, public
release bootstrap, installed local upgrade, and full manager regression.

Use disposable installations on supported WSL2 and native ARM64 profiles.
Verify clean installation and three consecutive upgrades including installed
Setup, one complete distribution after each run, idempotency, interruption
and retry. Exercise seven running instances and one intentionally stopped
instance, absent intent and arbitrary counts. Verify all patches and isolation.
Run PostgreSQL 17 through managed MCP in a temporary cluster with Unix
sockets only. Verify disabled TCP, a successful query, shutdown and cleanup.

No PASS may be claimed for an unexecuted check or transport timeout.

## Interactive setup and deliberate maintenance (2026-10-17)

The accepted setup-menu plan adds a Bash numbered menu, available from bootstrap
and the installed `workspace-mcp-manager-setup` command. Interactive terminals
open it by default. Automation explicitly selects `--non-interactive`;
the installed upgrade command MUST support unattended use. Existing target-home/prefix
options remain available without an interactive settings editor.

Menu opening MUST inspect local state without acquisition or mutation.
Unavailable actions MUST explain why. All changes require inspect, preview,
confirmation (default Cancel), execution, and a refreshed result. EOF cancels;
progress reports phases rather than speculative percentages.

### Guided setup navigation

Setup MUST explain verified installation state and recommend installation for an
absent manager, upgrading for a recognized predecessor, opening the instance
manager for an installed standalone release, or recovery for pending work.
Failed or unknown inspection MUST NOT be represented as absence, zero configured
instances, or a healthy installation. Release identity, not product-version
equality, determines whether a release is already current.

Setup MUST offer one **Install or upgrade** operation. Retain instance
management, Maintenance, installation details and conditional legacy import.
Maintenance MUST retain recovery, rollback and uninstall. Restore selection
MUST exclude the active release and historical predecessors. Blank or 0
cancels a selection. EOF MUST exit safely.

Manager predecessor upgrading MUST be distinguished from importing legacy
toolkit instances. Guided tasks explain their effects before inspection and
preview, preserve existing confirmation and fingerprint safeguards, and refresh
authoritative status after operations. Successful installation/upgrading offers
opening the instance manager, returning to setup, or exiting; explicit
`--configure` retains its existing behavior. Results distinguish completion,
cancellation, blocking, and interruption, and identify actionable next steps.

Full release IDs, runtime versions, selected account home/prefix, prerequisites,
and technical diagnostics belong in Installation details. Verified product
versions MAY appear in summaries; unavailable versions remain unknown. Check
reports add nullable `installed_product_version` and `candidate_product_version`
fields; all existing machine-readable fields and automation flags retain their
semantics. Setup MUST handle older backends without the added fields.

Distribution maintenance remains delegated to scripts/install.sh. Additive
structured previews identify affected releases, instances, preserved data,
blockers, and a fingerprint rechecked under the distribution lock before apply.
Foreign ownership, malformed manifests/journals, and changed preview state block
mutation. Recovery takes precedence over another maintenance transaction.

Rollback MUST validate a selected retained standalone release, its runtime
identities and declaration compatibility before activation. It switches manager
entry points/current and repairs receipt evidence transactionally, preserving
all instance declarations and service/runtime paths. Recovery must converge to
the original or selected complete release. A maintenance-capable release MUST
remain accessible through the setup entry point even if current selects a release
that predates setup. This setup entry point alone may reference a retained
immutable release rather than current; it is validated as owned content.

Uninstall MUST show affected deployments and request the literal UNINSTALL.
Confirmed removal uses the existing host lifecycle reconciler, retaining
original declarations and removed persistent profiles/logs in a mode-0700
backup. Credential directories and workspaces MUST remain untouched. Records
remain absent/stopped after deployment removal; reinstall MUST NOT redeploy
them automatically. Failures halt deletion of program files and identify
completed removals and remaining work. Removing multiple deployments is not
one atomic transaction. Uninstall MUST refuse unknown or changed files and
remaining services referencing the distribution.

After successful deployment removal and ownership revalidation, uninstall
atomically moves the owned distribution root to a journaled sibling quarantine;
this rename is the uninstall commit point, specializing DIST-03. Recovery then
converges forward by removing only exact owned entry points, the install receipt,
and validated quarantine contents. Protected backups, user configuration,
credentials, workspaces, and logs survive. Recovery and uninstall require no
network access. Old installation journals remain supported; maintenance
journals are distinct and validated before use. DIST-16 governs retirement.

Confirmed uninstall specializes DIST-16: after all deployments are absent,
program releases may be removed despite references in preserved absent declaration
records. Those records require explicit runtime reconfiguration before future
redeployment. Historical schema-2 toolkit releases are preserved whole in the
private backup; they are not selectable standalone rollback targets.

Successful installation/update refreshes the setup anchor to the newly committed
maintenance-capable release. Deliberate rollback retains that anchor so older
manager releases remain manageable. Installations also stage a private offline
recovery capsule before starting their first transaction, so recovery does not
depend on a completed release or a surviving temporary acquisition directory.

### Full manager and instance upgrade

Recover pending transactions before new work. Interactive installation MUST
obtain one default-cancel confirmation after candidate inspection. Show the
target, affected instances, expected restarts and proposed cleanup. Recheck
the review before mutation. An explicit non-interactive request authorizes
the same workflow. Read-only checks MUST NOT start recovery or migration.
The handoff MUST allow cleanup when launched by installed Setup or upgrade,
including predecessor versions. Independent processes MUST remain protected.

Public manager operations are `instance upgrade preview --all`, `instance upgrade
apply --preview PATH --expected-preview-fingerprint VALUE`, and `instance upgrade
recover`. They use the host execution boundary. The target MUST be the immutable,
verified executing distribution. Preview MUST cover all canonical declarations,
original/candidate fingerprints, exact runtime-path replacements (including
custom paths), lifecycle intent, restart policy, authoritative plans and blockers.
Only MCP and tunnel binary paths change; other settings and credential references
MUST be preserved. Changed running instances MUST reconcile and restart as required.
Current instances MUST skip restarts; present/stopped instances MUST remain stopped. Absent
declarations receive new runtime references without deployment.

Before changing an instance, apply MUST durably back up original declarations in
a private directory and persist a versioned `instance-upgrade.json` transaction.
Its pinned target, original/candidate snapshots and fingerprints, restart policy,
and per-instance progress support deterministic recovery. Credentials stay in
place and are not copied. Distribution maintenance and conflicting registry or
lifecycle mutations MUST be excluded, with a narrowly scoped internal capability
for the upgrade worker. Keep backups. Retain old releases until DIST-16 permits cleanup.

Instances are processed in lexical order. The first update, apply or verification
failure stops further processing and reports completed, failed and remaining IDs.
Recovery MUST validate the journal, target, backups and current declarations,
recover/reconcile unfinished instance apply work, verify completed instances, and
resume the remainder. Completed instances MUST NOT be restarted again by resume;
unexpected drift blocks recovery. Durable applied evidence MUST distinguish an
apply that committed immediately before interruption from one still incomplete.
At most one instance MAY restart at a time. On a failed switch restore and
verify only that instance. Preserve completed migrations, halt the batch and
skip cleanup. Keep a recoverable journal if restoration fails. Offline Setup
and Maintenance MUST recognize pending operations with Python 3.10. Exclude
OS and developer tool updates, legacy import and whole-fleet rollback.

### Setup inspection compatibility

Read-only setup inspection uses the standalone standard-library backend and
supports Python 3.10. Installation and package operations require Python 3.11
or newer; acquisition selects the immutable distribution runtime, a suitable host
interpreter, or a temporary locked runtime, without changing the account's PATH
or default Python. Offline recovery remains compatible with Python 3.10.
Inspection failures must display
the underlying diagnostic. A detected legacy `workspace-mcp` toolkit is reported
separately from the manager installation and does not establish manager ownership
or authorize changes to existing services.

## Legacy instance import and toolkit replacement

The setup menu MUST offer Import and replace legacy toolkit. It MUST discover
legacy instances before manager installation, guide confirmed installation when
needed without stopping legacy services, then obtain separate confirmation of a
fingerprinted migration preview and connection interruption. Multiple selections
MUST run sequentially, stopping on first failure. Unattempted instances MUST
remain unchanged. CLI JSON import list/preview/apply MUST expose the same flow.

Recognized version-1 legacy configs, unit templates and known drop-ins MUST map
to validated version-2 declarations. IDs, workspaces, ports, permissions, PATH,
external roots, access mappings, GitHub and credential references, tunnel identity
and effective service intent MUST be preserved. Runtime binaries MUST upgrade to
the executing immutable distribution's bundled 0.5.0 MCP and 0.0.15 tunnel.
Unknown or ambiguous settings/ownership and ID collisions MUST block handover;
unresolved values MUST be reviewed explicitly. Credentials MUST remain in place
and MUST NOT enter previews, logs, or backups. Drafts remain outside the registry.

Each handover MUST recheck reviewed inputs under distribution/instance locks,
record durable recovery data before stopping the legacy guard/tunnel/MCP, and use
the existing lifecycle reconciler. Service and endpoint verification precedes the
commit marker. Precommit recovery MUST restore original resources and unit
states; committed recovery MUST converge forward. Recovery conflicts retain the
journal and block competing selected-instance/distribution mutations. Setup
Recover MUST cover import and retirement. Receipts permit identical retries.

Only after every discovered legacy instance has committed may verified shared
program files and legacy entrypoints be archived/retired. Unrecognized contents
or remaining service references block retirement. Credentials, backups, and
unselected instances MUST remain intact. Failed installation MUST restore any
verified legacy command collision it displaced.

Native Ubuntu 22.04/24.04 aarch64 and WSL Ubuntu 24.04 x86_64 are supported installation
profiles. Each uses a strict architecture-specific artifact lock staged as
install-versions.lock; artifact versions and declaration schemas remain shared.
Archive validation MUST reject missing, duplicate, unexpected and unsafe members.

Import receipts and pending journals MAY carry per-unit boot enablement metadata
used by generation; this preserves existing disabled services on later applies
without extending declarations. Referenced credentials inside a predecessor state
directory take precedence over moving that directory: retain it in place and
record that preservation. Toolkit retirement MUST quiesce registry/lifecycle
writes for the final reference check and archive commit. Credential references
into the program directory block retirement.


## Local checkout setup

`bash scripts/setup-local.sh` MUST open the existing numbered setup menu using
the launcher's checkout as the candidate, without fetching manager source.
It MUST detect exact HEAD, raw origin, and symbolic branch (or detached commit);
a missing origin uses a canonical file URL. Local installation inputs MUST be captured in an isolated deterministic snapshot without modifying the original Git state. Existing installer
provenance, integrity, reviewed-state, locking, and recovery checks remain
authoritative. Account-home and prefix overrides MUST be preserved.

Local installation MUST use the same full workflow as remote installation.
Separately installed developer tools and OS packages remain excluded.

## Installer result and diagnostic handling

Machine-readable checks MUST emit one JSON document on stdout; source and
progress diagnostics belong on stderr. Result presentation MUST reject missing
or non-boolean `ok` fields and return failure for an explicit unsuccessful result.
An unchanged release MUST be described as already current. Local checks MUST
report pending maintenance transactions as requiring recovery. Direct install
requests without acquisition provenance MUST fail before acquiring the mutation
lock and identify the remote and local setup entry points. Acquisition frontends
MUST terminate on interrupt or termination signals after temporary cleanup.
# Guided fresh-system setup

Guided prerequisite preparation MUST remain available on a fresh host. Host preparation,
distribution installation and instance configuration are separate stages.
Configuration MUST run as the regular account, with account home and prefix
matching the installed manager. Installation-only target overrides remain valid.

The menu MUST remain reachable without Python and report unknown installation
state when inspection is unavailable. Prerequisite package installation and WSL
systemd edits require a displayed review and default-cancel confirmation. Only
host preparation uses sudo. Unrelated WSL settings MUST survive edits. A required
restart or renewed login stops installation; rerunning checks actual user-systemd
connectivity.

After checkout provenance verification, acquisition MUST select the architecture
lock and validate it strictly with Python 3.10 standard-library code before
downloading a temporary digest-checked locked CPython when needed. All child
operations and JSON helpers use the selected interpreter. Installed setup and
upgrade prefer their own immutable runtime. Local checks never download runtimes.
Shared release helpers MUST be manifested and available offline in recovery.

Guided setup reuses candidate review and install.sh as the sole distribution
mutation authority, recovering pending transactions first. It launches the existing
instance wizard directly, offers continuation of existing instances on rerun,
and preserves a successful installation after later cancellation or failure.
Existing candidate validation, authentication and reviewed-plan application apply.
Completion requires observed required services, MCP discovery and initialization,
and tunnel health and readiness. Unknown or failed evidence is incomplete. Poll
for at most 120 seconds, then offer Retry or return incomplete.

A private mode-0600 result file carries schema version 1, outcome (verified,
incomplete or cancelled), and selected instance ID. Missing/invalid results and
normal TUI exit alone never establish success. Offer a reviewed idempotent shell
profile PATH addition; immediate commands use absolute paths. External workstation
tools and credentials retain existing interactive provisioning flows. Full platform
success requires separate fresh-environment qualification on all three supported profiles.
