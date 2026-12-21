# -*- coding: utf-8 -*-
"""T10a gateway-side Grant issuance/verification tests (M3-A, infra-free).

Reuses the frozen M0-B GatewayInvocationGrant contract; the issued record is
validated against that single-authority schema.
"""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import json
from pathlib import Path

import pytest
from dashscope_agenticx_platform.gateway import GrantAuthority, GrantRejected
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"
NOW = "2026-12-15T08:00:00Z"
EXPIRES = "2026-12-15T09:00:00Z"
SENDER = "mtls://workload/sbx-1"
TOOL = "tool://crm/read"


def _registry() -> Registry:
    return Registry().with_resources(
        [
            (s["$id"], Resource.from_contents(s))
            for s in (
                json.loads(p.read_text(encoding="utf-8"))
                for p in CONTRACTS_DIR.rglob("*.schema.json")
            )
        ],
    )


def _issue(authority, scope, **kw) -> dict:
    args = {
        "jti": "j-1",
        "scope": scope,
        "actor": {"actor_id": "u-1", "actor_type": "human"},
        "root_task_id": "task-1",
        "run_id": "run-1",
        "sandbox_id": "sbx-1",
        "sender_binding": SENDER,
        "allowed_tool_refs": [TOOL],
        "allowed_binding_refs": ["bind-1"],
        "backend_execution_profile_ref": "bep-1",
        "budget": {"quota_ref": "q-1"},
        "expires_at": EXPIRES,
    }
    args.update(kw)
    return GrantAuthority(authority).issue(**args)


def _verify(authority, grant, **kw):
    args = {"sender_binding": SENDER, "now": NOW, "tool_ref": TOOL}
    args.update(kw)
    return GrantAuthority(authority).verify(grant, **args)


def test_issued_grant_matches_frozen_schema(authority, scope):
    schema = json.loads(
        (
            CONTRACTS_DIR
            / "schemas"
            / "M0-B"
            / "GatewayInvocationGrant.schema.json"
        ).read_text(encoding="utf-8"),
    )
    validator = Draft202012Validator(schema, registry=_registry())
    validator.validate(_issue(authority, scope))


def test_verify_positive(authority, scope):
    assert _verify(authority, _issue(authority, scope))


def test_cross_scope_rejected(authority, scope):
    grant = _issue(authority, scope)
    other = dict(scope, tenant_id="t-2")
    with pytest.raises(GrantRejected):
        _verify(authority, grant, acting_scope=other)


def test_cross_audience_rejected(authority, scope):
    grant = _issue(authority, scope)
    with pytest.raises(GrantRejected):
        _verify(authority, grant, audience="model-gateway")


def test_expired_rejected(authority, scope):
    grant = _issue(authority, scope)
    with pytest.raises(GrantRejected):
        _verify(authority, grant, now="2026-12-15T10:00:00Z")


def test_sender_mismatch_rejected(authority, scope):
    grant = _issue(authority, scope)
    with pytest.raises(GrantRejected):
        _verify(authority, grant, sender_binding="mtls://workload/evil")


def test_revoked_epoch_rejected(authority, scope):
    grant = _issue(authority, scope)
    authority.revoke(scope)
    with pytest.raises(GrantRejected):
        _verify(authority, grant)


def test_old_recovery_generation_rejected(authority, scope):
    grant = _issue(authority, scope, deployment_recovery_generation=0)
    with pytest.raises(GrantRejected):
        _verify(authority, grant, current_generation=1)


def test_environment_generation_change_rejected(authority, scope):
    grant = _issue(authority, scope, environment_generation=1)
    with pytest.raises(GrantRejected):
        _verify(authority, grant, current_environment_generation=2)


def test_tool_not_allowlisted_rejected(authority, scope):
    grant = _issue(authority, scope)
    with pytest.raises(GrantRejected):
        _verify(authority, grant, tool_ref="tool://crm/delete")


def test_binding_not_allowlisted_rejected(authority, scope):
    grant = _issue(authority, scope)
    with pytest.raises(GrantRejected):
        _verify(authority, grant, binding_ref="bind-evil")


def test_replay_rejected(authority, scope):
    grant = _issue(authority, scope)
    gw = GrantAuthority(authority)
    assert gw.verify(grant, sender_binding=SENDER, now=NOW, tool_ref=TOOL)
    with pytest.raises(GrantRejected):
        gw.verify(grant, sender_binding=SENDER, now=NOW, tool_ref=TOOL)
