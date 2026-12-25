# Managed Coding Tools MCP

Baseline `fd5064b`. The operator requested implementation of the revised
three-patch plan. The repository has no REPO_INFO index. The distribution
manifest, CLI, journal validator, tests and live observations supply the
relevant facts. The existing hashed wheel lock, uv and Git suffice.

## TODO_SDD

| Target | Discrepancy and required change | Observable acceptance |
| --- | --- | --- |
| Standalone distribution, product boundary and DIST-09 | Schema 4 already ships Manager alone. Add an explicit independent install with the existing lock and three bounded corrections. | Verify the wheel, retain manual fallback, repeat with no change, reject mismatches and leave services alone. |
| Standalone distribution, instance upgrades | Historical refresh rewrites both binaries and forces restarts. Add selected MCP-only migration. | Change only the MCP executable, verify recovery and preserve unrelated state. |
| Codebase registry and CLI/TUI contracts | Inventory only shows manual guidance. | Existing screens and host commands expose the two operations. |

Acceptance authority is the operator's instruction to implement this exact
scope. Review the schema 4 override against the old bundled flow, installation
inputs and observable acceptance cases. Keep schema 3 recovery compatible.
Update README steps with the implementation.

Reviewed revision 1 against the three deltas. The schema-specific override
preserves the manual option, independent Manager rollback, tunnel identity
and existing journal interpretation. Its acceptance cases match the
operator's approved plan.

## TODO_TDD

For managed MCP revision 1, existing component, packaging, service and
instance-upgrade tests cover the preserved behavior. They do not exercise the
new paths. Add failing install/default/selection tests, interrupted and failed
switches, unchanged and stopped instances, cleanup guards, UI routing and
real-wheel checks. Repeat with an installed snapshot and exercise the
trusted runtime on a Landlock host. Check UID, dpkg, private temporary
storage, unrelated denials and a disposable socket-only PostgreSQL query.
Record observed failures and pending live checks separately. No broadening
of access roots, product data changes or changes to running user instances.

## Implementation and checks

Specification and test plan `db24356` preceded failing regression tests
`491d3f7`. The stock locked 0.5.0 wheel had 300-second retention and
lacked both the trusted metadata rules and the descriptor type checks.
The implementation uses that wheel with three Manager-owned patches.
Commit `00afa86` includes the final process-inspection guard.

| Check | Result |
| --- | --- |
| WSL2, Kesharo connector before deployment | Trusted 0.5.0, Landlock enabled, ABI 7. UID 1000 had no name. Reading dpkg status failed. PostgreSQL 17.12 could report its version but initdb could not resolve its user. Node was absent from the effective command PATH. |
| Policy inspection | The upstream trusted Landlock rules omit the account and dpkg data. This blocks implicit reads inside permitted commands. A Manager workspace grant would apply too broadly. |
| Focused local suite | 236 passed. Real locked wheels installed with uv from an offline wheelhouse. Patched runtime tests checked retention, diagnostics, trusted and safe access masks and substitution rejection. The optional PostgreSQL case requires a Landlock host. |
| Managed ARM Ubuntu 24.04 | 142 passed, 3 skipped. Covered component navigation, install and upgrade, default selection, migration, recovery, generation and socket-dependent tests. |
| Isolated distribution exercise on ARM | Passed on `f10c62a` with real GitHub acquisition, release verification, independent PyPI provisioning, repeat install and unchanged upgrade. The final script pins installed upgrade checks to the exact resolved SHA. |
| Broader regression runs | One existing Python bootstrap menu expectation failed locally. Two socket cases blocked by this executor passed on ARM. Two existing Textual interaction failures also reproduced with baseline code on ARM. |

## Pending host acceptance

ManagerQual was unavailable. This executor lacks active Landlock, and an
already confined server cannot grant a child access denied to its parent.
The WSL candidate check must run in the regular account shell as documented
in README. After an idle-window switch, repeat the account, package,
private temp, unrelated denial and Unix-socket PostgreSQL checks through the
actual connector. Confirm the selected binary survives regeneration. No
operator instance was migrated and no application, database or D3 trial
was touched. The diagnostic patch leaves PATH unchanged.

## Setup launcher failure after an installed upgrade

The existing DIST-02, DIST-03, DIST-05 through DIST-08 and DIST-13
requirements at `0fa81c8` already require immutable releases, verified
setup ownership, forward recovery after activation and untouched instances.
No specification change is needed. The affected code is the shared Python
selector, the installed upgrade frontend and the installer integrity checks.

### TODO_TDD

The previous acquisition fixture delegates to host Python. Its standard
library lives outside the release. The earlier ARM transition also inherited
bytecode suppression. Neither test covers first imports inside the previous
release during upgrade. A clean ARM installation with bytecode suppression,
followed by a normal upgrade, gained five unlisted hashlib and json caches
and failed recovery despite unchanged recorded files.

Give the existing acquisition test an uncached standard library module
inside the old release. Upgrade with an ordinary shell environment. Check
the unchanged old release, setup link, active release and receipt. Exercise
real acquisition in a disposable account. Preserve rejection of modified
content and foreign launchers. Keep the WSL result separate from fixtures.

The uncached archive module reproduced the exact launcher error before
`9b7f3e1` and passed afterwards. With normal shell defaults on ARM,
`fd5064b` to `0fa81c8` also reproduced this error after the current switch.
The prior release gained six unlisted gzip, tarfile and tomllib caches.
Both releases retained all recorded bytes. The old receipt and setup link
remained in place with the journal at `current_committed`.

Exercise forward recovery from that state under the existing lock. Require
the previous receipt and launcher to agree with the journal, the candidate
to validate and all manifest entries to match. Only move extra, matching
standard library bytecode to private state. Test that a foreign launcher,
incorrect receipt, changed source, unrelated file or invalid cache still
blocks recovery. Verify the restored previous release, new setup and
receipt, journal resolution and unchanged declaration.
