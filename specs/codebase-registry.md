# Codebase registry

| Path | Responsibility | Mutation authority |
|---|---|---|
| `src/workspace_mcp_manager/domain.py` | Strict v1/v2 desired-state model and validation | none |
| `src/workspace_mcp_manager/registry.py` | Atomic declaration persistence and one-way schema upgrades | manager registry only |
| `src/workspace_mcp_manager/paths.py` | Real-account/config/state path abstraction | none |
| `src/workspace_mcp_manager/host.py` | Host discovery/doctor | read-only |
| `src/workspace_mcp_manager/redaction.py` | Cross-cutting output/environment redaction | none |
| `src/workspace_mcp_manager/generation.py` | Deterministic manager-owned files, units, profiles, launchers and PM1 resources | render only |
| `src/workspace_mcp_manager/planning.py` | Desired/observed reconciliation and ownership-gated plans | observe only |
| `src/workspace_mcp_manager/host_apply.py` | Locked, journaled host reconciliation and rollback | generated resources, systemd, owned PM1 Git keys |
| `src/workspace_mcp_manager/lifecycle.py` | Complete lifecycle wrapper including present/stopped execution | delegates to host apply |
| `src/workspace_mcp_manager/instance_upgrade.py` | Reviewed sequential instance-runtime upgrade and resume | canonical declarations, private backups/journal; delegates host reconciliation |
| `src/workspace_mcp_manager/managed_mcp.py` | Locked MCP patching and verification, legacy build selection | staged MCP site and legacy account-local builds |
| `src/workspace_mcp_manager/maintenance.py` | Reviewed cleanup and reference checks | verified inactive distributions and superseded managed MCP builds |
| `src/workspace_mcp_manager/patches/` | Qualified MCP compatibility changes | applied only to a new isolated installation |
| `src/workspace_mcp_manager/upgrade_state.py` | Python 3.10-compatible upgrade journal validation and scoped worker authority | none |
| `src/workspace_mcp_manager/development_environment.py` | PM1 GitHub profile, local Git identity/transport and agent-provider reconciliation | exact repository-local owned keys only |
| `src/workspace_mcp_manager/admission_recovery.py` | Admission guard plus applied-evidence reconstruction for obsolete owned resources | reconstruction only |
| `src/workspace_mcp_manager/git_diagnostics.py` | Instance Git/GitHub diagnostics under effective environment | read-only |
| `src/workspace_mcp_manager/endpoint_projection.py` | PM3.1 TCP listener evidence and shared bind-overlap semantics | read-only |
| `src/workspace_mcp_manager/setup_projection.py` | PM3.1 workspace discovery, candidate/provenance, local Git/auth and port projections | read-only candidate construction |
| `src/workspace_mcp_manager/operator_contracts.py` | PM3/PM3.1 operator template, state and plan-fingerprint contracts | none |
| `src/workspace_mcp_manager/operator_projection.py` | Manager-authoritative summaries/preview/review projections | read-only |
| `src/workspace_mcp_manager/tui.py` | Public-CLI adapter plus pure frontend helpers | manager CLI delegation only |
| `src/workspace_mcp_manager/tui_textual.py` | PM3/PM3.1 Textual projection/editor frontend | manager CLI delegation only |
| `src/workspace_mcp_manager/runtime.py` | Secret-safe tunnel/admission runtime helpers used by systemd | runtime-scoped |
| `src/workspace_mcp_manager/cli.py` | Thin public/private command routing | delegates only |
| `scripts/install.sh` | Sole standalone distribution transaction authority | distribution files and links, delegates migration and cleanup to their owners |
| `scripts/install_toolkit.sh` | P15 compatibility frontend | none; execs `install.sh` only |
| `specs/standalone-distribution.md` | DIST-01..DIST-17 installation/upgrade/promotion authority | none |
| `scripts/qualify_*.sh` | Reproducible live qualification harnesses | disposable qualification targets only |
| `scripts/qualify_distribution_wsl.sh` | Isolated real-artifact standalone distribution qualification | disposable user-local qualification root only |
| `specs/capabilities.tsv` | Capability disposition authority | none |
| `specs/external-contracts.md` | Verified external runtime contracts | none |
| `specs/pm1-development-environment.md` | CAP-117/119/120/123 post-MVP authority | none |
| `specs/pm2-tui.md` | Post-MVP terminal frontend authority | none |
| `tests/` | Stdlib-first pure verification | temporary fixtures/repositories only |

CLI/TUI code MUST NOT manipulate host resources directly. Host mutations enter
through the host-boundary application/reconciliation services. Authentication,
private keys, tokens, passphrases, known-host databases and trust stores remain
outside manager ownership.

