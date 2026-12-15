# M0-C Implementation Card — Real-Loop Spikes (B04)

Batch: M0-C · Status: spikes green, no Runtime source modified · Date: 2026-12-15
Authority: `packages/platform/contracts/` (M0-B, DRAFT). Plan §4.3 / §8.1.

## What was proven

Minimal runnable host adapter over the **real** `Executor` / `ToolCoordinator` /
`Agent.run_events` loop, via subclassing only (platform package). All records
written by the spikes validate against the single-authority M0-B schemas at
commit time (`execution/store.py:validate_record`).

| Spike | File | Window exercised |
|---|---|---|
| Approval unwind + reentry | `tests/spikes/test_approval_unwind.py` (5) | gateway-before-AUTO; suspend unwinds run_events; worker release; resume without model re-generation; unapproved/revoked resume rejected; ALLOW fast path |
| Parallel batch barrier | `tests/spikes/test_parallel_barrier.py` (4) | parallel_readonly ordered pairing; mixed→serial; pending-approval partial resume reuses completed sibling; sender-side suspend inside gather not rendered as tool text |
| Child-Run recovery + F3 | `tests/spikes/test_child_recovery.py` (6) | unique slot no re-spawn on parent restart; UNKNOWN never auto re-spawn; child-complete-before-register (WAKE_PENDING); register-before-complete; Outbox duplicate delivery idempotent; either-side restart |
| File/content commit & recovery | `tests/spikes/test_file_commit.py` (10) | stage→commit atomic; crash-between-stage-and-commit discard; workspace CAS; tamper-reject restore; committed survives rebuild; checkpoint publish CAS (fencing/generation/previous_revision/READY lease) |
| Full process rebuild | `tests/spikes/test_process_rebuild.py` (1) | host A discarded; host B rebuilt from journal file only; resume completes; checkpoint cursor chains across rebuild |

Validation: `PYTHONPATH="$(pwd)/src:$(pwd)/packages/platform/src" .venv/bin/python -m pytest -q packages/platform/tests -p no:cacheprovider --confcutdir="$(pwd)" --rootdir="$(pwd)" -o asyncio_mode=auto`
→ **166 passed, 7 skipped** (140 M0-B contracts + 26 M0-C spikes).

## Function-level seam mapping (Runtime 1.0.2 baseline f3d4719)

- `executor.py:480` permission call inside `try` / `:481-492 except BaseException: raise`
  → control exception raised in `_async_check_permission` propagates intact.
- `executor.py:568-608 _async_check_permission`, AUTO/auto_approve fast path `:590-594`
  → `PlatformExecutor` override runs gateway admission/re-verification BEFORE this.
- `executor.py:517-534` body / `:535 except Exception` → body swallows generic
  exceptions; admission must precede the body, never raise inside `func`.
- `engine.py:276 ToolCoordinator`, parallel `:289-331` (`asyncio.gather` `:290`,
  `return_exceptions=True`, `:303 Exception→"Error:"` text), serial `:333-372`,
  `_close_pending_tool_calls` `:350/:365` → `PlatformToolCoordinator` override.
- `agent.py:267 tool_coordinator`, `:1584` assistant msg append, `:1588`
  `coordinator.execute`, `:1631 _execute_tool`, `:1759 execute_detailed`.
- `agent.py:1013 run_events`, `:1088-1103 except BaseException: raise` → suspend
  reaches the host. `agent.py:1127 _run_text_stream`, `:1178-1215` failure-message
  append + `save_session` + raise (see R3).
- `agent.py:266 model_invoker` → scripted provider seam for deterministic spikes.

## Invasive files & compatibility risks (M1 obligations; NOT touched in M0-C)

- **R1 (fixed in M0-B stub):** `RunSuspendRequest` was `@dataclass(frozen=True)`.
  `contextlib.ExitStack.__exit__` assigns `exc.__traceback__` during unwind →
  `FrozenInstanceError` masked the suspend. Changed to non-frozen dataclass
  (`contracts/errors.py`); refs-only invariant unchanged. Contract tests re-green.
- **R2:** real parallel gather renders ANY exception as `"Error:"` tool text and
  appends tool messages → would swallow `RunSuspendRequest` and fake a complete
  pairing. M0-C avoids it (pre-admission forces serial for approval batches +
  defensive extraction in the subclass). **M1:** make `engine.py` coordinator
  control-exception-aware (invasive: `engine.py:289-331`).
- **R3:** `_run_text_stream` appends a `[Turn failed…]` assistant message and
  saves the session on suspend → live `agent.messages` is polluted. Resume MUST
  rebuild from checkpoint + batch records, never trust live messages.
  **M1:** suppress the failure-message append for control suspends (invasive:
  `agent.py:1178-1215`).
- **R4:** serial coordinator closes unanswered tool_calls as `Cancelled`
  (`_close_pending_tool_calls`, `agent.py:1993`). Platform suspend must NOT reuse
  that path — pending-approval slots stay unanswered, never fake terminal results.
- **R5:** no Agent-level mid-batch resume seam; `run_events` always calls the
  model first. M0-C resumes the batch via `coordinator.resume_batch` (zero model
  calls) then continues with a legitimate replan turn (synthetic continuation
  input). Model-call counting proves the suspended batch is never re-generated.
  **M1:** add a proper post-tool resume seam (invasive: `agent.py:1588` region).
- **R6:** journal/gateway/workspace are file-backed test doubles standing in for
  M2 DB transactions, the real ToolGateway and the environment backend. Same-tx
  semantics are modeled by one atomic journal rewrite; real multi-repository
  atomicity is M2/M4-A/M5-A evidence (UnitOfWorkParticipation known_limitation).

## Four host paths

- **Platform worker** — exercised end-to-end (`SpikeControlHost` unwind/release/rebuild/resume).
- **SDK embedded** — exercised: real `Agent` driven directly with the platform executor/coordinator.
- **CLI / Web Lite** — share the same `Agent.run_events` loop and seams above; no
  separate spike window in M0-C. Their host-specific admission UI and metering
  land in M1/M5-A; the loop-level unwind/reentry proven here is common to all four.

## Exit gate (§8.1)

Minimal runnable host adapter ✅ · process-rebuild tests ✅ · invasive-file &
compat-risk list ✅. FROZEN sign-out still gated on delivery-decision.md (F1);
M0-C spikes run against DRAFT contracts and do not change that gate.