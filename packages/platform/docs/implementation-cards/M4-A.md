# M4-A Implementation Card — Infrastructure-Independent Parts (PARTIAL)

Batch: M4-A · Status: **PARTIAL — infra-independent authoritative records +
state transitions complete; real PostgreSQL atomicity / 2-worker cluster /
per-boundary process-kill recovery DEFERRED to user provisioning** ·
Date: 2026-12-15
Owner: Coding Agent · Reviewer: zhansheng.lzs (pending)
Authority: Plan M4-A (J01/J02/J04/J05/J10/J11 + J03/J08 records); frozen
state_machines/M0-B.json + M0-D.json; contracts/uow.py participation protocol.
Depends on M0 (52b6901) + M1 (dbb7742) + partial-M2 (04a6ec2, E00a resolver).

> Scope honored: the user asked to do the M4-A parts that do NOT depend on
> infrastructure now — authoritative Task/Run/ToolAction/Approval/Checkpoint/
> Batch/Child records + frozen state transitions, idempotency, revision CAS and
> fencing — and to defer real DB/IdP integration until ready. **No dependency
> was installed; no `pyproject.toml` / `package.json` was modified; Core was not
> touched.** The full M4-A/M4-B exit gate (real 2-worker queue, per-boundary
> kill/restart, agent execution E2E) is NOT met by this partial delivery.

## Delivered

### 1. Frozen state-machine transition guard (shared infrastructure)
`contracts/statemachine.py`.
- `StateMachine.load()` reads the SINGLE-authority transition tables
  (`state_machines/M0-B.json` + `M0-D.json`) — no re-listed copy of the edges.
  `check(entity, from, trigger, to)` enforces transition-row membership + the
  terminal-no-outgoing rule, raising `IllegalTransition` otherwise. Mirrors
  `tests/contracts/test_state_machines.py::_transition_legal`. Conditional
  `forbidden` rows (e.g. `OPEN->COMPLETED` with pending actions) are
  preconditions the owning repository enforces before emitting the trigger.
  `default_state_machine()` is a process-wide cached guard.

### 2. Authoritative repositories (in-memory, scope-partitioned, UoW-bound)
`repositories/{base,tasks,actions,approvals,batches,checkpoints}.py`.
- `MemoryStore` partitions every record by deployment/tenant/workspace;
  cross-scope reads never leak, cross-scope writes raise `ScopeViolation` —
  the same isolation the M2 PostgreSQL RLS policies enforce. Every mutation
  STAGES into the caller `InMemoryUnitOfWork`; repositories never implicitly
  commit. A rolled-back UoW discards staged mutations (no partial record).
- **J01 `TaskRepository`**: idempotent submit key (a duplicate request returns
  the original task, never a second); expert pins fixed through the M2/E00a
  `SeedResolver` (a forged version is rejected, a forged `build_ref` ignored);
  the acting principal comes from the authenticated identity — a client-forged
  `actor_id`/`actor_type` is rejected (`CapabilityDenied`), never stored. Task
  creation + the QUEUED run stage into ONE UoW (atomic).
- **J02 `RunRepository`**: `claim` bumps a monotonic fencing token; revision CAS
  rejects duplicate delivery / a second worker; `takeover` of an EXPIRED lease
  bumps fencing so a revived old worker can no longer write; suspend/resume and
  terminal transitions guarded by the frozen Run table. Run lifecycle never goes
  backward to QUEUED; UNKNOWN side effects land in NEEDS_RECONCILIATION (no
  auto-replay).
- **J05 `ToolActionRepository` + `DispatchClaimRepository`**: intent/idempotency;
  PREPARED has NO send right (forbidden PREPARED->SUCCEEDED); `sender_claim`
  creates a DispatchClaim in the same UoW; a lost success response moves
  DISPATCHED->UNKNOWN; UNKNOWN never auto-replays (forbidden UNKNOWN->DISPATCHED)
  and only trusted reconciliation confirms committed (SUCCEEDED) / not (FAILED).
  Result delivery is idempotent (duplicate receipt = no-op). Rollback leaves no
  partial action.
- **J04 `ApprovalRepository` + `SuspensionRepository` (F3)**: approval
  create/approve/deny/revoke/expire; denial and revocation terminal. An approval
  binds arguments digest + policy revision — a parameter/resource/policy change
  makes the old approval invalid (`is_valid_for` False). F3: approve-before-
  suspend lands directly in WAKE_PENDING (no lost wakeup); completion-side
  wakeup merges WAITING->WAKE_PENDING; duplicate Outbox wakeup and second dequeue
  after restart are no-ops (no duplicate resume); the durable record survives
  either-side restart.
- **J10 `BatchRepository`**: identity pairing of each terminal result to its OWN
  ordered action slot; completion is a barrier — a sibling in-flight blocks
  COMPLETED (no false pairing); a result for an unknown action is rejected;
  drain -> WAITING_APPROVAL -> resume reopens the ORIGINAL batch; interrupt ->
  PARTIAL -> resume preserves partial results. Stale fencing cannot rewrite
  pairing.
- **J11 `ChildRepository`**: unique per (parent_run_id, delegation_action_id,
  child_slot) — duplicate registration returns the existing child, never
  re-spawns; ADMITTED cannot skip execution to SUCCEEDED; child lifecycle +
  UNKNOWN reconciliation; child-complete-before-register F3 via the Suspension
  facts_complete path.
- **J03/J08 `CheckpointRepository` + `UploadLeaseRepository`**: manifest
  STAGING->COMMITTED only through publish_tx gated on a READY upload lease
  (expired/GC_CLAIMED/ABORTED cannot publish); publish supersedes the previous
  COMMITTED revision (no resurrection); bad digest / aborted upload invalidates;
  revision + fencing CAS reject a stale uploader; lease + manifest commit in ONE
  UoW; GC_CLAIMED lease never revives. (The file-level WorkspaceCommitter /
  cas_publish_checkpoint already exist in execution/files.py for the spike proof.)

### 3. Tests (in-memory, NO database, NO agent execution)
`tests/repositories/` — 68 tests:
- `test_statemachine.py` (10): membership legality, terminal, forbidden no-send
  / no-backward edges, both tables loaded, duplicate-entity fail-closed.
- `test_task_submit.py` (10): J01 idempotency, fixed pins, forged version/principal
  rejection, atomic task+run commit/rollback, cross-tenant read isolation, admit.
- `test_run_queue.py` (8): J02 claim/fencing, duplicate delivery, stale worker,
  expired-lease takeover fences old worker, suspend/resume, no backward, UNKNOWN.
- `test_approval_f3.py` (11): J04 lifecycle/terminal/invalidation + F3
  approve-before-suspend, duplicate wakeup/dequeue no-op, either-side restart.
- `test_toolaction_reconcile.py` (10): J05 idempotency, no send right, claim,
  result/duplicate no-op, lost->UNKNOWN->reconcile, rollback no partial, claim
  reconciliation.
- `test_batch_child.py` (10): J10 no false pairing/unknown action/stale fencing/
  drain+resume/partial; J11 unique slot no respawn/no skip/lifecycle/F3.
- `test_checkpoint_records.py` (9): J03/J08 lease lifecycle, lease-gated publish,
  aborted/GC lease rejected, supersede, stale fencing/revision, invalidation,
  GC never revives, publish rollback no partial.

## Deferred (recorded, not silently dropped) — full M4 needs user infra
- Real PostgreSQL persistence + multi-repository atomicity (real tx, not the
  in-memory UoW double); Alembic wiring; real cluster roles + RLS proof.
- Real 2-worker tenant-fair queue (SKIP LOCKED), real lease expiry under load.
- J03/J08 per-boundary kill/restart, orphan-object GC, cross-store recovery;
  J12 EnvironmentManager/SandboxSupervisor real process supervision (M4-B).
- Agent execution E2E, approval unwind/reentry, batch/child Run recovery,
  business apply/reconcile/compensate (J09/F4) — M4-B after M3-A/T10a gateway.
- B06 final freeze before ANY install.

## Validation
- Platform: `PYTHONPATH=src:packages/platform/src .venv/bin/python -m pytest -q
  packages/platform/tests -o asyncio_mode=auto` → **467 passed, 8 skipped**
  (399 partial-M2 baseline + 68 new M4-A tests).
- Main UT: Core untouched (`src/dashscope_agenticx/**` not modified) — no
  regression; full UT re-run at the end of all milestones.
- black 23.3.0 + add-trailing-comma + flake8 6.1.0 clean on all new source/test
  files; pylint v3.0.2 clean on new source. (Platform-test pylint W0621/W0212
  match the existing committed platform-test convention; the repo git hook is
  the Aliyun AK-scan hook, and the user runs the full pre-commit gate once after
  all milestones.)

## Files
New: `contracts/statemachine.py`,
`repositories/{__init__,base,tasks,actions,approvals,batches,checkpoints}.py`,
`tests/repositories/{conftest,test_statemachine,test_task_submit,test_run_queue,
test_approval_f3,test_toolaction_reconcile,test_batch_child,
test_checkpoint_records}.py`, this card.
NOT modified: Core (`src/dashscope_agenticx/**`), any `pyproject.toml` /
`package.json`, contracts schemas/manifest (M4-A reuses the frozen M0-B/M0-D
state tables; no new record schemas were required for the transition layer).
No dependency installed.