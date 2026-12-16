# -*- coding: utf-8 -*-
"""J03/J08 checkpoint records: lease-gated publish, supersede, bad-digest/abort
invalidation, stale fencing/revision CAS, atomic lease+manifest commit."""

# pylint: disable=unused-variable
from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import (
    FencingConflict,
    IllegalTransition,
)
from dashscope_agenticx_platform.repositories import (
    CheckpointRepository,
    UploadLeaseRepository,
)

EXPIRES = "2026-12-15T01:00:00Z"


async def _staged(
    store,
    scope,
    tx,
    *,
    manifest_id="m1",
    lease_id="l1",
    revision=1,
    previous_revision=None,
    ready=True,
):
    leases = UploadLeaseRepository(store, scope)
    checkpoints = CheckpointRepository(store, scope)
    async with tx() as uow:
        leases.acquire(
            uow,
            lease_id=lease_id,
            run_id="run-1",
            object_key="obj://ck1",
            owner="w1",
            expires_at=EXPIRES,
            content_digest="sha256:aa",
        )
    if ready:
        async with tx() as uow:
            leases.verify(uow, lease_id)
    async with tx() as uow:
        checkpoints.stage(
            uow,
            manifest_id=manifest_id,
            task_id="task-1",
            run_id="run-1",
            revision=revision,
            previous_revision=previous_revision,
            fencing_token=0,
            content_digest="sha256:aa",
            upload_lease_ref=lease_id,
        )
    return checkpoints, leases


async def test_lease_lifecycle(store, scope, tx):
    leases = UploadLeaseRepository(store, scope)
    async with tx() as uow:
        leases.acquire(
            uow,
            lease_id="l1",
            run_id="run-1",
            object_key="obj://ck1",
            owner="w1",
            expires_at=EXPIRES,
            content_digest="sha256:aa",
        )
    assert leases.get_lease("l1")["state"] == "UPLOADING"
    async with tx() as uow:
        leases.verify(uow, "l1")
    assert leases.get_lease("l1")["state"] == "READY"
    async with tx() as uow:
        leases.publish(uow, "l1")
    assert leases.get_lease("l1")["state"] == "PUBLISHED"


async def test_publish_gated_on_ready_lease(store, scope, tx):
    checkpoints, leases = await _staged(store, scope, tx)
    async with tx() as uow:
        published = checkpoints.publish(
            uow,
            "m1",
            lease_repo=leases,
            expected_revision=1,
            fencing_token=0,
        )
    assert published["state"] == "COMMITTED"
    assert leases.get_lease("l1")["state"] == "PUBLISHED"  # same tx


async def test_publish_with_aborted_lease_rejected(store, scope, tx):
    checkpoints, leases = await _staged(store, scope, tx)
    async with tx() as uow:
        leases.abort(uow, "l1")
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            checkpoints.publish(
                uow,
                "m1",
                lease_repo=leases,
                expected_revision=1,
                fencing_token=0,
            )
    assert checkpoints.get_manifest("m1")["state"] == "STAGING"


async def test_publish_with_gc_claimed_lease_rejected(store, scope, tx):
    checkpoints, leases = await _staged(store, scope, tx)
    async with tx() as uow:
        leases.gc_claim(uow, "l1")  # READY -> GC_CLAIMED
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            checkpoints.publish(
                uow,
                "m1",
                lease_repo=leases,
                expected_revision=1,
                fencing_token=0,
            )


async def test_publish_supersedes_previous_revision(store, scope, tx):
    checkpoints, leases = await _staged(
        store,
        scope,
        tx,
        manifest_id="m1",
        lease_id="l1",
        revision=1,
    )
    async with tx() as uow:
        checkpoints.publish(
            uow,
            "m1",
            lease_repo=leases,
            expected_revision=1,
            fencing_token=0,
        )
    checkpoints2, leases2 = await _staged(
        store,
        scope,
        tx,
        manifest_id="m2",
        lease_id="l2",
        revision=2,
        previous_revision=1,
    )
    async with tx() as uow:
        checkpoints2.publish(
            uow,
            "m2",
            lease_repo=leases2,
            expected_revision=2,
            fencing_token=0,
            previous_manifest_id="m1",
        )
    assert checkpoints.get_manifest("m1")["state"] == "SUPERSEDED"
    assert checkpoints.get_manifest("m2")["state"] == "COMMITTED"
    # SUPERSEDED never resurrects.
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            checkpoints.publish(
                uow,
                "m1",
                lease_repo=leases,
                expected_revision=1,
                fencing_token=0,
            )


async def test_stale_fencing_publish_rejected(store, scope, tx):
    checkpoints, leases = await _staged(store, scope, tx)
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            checkpoints.publish(
                uow,
                "m1",
                lease_repo=leases,
                expected_revision=1,
                fencing_token=99,
            )


async def test_stale_revision_publish_rejected(store, scope, tx):
    checkpoints, leases = await _staged(store, scope, tx)
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            checkpoints.publish(
                uow,
                "m1",
                lease_repo=leases,
                expected_revision=0,
                fencing_token=0,
            )


async def test_invalidate_staging_and_bad_digest(store, scope, tx):
    checkpoints, leases = await _staged(store, scope, tx)
    async with tx() as uow:
        checkpoints.invalidate(uow, "m1")  # upload_aborted|corrupt
    assert checkpoints.get_manifest("m1")["state"] == "INVALID"

    checkpoints2, leases2 = await _staged(
        store,
        scope,
        tx,
        manifest_id="m2",
        lease_id="l2",
    )
    async with tx() as uow:
        checkpoints2.publish(
            uow,
            "m2",
            lease_repo=leases2,
            expected_revision=1,
            fencing_token=0,
        )
    async with tx() as uow:
        checkpoints2.invalidate(uow, "m2", digest_mismatch=True)
    assert checkpoints2.get_manifest("m2")["state"] == "INVALID"


async def test_gc_claimed_lease_never_revives(store, scope, tx):
    leases = UploadLeaseRepository(store, scope)
    async with tx() as uow:
        leases.acquire(
            uow,
            lease_id="l1",
            run_id="run-1",
            object_key="obj://ck1",
            owner="w1",
            expires_at=EXPIRES,
            content_digest="sha256:aa",
        )
    async with tx() as uow:
        leases.abort(uow, "l1")
    async with tx() as uow:
        leases.gc_claim(uow, "l1")  # ABORTED -> GC_CLAIMED
    assert leases.get_lease("l1")["state"] == "GC_CLAIMED"
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            leases.verify(uow, "l1")  # GC_CLAIMED -> READY forbidden


async def test_publish_rollback_no_partial(store, scope, tx):
    checkpoints, leases = await _staged(store, scope, tx)
    uow = tx().uow
    await uow.begin(scope)
    checkpoints.publish(
        uow,
        "m1",
        lease_repo=leases,
        expected_revision=1,
        fencing_token=0,
    )
    await uow.rollback()
    await uow.close()
    assert checkpoints.get_manifest("m1")["state"] == "STAGING"
    assert leases.get_lease("l1")["state"] == "READY"
