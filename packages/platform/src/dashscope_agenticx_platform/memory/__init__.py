# -*- coding: utf-8 -*-
"""M7 Memory optimization platform (infra-independent parts, P01-P05).

Pointer-only memory records with trusted-origin admission and immutable
lifecycle (P01), lightweight deterministic retrieval/trimming policy (P02),
snapshot cache keys + necessary-fact retention (P03), and post-task
Candidate-only curation with same-transaction invalidation propagation
(P05). Mirrors the M6 skills/assets governance pattern; no DB driver.
"""

from ..skills.definition import DefinitionValidation
from .curation import (
    CurationFacts,
    CurationProposal,
    guard_curation,
    propagate_invalidation,
    propose_curation,
)
from .policy import validate_memory_policy
from .record import (
    POLICY_KINDS,
    VERIFIED_SOURCE_TYPES,
    MemoryRejected,
    source_admitted,
    validate_memory_record,
)
from .registry import MemoryRegistry
from .retrieval import RetrievalResult, cache_key, retrieve

__all__ = [
    "CurationFacts",
    "CurationProposal",
    "DefinitionValidation",
    "MemoryRegistry",
    "MemoryRejected",
    "POLICY_KINDS",
    "RetrievalResult",
    "VERIFIED_SOURCE_TYPES",
    "cache_key",
    "guard_curation",
    "propagate_invalidation",
    "propose_curation",
    "retrieve",
    "source_admitted",
    "validate_memory_policy",
    "validate_memory_record",
]
