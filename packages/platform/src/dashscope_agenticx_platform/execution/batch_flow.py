# -*- coding: utf-8 -*-
"""J10 parallel-batch admission / result ledger / checkpoint barrier (M4-B).

Siblings in-flight never falsely pair: a result is identity-paired to its own
action slot and completion is blocked until every ordered action is terminal.
A policy change drains the batch to WAITING_APPROVAL and the original batch
resumes to OPEN; an interrupted batch keeps PARTIAL results. The model
checkpoint is published only at the batch barrier, never mid-flight.
"""

from __future__ import annotations

from ..repositories.batches import BatchRepository


class BatchBarrier:
    """Ordered batch barrier over the ToolBatchRecord ledger authority."""

    def __init__(self, batches: BatchRepository) -> None:
        self._batches = batches

    def open(
        self,
        uow,
        *,
        batch_id: str,
        run_id: str,
        ordered_action_ids,
        dispatch_mode: str = "parallel_readonly",
    ) -> dict:
        return self._batches.open(
            uow,
            batch_id=batch_id,
            run_id=run_id,
            ordered_action_ids=tuple(ordered_action_ids),
            dispatch_mode=dispatch_mode,
        )

    def record_result(
        self,
        uow,
        batch_id: str,
        *,
        action_id: str,
        result_ref: str,
        fencing_token: int = 0,
    ) -> dict:
        return self._batches.record_result(
            uow,
            batch_id,
            action_id=action_id,
            result_ref=result_ref,
            fencing_token=fencing_token,
        )

    def try_complete(
        self,
        uow,
        batch_id: str,
        *,
        fencing_token: int = 0,
    ) -> dict:
        return self._batches.try_complete(
            uow,
            batch_id,
            fencing_token=fencing_token,
        )

    def drain(self, uow, batch_id: str, *, fencing_token: int = 0) -> dict:
        return self._batches.drain(uow, batch_id, fencing_token=fencing_token)

    def drain_complete(
        self,
        uow,
        batch_id: str,
        *,
        fencing_token: int = 0,
    ) -> dict:
        return self._batches.drain_complete(
            uow,
            batch_id,
            fencing_token=fencing_token,
        )

    def interrupt_partial(
        self,
        uow,
        batch_id: str,
        *,
        fencing_token: int = 0,
    ) -> dict:
        return self._batches.interrupt_partial(
            uow,
            batch_id,
            fencing_token=fencing_token,
        )

    def resume(self, uow, batch_id: str, *, fencing_token: int = 0) -> dict:
        return self._batches.resume(uow, batch_id, fencing_token=fencing_token)
