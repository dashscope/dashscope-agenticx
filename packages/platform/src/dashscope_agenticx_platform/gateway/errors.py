# -*- coding: utf-8 -*-
"""M3-A gateway control-point rejections (infra-independent).

Every control point fails CLOSED: a missing/stale authorization, an unknown
classification, a revoked epoch or a failed security audit rejects the action
rather than downgrading it. These exceptions carry references/reasons only,
never bodies or secrets.
"""

from __future__ import annotations

from ..contracts.errors import ContractError


class DataBoundaryViolation(ContractError):
    code = "data_boundary_violation"


class ModelAdmissionDenied(ContractError):
    code = "model_admission_denied"


class EgressBlocked(ContractError):
    code = "egress_blocked"


class GrantRejected(ContractError):
    code = "grant_rejected"


class ToolGatewayDenied(ContractError):
    code = "tool_gateway_denied"


class IdentityDenied(ContractError):
    code = "identity_denied"


class RateLimited(ContractError):
    code = "rate_limited"


class OutputBudgetExceeded(ContractError):
    code = "output_budget_exceeded"
