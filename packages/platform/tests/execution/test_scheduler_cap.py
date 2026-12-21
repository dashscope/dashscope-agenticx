# -*- coding: utf-8 -*-
"""A4: admin-tunable admission cap — setter validation and unchanged
default admission behavior (enforcement stays in admit_and_claim)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import ContractError

NOW = "2026-12-17T00:00:00Z"


async def _submit(tasks, tx, *, task_id, run_id, key, seed_ref, principal):
    async with tx() as uow:
        tasks.submit(
            uow,
            task_id=task_id,
            run_id=run_id,
            idempotency_key=key,
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )


def _claim(scheduler, uow, *, task_id, run_id):
    return scheduler.admit_and_claim(
        uow,
        task_id=task_id,
        run_id=run_id,
        worker_id="w-1",
        now=NOW,
        lease_seconds=60,
        expected_task_revision=0,
        expected_run_revision=0,
    )


def test_default_cap_is_two(scheduler):
    assert scheduler.max_concurrent == 2


@pytest.mark.parametrize("value", [0, -1, 9, 100])
def test_setter_rejects_out_of_range(scheduler, value):
    with pytest.raises(ContractError):
        scheduler.set_max_concurrent(value)
    assert scheduler.max_concurrent == 2


@pytest.mark.parametrize("value", [1, 4, 8])
def test_setter_accepts_valid_range(scheduler, value):
    scheduler.set_max_concurrent(value)
    assert scheduler.max_concurrent == value


@pytest.mark.parametrize("value", ["2", 1.5, None])
def test_setter_rejects_non_int(scheduler, value):
    with pytest.raises(ContractError):
        scheduler.set_max_concurrent(value)
    assert scheduler.max_concurrent == 2


async def test_cap_enforced_at_admission(
    tasks,
    scheduler,
    tx,
    seed_ref,
    principal,
):
    await _submit(
        tasks,
        tx,
        task_id="task-1",
        run_id="run-1",
        key="key-1",
        seed_ref=seed_ref,
        principal=principal,
    )
    await _submit(
        tasks,
        tx,
        task_id="task-2",
        run_id="run-2",
        key="key-2",
        seed_ref=seed_ref,
        principal=principal,
    )
    scheduler.set_max_concurrent(1)
    async with tx() as uow:
        _claim(scheduler, uow, task_id="task-1", run_id="run-1")
    with pytest.raises(ContractError):
        async with tx() as uow:
            _claim(scheduler, uow, task_id="task-2", run_id="run-2")
    assert tasks.get_task("task-2")["state"] == "CREATED"


async def test_raising_cap_admits_waiting_run(
    tasks,
    scheduler,
    tx,
    seed_ref,
    principal,
):
    await _submit(
        tasks,
        tx,
        task_id="task-1",
        run_id="run-1",
        key="key-1",
        seed_ref=seed_ref,
        principal=principal,
    )
    await _submit(
        tasks,
        tx,
        task_id="task-2",
        run_id="run-2",
        key="key-2",
        seed_ref=seed_ref,
        principal=principal,
    )
    scheduler.set_max_concurrent(1)
    async with tx() as uow:
        _claim(scheduler, uow, task_id="task-1", run_id="run-1")
    scheduler.set_max_concurrent(2)
    async with tx() as uow:
        res = _claim(scheduler, uow, task_id="task-2", run_id="run-2")
    assert res["run"]["state"] == "RUNNING"
