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
