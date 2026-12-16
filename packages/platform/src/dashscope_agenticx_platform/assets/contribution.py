# -*- coding: utf-8 -*-
"""E07/S04 — public contribution preview, desensitization and PR export (M6).

Public contribution is a SEPARATE authorization flow; it is never auto-uploaded
from a PUBLISHED enterprise asset (plan §14 E07, Skills spec §9/§10). Before
any export the contribution must carry enterprise authorization, source
attribution and synthetic/authorized public tests, and must NOT contain
enterprise credentials, internal connection addresses or raw enterprise
traces. No publish
credentials are held before review.

This module produces a redacted PREVIEW and a local export bundle only. The
actual Git PR upload is infrastructure-dependent and deferred (M6 PARTIAL): the
bundle is materialized locally with ``uploaded=False`` and no credentials, so
the desensitization/authorization gate is fully exercised without a remote.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SECRET_PATTERNS = (
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9]{16,}\b")),
    ("aliyun_ak", re.compile(r"\bLTAI[A-Za-z0-9]{12,}\b")),
    ("aws_ak", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("password", re.compile(r"(?i)\bpassword\s*[=:]\s*\S+")),
)
_INTERNAL_HOST = re.compile(
    r"\b[\w.-]+\.(?:internal|corp|local|intra)\b"
    r"|\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b",
)
_REDACTED = "[REDACTED]"


class ContributionRejected(ValueError):
    """A public contribution failed the authorization/desensitization gate."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def scan_sensitive(content: str) -> list[str]:
    """Return non-sensitive finding codes for credentials/internal addresses.

    Codes only — never the matched secret text — so the preview itself cannot
    leak what it is meant to block.
    """
    findings: list[str] = []
    for code, pattern in _SECRET_PATTERNS:
        if pattern.search(content):
            findings.append(code)
    if _INTERNAL_HOST.search(content):
        findings.append("internal_address")
    return findings


def redact(content: str) -> str:
    """Replace detected secrets/internal addresses with a placeholder."""
    out = content
    for _, pattern in _SECRET_PATTERNS:
        out = pattern.sub(_REDACTED, out)
    out = _INTERNAL_HOST.sub(_REDACTED, out)
    return out


@dataclass(frozen=True)
class ContributionFacts:
    sharing_scope: str
    enterprise_authorized: bool
    source_ref: str | None
    has_synthetic_tests: bool
    contains_raw_traces: bool
    review_approved: bool
    holds_publish_credentials: bool
    content: str = ""


def guard_contribution(facts: ContributionFacts) -> None:
    """Raise :class:`ContributionRejected` on the first failing gate."""
    if facts.sharing_scope != "PUBLIC_CONTRIBUTION":
        raise ContributionRejected("not_public_contribution_scope")
    if not facts.enterprise_authorized:
        raise ContributionRejected("enterprise_not_authorized")
    if not facts.review_approved:
        raise ContributionRejected("review_required_before_export")
    if facts.holds_publish_credentials:
        raise ContributionRejected("publish_credentials_before_review")
    if not facts.source_ref:
        raise ContributionRejected("source_attribution_required")
    if not facts.has_synthetic_tests:
        raise ContributionRejected("synthetic_tests_required")
    if facts.contains_raw_traces:
        raise ContributionRejected("raw_traces_in_contribution")
    findings = scan_sensitive(facts.content)
    if any(
        f in findings
        for f in ("api_key", "aliyun_ak", "aws_ak", "private_key", "password")
    ):
        raise ContributionRejected("credentials_in_contribution")
    if "internal_address" in findings:
        raise ContributionRejected("internal_connections_in_contribution")


@dataclass(frozen=True)
class ContributionPreview:
    redacted_content: str
    findings: tuple[str, ...]
    source_ref: str
    synthetic_tests: bool


def build_preview(facts: ContributionFacts) -> ContributionPreview:
    """A redacted, non-sensitive preview of what would be exported."""
    return ContributionPreview(
        redacted_content=redact(facts.content),
        findings=tuple(scan_sensitive(facts.content)),
        source_ref=facts.source_ref or "",
        synthetic_tests=facts.has_synthetic_tests,
    )


@dataclass(frozen=True)
class ExportBundle:
    """A LOCAL export artifact. ``uploaded`` is always False here; the real Git
    PR upload is a deferred infra step. No credentials are embedded."""

    files: dict[str, str]
    metadata: dict
    uploaded: bool = False
    credentials: dict = field(default_factory=dict)


def export_pr_bundle(
    facts: ContributionFacts,
    *,
    asset_id: str,
    asset_version: str,
) -> ExportBundle:
    """Guard, then materialize a local PR bundle (no upload/credentials)."""
    guard_contribution(facts)
    preview = build_preview(facts)
    files = {
        f"{asset_id}/SKILL.md": preview.redacted_content,
        f"{asset_id}/provenance.json": (
            '{"source_ref": "%s", "synthetic_tests": %s}'
            % (preview.source_ref, str(preview.synthetic_tests).lower())
        ),
    }
    metadata = {
        "asset_id": asset_id,
        "asset_version": asset_version,
        "sharing_scope": "PUBLIC_CONTRIBUTION",
        "findings": list(preview.findings),
        "uploaded": False,
    }
    return ExportBundle(files=files, metadata=metadata)
