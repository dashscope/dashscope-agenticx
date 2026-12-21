---
description: "AgenticX Enterprise 1.1: identity isolation, governed execution, recovery, process assets, and the local Platform preview."
---
# Enterprise 1.1

**Build domain experts that act under explicit identity, permission,
recovery, and acceptance controls.** AgenticX 1.1 combines the Core Runtime
with a local Platform preview so teams can evaluate enterprise execution
patterns without connecting real business systems.

[Try the Guided local preview](#local-guided-preview){ .md-button .md-button--primary }
[Read the 1.1 release notes](release-notes.md#110-2026-12-18){ .md-button }

## Release scope { #release-scope }

!!! important "Core release, Platform local preview"
    **Core `dashscope-agenticx` 1.1.0 is the Runtime CLI/SDK release.
    Platform `dashscope-agenticx-platform` 1.1.0 is provided for local
    preview only and is not an enterprise production release.**

    Platform contracts remain DRAFT. PostgreSQL, real IdP, container,
    supply-chain, durability, and production-isolation acceptance are not
    certified by this release. The presence of API, migration, and worker
    entry points does not change that boundary.

| Component | Responsibility in 1.1 | Release status |
|---|---|---|
| **Core** `dashscope-agenticx` | Agent loop, CLI/TUI, embeddable SDK, tools and skills, permission policy, isolated run contexts, audit events, and procedural path assets | Runtime 1.1.0 |
| **Platform** `dashscope-agenticx-platform` | Governance contracts, identity integration, approval and dispatch controls, orchestration, recovery, metering, reconciliation, and the guided Web preview | Local preview only; not enterprise production |

Platform depends on `dashscope-agenticx>=1.1,<2` and reuses the Core Agent
loop rather than implementing a second one.

## Identity and tenant isolation { #identity-and-tenant-isolation }

Enterprise execution starts with an unambiguous actor and scope.

- **Instance-owned Core state.** Tools, skills, hooks, sessions, audit, and
  secret state belong to a runtime instance. `WorkspacePaths` binds each
  context to its own directories and execution tool root; bound contexts do
  not share registries, configuration, memory, or credentials.
- **Scoped Platform records.** Repositories partition records by
  `deployment_id`, `tenant_id`, and `workspace_id`. The authenticated
  principal, not a client-supplied actor field, determines who submits work.
- **Explicit identity integration.** Platform includes OIDC-backed identity
  seams and a SQLite identity adapter for local development. The guided
  preview uses demo identities instead of claiming real SSO.

This separates concurrent experts and tenants at the application layer. It
is not a claim of operating-system, database-row, or network isolation in the
local preview.

## Authorization, approval, and safe dispatch { #authorization-approval-and-safe-dispatch }

A model proposal is not authority to execute a business operation.

- **Core permission policy.** Explicit deny rules take precedence, writes
  require confirmation by default, sensitive paths remain protected, and
  bound-workspace mutations are confined to their writable roots.
- **Scoped Platform grants.** Tool grants bind the actor, root task, Run,
  sender, tool and binding references, environment generation, budget, and
  expiry. Approval and revocation are evaluated before dispatch.
- **Current-lease enforcement.** A dispatch checks the Run's current fencing
  token before consuming its grant and stages the same check ahead of the
  action and claim writes. A worker whose lease was taken over cannot commit
  a stale dispatch claim.
- **One logical business send.** Dispatch claims and operation identity make
  uncertainty explicit. A lost response is reconciled rather than blindly
  sent again; new business intent requires a new operation.

See the [security guide](guides/security-and-platform.md) for Core permission
and audit configuration.

## Execution orchestration and recovery { #execution-orchestration-and-recovery }

Enterprise tasks need defined behavior when workers stop, leases expire, or
an outcome is uncertain.

- **Authoritative lifecycles.** Contract-driven Task and Run state machines
  reject backward or unapproved transitions. Queue claims and expired-lease
  takeover advance a monotonic fencing token.
- **Bounded orchestration.** Child depth, fan-out, cumulative work, batches,
  and suspension are governed explicitly instead of being left to unconstrained
  model behavior.
- **Recovery with evidence.** Checkpoints, upload leases, and recovery guards
  define what can resume. Cross-Run retry is restricted to confirmed resume
  or read-only replan with lineage to the original action and result.
- **Business reconciliation.** Unknown dispatch outcomes require a committed
  or not-sent reconciliation decision. Acceptance and Go/No-Go decisions use
  verified evidence references rather than a model's assertion of success.

These are executable reference controls in the local preview. Durable
PostgreSQL queues, real containers, and production recovery objectives still
require separate infrastructure acceptance.

## Process assets and operational governance { #process-assets-and-operational-governance }

AgenticX 1.1 makes execution reviewable without treating model reasoning as
an audit record.

- **Opt-in procedural recording.** `AGENTICX_RECORD_PATHS` records bounded
  action categories, outcomes, exit codes, refusals, plan progress, and
  acceptance checks. It retains no prompts, reasoning, command arguments,
  file paths, tool output, or prior authorization.
- **Host-controlled promotion.** Only independently verified, completed,
  untruncated traces can become content-addressed immutable cards and
  snapshots. The runtime does not automatically promote or consume routes.
- **Metering and reconciliation.** Platform policy tracks operation identity,
  accepted work, cost, and business receipts so an accepted root task is
  counted once and uncertain effects remain visible.
- **Evidence-backed acceptance.** Artifact and receipt references connect an
  outcome to its evidence. Audit and observability events support review;
  they do not turn a checksum or local trust flag into a publisher signature.

## Typical evaluation scenarios

- **Controlled domain expert:** run a versioned App with explicit workspace,
  tool, and permission boundaries.
- **Human-approved business action:** prepare an operation, obtain approval,
  dispatch once, record its business receipt, and verify acceptance evidence.
- **Worker failure and recovery:** take over an expired lease, reject stale
  workers, reconcile uncertain writes, and resume only through an allowed
  lineage.
- **Tenant and role review:** switch demo tenants and human roles to compare
  visible tasks, permitted actions, approvals, and audit outcomes.

## Local Guided Preview { #local-guided-preview }

The guided trial walks through evidence review, approval, unique dispatch,
business receipt, and acceptance across two synthetic tenants and multiple
human roles. It uses the real Core Agent loop with a deterministic offline
provider and reference governance records.

### Start from a source checkout

Python 3.11+ is required for Platform. From the repository root:

```bash
uv venv --python 3.13 packages/platform/.venv
uv pip install --python packages/platform/.venv/bin/python \
  -e ".[dev]" -e packages/platform
PYTHONPATH="$PWD/src:$PWD/packages/platform/src" \
  packages/platform/.venv/bin/python -m dashscope_agenticx_platform.web.preview
```

Open **http://127.0.0.1:8765/guided**. Sign in with a
`{tenant}-{persona}` account such as `north-employee`, `north-approver`, or
`south-auditor`; the demo password is `demo-only`. No API key, PostgreSQL,
IdP, Node build, or external model call is needed for this preview.

The [Platform README](https://github.com/dashscope/dashscope-agenticx/tree/main/packages/platform#local-enterprise-guided-trial)
contains the role handbook and additional local Admin API instructions.

### What the preview does not prove

- Demo identities are not real SSO, and synthetic records are not production
  tenant isolation.
- In-memory tasks and governance records are discarded on restart.
- The offline provider makes no external LLM calls and incurs no model cost.
- The reference environment is not a hardened sandbox.
- SQLite identity storage is separate from the no-IdP guided trial and does
  not replace PostgreSQL queues, durable tasks, or the credential vault.
- The server binds loopback only. Do not expose it through a proxy or use
  real credentials or business data.

## Next steps

- [Quickstart](quickstart.md) — install and run Core 1.1.0.
- [Migrating to 1.1](migration.md) — Core compatibility and upgrade notes.
- [Security, Platform & MCP](guides/security-and-platform.md) — Core security
  configuration and local API boundaries.
- [Release Notes](release-notes.md) — the complete 1.1 change summary.
