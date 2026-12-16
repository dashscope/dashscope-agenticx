# -*- coding: utf-8 -*-
"""Frozen-contract validator loader for M6 asset governance (no infra).

Loads the signed-out M0-E JSON Schemas (and every ``$ref`` target) into a
single referencing Registry, mirroring ``tests/contracts/test_schemas.py``.
M6 validates ExpertDefinition/SkillDefinition/SkillBinding/VerificationResult
against the SAME frozen contracts M0-E signed out; it never re-declares them.
No database driver is imported and no dependency is added.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts"


@lru_cache(maxsize=1)
def _registry() -> Any:
    from referencing import Registry, Resource

    resources = []
    for path in sorted(_CONTRACTS_DIR.rglob("*.schema.json")):
        schema = json.loads(path.read_text(encoding="utf-8"))
        resources.append((schema["$id"], Resource.from_contents(schema)))
    return Registry().with_resources(resources)


@lru_cache(maxsize=32)
def m0e_validator(contract_id: str) -> Any:
    """Draft 2020-12 validator for a frozen M0-E contract, refs resolved."""
    from jsonschema import Draft202012Validator

    path = _CONTRACTS_DIR / "schemas" / "M0-E" / f"{contract_id}.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    return Draft202012Validator(schema, registry=_registry())


def schema_errors(contract_id: str, instance: dict) -> list[str]:
    """Human-readable schema violations (empty when the instance is valid)."""
    return [
        e.message for e in m0e_validator(contract_id).iter_errors(instance)
    ]


@lru_cache(maxsize=64)
def contract_validator(contract_id: str, batch: str = "M0-E") -> Any:
    """Validator for ANY frozen batch (M0-B/M0-D/M0-E/common), refs resolved.

    Additive generic loader: the same single referencing Registry resolves
    every ``$ref``, so a caller never re-declares a frozen schema.
    """
    from jsonschema import Draft202012Validator

    path = _CONTRACTS_DIR / "schemas" / batch / f"{contract_id}.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    return Draft202012Validator(schema, registry=_registry())


def contract_errors(
    contract_id: str,
    instance: dict,
    batch: str = "M0-E",
) -> list[str]:
    """Schema violations for any frozen batch (empty when valid)."""
    return [
        e.message
        for e in contract_validator(contract_id, batch).iter_errors(instance)
    ]
