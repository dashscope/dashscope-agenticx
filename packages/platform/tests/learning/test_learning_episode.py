# -*- coding: utf-8 -*-
"""S06 Episode extraction: proposal vs explicit skip, never fabricate."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.learning import (
    LearningRejected,
    extract_episode,
)


def test_success_oracle_verified_proposal():
    result = extract_episode(
        {"sufficient": True, "oracle_verified": True, "narrative": "ok"},
    )
    assert not result.skipped
    assert result.proposal.evidence_verified is True
    assert result.proposal.provenance == "generated"


def test_correction_proposal():
    result = extract_episode({"sufficient": True, "user_correction": True})
    assert not result.skipped
    assert result.reason is None


def test_failure_recovery_proposal():
    result = extract_episode({"sufficient": True, "failure_recovery": True})
    assert not result.skipped


def test_claimed_success_not_verified():
    result = extract_episode({"sufficient": True, "claimed_success": True})
    assert not result.skipped
    assert result.proposal.evidence_verified is False


def test_insufficient_evidence_skips():
    result = extract_episode({"sufficient": False})
    assert result.skipped
    assert result.reason == "INSUFFICIENT_EVIDENCE"
    assert result.proposal is None


def test_default_insufficient_skips():
    result = extract_episode({})
    assert result.skipped
    assert result.reason == "INSUFFICIENT_EVIDENCE"


def test_policy_skip():
    result = extract_episode({"sufficient": True, "policy_skipped": True})
    assert result.skipped
    assert result.reason == "SKIPPED_BY_POLICY"


def test_credentials_rejected():
    with pytest.raises(LearningRejected) as exc:
        extract_episode(
            {"sufficient": True, "narrative": "password= hunter2secret"},
        )
    assert exc.value.reason == "credentials_in_source"


def test_source_records_preserved():
    result = extract_episode(
        {
            "sufficient": True,
            "oracle_verified": True,
            "source_records": ["obj://e/1", "memory://m-1"],
        },
    )
    assert result.proposal.source_records == ("obj://e/1", "memory://m-1")
