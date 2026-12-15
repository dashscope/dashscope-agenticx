# -*- coding: utf-8 -*-
"""M3-A gateway control points (infra-independent in-memory doubles).

SEC02 DataBoundaryGuard, SEC03 ModelGateway, SEC04 EgressGuard, the shared
revocation epoch authority, T10a gateway-side Grant, T06 ToolGateway monotonic
guard and T08 external identity enforcement. All fail closed on stale epoch /
missing authorization / failed audit. Real HTTP/DB/IdP/network integration is
deferred to infra provisioning.
"""

from .data_boundary import DataBoundaryGuard
from .egress_guard import EgressGuard
from .epoch import RevocationAuthority
from .errors import (
    DataBoundaryViolation,
    EgressBlocked,
    GrantRejected,
    IdentityDenied,
    ModelAdmissionDenied,
    OutputBudgetExceeded,
    RateLimited,
    ToolGatewayDenied,
)
from .external_identity import ExternalIdentityEnforcer
from .grant import GrantAuthority
from .model_gateway import ModelGateway
from .tool_gateway import ALLOW, DENY, REQUIRE_APPROVAL, ToolGateway

__all__ = [
    "ALLOW",
    "DENY",
    "REQUIRE_APPROVAL",
    "DataBoundaryGuard",
    "EgressGuard",
    "RevocationAuthority",
    "DataBoundaryViolation",
    "EgressBlocked",
    "GrantRejected",
    "IdentityDenied",
    "ModelAdmissionDenied",
    "OutputBudgetExceeded",
    "RateLimited",
    "ToolGatewayDenied",
    "ExternalIdentityEnforcer",
    "GrantAuthority",
    "ModelGateway",
    "ToolGateway",
]
