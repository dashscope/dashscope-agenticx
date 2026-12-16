# -*- coding: utf-8 -*-
"""E07 public contribution: separate authorization, desensitization, no
upload, no publish credentials before review, blocks secrets/internal/raw
traces."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

from dataclasses import replace

import pytest

from dashscope_agenticx_platform.assets import (
    ContributionFacts,
    ContributionRejected,
    build_preview,
    export_pr_bundle,
    guard_contribution,
    redact,
    scan_sensitive,
)


@pytest.fixture
def facts() -> ContributionFacts:
    return ContributionFacts(
        sharing_scope="PUBLIC_CONTRIBUTION",
        enterprise_authorized=True,
        source_ref="learning://job/1",
        has_synthetic_tests=True,
        contains_raw_traces=False,
        review_approved=True,
        holds_publish_credentials=False,
        content="Use the public demo API to reconcile invoices.",
    )


def test_valid_contribution_passes(facts):
    guard_contribution(facts)


def test_not_public_scope_rejected(facts):
    with pytest.raises(ContributionRejected) as exc:
        guard_contribution(replace(facts, sharing_scope="PUBLISHED"))
    assert exc.value.reason == "not_public_contribution_scope"


@pytest.mark.parametrize(
    "override,reason",
    [
        ({"enterprise_authorized": False}, "enterprise_not_authorized"),
        ({"review_approved": False}, "review_required_before_export"),
        (
            {"holds_publish_credentials": True},
            "publish_credentials_before_review",
        ),
        ({"source_ref": None}, "source_attribution_required"),
        ({"has_synthetic_tests": False}, "synthetic_tests_required"),
        ({"contains_raw_traces": True}, "raw_traces_in_contribution"),
    ],
)
def test_contribution_gates(facts, override, reason):
    with pytest.raises(ContributionRejected) as exc:
        guard_contribution(replace(facts, **override))
    assert exc.value.reason == reason


def test_credentials_in_content_rejected(facts):
    bad = replace(facts, content="call with sk-abcdefghijklmnopqrstuvwx")
    with pytest.raises(ContributionRejected) as exc:
        guard_contribution(bad)
    assert exc.value.reason == "credentials_in_contribution"


def test_internal_address_rejected(facts):
    bad = replace(facts, content="connect to db.corp.internal:5432")
    with pytest.raises(ContributionRejected) as exc:
        guard_contribution(bad)
    assert exc.value.reason == "internal_connections_in_contribution"


def test_scan_returns_codes_not_secrets():
    findings = scan_sensitive("key sk-abcdefghijklmnopqrstuvwx host 10.0.0.5")
    assert "api_key" in findings
    assert "internal_address" in findings
    assert all("sk-" not in f for f in findings)


def test_redact_masks_secrets():
    out = redact("sk-abcdefghijklmnopqrstuvwx and 192.168.1.1")
    assert "sk-abcdefghijklmnopqrstuvwx" not in out
    assert "192.168.1.1" not in out
    assert "[REDACTED]" in out


def test_preview_is_redacted(facts):
    preview = build_preview(
        replace(facts, content="token sk-abcdefghijklmnopqrstuvwx"),
    )
    assert "sk-abcdefghijklmnopqrstuvwx" not in preview.redacted_content
    assert "api_key" in preview.findings


def test_export_bundle_is_local_no_credentials(facts):
    bundle = export_pr_bundle(facts, asset_id="skill-x", asset_version="1.0.0")
    assert bundle.uploaded is False
    assert not bundle.credentials
    assert "skill-x/SKILL.md" in bundle.files
    assert bundle.metadata["uploaded"] is False


def test_export_blocks_unauthorized(facts):
    with pytest.raises(ContributionRejected):
        export_pr_bundle(
            replace(facts, enterprise_authorized=False),
            asset_id="skill-x",
            asset_version="1.0.0",
        )
