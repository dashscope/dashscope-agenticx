# -*- coding: utf-8 -*-
"""CoreBackendInterfaces catalog <-> Python stub consistency + UoW protocol.

The catalog (contracts/interfaces/M0-B/core.json) is the single source of
truth; Python Protocol stubs must mirror interface/method/param names and
sync/async mode. The in-memory UoW test double proves the participation/exit
protocol; real multi-repository atomicity is M2/M4-A/M5-A evidence.
"""

# pylint: disable=redefined-outer-name,use-implicit-booleaness-not-comparison
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from dashscope_agenticx_platform.contracts import interfaces as stubs
from dashscope_agenticx_platform.contracts.errors import (
    ImplicitCommitForbidden,
    RunSuspendRequest,
    SuspendReason,
)
from dashscope_agenticx_platform.contracts.uow import (
    InMemoryUnitOfWork,
    ParticipatingRepository,
)

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"
CATALOG_PATH = CONTRACTS_DIR / "interfaces" / "M0-B" / "core.json"


@pytest.fixture(scope="module")
def catalog():
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def test_catalog_matches_schema(catalog):
    schema = json.loads(
        (
            CONTRACTS_DIR
            / "schemas"
            / "M0-B"
            / "CoreBackendInterfaces.schema.json"
        ).read_text(
            encoding="utf-8",
        ),
    )
    common = json.loads(
        (CONTRACTS_DIR / "schemas" / "common" / "core.schema.json").read_text(
            encoding="utf-8",
        ),
    )
    registry = Registry().with_resources(
        [
            (schema["$id"], Resource.from_contents(schema)),
            (common["$id"], Resource.from_contents(common)),
        ],
    )
    errors = list(
        Draft202012Validator(schema, registry=registry).iter_errors(catalog),
    )
    assert not errors, errors[0].message if errors else ""


def test_catalog_covers_plan_backends(catalog):
    names = {i["name"] for i in catalog["interfaces"]}
    required = {
        "WorkspacePaths",
        "SessionStore",
        "TaskStore",
        "EventSink",
        "AuditSink",
        "UsageSink",
        "CredentialResolver",
        "PolicyEvaluator",
        "ToolGateway",
        "ModelGateway",
        "DataBoundaryGuard",
        "EgressGuard",
        "ObjectStore",
        "UnitOfWork",
        "ExecutionControlHost",
    }
    assert required <= names


def test_python_stubs_mirror_catalog(catalog):
    for iface in catalog["interfaces"]:
        cls = getattr(stubs, iface["name"], None)
        assert cls is not None, f"missing Python stub for {iface['name']}"
        for method in iface["methods"]:
            fn = getattr(cls, method["name"], None)
            assert fn is not None, f"{iface['name']}.{method['name']} missing"
            sig = inspect.signature(fn)
            expected_params = [p["name"] for p in method["params"]]
            actual_params = [p for p in sig.parameters if p != "self"]
            assert actual_params == expected_params, (
                f"{iface['name']}.{method['name']} params "
                f"{actual_params} != {expected_params}"
            )
            is_async = inspect.iscoroutinefunction(fn)
            returns_iterator = "AsyncIterator" in method["returns"]
            if method["mode"] == "async":
                assert (
                    is_async or returns_iterator
                ), f"{iface['name']}.{method['name']} should be async"
            else:
                assert (
                    not is_async
                ), f"{iface['name']}.{method['name']} should be sync"


def test_uow_participation_atomic_visibility():
    async def scenario():
        uow = InMemoryUnitOfWork()
        await uow.begin(
            {
                "deployment_id": "dep-1",
                "tenant_id": "t-1",
                "workspace_id": "ws-1",
            },
        )
        actions = ParticipatingRepository("ToolActionRepository")
        audit = ParticipatingRepository("AuditRepository")
        actions.insert(uow, "action:1", {"state": "PREPARED"})
        audit.insert(uow, "audit:1", {"action_id": "action:1"})
        assert uow.store() == {}
        await uow.commit()
        assert set(uow.store()) == {"action:1", "audit:1"}
        assert uow.state == "committed"

    import asyncio

    asyncio.run(scenario())


def test_uow_rollback_discards_all_participants():
    async def scenario():
        uow = InMemoryUnitOfWork()
        await uow.begin({})
        ParticipatingRepository("ToolActionRepository").insert(
            uow,
            "action:1",
            {},
        )
        ParticipatingRepository("ReservationRepository").insert(
            uow,
            "res:1",
            {},
        )
        await uow.rollback()
        assert uow.store() == {}
        assert uow.state == "rolled_back"

    import asyncio

    asyncio.run(scenario())


def test_uow_close_rolls_back_uncommitted():
    async def scenario():
        uow = InMemoryUnitOfWork()
        await uow.begin({})
        ParticipatingRepository("OutboxRepository").insert(uow, "evt:1", {})
        await uow.close()
        assert uow.store() == {}
        assert uow.state == "rolled_back"

    import asyncio

    asyncio.run(scenario())


def test_repository_implicit_commit_forbidden():
    async def scenario():
        uow = InMemoryUnitOfWork()
        await uow.begin({})
        repo = ParticipatingRepository("ToolActionRepository")
        with pytest.raises(ImplicitCommitForbidden):
            repo.implicit_commit(uow, "action:1", {})
        with pytest.raises(ImplicitCommitForbidden):
            await uow.commit()
            await uow.commit()

    import asyncio

    asyncio.run(scenario())


def test_run_suspend_request_carries_refs_only():
    req = RunSuspendRequest(
        reason=SuspendReason.WAIT_APPROVAL,
        run_id="run-1",
        batch_id="batch-1",
        action_ref="act-1",
        approval_ref="appr-1",
    )
    assert "WAIT_APPROVAL" in str(req)
    fields = set(req.__dataclass_fields__)
    assert not (
        fields
        & {"token", "secret", "password", "api_key", "body", "arguments"}
    )
    with pytest.raises(RunSuspendRequest):
        raise req
