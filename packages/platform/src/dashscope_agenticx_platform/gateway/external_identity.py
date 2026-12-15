# -*- coding: utf-8 -*-
"""T08 external execution identity / data-proxy enforcement (M3-A).

A shared service credential never widens a low-privilege employee's read: the
connector must enforce the CURRENT employee's object/row/column/purpose
limits, and unknown ACL / unverifiable delegation / unprovable proxy filtering
is rejected — never falling back to an admin account (admin_fallback is
structurally false). HTTP 200 never proves the current employee may read the
returned content. Authorization evidence freshness is re-checked at every
dispatch/retrieval/resume; a non-updated platform epoch alone is never
sufficient.

In-memory deterministic enforcement; real IdP/source-ACL authorities and online
re-verification are deferred to infra provisioning.
"""

from __future__ import annotations

from .errors import IdentityDenied


class ExternalIdentityEnforcer:
    """Fail-closed external identity / delegated-read enforcement."""

    def authorize(
        self,
        auth_profile: dict,
        binding: dict,
        *,
        action: str,
        purpose: str,
        evidence_fresh: bool = True,
        requested_scope: list[str] | None = None,
    ) -> bool:
        if auth_profile.get("admin_fallback", False):
            raise IdentityDenied("admin fallback is structurally forbidden")
        if auth_profile["status"] != "active":
            raise IdentityDenied(f"auth profile {auth_profile['status']}")
        if binding["status"] != "active":
            raise IdentityDenied(f"connection {binding['status']}")
        if not evidence_fresh:
            raise IdentityDenied("authorization evidence stale; re-verify")
        mode = binding["auth_mode"]
        if (
            mode == "delegated_user"
            and not auth_profile["delegation_verified"]
        ):
            raise IdentityDenied("delegation unverified at source")
        if mode in ("service_scoped", "authorized_proxy"):
            if not auth_profile["source_acl_enforced"]:
                raise IdentityDenied(
                    "unknown source ACL; never admin fallback",
                )
        if action not in binding["allowed_operations"]:
            raise IdentityDenied(f"action {action} not in whitelist")
        allowed = set(binding["allowed_resource_scope"])
        if requested_scope is not None and not set(requested_scope) <= allowed:
            raise IdentityDenied(
                "low-privilege subject cannot widen read scope",
            )
        if purpose not in binding.get("allowed_purposes", [purpose]):
            raise IdentityDenied(f"purpose {purpose} not allowed")
        return True
