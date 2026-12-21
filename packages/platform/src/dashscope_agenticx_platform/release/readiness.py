# -*- coding: utf-8 -*-
"""R06 — release readiness / Go-No-Go evidence binding (M10 prep, F6).

Every required milestone must carry an EVIDENCE reference — a plan is never
substituted for completion. Acceptance artifact image/package/schema/config
digests must equal the final candidate's digests (reusing the frozen M9
artifact binding); any acceptance-affecting diff needs a scope statement and
a key-path rerun; an unaccepted formal package is never substituted. The
decision is reported with non-sensitive reason codes only.

The formal release itself (version freeze, publish, PR, marketplace) is an
EXTERNAL gated action and is never executed here: ``release_executed`` is
always False.
"""

from __future__ import annotations

from ..assets._schema import contract_errors
from ..deploy.manifest import (
    DeployRejected,
    bind_artifacts,
    verify_artifact_digest,
)
from .build_matrix import ReleaseRejected

ARTIFACT_KINDS = ("image", "package", "schema", "config")
_EVIDENCE_SCHEME = "evidence://"


def _resolved_evidence(value: object) -> bool:
    """A resolved evidence ref is evidence:// with a non-empty path."""
    return (
        isinstance(value, str)
        and value.startswith(_EVIDENCE_SCHEME)
        and len(value) > len(_EVIDENCE_SCHEME)
    )


def _evidence_ref(record: object) -> str | None:
    """Only a resolved evidence:// ref counts; plan/other schemes do not."""
    if isinstance(record, str):
        return record if _resolved_evidence(record) else None
    if isinstance(record, dict):
        ref = record.get("evidence_ref")
        return ref if _resolved_evidence(ref) else None
    return None


def _digest_reason(expected: object, actual: object) -> str | None:
    """Map the frozen artifact verification onto release reason codes."""
    if not isinstance(expected, str) or not isinstance(actual, str):
        return "acceptance_digest_mismatch"
    try:
        verify_artifact_digest(expected, actual)
    except DeployRejected as exc:
        if exc.reason == "artifact_digest_mismatch":
            return "acceptance_digest_mismatch"
        return "acceptance_digest_not_pinned"
    return None


def go_no_go(
    required_milestones: list,
    evidence: dict,
    acceptance_artifacts: dict,
    final_candidate: dict,
    *,
    diffs: list | None = None,
    substitute_package: dict | None = None,
) -> dict:
    """Bind M0..M10 evidence to the final candidate and decide GO/NO_GO.

    ``evidence`` maps milestone -> a resolved ``evidence://`` ref (str or dict
    with ``evidence_ref``); a plan:// or any other scheme is rejected, and an
    empty ``required_milestones`` list is never a vacuous GO. ``diffs`` entries
    carry ``acceptance_affecting``/``scope_statement``/``key_paths_rerun``.
    ``substitute_package`` (when proposed) must be accepted and carry the
    final candidate's package digest.
    """
    reasons: list[str] = []
    bound = 0
    if not required_milestones:
        # The release profile must supply the mandatory milestones; an empty
        # list is never a vacuous GO.
        reasons.append("required_milestones_incomplete")
    for milestone in required_milestones:
        if _evidence_ref(evidence.get(milestone)) is None:
            reasons.append("milestone_evidence_missing")
        else:
            bound += 1
    for kind in ARTIFACT_KINDS:
        reason = _digest_reason(
            acceptance_artifacts.get(kind),
            final_candidate.get(kind),
        )
        if reason is not None:
            reasons.append(reason)
    for diff in diffs or []:
        affecting = diff.get("acceptance_affecting", True)
        rerun = bool(diff.get("scope_statement")) and bool(
            diff.get("key_paths_rerun"),
        )
        if affecting and not rerun:
            reasons.append("acceptance_diff_unrerun")
    if substitute_package is not None:
        if not substitute_package.get("accepted"):
            reasons.append("unaccepted_package_substitution")
        else:
            reason = _digest_reason(
                final_candidate.get("package"),
                substitute_package.get("package_digest"),
            )
            if reason is not None:
                reasons.append(reason)
    unique = list(dict.fromkeys(reasons))
    return {
        "decision": "NO_GO" if unique else "GO",
        "reasons": unique,
        "required_milestones": list(required_milestones),
        "evidence_bound": bound,
        "acceptance_digests_match": not (
            "acceptance_digest_mismatch" in unique
            or "acceptance_digest_not_pinned" in unique
        ),
        "release_executed": False,
    }


def bind_final_candidate(manifest: dict, digests: dict) -> dict:
    """Bind the final candidate digests onto a DeliveryManifest (F6).

    Reuses the frozen M9 ``bind_artifacts`` (pin checks first); schema
    violations are confirmed against the same frozen M0-B contract.
    """
    try:
        return bind_artifacts(manifest, digests)
    except DeployRejected as exc:
        if exc.reason == "schema_invalid":
            bound = dict(manifest)
            bound["artifact_digests"] = dict(digests)
            if contract_errors("DeliveryManifest", bound, batch="M0-B"):
                raise ReleaseRejected("schema_invalid") from exc
        raise ReleaseRejected(exc.reason) from exc
