# -*- coding: utf-8 -*-
"""SEC06 SecuritySupervisor — independent Audit/Outbox consumer (M5-B).

The SecuritySupervisor runs INDEPENDENT of the Worker: it consumes the
persistent Audit/Outbox stream by a monotonic per-scope cursor, dedups by
unique event_id, correlates late events (never drops them), resumes after
restart from the persistent delivery facts, and raises a backlog alert when
unprocessed events pile up. The cursor never advances past an unprocessed
event — a failed processing leaves the cursor below it for retry, never
silently skipped.

When a deterministic rule matches an event it raises a SecurityEventCase
(detector=deterministic_rule, classification=fact); an inspector conclusion is
inference, never authorization. Real SLS/Sink delivery, distributed cursor
persistence and the live inspector model are deferred to infra provisioning.
"""

from __future__ import annotations

from typing import Callable

from ..contracts.uow import InMemoryUnitOfWork
from ..metering.audit import AuditRepository, OutboxRepository
from .cases import SecurityEventCaseRepository


class SecuritySupervisor:
    """Independent, restart-safe consumer of the persistent audit stream."""

    def __init__(
        self,
        outbox: OutboxRepository,
        audit: AuditRepository,
        *,
        backlog_threshold: int = 100,
        cases: SecurityEventCaseRepository | None = None,
        rule: Callable[[dict], dict | None] | None = None,
    ) -> None:
        self._outbox = outbox
        self._audit = audit
        self._backlog_threshold = backlog_threshold
        self._cases = cases
        self._rule = rule
        self._cursor = 0
        self._seen: set[str] = set()
        self._processed: list[dict] = []
        self._late: list[dict] = []

    @property
    def cursor(self) -> int:
        return self._cursor

    def resume(self) -> int:
        """Rebuild cursor + dedup from persistent DELIVERED outbox facts."""
        for msg in self._outbox.list_messages():
            if msg["state"] == "DELIVERED":
                self._seen.add(msg["outbox_id"])
                self._cursor = max(self._cursor, msg["delivery_cursor"])
        return self._cursor

    def _deliver(
        self,
        uow: InMemoryUnitOfWork,
        event_id: str,
        cursor: int,
    ) -> None:
        if self._outbox.get_message(event_id) is not None:
            self._outbox.deliver(
                uow,
                event_id,
                cursor=cursor,
                sink=lambda _ref: True,
            )

    def _process(self, uow: InMemoryUnitOfWork, event: dict) -> None:
        if self._cases is None or self._rule is None:
            return
        spec = self._rule(event)
        if spec is None:
            return
        self._cases.raise_case(uow, **spec)

    def _correlate(self, uow: InMemoryUnitOfWork, event: dict) -> None:
        # Late events correlate to an existing case, never dropped.
        case_ref = event.get("case_ref")
        if self._cases is None or not case_ref:
            return
        case = self._cases.get_case(case_ref)
        if case is None:
            return
        self._cases.correlate_late_event(
            uow,
            case_ref,
            event_id=event["event_id"],
            source_cursor=str(event["cursor"]),
            expected_revision=case["revision"],
            fencing_token=case["fencing_token"],
        )

    def consume(self, uow: InMemoryUnitOfWork, *, events: list[dict]) -> dict:
        processed = 0
        late = 0
        for event in sorted(events, key=lambda e: e["cursor"]):
            event_id = event["event_id"]
            if event_id in self._seen:
                continue  # dedup by unique event_id
            if event["cursor"] <= self._cursor:
                # Late event: correlate, never drop, never regress the cursor.
                self._correlate(uow, event)
                self._seen.add(event_id)
                self._late.append(event)
                self._deliver(uow, event_id, event["cursor"])
                late += 1
                continue
            # New event: a failed processing must NOT advance the cursor past
            # it (never skip unprocessed events); the exception propagates and
            # the event stays unseen for retry.
            self._process(uow, event)
            self._seen.add(event_id)
            self._processed.append(event)
            self._cursor = event["cursor"]
            self._deliver(uow, event_id, event["cursor"])
            processed += 1
        backlog = len(self._outbox.pending())
        return {
            "processed": processed,
            "late": late,
            "cursor": self._cursor,
            "backlog": backlog,
            "backlog_alert": backlog > self._backlog_threshold,
        }

    def processed_events(self) -> list[dict]:
        return [dict(e) for e in self._processed]

    def late_events(self) -> list[dict]:
        return [dict(e) for e in self._late]

    def backlog(self) -> int:
        return len(self._outbox.pending())

    def audit_trail(self) -> list[dict]:
        return self._audit.list_audits()
