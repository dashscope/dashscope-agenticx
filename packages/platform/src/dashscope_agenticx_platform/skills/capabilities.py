# -*- coding: utf-8 -*-
"""S10 — requested vs effective capability computation (M6, infra-independent).

Two deliberately distinct sets (Skills spec §4.1/§9, acceptance #21):

* ``requested_capabilities`` is the deduped UNION of all required dependencies'
  needs — lookup needs ``ticket:read``, create needs ``ticket:create`` -> both
  are declared. Declaring demand grants nothing.
* ``effective_capabilities`` is the constrained INTERSECTION computed PER
  ACTION against the subject Grant, platform/tenant/env policy, Connection ACL
  and data ACL. A subject holding only ``read`` still cannot ``create``.

NEVER merge skill-author permissions (the grant has no author field at all)
and NEVER intersect each skill's needs directly (read ∩ create = ∅ would drop
needed tools). Resource conditions are evaluated by a guard, not by
permission-string membership alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable


def requested_capabilities(needs: Iterable[Iterable[str]]) -> frozenset[str]:
    """Deduped UNION of every required dependency's capability needs."""
    union: set[str] = set()
    for need in needs:
        union.update(need)
    return frozenset(union)


@dataclass(frozen=True)
class AuthorizationGrant:
    """Per-subject authorization. Author permissions are intentionally absent:
    they are never merged into a skill's effective capabilities."""

    subject_grants: frozenset[str]
    policy_allowed: frozenset[str]
    connection_acl: frozenset[str]
    resource_guard: Callable[[str, str], bool] | None = None


def effective_capabilities(
    action_needs: Iterable[str],
    requested: frozenset[str],
    grant: AuthorizationGrant,
    resource: str | None = None,
) -> frozenset[str]:
    """Capabilities actually usable for ONE action, constrained by every ACL.

    A capability survives only if the subject holds it, policy/connection allow
    it, it was declared in ``requested``, and the resource guard (when present)
    permits it for the bound resource.
    """
    base = grant.subject_grants & grant.policy_allowed & grant.connection_acl
    effective: set[str] = set()
    for cap in action_needs:
        if cap not in base or cap not in requested:
            continue
        if grant.resource_guard is not None and resource is not None:
            if not grant.resource_guard(cap, resource):
                continue
        effective.add(cap)
    return frozenset(effective)


def action_permitted(
    action_needs: Iterable[str],
    requested: frozenset[str],
    grant: AuthorizationGrant,
    resource: str | None = None,
) -> bool:
    """Permitted only when EVERY capability the action needs is effective."""
    needs = frozenset(action_needs)
    if not needs:
        return False
    effective = effective_capabilities(needs, requested, grant, resource)
    return needs <= effective
