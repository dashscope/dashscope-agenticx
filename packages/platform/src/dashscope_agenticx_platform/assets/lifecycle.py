# -*- coding: utf-8 -*-
"""E05/S04 — asset review/publish/rollback lifecycle (M6, infra-independent).

The frozen M0-E ``Candidate`` transition table is the SINGLE authority for the
asset lifecycle shared by experts and skills:
DRAFT -> VALIDATING -> REVIEW -> APPROVED -> PUBLISHED -> REVOKED, with
REJECTED terminal. This module reuses the frozen :class:`StateMachine` guard
over the M0-E entities (it does not re-list edges) and adds the publication
preconditions the schema cannot express:

* seed content can NEVER be published;
* acceptance must be an evidenced PASS (UNVERIFIED/FAIL never publishes);
* an authorized human reviewer approves — a skill/candidate never self-approves
  and executable tests must pass (human review does not replace them);
* publication creates a NEW pinned version, never overwrites production, and
  requires a gray binding plus an available rollback;
* rollback re-pins a prior version for NEW bindings only — it never swaps the
  version of an in-flight Run; revocation stops new affected actions.

Pure logic over frozen JSON; no model, gateway or database driver.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..contracts.statemachine import StateMachine

_CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts"


class PublishRejected(ValueError):
    """A publication/rollback was attempted against a failing precondition."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@lru_cache(maxsize=1)
def asset_state_machine() -> StateMachine:
    """Frozen guard over the M0-E entities (Candidate/Verification/...)."""
    table = json.loads(
        (_CONTRACTS_DIR / "state_machines" / "M0-E.json").read_text(
            encoding="utf-8",
        ),
    )
    return StateMachine(table["entities"])


class AssetLifecycle:
    """Transition guard for an expert/skill asset's ``status`` field."""

    def __init__(self, sm: StateMachine | None = None) -> None:
        self._sm = sm or asset_state_machine()

    def transition(self, frm: str, trigger: str, to: str) -> str:
        """Return ``to`` if the frozen Candidate row permits it, else raise."""
        self._sm.check("Candidate", frm, trigger, to)
        return to

    def is_terminal(self, status: str) -> bool:
        return self._sm.is_terminal("Candidate", status)


@dataclass(frozen=True)
class PublishFacts:
    """The authoritative facts a release authority must satisfy to publish."""

    seed: bool
    verification_result: str
    verification_evidenced: bool
    reviewer_id: str
    reviewer_type: str
    reviewer_authorized: bool
    generator_id: str
    executable_tests_passed: bool
    is_new_version: bool
    overwrites_production: bool
    gray_binding: bool
    rollback_available: bool
    permission_diff_recorded: bool
    holdout_independent: bool


def guard_publish(facts: PublishFacts) -> None:
    """Raise :class:`PublishRejected` on the first failing precondition."""
    if facts.seed:
        raise PublishRejected("seed_never_published")
    if facts.verification_result != "PASS" or not facts.verification_evidenced:
        raise PublishRejected("acceptance_not_verified")
    if not facts.holdout_independent:
        raise PublishRejected("holdout_contaminated")
    if not facts.permission_diff_recorded:
        raise PublishRejected("permission_diff_required")
    if not facts.reviewer_authorized or facts.reviewer_type != "human":
        raise PublishRejected("reviewer_unauthorized")
    if facts.reviewer_id == facts.generator_id:
        raise PublishRejected("no_self_approval")
    if not facts.executable_tests_passed:
        raise PublishRejected("executable_tests_failed")
    if not facts.is_new_version or facts.overwrites_production:
        raise PublishRejected("must_be_new_version")
    if not facts.gray_binding:
        raise PublishRejected("gray_binding_required")
    if not facts.rollback_available:
        raise PublishRejected("rollback_required")


@dataclass(frozen=True)
class RollbackPlan:
    """Rollback re-pins a prior version for new bindings; in-flight Runs keep
    their already-pinned version and are never swapped."""

    rollback_to_version: str
    new_binding_version: str
    in_flight_versions: tuple[str, ...]
    in_flight_unchanged: bool = True


def plan_rollback(
    current_version: str,
    rollback_to_version: str,
    in_flight_versions: tuple[str, ...],
) -> RollbackPlan:
    if rollback_to_version == current_version:
        raise PublishRejected("rollback_target_is_current")
    # In-flight versions are preserved verbatim; rollback only affects the
    # version newly admitted bindings will pin.
    return RollbackPlan(
        rollback_to_version=rollback_to_version,
        new_binding_version=rollback_to_version,
        in_flight_versions=tuple(in_flight_versions),
        in_flight_unchanged=True,
    )


def guard_revoke(revocation_reason: str | None) -> None:
    """Revocation must state a reason; it stops new affected actions (the
    registry enforces the stop; this guard rejects a silent revoke)."""
    if not revocation_reason:
        raise PublishRejected("revocation_reason_required")


# Sign-out transitions carry preconditions the frozen edge table cannot
# express (PublishFacts / a revocation reason). The generic advance() path
# validates only from/trigger/to, so it must never reach these states —
# publish()/revoke() are the sole controlled sign-out paths.
GATED_TRIGGERS = frozenset({"publish", "revoke", "source_revoked"})
GATED_STATES = frozenset({"PUBLISHED", "REVOKED"})


def guard_advance(trigger: str, to: str) -> None:
    """Reject a generic advance into a gated sign-out state/trigger."""
    if trigger in GATED_TRIGGERS or to in GATED_STATES:
        if to == "PUBLISHED" or trigger == "publish":
            raise PublishRejected("use_publish_path")
        raise PublishRejected("use_revoke_path")
