# -*- coding: utf-8 -*-
"""Core backend interface stubs (M0-B / CoreBackendInterfaces).

Importable Protocol signatures mirroring contracts/interfaces/M0-B/core.json.
These are contract stubs, NOT implementations: calling a stub raises
NotImplementedError. Method names/params/mode are consistency-tested against
the catalog so the two never drift. Transaction ownership, resource ownership
and capability semantics live in the catalog (single source of truth).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, AsyncIterator, Protocol, runtime_checkable


@runtime_checkable
class WorkspacePaths(Protocol):
    def workspace_dir(self, scope: dict) -> Path:
        ...


@runtime_checkable
class SessionStore(Protocol):
    async def load_history(self, scope: dict, session_id: str) -> list[dict]:
        ...

    async def append_history(
        self,
        scope: dict,
        session_id: str,
        messages: list[dict],
    ) -> None:
        ...


@runtime_checkable
class TaskStore(Protocol):
    async def create_task(self, ctx: dict, kind: str, input_ref: dict) -> dict:
        ...

    async def get_run(self, scope: dict, run_id: str) -> dict:
        ...

    async def cas_run_state(
        self,
        scope: dict,
        run_id: str,
        expected_revision: int,
        fencing_token: int,
        new_state: str,
    ) -> dict:
        ...


@runtime_checkable
class EventSink(Protocol):
    async def publish(self, scope: dict, event: dict) -> None:
        ...

    def subscribe(
        self,
        scope: dict,
        run_id: str,
        cursor: str | None,
    ) -> AsyncIterator[dict]:
        ...


@runtime_checkable
class AuditSink(Protocol):
    async def record(self, scope: dict, entry: dict) -> None:
        ...


@runtime_checkable
class UsageSink(Protocol):
    async def record_usage(
        self,
        scope: dict,
        call_id: str,
        attempt_id: str,
        usage: dict,
        provisional: bool,
    ) -> None:
        ...


@runtime_checkable
class CredentialResolver(Protocol):
    async def resolve(
        self,
        scope: dict,
        credential_ref: str,
        purpose: str,
    ) -> dict:
        ...


@runtime_checkable
class PolicyEvaluator(Protocol):
    async def evaluate(
        self,
        ctx: dict,
        subject: str,
        resource: str,
        action: str,
        purpose: str,
    ) -> dict:
        ...


@runtime_checkable
class ToolGateway(Protocol):
    async def admit(self, ctx: dict, action: dict) -> dict:
        ...

    async def dispatch(
        self,
        ctx: dict,
        action_id: str,
        fencing_token: int,
    ) -> dict:
        ...


@runtime_checkable
class ModelGateway(Protocol):
    async def invoke(self, ctx: dict, model_call: dict) -> dict:
        ...


@runtime_checkable
class DataBoundaryGuard(Protocol):
    async def check_input(
        self,
        ctx: dict,
        content_ref: dict,
        destination: str,
    ) -> dict:
        ...


@runtime_checkable
class EgressGuard(Protocol):
    async def check_output(
        self,
        ctx: dict,
        content_ref: dict,
        channel: str,
    ) -> dict:
        ...


@runtime_checkable
class ObjectStore(Protocol):
    async def put_content(
        self,
        scope: dict,
        lease_id: str,
        data: bytes,
    ) -> str:
        ...

    async def get_content(self, scope: dict, object_ref: dict) -> bytes:
        ...


@runtime_checkable
class UnitOfWork(Protocol):
    async def begin(self, scope: dict) -> "UnitOfWork":
        ...

    async def commit(self) -> None:
        ...

    async def rollback(self) -> None:
        ...

    async def close(self) -> None:
        ...


@runtime_checkable
class ExecutionControlHost(Protocol):
    async def suspend(self, ctx: dict, request: Any) -> dict:
        ...

    async def resume(self, ticket: dict) -> dict:
        ...
