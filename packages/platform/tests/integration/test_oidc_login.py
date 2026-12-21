# -*- coding: utf-8 -*-
"""Real Keycloak OIDC login + verification proof (gate I01 / M2 IdP exit).

Runs against a provisioned dev Keycloak. Proves real human (password grant) and
service (client_credentials) login, iss/aud/sig/exp verification, human-vs-
service attribution, cross-tenant token separation, and fail-closed
rejection of wrong-audience / expired / tampered / cross-realm tokens and an
unreachable IdP.

Skips when ``AGENTICX_TEST_OIDC_BASE`` is unset (no IdP in CI).
"""

from __future__ import annotations

import time

import httpx
import pytest

from dashscope_agenticx_platform.identity.oidc import (
    OidcVerificationError,
    OidcVerifier,
)


async def _human_token(cfg, username, password):
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(
            cfg["token_url"],
            data={
                "grant_type": "password",
                "client_id": cfg["api_client_id"],
                "client_secret": cfg["api_client_secret"],
                "username": username,
                "password": password,
            },
        )
        r.raise_for_status()
        return r.json()["access_token"]


async def _service_token(cfg):
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(
            cfg["token_url"],
            data={
                "grant_type": "client_credentials",
                "client_id": cfg["svc_client_id"],
                "client_secret": cfg["svc_client_secret"],
            },
        )
        r.raise_for_status()
        return r.json()["access_token"]


def _verifier(cfg, **kw):
    return OidcVerifier(cfg["issuer"], cfg["audience"], **kw)


async def test_human_login_verified_and_attributed(oidc_config):
    cfg = oidc_config
    token = await _human_token(cfg, "alice", cfg["alice_password"])
    verifier = _verifier(cfg)
    claims = await verifier.verify(token)
    principal = verifier.principal(claims)
    assert principal["actor_type"] == "human"
    assert principal["actor_id"] == "alice"
    assert principal["tenant_id"] == "t-a"
    assert principal["workspace_id"] == "ws-a1"
    assert principal["deployment_id"] == "dep-1"
    assert principal["issuer_ref"] == cfg["issuer"]
    assert principal["subject_ref"] == claims["sub"]


async def test_service_login_verified_and_attributed(oidc_config):
    cfg = oidc_config
    token = await _service_token(cfg)
    verifier = _verifier(cfg)
    claims = await verifier.verify(token)
    principal = verifier.principal(claims)
    assert principal["actor_type"] == "service"
    assert principal["tenant_id"] == "t-a"
    # A service principal never carries a human attribution.
    assert principal["actor_type"] != "human"


async def test_cross_tenant_tokens_are_distinct(oidc_config):
    cfg = oidc_config
    verifier = _verifier(cfg)
    alice = verifier.principal(
        await verifier.verify(
            await _human_token(cfg, "alice", cfg["alice_password"]),
        ),
    )
    bob = verifier.principal(
        await verifier.verify(
            await _human_token(cfg, "bob", cfg["bob_password"]),
        ),
    )
    assert alice["tenant_id"] == "t-a"
    assert bob["tenant_id"] == "t-b"
    assert alice["subject_ref"] != bob["subject_ref"]


async def test_wrong_audience_rejected(oidc_config):
    cfg = oidc_config
    token = await _human_token(cfg, "alice", cfg["alice_password"])
    verifier = OidcVerifier(cfg["issuer"], "not-the-audience")
    with pytest.raises(OidcVerificationError):
        await verifier.verify(token)


async def test_expired_token_rejected(oidc_config):
    cfg = oidc_config
    token = await _human_token(cfg, "alice", cfg["alice_password"])
    # Push the validation clock far past exp to exercise the expiry path.
    verifier = _verifier(cfg, now=int(time.time()) + 10**9)
    with pytest.raises(OidcVerificationError):
        await verifier.verify(token)


async def test_tampered_signature_rejected(oidc_config):
    cfg = oidc_config
    token = await _human_token(cfg, "alice", cfg["alice_password"])
    header, payload, signature = token.split(".")
    flipped = "A" if payload[0] != "A" else "B"
    tampered = f"{header}.{flipped}{payload[1:]}.{signature}"
    verifier = _verifier(cfg)
    with pytest.raises(OidcVerificationError):
        await verifier.verify(tampered)


async def test_cross_realm_token_rejected(oidc_config):
    cfg = oidc_config
    token = await _human_token(cfg, "alice", cfg["alice_password"])
    # Verify an agenticx-realm token against the master realm: key id/issuer
    # differ, so it must be rejected (no cross-realm trust).
    base = cfg["issuer"].rsplit("/realms/", 1)[0]
    verifier = OidcVerifier(f"{base}/realms/master", cfg["audience"])
    with pytest.raises(OidcVerificationError):
        await verifier.verify(token)


async def test_unreachable_idp_fails_closed(oidc_config):
    cfg = oidc_config
    token = await _human_token(cfg, "alice", cfg["alice_password"])
    verifier = OidcVerifier(
        "http://127.0.0.1:1/realms/agenticx",
        cfg["audience"],
    )
    with pytest.raises(OidcVerificationError):
        await verifier.verify(token)


async def test_principal_requires_attribution(oidc_config):
    verifier = _verifier(oidc_config)
    with pytest.raises(OidcVerificationError):
        verifier.principal({"sub": "x"})
    with pytest.raises(OidcVerificationError):
        verifier.principal(
            {
                "sub": "x",
                "actor_type": "service",
                "deployment_id": "dep-1",
                "tenant_id": "t-a",
            },
        )
