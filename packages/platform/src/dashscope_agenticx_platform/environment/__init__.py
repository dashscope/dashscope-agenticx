# -*- coding: utf-8 -*-
"""J12 reference environment supervision (M4-B, infra-independent).

EnvironmentLease record authority + ReferenceEnvironmentBackend fixed-program
double + EnvironmentManager lifecycle + SandboxSupervisor reconciliation. Real
independent-process supervision / ObjectStore snapshots / production network
isolation (T10b) are deferred to infra provisioning; the management kernel here
is the same one T10b reuses.
"""

from .backend import ReferenceEnvironmentBackend
from .errors import (
    ActiveOperations,
    BackendUnavailable,
    DigestMismatch,
    EnvironmentNotFound,
    GcBlocked,
    GcClaimed,
    GenerationChanged,
    LeaseExpired,
)
from .lease import EnvironmentLeaseRepository
from .manager import EnvironmentManager
from .supervisor import SandboxSupervisor

__all__ = [
    "ReferenceEnvironmentBackend",
    "EnvironmentLeaseRepository",
    "EnvironmentManager",
    "SandboxSupervisor",
    "ActiveOperations",
    "BackendUnavailable",
    "DigestMismatch",
    "EnvironmentNotFound",
    "GcBlocked",
    "GcClaimed",
    "GenerationChanged",
    "LeaseExpired",
]
