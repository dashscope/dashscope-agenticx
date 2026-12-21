# -*- coding: utf-8 -*-
"""M9 infra-independent deploy package: delivery/recovery/credential/
observability/capacity policy + static deployment artifact templates.

Real Aliyun provisioning (VPC/ACK/OSS), sandbox backends, load/failure
injection and cloud acceptance are infra-dependent and deferred; this package
delivers the POLICY & CONTRACT logic over the frozen M0-B/M0-D schemas and
in-memory doubles, plus authored (never executed) compose/Dockerfile artifacts.
"""

from ._schema import deploy_schema_errors
from .capacity import admit, fair_share, settle_unknown
from .credentials import (
    guard_credential,
    guard_credential_generation,
    guard_trust_rotation,
    redact_credential,
)
from .manifest import (
    DeployRejected,
    bind_artifacts,
    guard_host_replaceable_ports,
    guard_vendor_call,
    validate_delivery_manifest,
    verify_artifact_digest,
)
from .observability import (
    guard_sink_delivery,
    guard_telemetry,
    purpose_metering,
    redact_span,
)
from .recovery import (
    check_startup,
    guard_normal,
    guard_receipt_inventory,
    guard_rollback,
    guard_transition,
    maintenance_window_plan,
    validate_recovery_manifest,
)
from .templates import (
    build_compose,
    render_dockerfile,
    validate_template_structure,
)

__all__ = [
    "DeployRejected",
    "admit",
    "bind_artifacts",
    "build_compose",
    "check_startup",
    "deploy_schema_errors",
    "fair_share",
    "guard_credential",
    "guard_credential_generation",
    "guard_host_replaceable_ports",
    "guard_normal",
    "guard_receipt_inventory",
    "guard_rollback",
    "guard_sink_delivery",
    "guard_telemetry",
    "guard_transition",
    "guard_trust_rotation",
    "guard_vendor_call",
    "maintenance_window_plan",
    "purpose_metering",
    "redact_credential",
    "redact_span",
    "render_dockerfile",
    "settle_unknown",
    "validate_delivery_manifest",
    "validate_recovery_manifest",
    "validate_template_structure",
    "verify_artifact_digest",
]
