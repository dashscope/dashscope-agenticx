# -*- coding: utf-8 -*-
"""S05/L01 LearningJob lifecycle: independent LOW queue, budget, dedup,
UNKNOWN reconcile, forbidden transitions, revision CAS, timeout cancel."""

# pylint: disable=redefined-outer-name,protected-access
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.contracts.errors import (
    FencingConflict,
    IllegalTransition,
)
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.identity.stores import ScopeViolation
from dashscope_agenticx_platform.learning import (
    LearningJobRegistry,
    LearningRejected,
)


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


async def _spawn(job_registry, scope, trigger, dedup_keys, **kwargs):
    params = {"job_id": "job-1", "budget_reserved": True}
    params.update(kwargs)
    return await _tx(
        scope,
        lambda u: job_registry.spawn(u, trigger, dedup_keys, **params),
    )


async def _running(job_registry, scope, trigger, dedup_keys):
    await _spawn(job_registry, scope, trigger, dedup_keys)
    await _tx(scope, lambda u: job_registry.start(u, "job-1"))


async def test_spawn_pending_low_queue(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    job = await _spawn(job_registry, scope, make_trigger(), keys)
    assert job["state"] == "PENDING"
    assert job["priority"] == "LOW"
    assert job["queue"] == "learning-low"
    assert job["revision"] == 0


async def test_spawn_requires_admission(job_registry, scope, make_trigger):
    trigger = make_trigger(is_child_run=True)
    with pytest.raises(LearningRejected) as exc:
        await _spawn(job_registry, scope, trigger, {})
    assert exc.value.reason == "source_not_admitted"


async def test_spawn_requires_budget(job_registry, scope, make_trigger):
    with pytest.raises(LearningRejected) as exc:
        await _spawn(
            job_registry,
            scope,
            make_trigger(),
            {},
            budget_reserved=False,
        )
    assert exc.value.reason == "budget_not_reserved"


async def test_spawn_cooldown_blocks(job_registry, scope, make_trigger):
    with pytest.raises(LearningRejected) as exc:
        await _spawn(
            job_registry,
            scope,
            make_trigger(),
            {},
            cooldown_elapsed=False,
        )
    assert exc.value.reason == "cooldown_not_elapsed"


async def test_spawn_max_jobs_cap(job_registry, scope, make_trigger):
    with pytest.raises(LearningRejected) as exc:
        await _spawn(
            job_registry,
            scope,
            make_trigger(max_jobs=1),
            {},
            active_jobs=1,
        )
    assert exc.value.reason == "max_jobs_exceeded"


async def test_dedup_redelivery_no_second_job(
    job_registry,
    scope,
    make_trigger,
):
    keys: dict[str, str] = {}
    trigger = make_trigger()
    first = await _spawn(job_registry, scope, trigger, keys)
    again = await _spawn(
        job_registry,
        scope,
        make_trigger(),
        keys,
        job_id="job-2",
    )
    assert again["job_id"] == first["job_id"]
    assert job_registry.get("job-2") is None
    assert len(keys) == 1


async def test_start_to_running(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _spawn(job_registry, scope, make_trigger(), keys)
    job = await _tx(scope, lambda u: job_registry.start(u, "job-1"))
    assert job["state"] == "RUNNING"
    assert job["revision"] == 1


async def test_complete_writes_candidate_ref(
    job_registry,
    scope,
    make_trigger,
):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    job = await _tx(
        scope,
        lambda u: job_registry.complete(u, "job-1", candidate_ref="cand-1@1"),
    )
    assert job["state"] == "COMPLETED"
    assert job["candidate_ref"] == "cand-1@1"
    assert job["usage_metered"] is True


async def test_complete_requires_candidate_ref(
    job_registry,
    scope,
    make_trigger,
):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    with pytest.raises(LearningRejected):
        await _tx(
            scope,
            lambda u: job_registry.complete(u, "job-1", candidate_ref=""),
        )


async def test_complete_requires_evidence(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    with pytest.raises(LearningRejected):
        await _tx(
            scope,
            lambda u: job_registry.complete(
                u,
                "job-1",
                candidate_ref="c",
                evidence_sufficient=False,
            ),
        )


async def test_reject_insufficient_evidence(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    job = await _tx(
        scope,
        lambda u: job_registry.reject(u, "job-1", "INSUFFICIENT_EVIDENCE"),
    )
    assert job["state"] == "REJECTED"
    assert job["reason"] == "INSUFFICIENT_EVIDENCE"


async def test_reject_requires_reason(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    with pytest.raises(LearningRejected):
        await _tx(scope, lambda u: job_registry.reject(u, "job-1", ""))


async def test_fail_definite_error(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    job = await _tx(scope, lambda u: job_registry.fail(u, "job-1"))
    assert job["state"] == "FAILED"


async def test_fail_not_definite_rejected(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    with pytest.raises(LearningRejected):
        await _tx(
            scope,
            lambda u: job_registry.fail(
                u,
                "job-1",
                before_send_or_definite_error=False,
            ),
        )


async def test_unknown_post_send(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    job = await _tx(scope, lambda u: job_registry.mark_unknown(u, "job-1"))
    assert job["state"] == "UNKNOWN"


async def test_unknown_requires_post_send(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    with pytest.raises(LearningRejected):
        await _tx(
            scope,
            lambda u: job_registry.mark_unknown(u, "job-1", post_send=False),
        )


async def test_reconcile_authoritative_receipt(
    job_registry,
    scope,
    make_trigger,
):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    await _tx(scope, lambda u: job_registry.mark_unknown(u, "job-1"))
    job = await _tx(
        scope,
        lambda u: job_registry.reconcile(
            u,
            "job-1",
            authoritative_receipt="receipt://cand-9",
        ),
    )
    assert job["state"] == "COMPLETED"
    assert job["usage_metered"] is True


async def test_reconcile_no_receipt_rejected(
    job_registry,
    scope,
    make_trigger,
):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    await _tx(scope, lambda u: job_registry.mark_unknown(u, "job-1"))
    with pytest.raises(LearningRejected) as exc:
        await _tx(
            scope,
            lambda u: job_registry.reconcile(
                u,
                "job-1",
                authoritative_receipt=None,
            ),
        )
    assert exc.value.reason == "no_authoritative_receipt"


async def test_unknown_to_running_forbidden(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    await _tx(scope, lambda u: job_registry.mark_unknown(u, "job-1"))
    with pytest.raises(IllegalTransition):
        await _tx(scope, lambda u: job_registry.start(u, "job-1"))


async def test_completed_to_running_forbidden(
    job_registry,
    scope,
    make_trigger,
):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    await _tx(
        scope,
        lambda u: job_registry.complete(u, "job-1", candidate_ref="c"),
    )
    with pytest.raises(IllegalTransition):
        await _tx(scope, lambda u: job_registry.start(u, "job-1"))


async def test_cancel_releases_reservation(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _spawn(job_registry, scope, make_trigger(), keys)
    job = await _tx(scope, lambda u: job_registry.cancel(u, "job-1"))
    assert job["state"] == "CANCELLED"
    assert job["reservation_released"] is True


async def test_cancel_requires_before_send(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _running(job_registry, scope, make_trigger(), keys)
    with pytest.raises(LearningRejected):
        await _tx(
            scope,
            lambda u: job_registry.cancel(u, "job-1", before_send=False),
        )


async def test_timeout_cancels_metered(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _spawn(job_registry, scope, make_trigger(), keys)
    job = await _tx(
        scope,
        lambda u: job_registry.cancel_on_timeout(
            u,
            "job-1",
            elapsed_ms=70000,
            time_limit_ms=60000,
        ),
    )
    assert job["state"] == "CANCELLED"
    assert job["usage_metered"] is True


async def test_timeout_not_elapsed_rejected(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _spawn(job_registry, scope, make_trigger(), keys)
    with pytest.raises(LearningRejected):
        await _tx(
            scope,
            lambda u: job_registry.cancel_on_timeout(
                u,
                "job-1",
                elapsed_ms=10,
                time_limit_ms=60000,
            ),
        )


async def test_revision_cas_conflict(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _spawn(job_registry, scope, make_trigger(), keys)
    with pytest.raises(FencingConflict):
        await _tx(
            scope,
            lambda u: job_registry.start(u, "job-1", expected_revision=5),
        )


async def test_revision_cas_match(job_registry, scope, make_trigger):
    keys: dict[str, str] = {}
    await _spawn(job_registry, scope, make_trigger(), keys)
    job = await _tx(
        scope,
        lambda u: job_registry.start(u, "job-1", expected_revision=0),
    )
    assert job["revision"] == 1


async def test_uow_rollback_discards_spawn(job_registry, scope, make_trigger):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    job_registry.spawn(
        uow,
        make_trigger(),
        {},
        job_id="job-1",
        budget_reserved=True,
    )
    await uow.rollback()
    assert job_registry.get("job-1") is None


async def test_cross_scope_isolation(store, scope, make_trigger):
    other = {**scope, "tenant_id": "t-2", "workspace_id": "ws-2"}
    reg_a = LearningJobRegistry(store, scope)
    foreign = make_trigger(scope=other)
    with pytest.raises(ScopeViolation):
        await _spawn(reg_a, scope, foreign, {})
