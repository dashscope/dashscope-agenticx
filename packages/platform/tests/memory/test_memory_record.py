# -*- coding: utf-8 -*-
"""P01 MemoryRecord validation: pointer-only, verified provenance, trusted
origins, policy-not-memory kinds and the frozen schema cross-field rules."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.assets._schema import schema_errors
from dashscope_agenticx_platform.memory import (
    source_admitted,
    validate_memory_policy,
    validate_memory_record,
)


def test_record_factory_is_schema_valid(make_record):
    assert schema_errors("MemoryRecord", make_record()) == []


def test_policy_factory_is_schema_valid(make_policy):
    assert schema_errors("MemoryPolicy", make_policy()) == []
    assert validate_memory_policy(make_policy()).valid


def test_valid_record_passes(make_record):
    validation = validate_memory_record(make_record())
    assert validation.valid
    assert validation.status == "VALID"
    assert validation.reason is None


@pytest.mark.parametrize(
    "source_type",
    ["business_result", "user_correction", "manual"],
)
def test_verified_only_from_trusted_provenance(make_record, source_type):
    record = make_record(source_type=source_type)
    assert record["verified"] is True
    assert validate_memory_record(record).valid


def test_derived_can_never_be_verified(make_record):
    record = make_record(source_type="derived", verified=True)
    validation = validate_memory_record(record)
    assert not validation.valid
    assert validation.reason == "schema_invalid"


def test_model_claimed_success_write_rejected(make_record):
    # A derived (model-inferred) record claiming verified success fails the
    # frozen schema gate before it can ever reach the store.
    record = make_record(source_type="derived", verified=True)
    assert schema_errors("MemoryRecord", record)
    assert not validate_memory_record(record).valid


def test_derived_unverified_is_valid(make_record):
    record = make_record(source_type="derived", verified=False)
    assert validate_memory_record(record).valid


def test_manual_requires_authorization(make_record):
    record = make_record(source_type="manual", authorization_ref="")
    validation = validate_memory_record(record)
    assert not validation.valid
    assert validation.reason == "schema_invalid"


def test_manual_with_authorization_valid(make_record):
    record = make_record(source_type="manual")
    assert record["provenance"]["authorization_ref"]
    assert validate_memory_record(record).valid


@pytest.mark.parametrize(
    "kind",
    ["permission", "grant", "mandatory_policy", "policy"],
)
def test_policy_rows_are_not_memory(make_record, kind):
    validation = validate_memory_record(make_record(kind=kind))
    assert not validation.valid
    assert validation.reason == "policy_not_memory"


def test_unknown_source_rejected(make_record):
    record = make_record(source_ref="forged://unknown/origin")
    validation = validate_memory_record(
        record,
        trusted_sources={"oracle://business-result/"},
    )
    assert not validation.valid
    assert validation.reason == "unknown_source"


def test_trusted_prefix_admitted(make_record):
    record = make_record()
    assert validate_memory_record(
        record,
        trusted_sources={"oracle://"},
    ).valid


def test_trusted_exact_ref_admitted(make_record):
    record = make_record()
    assert validate_memory_record(
        record,
        trusted_sources={record["source_ref"]},
    ).valid


def test_callable_trust_predicate(make_record):
    record = make_record(source_type="user_correction")

    def predicate(ref: str) -> bool:
        return ref.startswith("correction://")

    assert validate_memory_record(
        record,
        trusted_sources=predicate,
    ).valid
    assert not validate_memory_record(
        make_record(),
        trusted_sources=predicate,
    ).valid


def test_no_admission_registry_accepts_schema_valid_origin(make_record):
    assert source_admitted("oracle://anything", None)
    assert validate_memory_record(make_record()).valid


def test_pointer_requires_pinned_digest(make_record):
    record = make_record()
    del record["content_ref"]["digest"]
    validation = validate_memory_record(record)
    assert not validation.valid
    assert validation.reason == "content_digest_required"


def test_inline_body_rejected(make_record):
    record = make_record()
    record["body"] = "inline memory text is forbidden"
    validation = validate_memory_record(record)
    assert not validation.valid
    assert validation.reason == "schema_invalid"


def test_credentials_in_pointer_rejected(make_record):
    record = make_record(source_ref="oracle://x?password=hunter2")
    validation = validate_memory_record(record)
    assert not validation.valid
    assert validation.reason == "credentials_in_memory"


def test_self_supersede_rejected(make_record):
    validation = validate_memory_record(make_record(supersedes="mem-1"))
    assert not validation.valid
    assert validation.reason == "self_supersede"


def test_expired_requires_expires_at(make_record):
    validation = validate_memory_record(make_record(validity="EXPIRED"))
    assert not validation.valid
    assert validation.reason == "schema_invalid"


def test_confidence_out_of_range_rejected(make_record):
    assert not validate_memory_record(make_record(confidence=1.5)).valid


def test_validation_never_mutates_input(make_record):
    record = make_record()
    snapshot = dict(record)
    validate_memory_record(record)
    assert record == snapshot
