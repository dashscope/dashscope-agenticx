# -*- coding: utf-8 -*-
"""Record/scope builders for real-PostgreSQL integration tests.

Kept in a uniquely-named module (not ``conftest``) so test modules can import
the helpers absolutely without colliding with other directories' conftest.
"""

from __future__ import annotations


def scope(dep: str, tenant: str, workspace: str | None = None) -> dict:
    s = {"deployment_id": dep, "tenant_id": tenant}
    if workspace is not None:
        s["workspace_id"] = workspace
    return s


def tenant_record(dep: str, tenant: str) -> dict:
    return {
        "deployment_id": dep,
        "tenant_id": tenant,
        "display_name": f"Tenant {tenant}",
        "status": "ACTIVE",
    }


def workspace_record(dep: str, tenant: str, workspace: str) -> dict:
    return {
        "deployment_id": dep,
        "tenant_id": tenant,
        "workspace_id": workspace,
        "name": f"Workspace {workspace}",
        "status": "ACTIVE",
    }


def identity_record(
    dep: str,
    tenant: str,
    actor: str,
    actor_type: str,
) -> dict:
    return {
        "deployment_id": dep,
        "tenant_id": tenant,
        "actor_id": actor,
        "actor_type": actor_type,
        "issuer_ref": "idp://keycloak/realms/agenticx",
        "subject_ref": f"sub://keycloak/realms/agenticx/{actor}",
        "status": "ACTIVE",
        "credential_refs": [],
    }


def membership_record(
    dep: str,
    tenant: str,
    workspace: str,
    actor: str,
) -> dict:
    return {
        "deployment_id": dep,
        "tenant_id": tenant,
        "workspace_id": workspace,
        "actor_id": actor,
        "role": "MEMBER",
        "status": "ACTIVE",
    }


def run_record(dep: str, tenant: str, workspace: str, run_id: str) -> dict:
    return {
        "deployment_id": dep,
        "tenant_id": tenant,
        "workspace_id": workspace,
        "run_id": run_id,
        "task_id": f"task-{run_id}",
        "payload_ref": f"payload://{run_id}",
    }
