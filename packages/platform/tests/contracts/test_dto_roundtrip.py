# -*- coding: utf-8 -*-
"""DTO <-> schema round-trip: no hand-written drift between Python and the
single-authority JSON Schemas (plan §4.0)."""

# pylint: disable=unused-variable
from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from dashscope_agenticx_platform.contracts.dto import RunContext, ToolAction

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"


def _validator(contract_id):
    schema = json.loads(
        (
            CONTRACTS_DIR / "schemas" / "M0-B" / f"{contract_id}.schema.json"
        ).read_text(
            encoding="utf-8",
        ),
    )
    registry = Registry().with_resources(
        [
            (s["$id"], Resource.from_contents(s))
            for s in (
                json.loads(p.read_text(encoding="utf-8"))
                for p in CONTRACTS_DIR.rglob("*.schema.json")
            )
        ],
    )
    return schema, Draft202012Validator(schema, registry=registry)


def test_toolaction_field_set_matches_schema():
    schema, _ = _validator("ToolAction")
    assert {f.name for f in fields(ToolAction)} == set(schema["properties"])


def test_toolaction_roundtrip_all_valid_fixtures():
    schema, validator = _validator("ToolAction")
    base = CONTRACTS_DIR / "fixtures" / "M0-B" / "ToolAction" / "valid"
    for path in sorted(base.glob("*.json")):
        original = json.loads(path.read_text(encoding="utf-8"))
        dto = ToolAction.from_dict(original)
        restored = dto.to_dict()
        assert restored == original, path.name
        assert not list(validator.iter_errors(restored)), path.name


def test_toolaction_rejects_unknown_fields():
    with pytest.raises(ValueError):
        ToolAction.from_dict({"token": "smuggled"})


def test_runcontext_field_set_matches_schema():
    schema, _ = _validator("RunContext")
    assert {f.name for f in fields(RunContext)} == set(schema["properties"])


def test_runcontext_roundtrip_all_valid_fixtures():
    schema, validator = _validator("RunContext")
    base = CONTRACTS_DIR / "fixtures" / "M0-B" / "RunContext" / "valid"
    for path in sorted(base.glob("*.json")):
        original = json.loads(path.read_text(encoding="utf-8"))
        restored = RunContext.from_dict(original).to_dict()
        assert restored == original, path.name
        assert not list(validator.iter_errors(restored)), path.name


def test_runcontext_is_immutable():
    base = CONTRACTS_DIR / "fixtures" / "M0-B" / "RunContext" / "valid"
    original = json.loads(
        next(iter(sorted(base.glob("*.json")))).read_text(encoding="utf-8"),
    )
    ctx = RunContext.from_dict(original)
    with pytest.raises(AttributeError):
        ctx.tenant_id = "other-tenant"
