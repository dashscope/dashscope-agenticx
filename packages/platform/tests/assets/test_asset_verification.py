# -*- coding: utf-8 -*-
"""E01 strict verification: no oracle -> UNVERIFIED, evidence-backed PASS,
model claims never count, command oracle requires authorized+isolated."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

from dashscope_agenticx_platform.assets import Check, OracleSpec, verify


def test_no_oracle_is_unverified(scope):
    out = verify(scope, "v-1", "candidate://skill-x/1", None)
    assert out.unverified
    assert out.reason == "oracle_unavailable"
    assert out.record["unverified_reason"] == "oracle_unavailable"


def test_empty_checks_not_full_score(scope):
    # ``expects`` prose is descriptive; nothing executable -> UNVERIFIED.
    out = verify(scope, "v-2", "s", OracleSpec("DETERMINISTIC_RULE"))
    assert out.unverified
    assert out.reason == "no_executable_checks"
    assert out.result != "PASS"


def test_evidenced_pass(scope, evidence):
    spec = OracleSpec(
        "STRUCTURED_FILE",
        (Check("c1", "structured_result", True, evidence),),
    )
    out = verify(scope, "v-3", "s", spec)
    assert out.passed
    assert out.record["result"] == "PASS"
    assert out.record["evidence_refs"] == [evidence]


def test_passed_without_evidence_is_unverified(scope):
    spec = OracleSpec(
        "DETERMINISTIC_RULE",
        (Check("c1", "tool_behavior", True, None),),
    )
    out = verify(scope, "v-4", "s", spec)
    assert out.unverified
    assert out.reason == "passed_without_evidence"


def test_failed_check_is_fail(scope, evidence):
    spec = OracleSpec(
        "FORBIDDEN_CONTENT",
        (
            Check("c1", "forbidden_content", True, evidence),
            Check("c2", "forbidden_content", False, evidence),
        ),
    )
    out = verify(scope, "v-5", "s", spec)
    assert out.result == "FAIL"


def test_command_oracle_requires_authorized_isolated(scope, evidence):
    checks = (Check("c1", "command", True, evidence),)
    unauthorized = OracleSpec(
        "COMMAND_ORACLE",
        checks,
        trusted_execution={
            "isolated": True,
            "authorized": False,
            "executor_identity": None,
        },
    )
    out = verify(scope, "v-6", "s", unauthorized)
    assert out.unverified
    assert out.reason == "command_oracle_not_authorized_isolated"

    authorized = OracleSpec(
        "COMMAND_ORACLE",
        checks,
        trusted_execution={
            "isolated": True,
            "authorized": True,
            "executor_identity": None,
        },
    )
    assert verify(scope, "v-7", "s", authorized).passed


def test_unverified_record_validates_against_schema(scope):
    from dashscope_agenticx_platform.assets._schema import schema_errors

    out = verify(scope, "v-8", "s", None)
    assert schema_errors("VerificationResult", out.record) == []


def test_pass_record_validates_against_schema(scope, evidence):
    from dashscope_agenticx_platform.assets._schema import schema_errors

    spec = OracleSpec(
        "TOOL_BEHAVIOR",
        (Check("c1", "tool_behavior", True, evidence),),
    )
    out = verify(scope, "v-9", "s", spec)
    assert schema_errors("VerificationResult", out.record) == []
