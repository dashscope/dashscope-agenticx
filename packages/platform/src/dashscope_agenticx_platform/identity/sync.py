# -*- coding: utf-8 -*-
"""Trusted IdP synchronizer + authorization freshness (I09, real source).

Pulls the real identity source (Keycloak admin API) and writes, per actor, the
identity (PgIdentityStore) AND a verifiable authorization-evidence record
(PgAuthorizationEvidenceStore: subject_ref + source_revision + observed_at /
valid_until). A measured stale window (``AuthorizationFreshnessProfile``)
bounds reliance: authorization without fresh evidence is NEVER infinitely
valid -- missing / expired / revoked evidence fails closed. When the IdP
disables or departs an actor, the synchronizer bumps the scope revocation epoch
(PgRevocationAuthority) so in-flight grants fail at their next use, and flips
the evidence to REVOKED (plan §6.1.1 / DR01).

Infra-dependent: requires ``httpx`` + the async PG adapters. The synchronizer
holds no secrets; evidence carries references and timestamps only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

import httpx

_REQUIRED_ATTRS = ("deployment_id", "tenant_id", "workspace_id", "actor_type")


def _attr(attrs: dict, name: str) -> str | None:
    # Keycloak admin API returns user attributes as multi-valued lists.
    value = attrs.get(name)
    if isinstance(value, list):
        return value[0] if value else None
    return value


@dataclass(frozen=True)
class AuthorizationFreshnessProfile:
    """Approved, measured stale window for an identity/ACL authority."""

    authority: str
    mode: str
    max_auth_staleness_seconds: int

    def __post_init__(self) -> None:
        if self.max_auth_staleness_seconds <= 0:
            raise ValueError("a measured, positive stale window is required")
        if self.mode not in ("poll", "event", "online"):
            raise ValueError("mode must be poll/event/online")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class IdpSynchronizer:
    """Sync the real IdP into the identity + evidence authority."""

    def __init__(
        self,
        identity_store,
        evidence_store,
        epoch_authority,
        *,
        admin_base: str,
        realm: str,
        admin_token_provider: Callable[[], Awaitable[str]],
        profile: AuthorizationFreshnessProfile,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._identities = identity_store
        self._evidence = evidence_store
        self._epoch = epoch_authority
        self._admin_base = admin_base.rstrip("/")
        self._realm = realm
        self._token_provider = admin_token_provider
        self._profile = profile
        self._client = client
        self._cursor = 0

    @property
    def issuer_ref(self) -> str:
        return f"{self._admin_base}/realms/{self._realm}"

    async def _users(self) -> list[dict]:
        owns = self._client is None
        client = self._client or httpx.AsyncClient(timeout=30)
        try:
            token = await self._token_provider()
            resp = await client.get(
                f"{self._admin_base}/admin/realms/{self._realm}/users",
                headers={"Authorization": f"Bearer {token}"},
                params={"max": 1000},
            )
            resp.raise_for_status()
            return resp.json()
        finally:
            if owns:
                await client.aclose()

    async def sync(self) -> dict:
        """Pull source; upsert identity/evidence; revoke disabled actors."""
        self._cursor += 1
        observed = _now()
        valid_until = observed + timedelta(
            seconds=self._profile.max_auth_staleness_seconds,
        )
        synced: list[str] = []
        revoked: list[str] = []
        for user in await self._users():
            attrs = user.get("attributes") or {}
            if any(not _attr(attrs, a) for a in _REQUIRED_ATTRS):
                continue
            scope = {a: _attr(attrs, a) for a in _REQUIRED_ATTRS[:3]}
            actor_id = user["username"]
            subject_ref = user["id"]
            enabled = bool(user.get("enabled", True))
            await self._identities.put_identity(
                scope,
                {
                    **scope,
                    "actor_id": actor_id,
                    "actor_type": _attr(attrs, "actor_type"),
                    "issuer_ref": self.issuer_ref,
                    "subject_ref": subject_ref,
                    "status": "ACTIVE" if enabled else "DISABLED",
                },
            )
            if enabled:
                await self._evidence.record(
                    scope,
                    {
                        **scope,
                        "actor_id": actor_id,
                        "subject_ref": subject_ref,
                        "source_revision": self._cursor,
                        "observed_at": observed,
                        "valid_until": valid_until,
                        "status": "ACTIVE",
                    },
                )
                synced.append(actor_id)
            else:
                # IdP disable/departure: bump epoch + revoke evidence.
                await self._epoch.revoke(scope)
                await self._evidence.revoke(scope, actor_id)
                revoked.append(actor_id)
        return {
            "source_revision": self._cursor,
            "observed_at": observed,
            "synced": synced,
            "revoked": revoked,
        }

    async def is_authorized(
        self,
        scope: dict,
        actor_id: str,
        now: datetime | None = None,
    ) -> bool:
        """Fail-closed freshness check against the measured stale window."""
        ev = await self._evidence.get(scope, actor_id)
        if ev is None or ev["status"] != "ACTIVE":
            return False
        moment = now or _now()
        return ev["observed_at"] <= moment <= ev["valid_until"]
