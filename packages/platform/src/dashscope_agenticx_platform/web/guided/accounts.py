# -*- coding: utf-8 -*-
"""Demo account matrix + trusted claims construction (local preview only).

Roles/capabilities are server-authored demo claims (source="gateway"); the
browser never supplies identity. ``demo_developer`` is a demo persona marker
in the demo_* namespace, NOT a frozen independent capability; production IdP
group mapping belongs to the customer-pilot batch.
"""

from __future__ import annotations

from dataclasses import dataclass

DEMO_PERSONA = "demo_developer"
GUIDED_TENANTS = ("north", "south")
WORKER_ID = "guided-worker"
WORKER_IDENTITY_REF = "identity://guided-worker"


@dataclass(frozen=True)
class DemoAccount:
    username: str
    tenant_id: str
    persona: str
    roles: tuple[str, ...]
    capabilities: tuple[str, ...]


_PERSONAS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("employee", "MEMBER", ()),
    ("employee2", "MEMBER", ()),
    ("approver", "OWNER", ("body_read",)),
    ("developer", "MEMBER", (DEMO_PERSONA, "investigation")),
    ("admin", "ADMIN", ("policy_change",)),
    ("auditor", "AUDITOR", ("reconciliation_read",)),
)


def guided_accounts() -> dict[str, DemoAccount]:
    accounts: dict[str, DemoAccount] = {}
    for tenant in GUIDED_TENANTS:
        for persona, role, capabilities in _PERSONAS:
            username = f"{tenant}-{persona}"
            accounts[username] = DemoAccount(
                username=username,
                tenant_id=tenant,
                persona=persona,
                roles=(role,),
                capabilities=capabilities,
            )
    return accounts


def account_claims(account: DemoAccount) -> dict:
    """Trusted claims for establish_session (never browser-supplied)."""
    workspace = f"{account.tenant_id}-ops"
    return {
        "deployment_id": "preview",
        "tenant_id": account.tenant_id,
        "workspace_id": workspace,
        "actor_type": "human",
        "sub": account.username,
        "preferred_username": account.username,
        "iss": "idp://guided-demo",
        "roles": list(account.roles),
        "capabilities": list(account.capabilities),
        "workspaces": [workspace],
    }


def worker_claims(tenant_id: str) -> dict:
    """Worker display identity: a trusted service, never a web subject."""
    workspace = f"{tenant_id}-ops"
    return {
        "deployment_id": "preview",
        "tenant_id": tenant_id,
        "workspace_id": workspace,
        "actor_type": "service",
        "sub": WORKER_ID,
        "preferred_username": WORKER_ID,
        "iss": "mtls://guided-demo",
        "roles": ["MEMBER"],
        "capabilities": [],
        "workspaces": [workspace],
        "service_identity_ref": WORKER_IDENTITY_REF,
    }
