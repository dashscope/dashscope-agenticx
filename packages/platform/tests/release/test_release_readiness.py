# -*- coding: utf-8 -*-
"""R06 Go/No-Go evidence-binding tests (M10, infra-independent, F6)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib

import pytest

from dashscope_agenticx_platform.release.build_matrix import ReleaseRejected
from dashscope_agenticx_platform.release.readiness import (
    ARTIFACT_KINDS,
    bind_final_candidate,
    go_no_go,
)


def digest_for(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


def _decide(candidate, **kwargs):
    return go_no_go(
        candidate["required_milestones"],
        candidate["evidence"],
        candidate["acceptance_artifacts"],
        candidate["final_candidate"],
        **kwargs,
    )


def test_go_with_full_evidence_and_matching_digests(make_release_candidate):
    decision = _decide(make_release_candidate())
    assert decision["decision"] == "GO"
    assert not decision["reasons"]
    assert decision["evidence_bound"] == 11
    assert decision["acceptance_digests_match"]
    assert decision["release_executed"] is False


def test_no_go_missing_milestone_evidence(make_release_candidate):
    candidate = make_release_candidate()
    del candidate["evidence"]["M9"]
    decision = _decide(candidate)
    assert decision["decision"] == "NO_GO"
    assert decision["reasons"] == ["milestone_evidence_missing"]
    assert decision["evidence_bound"] == 10


def test_no_go_plan_as_completion_rejected(make_release_candidate):
    candidate = make_release_candidate()
    candidate["evidence"]["M10"] = {"plan_ref": "plan://M10"}
    decision = _decide(candidate)
    assert decision["decision"] == "NO_GO"
    assert "milestone_evidence_missing" in decision["reasons"]


def test_no_go_empty_evidence_ref_rejected(make_release_candidate):
    candidate = make_release_candidate()
    candidate["evidence"]["M4"] = ""
    candidate["evidence"]["M5"] = {"evidence_ref": ""}
    decision = _decide(candidate)
    assert decision["decision"] == "NO_GO"
    assert decision["reasons"] == ["milestone_evidence_missing"]


def test_string_evidence_ref_accepted(make_release_candidate):
    candidate = make_release_candidate()
    candidate["evidence"] = {
        m: f"evidence://{m}" for m in candidate["required_milestones"]
    }
    assert _decide(candidate)["decision"] == "GO"


def test_no_go_plan_scheme_string_rejected(make_release_candidate):
    candidate = make_release_candidate()
    candidate["evidence"]["M9"] = "plan://M9"
    decision = _decide(candidate)
    assert decision["decision"] == "NO_GO"
    assert decision["reasons"] == ["milestone_evidence_missing"]


def test_no_go_plan_scheme_evidence_ref_rejected(make_release_candidate):
    candidate = make_release_candidate()
    candidate["evidence"]["M9"] = {"evidence_ref": "plan://M9"}
    decision = _decide(candidate)
    assert decision["decision"] == "NO_GO"
    assert "milestone_evidence_missing" in decision["reasons"]


def test_no_go_non_evidence_scheme_rejected(make_release_candidate):
    candidate = make_release_candidate()
    candidate["evidence"]["M9"] = "obj://M9"
    assert _decide(candidate)["decision"] == "NO_GO"


def test_no_go_empty_evidence_path_rejected(make_release_candidate):
    candidate = make_release_candidate()
    candidate["evidence"]["M9"] = "evidence://"
    assert _decide(candidate)["decision"] == "NO_GO"


def test_no_go_bool_evidence_rejected(make_release_candidate):
    candidate = make_release_candidate()
    candidate["evidence"]["M9"] = True
    assert _decide(candidate)["decision"] == "NO_GO"


def test_no_go_empty_required_milestones(make_release_candidate):
    candidate = make_release_candidate()
    candidate["required_milestones"] = []
    decision = _decide(candidate)
    assert decision["decision"] == "NO_GO"
    assert decision["reasons"] == ["required_milestones_incomplete"]
    assert decision["evidence_bound"] == 0


@pytest.mark.parametrize("kind", ARTIFACT_KINDS)
def test_no_go_acceptance_digest_mismatch(make_release_candidate, kind):
    candidate = make_release_candidate()
    candidate["final_candidate"][kind] = digest_for(f"other-{kind}")
    decision = _decide(candidate)
    assert decision["decision"] == "NO_GO"
    assert decision["reasons"] == ["acceptance_digest_mismatch"]
    assert not decision["acceptance_digests_match"]


def test_no_go_unpinned_acceptance_digest(make_release_candidate):
    candidate = make_release_candidate()
    candidate["acceptance_artifacts"]["package"] = "latest"
    decision = _decide(candidate)
    assert decision["reasons"] == ["acceptance_digest_not_pinned"]


def test_no_go_missing_artifact_kind(make_release_candidate):
    candidate = make_release_candidate()
    del candidate["final_candidate"]["config"]
    decision = _decide(candidate)
    assert decision["decision"] == "NO_GO"
    assert "acceptance_digest_mismatch" in decision["reasons"]


def test_acceptance_affecting_diff_without_rerun_blocks(
    make_release_candidate,
):
    candidate = make_release_candidate()
    diffs = [{"acceptance_affecting": True, "scope_statement": "schema only"}]
    decision = _decide(candidate, diffs=diffs)
    assert decision["decision"] == "NO_GO"
    assert decision["reasons"] == ["acceptance_diff_unrerun"]


def test_acceptance_affecting_diff_without_scope_blocks(
    make_release_candidate,
):
    candidate = make_release_candidate()
    diffs = [{"acceptance_affecting": True, "key_paths_rerun": True}]
    decision = _decide(candidate, diffs=diffs)
    assert decision["reasons"] == ["acceptance_diff_unrerun"]


def test_acceptance_affecting_diff_with_scope_and_rerun_passes(
    make_release_candidate,
):
    candidate = make_release_candidate()
    diffs = [
        {
            "acceptance_affecting": True,
            "scope_statement": "config digest rebinding only",
            "key_paths_rerun": True,
        },
    ]
    assert _decide(candidate, diffs=diffs)["decision"] == "GO"


def test_non_affecting_diff_does_not_block(make_release_candidate):
    candidate = make_release_candidate()
    diffs = [{"acceptance_affecting": False}]
    assert _decide(candidate, diffs=diffs)["decision"] == "GO"


def test_unaccepted_formal_package_substitution_blocks(
    make_release_candidate,
):
    candidate = make_release_candidate()
    substitute = {
        "accepted": False,
        "package_digest": candidate["final_candidate"]["package"],
    }
    decision = _decide(candidate, substitute_package=substitute)
    assert decision["decision"] == "NO_GO"
    assert decision["reasons"] == ["unaccepted_package_substitution"]


def test_accepted_substitution_with_matching_digest_passes(
    make_release_candidate,
):
    candidate = make_release_candidate()
    substitute = {
        "accepted": True,
        "package_digest": candidate["final_candidate"]["package"],
    }
    assert (
        _decide(candidate, substitute_package=substitute)["decision"] == "GO"
    )


def test_accepted_substitution_with_different_digest_blocks(
    make_release_candidate,
):
    candidate = make_release_candidate()
    substitute = {
        "accepted": True,
        "package_digest": digest_for("unaccepted-formal"),
    }
    decision = _decide(candidate, substitute_package=substitute)
    assert decision["decision"] == "NO_GO"
    assert "acceptance_digest_mismatch" in decision["reasons"]


def test_reasons_are_unique_non_sensitive_codes(make_release_candidate):
    candidate = make_release_candidate()
    del candidate["evidence"]["M1"]
    del candidate["evidence"]["M2"]
    candidate["final_candidate"]["image"] = digest_for("other-image")
    decision = _decide(candidate)
    assert decision["reasons"] == [
        "milestone_evidence_missing",
        "acceptance_digest_mismatch",
    ]


def test_bind_final_candidate_reuses_frozen_binding(make_delivery):
    manifest = make_delivery()
    digests = {kind: digest_for(f"final-{kind}") for kind in ARTIFACT_KINDS}
    bound = bind_final_candidate(manifest, digests)
    assert bound["artifact_digests"] == digests
    assert manifest["artifact_digests"] != digests


def test_bind_final_candidate_rejects_unpinned(make_delivery):
    with pytest.raises(ReleaseRejected) as exc:
        bind_final_candidate(
            make_delivery(),
            {kind: "latest" for kind in ARTIFACT_KINDS},
        )
    assert exc.value.reason == "artifact_digest_not_pinned"


def test_bind_final_candidate_rejects_missing_kind(make_delivery):
    with pytest.raises(ReleaseRejected) as exc:
        bind_final_candidate(make_delivery(), {"image": digest_for("i")})
    assert exc.value.reason == "artifact_digest_missing"


def test_bind_final_candidate_rejects_schema_invalid(make_delivery):
    with pytest.raises(ReleaseRejected) as exc:
        bind_final_candidate(
            make_delivery(profile="unknown_profile"),
            {kind: digest_for(kind) for kind in ARTIFACT_KINDS},
        )
    assert exc.value.reason == "schema_invalid"
