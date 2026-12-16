# M5-B Implementation Card — Infrastructure-Independent Parts (PARTIAL)

Batch: M5-B · Status: **PARTIAL — ProducerManifest + mandatory model dispatch
factory, three-quota real enforcement, reconciliation/cost reports, U06/U09
trace content policy, SEC06 SecuritySupervisor and SEC07 SecurityEventCase
disposition complete over in-memory doubles; real DB persistence / SLS Sink /
IdP / live-provider re-query / distributed cursor / SecurityContainment
execution DEFERRED to user provisioning** · Date: 2026-12-16
Owner: Coding Agent · Reviewer: zhansheng.lzs (pending)
Authority: Plan M5-B (§13/§13.1: connect U02/U04/U05 to the producers actually
delivered so far, version-managed ProducerManifest + mandatory public model
entry, three quotas real enforcement, total reconciliation / visible missing /
three-category cost report, U06/U09 content policy, SEC06 independent
Audit/Outbox supervision, SEC07 rule disposition/revocation/failed cases/manual
review) + security spec §10 items 19-22/26/27; frozen M0-D contracts
(ProducerManifest, SecurityEventCase, Reservation) and the M5-A metering
repositories + M3-A ModelGateway/DataBoundaryGuard + M3-B backends. M5-B adds
**no new contract schema** — every flow reuses the frozen M0-D/M5-A contracts.
Depends on M0 (52b6901) + M1 (dbb7742) + partial-M2 (04a6ec2) + partial-M4-A
(7b48ae5) + partial-M5-A (50c5e53) + partial-M3-A (6e7c36d) + partial-M4-B
(0c85802) + partial-M3-B (0633807).

> Scope honored: the user asked to do the M5-B parts that do NOT depend on
> infrastructure now — the producer governance / quota / reconciliation /
> trace-policy / security-supervision kernel that wires the M5-A metering and
> M3-A gateway into the §13 flows — and to defer real DB/IdP/SLS/live-provider
> integration until ready. **No dependency was installed; no `pyproject.toml` /
> `package.json` was modified; Core was not touched.** Acceptance covers ONLY
> the business main/sub Run model producers delivered so far; the undelivered
> M6/M7 producers (expert_evaluation / skill_learning / diagnostic / maintenance
> / security_analysis) are registered as `unverified` placeholders that can
> NEVER be marked verified or claimed covered. The full M5-B exit gate (real
> provider re-query, real SLS Sink delivery, real distributed cursor persistence
> and SecurityContainment execution) is NOT met by this partial delivery; the
> in-memory doubles prove the policy/authority logic the real integration reuses.

## Delivered

### 1. ProducerManifest + mandatory model dispatch factory (`metering/producers.py`)
`ProducerManifest` is ONE version-managed registry (frozen M0-D contract):
every producer carries trusted TaskKind/purpose, code/test entry, identity
source, ModelBinding, data policy, UsageAdapter/Reservation and evidence refs.
A new producer can never self-claim `verified` and an unverified producer can
never carry acceptance evidence; `verify_producer` requires per-producer
evidence (the parameterized contract test passing). `coverage_claim`
existing_producers_verified / all_stage_producers_verified requires EVERY listed
producer verified — an undelivered M6/M7 placeholder blocks the claim, so future
producers can never be claimed covered. The snapshot freezes the metering
invariants (duplicate_attempt_full_metering=true, late_delta_double_charge=false,
missing_usage_as_zero=false, dedup_key=(call_id, attempt_id, revision)), the
three model failure-window resend policies and the outbox facts
(no global total order, dedup by event_id, cursor never skips unprocessed /
never replays revoked bodies, late events correlate).
`ModelDispatchFactory` is the ONLY model construction/dispatch path: it composes
the M3-A ModelGateway + M5-A UsageLedger/Reservation and rejects any call without
trusted identity, producer attribution, a matching Binding or a COMMITTED
reservation whose quota matches the producer budget. There is deliberately NO
fallback to a default local client — a missing prerequisite raises. Purpose/kind
come from the trusted manifest; a client-supplied purpose is rejected. Usage is
recorded idempotently per (call_id, attempt_id, revision); a duplicate/retry
attempt is separately and fully metered. The three failure windows are enforced:
before_send resend requires a NoSendProof, after_send_before_response marks
UNKNOWN (never blind retry), after_response_before_ledger replays the persisted
response into the ledger (never re-invokes the model).

### 2. Three-quota real enforcement (`metering/quota.py`)
`QuotaAuthority` enforces three distinct quota kinds for real, not just recorded:
concurrency (max in-flight calls; over-cap rejected before any send right,
released slot reclaimed, idempotent per call_id, fair arrival order), model Token
(hard headroom ceiling via the M5-A BudgetAuthority — OverBudget before send) and
tool QPS (sliding-window rate limit; expired hits dropped, over-limit rejected).
The three kinds share one budget authority rather than three divergent caps.

### 3. Reconciliation + cost reports (`metering/reports.py`)
`UsageReconciliation` totals only lineage heads (a late ACTUAL that superseded a
PROVISIONAL estimate is never double-counted) and makes missing usage VISIBLE —
an expected call with no usage fact is reported missing, never silently zero;
UNKNOWN follows the U08 protocol and is never blind-TTL released. The cost report
distinguishes three categories that must never be conflated: vendor actual
metering (ACTUAL heads), price-table estimate (PROVISIONAL/UNKNOWN heads) and
resource allocation (held/committed reservation admission holds). Unit success
cost charges the numerator with ALL related failed/retry spend, not only
successful Runs; a task with no successful run has an undefined unit cost, never
a flattering zero.

### 4. U06 trace content policy + U09 data policies (`metering/trace_policy.py`)
`TracePolicy` implements four data policies (off / metadata / referenced /
diagnostic). Metadata never carries body/credentials or other sensitive fields
(tool arguments, SQL, URL, path, error text are not laundered into "metadata");
content is referenced by ObjectRef, never inline; cross-tenant record AND export
are rejected; the in-memory `TraceBuffer` is bounded and evicts oldest entries.
Even when diagnostic Trace is OFF the required execution_state is still recorded
— metering/security audit never disappear because tracing was disabled. Refusing
content persistence (off/metadata) never claims the content is recoverable;
revoked content can never be restored through derived memory or replayed on
export; recovery content access needs separate authorization, never automatic.

### 5. SEC06 SecuritySupervisor (`security/supervisor.py`)
`SecuritySupervisor` runs INDEPENDENT of the Worker: it consumes the persistent
Audit/Outbox stream by a monotonic per-scope cursor, dedups by unique event_id,
correlates late events (never drops them, never regresses the cursor), resumes
after restart from the persistent DELIVERED outbox facts, and raises a backlog
alert when unprocessed events pile up. The cursor never advances past an
unprocessed event — a failed processing leaves the cursor below it for retry,
never silently skipped. When a deterministic rule matches an event it raises a
SecurityEventCase (detector=deterministic_rule, classification=fact); a late
event correlates to the existing case.

### 6. SEC07 SecurityEventCase disposition (`security/cases.py`)
`SecurityEventCaseRepository` over the frozen M0-D state machine: OPEN→TRIAGED→
CONTAINED→RESOLVED, TRIAGED→ACTION_FAILED, OPEN→DISMISSED. Capabilities are
separated (investigation / disposition / approval); admin_default_full_access,
inspector_is_authorization and auto_release_allowed are fixed false. An
inspector_agent conclusion is inference, never fact. CONTAINED requires an
approved deterministic rule or authorized manual action with executed=true + a
containment_ref, and the disposition actor must differ from the investigator;
the audit commits in the SAME UoW so a failed audit rolls back the containment
(never falsely CONTAINED). A failed containment is ACTION_FAILED with reason +
responsible actor (executed=false). RESOLVED/DISMISSED need a non-sensitive
reason; DISMISSED additionally needs dismissal authorization. Isolation release
is manual-reviewed only — never automatic. Evidence is referenced (ObjectRef),
never inline bodies/secrets; late events correlate idempotently. The forbidden
edges (RESOLVED→OPEN terminal, ACTION_FAILED→CONTAINED) are rejected by the
frozen state machine.

## Tests (in-memory, NO database, NO real process, NO SLS/IdP/live provider)
`tests/metering/`, `tests/security/` — 90 new tests:
- `test_producers.py` (30): manifest register/verify/coverage-claim (future
  producer never covered), frozen metering/failure-window/outbox facts, dispatch
  requires verified producer / identity / attribution / matching binding /
  committed reservation, client-forged purpose rejected, no local fallback,
  idempotent same attempt vs fully-metered duplicate attempt, restricted content
  / stale epoch / audit-failure fail-closed, before-send NoSendProof, after-send
  UNKNOWN→replay ACTUAL, over-budget block, and a PARAMETERIZED per-producer
  contract test over business_main_run + business_sub_run.
- `test_quota.py` (11): concurrency full/release/idempotent/no-cap/fair-order,
  token within-headroom/over-budget, QPS within/over/sliding-window/no-limit.
- `test_reports.py` (6): heads-only total, visible missing, UNKNOWN never zero,
  three-category cost breakdown, unit success cost includes failed/retry,
  no-success undefined.
- `test_trace_policy.py` (15): unknown policy, sensitive metadata rejected,
  clean metadata, execution_state required even off, off no recoverable content,
  cross-tenant record/export rejected, bounded buffer eviction, metadata no
  content ref, referenced by-ref, recovery authorizer, refusing persistence not
  recoverable, revoked not recoverable / not replayed.
- `test_cases.py` (20): fixed-false defaults, inspector not fact, evidence
  ObjectRef, triage, containment trigger/ref/actor-separation/executed,
  audit-failure rollback, ACTION_FAILED reason+actor, resolve/dismiss
  authorization, forbidden reopen/assume-contained, manual-only release,
  late-event correlation idempotent, revision CAS conflict.
- `test_supervisor.py` (8): monotonic cursor, event_id dedup, late correlate
  never regress, restart-resume from persistent outbox, backlog alert,
  never-skip-unprocessed, rule raises case, late event correlates to case.

## Deferred (recorded, not silently dropped) — full M5-B needs user infra
- Real PostgreSQL persistence of the manifest/usage/reservation/audit/case
  records + cross-store UoW; real distributed cursor persistence for SEC06.
- Real SLS/Sink delivery of the Outbox and real IdP trusted-identity source.
- Real live-provider re-query / late-actual reconciliation against a vendor
  (U08); real price-table versioning and currency reporting (U03).
- Real SecurityContainment execution controller, cross-tenant evidence
  authorization + audit, and the live InspectorAgent model (SEC08 is M7).
- Real ObjectStore retention/delete and trace export; CI native-provider bypass
  check and unauthorized-egress blocking against a live network.
- M6/M7 producers (expert_evaluation / skill_learning / diagnostic / maintenance
  / security_analysis) — registered as unverified placeholders, NOT claimed
  covered; each future producer bumps this same manifest and runs the same
  parameterized contract test before it can be verified.

## Validation
- Platform: `PYTHONPATH=src:packages/platform/src .venv/bin/python -m pytest -q
  packages/platform/tests -o asyncio_mode=auto` → **901 passed, 8 skipped**
  (811 partial-M3-B baseline + 90 new M5-B tests).
- Full UT (platform + main): **4431 passed, 13 skipped** — Core untouched
  (`src/dashscope_agenticx/**` not modified), no regression.
- black 23.3.0 + add-trailing-comma + flake8 6.1.0 + pylint v3.0.2 + mypy clean on
  all new/modified M5-B source/test files. (The repo git hook is the Aliyun
  AK-scan hook; the user runs the full pre-commit gate + security review once
  after all milestones.)

## Files
New: `metering/{producers,quota,reports,trace_policy}.py`,
`security/{__init__,cases,supervisor}.py`,
`tests/metering/{test_producers,test_quota,test_reports,test_trace_policy}.py`,
`tests/security/{conftest,test_cases,test_supervisor}.py`, this card.
Modified: `metering/__init__.py` (M5-B exports), `metering/usage.py`
(public `lineage_heads()` for reports), `metering/reservation.py`
(public `list_reservations()`), `metering/audit.py` (public `list_messages()`
for restart-resume), `tests/metering/conftest.py` (shared M5-B fixtures).
NOT modified: Core (`src/dashscope_agenticx/**`), any `pyproject.toml` /
`package.json`, frozen M0 state tables/schemas, `contracts/manifest.json`,
`contracts/signouts.json`. No dependency installed.