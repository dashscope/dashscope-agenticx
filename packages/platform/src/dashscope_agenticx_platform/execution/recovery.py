# -*- coding: utf-8 -*-
"""J03/J08 §4.3.8 recovery禁发 authority (M4-B, infra-independent).

RECOVERY_LOCKED forbids new admission and DispatchClaim. A new
deployment_recovery_generation comes from this independent authority
(never from a checkpoint); Grant/Session/Claim/Environment are bound to
the generation, so an old generation can never revive after a DB
rollback. A RecoveryManifest records the locked scope, the new generation
and the retained-action identity inventory; missing identity means no
new-key redo. The full cross-domain disaster drill is M9 — this is the
send-lock kernel the scheduler/sender share.
"""

from __future__ import annotations

from ..contracts.errors import RecoveryLocked
from ..repositories.base import _scope_key


class RecoveryAuthority:
    """Independent recovery-generation source + RECOVERY_LOCKED禁发 gate."""

    def __init__(self) -> None:
        self._locked: set[tuple] = set()
        self._generation: dict[tuple, int] = {}
        self._manifests: dict[tuple, dict] = {}

    def current_generation(self, scope: dict) -> int:
        return self._generation.get(_scope_key(scope), 0)

    def is_locked(self, scope: dict) -> bool:
        return _scope_key(scope) in self._locked

    def lock(
        self,
        scope: dict,
        *,
        reason: str,
        retained_action_refs=(),
    ) -> dict:
        key = _scope_key(scope)
        self._locked.add(key)
        generation = self._generation.get(key, 0) + 1
        self._generation[key] = generation
        manifest = {
            "schema_version": 1,
            "contract_id": "RecoveryManifest",
            "scope": dict(scope),
            "deployment_recovery_generation": generation,
            "reason": reason,
            "retained_action_refs": list(retained_action_refs),
            "state": "RECOVERY_LOCKED",
        }
        self._manifests[key] = manifest
        return dict(manifest)

    def unlock(self, scope: dict) -> None:
        self._locked.discard(_scope_key(scope))

    def manifest(self, scope: dict) -> dict | None:
        manifest = self._manifests.get(_scope_key(scope))
        return dict(manifest) if manifest is not None else None

    def guard_admission(self, scope: dict) -> None:
        if self.is_locked(scope):
            raise RecoveryLocked("RECOVERY_LOCKED forbids new admission")

    def guard_dispatch(self, scope: dict, *, generation: int) -> None:
        if self.is_locked(scope):
            raise RecoveryLocked("RECOVERY_LOCKED forbids new DispatchClaim")
        if generation < self.current_generation(scope):
            raise RecoveryLocked(
                "old recovery generation cannot dispatch after recovery",
            )
