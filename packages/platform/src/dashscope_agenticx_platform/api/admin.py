# -*- coding: utf-8 -*-
"""I02 admin management API (FastAPI) over the real PG identity stores.

Every route verifies the OIDC bearer token (OidcVerifier) into a principal,
then runs the AdminAuthorizer privilege model BEFORE touching the stores:
platform admin alone creates tenants, tenant admins manage members within
their own tenant, members cannot escalate, auditors (VIEWER) are read-only,
and cross-tenant admin is denied. Verification failure -> 401; authorization
or scope failure -> 403. The API never returns credential plaintext
(identities carry refs only).

Infra-dependent: requires fastapi + the async PG adapters + OidcVerifier.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ..identity.admin_authz import AdminDenied
from ..identity.oidc import OidcVerificationError
from ..identity.stores import ScopeViolation


def create_admin_app(
    *,
    verifier,
    authorizer,
    tenancy,
    identity,
    membership,
) -> FastAPI:
    app = FastAPI(title="AgenticX Admin API")

    async def _principal(request: Request) -> dict:
        header = request.headers.get("authorization", "")
        token = header.removeprefix("Bearer ").strip()
        if not token:
            raise OidcVerificationError("missing bearer token")
        claims = await verifier.verify(token)
        return verifier.principal(claims)

    @app.exception_handler(OidcVerificationError)
    async def _unauth(_request: Request, _exc: OidcVerificationError):
        return JSONResponse({"error": "unauthenticated"}, status_code=401)

    @app.exception_handler(AdminDenied)
    async def _forbidden(_request: Request, exc: AdminDenied):
        return JSONResponse({"error": "forbidden", "reason": str(exc)}, 403)

    @app.exception_handler(ScopeViolation)
    async def _scope(_request: Request, exc: ScopeViolation):
        return JSONResponse({"error": "forbidden", "reason": str(exc)}, 403)

    @app.get("/healthz")
    async def health():
        """Liveness only: the process answers. Not a readiness proof — it
        touches no database and no IdP, so it never says the API can serve
        admin traffic."""
        return {"status": "ok"}

    @app.post("/admin/tenants")
    async def create_tenant(request: Request):
        principal = await _principal(request)
        await authorizer.authorize(principal, "tenant:create")
        body = await request.json()
        scope = {
            "deployment_id": principal["deployment_id"],
            "tenant_id": body["tenant_id"],
        }
        record = {
            **scope,
            "display_name": body.get("display_name", body["tenant_id"]),
            "status": "ACTIVE",
        }
        return await tenancy.create_tenant(scope, record)

    @app.post("/admin/memberships")
    async def grant_membership(request: Request):
        principal = await _principal(request)
        body = await request.json()
        workspace_id = body["workspace_id"]
        await authorizer.authorize(
            principal,
            "membership:grant",
            target_tenant=principal["tenant_id"],
            target_workspace=workspace_id,
            grant_role=body.get("role", "MEMBER"),
        )
        scope = {
            "deployment_id": principal["deployment_id"],
            "tenant_id": principal["tenant_id"],
            "workspace_id": workspace_id,
        }
        record = {
            **scope,
            "actor_id": body["actor_id"],
            "role": body.get("role", "MEMBER"),
            "status": "ACTIVE",
        }
        return await membership.grant_membership(scope, record)

    @app.get("/admin/identities")
    async def list_identities(request: Request, workspace_id: str):
        principal = await _principal(request)
        await authorizer.authorize(
            principal,
            "identity:read",
            target_tenant=principal["tenant_id"],
            target_workspace=workspace_id,
        )
        scope = {
            "deployment_id": principal["deployment_id"],
            "tenant_id": principal["tenant_id"],
            "workspace_id": workspace_id,
        }
        return await identity.list_identities(scope)

    return app
