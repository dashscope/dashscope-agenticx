# -*- coding: utf-8 -*-
"""Shared revocation epoch authority tests (M3-A, infra-free)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

from dashscope_agenticx_platform.gateway import RevocationAuthority


def test_default_epoch_is_zero(scope, authority):
    assert authority.current_epoch(scope) == 0
    assert authority.is_current(scope, 0)


def test_revoke_bumps_epoch(scope, authority):
    assert authority.revoke(scope) == 1
    assert authority.current_epoch(scope) == 1
    assert not authority.is_current(scope, 0)
    assert authority.is_current(scope, 1)


def test_hard_deny_blocks_even_current_epoch(scope, authority):
    authority.hard_deny(scope)
    assert authority.is_denied(scope)
    assert not authority.is_current(scope, authority.current_epoch(scope))


def test_revocation_is_scope_isolated(scope, authority):
    other = dict(scope, tenant_id="t-2")
    authority.revoke(scope)
    assert authority.current_epoch(other) == 0
    assert authority.is_current(other, 0)


def test_stale_epoch_fails_after_second_revoke(scope):
    auth = RevocationAuthority()
    auth.revoke(scope)
    pinned = auth.current_epoch(scope)
    auth.revoke(scope)
    assert not auth.is_current(scope, pinned)
