# -*- coding: utf-8 -*-
"""Shared scope revocation epoch authority (M3-A, infra-independent).

SEC02/SEC03/SEC04 and the T10a Grant verifier all read the CURRENT revocation
epoch from this single authority. A revocation bumps the epoch so every
envelope, binding and grant pinned to an older epoch fails closed at its next
use; a hard deny stops the scope outright. The epoch is re-verified at every
new action, model input and output release — a pinned platform epoch alone
never proves current authorization (security spec §6).

In-memory test double: the real distributed epoch authority / recovery
generation source is deferred to infra provisioning.
"""

from __future__ import annotations

from ..repositories.base import _scope_key


class RevocationAuthority:
    """Per-scope monotonic revocation epoch + hard-deny switch."""

    def __init__(self) -> None:
        self._epochs: dict[tuple, int] = {}
        self._hard_deny: set[tuple] = set()

    def current_epoch(self, scope: dict) -> int:
        return self._epochs.get(_scope_key(scope), 0)

    def revoke(self, scope: dict) -> int:
        key = _scope_key(scope)
        self._epochs[key] = self._epochs.get(key, 0) + 1
        return self._epochs[key]

    def hard_deny(self, scope: dict) -> None:
        self._hard_deny.add(_scope_key(scope))

    def is_denied(self, scope: dict) -> bool:
        return _scope_key(scope) in self._hard_deny

    def is_current(self, scope: dict, epoch: int) -> bool:
        return not self.is_denied(scope) and epoch == self.current_epoch(scope)
