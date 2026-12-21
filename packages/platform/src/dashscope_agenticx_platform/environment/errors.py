# -*- coding: utf-8 -*-
"""J12 environment control errors (M4-B, infra-independent).

Frozen ReferenceEnvironmentBackend / EnvironmentLease error codes. Every
rejection fails closed; references/reasons only, never bodies or secrets.
"""

from __future__ import annotations

from ..contracts.errors import ContractError


class BackendUnavailable(ContractError):
    code = "backend_unavailable"
    retryable = True


class GenerationChanged(ContractError):
    code = "generation_changed"


class GcBlocked(ContractError):
    code = "gc_blocked"


class LeaseExpired(ContractError):
    code = "lease_expired"


class GcClaimed(ContractError):
    code = "gc_claimed"


class DigestMismatch(ContractError):
    code = "digest_mismatch"


class ActiveOperations(ContractError):
    code = "active_operations"


class EnvironmentNotFound(ContractError):
    code = "not_found"
