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
