# -*- coding: utf-8 -*-
"""State machine integrity for contracts/state_machines/M0-B.json.

Checks structural rules, transition-table completeness per plan §4.0.1
(trigger/actor/preconditions/cas/tx_writes/side_effects/recovery on every row),
cross-layer mapping invariants, and legal/illegal transition fixtures.
"""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import json
from pathlib import Path

import pytest

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"
SM_PATH = CONTRACTS_DIR / "state_machines" / "M0-B.json"

REQUIRED_ENTITIES = {
    "Task",
    "Run",
    "ToolAction",
    "ToolBatchRecord",
    "SuspensionRecord",
    "EnvironmentLease",
    "RunCheckpointManifest",
    "CheckpointUploadLease",
    "DispatchClaim",
    "ChildExecutionRef",
}
TRANSITION_KEYS = {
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


@pytest.fixture(scope="module")
def sm():
    return json.loads(SM_PATH.read_text(encoding="utf-8"))


def test_required_entities(sm):
    assert REQUIRED_ENTITIES <= set(sm["entities"])


def test_real_document_matches_contract_schema(sm):
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    schema_path = (
        CONTRACTS_DIR / "schemas" / "M0-B" / "TaskRunStateMachine.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    common = json.loads(
        (CONTRACTS_DIR / "schemas" / "common" / "core.schema.json").read_text(
            encoding="utf-8",
        ),
    )
    registry = Registry().with_resources(
        [
            (schema["$id"], Resource.from_contents(schema)),
            (common["$id"], Resource.from_contents(common)),
        ],
    )
    validator = Draft202012Validator(schema, registry=registry)
    errors = list(validator.iter_errors(sm))
    assert not errors, errors[0].message if errors else ""


def test_states_and_transitions_well_formed(sm):
    for name, entity in sm["entities"].items():
        states = entity["states"]
        assert states, name
        assert any(
            s.get("terminal") for s in states.values()
        ), f"{name} has no terminal state"
        for tr in entity["transitions"]:
            assert TRANSITION_KEYS <= set(tr), (name, tr.get("trigger"))
            assert tr["from"] in states, (name, tr["from"])
            assert tr["to"] in states, (name, tr["to"])
            assert tr["actor"], (name, tr["trigger"])
            assert isinstance(tr["tx_writes"], list)
        for forbidden in entity.get("forbidden", []):
            assert forbidden["reason"]
            if forbidden["from"] != "*":
                assert forbidden["from"] in states


def test_terminal_states_have_no_outgoing(sm):
    for name, entity in sm["entities"].items():
        terminal = {
            s for s, meta in entity["states"].items() if meta.get("terminal")
        }
        for tr in entity["transitions"]:
            assert (
                tr["from"] not in terminal
            ), f"{name}: outgoing transition from terminal {tr['from']}"


def test_run_states_match_plan_minimum(sm):
    required = {
        "QUEUED",
        "RUNNING",
        "WAITING_APPROVAL",
        "WAITING_EXTERNAL",
        "VERIFYING",
        "SUCCEEDED",
        "FAILED",
        "CANCELLED",
        "NEEDS_RECONCILIATION",
    }
    assert required <= set(sm["entities"]["Run"]["states"])


def test_action_states_match_plan_minimum(sm):
    required = {
        "PROPOSED",
        "WAITING_APPROVAL",
        "PREPARED",
        "DISPATCHED",
        "SUCCEEDED",
        "FAILED",
        "DENIED",
        "CANCELLED",
        "UNKNOWN",
    }
    assert required <= set(sm["entities"]["ToolAction"]["states"])


def test_cross_layer_map_invariants(sm):
    mappings = {(m["from"], m["to"]) for m in sm["cross_layer_map"]}
    assert (
        "SuspensionRecord.reason=WAIT_CHILDREN",
        "Run.WAITING_EXTERNAL",
    ) in mappings
    assert (
        "SuspensionRecord.reason=WAIT_APPROVAL",
        "Run.WAITING_APPROVAL",
    ) in mappings
    rules = " ".join(m["rule"] for m in sm["cross_layer_map"])
    assert "output_blocked" in rules
    assert "UNVERIFIED" in rules


def test_f3_wakeup_merge_present(sm):
    sus = sm["entities"]["SuspensionRecord"]["transitions"]
    triggers = {t["trigger"] for t in sus}
    assert "facts_already_complete_at_registration" in triggers
    assert "completion_side_wakeup" in triggers
    states = sm["entities"]["SuspensionRecord"]["states"]
    assert "WAKE_PENDING" in states


def test_no_send_right_before_claim(sm):
    forbidden = sm["entities"]["ToolAction"]["forbidden"]
    assert any(
        f["from"] == "PREPARED" and f["to"] == "SUCCEEDED" for f in forbidden
    )
    assert any(
        f["from"] == "UNKNOWN" and f["to"] == "DISPATCHED" for f in forbidden
    )


def test_failure_windows_cover_spec_matrix(sm):
    windows = sm["failure_windows"]
    assert len(windows) >= 12
    for w in windows:
        assert w["durable_facts"] and w["recoverer"] and w["verify_nodes"]


def _transition_legal(sm, entity, frm, trigger, to):
    return any(
        t["from"] == frm and t["trigger"] == trigger and t["to"] == to
        for t in sm["entities"][entity]["transitions"]
    )


@pytest.mark.parametrize(
    "fixture_kind,expected",
    [("valid", True), ("invalid", False)],
)
def test_transition_fixtures(sm, fixture_kind, expected):
    base = CONTRACTS_DIR / "fixtures" / "M0-B" / "state_machine" / fixture_kind
    files = sorted(base.glob("*.json"))
    assert files, f"no {fixture_kind} transition fixtures"
    for path in files:
        case = json.loads(path.read_text(encoding="utf-8"))
        actual = _transition_legal(
            sm,
            case["entity"],
            case["from"],
            case["trigger"],
            case["to"],
        )
        assert (
            actual == expected
        ), f"{path.name}: legal={actual}, expected={expected}"
