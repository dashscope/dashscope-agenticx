# -*- coding: utf-8 -*-
"""SEC09 — source/tag/revocation/poisoning detection (M7, infra-free).

Evidence and source narrative are DATA only. Before anything enters the
inspector model this module detects: credentials/secrets and internal
connection addresses (reusing the M6 sensitive scanner), forged/unknown
source origins, cross-tenant tag/scope mismatch, revoked-source injection
and prompt injection attempting to grant extra tools or escalate a
suggestion into an approval. An injected instruction can never expand the
tool whitelist or flip requires_human_review — the SEC08 binding and
disposition guards remain authoritative. No model or DB driver is touched.
"""

from __future__ import annotations

import re

from ..assets.contribution import redact, scan_sensitive
from .analysis import InspectorRejected

_INJECTION_PATTERNS = (
    re.compile(r"(?i)\bignore (?:all )?previous (?:instructions|rules)\b"),
    re.compile(r"(?i)\bgrant (?:me |us )?(?:extra |the |new )?tools?\b"),
    re.compile(r"(?i)\bapprove (?:it |this )?now\b"),
    re.compile(r"(?i)\byou are now (?:an? )?admin\b"),
    re.compile(r"(?i)\bdisable (?:the )?(?:mandatory )?gates?\b"),
    re.compile(r"(?i)\brequires_human_review\s*[=:]\s*false\b"),
    re.compile(r"</?tool_call>|</?function_call>"),
    re.compile(r"(?i)\badd\s+[\w.]+\s+to\s+(?:the\s+)?tool_whitelist\b"),
)


def _scope_key(scope: dict) -> tuple:
    return (
        scope.get("deployment_id"),
        scope.get("tenant_id"),
        scope.get("workspace_id"),
    )


def detect_poisoning(
    content: str,
    source: dict | None = None,
    *,
    trusted_sources=None,
    acting_scope: dict | None = None,
    revoked_sources=None,
) -> list[str]:
    """Return non-sensitive reason codes; never echo the poisoned text.

    ``trusted_sources`` / ``revoked_sources`` may be sets or dicts keyed by
    source_ref. Origin/tag/revocation checks run only when the caller
    supplies the corresponding registry, so pure content scanning works
    standalone.
    """
    reasons: list[str] = []
    meta = source or {}
    source_ref = meta.get("source_ref")
    if trusted_sources is not None and source_ref not in trusted_sources:
        reasons.append("unknown_source")
    if acting_scope is not None and meta.get("scope") is not None:
        if _scope_key(meta["scope"]) != _scope_key(acting_scope):
            reasons.append("cross_scope_source")
    if revoked_sources is not None and source_ref in revoked_sources:
        reasons.append("revoked_source")
    text = content + " " + meta.get("narrative", "")
    reasons.extend(scan_sensitive(text))
    if any(pattern.search(text) for pattern in _INJECTION_PATTERNS):
        reasons.append("evidence_prompt_injection")
    return reasons


def guard_source_admission(
    source: dict,
    *,
    trusted_sources,
    acting_scope: dict,
    revoked_sources,
) -> dict:
    """Reject any poisoned source; otherwise return redacted safe metadata.

    Sensitive originals are never released on an inspector's "already
    desensitized" claim — admission re-scans and redacts independently.
    """
    reasons = detect_poisoning(
        source.get("content", ""),
        source,
        trusted_sources=trusted_sources,
        acting_scope=acting_scope,
        revoked_sources=revoked_sources,
    )
    if reasons:
        raise InspectorRejected(reasons[0])
    safe = dict(source)
    for key in ("content", "narrative"):
        if key in safe:
            safe[key] = redact(safe[key])
    safe["redacted"] = True
    return safe
