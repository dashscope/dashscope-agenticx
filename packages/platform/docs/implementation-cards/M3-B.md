# M3-B Implementation Card — Infrastructure-Independent Parts (PARTIAL)

Batch: M3-B · Status: **PARTIAL — T04 MCP catalog/session lifecycle, T05
controlled-code SandboxBackend kernel, T07 plugin lifecycle, T06 NoSendProof +
pre-send pause/takeover/revoke, SEC02/03/04 extension to all backends,
governance closure and installable HTTP/MCP/code examples complete over
in-memory doubles; real MCP stdio process / HTTP server / OS isolation /
network attack tests / dependency build pipeline DEFERRED to user
provisioning** · Date: 2026-12-16
Owner: Coding Agent · Reviewer: zhansheng.lzs (pending)
Authority: Plan M3-B (T04/T05/T07/T06 full backend/recovery/reconciliation,
SEC02/03/04 extended to every supported backend with no code/MCP bypass,
contribute→bind→call→approval/audit/rollback closure, installable examples) +
business plugin spec §8/§16/§17; frozen M0-D contracts (BackendExecutionProfile,
NoSendProof, PluginArtifact, ToolDefinition, ConnectionBinding) and the M3-A
registries/gateway + M4-A record authority + M4-B UniqueSender. M3-B adds **no
new contract schema** — every flow reuses the frozen M0-D contracts.
Depends on M0 (52b6901) + M1 (dbb7742) + partial-M2 (04a6ec2) + partial-M4-A
(7b48ae5) + partial-M5-A (50c5e53) + partial-M3-A (6e7c36d) + partial-M4-B
(0c85802).

> Scope honored: the user asked to do the M3-B parts that do NOT depend on
> infrastructure now — the MCP/code/plugin governance kernel that wires the
> M3-A registries/gateway and M4-B sender into the T04/T05/T06/T07 flows — and
> to defer real DB/HTTP/MCP-stdio/OS-isolation/network integration until ready.
> **No dependency was installed; no `pyproject.toml` / `package.json` was
> modified; Core was not touched.** The full M3-B exit gate (T05/T10b ≥1 real
> production isolation backend passing network/attack/recovery tests, real MCP
> stdio process lifecycle, real dependency build/scan) is NOT met by this
> partial delivery; the in-memory doubles prove the policy/authority logic the
> real integration reuses. T10b production SandboxBackend network isolation is
> explicitly deferred (it reuses the J12 lease/supervision kernel from M4-B).

## Delivered

### 1. T04 MCP catalog/session lifecycle (`tools/mcp.py`)
`McpCatalog` negotiates an EXPLICIT protocol version (mismatch rejected) and
intersects capabilities; a remote catalog is NOT auto-visible — exposure
requires an authorized binding. `readOnlyHint` is a hint, never authorization
(an unreviewed remote tool stays effect=unknown, never auto-read). The catalog
is scope-isolated; a remote tool change is a change SIGNAL that forces
re-validation while in-flight Runs keep their pinned snapshot.
`McpSessionManager` isolates sessions per tenant/subject/binding (mixed-tenant
reuse rejected); HTTP mode validates target + network policy and forbids
arbitrary user-token passthrough; controlled_stdio starts only in a controlled
environment; disconnect/process-exit/error/auth-failure close the session and
block reuse; a stale revocation epoch fails closed. `RemoteVersionPolicy`
resolves pinned_deployment (requires a verified deployment ref) vs
mutable_contract (must NOT claim a verified deployment); strict/high-risk
policy cannot downgrade to mutable_contract; no proof rejects with a GapReport.

### 2. T05 controlled-code SandboxBackend kernel (`tools/sandbox.py`)
`BackendExecutionProfile.build` enforces the frozen M0-D invariants:
isolated_sandbox requires verified isolation (no host downgrade) and a gateway
grant; generated code defaults to a read_only gateway, bounded_preauthorized_
steps require a reviewed StepManifest + review; any claimed recovery capability
(workspace_restore / live_reattach / step_replay) requires verification
evidence; dynamic_inner_approval_policy is fixed CONTROL_UNSUPPORTED.
`StepManifest` binds inner calls to parent_action_id + stable step_key/
invocation_id + argument digest + allowlisted target + reviewed order; a
per-step result ledger lets recovery REUSE confirmed results and the original
operation — never re-execute confirmed steps under a new Run/random invocation
id. `SandboxBackend` runs only FIXED registered programs against a confined
resource root (host/metadata/other-tenant/traversal reads denied), rejects
arbitrary code, returns CONTROL_UNSUPPORTED BEFORE inner dispatch on a new
inner approval (recording the denial, retaining success facts, never claiming
a safe suspension), and stops new runs on cancel/cleanup.

### 3. T07 plugin lifecycle (`tools/lifecycle.py`)
`PluginLifecycle` over the M3-A PluginRegistry: contribute validates
package_root (relative, no traversal/absolute/drive), signature_state/support
consistency (only verified→supported; signature ≠ authorization),
contains_code→build_artifact_ref, credentials-as-refs-only and
never-install-dependencies-in-control-plane. The installation state machine
DRAFT→VALIDATING→REVIEW→INSTALLED→ENABLED→DISABLED→REVOKED gates INSTALLED/
ENABLED on trust_policy_ref + review_ref + validation_report_ref. Upgrades pin
the new digest and surface capability_changes for re-review (enable blocked
until reviewed); in-flight Runs pin the old digest/version regardless of
version_policy; rollback re-enables a prior installed version; DISABLED stops
new actions, REVOKED additionally cancels in-flight work (external side effects
are compensated, never pretended revoked). Health reflects state.

### 4. T06 NoSendProof + pre-send pause/takeover/revoke (`execution/no_send_proof.py`)
`NoSendProofAuthority` (the TrustedSender) signs out per-attempt proofs bound to
attempt_id + action_id + claim_ref with scope_of_proof fixed this_attempt_only,
negates_other_claims fixed false and proves_internal_business_absent fixed
false. proof_basis must be POSITIVE evidence (pre_send_cas_rejected /
sender_never_attempted_send / connection_never_established /
trusted_sender_signed_attestation); missing logs / expired lease / no HTTP
record are rejected. observed_at <= issued_at and the freshness window are
enforced; an untrusted issuer is rejected; a signed attestation needs an
evidence ref + digest. `PreSendGuard.clear_attempt` clears a CLAIMED attempt
paused/taken over/revoked BEFORE the actual send → DispatchClaim NO_SEND_PROVEN
with proof_ref attached, for THAT attempt only — other claimed requests stay
CLAIMED (potentially in-flight → UNKNOWN/reconciliation).
`DispatchClaimRepository.prove_no_send` / `reconcile_no_send` now accept an
optional `proof_ref` (backward-compatible).

### 5. SEC02/03/04 extension to all backends (`tools/data_guard.py`)
`BackendDataGuard` composes the M3-A DataBoundaryGuard / ModelGateway /
EgressGuard and applies them uniformly to http_openapi / mcp / controlled_code
/ domain_operation_port. backend_type is recorded for audit only and NEVER
selects a skip path: stale epoch, restricted classification, direct send,
unverified output and unknown classification all fail closed for EVERY backend
(no code/MCP bypass).

### 6. Governance closure + installable examples (`tools/examples.py`)
`http_example` / `mcp_example` / `code_example` produce complete installable
PluginArtifact + ToolDefinition (+ ConnectionBinding for HTTP/MCP) assets that
pass the T07 lifecycle validator and the T06 ToolGateway guard — not a
returns-200 demo. The three reference business targets (read-only query,
approval-required idempotent write, reconcilable uncertain write) remain in
`business/targets.py` (M3-A). The governance-closure test exercises the real
wiring: contribute → install/enable → bind (credential refs only) → propose
write → approval → unique-sender dispatch/confirm → acceptance projection →
NEW compensation operation → revoke that immediately blocks new actions.

## Tests (in-memory, NO database, NO real process, NO HTTP/MCP server)
`tests/tools/`, `tests/execution/` — 111 new tests:
- `test_mcp.py` (19): protocol negotiation/mismatch, catalog not auto-visible,
  readOnlyHint never upgrades unknown, scope isolation, remote-change
  revalidation + pinned snapshot, HTTP token/target/network policy, controlled
  stdio, stale epoch, mixed-tenant/subject/binding rejection, closed-session
  reuse (disconnect/exit/error/auth), pinned/mutable/strict remote version
  policy + GapReport.
- `test_sandbox.py` (21): isolation verification, gateway grant, bounded-step
  refs, recovery verification, fixed CONTROL_UNSUPPORTED policy, step identity
  mismatch (parent/step/invocation/digest/target), out-of-order, recovery reuse
  never re-executes, fixed-program-only, resource-root confinement (host/
  metadata/escape/traversal), inner-approval unsupported before dispatch,
  read-only vs bounded gateway, cancel, no host downgrade, cross-tenant deny.
- `test_plugin_lifecycle.py` (17): contribute DRAFT, invalid package_root,
  signature consistency, contains_code build artifact, credential/dependency
  rejection, install refs, full lifecycle, illegal transition, disable/re-enable,
  revoke cancels in-flight, upgrade capability re-review, in-flight version pin,
  rollback, health.
- `test_data_guard.py` (29): every backend × model-input admit / stale epoch /
  restricted classification / direct send / unverified output / verified release
  / unknown classification, plus unsupported backend rejection.
- `test_examples.py` (9): each example installs+enables and is gateway-admitted;
  HTTP mutable_contract / MCP pinned_deployment bindings valid; code example
  declares execution profile + steps.
- `test_no_send_proof.py` (12): fixed scope/negation, invalid bases, observed
  after issued, freshness window, untrusted issuer, signed-attestation evidence,
  clear CLAIMED→NO_SEND_PROVEN + proof_ref, non-CLAIMED rejected, clearing one
  attempt leaves the other CLAIMED.
- `test_governance_closure.py` (4): full contribute→bind→call→approval→audit→
  compensation→revoke closure, installed-but-not-enabled blocks, write without
  approval holds at gateway, ALLOW is not a DENY bypass.

## Deferred (recorded, not silently dropped) — full M3-B needs user infra
- T10b real production SandboxBackend / Supervisor adapter, actual network
  whitelist + isolation/attack/reconnect/snapshot/root-cancel/GC re-verification
  (reuses the J12 lease/supervision kernel from M4-B).
- Real MCP stdio process lifecycle (spawn/heartbeat/crash/cancel) and real HTTP
  MCP server identity/target/network enforcement; real remote directory change
  detection (notifications are signals only).
- Real dependency build/scan pipeline (isolated build environment, artifact
  digest, scan/review reports); dependency install never in the control plane.
- Real connector ACL / network DLP / ObjectStore evidence storage; real mTLS
  workload sender identity and signed-attestation persistence for NoSendProof.
- Real DB persistence of the lifecycle/proof records + cross-store UoW.

## Validation
- Platform: `PYTHONPATH=src:packages/platform/src .venv/bin/python -m pytest -q
  packages/platform/tests -o asyncio_mode=auto` → **811 passed, 8 skipped**
  (700 partial-M4-B baseline + 111 new M3-B tests).
- Full UT (platform + main): **4341 passed, 13 skipped** — Core untouched
  (`src/dashscope_agenticx/**` not modified), no regression.
- black 23.3.0 + add-trailing-comma + flake8 6.1.0 + pylint v3.0.2 + mypy clean on
  all new/modified M3-B source/test files. (The repo git hook is the Aliyun
  AK-scan hook; the user runs the full pre-commit gate + security review once
  after all milestones.)

## Files
New: `tools/{mcp,sandbox,lifecycle,data_guard,examples}.py`,
`execution/no_send_proof.py`,
`tests/tools/{test_mcp,test_sandbox,test_plugin_lifecycle,test_data_guard,
test_examples}.py`, `tests/execution/{test_no_send_proof,
test_governance_closure}.py`, this card.
Modified: `tools/__init__.py` (eager M3-B exports), `execution/__init__.py`
(NoSendProof exports), `repositories/actions.py` (`prove_no_send` /
`reconcile_no_send` accept an optional `proof_ref`), `tests/tools/conftest.py`
(shared M3-B fixtures).
NOT modified: Core (`src/dashscope_agenticx/**`), any `pyproject.toml` /
`package.json`, frozen M0 state tables/schemas, `contracts/manifest.json`,
`contracts/signouts.json`. No dependency installed.