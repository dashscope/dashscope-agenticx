# -*- coding: utf-8 -*-
"""M0-C spike execution host: real Executor/ToolCoordinator/Loop integration.

Test-double infrastructure for the B04 spikes. The journal is a single
atomically-rewritten JSON file per run: one rewrite == one transaction, so
same-tx F3 re-checks and process rebuilds are exercised against real
serialization, not shared in-memory objects. Records are validated against
the single-authority M0-B schemas at write time.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

_CONTRACTS_DIR = Path(
    os.environ.get(
        "AGENTICX_CONTRACTS_DIR",
        str(Path(__file__).resolve().parents[3] / "contracts"),
    ),
)


def _registry() -> Registry:
    return Registry().with_resources(
        [
            (s["$id"], Resource.from_contents(s))
            for s in (
                json.loads(p.read_text(encoding="utf-8"))
                for p in _CONTRACTS_DIR.rglob("*.schema.json")
            )
        ],
    )


_REGISTRY = _registry()
_VALIDATORS: dict[str, Draft202012Validator] = {}


def validate_record(record: dict) -> None:
    contract_id = record["contract_id"]
    if contract_id not in _VALIDATORS:
        schema = json.loads(
            (
                _CONTRACTS_DIR
                / "schemas"
                / "M0-B"
                / f"{contract_id}.schema.json"
            ).read_text(encoding="utf-8"),
        )
        _VALIDATORS[contract_id] = Draft202012Validator(
            schema,
            registry=_REGISTRY,
        )
    errors = sorted(_VALIDATORS[contract_id].iter_errors(record), key=str)
    if errors:
        raise ValueError(f"{contract_id} record invalid: {errors[0].message}")


def digest_of(content: Any) -> str:
    raw = json.dumps(content, sort_keys=True, ensure_ascii=False).encode(
        "utf-8",
    )
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def object_ref(content: Any, schema_version: int = 1) -> dict:
    return {
        "ref": digest_of(content),
        "digest": digest_of(content),
        "schema_version": schema_version,
    }


class Journal:
    """File-backed run journal. One atomic rewrite per transaction.

    ``commit`` takes a mutator that receives the whole state dict; the
    mutator's writes become visible together (tmp file + os.replace), which
    is the spike's stand-in for a DB transaction. ``recheck`` facts are
    evaluated INSIDE the same commit so F3 wakeup-merge is race-free.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.commits = 0
        if not self.path.exists():
            self._write(
                {"objects": {}, "records": {}, "approvals": {}, "outbox": []},
            )

    def _read(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, state: dict) -> None:
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, sort_keys=True)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def state(self) -> dict:
        return self._read()

    def commit(self, mutator: Callable[[dict], None]) -> dict:
        state = self._read()
        mutator(state)
        for record in state["records"].values():
            validate_record(record)
        self._write(state)
        self.commits += 1
        return state

    def put_object(self, state: dict, content: Any) -> dict:
        ref = object_ref(content)
        state["objects"][ref["ref"]] = content
        return ref

    def get_object(self, ref: dict | str) -> Any:
        key = ref["ref"] if isinstance(ref, dict) else ref
        state = self._read()
        content = state["objects"][key]
        if digest_of(content) != key:
            raise ValueError(f"content digest mismatch for {key}")
        return content

    def put_record(self, state: dict, record_id: str, record: dict) -> None:
        validate_record(record)
        state["records"][record_id] = record

    def get_record(self, record_id: str) -> dict | None:
        return self._read()["records"].get(record_id)

    def records_of(self, contract_id: str) -> list[dict]:
        return [
            r
            for r in self._read()["records"].values()
            if r["contract_id"] == contract_id
        ]
