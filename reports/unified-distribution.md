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
