# -*- coding: utf-8 -*-
"""Sign-out record integrity: every non-PLANNED contract has a record whose
content digest matches the actual schema file, with required metadata."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"


@pytest.fixture(scope="module")
def signouts():
    return json.loads(
        (CONTRACTS_DIR / "signouts.json").read_text(encoding="utf-8"),
    )


@pytest.fixture(scope="module")
def manifest():
    return json.loads(
        (CONTRACTS_DIR / "manifest.json").read_text(encoding="utf-8"),
    )


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def test_every_active_contract_has_signout(signouts, manifest):
    recorded = {s["contract_id"] for s in signouts["signouts"]}
    active = {
        e["id"] for e in manifest["contracts"] if e["status"] != "PLANNED"
    }
    assert active <= recorded


def test_signout_digests_match_files(signouts, manifest):
    by_id = {s["contract_id"]: s for s in signouts["signouts"]}
    for entry in manifest["contracts"]:
        if entry["status"] == "PLANNED":
            continue
        record = by_id[entry["id"]]
        assert record["digest"] == _sha256(
            CONTRACTS_DIR / entry["schema"],
        ), entry["id"]
        if "instance" in record:
            assert record["instance_digest"] == _sha256(
                CONTRACTS_DIR / record["instance"],
            )
        if "instance_m0d" in record:
            assert record["instance_m0d_digest"] == _sha256(
                CONTRACTS_DIR / record["instance_m0d"],
            )
        if "instance_m0e" in record:
            assert record["instance_m0e_digest"] == _sha256(
                CONTRACTS_DIR / record["instance_m0e"],
            )


def test_signout_metadata_complete(signouts):
    for record in signouts["signouts"]:
        assert record["schema_version"] >= 1
        assert record["owner"] and record["reviewer"]
        assert record["status"] in {"DRAFT", "FROZEN", "VERIFIED"}
        assert isinstance(record["deps"], list) and record["deps"]
        assert isinstance(record["known_limitations"], list)


def test_common_dependency_digest_current(signouts):
    common = signouts["common_dependencies"][0]
    assert common["digest"] == _sha256(
        CONTRACTS_DIR / "schemas" / "common" / "core.schema.json",
    )


def test_status_consistent_with_manifest(signouts, manifest):
    by_id = {s["contract_id"]: s for s in signouts["signouts"]}
    for entry in manifest["contracts"]:
        if entry["status"] == "PLANNED":
            continue
        assert by_id[entry["id"]]["status"] == entry["status"], entry["id"]
