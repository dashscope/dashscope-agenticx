# -*- coding: utf-8 -*-
"""Real OIDC token verification (I01) against a provisioned IdP (Keycloak).

Verifies access-token signature (JWKS), issuer, audience and expiry with
``joserfc`` (the non-deprecated JOSE library shipped transitively via Authlib),
then maps the verified claims to an acting principal that feeds ``app.*`` for
RLS (see :mod:`..db.pg`). Human vs service attribution comes from the verified
``actor_type`` claim — a service principal can never masquerade as a human.

Infra-dependent: importing this module requires ``joserfc`` and ``httpx``. No
token is trusted before signature + iss + aud + exp all pass; any
failure raises
:class:`OidcVerificationError` (fail-closed).
"""

from __future__ import annotations

import time

import httpx
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from joserfc.jwt import JWTClaimsRegistry

from ..contracts.errors import ContractError


class OidcVerificationError(ContractError):
    """A token failed signature/iss/aud/exp verification or attribution."""

    code = "oidc_verification_failed"


class OidcVerifier:
    """Verify IdP access tokens and derive the acting principal."""

    def __init__(
        self,
        issuer: str,
        audience: str,
        *,
        algorithms: tuple[str, ...] = ("RS256",),
        # Tolerate IdP/host clock skew so a freshly issued token is not
        # rejected as "issued in the future" (joserfc validates iat).
        leeway: int = 30,
        now: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._issuer = issuer.rstrip("/")
        self._audience = audience
        self._algorithms = list(algorithms)
        self._leeway = leeway
        self._now = now
        self._client = client
        self._keyset: KeySet | None = None

    async def _jwks(self) -> KeySet:
        if self._keyset is not None:
            return self._keyset
        owns = self._client is None
        client = self._client or httpx.AsyncClient(timeout=15)
        try:
            disc = await client.get(
                f"{self._issuer}/.well-known/openid-configuration",
            )
            disc.raise_for_status()
            jwks_uri = disc.json()["jwks_uri"]
            resp = await client.get(jwks_uri)
            resp.raise_for_status()
            self._keyset = KeySet.import_key_set(resp.json())
        finally:
            if owns:
                await client.aclose()
        return self._keyset

    async def verify(self, token: str) -> dict:
        """Return verified claims, or raise :class:`OidcVerificationError`."""
        try:
            keyset = await self._jwks()
            decoded = jwt.decode(
                token,
                keyset,
                algorithms=self._algorithms,
            )
            registry = JWTClaimsRegistry(
                now=self._now if self._now is not None else int(time.time()),
                leeway=self._leeway,
                iss={"essential": True, "value": self._issuer},
                aud={"essential": True, "value": self._audience},
                exp={"essential": True},
            )
            registry.validate(decoded.claims)
        except JoseError as exc:
            detail = getattr(exc, "description", None) or str(exc)
            raise OidcVerificationError(
                f"token rejected: {exc.__class__.__name__}: {detail}",
            ) from exc
        except httpx.HTTPError as exc:
            raise OidcVerificationError(
                "cannot reach IdP JWKS; fail-closed",
            ) from exc
        return dict(decoded.claims)

    def principal(self, claims: dict) -> dict:
        """Map verified claims to a principal; attribution is fail-closed."""
        actor_type = claims.get("actor_type")
        if actor_type not in ("human", "service"):
            raise OidcVerificationError(
                "missing or invalid actor_type claim",
            )
        for field in ("deployment_id", "tenant_id", "workspace_id"):
            if not claims.get(field):
                raise OidcVerificationError(f"missing {field} claim")
        subject = claims.get("sub")
        if not subject:
            raise OidcVerificationError("missing sub claim")
        actor_id = claims.get("preferred_username") or subject
        return {
            "deployment_id": claims["deployment_id"],
            "tenant_id": claims["tenant_id"],
            "workspace_id": claims["workspace_id"],
            "actor_id": actor_id,
            "actor_type": actor_type,
            "issuer_ref": claims.get("iss", self._issuer),
            "subject_ref": subject,
            "platform_admin": claims.get("platform_admin") in ("true", True),
        }
