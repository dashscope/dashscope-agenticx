# -*- coding: utf-8 -*-
"""M7 Inspector security analysis: SEC08 controlled analysis/binding and
SEC09 source/tag/revocation/poisoning detection (infra-independent)."""

from .analysis import (
    AnalysisRegistry,
    InspectorRejected,
    guard_disposition,
    guard_finding_promotion,
    guard_reconciliation,
    guard_reservation_purpose,
    validate_analysis_record,
)
from .binding import (
    FORBIDDEN_TOOL_CATEGORIES,
    INSPECTOR_TOOL_CATALOG,
    PERMITTED_TOOL_CATEGORIES,
    guard_binding,
    guard_revision_bump,
    guard_tool_whitelist,
)
from .poisoning import detect_poisoning, guard_source_admission

__all__ = [
    "AnalysisRegistry",
    "FORBIDDEN_TOOL_CATEGORIES",
    "INSPECTOR_TOOL_CATALOG",
    "InspectorRejected",
    "PERMITTED_TOOL_CATEGORIES",
    "detect_poisoning",
    "guard_binding",
    "guard_disposition",
    "guard_finding_promotion",
    "guard_reconciliation",
    "guard_reservation_purpose",
    "guard_revision_bump",
    "guard_source_admission",
    "guard_tool_whitelist",
    "validate_analysis_record",
]
