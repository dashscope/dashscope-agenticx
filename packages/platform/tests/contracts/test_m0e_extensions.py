# -*- coding: utf-8 -*-
"""M0-E domain extensions: learning/candidate/verification state machines +
generator/Oracle/retriever/inspector interface catalog.

Validated against the single-authority M0-B TaskRunStateMachine /
CoreBackendInterfaces schemas. Candidate states must match the M0-E Candidate
contract enum; no second source of truth for the same type.
"""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"


def _registry() -> Registry:
    return Registry().with_resources(
        [
            (s["$id"], Resource.from_contents(s))
            for s in (
                json.loads(p.read_text(encoding="utf-8"))
                for p in CONTRACTS_DIR.rglob("*.schema.json")
            )
        ],
    )


def _validator(batch, contract_id):
    schema = json.loads(
        (
            CONTRACTS_DIR / "schemas" / batch / f"{contract_id}.schema.json"
        ).read_text(
            encoding="utf-8",
        ),
    )
    return Draft202012Validator(schema, registry=_registry())


@pytest.fixture(scope="module")
def sm():
    return json.loads(
        (CONTRACTS_DIR / "state_machines" / "M0-E.json").read_text(
            encoding="utf-8",
        ),
    )


@pytest.fixture(scope="module")
def catalog():
    return json.loads(
        (CONTRACTS_DIR / "interfaces" / "M0-E" / "core.json").read_text(
            encoding="utf-8",
        ),
    )


def test_m0e_state_machine_validates(sm):
    assert not list(_validator("M0-B", "TaskRunStateMachine").iter_errors(sm))
    assert sm["batch"] == "M0-E"


def test_m0e_required_entities(sm):
    for entity in ("LearningJob", "Candidate", "Verification"):
        assert entity in sm["entities"], entity
        assert sm["entities"][entity]["transitions"]


def test_m0e_transition_rows_complete(sm):
    required = {
        "from",
        "to",
        "trigger",
        "actor",
        "preconditions",
        "cas",
        "tx_writes",
        "side_effects",
        "recovery",
    }
    for name, entity in sm["entities"].items():
        states = set(entity["states"])
        for row in entity["transitions"]:
            assert required <= set(row), (name, row)
            assert row["from"] in states and row["to"] in states, (name, row)
        for terminal in (
            s for s, meta in entity["states"].items() if meta.get("terminal")
        ):
            assert not any(
                r["from"] == terminal for r in entity["transitions"]
            ), terminal


def test_m0e_candidate_states_match_contract_enum(sm):
    schema = json.loads(
        (
            CONTRACTS_DIR / "schemas" / "M0-E" / "Candidate.schema.json"
        ).read_text(encoding="utf-8"),
    )
    enum = set(schema["properties"]["state"]["enum"])
    assert set(sm["entities"]["Candidate"]["states"]) == enum


def test_m0e_no_auto_replay_and_no_auto_publish(sm):
    lj = sm["entities"]["LearningJob"]
    assert any(
        f["from"] == "UNKNOWN" and "auto-replay" in f["reason"]
        for f in lj["forbidden"]
    )
    cand = sm["entities"]["Candidate"]
    assert any(
        f["from"] == "DRAFT" and f["to"] == "PUBLISHED"
        for f in cand["forbidden"]
    )
    assert any("TaskKind" in m["rule"] for m in sm["cross_layer_map"])
    assert len(sm["failure_windows"]) >= 5


def test_m0e_catalog_validates(catalog):
    assert not list(
        _validator("M0-B", "CoreBackendInterfaces").iter_errors(catalog),
    )


def test_m0e_catalog_required_interfaces(catalog):
    names = {i["name"] for i in catalog["interfaces"]}
    for required in (
        "LearningGenerator",
        "VerificationOracle",
        "HoldoutEvaluator",
        "MemoryRetriever",
        "InspectorAnalyzer",
    ):
        assert required in names, required


def test_m0e_catalog_tx_ownership_declared(catalog):
    for interface in catalog["interfaces"]:
        for method in interface["methods"]:
            assert method["tx_ownership"] in {
                "caller_tx",
                "own_tx",
                "read_snapshot",
                "outside_tx_side_effect",
            }
            assert method["local_platform_diff"]
            assert method["capability_reject"]


def test_m0e_inspector_is_not_authority(catalog):
    inspector = next(
        i for i in catalog["interfaces"] if i["name"] == "InspectorAnalyzer"
    )
    propose = next(
        m for m in inspector["methods"] if m["name"] == "propose_action"
    )
    assert "never directly" in propose["capability_reject"]
    assert propose["tx_ownership"] == "own_tx"
    analyze = next(
        m for m in inspector["methods"] if m["name"] == "analyze_case"
    )
    assert "security_analysis" in analyze["local_platform_diff"]
    gen = next(
        i for i in catalog["interfaces"] if i["name"] == "LearningGenerator"
    )
    generate = next(
        m for m in gen["methods"] if m["name"] == "generate_candidate"
    )
    assert generate["tx_ownership"] == "outside_tx_side_effect"
