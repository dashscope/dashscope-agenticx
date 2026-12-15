# M0-D Implementation Card — Domain Contracts + Backend Interface Catalog

Batch: M0-D · Status: DRAFT (FROZEN gated on delivery-decision.md / F1) · Date: 2026-12-15
Authority: `packages/platform/contracts/` single source of truth. Plan §4.4 / §9.
Baseline: Runtime 1.0.2 (f3d4719); no Runtime source modified.

## Scope

20 domain contracts (schema + valid/invalid fixtures), the M0-D domain state
machine extension, and the concrete backend interface catalog. All validate
against the single-authority M0-B schemas where they extend an existing type;
no second source of truth for the same type.

### Contracts by domain

| Group | Contracts |
|---|---|
| Tool / plugin / connection (D1) | ToolDefinition, PluginArtifact, ConnectionBinding, ConnectionAuthProfile, AuthorizationFreshnessProfile, BackendExecutionProfile, DomainOperationPort, ReuseSupportProfile |
| Business / budget / recovery / security (D2) | Reservation, T09BusinessOperationAPI, WriteProfileDedupWindow, NoSendProof, RecoveryManifest, SecurityEventCase |
| Data / model / egress / metering / env / API (D3) | DataEnvelope, ModelBinding, EgressBinding, ProducerManifest, ReferenceEnvironmentBackend, PlatformAPIContract |

Fixtures: 81 valid + 100 invalid. Generic harness invariants enforced
(`test_schemas.py`): draft 2020-12; `$id`/`contract_id`/`schema_version` consts;
`additionalProperties:false`; ≥1 valid + ≥1 invalid; every top-level enum value
covered; no top-level secret-named property; all URN refs resolve via Registry.

### State machine extension — `state_machines/M0-D.json`

`contract_id: TaskRunStateMachine`, `batch: M0-D`; validates against the M0-B
schema. Five entities with full transition rows
(from/to/trigger/actor/preconditions/cas/tx_writes/side_effects/recovery),
forbidden lists, 6 cross-layer rules, 6 failure windows:

- **Approval** REQUESTED→APPROVED/DENIED/EXPIRED; APPROVED→REVOKED. Terminal
  denial/revocation never silently reversed (F3 wakeup merge in same tx).
- **Reservation** REQUESTED→HELD→COMMITTED/RELEASED/EXPIRED. Hold before commit;
  consumed reservation never un-committed. Admission control, not a vendor cap.
- **BusinessOperation** PREVIEWED→APPLIED→RECEIPT_CONFIRMED/UNKNOWN;
  UNKNOWN→RECEIPT_CONFIRMED (reconciliation only); RECEIPT_CONFIRMED→COMPENSATED
  (new authorized action); PREVIEWED→FAILED. **UNKNOWN never auto-replays** (F4).
- **SecurityEventCase** OPEN→TRIAGED→CONTAINED→RESOLVED; OPEN→DISMISSED;
  TRIAGED→ACTION_FAILED (manual exit, no auto-release). Inspector ≠ fact authority.
- **RecoveryAuthority** RECOVERY_LOCKED→INVENTORY→RESYNC→NORMAL (admin sign-out);
  RECOVERY_LOCKED→RECOVERY_FAILED. Never auto-open scheduling; rolled-back DB
  never restores generation.

Domain entity state sets match their M0-D contract enums exactly
(Reservation/SecurityEventCase/RecoveryManifest) — `test_m0d_states_match_contract_enums`.

### Interface catalog — `interfaces/M0-D/core.json`

`contract_id: CoreBackendInterfaces`; validates against the M0-B schema. Eight
interfaces, every method declaring `tx_ownership`, `local_platform_diff`,
`capability_reject`, deadline/cancellation, exceptions, idempotency:

PlatformToolGateway (admit `caller_tx`, claim_dispatch `own_tx` — send only after
commit), ModelGateway (invoke `outside_tx_side_effect`), DataBoundaryGuard,
EgressGuard (after_commit_only + mTLS), BudgetAuthority (reserve/commit `own_tx`),
ConnectionAuthAdapter (reverify_freshness, unreachable→deny), ReconciliationService
(query_receipt, independent authorization), RecoveryAuthority (verify_generation /
signout_normal, admin-only).

## Cross-module composition

- M0-D extensions reuse the M0-B `TaskRunStateMachine` / `CoreBackendInterfaces`
  schemas (batch is a free string; `contract_id` const is batch-independent).
- `ReuseSupportProfile` refs `DeliveryManifest#/properties/profile` and
  `HostIntegrationContract#/properties/support_status` at property level.
- `DataEnvelope`/`ModelBinding`/`ProducerManifest`/`PlatformAPIContract` ref
  `TaskKind`; `ReferenceEnvironmentBackend` refs `CoreBackendInterfaces` +
  `EnvironmentLease`. No duplicate same-name types.

## Known limitations (recorded per signout)

- T09BusinessOperationAPI request/response refs and PlatformAPIContract
  `openapi://` catalog refs are placeholder URNs; concrete artifacts land with
  adapters (M3) / API delivery.
- ProducerManifest failure-window `fixture_ref` points at planned locations.
- Cross-field invariants (F3 same-tx re-check, F4 dedup/receipt windows,
  fail-closed freshness, capability-never-fallback) are admission/state-machine
  level, enforced by extension + M0-C spike tests, not JSON Schema.

## Sign-out binding

`signouts.json`: 20 M0-D records (DRAFT, owner=Coding Agent,
reviewer=zhansheng.lzs pending, sha256 schema digests, deps, known_limitations).
The M0-D state-machine/interface instances are bound to the M0-B
TaskRunStateMachine/CoreBackendInterfaces records via `instance_m0d` /
`instance_m0d_digest` (verified by `test_signout_digests_match_files`).

## Validation

`PYTHONPATH="$(pwd)/src:$(pwd)/packages/platform/src" .venv/bin/python -m pytest -q packages/platform/tests -p no:cacheprovider --confcutdir="$(pwd)" --rootdir="$(pwd)" -o asyncio_mode=auto`
→ **274 passed, 8 skipped** (M0-B contracts + 26 M0-C spikes + M0-D contracts/extensions).

## Exit gate

20 domain contracts DRAFT ✅ · domain state machines ✅ · concrete backend
interface catalog ✅ · sign-out digests bound ✅. FROZEN still gated on
delivery-decision.md (F1); M0-D runs against DRAFT contracts and does not change
that gate. Next: M0-E (11 learning/expert/skill contracts + B07 baseline), then
the single M0 commit once M0-A–E all close.