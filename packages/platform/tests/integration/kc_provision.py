# -*- coding: utf-8 -*-
"""Idempotent local Keycloak provisioning for the I01 integration proof.

Targets the dev Keycloak container (admin/admin on the master realm). Creates
realm ``agenticx``, a confidential human client (``agenticx-platform``, direct
access grants) and a confidential service client (``agenticx-svc-a``, client
credentials), audience + attribute/hardcoded claim mappers, and two human users
(alice@t-a, bob@t-b). Safe to re-run.

Keycloak 26 notes baked in here:
- Unmanaged user attributes are dropped unless the realm user-profile policy is
  ENABLED, so tenant/workspace/actor_type attributes would silently vanish.
- A partial PUT to /users/{id} clears omitted fields (email/requiredActions),
  which re-triggers "Account is not fully set up"; always send the full rep.
"""

from __future__ import annotations

import httpx

DEP = "dep-1"
API_CLIENT = "agenticx-platform"
SVC_CLIENT = "agenticx-svc-a"
AUDIENCE = "agenticx-platform"
HUMAN_PASSWORD = "alice-pass-123"
BOB_PASSWORD = "bob-pass-123"
ROLE_PASSWORD = "role-pass-123"


def _admin_token(c: httpx.Client, base: str) -> str:
    r = c.post(
        f"{base}/realms/master/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": "admin",
            "password": "admin",
        },
    )
    r.raise_for_status()
    return r.json()["access_token"]


def _client_uuid(c, h, base, realm, cid):
    items = c.get(
        f"{base}/admin/realms/{realm}/clients",
        headers=h,
        params={"clientId": cid},
    ).json()
    return items[0]["id"] if items else None


def _ensure_client(c, h, base, realm, cid, *, direct, service):
    uuid = _client_uuid(c, h, base, realm, cid)
    payload = {
        "clientId": cid,
        "enabled": True,
        "publicClient": False,
        "standardFlowEnabled": False,
        "directAccessGrantsEnabled": direct,
        "serviceAccountsEnabled": service,
        "clientAuthenticatorType": "client-secret",
    }
    if uuid:
        c.put(
            f"{base}/admin/realms/{realm}/clients/{uuid}",
            headers=h,
            json=payload,
        ).raise_for_status()
    else:
        r = c.post(
            f"{base}/admin/realms/{realm}/clients",
            headers=h,
            json=payload,
        )
        assert r.status_code in (201, 409), r.text
        uuid = _client_uuid(c, h, base, realm, cid)
    secret = c.get(
        f"{base}/admin/realms/{realm}/clients/{uuid}/client-secret",
        headers=h,
    ).json()["value"]
    return uuid, secret


def _add_mapper(c, h, base, realm, uuid, mapper):
    r = c.post(
        f"{base}/admin/realms/{realm}/clients/{uuid}/protocol-mappers/models",
        headers=h,
        json=mapper,
    )
    assert r.status_code in (201, 409), r.text


def _audience_mapper(name, aud):
    return {
        "name": name,
        "protocol": "openid-connect",
        "protocolMapper": "oidc-audience-mapper",
        "config": {
            "included.client.audience": aud,
            "id.token.claim": "false",
            "access.token.claim": "true",
        },
    }


def _user_attr_mapper(attr):
    return {
        "name": attr,
        "protocol": "openid-connect",
        "protocolMapper": "oidc-usermodel-attribute-mapper",
        "config": {
            "user.attribute": attr,
            "claim.name": attr,
            "jsonType.label": "String",
            "id.token.claim": "false",
            "access.token.claim": "true",
            "userinfo.token.claim": "true",
        },
    }


def _hardcoded_mapper(claim, value):
    return {
        "name": f"hardcoded-{claim}",
        "protocol": "openid-connect",
        "protocolMapper": "oidc-hardcoded-claim-mapper",
        "config": {
            "claim.name": claim,
            "claim.value": value,
            "jsonType.label": "String",
            "id.token.claim": "false",
            "access.token.claim": "true",
        },
    }


def _ensure_user(
    c,
    h,
    base,
    realm,
    username,
    tenant,
    workspace,
    password,
    extra_attrs=None,
):
    items = c.get(
        f"{base}/admin/realms/{realm}/users",
        headers=h,
        params={"username": username, "exact": "true"},
    ).json()
    attributes = {
        "deployment_id": DEP,
        "tenant_id": tenant,
        "workspace_id": workspace,
        "actor_type": "human",
    }
    attributes.update(extra_attrs or {})
    rep = {
        "username": username,
        "enabled": True,
        "email": f"{username}@example.com",
        "emailVerified": True,
        "firstName": username.capitalize(),
        "lastName": "Test",
        "requiredActions": [],
        "attributes": attributes,
        "credentials": [
            {"type": "password", "value": password, "temporary": False},
        ],
    }
    if items:
        c.put(
            f"{base}/admin/realms/{realm}/users/{items[0]['id']}",
            headers=h,
            json=rep,
        ).raise_for_status()
    else:
        r = c.post(f"{base}/admin/realms/{realm}/users", headers=h, json=rep)
        assert r.status_code in (201, 409), r.text


def provision(base: str, realm: str = "agenticx") -> dict:
    """Provision (idempotently) and return the integration config."""
    with httpx.Client(timeout=30) as c:
        h = {"Authorization": f"Bearer {_admin_token(c, base)}"}
        if c.get(f"{base}/admin/realms/{realm}", headers=h).status_code != 200:
            r = c.post(
                f"{base}/admin/realms",
                headers=h,
                json={
                    "realm": realm,
                    "enabled": True,
                    "accessTokenLifespan": 300,
                    "sslRequired": "none",
                },
            )
            assert r.status_code in (201, 409), r.text
        c.put(
            f"{base}/admin/realms/{realm}/users/profile",
            headers=h,
            json={"unmanagedAttributePolicy": "ENABLED"},
        ).raise_for_status()

        api_uuid, api_secret = _ensure_client(
            c,
            h,
            base,
            realm,
            API_CLIENT,
            direct=True,
            service=False,
        )
        _add_mapper(
            c,
            h,
            base,
            realm,
            api_uuid,
            _audience_mapper("aud", AUDIENCE),
        )
        for attr in (
            "deployment_id",
            "tenant_id",
            "workspace_id",
            "actor_type",
            "platform_admin",
        ):
            _add_mapper(c, h, base, realm, api_uuid, _user_attr_mapper(attr))

        svc_uuid, svc_secret = _ensure_client(
            c,
            h,
            base,
            realm,
            SVC_CLIENT,
            direct=False,
            service=True,
        )
        _add_mapper(
            c,
            h,
            base,
            realm,
            svc_uuid,
            _audience_mapper("aud", AUDIENCE),
        )
        _add_mapper(
            c,
            h,
            base,
            realm,
            svc_uuid,
            _hardcoded_mapper("actor_type", "service"),
        )
        _add_mapper(
            c,
            h,
            base,
            realm,
            svc_uuid,
            _hardcoded_mapper("deployment_id", DEP),
        )
        _add_mapper(
            c,
            h,
            base,
            realm,
            svc_uuid,
            _hardcoded_mapper("tenant_id", "t-a"),
        )
        _add_mapper(
            c,
            h,
            base,
            realm,
            svc_uuid,
            _hardcoded_mapper("workspace_id", "ws-a1"),
        )

        _ensure_user(
            c,
            h,
            base,
            realm,
            "alice",
            "t-a",
            "ws-a1",
            HUMAN_PASSWORD,
        )
        _ensure_user(c, h, base, realm, "bob", "t-b", "ws-b1", BOB_PASSWORD)
        # I02 admin-role users: member, auditor (VIEWER), platform admin.
        _ensure_user(c, h, base, realm, "carol", "t-a", "ws-a1", ROLE_PASSWORD)
        _ensure_user(c, h, base, realm, "dave", "t-a", "ws-a1", ROLE_PASSWORD)
        _ensure_user(
            c,
            h,
            base,
            realm,
            "root",
            "t-a",
            "ws-a1",
            ROLE_PASSWORD,
            extra_attrs={"platform_admin": "true"},
        )

    return {
        "issuer": f"{base}/realms/{realm}",
        "audience": AUDIENCE,
        "api_client_id": API_CLIENT,
        "api_client_secret": api_secret,
        "svc_client_id": SVC_CLIENT,
        "svc_client_secret": svc_secret,
        "alice_password": HUMAN_PASSWORD,
        "bob_password": BOB_PASSWORD,
        "carol_password": ROLE_PASSWORD,
        "dave_password": ROLE_PASSWORD,
        "root_password": ROLE_PASSWORD,
        "token_url": f"{base}/realms/{realm}/protocol/openid-connect/token",
    }
