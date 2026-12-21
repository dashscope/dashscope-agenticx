# -*- coding: utf-8 -*-
"""Local composition root for the guided enterprise demo (loopback only).

One shared MemoryStore; one TenantContext per demo tenant wiring the REAL
platform authorities (repositories, scheduler, gateway, unique sender,
approval flow, operation ledger, acceptance projection) over in-memory
doubles. No second state machine: every projection reads these records.
Restart loses everything (disclosed in the UI); no PG/IdP/network/cloud.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ...business import (
    DispatchWriteTarget,
    IdempotentWriteTarget,
    OperationLedger,
    ReadOnlyQueryTarget,
)
from ...contracts.uow import InMemoryUnitOfWork
from ...environment import (
    EnvironmentLeaseRepository,
    ReferenceEnvironmentBackend,
)
from ...execution import (
    AcceptanceProjection,
    ApprovalFlow,
    BusinessReconciliation,
    RecoveryAuthority,
    RunScheduler,
    UniqueSender,
)
from ...experts import ExpertRegistry, PublishedAssetResolver
from ...experts.seed import ControlledSeedCatalog, SeedResolver
from ...gateway import (
    DataBoundaryGuard,
    EgressGuard,
    GrantAuthority,
    ModelGateway,
    RevocationAuthority,
    ToolGateway,
)
from ...learning.candidate import CandidateRegistry
from ...metering.audit import AuditRepository
from ...repositories import (
    ApprovalRepository,
    DispatchClaimRepository,
    MemoryStore,
    RunRepository,
    SuspensionRepository,
    TaskRepository,
    ToolActionRepository,
)
from ...tools import ConnectionRegistry
from ..snapshot import ContractSnapshot, SnapshotRegistry
from ..submit import IdempotencyLedger, ledger_for_interface
from .accounts import GUIDED_TENANTS
from .catalog import guided_interfaces, pin_guided_snapshot
from .agents import guided_seed_catalog
from .fixtures import fresh_parcels
from .programs import PROGRAM_REF, schema_validate_v1

DEPLOYMENT_ID = "preview"
POLICY_REF = "policy://guided-dispatch"
DISPATCH_TOOL_REF = "tool://tickets/dispatch"
# Registry partition for the deployment-level demo catalog pin; not a tenant.
CATALOG_SCOPE = {
    "deployment_id": DEPLOYMENT_ID,
    "tenant_id": "guided-demo",
    "workspace_id": "catalog",
}


def must_exist(record: dict | None) -> dict:
    """Narrow a lookup the guided invariants guarantee to be present."""
    if record is None:
        raise LookupError("guided record is missing")
    return record


class Tx:
    """Async UoW scope: commit on clean exit, rollback on exception."""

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


@dataclass
class TenantContext:
    """One tenant's authoritative records + governance wiring."""

    store: MemoryStore
    scope: dict
    tasks: TaskRepository
    runs: RunRepository
    actions: ToolActionRepository
    claims: DispatchClaimRepository
    approvals: ApprovalRepository
    suspensions: SuspensionRepository
    audit: AuditRepository
    authority: RevocationAuthority
    recovery: RecoveryAuthority
    grants: GrantAuthority
    gateway: ToolGateway
    scheduler: RunScheduler
    flow: ApprovalFlow
    sender: UniqueSender
    ledger: OperationLedger
    business: BusinessReconciliation
    acceptance: AcceptanceProjection
    tickets: dict[str, dict]
    read_target: ReadOnlyQueryTarget
    dispatch_target: DispatchWriteTarget
    create_target: IdempotentWriteTarget
    connections: ConnectionRegistry
    binding_id: str
    policy: dict
    submit_ledgers: dict[str, IdempotencyLedger]
    seed_catalog: ControlledSeedCatalog
    candidates: CandidateRegistry
    experts: ExpertRegistry
    leases: EnvironmentLeaseRepository
    environment: ReferenceEnvironmentBackend
    model_gateway: ModelGateway
    boundary_guard: DataBoundaryGuard
    egress_guard: EgressGuard
    # Host-side glue staged into the submit UoW (in-memory, restart-lost):
    # read-task request payloads and write-task DispatchIntent records.
    inputs: dict[str, dict] = field(default_factory=dict)
    intents: dict[str, dict] = field(default_factory=dict)
    fault: dict = field(default_factory=dict)
    # Candidate provenance + the gray binding new submissions pin (None =
    # controlled seed). In-flight runs keep their submit-time pins.
    candidate_generators: dict[str, str] = field(default_factory=dict)
    expert_bindings: dict[str, dict] = field(default_factory=dict)
    active_binding: str | None = None


def _build_tenant(store: MemoryStore, tenant_id: str) -> TenantContext:
    scope = {
        "deployment_id": DEPLOYMENT_ID,
        "tenant_id": tenant_id,
        "workspace_id": f"{tenant_id}-ops",
    }
    seed_catalog = guided_seed_catalog()
    seeds = SeedResolver(
        seed_catalog,
        runtime_version="1.1.0",
        python_version=None,
    )
    experts = ExpertRegistry(store, scope)
    resolver = PublishedAssetResolver(experts, seeds)
    tasks = TaskRepository(store, scope, resolver)
    runs = RunRepository(store, scope)
    actions = ToolActionRepository(store, scope)
    claims = DispatchClaimRepository(store, scope)
    approvals = ApprovalRepository(store, scope)
    suspensions = SuspensionRepository(store, scope)
    audit = AuditRepository(store, scope)
    authority = RevocationAuthority()
    recovery = RecoveryAuthority()
    grants = GrantAuthority(authority)
    gateway = ToolGateway(authority)
    scheduler = RunScheduler(tasks, runs, recovery, max_concurrent=2)
    flow = ApprovalFlow(approvals, suspensions, actions, authority)
    sender = UniqueSender(actions, claims, gateway, grants, recovery, runs)
    ledger = OperationLedger()
    business = BusinessReconciliation(ledger, actions)
    tickets = fresh_parcels(tenant_id)
    binding_id = f"bind-{tenant_id}-dispatch"
    connections = ConnectionRegistry()
    connections.bind(
        {
            "scope": dict(scope),
            "binding_id": binding_id,
            "tool_ref": DISPATCH_TOOL_REF,
            "credential_ref": f"cred://{binding_id}",
            "endpoint_ref": "endpoint://tickets",
        },
    )
    submit_ledgers = {
        interface["name"]: ledger_for_interface(store, scope, interface)
        for interface in guided_interfaces()
        if interface["interface_kind"] == "command"
    }
    leases = EnvironmentLeaseRepository(store, scope)
    environment = ReferenceEnvironmentBackend(
        leases,
        backend_id=f"be-{tenant_id}-reference",
        image_digest="sha256:" + "00" * 32,
    )
    environment.declare_program(PROGRAM_REF, schema_validate_v1)
    return TenantContext(
        store=store,
        scope=scope,
        tasks=tasks,
        runs=runs,
        actions=actions,
        claims=claims,
        approvals=approvals,
        suspensions=suspensions,
        audit=audit,
        authority=authority,
        recovery=recovery,
        grants=grants,
        gateway=gateway,
        scheduler=scheduler,
        flow=flow,
        sender=sender,
        ledger=ledger,
        business=business,
        acceptance=AcceptanceProjection(),
        tickets=tickets,
        read_target=ReadOnlyQueryTarget(tickets),
        dispatch_target=DispatchWriteTarget(ledger, tickets),
        create_target=IdempotentWriteTarget(ledger, tickets),
        connections=connections,
        binding_id=binding_id,
        policy={
            "policy_ref": POLICY_REF,
            "revision": 1,
            "dispatch_enabled": True,
        },
        submit_ledgers=submit_ledgers,
        seed_catalog=seed_catalog,
        candidates=CandidateRegistry(store, scope),
        experts=experts,
        leases=leases,
        environment=environment,
        model_gateway=ModelGateway(authority),
        boundary_guard=DataBoundaryGuard(authority),
        egress_guard=EgressGuard(authority),
    )


class GuidedState:
    """Deployment-level guided state: shared store + pinned demo catalog."""

    def __init__(self) -> None:
        self.store = MemoryStore()
        self.tenants = {
            tenant_id: _build_tenant(self.store, tenant_id)
            for tenant_id in GUIDED_TENANTS
        }
        self.registry = SnapshotRegistry(self.store, CATALOG_SCOPE)
        self.snapshot: ContractSnapshot | None = None

    async def pin_catalog(self) -> ContractSnapshot:
        async with Tx(CATALOG_SCOPE) as uow:
            snapshot = pin_guided_snapshot(uow, self.registry)
            self.snapshot = snapshot
        return snapshot
