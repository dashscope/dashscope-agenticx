# -*- coding: utf-8 -*-
"""Shared fixtures for M5-A/M5-B metering tests (in-memory, no DB)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.gateway import (
    ModelGateway,
    RevocationAuthority,
)
from dashscope_agenticx_platform.metering import (
    BudgetAuthority,
    ModelDispatchFactory,
    ProducerManifest,
    ReservationRepository,
    UsageLedger,
    UsageReconciliation,
)
from dashscope_agenticx_platform.repositories import MemoryStore


class Tx:
    """Async context manager: commit on clean exit, rollback on exception."""

    def __init__(self, scope: dict) -> None:
        self.uow = InMemoryUnitOfWork()
        self._scope = scope

    async def __aenter__(self) -> InMemoryUnitOfWork:
        await self.uow.begin(self._scope)
        return self.uow

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            await self.uow.commit()
        else:
            await self.uow.rollback()
        await self.uow.close()
        return False


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def tx(scope):
    def _make() -> Tx:
        return Tx(scope)

    return _make


@pytest.fixture
def other_scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def ledger(store, scope) -> UsageLedger:
    return UsageLedger(store, scope)


@pytest.fixture
def reservations(store, scope) -> ReservationRepository:
    return ReservationRepository(store, scope)


@pytest.fixture
def budget(store, scope) -> BudgetAuthority:
    return BudgetAuthority(store, scope)


@pytest.fixture
def authority() -> RevocationAuthority:
    return RevocationAuthority()


@pytest.fixture
def gateway(authority) -> ModelGateway:
    return ModelGateway(authority)


@pytest.fixture
def manifest() -> ProducerManifest:
    return ProducerManifest("mf-1")


@pytest.fixture
def factory(manifest, gateway, ledger, reservations) -> ModelDispatchFactory:
    return ModelDispatchFactory(manifest, gateway, ledger, reservations)


@pytest.fixture
def reconciliation(ledger, reservations) -> UsageReconciliation:
    return UsageReconciliation(ledger, reservations)


@pytest.fixture
def envelope(scope):
    def _make(**kw) -> dict:
        base = {
            "envelope_id": "env-1",
            "scope": dict(scope),
            "classification": "internal",
            "origin": "trusted_connector",
            "revocation_epoch": 0,
            "allowed_purposes": ["business"],
            "allowed_processing": ["model_input", "egress"],
            "allowed_egress_binding_refs": ["egress-1"],
            "derived_from_envelope_refs": [],
        }
        base.update(kw)
        return base

    return _make


@pytest.fixture
def model_binding(scope):
    def _make(**kw) -> dict:
        base = {
            "binding_id": "model-1",
            "egress_binding_ref": "egress-1",
            "scope": dict(scope),
            "revocation_epoch": 0,
            "allowed_classifications": ["public", "internal"],
            "allowed_purposes": ["business"],
            "required_capabilities": ["tool_calling"],
            "capability_reject": "capability_reject",
        }
        base.update(kw)
        return base

    return _make


@pytest.fixture
def producer():
    def _make(**kw) -> dict:
        base = {
            "producer_id": "business_main_run",
            "kind": "business",
            "purpose": "business",
            "code_entry_ref": "code://engine/model_invoker",
            "test_entry_ref": "tests/metering/test_producers.py",
            "identity_source_ref": "svc://trusted-identity",
            "model_binding_ref": "model-1",
            "data_policy_ref": {
                "policy_ref": "policy://business",
                "policy_revision": 1,
                "revocation_epoch": 0,
            },
            "usage_adapter_ref": "adapter://usage",
            "budget": {"quota_ref": "q-1", "reservation_ref": None},
            "evidence_refs": [],
            "verification_status": "unverified",
        }
        base.update(kw)
        return base

    return _make
