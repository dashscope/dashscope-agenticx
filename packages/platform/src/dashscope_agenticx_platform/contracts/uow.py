# -*- coding: utf-8 -*-
"""Minimal in-memory UnitOfWork participation reference (M0-B).

Demonstrates the frozen participation/exit protocol: the trusted application
service owns begin/commit/rollback/close; participating repositories stage
operations and never implicitly commit. This is a contract test double, NOT a
claim of multi-database atomicity — real PostgreSQL multi-repository atomicity
is verified in M2/M4-A/M5-A. Local file adapters must not reuse this to fake
platform transactions.
"""

from __future__ import annotations

from typing import Any, Callable

from .errors import ImplicitCommitForbidden


class InMemoryUnitOfWork:
    def __init__(self) -> None:
        self._staged: list[Callable[[], None]] = []
        self._state = "open"
        self._store: dict[str, Any] = {}

    @property
    def state(self) -> str:
        return self._state

    def store(self) -> dict[str, Any]:
        return self._store

    # pylint: disable=unused-argument
    async def begin(self, scope: dict) -> "InMemoryUnitOfWork":
        if self._state != "open":
            raise ImplicitCommitForbidden("unit of work already finished")
        return self

    def stage(self, apply: Callable[[], None]) -> None:
        if self._state != "open":
            raise ImplicitCommitForbidden(
                "cannot stage outside an open unit of work",
            )
        self._staged.append(apply)

    async def commit(self) -> None:
        if self._state != "open":
            raise ImplicitCommitForbidden(
                "commit outside an open unit of work",
            )
        for apply in self._staged:
            apply()
        self._staged.clear()
        self._state = "committed"

    async def rollback(self) -> None:
        if self._state == "open":
            self._staged.clear()
            self._state = "rolled_back"

    async def close(self) -> None:
        if self._state == "open":
            await self.rollback()


class ParticipatingRepository:
    """Stages only into the caller's UoW; implicit commit raises."""

    def __init__(self, name: str) -> None:
        self.name = name

    def insert(self, uow: InMemoryUnitOfWork, key: str, value: Any) -> None:
        uow.stage(lambda: uow.store().__setitem__(key, value))

    def implicit_commit(
        self,
        uow: InMemoryUnitOfWork,
        key: str,
        value: Any,
    ) -> None:
        raise ImplicitCommitForbidden(
            f"{self.name} must participate in the caller transaction, "
            "never commit separately",
        )
