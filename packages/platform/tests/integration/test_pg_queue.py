# -*- coding: utf-8 -*-
"""Real-PostgreSQL authoritative queue proof (gate J02).

Proves on the REAL database that ``claim_next_run()`` (FOR UPDATE SKIP LOCKED +
fencing-token bump) lets >=2 concurrent workers drain a queue without ever
claiming the same run, that a claim is confined to the acting scope by RLS, and
that the fencing token advances on claim. Skips without
``AGENTICX_TEST_PG_DSN``.
"""

from __future__ import annotations

import asyncio

from dashscope_agenticx_platform.repositories.pg_queue import PgRunQueue

from pg_records import run_record, scope


async def _drain(queue, sc, worker_id):
    claimed = []
    while True:
        row = await queue.claim_next(sc)
        if row is None:
            break
        claimed.append((worker_id, row))
    return claimed


async def test_skip_locked_no_double_claim(pg_pool, deployment_id):
    dep = deployment_id
    sc = scope(dep, "t-a", "ws-a1")
    queue = PgRunQueue(pg_pool)
    n = 24
    for i in range(n):
        await queue.enqueue(
            sc,
            run_record(dep, "t-a", "ws-a1", f"run-{i:03d}"),
        )

    workers = 4
    results = await asyncio.gather(
        *(_drain(queue, sc, w) for w in range(workers)),
    )
    claimed = [row for batch in results for _, row in batch]
    run_ids = [r["run_id"] for r in claimed]

    assert len(run_ids) == n
    assert len(set(run_ids)) == n  # never claimed twice
    assert all(r["state"] == "CLAIMED" for r in claimed)
    assert all(r["fencing_token"] == 1 for r in claimed)
    # Every worker participated (fair drain, no single-worker monopoly).
    assert len({w for batch in results for w, _ in batch}) >= 2
    assert await queue.claim_next(sc) is None
    remaining = await queue.list_runs(sc)
    assert all(r["state"] == "CLAIMED" for r in remaining)


async def test_claim_confined_to_scope(pg_pool, deployment_id):
    dep = deployment_id
    queue = PgRunQueue(pg_pool)
    sc_a = scope(dep, "t-a", "ws-a1")
    sc_b = scope(dep, "t-b", "ws-b1")
    for i in range(3):
        await queue.enqueue(sc_a, run_record(dep, "t-a", "ws-a1", f"a-{i}"))
        await queue.enqueue(sc_b, run_record(dep, "t-b", "ws-b1", f"b-{i}"))

    claimed_a = []
    while True:
        row = await queue.claim_next(sc_a)
        if row is None:
            break
        claimed_a.append(row)
    assert {r["run_id"] for r in claimed_a} == {"a-0", "a-1", "a-2"}
    assert all(r["tenant_id"] == "t-a" for r in claimed_a)

    # Tenant B's queue is untouched by tenant A's worker.
    remaining_b = await queue.list_runs(sc_b)
    assert {r["run_id"] for r in remaining_b} == {"b-0", "b-1", "b-2"}
    assert all(r["state"] == "QUEUED" for r in remaining_b)


async def test_fencing_token_advances_on_claim(pg_pool, deployment_id):
    dep = deployment_id
    sc = scope(dep, "t-a", "ws-a1")
    queue = PgRunQueue(pg_pool)
    enqueued = await queue.enqueue(
        sc,
        run_record(dep, "t-a", "ws-a1", "run-x"),
    )
    assert enqueued["fencing_token"] == 0
    assert enqueued["state"] == "QUEUED"

    claimed = await queue.claim_next(sc)
    assert claimed is not None
    assert claimed["run_id"] == "run-x"
    assert claimed["fencing_token"] == 1
    assert claimed["state"] == "CLAIMED"
    # Nothing left to claim; a stale worker cannot re-claim a CLAIMED run.
    assert await queue.claim_next(sc) is None
