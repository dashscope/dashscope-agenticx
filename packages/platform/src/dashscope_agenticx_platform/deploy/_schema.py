# -*- coding: utf-8 -*-
"""Local frozen-contract validator helper for M9 deploy (no infra).

Reuses the shared referencing registry from ``assets._schema`` (it already
loads EVERY signed-out schema and ``$ref`` target) and builds Draft 2020-12
validators for any batch, so M9 validates DeliveryManifest (M0-B) and
RecoveryManifest/Reservation (M0-D) against the SAME frozen contracts the
other milestones signed out. The committed M6 helper is never edited.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..assets._schema import _registry

_CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts"


@lru_cache(maxsize=32)
def deploy_validator(contract_id: str, batch: str) -> Any:
    """Draft 2020-12 validator for a frozen contract in ``batch``, refs
    resolved through the shared registry."""
    from jsonschema import Draft202012Validator

    path = _CONTRACTS_DIR / "schemas" / batch / f"{contract_id}.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    return Draft202012Validator(schema, registry=_registry())


def deploy_schema_errors(
    contract_id: str,
    instance: dict,
    batch: str,
) -> list[str]:
    """Human-readable schema violations (empty when the instance is valid)."""
    return [
        e.message
        for e in deploy_validator(contract_id, batch).iter_errors(instance)
    ]
