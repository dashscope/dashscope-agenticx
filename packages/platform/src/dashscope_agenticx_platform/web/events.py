# -*- coding: utf-8 -*-
"""M8 SSE snapshot+cursor reconnect logic (infra-independent, NO IO).

Implements the frozen M0-D ``EventCursor`` protocol semantics as pure
control logic over an already-fetched snapshot:

* ``snapshot_plus_cursor``: a reconnect resumes from the last acked
  sequence and always receives a snapshot + a new cursor;
* ``reconnect_reauthorizes``: every reconnect re-checks authorization and
  scope; a denied reconnect replays nothing;
* ``expired_cursor_behavior = error_plus_fresh_snapshot``: an expired,
  foreign or gapped cursor yields a non-sensitive error PLUS a fresh
  snapshot, never a silent skip;
* ``replay_revoked_bodies = false``: revoked bodies are withheld on replay;
* ``cursor_skips_unprocessed = false``: unprocessed events are never
  skipped, and no global total order across streams is promised.

This module performs no IO: it never opens a stream, reads a store or calls
a service. The transport (real SSE endpoint) is infra-dependent/deferred.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..skills.definition import DefinitionValidation
from .dto import ErrorModel, WebRejected, content_digest
from .snapshot import contract_def_errors

PROTOCOL = "snapshot_plus_cursor"
EXPIRED_CURSOR_BEHAVIOR = "error_plus_fresh_snapshot"
_RECONNECT_DENIED_MESSAGE = "Not available in this scope."
_CURSOR_EXPIRED_MESSAGE = "The event cursor expired; a fresh snapshot follows."


@dataclass(frozen=True)
class EventCursor:
    """Last acked position of ONE stream, bound to a scope and snapshot."""

    stream_id: str
    snapshot_id: str
    sequence: int
    scope: dict
    issued_at: str
    expires_at: str | None = None

    def token(self) -> str:
        """Opaque wire token; the server keeps the mapping (no body)."""
        return content_digest(
            {
                "stream_id": self.stream_id,
                "snapshot_id": self.snapshot_id,
                "sequence": self.sequence,
                "scope": self.scope,
                "issued_at": self.issued_at,
            },
        )


@dataclass(frozen=True)
class StreamSnapshot:
    """A full per-stream snapshot with its retained event window."""

    snapshot_id: str
    stream_id: str
    scope: dict
    sequence: int
    events: tuple[dict, ...]
    issued_at: str
    cursor_ttl_seconds: int = 300
    min_sequence: int = 1


@dataclass(frozen=True)
class ReconnectResult:
    """Outcome of a reconnect: snapshot + cursor + the events to deliver."""

    status: str
    snapshot: StreamSnapshot | None
    cursor: EventCursor | None
    events: tuple[dict, ...] = ()
    error: ErrorModel | None = None
    reason: str | None = None
    reauthorized: bool = True
    total_order_guaranteed: bool = False


def validate_event_cursor_rules(rules: dict) -> DefinitionValidation:
    """Validate the frozen EventCursor descriptor (no local model)."""
    errors = contract_def_errors("EventCursor", rules)
    if errors:
        return DefinitionValidation(
            "REJECTED",
            "event_cursor_rules_invalid",
            tuple(errors),
        )
    return DefinitionValidation("VALID")


def guard_stream_rules(rules: dict) -> None:
    """Fail-closed on any weakening of the frozen reconnect protocol."""
    if not validate_event_cursor_rules(rules).valid:
        raise WebRejected("event_cursor_rules_invalid")
    if rules["protocol"] != PROTOCOL:
        raise WebRejected("protocol_not_snapshot_plus_cursor")
    if not rules["reconnect_reauthorizes"]:
        raise WebRejected("reconnect_must_reauthorize")
    if rules["expired_cursor_behavior"] != EXPIRED_CURSOR_BEHAVIOR:
        raise WebRejected("expired_cursor_must_return_fresh_snapshot")
    if rules["replay_revoked_bodies"]:
        raise WebRejected("revoked_body_replay_forbidden")
    if rules["cursor_skips_unprocessed"]:
        raise WebRejected("skipping_unprocessed_forbidden")


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc,
    )


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _plus(now: str, ttl_seconds: int) -> str:
    return (_parse(now) + timedelta(seconds=ttl_seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ",
    )


def _scope_key(scope: dict) -> tuple:
    return (
        scope.get("deployment_id"),
        scope.get("tenant_id"),
        scope.get("workspace_id"),
    )


def fresh_cursor(
    snapshot: StreamSnapshot,
    *,
    now: str | None = None,
) -> EventCursor:
    """Issue a cursor at the snapshot head with the declared TTL."""
    moment = now or _now()
    return EventCursor(
        stream_id=snapshot.stream_id,
        snapshot_id=snapshot.snapshot_id,
        sequence=snapshot.sequence,
        scope=dict(snapshot.scope),
        issued_at=moment,
        expires_at=_plus(moment, snapshot.cursor_ttl_seconds),
    )


def _deliverable(events: tuple[dict, ...]) -> tuple[dict, ...]:
    """Withhold revoked bodies; never drop unprocessed events."""
    out: list[dict] = []
    for event in events:
        item = dict(event)
        if item.get("body_revoked"):
            item["body_ref"] = None
            item["body_withheld"] = True
        out.append(item)
    return tuple(out)


def _denied(correlation_id: str) -> ReconnectResult:
    return ReconnectResult(
        status="DENIED",
        snapshot=None,
        cursor=None,
        events=(),
        error=ErrorModel(
            code="reconnect_denied",
            http_status=403,
            message=_RECONNECT_DENIED_MESSAGE,
            retryable=False,
            correlation_id=correlation_id,
        ),
        reason="reconnect_denied",
        reauthorized=True,
    )


def _expired(
    snapshot: StreamSnapshot,
    reason: str,
    correlation_id: str,
    now: str,
) -> ReconnectResult:
    """error_plus_fresh_snapshot: an error AND a usable fresh snapshot."""
    return ReconnectResult(
        status="EXPIRED_CURSOR",
        snapshot=snapshot,
        cursor=fresh_cursor(snapshot, now=now),
        events=_deliverable(snapshot.events),
        error=ErrorModel(
            code="event_cursor_expired",
            http_status=410,
            message=_CURSOR_EXPIRED_MESSAGE,
            retryable=False,
            correlation_id=correlation_id,
        ),
        reason=reason,
    )


def reconnect(
    cursor: EventCursor | None,
    snapshot: StreamSnapshot,
    principal: dict,
    authorized: bool,
    *,
    now: str | None = None,
    correlation_id: str = "web-reconnect",
) -> ReconnectResult:
    """Pure reconnect: re-authorize, then resume or hand out a fresh snapshot.

    ``authorized`` is the result of re-running the backend authorization for
    THIS reconnect (the BFF never trusts the previous stream's decision).
    """
    moment = now or _now()
    if not authorized:
        return _denied(correlation_id)
    principal_scope = {
        field: principal.get(field)
        for field in ("deployment_id", "tenant_id", "workspace_id")
    }
    if _scope_key(snapshot.scope) != _scope_key(principal_scope):
        return _denied(correlation_id)
    if cursor is None:
        return ReconnectResult(
            status="FRESH_SNAPSHOT",
            snapshot=snapshot,
            cursor=fresh_cursor(snapshot, now=moment),
            events=_deliverable(snapshot.events),
        )
    if _scope_key(cursor.scope) != _scope_key(principal_scope):
        return _denied(correlation_id)
    if cursor.stream_id != snapshot.stream_id:
        return _expired(
            snapshot,
            "cursor_stream_mismatch",
            correlation_id,
            moment,
        )
    if cursor.expires_at is not None and _parse(moment) > _parse(
        cursor.expires_at,
    ):
        return _expired(snapshot, "cursor_expired", correlation_id, moment)
    if cursor.sequence > snapshot.sequence:
        return _expired(
            snapshot,
            "cursor_ahead_of_stream",
            correlation_id,
            moment,
        )
    if cursor.sequence + 1 < snapshot.min_sequence:
        return _expired(snapshot, "cursor_window_gap", correlation_id, moment)
    pending = tuple(
        event
        for event in snapshot.events
        if event["sequence"] > cursor.sequence
    )
    expected = list(range(cursor.sequence + 1, snapshot.sequence + 1))
    if [event["sequence"] for event in pending] != expected:
        return _expired(snapshot, "unprocessed_gap", correlation_id, moment)
    return ReconnectResult(
        status="RESUMED",
        snapshot=snapshot,
        cursor=fresh_cursor(snapshot, now=moment),
        events=_deliverable(pending),
    )
