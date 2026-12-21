# -*- coding: utf-8 -*-
"""Generic contract schema/fixture validation.

Every non-PLANNED manifest entry must have a draft 2020-12 schema whose valid
fixtures pass and invalid fixtures are rejected. Enum coverage: every value of
every top-level enum property must appear in at least one valid fixture.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"
MANIFEST_PATH = CONTRACTS_DIR / "manifest.json"


def _entries():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return [e for e in manifest["contracts"] if e["status"] != "PLANNED"]


def _registry() -> Registry:
    resources = []
    for path in sorted(CONTRACTS_DIR.rglob("*.schema.json")):
        schema = json.loads(path.read_text(encoding="utf-8"))
        resources.append((schema["$id"], Resource.from_contents(schema)))
    return Registry().with_resources(resources)


def _load_schema(entry):
    path = CONTRACTS_DIR / entry["schema"]
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return schema


def _fixture_files(entry, kind):
    base = CONTRACTS_DIR / entry["fixtures"] / kind
    return sorted(base.glob("*.json")) if base.is_dir() else []


@pytest.mark.parametrize("entry", _entries(), ids=lambda e: e["id"])
def test_schema_is_valid_draft202012(entry):
    schema = _load_schema(entry)
    assert schema["$id"] == (
        f"urn:agenticx:contract:{entry['batch']}:{entry['id']}:"
        f"{schema['properties']['schema_version']['const']}"
    )
    assert schema["properties"]["contract_id"]["const"] == entry["id"]


@pytest.mark.parametrize("entry", _entries(), ids=lambda e: e["id"])
def test_valid_fixtures_pass(entry):
    schema = _load_schema(entry)
    validator = Draft202012Validator(schema, registry=_registry())
    files = _fixture_files(entry, "valid")
    assert files, f"{entry['id']} has no valid fixtures"
    for path in files:
        instance = json.loads(path.read_text(encoding="utf-8"))
        errors = list(validator.iter_errors(instance))
        assert not errors, f"{path.name}: {errors[0].message}"


@pytest.mark.parametrize("entry", _entries(), ids=lambda e: e["id"])
def test_invalid_fixtures_rejected(entry):
    schema = _load_schema(entry)
    validator = Draft202012Validator(schema, registry=_registry())
    files = _fixture_files(entry, "invalid")
    assert files, f"{entry['id']} has no invalid fixtures"
    for path in files:
        instance = json.loads(path.read_text(encoding="utf-8"))
        assert list(
            validator.iter_errors(instance),
        ), f"{path.name} should have been rejected"


@pytest.mark.parametrize("entry", _entries(), ids=lambda e: e["id"])
def test_enum_coverage(entry):
    schema = _load_schema(entry)
    enums = {
        name: prop["enum"]
        for name, prop in schema.get("properties", {}).items()
        if isinstance(prop, dict) and "enum" in prop
    }
    if not enums:
        pytest.skip("no top-level enums")
    seen = {name: set() for name in enums}
    for path in _fixture_files(entry, "valid"):
        instance = json.loads(path.read_text(encoding="utf-8"))
        for name in enums:
            if name in instance:
                seen[name].add(instance[name])
    for name, values in enums.items():
        missing = set(values) - seen[name]
        assert (
            not missing
        ), f"{entry['id']}.{name} enum values never exercised: {missing}"


@pytest.mark.parametrize("entry", _entries(), ids=lambda e: e["id"])
def test_no_plaintext_secret_properties(entry):
    schema = _load_schema(entry)
    forbidden = {
        "token",
        "secret",
        "password",
        "api_key",
        "access_token",
        "refresh_token",
    }
    props = set(schema.get("properties", {}))
    assert not (
        props & forbidden
    ), f"{entry['id']} exposes secret-bearing properties"


def test_schema_refs_resolve():
    registry = _registry()
    for path in sorted(CONTRACTS_DIR.rglob("*.schema.json")):
        schema = json.loads(path.read_text(encoding="utf-8"))
        validator = Draft202012Validator(schema, registry=registry)
        validator.check_schema(schema)
