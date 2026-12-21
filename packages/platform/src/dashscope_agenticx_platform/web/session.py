# -*- coding: utf-8 -*-
"""UI-C01/C02 — trusted auth session + tenant/workspace context (M8).

The acting subject/service identity comes from TRUSTED authentication claims
only (verified IdP/mTLS/gateway). A browser- or model-supplied tenant/actor/
role/capability is rejected, never merged; the remote ``default`` tenant
string can never enter the deployment scope.

Credentials never leave the trusted side: no token in a URL or log record,
and no API key in any browser payload. Pure logic — no IdP call, no HTTP
server, no database driver.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlencode

from ..assets.contribution import redact, scan_sensitive
from ..repositories.base import _now
from .dto import ActorRef, Scope, WebRejected, content_digest

DEFAULT_TENANT = "default"
TRUSTED_SOURCES = frozenset({"idp", "oidc", "mtls", "gateway"})
CREDENTIAL_FIELDS = frozenset(
    {
        "token",
        "access_token",
        "id_token",
        "refresh_token",
        "api_key",
        "apikey",
        "authorization",
        "secret",
        "password",
        "private_key",
        "credential",
        "credentials",
    },
)
_IDENTITY_REQUEST_FIELDS = frozenset(
    {
        "deployment_id",
        "tenant_id",
        "workspace_id",
        "actor_id",
        "actor_type",
        "subject",
        "sub",
        "roles",
        "capabilities",
        "platform_admin",
        "service_identity_ref",
    },
)
_REDACTED = "[REDACTED]"
_REQUIRED_CLAIMS = (
    "deployment_id",
    "tenant_id",
    "workspace_id",
    "actor_type",
)


@dataclass(frozen=True)
class Session:
    """An authenticated acting context. Carries references, never secrets."""

    session_id: str
    principal: dict
    scope: dict
    actor: dict
    roles: tuple[str, ...]
    capabilities: frozenset[str]
    issued_at: str
    expires_at: str | None = None

    @property
    def actor_type(self) -> str:
        return self.actor["actor_type"]

    @property
    def platform_admin(self) -> bool:
        return bool(self.principal.get("platform_admin"))

    def browser_view(self) -> dict[str, Any]:
        """Non-sensitive session summary safe to ship to the browser."""
        return {
            "session_id": self.session_id,
            "scope": dict(self.scope),
            "actor_id": self.actor["actor_id"],
            "actor_type": self.actor["actor_type"],
            "roles": list(self.roles),
            "capabilities": sorted(self.capabilities),
            "expires_at": self.expires_at,
        }


def _credential_paths(payload: Any, prefix: str = "") -> list[str]:
    """Field paths holding credentials (codes only, never the secret)."""
    found: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if str(key).lower() in CREDENTIAL_FIELDS:
                found.append(path)
            found.extend(_credential_paths(value, path))
    elif isinstance(payload, (list, tuple)):
        for index, value in enumerate(payload):
            found.extend(_credential_paths(value, f"{prefix}[{index}]"))
    elif isinstance(payload, str):
        if scan_sensitive(payload):
            found.append(prefix or "value")
    return found


def resolve_tenant(tenant_id: str, *, remote: bool) -> str:
    """The deployment default tenant is local-only; remote strings fail."""
    if not tenant_id:
        raise WebRejected("missing_tenant_claim")
    if remote and tenant_id == DEFAULT_TENANT:
        raise WebRejected("remote_default_tenant_rejected")
    return tenant_id


def establish_session(
    claims: dict,
    *,
    verified: bool,
    source: str = "idp",
    remote: bool = False,
    request: dict | None = None,
    session_id: str | None = None,
    expires_at: str | None = None,
    now: str | None = None,
) -> Session:
    """Build a session from TRUSTED claims only (fail-closed).

    ``request`` is the untrusted browser/model context: any identity,
    role or capability it tries to supply is rejected outright.
    """
    if not verified:
        raise WebRejected("untrusted_auth_claims")
    if source not in TRUSTED_SOURCES:
        raise WebRejected("untrusted_identity_source")
    supplied = sorted(_IDENTITY_REQUEST_FIELDS & set(request or {}))
    if supplied:
        raise WebRejected("client_supplied_identity_rejected")
    for claim in _REQUIRED_CLAIMS:
        if not claims.get(claim):
            raise WebRejected("missing_identity_claim")
    actor_type = claims["actor_type"]
    if actor_type not in {"human", "service"}:
        raise WebRejected("unsupported_actor_type")
    actor_id = claims.get("preferred_username") or claims.get("sub")
    if not actor_id:
        raise WebRejected("missing_subject_claim")
    if actor_type == "service" and not claims.get("service_identity_ref"):
        raise WebRejected("service_identity_required")
    tenant_id = resolve_tenant(claims["tenant_id"], remote=remote)
    scope = Scope(
        deployment_id=claims["deployment_id"],
        tenant_id=tenant_id,
        workspace_id=claims["workspace_id"],
    )
    actor = ActorRef(
        actor_id=actor_id,
        actor_type=actor_type,
        execution_identity=claims.get("execution_identity"),
    )
    principal = {
        **scope.to_dict(),
        "actor_id": actor.actor_id,
        "actor_type": actor.actor_type,
        "execution_identity": actor.execution_identity,
        "subject_ref": claims.get("sub") or actor_id,
        "issuer_ref": claims.get("iss") or source,
        "platform_admin": claims.get("platform_admin") in (True, "true"),
        "roles": sorted(set(claims.get("roles", []))),
        "capabilities": sorted(set(claims.get("capabilities", []))),
        "workspaces": sorted(set(claims.get("workspaces", []))),
        "service_identity_ref": claims.get("service_identity_ref"),
    }
    issued = now or _now()
    sid = (
        session_id
        or "sess-"
        + content_digest(
            {"principal": principal, "issued_at": issued},
        )[:16]
    )
    return Session(
        session_id=sid,
        principal=principal,
        scope=scope.to_dict(),
        actor=actor.to_dict(),
        roles=tuple(principal["roles"]),
        capabilities=frozenset(principal["capabilities"]),
        issued_at=issued,
        expires_at=expires_at,
    )


def switch_workspace(session: Session, workspace_id: str) -> Session:
    """Switch inside the SAME tenant, to an entitled workspace only."""
    if workspace_id == session.scope["workspace_id"]:
        return session
    if workspace_id not in session.principal.get("workspaces", []):
        raise WebRejected("workspace_not_entitled")
    scope = {**session.scope, "workspace_id": workspace_id}
    principal = {**session.principal, "workspace_id": workspace_id}
    return replace(session, scope=scope, principal=principal)


def switch_tenant(session: Session, tenant_id: str) -> Session:
    """Cross-tenant context is never granted by a session switch."""
    if tenant_id != session.scope["tenant_id"]:
        raise WebRejected("cross_tenant_context_rejected")
    return session


def safe_url(path: str, params: dict | None = None) -> str:
    """Build a URL that can never carry a token/credential."""
    query = dict(params or {})
    for key in query:
        if str(key).lower() in CREDENTIAL_FIELDS:
            raise WebRejected("token_in_url")
    url = f"{path}?{urlencode(query)}" if query else path
    if scan_sensitive(url) or _credential_paths(query):
        raise WebRejected("credential_in_url")
    return url


def redact_log(entry: dict) -> dict:
    """A log record with every credential removed/redacted (no token)."""
    out: dict[str, Any] = {}
    for key, value in entry.items():
        if str(key).lower() in CREDENTIAL_FIELDS:
            out[key] = _REDACTED
        elif isinstance(value, str):
            out[key] = redact(value)
        elif isinstance(value, dict):
            out[key] = redact_log(value)
        else:
            out[key] = value
    return out


def guard_browser_payload(payload: Any) -> None:
    """Raise when a payload would ship an API key/token to the browser."""
    if _credential_paths(payload):
        raise WebRejected("api_key_to_browser")


def redact_for_browser(payload: dict) -> dict:
    """Strip credential fields and redact secret-looking strings."""
    out: dict[str, Any] = {}
    for key, value in payload.items():
        if str(key).lower() in CREDENTIAL_FIELDS:
            continue
        if isinstance(value, dict):
            out[key] = redact_for_browser(value)
        elif isinstance(value, str):
            out[key] = redact(value)
        else:
            out[key] = value
    return out


def guard_session_claims(claims: dict) -> None:
    """Trusted claims must themselves not smuggle a raw credential."""
    if _credential_paths(claims):
        raise WebRejected("credential_in_auth_claims")
