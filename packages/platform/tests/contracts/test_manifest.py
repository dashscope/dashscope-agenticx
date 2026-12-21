# -*- coding: utf-8 -*-
"""Registry integrity tests for packages/platform/contracts/manifest.json.

M0-A deliverable: the contract registry is versioned and machine-checked.
Later batches flip entries to DRAFT/FROZEN/VERIFIED and must attach real
schema/fixture artifacts; this test enforces referential integrity.
"""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import json
from pathlib import Path

import pytest

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"
MANIFEST_PATH = CONTRACTS_DIR / "manifest.json"

STATUSES = {"PLANNED", "DRAFT", "FROZEN", "VERIFIED"}
BATCHES = {"M0-B", "M0-D", "M0-E", "M2", "M5-A"}


@pytest.fixture(scope="module")
def manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def test_manifest_version(manifest):
    assert manifest["registry_version"] == 1


def test_entries_well_formed(manifest):
    for entry in manifest["contracts"]:
        assert entry["id"] and isinstance(entry["id"], str)
        assert entry["batch"] in BATCHES, entry["id"]
        assert entry["status"] in STATUSES, entry["id"]
        assert isinstance(entry["consumers"], list) and entry["consumers"]


def test_ids_unique(manifest):
    ids = [e["id"] for e in manifest["contracts"]]
    assert len(ids) == len(set(ids))


def test_non_planned_entries_have_existing_artifacts(manifest):
    for entry in manifest["contracts"]:
        if entry["status"] == "PLANNED":
            continue
        for key in ("schema", "fixtures"):
            ref = entry[key]
            assert ref, f"{entry['id']} status {entry['status']} missing {key}"
            assert (
                CONTRACTS_DIR / ref
            ).exists(), f"{entry['id']} {key} path does not exist: {ref}"


def test_core_batch_covers_plan_minimum(manifest):
    """Plan §4.0 minimum core contracts must all be registered."""
    ids = {e["id"] for e in manifest["contracts"]}
    required = {
        "TaskKind",
        "ToolAction",
        "RunCheckpointManifest",
        "ExecutionDataPolicy",
        "ConnectionAuthProfile",
        "Reservation",
        "LearningTrigger",
        "ToolBatchRecord",
        "ChildExecutionRef",
        "SuspensionRecord",
        "ResumeTicket",
        "EnvironmentLease",
        "GatewayInvocationGrant",
        "T09BusinessOperationAPI",
        "ExpertExecutionRef",
        "ActionLineageRef",
        "CheckpointUploadLease",
        "DispatchClaim",
        "NoSendProof",
        "AuthorizationFreshnessProfile",
        "RecoveryManifest",
        "BackendExecutionProfile",
        "HostIntegrationContract",
        "DeliveryManifest",
        "DomainOperationPort",
        "ReuseSupportProfile",
        "PolicyBundle",
        "SecurityDecision",
        "DataEnvelope",
        "ModelBinding",
        "EgressBinding",
        "ProducerManifest",
        "InspectorBinding",
        "AnalysisRecord",
    }
    assert required <= ids
