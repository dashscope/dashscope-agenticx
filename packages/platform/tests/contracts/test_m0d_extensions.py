# -*- coding: utf-8 -*-
"""M0-D domain extensions: state machines + concrete backend interface catalog.

Validated against the single-authority M0-B TaskRunStateMachine /
CoreBackendInterfaces schemas (contract_id consts are batch-independent).
Cross-module composition: domain entity states must match their M0-D contract
enums; no second source of truth for the same type.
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


def _validator(contract_id):
    schema = json.loads(
        (
            CONTRACTS_DIR / "schemas" / "M0-B" / f"{contract_id}.schema.json"
        ).read_text(
            encoding="utf-8",
        ),
    )
    return Draft202012Validator(schema, registry=_registry())


@pytest.fixture(scope="module")
def sm():
    return json.loads(
        (CONTRACTS_DIR / "state_machines" / "M0-D.json").read_text(
            encoding="utf-8",
        ),
    )


@pytest.fixture(scope="module")
def catalog():
    return json.loads(
        (CONTRACTS_DIR / "interfaces" / "M0-D" / "core.json").read_text(
            encoding="utf-8",
        ),
    )


def test_m0d_state_machine_validates(sm):
    assert not list(_validator("TaskRunStateMachine").iter_errors(sm))
    assert sm["batch"] == "M0-D"


def test_m0d_required_entities(sm):
    for entity in (
        "Approval",
        "Reservation",
        "BusinessOperation",
        "SecurityEventCase",
        "RecoveryAuthority",
    ):
        assert entity in sm["entities"], entity
        assert sm["entities"][entity]["transitions"]


def test_m0d_transition_rows_complete(sm):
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


def test_m0d_states_match_contract_enums(sm):
    pairs = {
        "Reservation": "Reservation",
        "SecurityEventCase": "SecurityEventCase",
        "RecoveryAuthority": "RecoveryManifest",
    }
    for entity, contract_id in pairs.items():
        schema = json.loads(
            (
                CONTRACTS_DIR
                / "schemas"
                / "M0-D"
                / f"{contract_id}.schema.json"
            ).read_text(encoding="utf-8"),
        )
        enum = set(schema["properties"]["state"]["enum"])
        assert set(sm["entities"][entity]["states"]) == enum, entity


def test_m0d_no_auto_replay_and_f3(sm):
    bo = sm["entities"]["BusinessOperation"]
    assert any(
        f["from"] == "UNKNOWN" and "auto-replay" in f["reason"]
        for f in bo["forbidden"]
    )
    assert any("F3" in m["rule"] for m in sm["cross_layer_map"])
    assert len(sm["failure_windows"]) >= 6


def test_m0d_catalog_validates(catalog):
    assert not list(_validator("CoreBackendInterfaces").iter_errors(catalog))


def test_m0d_catalog_required_interfaces(catalog):
    names = {i["name"] for i in catalog["interfaces"]}
    for required in (
        "PlatformToolGateway",
        "ModelGateway",
        "DataBoundaryGuard",
        "EgressGuard",
        "BudgetAuthority",
        "ConnectionAuthAdapter",
        "ReconciliationService",
        "RecoveryAuthority",
    ):
        assert required in names, required


def test_m0d_catalog_tx_ownership_declared(catalog):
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


def test_m0d_claim_is_own_tx_and_send_after_commit(catalog):
    gateway = next(
        i for i in catalog["interfaces"] if i["name"] == "PlatformToolGateway"
    )
    claim = next(
        m for m in gateway["methods"] if m["name"] == "claim_dispatch"
    )
    assert claim["tx_ownership"] == "own_tx"
    assert "after commit" in claim["local_platform_diff"]
    model = next(
        i for i in catalog["interfaces"] if i["name"] == "ModelGateway"
    )
    invoke = model["methods"][0]
    assert invoke["tx_ownership"] == "outside_tx_side_effect"
