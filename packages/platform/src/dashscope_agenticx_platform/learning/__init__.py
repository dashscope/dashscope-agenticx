# -*- coding: utf-8 -*-
"""M7 Skills continuous learning + controlled self-iteration (infra-free).

Single-source-of-truth source admission/anti-recursion, LearningPolicy and
LearningTrigger governance, candidate generation/permission-diff/holdout and
the frozen publish/rollback/revoke lifecycle, the independent LOW-priority
LearningJob queue, and Episode extraction. Every output is a reviewable
Candidate — continuous generation never auto-modifies production.
"""

from .admission import (
    LearningRejected,
    decide_admission,
    dedup_key,
    task_kinds,
)
from .candidate import (
    CandidateRegistry,
    Evidence,
    GenerationResult,
    PermissionDiff,
    build_candidate,
    content_changed,
    generate_candidate,
    guard_contamination,
    permission_diff,
)
from .episode import EpisodeResult, extract_episode
from .job import LearningJobRegistry
from .policy import require_model_allowed, validate_learning_policy
from .trigger import (
    TriggerLedger,
    build_trigger,
    guard_snapshot,
    may_fire,
)

__all__ = [
    "CandidateRegistry",
    "EpisodeResult",
    "Evidence",
    "GenerationResult",
    "LearningJobRegistry",
    "LearningRejected",
    "PermissionDiff",
    "TriggerLedger",
    "build_candidate",
    "build_trigger",
    "content_changed",
    "decide_admission",
    "dedup_key",
    "extract_episode",
    "generate_candidate",
    "guard_contamination",
    "guard_snapshot",
    "may_fire",
    "permission_diff",
    "require_model_allowed",
    "task_kinds",
    "validate_learning_policy",
]
