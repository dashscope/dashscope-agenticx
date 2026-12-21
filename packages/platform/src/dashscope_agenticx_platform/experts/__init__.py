# -*- coding: utf-8 -*-
"""E00a controlled seed resolution + build factory (M2), extended with M6
expert asset management: definition validation, config diff/round-trip,
compatibility matrix, and registry/tenant-binding/lifecycle."""

from .build import (
    BuildPlan,
    BuildRejected,
    BuildResult,
    SeedBuildFactory,
    build_plan,
)
from .compatibility import (
    CompatibilityResult,
    check_compatibility,
    minimum_runtime,
)
from .config import (
    ConfigDiff,
    config_diff,
    from_form,
    permission_fields_preserved,
    round_trip,
    to_form,
)
from .definition import validate_expert_definition
from .published_resolver import PublishedAssetResolver
from .registry import ExpertRegistry, ExpertRejected
from .seed import (
    ControlledSeedCatalog,
    ResolutionResult,
    SeedDefinition,
    SeedResolver,
    default_reference_catalog,
)

__all__ = [
    "BuildPlan",
    "BuildRejected",
    "BuildResult",
    "CompatibilityResult",
    "ConfigDiff",
    "ControlledSeedCatalog",
    "ExpertRegistry",
    "ExpertRejected",
    "PublishedAssetResolver",
    "ResolutionResult",
    "SeedBuildFactory",
    "SeedDefinition",
    "SeedResolver",
    "build_plan",
    "check_compatibility",
    "config_diff",
    "default_reference_catalog",
    "from_form",
    "minimum_runtime",
    "permission_fields_preserved",
    "round_trip",
    "to_form",
    "validate_expert_definition",
]
