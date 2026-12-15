# -*- coding: utf-8 -*-
"""Frozen state-machine transition guard (M4-A/M5-A infrastructure).

The transition tables in ``contracts/state_machines/M0-B.json`` and
``M0-D.json`` are the SINGLE authority for legal entity transitions. This
module loads them and enforces transition-row membership plus the
terminal-no-outgoing rule, raising :class:`IllegalTransition` otherwise.

It deliberately mirrors ``tests/contracts/test_state_machines.py``: legality
is transition-row membership, NOT a re-listed copy of the edges. Conditional
``forbidden`` rows (e.g. ``OPEN->COMPLETED`` with pending actions) are
preconditions the owning repository enforces before emitting the trigger;
unconditional forbidden edges have no legal row and are rejected here.

This is infrastructure-independent: it reads the frozen JSON only, imports no
database driver and adds no dependency. Real PostgreSQL persistence of the
records it guards is deferred to M2/M4-A/M5-A infra provisioning.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .errors import IllegalTransition

_CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts"
_TABLE_FILES = ("M0-B.json", "M0-D.json")


class StateMachine:
    """Read-only guard over the frozen entity transition tables."""

    def __init__(self, entities: dict) -> None:
        self._entities = entities

    @classmethod
    def load(cls, contracts_dir: Path | None = None) -> "StateMachine":
        base = contracts_dir or _CONTRACTS_DIR
        entities: dict = {}
        for name in _TABLE_FILES:
            table = json.loads(
                (base / "state_machines" / name).read_text(encoding="utf-8"),
            )
            for entity, spec in table["entities"].items():
                if entity in entities:
                    raise ValueError(
                        f"duplicate entity {entity} across tables",
                    )
                entities[entity] = spec
        return cls(entities)

    def states(self, entity: str) -> dict:
        return self._entities[entity]["states"]

    def is_terminal(self, entity: str, state: str) -> bool:
        return bool(self.states(entity).get(state, {}).get("terminal"))

    def triggers_from(self, entity: str, state: str) -> set[str]:
        return {
            t["trigger"]
            for t in self._entities[entity]["transitions"]
            if t["from"] == state
        }

    def check(self, entity: str, frm: str, trigger: str, to: str) -> None:
        """Raise IllegalTransition unless (frm, trigger, to) is a legal row."""
        spec = self._entities[entity]
        if frm not in spec["states"] or to not in spec["states"]:
            raise IllegalTransition(
                f"{entity}: unknown state in {frm}->{to}",
            )
        if self.is_terminal(entity, frm):
            raise IllegalTransition(
                f"{entity}: terminal state {frm} has no outgoing transition",
            )
        legal = any(
            t["from"] == frm and t["trigger"] == trigger and t["to"] == to
            for t in spec["transitions"]
        )
        if not legal:
            raise IllegalTransition(
                f"{entity}: {frm} --{trigger}--> {to} is not legal",
            )


@lru_cache(maxsize=1)
def default_state_machine() -> StateMachine:
    """Process-wide cached guard over the frozen tables."""
    return StateMachine.load()
