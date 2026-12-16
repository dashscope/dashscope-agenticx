# -*- coding: utf-8 -*-
"""M8 SSE snapshot+cursor reconnect: re-authorization, expired-cursor error +
fresh snapshot, no revoked-body replay, no skipping unprocessed events, no
global total-order promise, and NO IO in the reconnect path."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import copy

import pytest

from dashscope_agenticx_platform.repositories.base import MemoryStore
from dashscope_agenticx_platform.web import (
    EventCursor,
    StreamSnapshot,
    WebRejected,
    fresh_cursor,
    guard_stream_rules,
    reconnect,
    validate_event_cursor_rules,
)

_NOW = "2026-01-01T00:00:00Z"
_EXPIRED = "2025-12-31T00:00:00Z"
_TTL = 300


def _events(upto: int, revoked: tuple = ()) -> tuple[dict, ...]:
    return tuple(
        {
            "sequence": n,
            "event_id": f"e-{n}",
            "kind": "step",
            "body_ref": f"obj://body/{n}",
            "body_revoked": n in revoked,
            "processed": n <= 1,
        }
        for n in range(1, upto + 1)
    )


@pytest.fixture
def make_snapshot(scope):
    def _make(
        *,
        sequence: int = 3,
        events: tuple | None = None,
        snapshot_id: str = "snap-1",
        stream_id: str = "run-1",
        min_sequence: int = 1,
        target_scope: dict | None = None,
    ) -> StreamSnapshot:
        return StreamSnapshot(
            snapshot_id=snapshot_id,
            stream_id=stream_id,
            scope=dict(target_scope or scope),
            sequence=sequence,
            events=events if events is not None else _events(sequence),
            issued_at=_NOW,
            cursor_ttl_seconds=_TTL,
            min_sequence=min_sequence,
        )

    return _make


@pytest.fixture
def snapshot(make_snapshot) -> StreamSnapshot:
    return make_snapshot()


@pytest.fixture
def make_cursor(scope):
    def _make(
        *,
        sequence: int = 1,
        stream_id: str = "run-1",
        snapshot_id: str = "snap-1",
        expires_at: str | None = "2026-01-01T00:05:00Z",
        target_scope: dict | None = None,
    ) -> EventCursor:
        return EventCursor(
            stream_id=stream_id,
            snapshot_id=snapshot_id,
            sequence=sequence,
            scope=dict(target_scope or scope),
            issued_at=_NOW,
            expires_at=expires_at,
        )

    return _make


@pytest.fixture
def cursor(make_cursor) -> EventCursor:
    return make_cursor()


def test_frozen_event_cursor_rules_are_valid(stream_interface):
    rules = stream_interface["event_cursor"]
    assert validate_event_cursor_rules(rules).valid
    guard_stream_rules(rules)


@pytest.mark.parametrize(
    "overrides",
    [
        {"protocol": "websocket_total_order"},
        {"reconnect_reauthorizes": False},
        {"expired_cursor_behavior": "silent_resume"},
        {"replay_revoked_bodies": True},
        {"cursor_skips_unprocessed": True},
    ],
)
def test_weakened_stream_rules_are_rejected(stream_interface, overrides):
    rules = {**stream_interface["event_cursor"], **overrides}
    assert not validate_event_cursor_rules(rules).valid
    with pytest.raises(WebRejected) as exc:
        guard_stream_rules(rules)
    assert exc.value.reason == "event_cursor_rules_invalid"


def test_first_connect_returns_snapshot_and_cursor(snapshot, principal):
    result = reconnect(None, snapshot, principal, True, now=_NOW)
    assert result.status == "FRESH_SNAPSHOT"
    assert result.snapshot == snapshot
    assert [e["sequence"] for e in result.events] == [1, 2, 3]
    assert result.cursor.sequence == snapshot.sequence
    assert result.cursor.expires_at == "2026-01-01T00:05:00Z"
    assert result.error is None


def test_resume_delivers_only_unprocessed_events(snapshot, cursor, principal):
    result = reconnect(cursor, snapshot, principal, True, now=_NOW)
    assert result.status == "RESUMED"
    assert [e["sequence"] for e in result.events] == [2, 3]
    assert all(not e["processed"] for e in result.events)
    assert result.cursor.sequence == 3
    assert result.error is None


def test_reconnect_reauthorizes_and_denies_replay(snapshot, cursor, principal):
    result = reconnect(cursor, snapshot, principal, False, now=_NOW)
    assert result.status == "DENIED"
    assert result.reauthorized
    assert not result.events
    assert result.snapshot is None
    assert result.cursor is None
    assert result.error.code == "reconnect_denied"
    assert result.error.http_status == 403


def test_foreign_snapshot_scope_is_denied(
    snapshot,
    cursor,
    principal,
    other_scope,
):
    foreign = StreamSnapshot(
        snapshot_id=snapshot.snapshot_id,
        stream_id=snapshot.stream_id,
        scope=dict(other_scope),
        sequence=snapshot.sequence,
        events=snapshot.events,
        issued_at=snapshot.issued_at,
    )
    result = reconnect(cursor, foreign, principal, True, now=_NOW)
    assert result.status == "DENIED"
    assert not result.events


def test_foreign_cursor_scope_is_denied(
    make_snapshot,
    make_cursor,
    principal,
    other_scope,
):
    snapshot = make_snapshot()
    foreign_cursor = make_cursor(target_scope=other_scope)
    result = reconnect(foreign_cursor, snapshot, principal, True, now=_NOW)
    assert result.status == "DENIED"
    assert result.cursor is None


def test_expired_cursor_returns_error_plus_fresh_snapshot(
    snapshot,
    make_cursor,
    principal,
):
    stale = make_cursor(expires_at=_EXPIRED)
    result = reconnect(stale, snapshot, principal, True, now=_NOW)
    assert result.status == "EXPIRED_CURSOR"
    assert result.reason == "cursor_expired"
    assert result.error.code == "event_cursor_expired"
    assert result.error.http_status == 410
    assert result.error.retryable is False
    assert result.snapshot == snapshot
    assert [e["sequence"] for e in result.events] == [1, 2, 3]
    assert result.cursor.expires_at == "2026-01-01T00:05:00Z"


def test_cursor_without_expiry_never_expires(snapshot, make_cursor, principal):
    result = reconnect(
        make_cursor(expires_at=None),
        snapshot,
        principal,
        True,
        now=_NOW,
    )
    assert result.status == "RESUMED"


def test_cursor_ahead_of_stream_is_reset(snapshot, make_cursor, principal):
    result = reconnect(
        make_cursor(sequence=9),
        snapshot,
        principal,
        True,
        now=_NOW,
    )
    assert result.status == "EXPIRED_CURSOR"
    assert result.reason == "cursor_ahead_of_stream"


def test_trimmed_window_gap_is_reset(make_snapshot, make_cursor, principal):
    snapshot = make_snapshot(sequence=6, min_sequence=5)
    result = reconnect(
        make_cursor(sequence=1),
        snapshot,
        principal,
        True,
        now=_NOW,
    )
    assert result.status == "EXPIRED_CURSOR"
    assert result.reason == "cursor_window_gap"
    assert result.snapshot == snapshot


def test_unprocessed_events_are_never_skipped(
    make_snapshot,
    cursor,
    principal,
):
    gapped = make_snapshot(events=(_events(3)[0], _events(3)[2]))
    result = reconnect(cursor, gapped, principal, True, now=_NOW)
    assert result.status == "EXPIRED_CURSOR"
    assert result.reason == "unprocessed_gap"
    assert result.error is not None
    assert result.snapshot == gapped
    assert result.events == gapped.events
    assert result.cursor.sequence == gapped.sequence


def test_revoked_bodies_are_withheld_on_resume(
    make_snapshot,
    make_cursor,
    principal,
):
    snapshot = make_snapshot(events=_events(3, revoked=(2,)))
    result = reconnect(make_cursor(), snapshot, principal, True, now=_NOW)
    delivered = {e["sequence"]: e for e in result.events}
    assert delivered[2]["body_ref"] is None
    assert delivered[2]["body_withheld"] is True
    assert delivered[3]["body_ref"] == "obj://body/3"
    assert snapshot.events[1]["body_ref"] == "obj://body/2"


def test_revoked_bodies_are_withheld_on_fresh_snapshot(
    make_snapshot,
    principal,
):
    snapshot = make_snapshot(events=_events(3, revoked=(1, 3)))
    result = reconnect(None, snapshot, principal, True, now=_NOW)
    assert [e["body_ref"] for e in result.events] == [
        None,
        "obj://body/2",
        None,
    ]


def test_no_global_total_order_is_promised(snapshot, cursor, principal):
    result = reconnect(cursor, snapshot, principal, True, now=_NOW)
    assert result.total_order_guaranteed is False
    other = StreamSnapshot(
        snapshot_id="snap-2",
        stream_id="run-2",
        scope=snapshot.scope,
        sequence=2,
        events=_events(2),
        issued_at=_NOW,
    )
    foreign_stream = reconnect(cursor, other, principal, True, now=_NOW)
    assert foreign_stream.status == "EXPIRED_CURSOR"
    assert foreign_stream.reason == "cursor_stream_mismatch"
    assert foreign_stream.total_order_guaranteed is False


def test_reconnect_performs_no_io(monkeypatch, snapshot, cursor, principal):
    def _boom(*args, **kwargs):
        raise AssertionError("reconnect must not touch a store")

    monkeypatch.setattr(MemoryStore, "get", _boom)
    monkeypatch.setattr(MemoryStore, "put", _boom)
    monkeypatch.setattr(MemoryStore, "list", _boom)
    result = reconnect(cursor, snapshot, principal, True, now=_NOW)
    assert result.status == "RESUMED"


def test_reconnect_is_pure_and_inputs_are_unchanged(
    snapshot,
    cursor,
    principal,
):
    before_snapshot = copy.deepcopy(snapshot)
    before_cursor = copy.deepcopy(cursor)
    first = reconnect(cursor, snapshot, principal, True, now=_NOW)
    second = reconnect(cursor, snapshot, principal, True, now=_NOW)
    assert first == second
    assert snapshot == before_snapshot
    assert cursor == before_cursor


def test_cursor_token_is_opaque_and_deterministic(cursor):
    assert cursor.token() == cursor.token()
    assert cursor.token().startswith("sha256:")
    assert "obj://" not in cursor.token()
    assert (
        fresh_cursor(
            StreamSnapshot(
                snapshot_id="snap-1",
                stream_id="run-1",
                scope=cursor.scope,
                sequence=3,
                events=_events(3),
                issued_at=_NOW,
            ),
            now=_NOW,
        ).sequence
        == 3
    )
