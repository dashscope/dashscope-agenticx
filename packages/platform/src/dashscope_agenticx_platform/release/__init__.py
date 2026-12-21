# -*- coding: utf-8 -*-
"""M10 infra-independent release-readiness package (compatibility,
packaging, migration & release PREP).

Pure/read-only logic over manifests, frozen contracts and in-memory
doubles: R01 build/interface matrix, R02 compat harness, R03 packaging
metadata + SBOM prep, R04 migration/rollback drill guards, R05 version
coordination PREP (read/report, NO mutation) and R06 Go/No-Go evidence
binding. Real wheel build/install, three-repo E2E, supply-chain audit,
DB/ObjectStore migration drills and the formal release/version freeze are
infra-dependent or externally gated and DEFERRED — nothing here executes
a release or bumps a version.
"""

from .build_matrix import (
    INSTALL_SOURCES,
    REQUIRED_COMPONENTS,
    ReleaseRejected,
    build_matrix,
    guard_install_from_artifact,
    guard_interface_matrix,
    interface_matrix,
    is_pinned_digest,
    repo_root,
)
from .compat import (
    GOLDEN_FILES,
    PLATFORM_INFRA_DEPS,
    check_live_dependency_isolation,
    check_old_config,
    dependency_isolation_report,
    expert_minimum_runtime,
    golden_surface_digests,
    guard_dependency_isolation,
    guard_downgrade,
    guard_sdk_golden,
)
from .migration import (
    guard_migration,
    guard_mixed_version,
    maintenance_signout,
)
from .packaging import (
    REQUIRED_MANIFEST_INCLUDES,
    REQUIRED_PACKAGE_DATA,
    check_api_surface,
    check_live_packaging,
    check_manifest,
    check_package_data,
    dependency_review,
    generate_sbom,
    guard_coverage_gate,
)
from .readiness import (
    ARTIFACT_KINDS,
    bind_final_candidate,
    go_no_go,
)
from .version import (
    EXPECTED_CORE_VERSION,
    EXPECTED_PLATFORM_VERSION,
    check_build_versions,
    draft_release_notes,
    guard_build_version_consistency,
    guard_premature_bump,
    read_pyproject_versions,
    read_versions,
    version_consistency_report,
)

__all__ = [
    "ARTIFACT_KINDS",
    "EXPECTED_CORE_VERSION",
    "EXPECTED_PLATFORM_VERSION",
    "GOLDEN_FILES",
    "INSTALL_SOURCES",
    "PLATFORM_INFRA_DEPS",
    "REQUIRED_COMPONENTS",
    "REQUIRED_MANIFEST_INCLUDES",
    "REQUIRED_PACKAGE_DATA",
    "ReleaseRejected",
    "bind_final_candidate",
    "build_matrix",
    "check_api_surface",
    "check_build_versions",
    "check_live_dependency_isolation",
    "check_live_packaging",
    "check_manifest",
    "check_old_config",
    "check_package_data",
    "dependency_isolation_report",
    "dependency_review",
    "draft_release_notes",
    "expert_minimum_runtime",
    "generate_sbom",
    "go_no_go",
    "golden_surface_digests",
    "guard_build_version_consistency",
    "guard_coverage_gate",
    "guard_dependency_isolation",
    "guard_downgrade",
    "guard_install_from_artifact",
    "guard_interface_matrix",
    "guard_migration",
    "guard_mixed_version",
    "guard_premature_bump",
    "guard_sdk_golden",
    "interface_matrix",
    "is_pinned_digest",
    "maintenance_signout",
    "read_pyproject_versions",
    "read_versions",
    "repo_root",
    "version_consistency_report",
]
