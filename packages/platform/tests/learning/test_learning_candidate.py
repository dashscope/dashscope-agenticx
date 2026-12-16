# -*- coding: utf-8 -*-
"""L01/L02/L03/S06/S07/S08 candidate generation, permission diff, holdout,
publish/rollback/revoke, revision/merge/invalidate + registry lifecycle.

Each lifecycle step is its own committed transaction; staged writes are
invisible until commit."""

# pylint: disable=redefined-outer-name,protected-access
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.assets import PublishFacts, PublishRejected
from dashscope_agenticx_platform.assets._schema import schema_errors
from dashscope_agenticx_platform.contracts.errors import IllegalTransition
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.identity.stores import ScopeViolation
from dashscope_agenticx_platform.learning import (
    CandidateRegistry,
    Evidence,
    LearningRejected,
    build_candidate,
    content_changed,
    generate_candidate,
    guard_contamination,
    permission_diff,
)
from dashscope_agenticx_platform.skills.capabilities import AuthorizationGrant


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


def _facts(**overrides) -> PublishFacts:
    base = {
        "seed": False,
        "verification_result": "PASS",
        "verification_evidenced": True,
        "reviewer_id": "reviewer-1",
        "reviewer_type": "human",
        "reviewer_authorized": True,
        "generator_id": "learning-service",
        "executable_tests_passed": True,
        "is_new_version": True,
        "overwrites_production": False,
        "gray_binding": True,
        "rollback_available": True,
        "permission_diff_recorded": True,
        "holdout_independent": True,
    }
    base.update(overrides)
    return PublishFacts(**base)


def _grant(subject=("ticket:read",), policy=("ticket:read", "ticket:create")):
    return AuthorizationGrant(
        subject_grants=frozenset(subject),
        policy_allowed=frozenset(policy),
        connection_acl=frozenset(policy),
    )


async def _to_review(registry, scope, candidate):
    cid, ver = candidate["candidate_id"], candidate["version"]
    await _tx(scope, lambda u: registry.register(u, candidate))
    await _tx(scope, lambda u: registry.submit_validation(u, cid, ver))
    await _tx(scope, lambda u: registry.validation_passed(u, cid, ver))


async def _to_approved(registry, scope, candidate, reviewer):
    await _to_review(registry, scope, candidate)
    cid, ver = candidate["candidate_id"], candidate["version"]
    await _tx(
        scope,
        lambda u: registry.review(
            u,
            cid,
            ver,
            reviewer=reviewer,
            decision="APPROVED",
            evaluation_ref={"ref": "obj://eval/1"},
        ),
    )


# --- L01 generation -------------------------------------------------------


def test_factory_candidate_schema_valid(make_candidate):
    assert schema_errors("Candidate", make_candidate()) == []


def test_draft_candidate_defaults(make_candidate):
    cand = make_candidate()
    assert cand["state"] == "DRAFT"
    assert cand["review"] == {
        "reviewer": None,
        "decision": "PENDING",
        "reason": None,
    }
    assert cand["evaluation_ref"] is None
    assert cand["version"] == 1
    assert cand["provenance"] == "generated"


def test_oracle_verified_evidence():
    result = generate_candidate(Evidence(oracle_verified=True))
    assert not result.skipped
    assert result.evidence_verified is True
    assert result.provenance == "generated"


def test_claimed_success_never_verified():
    result = generate_candidate(Evidence(claimed_success=True))
    assert not result.skipped
    assert result.evidence_verified is False


def test_user_correction_generates_proposal():
    result = generate_candidate(Evidence(user_correction=True))
    assert not result.skipped
    assert result.provenance == "generated"


def test_failure_recovery_generates_proposal():
    result = generate_candidate(Evidence(failure_recovery=True))
    assert not result.skipped


def test_insufficient_evidence_skips():
    result = generate_candidate(Evidence(sufficient=False))
    assert result.skipped
    assert result.reason == "INSUFFICIENT_EVIDENCE"
    assert result.provenance is None


def test_credentials_in_source_rejected():
    with pytest.raises(LearningRejected) as exc:
        generate_candidate(Evidence(narrative="key sk-abcdefghijklmnop1234"))
    assert exc.value.reason == "credentials_in_source"


def test_narrative_redacted():
    result = generate_candidate(
        Evidence(narrative="host db.internal ok", oracle_verified=True),
    )
    assert "db.internal" not in result.narrative


# --- L02 permission diff --------------------------------------------------


def test_permission_diff_within_grant():
    diff = permission_diff([["ticket:read"]], _grant())
    assert diff.within_grant
    assert not diff.beyond
    assert "ticket:read" in diff.effective


def test_permission_diff_beyond_grant():
    diff = permission_diff([["ticket:read", "ticket:create"]], _grant())
    assert not diff.within_grant
    assert "ticket:create" in diff.beyond


def test_build_candidate_rejects_widened_permission(make_candidate):
    diff = permission_diff([["ticket:create"]], _grant())
    with pytest.raises(LearningRejected) as exc:
        make_candidate(diff=diff)
    assert exc.value.reason == "permission_beyond_grant"


def test_build_candidate_content_equals_baseline_rejected(scope):
    import hashlib

    same = "sha256:" + hashlib.sha256(b"same").hexdigest()
    with pytest.raises(LearningRejected) as exc:
        build_candidate(
            scope=scope,
            candidate_id="c",
            candidate_type="SKILL",
            content_digest=same,
            base_skill_digest=same,
            source_records=[],
            permission_diff_ref={"ref": "obj://d"},
            test_set_ref={"ref": "obj://t"},
        )
    assert exc.value.reason == "content_equals_baseline"


def test_no_auto_inherit_high_permissions():
    # Subject holds only read; a create request is beyond grant even if policy
    # allows create — historical/author high permissions are never inherited.
    diff = permission_diff(
        [["ticket:create"]],
        _grant(subject=("ticket:read",)),
    )
    assert not diff.within_grant


# --- L03/S07 holdout + publish gate ---------------------------------------


def test_guard_contamination_blocks():
    with pytest.raises(LearningRejected) as exc:
        guard_contamination(True)
    assert exc.value.reason == "holdout_contaminated"


def test_guard_contamination_passes():
    guard_contamination(False)


async def test_validation_passed_requires_independent_holdout(
    candidate_registry,
    scope,
    make_candidate,
):
    cand = make_candidate()
    await _tx(scope, lambda u: candidate_registry.register(u, cand))
    await _tx(
        scope,
        lambda u: candidate_registry.submit_validation(u, "cand-1", 1),
    )
    with pytest.raises(LearningRejected):
        await _tx(
            scope,
            lambda u: candidate_registry.validation_passed(
                u,
                "cand-1",
                1,
                reads_holdout_answers=True,
            ),
        )


async def test_publish_requires_guard(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _to_approved(candidate_registry, scope, cand, reviewer)
    with pytest.raises(PublishRejected):
        await _tx(
            scope,
            lambda u: candidate_registry.publish(
                u,
                "cand-1",
                1,
                _facts(seed=True),
            ),
        )
    published = await _tx(
        scope,
        lambda u: candidate_registry.publish(u, "cand-1", 1, _facts()),
    )
    assert published["state"] == "PUBLISHED"


async def test_no_self_approval(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _to_approved(candidate_registry, scope, cand, reviewer)
    with pytest.raises(PublishRejected) as exc:
        await _tx(
            scope,
            lambda u: candidate_registry.publish(
                u,
                "cand-1",
                1,
                _facts(reviewer_id="learning-service"),
            ),
        )
    assert exc.value.reason == "no_self_approval"


async def test_publish_requires_evaluation_ref(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _to_review(candidate_registry, scope, cand)
    # Approve WITHOUT an evaluation report; publish must still refuse.
    await _tx(
        scope,
        lambda u: candidate_registry.review(
            u,
            "cand-1",
            1,
            reviewer=reviewer,
            decision="APPROVED",
        ),
    )
    with pytest.raises(LearningRejected) as exc:
        await _tx(
            scope,
            lambda u: candidate_registry.publish(u, "cand-1", 1, _facts()),
        )
    assert exc.value.reason == "evaluation_required"


# --- state machine transitions / forbidden --------------------------------


async def test_full_lifecycle_states(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _to_approved(candidate_registry, scope, cand, reviewer)
    assert candidate_registry.get("cand-1", 1)["state"] == "APPROVED"
    await _tx(
        scope,
        lambda u: candidate_registry.publish(u, "cand-1", 1, _facts()),
    )
    assert candidate_registry.get("cand-1", 1)["state"] == "PUBLISHED"


async def test_draft_to_published_forbidden(
    candidate_registry,
    scope,
    make_candidate,
):
    cand = make_candidate()
    await _tx(scope, lambda u: candidate_registry.register(u, cand))
    with pytest.raises(IllegalTransition):
        await _tx(
            scope,
            lambda u: candidate_registry.publish(u, "cand-1", 1, _facts()),
        )


async def test_validation_failed_rejects(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _tx(scope, lambda u: candidate_registry.register(u, cand))
    await _tx(
        scope,
        lambda u: candidate_registry.submit_validation(u, "cand-1", 1),
    )
    rejected = await _tx(
        scope,
        lambda u: candidate_registry.validation_failed(
            u,
            "cand-1",
            1,
            reviewer=reviewer,
            reason="regression",
        ),
    )
    assert rejected["state"] == "REJECTED"
    assert rejected["rejection_reason"] == "regression"
    assert schema_errors("Candidate", rejected) == []


async def test_rejected_to_approved_forbidden(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _tx(scope, lambda u: candidate_registry.register(u, cand))
    await _tx(
        scope,
        lambda u: candidate_registry.submit_validation(u, "cand-1", 1),
    )
    await _tx(
        scope,
        lambda u: candidate_registry.validation_failed(
            u,
            "cand-1",
            1,
            reviewer=reviewer,
            reason="regression",
        ),
    )
    with pytest.raises(IllegalTransition):
        await _tx(
            scope,
            lambda u: candidate_registry.review(
                u,
                "cand-1",
                1,
                reviewer=reviewer,
                decision="APPROVED",
            ),
        )


async def test_human_reject(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _to_review(candidate_registry, scope, cand)
    rejected = await _tx(
        scope,
        lambda u: candidate_registry.review(
            u,
            "cand-1",
            1,
            reviewer=reviewer,
            decision="REJECTED",
            reason="not useful",
        ),
    )
    assert rejected["state"] == "REJECTED"
    assert schema_errors("Candidate", rejected) == []


async def test_revoked_to_published_forbidden(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _to_approved(candidate_registry, scope, cand, reviewer)
    await _tx(
        scope,
        lambda u: candidate_registry.publish(u, "cand-1", 1, _facts()),
    )
    await _tx(
        scope,
        lambda u: candidate_registry.revoke(u, "cand-1", 1, "withdrawn"),
    )
    with pytest.raises(IllegalTransition):
        await _tx(
            scope,
            lambda u: candidate_registry.publish(u, "cand-1", 1, _facts()),
        )


# --- registry isolation / immutability / UoW ------------------------------


async def test_immutable_content_conflict(
    candidate_registry,
    scope,
    make_candidate,
):
    await _tx(
        scope,
        lambda u: candidate_registry.register(u, make_candidate()),
    )
    tampered = make_candidate(content_digest="sha256:" + "f" * 64)
    with pytest.raises(LearningRejected) as exc:
        await _tx(scope, lambda u: candidate_registry.register(u, tampered))
    assert exc.value.reason == "immutable_content_conflict"


async def test_uow_rollback_discards(
    candidate_registry,
    scope,
    make_candidate,
):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    candidate_registry.register(uow, make_candidate())
    await uow.rollback()
    assert candidate_registry.get("cand-1", 1) is None


async def test_cross_scope_isolation(store, scope, make_candidate):
    other = {**scope, "tenant_id": "t-2", "workspace_id": "ws-2"}
    reg_a = CandidateRegistry(store, scope)
    reg_b = CandidateRegistry(store, other)
    foreign = make_candidate(scope=other)
    with pytest.raises(ScopeViolation):
        await _tx(scope, lambda u: reg_a.register(u, foreign))
    await _tx(scope, lambda u: reg_a.register(u, make_candidate()))
    assert reg_b.get("cand-1", 1) is None


# --- S08 revision / invalidate --------------------------------------------


def test_content_changed_detection():
    assert content_changed("sha256:" + "a" * 64, "sha256:" + "b" * 64)
    assert not content_changed("sha256:" + "a" * 64, "sha256:" + "a" * 64)


async def test_revise_creates_new_candidate(
    candidate_registry,
    scope,
    make_candidate,
):
    cand = make_candidate()
    await _tx(scope, lambda u: candidate_registry.register(u, cand))
    revised = await _tx(
        scope,
        lambda u: candidate_registry.revise(
            u,
            source_candidate_id="cand-1",
            source_version=1,
            new_candidate_id="cand-2",
            new_content_digest="sha256:" + "e" * 64,
            candidate_type="SKILL",
            base_skill_digest=cand["base_skill_digest"],
            source_records=["obj://evidence/2"],
            permission_diff_ref={"ref": "obj://diff/2"},
            test_set_ref={"ref": "obj://testset/2"},
        ),
    )
    assert revised["candidate_id"] == "cand-2"
    assert revised["version"] == 2
    assert revised["state"] == "DRAFT"
    assert candidate_registry.get("cand-1", 1)["state"] == "DRAFT"


async def test_revise_reuses_terminal_rejected(
    candidate_registry,
    scope,
    make_candidate,
):
    cand = make_candidate()
    await _tx(scope, lambda u: candidate_registry.register(u, cand))
    with pytest.raises(LearningRejected) as exc:
        await _tx(
            scope,
            lambda u: candidate_registry.revise(
                u,
                source_candidate_id="cand-1",
                source_version=1,
                new_candidate_id="cand-1",
                new_content_digest="sha256:" + "e" * 64,
                candidate_type="SKILL",
                base_skill_digest=None,
                source_records=[],
                permission_diff_ref={"ref": "obj://d"},
                test_set_ref={"ref": "obj://t"},
            ),
        )
    assert exc.value.reason == "terminal_candidate_reused"


async def test_revise_no_change_rejected(
    candidate_registry,
    scope,
    make_candidate,
):
    cand = make_candidate()
    await _tx(scope, lambda u: candidate_registry.register(u, cand))
    with pytest.raises(LearningRejected) as exc:
        await _tx(
            scope,
            lambda u: candidate_registry.revise(
                u,
                source_candidate_id="cand-1",
                source_version=1,
                new_candidate_id="cand-2",
                new_content_digest=cand["content_digest"],
                candidate_type="SKILL",
                base_skill_digest=None,
                source_records=[],
                permission_diff_ref={"ref": "obj://d"},
                test_set_ref={"ref": "obj://t"},
            ),
        )
    assert exc.value.reason == "no_content_change"


async def test_revoke_propagates_to_derived(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _to_approved(candidate_registry, scope, cand, reviewer)
    await _tx(
        scope,
        lambda u: candidate_registry.publish(u, "cand-1", 1, _facts()),
    )
    await _tx(
        scope,
        lambda u: candidate_registry.revoke(
            u,
            "cand-1",
            1,
            "source withdrawn",
            derived_refs=("memory://m-1",),
        ),
    )
    assert candidate_registry.get("cand-1", 1)["state"] == "REVOKED"
    derived = candidate_registry.derived_state("memory://m-1")
    assert derived["state"] == "INVALIDATED"


async def test_revoke_requires_reason(
    candidate_registry,
    scope,
    make_candidate,
    reviewer,
):
    cand = make_candidate()
    await _to_approved(candidate_registry, scope, cand, reviewer)
    with pytest.raises(PublishRejected):
        await _tx(
            scope,
            lambda u: candidate_registry.revoke(u, "cand-1", 1, ""),
        )
