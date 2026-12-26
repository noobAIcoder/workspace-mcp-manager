# Unified distribution

The operator authorized bundling patched Coding Tools MCP and Tunnel Client
with Manager and migrating existing instances. Baseline 4ea6ee1. The repository
has no REPO_INFO index. Use the codebase registry, installer, journal, locked
artifacts and historical bundled layout. No new upstream dependency is needed.

## TODO_SDD

Review standalone distribution revision 2 against the operator request.
Reuse the platform locks and complete layout for installation. Reuse the
reviewed instance upgrade, rollback, inspection and maintenance paths. Keep
activation separate from service changes. Remove obsolete copies only after
migration. Preserve historical readers and manually installed tools.

## TODO_TDD

Exercise incomplete artifacts and clean activation, both platform locks,
exact patches and immutable execution. Exercise eight declarations, repeat
runs, stopped and absent intent, rollback, recovery and unrelated drift.
Verify cleanup blocks references and changed state. Test a disposable real
installation and report separately what still needs a live WSL host.

## Implementation and validation

The initial tests reproduced the old Manager-only manifest, missing runtime
pins, repeated work, acceptance of unrelated drift and unsupported cleanup.
The installer now verifies the complete bundle and applies the three existing
patches. The Landlock child interpreter suppresses bytecode writes to keep
the release inventory stable. Both Tunnel Client archives matched their pins.

Journal version 3 binds both paths. The planner already restarts the dependent
tunnel when the MCP unit changes. A normal rollout therefore uses the planned
restarts once. A reviewed retry skips current declarations. The eight-instance
fixture includes running, stopped and absent intent and interruption after a
committed apply. Separate tests cover restoration, stale reviews, references,
modified receipts and unhealthy services.

The real Ubuntu 24.04 ARM64 installation passed clean installation, immutable
inventory and receipt checks, no-op installation and installed upgrade checks.
A second disposable account ran 4ea6ee1 with a real standalone MCP build,
upgraded to 6a4f677 using its installed upgrader, retired the old release and
build and passed the final receipt check. The disposable test substituted an
empty reference scan. Actual WSL cleanup requires the live systemd and process
checks. No operator registry was used for these tests.

The existing WSL connector resolved the account and both PostgreSQL 17.12
packages, denied directory reads, ran a private socket-only query with TCP
disabled and shut down and removed the temporary cluster. This pre-migration
result does not qualify the new installation. The final WSL upgrade, bundled
PostgreSQL check, actual instance migration and removal remain operator steps.

## Process inspection during retirement

### TODO_SDD

The operator reported a cleanup failure on 7065e61. Revision 2, rule 4 of
the standalone distribution specification remains sufficient. An unrelated
protected process must not prevent verified removal. A real reference or
incomplete evidence must prevent removal. The defect is in the scanner.
Keep the same activation, migration, receipt, locking and review contracts.

### TODO_TDD

The previous tests cover unavailable process listings, unreadable argument
lists, health checks, stale previews and explicit references. They do not
exercise a denied executable link with readable arguments. Reproduce this
with an unrelated process and with a candidate launched between preview
and apply. Preserve argument matches even on process exit. Verify that
unknown errors block deletion and diagnostics identify the failing check
without printing command lines. Exercise the real Linux busy-file check,
a disposable installation and cleanup through the existing installer.

### Result

The WSL check confirmed eight declarations on 7065e61 and three EACCES
results for executable links after readable command lines. A Linux child
with dumpability disabled reproduced the old error. The scanner now keeps
observed arguments when a link disappears and checks only verified
retirement candidates when Linux hides an executable link. The kernel
returns ETXTBSY on a write-open of a running executable. The probe closes
successful opens immediately without writing, creating or truncating files.
It does not follow symlinks. An unreadable argument list, failed candidate
check or observed reference still blocks removal.

A disposable two-release installer test reproduced the old failure with
a live protected process, obtained a new review and blocked apply when
a new reference appeared. After the reference exited, only the old release
was removed. The active selector, manifest and receipt were unchanged.
The Linux maintenance and migration run passed 118 tests including real
locked wheels. The Ubuntu ARM64 regression run passed 186 with two skips.
Live WSL removal remains an operator step. Both review and apply can run
through scripts/install.sh from the same fixed checkout, without activation.

## Single installation workflow

The operator requested implementation on main from 3889428 with 7065e61 as
the WSL compatibility baseline. The goal is one verified active distribution
after each successful run. Keep the locked packages, three patches, host
reconciler and existing journals. Do not touch operator deployments or promote
a release. The repository has no REPO_INFO index. The registry, source, tests
and distribution specification supply the relevant context.

### TODO_SDD

Use the operator's superseding instructions for acceptance of revision 3.
Check the following changes together before tests and implementation.

| Target in specs/standalone-distribution.md | Conflict and change | Observable condition |
|---|---|---|
| Unified distribution, layout, DIST-07/08 | Activation alone leaves old paths. Delegate serial migration after the switch and expose stable commands. | Only the two declaration paths change. Running services pass checks before the next switch. Stopped and absent intent survives. |
| DIST-16, transaction and maintenance | Previous-release retention and manual pruning prevent convergence. Retire only proven obsolete programs. | One distribution remains. Failed migration stops cleanup. An interrupted removal is recoverable. |
| Setup, local checkout and acquisition | Separate actions, repeated confirmation and the current-release shortcut leave work outstanding. | One review covers restarts and cleanup. Setup and automation use the target installer. Repetition finishes outstanding work. |
| Qualification | A single upgrade does not establish convergence. | Check three upgrades, the eight-instance profile, failure and retry, isolation and PostgreSQL 17. |

P15 already delegates this scope. Preserve other contracts including explicit
maintenance, import, read-only inspection and promotion. Align the registry and
operator guidance. Report actual host coverage separately from fixture evidence.

### TODO_TDD

Revision 3 implements the operator's instructions. The review covered the
transaction, preview, retention, recovery, import and qualification sections.
The historical schema 4 contract remains scoped to that generation.

* Replace obsolete expectations of retained inactive distributions and
  unchanged runtime references in test_distribution. Exercise the installed
  command and Setup, one review, three switches, stable links, foreign
  collisions and a current-target retry. Check the receipt and final inventory.
* Reuse instance_upgrade, setup_maintenance and managed_mcp tests for drift,
  stopped and absent intent, restart evidence, rollback, reference checks,
  ownership, patches and isolation. Add a seven-running, one-stopped workflow
  and interruption during quarantine removal. No RED exception is needed.
* Run the affected tests and full regression. Requalify with locked artifacts
  and tests/verify_mcp.py --postgres where available. Historical runs do not
  certify this revision. Report missing live hosts, deployment evidence and
  production channel status independently.

### Implementation and validation for revision 3

The implementation uses the distribution, instance and maintenance transactions
that already exist. The sole installer runs migration and retirement with the
activated release. The same path handles a current target. The upgrade command
and Setup use the same acquisition and review. The two stable runtime links
follow the selector. Each instance pins its own immutable paths.

The old Setup menu in `7065e61` still reads the result with its original
interpreter. Its upgrade returns the migration phase with cleanup pending.
A worker from the activated release waits up to five minutes for that parent
to exit. It reacquires the account lock and rechecks the review and references.
Only the worker can then report `stage=verified`. A timeout or interruption
leaves the active distribution usable. Repeat Install or upgrade to finish.
Independent processes that refer to the old release still block removal.

| Commit | Change |
|---|---|
| `ec02e5d` | Updated the specification and registry before changing behavior. |
| `2f1edd6` | Added failing workflow and retirement tests. |
| `a5dbd46` | Reused the maintenance journal for interrupted removal. Preserved schema 2 toolkits in the private backup. |
| `cba090f` | Coordinated activation, serial migration, verification, cleanup and retry. |
| `f0fcdaf` | Reproduced old Setup references, unrelated deployment drift and a lost custom prefix. |
| `afd842b` | Handled old launchers and verified the deployed plan and target. |
| `7eccd54` | Updated the two-runtime preview fixture and synchronized terminal navigation tests. |
| `5ebf47d` | Kept guided preparation accessible through Maintenance and updated operator instructions. |
| `0c5ba46` | Verified interruption after the last switch and recovery through the installed command. |

The original six regression cases failed before implementation. Additional
tests reproduced the missing review, obsolete Setup reference, drift, custom
prefix and guided preparation failures. The following runs overlap.

* The distribution tests passed all nine transaction interruption boundaries,
  a fresh install and three upgrades, including stable links and one release
  after every switch. Protected references prevented deletion. Retrying the
  current target removed the obsolete release. A changed quarantine blocked
  recovery until the recorded contents were restored.
* A separate disposable x86-64 Linux home used the real locked packages
  with simulated platform and systemd checks. The fresh source snapshot
  `5636cb2` upgraded to snapshot `5a3973d`, then Git commits `7eccd54` and
  `5ebf47d`. Each result reached `stage=verified`. Each upgrade removed
  its exact predecessor. The final inventory contained one release. The
  stable commands resolved inside it and the receipt matched its manifest.
* The installed Setup test exercised eight declarations with simulated host
  observation and service control. It used one confirmation. Failure on the
  fourth switch restored only that instance. The first three stayed migrated.
  The retry switched the remaining declarations and left the eighth stopped.
  A separate absent declaration stayed undeployed. A read-only check left
  the completed migration journal intact. The installed upgrade command
  resumed it without another restart. Both real `7065e61` launch scripts
  also passed against disposable fixture artifacts.
* On native Ubuntu 24.04 aarch64, kernel `6.8.12-1021-tegra`, the disposable
  qualification script passed at `5ebf47d7aa6eb1f3c6421ca0fa6de47c2b95a77a`.
  It checked the exact Git source, package integrity, receipt, stable commands,
  managed MCP, read-only inspection, reinstall and installed upgrade with
  no change. At `7eccd54` the suite excluding `test_distribution.py` ran
  585 tests with 580 passes and five skips. A second run at that commit
  passed 27 distribution tests. Six cases that need process inspection ran
  successfully in the x86-64 fixtures across the development commits.
  The 40 Setup, guided host and bootstrap Python tests passed after the
  menu adjustment. These are separate runs, with no single live fleet run.
* Both platform locks, the pinned wheel, dependency locks and the diagnostics,
  Landlock and retention patches are unchanged. The four portable MCP checks
  passed on both architectures.

### Live qualification still required

* The Manager connector reached `jetson-one`. Its original checkout remained
  clean at `3889428`. In a disposable installation, the actual `7065e61`
  Setup activated `7eccd54`. Process inspection returned permission denied
  for `/proc`. Cleanup reported failure and preserved both releases. The
  installed upgrade command encountered the same restriction on an earlier
  run. The disposable test directories were removed.
* The Jetson PostgreSQL test stopped at `id -un` before cluster creation.
  The x86-64 sandbox lacks the required Landlock facility. Live isolation,
  the PostgreSQL 17 private Unix socket query, disabled TCP, shutdown and
  cluster removal remain unverified for this revision.
* ManagerQual returned an internal connector error. The operator identified
  WSL at `7065e61` with seven running instances and `manager-qual` stopped.
  No operator instances were started, restarted, migrated or removed.
  WSL2 Ubuntu 24.04 x86-64 and native Ubuntu 22.04 ARM64 remain untested
  live. The full change-of-release sequence and eight real services still
  need qualification on disposable supported hosts.
* GitHub and Git ref lookup found no `release` branch. Do not promote until
  the pending live checks pass on the exact candidate.

Use the [installation and verification commands](../README.md#standalone-installation-and-upgrade)
from an independent terminal. The following command repeats the fresh,
read-only and unchanged-target checks in a temporary account directory.
It leaves the operator installation in place. Use a disposable host with
service control for the separate migration and PostgreSQL checks.

```sh
RELEASE_REF=5ebf47d7aa6eb1f3c6421ca0fa6de47c2b95a77a bash scripts/qualify_distribution_wsl.sh
```
