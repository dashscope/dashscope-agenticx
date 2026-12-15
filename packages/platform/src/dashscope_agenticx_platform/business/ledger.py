# -*- coding: utf-8 -*-
"""T09 OperationLedger + conditional compensation (M3-A, infra-independent).

The business state change and the OperationLedger commit in the SAME business
transaction (a separate domain from the platform tx — never claimed atomic
across). Same operation_id + same payload is idempotent (no duplicate effect);
same operation_id + different payload is rejected (idempotency_conflict). A
compensation is a NEW operation_id linked to the original, re-validating
after_versions/current state so it never overwrites a later legitimate change
(compensation_conflict). A returned exception is never automatic business
success; a lost response is UNKNOWN and enters reconciliation, never an
auto-replay.

In-memory business-DB double; real remote business DB / shared-UoW protocol is
deferred to infra provisioning.
"""

from __future__ import annotations

from typing import Callable

from ..contracts.errors import ContractError


class IdempotencyConflict(ContractError):
    code = "idempotency_conflict"


class VersionConflict(ContractError):
    code = "version_conflict"


class CompensationConflict(ContractError):
    code = "compensation_conflict"


class IrreversibleSideEffect(ContractError):
    code = "irreversible_side_effect"


class OperationUnknown(ContractError):
    code = "operation_unknown"


class OperationLedger:
    """Idempotent business operation ledger (same-tx state + receipt)."""

    def __init__(self) -> None:
        self._records: dict[tuple, dict] = {}

    def get(self, domain: str, operation_id: str) -> dict | None:
        return self._records.get((domain, operation_id))

    def apply(
        self,
        *,
        domain: str,
        operation_id: str,
        payload_digest: str,
        effect: Callable[[], dict],
        original_operation_id: str | None = None,
    ) -> dict:
        key = (domain, operation_id)
        existing = self._records.get(key)
        if existing is not None:
            if existing["payload_digest"] != payload_digest:
                raise IdempotencyConflict(
                    f"operation {operation_id}: same key, different payload",
                )
            return existing
        receipt = effect()
        record = {
            "operation_id": operation_id,
            "domain": domain,
            "payload_digest": payload_digest,
            "state": "COMMITTED",
            "receipt": receipt,
            "original_operation_id": original_operation_id,
        }
        self._records[key] = record
        return record

    def compensate(
        self,
        *,
        domain: str,
        new_operation_id: str,
        original_operation_id: str,
        payload_digest: str,
        after_versions: dict,
        current_versions: dict,
        effect: Callable[[], dict],
        reversible: bool = True,
    ) -> dict:
        if not reversible:
            raise IrreversibleSideEffect("operation is not compensable")
        original = self.get(domain, original_operation_id)
        if original is None:
            raise OperationUnknown("original operation not found")
        if current_versions != after_versions:
            raise CompensationConflict(
                "current state changed; compensation must not overwrite it",
            )
        return self.apply(
            domain=domain,
            operation_id=new_operation_id,
            payload_digest=payload_digest,
            effect=effect,
            original_operation_id=original_operation_id,
        )
