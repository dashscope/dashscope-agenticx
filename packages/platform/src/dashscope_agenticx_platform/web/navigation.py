# -*- coding: utf-8 -*-
"""UI-C03 — permission-aware navigation (M8, pure control logic).

Navigation is a pure function of the acting principal (roles + scope +
INDEPENDENT capabilities) and the frozen per-interface AuthorizationMatrix.
Button hiding is a usability affordance, never a security boundary: the
backend remains the authorization truth source (see :mod:`.authorization`).

Rules enforced here:

* an administrator does NOT default to all bodies, cross-tenant
  investigation or disposition — those need the independent capability;
* summary access never implies body access;
* cross-tenant/cross-workspace navigation is denied with a uniform,
  non-sensitive reason (no existence oracle, no foreign tenant detail);
* an auditor (VIEWER) is read-only; no active role means nothing visible.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable

from .dto import WebRejected
from .session import Session
from .snapshot import ContractSnapshot

READ_ACTIONS = frozenset(
    {
        "read",
        "summary",
        "subscribe",
        "download",
        "export",
        "reconcile_read",
    },
)
AUDITOR_ROLES = frozenset({"VIEWER", "AUDITOR"})
ACTIVE_ROLES = frozenset({"OWNER", "ADMIN", "MEMBER", "VIEWER", "AUDITOR"})
_SCOPE_FIELDS = ("deployment_id", "tenant_id", "workspace_id")

# Non-sensitive denial codes only; never a foreign tenant/object detail.
DENIAL_REASONS = frozenset(
    {
        "denied",
        "scope_not_authorized",
        "no_active_role",
        "subject_type_not_allowed",
        "purpose_not_allowed",
        "capability_required",
        "role_read_only",
    },
)


@dataclass(frozen=True)
class NavItem:
    """One candidate page/entry with its visibility decision."""

    name: str
    path: str
    method: str
    interface_kind: str
    wave: str
    resource: str
    action: str
    required_capabilities: tuple[str, ...]
    visible: bool
    reason: str | None = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "path": self.path,
            "method": self.method,
            "interface_kind": self.interface_kind,
            "wave": self.wave,
            "resource": self.resource,
            "action": self.action,
            "required_capabilities": list(self.required_capabilities),
            "visible": self.visible,
            "reason": self.reason,
        }


def _scope_key(scope: dict) -> tuple:
    return tuple(scope.get(field) for field in _SCOPE_FIELDS)


def _principal_scope(principal: dict) -> dict:
    return {field: principal.get(field) for field in _SCOPE_FIELDS}


def _hidden(item: NavItem, reason: str) -> NavItem:
    if reason not in DENIAL_REASONS:
        raise WebRejected("sensitive_denial_reason")
    return replace(item, visible=False, reason=reason)


def _base_item(interface: dict) -> NavItem:
    authorization = interface["authorization"]
    return NavItem(
        name=interface["name"],
        path=interface["path"],
        method=interface["method"],
        interface_kind=interface["interface_kind"],
        wave=interface["wave"],
        resource=authorization["resource"],
        action=authorization["action"],
        required_capabilities=tuple(
            authorization["independent_capabilities"],
        ),
        visible=True,
    )


def page_visibility(
    principal: dict,
    interface: dict,
    *,
    purpose: str = "business",
    target_scope: dict | None = None,
) -> NavItem:
    """Decide ONE page's visibility; fail-closed and non-sensitive."""
    item = _base_item(interface)
    matrix = interface["authorization"]
    scope = target_scope or _principal_scope(principal)
    policy = matrix["denial_policy"]
    scope_reason = (
        "denied"
        if policy["existence_oracle"] == "uniform_denial"
        else "scope_not_authorized"
    )
    if not matrix.get("tenant_workspace_enforced"):
        return _hidden(item, scope_reason)
    if _scope_key(scope) != _scope_key(_principal_scope(principal)):
        return _hidden(item, scope_reason)
    roles = set(principal.get("roles", [])) & ACTIVE_ROLES
    if not roles:
        return _hidden(item, "no_active_role")
    if principal.get("actor_type") not in matrix["allowed_subject_types"]:
        return _hidden(item, "subject_type_not_allowed")
    if purpose not in matrix["purposes"]:
        return _hidden(item, "purpose_not_allowed")
    held = set(principal.get("capabilities", []))
    if not set(item.required_capabilities) <= held:
        return _hidden(item, "capability_required")
    if item.action not in READ_ACTIONS and roles <= AUDITOR_ROLES:
        return _hidden(item, "role_read_only")
    return item


def navigation(
    principal: dict,
    interfaces: Iterable[dict],
    *,
    purpose: str = "business",
    target_scope: dict | None = None,
) -> tuple[NavItem, ...]:
    """Every candidate entry with its decision (visible AND hidden)."""
    return tuple(
        page_visibility(
            principal,
            interface,
            purpose=purpose,
            target_scope=target_scope,
        )
        for interface in interfaces
    )


def visible_navigation(
    principal: dict,
    interfaces: Iterable[dict],
    *,
    purpose: str = "business",
    target_scope: dict | None = None,
) -> tuple[NavItem, ...]:
    """Only the entries this principal may see, in catalog order."""
    return tuple(
        item
        for item in navigation(
            principal,
            interfaces,
            purpose=purpose,
            target_scope=target_scope,
        )
        if item.visible
    )


def navigation_for_session(
    session: Session,
    snapshot: ContractSnapshot,
    *,
    purpose: str = "business",
) -> tuple[NavItem, ...]:
    """Navigate a pinned snapshot with an authenticated session."""
    return visible_navigation(
        session.principal,
        snapshot.interfaces,
        purpose=purpose,
        target_scope=session.scope,
    )
