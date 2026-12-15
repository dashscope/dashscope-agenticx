# M5-A Implementation Card — Infrastructure-Independent Parts (PARTIAL)

Batch: M5-A · Status: **PARTIAL — infra-independent metering contracts +
repositories complete; real PostgreSQL atomic ledger / transactional outbox /
real IdP DEFERRED to user provisioning** · Date: 2026-12-15
Owner: Coding Agent · Reviewer: zhansheng.lzs (pending)
Authority: Plan M5-A (U01/U02/U04/U05/U08 + Web Lite 16.3 minimal metering);
frozen state_machines/M0-D.json (Reservation); contracts/uow.py participation
protocol; M5-A record schemas (DRAFT).
Depends on M0 (52b6901) + M1 (dbb7742) + partial-M2 (04a6ec2) + partial-M4-A
(7b48ae5, shared MemoryStore/ScopedRepository/frozen-state engine).

> Scope honored: the user asked to do the M5-A parts that do NOT depend on
> infrastructure now — usage normalization, idempotent ledger + settlement,
> reservation + concurrent hard budget, authoritative audit + idempotent outbox,
> and the Web Lite minimal usage query — and to defer real DB/IdP integration
> until ready. **No dependency was installed; no `pyproject.toml` /
> `package.json` was modified; Core was not touched.** The full M5-A/M5-B exit
> gate (real atomic ledger writes, transactional outbox delivery, real Sink
> retry, real IdP attribution) is NOT met by this partial delivery.

## Delivered

### 1. M5-A record contracts (DRAFT, registered)
`contracts/schemas/M5-A/{UsageRecord,AuditRecord,OutboxMessage}.schema.json` +
fixtures; registered in `manifest.json` + `signouts.json` (digest = sha256 of
schema bytes, deps `common:core:1`, reviewer pending). `tests/contracts/
test_manifest.py` BATCHES extended with `M5-A`. All three pass the generic
harness (draft 2020-12, `$id`/`contract_id`/`schema_version` consts,
`additionalProperties:false`, every top-level enum covered, no secret-named
property, all URN refs resolve). They stay **DRAFT** — FROZEN is gated on the
delivery-decision (F1) which awaits the user. U04 reuses the frozen M0-D
`Reservation` schema + state table (no new reservation schema).

### 2. Metering repositories (in-memory, scope-partitioned, UoW-bound)
`metering/{normalizer,usage,reservation,audit,query}.py` over the shared
`repositories/base.py` `MemoryStore`/`ScopedRepository` and the frozen-state
engine. Every mutation STAGES into the caller `InMemoryUnitOfWork`; a rolled-back
UoW discards staged mutations (no partial record). Cross-scope reads never leak.
- **U01 `ProviderUsageNormalizer`**: collapses raw single-provider snapshots into
  one canonical usage fact per attempt — cumulative takes the last total, deltas
  sum, duplicate sequence replays dedup, a failed attempt yields UNKNOWN, a
  retry is a separate attempt, a mid-call model route switch pins the last model,
  interim-only is PROVISIONAL and a final success is ACTUAL.
- **U02/U08 `UsageLedger`**: idempotent per (scope, idempotency_key) — duplicate
  or out-of-order delivery never double-bills. A late ACTUAL supersedes a
  PROVISIONAL/UNKNOWN estimate by revision delta within one lineage
  (`supersedes_ref` + `revision`); aggregation counts only the lineage HEAD, so
  provisional→actual replaces, never adds. UNKNOWN is never blindly released (no
  TTL dump) and stays metered until re-query/manual reconciliation; manual
  reconciliation requires an authorizer. Parent/child runs share the root task_id
  and each fact is counted once (no child double-count); a service actor is never
  aggregated as a human; purpose is carried for cost attribution.
- **U04 `ReservationRepository` + `BudgetAuthority`**: frozen Reservation
  lifecycle REQUESTED→HELD→COMMITTED/RELEASED/EXPIRED with revision CAS + fencing.
  The authority enforces a hard per-quota ceiling derived from committed state —
  a grant is blocked (`OverBudget`) when headroom cannot cover the hold, so
  concurrent admissions contend fairly and an over-budget request is rejected
  before any send right. Release/expiry reclaim the local hold; expiry only fires
  once the TTL has actually elapsed (no blind TTL release) and never proves
  no-send. `cap_semantics` fixed to `admission_control` (not a vendor billing cap);
  a terminal reservation is never resurrected.
- **U05 `AuditRepository` + `OutboxRepository`**: the AuditRecord is authoritative
  and fail-closed — `audit_required` commits in the SAME UoW as the action, so a
  rolled-back action leaves no audit and a committed action always has one;
  optional Sink delivery never gates the authoritative write. Idempotent per
  idempotency_key. The OutboxMessage gives idempotent delivery with a monotonic
  `delivery_cursor` that survives restart (a resumed relay never re-delivers below
  the cursor); a failed Sink attempt is FAILED + retryable without losing the
  message; `payload_ref` is an object reference, never an inline secret.
- **Web Lite `UsageQuery` (16.3 minimal subset)**: read-only personal usage for
  one actor and tenant-wide totals / by-purpose / by-actor-type breakdowns over
  the ledger's bound scope, counting only lineage heads (late ACTUAL never
  double-counted).

### 3. Tests (in-memory, NO database, NO real IdP)
`tests/metering/` — 39 tests:
- `test_normalizer.py` (8): U01 cumulative/delta/dedup/provisional/failed-UNKNOWN/
  retry-separate-attempt/model-route-switch/missing-model.
- `test_usage_ledger.py` (10): U02 duplicate no-double-bill, late-actual revision
  supersede + idempotency, UNKNOWN→late-actual, no blind release, manual
  reconciliation authorizer, parent-child no double-count, service≠human,
  negative rejected, rollback discards.
- `test_reservation.py` (8): U04 grant within budget, over-budget blocked,
  release reclaim, commit consumes, no blind TTL release, expiry after TTL frees,
  stale fencing rejected, terminal not resurrected.
- `test_audit_outbox.py` (8): U05 audit idempotency, fail-closed rollback drops
  action+audit, required audit commits with action, outbox enqueue idempotency,
  deliver sets cursor, restart resume no re-delivery, sink failure retryable,
  cross-scope isolation.
- `test_usage_query.py` (5): Lite personal/tenant/by-purpose/by-actor-type, late
  actual not double-counted.

## Deferred (recorded, not silently dropped) — full M5 needs user infra
- Real PostgreSQL atomic ledger writes + concurrent settlement under load; real
  transactional outbox + at-least-once Sink delivery/retry; Alembic wiring.
- Real IdP attribution (human vs service principal proof), real multi-provider
  U01 routing + adapter telemetry, real quota authority integration.
- U08 re-query against a live provider, late-actual ingestion pipeline, full
  reporting/export and cross-tenant admin views (later milestones / M5-B).
- B06 final freeze before ANY install.

## Validation
- Platform: `PYTHONPATH=src:packages/platform/src .venv/bin/python -m pytest -q
  packages/platform/tests -o asyncio_mode=auto` → **521 passed, 8 skipped**
  (467 partial-M4-A baseline + 39 new M5-A metering + 15 new M5-A contract
  harness checks).
- Main UT: Core untouched (`src/dashscope_agenticx/**` not modified) — no
  regression; full UT re-run at the end of all milestones.
- L3 deep local security review (qodersec, on-machine, no upload): 0 findings.
- black 23.3.0 + add-trailing-comma + flake8 6.1.0 clean on all new source/test
  files; pylint v3.0.2 clean on new source. (The repo git hook is the Aliyun
  AK-scan hook; the user runs the full pre-commit gate once after all milestones.)

## Files
New: `contracts/schemas/M5-A/{UsageRecord,AuditRecord,OutboxMessage}.schema.json`,
`contracts/fixtures/M5-A/**` (19 fixtures),
`metering/{__init__,normalizer,usage,reservation,audit,query}.py`,
`tests/metering/{conftest,test_normalizer,test_usage_ledger,test_reservation,
test_audit_outbox,test_usage_query}.py`, this card.
Modified: `contracts/manifest.json`, `contracts/signouts.json`,
`tests/contracts/test_manifest.py` (M5-A registration only).
NOT modified: Core (`src/dashscope_agenticx/**`), any `pyproject.toml` /
`package.json`, frozen M0 state tables. No dependency installed.