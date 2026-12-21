# B07 — Performance / Workload Baseline & Evaluation Protocol (M0-E)

Batch: M0-E / B07 · Status: protocol FROZEN for measurement; numbers are verification
targets, NOT current performance or external commitments · Date: 2026-12-15
Authority: development plan §21.1 / §21.1.1 / §21.2 / §21.3; m0 spec §9.
Measured evidence is delivered later by M4-B/M8-A2 (small-tier ramp) and M9/A06
(scale-tier reference deployment). This document freezes the workload, measurement
method and thresholds so later nodes cannot redefine them ad hoc.

## 1. Two tiers (both are verification targets)

### 1.1 Engineering small tier — protocol / fault / performance regression

NOT a target-scale proof. Used from M4-B/M8-A2 onward to ramp load and find
bottlenecks early (event connections, identity checks, DB connections, queue backlog).

| Item | Frozen initial verification requirement |
|---|---|
| Roles / tenants | ≥3 tenants, multiple workspaces per tenant, human + service identities |
| Workers | ≥2 workers; inject crash, lease expiry, duplicate delivery |
| Load | 30 simulated users, 100 active tasks; model/tool fixed-latency mocks |
| API | requests excluding model/external-tool execution: p95 target ≤500ms, fixed environment |
| State propagation | committed durable state → Web visible target ≤2s, event congestion counted |
| Recovery | safely-recoverable tasks handled within lease TTL + two scheduling cycles |
| Fairness | bounded wait for small tenants under explicit quotas; report long tail, not just mean |
| Security / side effects | all prescribed negative cases: 0 privilege escalation, 0 unintended duplicate writes |

### 1.2 Scale tier — M9 release gate

Same representative enterprise within a frozen peak window: ≥1,000 distinct user
identities online simultaneously, while other tenants' workloads remain to verify
isolation/fairness. Real identities, ACL, API, state persistence, approval, audit and
queue MUST be real implementations — representative submit/query/event-subscribe/
reconnect/approval/receipt flows, not keep-alive or registered-seat counts.

## 2. B07 sign-out items (frozen here, measured at M9/A06)

- Workload source; user/role ratio; peak window + duration; request rate + task mix;
  Memory dataset; child-run fan-out; dependency quotas.
- Thresholds: API / event / queue / task long tail; error / rate-limit; recovery;
  small-tenant wait.
- **Separate metric axes (never conflated):** online users vs connections; task
  submission rate; Task/Run concurrency; model/tool/sandbox concurrency.
  "1,000 online" MUST NOT be derived into "1,000 executing".
- Restricted dependencies reject by capacity or queue — never masked by unbounded retry.

## 3. Child-run concurrency benefit (§21.1.1) — two independent load axes

1. Fix online users, raise root-task arrival rate.
2. Fix root-task load, raise parallel child-runs per root task.

Report root in-flight/waiting, child queued/active, model/token/Memory/MCP/sandbox and
downstream concurrency. UNVERIFIED, partial, or queued sub-tasks are NOT counted as
accepted throughput.

Controlled comparison in an engineering reference scenario with parallelizable
independent steps: deterministic parallel query/rules (if applicable) vs single-agent
parallel tool calls vs child-run serial vs child-run controlled-parallel. Fix inputs,
permissions, acceptance, tools and dependency quotas; agent arms use the same
model/budget; non-agent arms are not forced to add model steps. Record end-to-end p95,
accepted tasks/hour, total cost per accepted task, queue tail, tenant fairness; give the
saturation point and a recommended fan-out cap — not the max process count.

Safety/recovery under parallelism: large tasks + small tenants concurrent; inject child
worker loss, parent cancel, dependency rate-limit. Verify parent wait releases workers,
restart does not re-spawn, no new action admitted after cancel/revocation, child cannot
widen authorization, partial evidence never counts as accepted. No default fan-out
increase where parallel benefit is unproven; reference-target data does not replace
PV02 real business net benefit.

## 4. Memory A/B/C ablation (§21.2)

- A: frozen 1.0.2 baseline.
- B: budget, dedup, validity, context optimization.
- C: B + reviewed approved experience/Skill.

Tasks cover new tasks, repeat/follow-up, correction, resource change, version conflict,
multi-hop, failure recovery. Fix same model/tool/budget; cold/hot cache separated; all
failure/retry/background costs counted. Report acceptance rate, total cost/successful
task, p50/p95 total time, call count, error/expired memory, human takeover, extra curation
cost.

Hard gate: no new regression on critical-fact and permission cases; without independent
task evidence, LD-PMD or other complex strategies are NOT enabled by default. Economic
benefit targets and non-inferiority tolerance are frozen BEFORE runs; insufficient sample
size/interval ⇒ mark exploratory; no seed/task cherry-picking for "across-the-board gains".
Unproven optional strategies stay experimental, but this version's Memory budget/scope/
version/candidate flow must still be complete.

## 5. PV01 / PV02 customer & non-Agent protocol (§21.3)

Memory A/B/C is a technical ablation, NOT enterprise net-benefit proof.

- **PV01** freezes applicable customer profile, onboarding prerequisites / GapReport,
  success-rate / human-takeover / net-saving tolerance, and maintenance responsibility.
- **PV02** compares human/original business flow, fixed-rule automation, Agent baseline,
  and Skills-enhanced. Same business scope/permissions/acceptance/output-quality bar across
  arms; agent arms fix model/tool/budget; non-agent arms neither fabricate model consumption
  nor are forced to use models. Ticket-dispatch reference targets prove protocol only;
  separately state whether the Agent contributes to requirement clarification, multi-source
  investigation, variant/exception handling, or method reuse.

BusinessValueReport reports model/tool/cloud-resource cost, employee operation/review/
approval minutes, Oracle/test/connector/ops maintenance, candidate-generation + human
curation hours, and onboarding amortization period/currency/estimate source. Human-cost
collection comes from authorized pilots or controlled human experiments; assumptions are
explicitly marked estimates; human-curated examples are NOT counted as fully-automatic
benefit.

PV03 without real customer evidence is marked UNVERIFIED; simulated 30-user/100-task or
reference targets MUST NOT be extrapolated into commercial effect. State ≤2s does not mean
restricted-body instant streaming delivery.

## 6. Measurement discipline (release口径)

Record actual resources, versions, quotas, workload, pass conditions and failed items.
Over-threshold ⇒ fix and re-verify, or explicitly adjust the approved scope via the existing
process; never delete slow tasks or hide rejections outside the denominator. No extrapolation
to unmeasured higher user counts, task concurrency, or customer production SLA. Reconciliation,
audit and state recovery are never disabled under overload.

## 7. Exit gate (M0-E/B07)

Workload/measurement/threshold protocol frozen ✅ · two independent child-run load axes
defined ✅ · Memory A/B/C + PV01/PV02 protocol frozen ✅ · separate metric axes enforced ✅.
Actual scale-tier numbers remain M9/A06 evidence; this protocol does not claim performance.