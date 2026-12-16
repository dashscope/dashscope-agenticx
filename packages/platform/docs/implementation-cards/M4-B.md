# M4-B Implementation Card — Infrastructure-Independent Parts (PARTIAL)

Batch: M4-B · Status: **PARTIAL — J02–J12 execution orchestration + J12
reference environment supervision complete over in-memory record authority;
real DB / HTTP / independent-process / ObjectStore / production network
isolation integration DEFERRED to user provisioning** · Date: 2026-12-16
Owner: Coding Agent · Reviewer: zhansheng.lzs (pending)
Authority: Plan M4-B (J02–J12 execution, approval unwind/re-entry, batch &
child-Run recovery, J12 reference environment supervision, business
reconciliation/compensation) + cross-cutting F3 wakeup confluence, F4 receipt
window, §4.3.7 cross-Run retry, §4.3.8 recovery send-lock; frozen M0-B state
tables (Task/Run/ToolAction/DispatchClaim/Approval/Suspension/Batch/Child/
Checkpoint/UploadLease/EnvironmentLease) and M0-D `ReferenceEnvironmentBackend`
contract. M4-B adds **no new contract schema** — every flow reuses the frozen
M0-B/M0-D contracts and the M4-A record authority.
Depends on M0 (52b6901) + M1 (dbb7742) + partial-M2 (04a6ec2) + partial-M4-A
(7b48ae5) + partial-M5-A (50c5e53) + partial-M3-A (6e7c36d, gateway/grant/
revocation epoch + business ledger).

> Scope honored: the user asked to do the M4-B parts that do NOT depend on
> infrastructure now — the execution orchestration that wires the M4-A record
> authority, M3-A gateway and J12 environment into the J02–J11 flows, plus the
> J12 reference environment management kernel — and to defer real
> DB/HTTP/process integration until ready. **No dependency was installed; no
> `pyproject.toml` / `package.json` was modified; Core was not touched.** The
> full M4-B exit gate (task survives real browser-close/worker-kill/approval-
> restart/duplicate-delivery over a real DB, J12 real independent-process
> recovery/cancel/GC, SEC02/03/04/07 first HTTP business E2E) is NOT met by this
> partial delivery; the in-memory doubles prove the transition/authority logic
> the real integration reuses.

## Delivered

### 1. Recovery authority (`execution/recovery.py`, §4.3.8)
`RecoveryAuthority` is the independent source of `deployment_recovery_generation`
(never derived from a checkpoint). `lock` bumps the generation, records a
`RecoveryManifest` (locked scope, new generation, retained-action identity
inventory) and sets RECOVERY_LOCKED; `guard_admission` / `guard_dispatch` forbid
new admission and new DispatchClaim while locked, and reject any dispatch pinned
to an older generation — so an old generation can never revive after a DB
rollback. Missing retained identity means no new-key redo. The full cross-domain
disaster drill is M9 (deferred); this is the send-lock kernel scheduler/sender
share.

### 2. J02 scheduler (`execution/scheduler.py`)
`RunScheduler` (never a worker) admits a Task and claims its Run in ONE tx,
bumping the fencing token so a revived old worker is rejected. Expired-lease
takeover keeps state and bumps fencing (no backward transition); a non-expired
takeover is refused. Concurrency cap enforced; admission forbidden while
RECOVERY_LOCKED. `assert_fencing` rejects a stale token. Duplicate delivery is a
revision-CAS reject, never a second claim.

### 3. J05/T06 unique sender + §4.3.7 cross-Run retry (`execution/sender.py`)
`UniqueSender`: ONE DispatchClaim per logical send. Admission + grant
re-verification run BEFORE the claim commits, so a revoked epoch / stale
generation / missing approval / non-allowlisted tool never dispatches. A lost
success response or failed DB commit goes UNKNOWN and is reconciled — never
blind-redone (`reconcile` confirms committed ⇒ SUCCEEDED + SEND_CONFIRMED, or
not-committed ⇒ FAILED + NO_SEND_PROVEN). Result delivery is idempotent (a
duplicate receipt for a committed action is a no-op). Cross-Run retry is only
RESUME_CONFIRMED or READ_ONLY_REPLAN with an `ActionLineageRef` to the original
logical action/result/operation; a partial write without a stable step mapping
is rejected for reconciliation/manual handling. New business intent is a new
Task/operation.

### 4. J04 approval unwind/re-entry + F3 (`execution/approval_flow.py`)
`ApprovalFlow`: approval facts live in ONE authority (the Approval record),
never a second copy in the gateway. A parameter/policy change invalidates the
old approval (bound_digest + policy_revision). **F3**: the registration tx
re-checks authoritative facts (approve-before-suspend merges to WAKE_PENDING),
the completion side writes a durable idempotent wakeup, resume is unique per
suspension (a second dequeue is a no-op), and revocation is re-verified BEFORE
resume so a revoked allow is never inherited.

### 5. J10 batch barrier (`execution/batch_flow.py`)
`BatchBarrier` delegates to the M4-A BatchRepository: no premature completion
while results pending, identity-paired results (unknown action never falsely
paired), stale fencing rejected, drain → WAITING_APPROVAL → resume.

### 6. J06/J11 child fan-out (`execution/child_flow.py`)
`ChildFanout`: restricted fan-out enforces depth, concurrent and cumulative
caps; budget/deadline inherited; a child never re-spawns the same slot (dedup);
after root cancellation no new write is admitted; UNKNOWN children reconcile,
never blind re-spawn.

### 7. J03/J08 checkpoint recovery (`execution/checkpoint_flow.py`)
`CheckpointRecovery`: a manifest stages with its upload lease in one tx; publish
is gated on the lease being READY and publishes the lease + supersedes the
previous manifest in the SAME tx. A bad digest invalidates; an orphan/aborted
lease is GC-claimed. Only a COMMITTED manifest is restorable; manifests/leases
are bound to the recovery generation.

### 8. J07 acceptance projection (`execution/acceptance.py`)
`AcceptanceProjection`: turn.finished is NOT acceptance completion. A SUCCEEDED
run without verification evidence projects UNVERIFIED (counted separately from
FAILED); only a verified terminal success with a final artifact is ACCEPTED.
Projection is idempotent — duplicate event delivery never double-counts.

### 9. J09 business reconciliation + F4 (`execution/business_flow.py`)
`BusinessReconciliation`: a business write is approval-gated and idempotent per
(domain, operation_id). A lost commit response goes UNKNOWN; reconciliation
queries the receipt inside the trusted window — a lookup miss is NOT proof of
non-commit, and past the window there is no silent replay. Compensation is a NEW
Task/operation linked to the original, version-checked, refused for an
irreversible side effect. Late callbacks are rejected by the receiver.

### 10. J12 reference environment supervision (`environment/`)
- `EnvironmentLeaseRepository` (`lease.py`): authoritative lease lifecycle over
  the frozen M0-B EnvironmentLease state table. A lease is bound to a generation
  (a change stops new actions); GC is blocked while operation/checkpoint refs
  remain and only claims a RELEASED, expired lease at the expected generation; a
  late restore never revives a GC_CLAIMED lease; root cancellation bumps
  cancellation_epoch. In-tx `_advance`/`ready_in_tx`/`released_in_tx` helpers
  compute multi-step transitions in memory (the UoW defers writes to commit, so
  a repo cannot read back its own staged insert within one tx).
- `ReferenceEnvironmentBackend` (`backend.py`): the frozen M0-D reference backend
  double — runs a FIXED registered program against a persistent in-memory
  workspace + content-addressed snapshot objects. NOT a returns-preset-success
  mock, never accepts arbitrary model-generated code, NOT production isolation
  (T10b). Denied capabilities (arbitrary_continuation / dynamic_inner_approval /
  production_network_isolation) raise ControlUnsupported BEFORE dispatch; no
  host-process fallback.
- `EnvironmentManager` (`manager.py`): the manager (never a worker) owns
  allocate/reattach/suspend/snapshot-rebuild/resume/release/GC/cancel. A
  generation change revokes gateway grants; snapshot-rebuild restores persistent
  state at the bumped generation and revokes the scope epoch (expired tokens are
  never restored).
- `SandboxSupervisor` (`supervisor.py`): the supervisor (never a worker) is the
  actor for gc_claim / backend_lost_unrecoverable. It reattaches a restarted
  manager at the current generation, marks a vanished backend FAILED, and sweeps
  orphan RELEASED leases (claims only expired leases with no unresolved refs).

## Tests (in-memory, NO database, NO real process, NO HTTP server)
`tests/execution/`, `tests/environment/` — 68 new tests:
- `test_orchestration.py` (18): J02 admit/claim fencing, duplicate delivery,
  concurrency cap, expired-lease takeover + old-worker rejection, recovery-locked
  admission; J05/T06 dispatch+confirm idempotent, UNKNOWN reconcile committed /
  not-committed, unknown-effect approval, policy deny, revoked epoch, old
  generation, tool not allowlisted; §4.3.7 readonly replan / invalid mode /
  partial-write-no-mapping / write-with-mapping; §4.3.8 lock bumps generation +
  guards.
- `test_flows.py` (30): approval F3 (approve-before-suspend merge, suspend-before-
  approve wakeup + unique resume, revoked-epoch resume rejected, changed-digest
  invalidates old approval); batch J10 (no premature completion, unknown-action
  no false pairing, drain+resume, stale fencing); child J06/J11 (depth cap, dedup
  no respawn, fanout cap, cancel blocks new writes, UNKNOWN reconcile); checkpoint
  J03/J08 (publish requires READY lease, committed-only cursor, bad digest
  invalidates, orphan GC, old generation rejected); acceptance J07 (verified
  ACCEPTED, UNVERIFIED separate from FAILED, idempotent); business J09/F4
  (approval required, apply+duplicate idempotent, UNKNOWN reconcile within window,
  lookup miss stays UNKNOWN, past window no silent replay, compensate new op /
  version conflict / irreversible, late callback rejected).
- `tests/environment/test_lifecycle.py` (20): allocate ACTIVE + persistent
  workspace, allocate dedup, cross-scope denied, unavailable backend fails closed,
  undeclared program denied, denied capabilities ControlUnsupported, inspect
  missing, reattach generation-checked, suspend checkpoint ref, snapshot-rebuild
  bumps generation + revokes + preserves state, rebuild requires SUSPENDED,
  release blocked by active operations, release then GC blocked not-expired, GC
  claims expired, late restore never revives GC_CLAIMED, snapshot RELEASED /
  GC_CLAIMED rejected, restore missing-object digest mismatch, root cancel bumps
  epoch + revokes + blocks new actions, supervisor mark_lost FAILED + revokes,
  supervisor sweep claims expired / blocks refs / skips unexpired.

## Deferred (recorded, not silently dropped) — full M4-B needs user infra
- Real DB persistence of the M4-A records + real cross-store UoW; real HTTP
  business E2E (SEC02/03/04/07) over the gateway.
- J12 real independent-process supervision / heartbeat liveness, real ObjectStore
  snapshots, production sandbox network isolation (T10b / M3-B).
- Real multi-worker cluster liveness / lease renewal; real distributed recovery-
  generation source; full cross-domain disaster drill (M9).
- Real backend execution wiring of the UniqueSender DispatchClaim to a live
  tool/process (in-memory doubles now).

## Validation
- Platform: `PYTHONPATH=src:packages/platform/src .venv/bin/python -m pytest -q
  packages/platform/tests -o asyncio_mode=auto` → **700 passed, 8 skipped**
  (632 partial-M3-A baseline + 68 new M4-B tests).
- Full UT (platform + main): **4230 passed, 13 skipped** — Core untouched
  (`src/dashscope_agenticx/**` not modified), no regression.
- black 23.3.0 + add-trailing-comma + flake8 6.1.0 + pylint v3.0.2 + mypy clean on
  all new/modified M4-B source/test files. (The repo git hook is the Aliyun
  AK-scan hook; the user runs the full pre-commit gate + security review once
  after all milestones.)

## Files
New: `execution/{recovery,scheduler,sender,approval_flow,batch_flow,child_flow,
checkpoint_flow,acceptance,business_flow}.py`,
`environment/{__init__,errors,lease,backend,manager,supervisor}.py`,
`tests/execution/{conftest,test_orchestration,test_flows}.py`,
`tests/environment/{conftest,test_lifecycle}.py`, this card.
Modified: `execution/__init__.py` (eager orchestration exports),
`repositories/actions.py` (added `DispatchClaimRepository.reconcile_no_send` —
UNKNOWN→NO_SEND_PROVEN via `reconciliation_proves_no_send`, the legal trigger
from UNKNOWN; `prove_no_send` is CLAIMED-only), `kernel.py` (the annotation-only
`execution.host` import moved under TYPE_CHECKING, breaking the
kernel→execution→repositories→experts→kernel circular import so the execution
package can export orchestration eagerly).
NOT modified: Core (`src/dashscope_agenticx/**`), any `pyproject.toml` /
`package.json`, frozen M0 state tables, `contracts/manifest.json`,
`contracts/signouts.json`. No dependency installed.