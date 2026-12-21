# -*- coding: utf-8 -*-
"""J12 reference environment lifecycle: allocate/run/suspend/rebuild/release,
GC, generation binding, root cancellation, supervisor reconciliation (M4-B)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import (
    CapabilityDenied,
    ControlUnsupported,
    IllegalTransition,
)
from dashscope_agenticx_platform.environment import (
    ActiveOperations,
    BackendUnavailable,
    DigestMismatch,
    EnvironmentNotFound,
    GcBlocked,
    GcClaimed,
    GenerationChanged,
    LeaseExpired,
)

NOW = "2026-12-16T00:00:00Z"
EXPIRES = "2026-12-16T01:00:00Z"
PAST_EXPIRY = "2026-12-16T02:00:00Z"
SWEEP_NOW = "2026-12-16T01:30:00Z"


async def test_allocate_active_with_persistent_workspace(allocated, backend):
    lease = await allocated()
    assert lease["state"] == "ACTIVE"
    assert lease["generation"] == 0
    out = backend.run_fixed_program(
        "env-1",
        program_ref="prog-1",
        inputs={"x": 42},
    )
    assert out == {"echo": 42, "n": 0}
    again = backend.run_fixed_program(
        "env-1",
        program_ref="prog-1",
        inputs={"x": 7},
    )
    assert again["n"] == 1


async def test_allocate_dedup_per_root_run_generation(
    env_manager,
    allocated,
    tx,
    scope,
):
    first = await allocated()
    async with tx() as uow:
        again = env_manager.allocate(
            uow,
            environment_id="env-2",
            root_task_id="task-1",
            run_id="run-1",
            expires_at=EXPIRES,
            scope=scope,
        )
    assert again["environment_id"] == first["environment_id"]


async def test_cross_scope_allocation_denied(env_manager, tx, scope):
    other = {**scope, "workspace_id": "ws-2"}
    with pytest.raises(CapabilityDenied):
        async with tx() as uow:
            env_manager.allocate(
                uow,
                environment_id="env-1",
                root_task_id="task-1",
                run_id="run-1",
                expires_at=EXPIRES,
                scope=other,
            )


async def test_unavailable_backend_fails_closed(
    env_manager,
    backend,
    tx,
    scope,
):
    backend.set_available(False)
    with pytest.raises(BackendUnavailable):
        async with tx() as uow:
            env_manager.allocate(
                uow,
                environment_id="env-1",
                root_task_id="task-1",
                run_id="run-1",
                expires_at=EXPIRES,
                scope=scope,
            )


async def test_undeclared_program_denied(backend, allocated):
    await allocated()
    with pytest.raises(CapabilityDenied):
        backend.run_fixed_program("env-1", program_ref="prog-evil", inputs={})


async def test_denied_capability_control_unsupported(backend):
    with pytest.raises(ControlUnsupported):
        backend.check_capability("arbitrary_continuation")
    with pytest.raises(ControlUnsupported):
        backend.check_capability("dynamic_inner_approval")
    with pytest.raises(ControlUnsupported):
        backend.check_capability("production_network_isolation")


async def test_inspect_missing_environment(backend):
    with pytest.raises(EnvironmentNotFound):
        backend.inspect("env-missing")


async def test_reattach_generation_checked(env_manager, allocated, tx):
    await allocated()
    async with tx() as uow:
        env_manager.suspend(uow, "env-1", expected_revision=1)
    async with tx() as uow:
        env_manager.snapshot_rebuild(uow, "env-1", expected_revision=2)
    with pytest.raises(GenerationChanged):
        async with tx() as uow:
            env_manager.reattach(
                uow,
                "env-1",
                run_id="run-2",
                fencing_token=9,
                expected_generation=0,
            )
    async with tx() as uow:
        lease = env_manager.reattach(
            uow,
            "env-1",
            run_id="run-2",
            fencing_token=9,
            expected_generation=1,
        )
    assert lease["run_id"] == "run-2"
    assert lease["attached_fencing_token"] == 9


async def test_suspend_records_checkpoint_ref(env_manager, allocated, tx):
    await allocated()
    async with tx() as uow:
        lease = env_manager.suspend(
            uow,
            "env-1",
            expected_revision=1,
            checkpoint_ref="obj://ck/1",
        )
    assert lease["state"] == "SUSPENDED"
    assert lease["checkpoint_refs"] == ["obj://ck/1"]


async def test_snapshot_rebuild_bumps_generation_revokes_and_preserves_state(
    env_manager,
    backend,
    allocated,
    authority,
    scope,
    tx,
):
    await allocated()
    backend.run_fixed_program("env-1", program_ref="prog-1", inputs={"x": 1})
    backend.run_fixed_program("env-1", program_ref="prog-1", inputs={"x": 2})
    async with tx() as uow:
        env_manager.suspend(uow, "env-1", expected_revision=1)
    async with tx() as uow:
        res = env_manager.snapshot_rebuild(uow, "env-1", expected_revision=2)
    assert res["lease"]["state"] == "ACTIVE"
    assert res["lease"]["generation"] == 1
    assert authority.current_epoch(scope) == 1
    out = backend.run_fixed_program(
        "env-1",
        program_ref="prog-1",
        inputs={"x": 3},
    )
    assert out["n"] == 2


async def test_snapshot_rebuild_requires_suspended(env_manager, allocated, tx):
    await allocated()
    with pytest.raises(ActiveOperations):
        async with tx() as uow:
            env_manager.snapshot_rebuild(uow, "env-1", expected_revision=1)


async def test_release_blocked_by_active_operations(
    env_manager,
    backend,
    allocated,
    tx,
):
    await allocated()
    async with tx() as uow:
        backend.leases.add_active_operation(uow, "env-1", "op-1")
    with pytest.raises(ActiveOperations):
        async with tx() as uow:
            env_manager.release(uow, "env-1", expected_revision=2)


async def test_release_then_gc_blocked_not_expired(env_manager, allocated, tx):
    await allocated()
    async with tx() as uow:
        released = env_manager.release(uow, "env-1", expected_revision=1)
    assert released["state"] == "RELEASED"
    with pytest.raises(GcBlocked):
        async with tx() as uow:
            env_manager.gc(uow, "env-1", expected_revision=3, now=NOW)


async def test_gc_claims_expired_released(env_manager, allocated, tx):
    await allocated()
    async with tx() as uow:
        env_manager.release(uow, "env-1", expected_revision=1)
    async with tx() as uow:
        claimed = env_manager.gc(
            uow,
            "env-1",
            expected_revision=3,
            now=PAST_EXPIRY,
        )
    assert claimed["state"] == "GC_CLAIMED"


async def test_late_restore_never_revives_gc_claimed(
    env_manager,
    backend,
    allocated,
    tx,
):
    await allocated()
    snapshot = backend.snapshot("env-1")
    async with tx() as uow:
        env_manager.release(uow, "env-1", expected_revision=1)
    async with tx() as uow:
        env_manager.gc(uow, "env-1", expected_revision=3, now=PAST_EXPIRY)
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            backend.restore(
                uow,
                "env-1",
                workspace_manifest_ref=snapshot,
                expected_generation=0,
                expected_revision=4,
            )


async def test_snapshot_released_and_gc_claimed_rejected(
    env_manager,
    backend,
    allocated,
    tx,
):
    await allocated()
    async with tx() as uow:
        env_manager.release(uow, "env-1", expected_revision=1)
    with pytest.raises(LeaseExpired):
        backend.snapshot("env-1")
    async with tx() as uow:
        env_manager.gc(uow, "env-1", expected_revision=3, now=PAST_EXPIRY)
    with pytest.raises(GcClaimed):
        backend.snapshot("env-1")


async def test_restore_missing_object_digest_mismatch(
    env_manager,
    backend,
    allocated,
    tx,
):
    await allocated()
    async with tx() as uow:
        env_manager.suspend(uow, "env-1", expected_revision=1)
    with pytest.raises(DigestMismatch):
        async with tx() as uow:
            backend.restore(
                uow,
                "env-1",
                workspace_manifest_ref={
                    "digest": "sha256:missing",
                    "ref": "x",
                },
                expected_generation=0,
                expected_revision=2,
            )


async def test_root_cancel_bumps_epoch_revokes_and_blocks_new_actions(
    env_manager,
    backend,
    allocated,
    authority,
    scope,
    tx,
):
    await allocated()
    async with tx() as uow:
        cancelled = env_manager.cancel_root(uow, "env-1", expected_revision=1)
    assert cancelled["cancellation_epoch"] == 1
    assert authority.current_epoch(scope) == 1
    with pytest.raises(ControlUnsupported):
        backend.run_fixed_program(
            "env-1",
            program_ref="prog-1",
            inputs={"x": 1},
        )


async def test_supervisor_mark_lost_failed_and_revokes(
    supervisor,
    allocated,
    authority,
    scope,
    tx,
):
    await allocated()
    async with tx() as uow:
        failed = supervisor.mark_lost(uow, "env-1", expected_revision=1)
    assert failed["state"] == "FAILED"
    assert authority.current_epoch(scope) == 1


async def test_supervisor_sweep_claims_expired_blocks_refs_skips_unexpired(
    env_manager,
    backend,
    supervisor,
    tx,
    scope,
):
    async def _alloc(env_id, run_id, expires):
        async with tx() as uow:
            env_manager.allocate(
                uow,
                environment_id=env_id,
                root_task_id="task-1",
                run_id=run_id,
                expires_at=expires,
                scope=scope,
            )

    await _alloc("env-a", "run-a", EXPIRES)
    await _alloc("env-b", "run-b", PAST_EXPIRY)
    await _alloc("env-c", "run-c", EXPIRES)
    for env_id in ("env-a", "env-b", "env-c"):
        async with tx() as uow:
            env_manager.release(uow, env_id, expected_revision=1)
    async with tx() as uow:
        backend.leases.add_checkpoint_ref(uow, "env-c", "obj://ck/orphan")
    async with tx() as uow:
        result = supervisor.sweep(uow, now=SWEEP_NOW)
    assert result["claimed"] == ["env-a"]
    assert result["blocked"] == ["env-c"]
