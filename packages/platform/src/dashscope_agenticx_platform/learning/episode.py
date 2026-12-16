# -*- coding: utf-8 -*-
"""S06 — Episode extraction into a candidate proposal (M7, infra-independent).

Extracts a learning proposal from success / user-correction / failure-recovery
trajectory facts. Insufficient evidence is an explicit SKIP (the LearningJob
is REJECTED with reason INSUFFICIENT_EVIDENCE or SKIPPED_BY_POLICY) — an
example is NEVER fabricated. A model-claimed success is not verified evidence;
only an oracle-verified fact counts. Reuses :func:`generate_candidate` so the
L01 rule is single-sourced.

No model, gateway or database driver is touched.
"""

from __future__ import annotations

from dataclasses import dataclass

from .candidate import Evidence, GenerationResult, generate_candidate


@dataclass(frozen=True)
class EpisodeResult:
    skipped: bool
    reason: str | None
    proposal: GenerationResult | None


def extract_episode(trajectory_facts: dict) -> EpisodeResult:
    """Return a proposal descriptor or an explicit skip reason.

    ``trajectory_facts`` carries the frozen evidence flags plus sufficiency and
    an optional policy-skip marker. Insufficient evidence never fabricates.
    """
    if trajectory_facts.get("policy_skipped"):
        return EpisodeResult(True, "SKIPPED_BY_POLICY", None)
    evidence = Evidence(
        oracle_verified=trajectory_facts.get("oracle_verified", False),
        user_correction=trajectory_facts.get("user_correction", False),
        failure_recovery=trajectory_facts.get("failure_recovery", False),
        claimed_success=trajectory_facts.get("claimed_success", False),
        sufficient=trajectory_facts.get("sufficient", False),
        narrative=trajectory_facts.get("narrative", ""),
        source_records=tuple(trajectory_facts.get("source_records", ())),
    )
    result = generate_candidate(evidence)
    if result.skipped:
        return EpisodeResult(True, result.reason, None)
    return EpisodeResult(False, None, result)
