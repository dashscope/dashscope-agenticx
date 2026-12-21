# -*- coding: utf-8 -*-
"""Host-side promotion of reviewed traces into content-addressed libraries.

The host must supply an independently produced acceptance receipt. A local
receipt is an operator assertion, not a cryptographic signature. The Agent
runtime never invokes this module to promote or consume routes automatically.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from dashscope_agenticx.procedural_paths import ROUTABLE_ACTIONS

_ID = re.compile(r"[a-f0-9]{32}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_TAG = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_MAX_BYTES = 128 * 1024
_RECEIPT_FIELDS = frozenset(
    {
        "schema_version",
        "verdict",
        "run_id",
        "trace_sha256",
        "verifier",
        "evidence_id",
        "card_id",
        "scope",
        "branch",
        "trigger",
        "stop_if",
        "verify",
        "step_starts",
    },
)


def _require(condition, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _matches(pattern, value) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _tag_list(value) -> bool:
    return (
        isinstance(value, list)
        and 0 < len(value) <= 16
        and all(_matches(_TAG, tag) for tag in value)
        and len(set(value)) == len(value)
    )


def _sequences(value) -> bool:
    return (
        isinstance(value, list)
        and 0 < len(value) <= 32
        and all(type(i) is int and 0 < i <= 256 for i in value)
        and value == sorted(set(value))
    )


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(data: bytes) -> dict:
    obj = json.loads(data)
    _require(isinstance(obj, dict), "expected a JSON object")
    return obj


def _bytes(data: dict) -> bytes:
    return (
        json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def _read(path: Path) -> bytes:
    _require(
        path.is_file() and not path.is_symlink(),
        "expected a regular non-symlink file",
    )
    with path.open("rb") as stream:
        data = stream.read(_MAX_BYTES + 1)
    _require(len(data) <= _MAX_BYTES, "path object exceeds size limit")
    return data


def _validated_receipt(receipt: dict) -> None:
    _require(
        isinstance(receipt, dict)
        and receipt.keys() == _RECEIPT_FIELDS
        and type(receipt["schema_version"]) is int
        and receipt["schema_version"] == 1,
        "invalid receipt schema",
    )
    _require(
        receipt["verdict"] == "passed",
        "a passing independent acceptance receipt is required",
    )
    _require(
        _matches(_ID, receipt["run_id"])
        and _matches(_DIGEST, receipt["trace_sha256"]),
        "invalid receipt trace identity",
    )
    for name in ("verifier", "evidence_id", "card_id", "scope", "branch"):
        _require(_matches(_TAG, receipt[name]), f"invalid receipt tag: {name}")
    for name in ("trigger", "stop_if", "verify"):
        _require(_tag_list(receipt[name]), f"invalid receipt tag list: {name}")
    _require(
        _sequences(receipt["step_starts"]),
        "step_starts must be ordered unique start sequences",
    )


def _verified_steps(trace: dict, receipt: dict) -> list[dict]:
    _require(
        trace.get("schema_version") == 1
        and trace.get("run_id") == receipt["run_id"]
        and trace.get("status") == "candidate"
        and trace.get("turn_state") == "completed"
        and type(trace.get("truncated_events")) is int
        and trace["truncated_events"] == 0,
        "trace must be completed, untruncated and match the receipt",
    )
    events = trace.get("events")
    if not isinstance(events, list) or not 0 < len(events) <= 256:
        raise ValueError("invalid trace events")
    finishes: dict[int, list[dict]] = {}
    for seq, event in enumerate(events, 1):
        _require(
            isinstance(event, dict)
            and type(event.get("seq")) is int
            and event["seq"] == seq,
            "invalid trace event sequence",
        )
        start = event.get("action_seq")
        if event.get("kind") == "action.finished" and type(start) is int:
            finishes.setdefault(start, []).append(event)
    steps = []
    for start in receipt["step_starts"]:
        _require(start <= len(events), f"missing action start: {start}")
        event = events[start - 1]
        action = event.get("action")
        matched = finishes.get(start, [])
        _require(
            event.get("kind") == "action.started"
            and isinstance(action, str)
            and action in ROUTABLE_ACTIONS
            and len(matched) == 1
            and matched[0]["seq"] > start
            and matched[0].get("ok") is True
            and (
                matched[0].get("signal") == "ok"
                or (
                    matched[0].get("signal") == "exit_code"
                    and type(matched[0].get("exit_code")) is int
                    and -255 <= matched[0]["exit_code"] <= 255
                )
            ),
            f"step {start} is not one completed successful routable action",
        )
        steps.append({"action": action, "trace_step": start})
    return steps


class PathLibrary:
    """Immutable-by-interface cards and ordered snapshots in one workspace."""

    def __init__(self, workspace: Path):
        self.workspace = workspace.resolve()
        _require(
            self.workspace.is_dir() and ".git" not in self.workspace.parts,
            "expected a workspace outside Git metadata",
        )

    def _directory(self, *parts: str, create: bool = False) -> Path:
        directory = self.workspace
        for part in parts:
            directory = directory / part
            _require(not directory.is_symlink(), "path directory is a symlink")
            if create:
                directory.mkdir(mode=0o700, exist_ok=True)
            _require(
                directory.resolve() == directory,
                "path directory was redirected",
            )
        return directory

    def _trace(self, run_id: str) -> bytes:
        _require(_matches(_ID, run_id), "invalid run ID")
        return _read(
            self._directory(".agenticx", "procedural-paths")
            / f"{run_id}.json",
        )

    def trace_digest(self, run_id: str) -> str:
        return _sha(self._trace(run_id))

    def promote_file(self, receipt_path: Path) -> str:
        """Read a host-approved receipt without leaving the workspace."""
        original = self.workspace / receipt_path
        path = original.resolve()
        _require(
            path.is_relative_to(self.workspace)
            and ".git" not in path.relative_to(self.workspace).parts
            and not original.is_symlink(),
            "receipt must be a local workspace file outside Git metadata",
        )
        return self.promote(_json(_read(path)))

    def promote(self, receipt: dict) -> str:
        _validated_receipt(receipt)
        raw = self._trace(receipt["run_id"])
        _require(
            _sha(raw) == receipt["trace_sha256"],
            "receipt trace hash mismatch",
        )
        # Never copy commands, outputs, permission state or unrelated events.
        card = {
            name: receipt[name]
            for name in (
                "card_id",
                "scope",
                "branch",
                "trigger",
                "stop_if",
                "verify",
            )
        }
        card.update(
            schema_version=1,
            status="verified",
            steps=_verified_steps(_json(raw), receipt),
            origin={
                name: receipt[name]
                for name in (
                    "run_id",
                    "trace_sha256",
                    "verifier",
                    "evidence_id",
                )
            },
            receipt_sha256=_sha(_bytes(receipt)),
        )
        return self._publish("cards", card)

    def _publish(self, kind: str, data: dict) -> str:
        payload = _bytes(data)
        _require(len(payload) <= _MAX_BYTES, "path object exceeds size limit")
        revision = _sha(payload)
        directory = self._directory(
            ".agenticx",
            "path-library",
            kind,
            create=True,
        )
        target = directory / f"{revision}.json"
        temp = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=directory,
                delete=False,
            ) as stream:
                temp = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(
                    temp,
                    target,
                )  # publish atomically, never replace another revision
            except FileExistsError:
                _require(
                    _read(target) == payload,
                    "existing revision is corrupt",
                )
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return revision

    def _load(self, kind: str, revision: str) -> dict:
        _require(_matches(_DIGEST, revision), "invalid revision hash")
        data = _read(
            self._directory(".agenticx", "path-library", kind)
            / f"{revision}.json",
        )
        _require(_sha(data) == revision, "path object hash mismatch")
        return _json(data)

    def card(self, revision: str) -> dict:
        card = self._load("cards", revision)
        origin = card.get("origin")
        steps = card.get("steps")
        _require(
            card.keys()
            == {
                "card_id",
                "scope",
                "branch",
                "trigger",
                "stop_if",
                "verify",
                "schema_version",
                "status",
                "steps",
                "origin",
                "receipt_sha256",
            }
            and card.get("status") == "verified"
            and card.get("schema_version") == 1
            and all(
                _matches(_TAG, card[name])
                for name in ("card_id", "branch", "scope")
            )
            and all(
                _tag_list(card[name])
                for name in ("trigger", "stop_if", "verify")
            )
            and _matches(_DIGEST, card["receipt_sha256"])
            and isinstance(origin, dict)
            and origin.keys()
            == {"run_id", "trace_sha256", "verifier", "evidence_id"}
            and _matches(_ID, origin["run_id"])
            and _matches(_DIGEST, origin["trace_sha256"])
            and all(
                _matches(_TAG, origin[name])
                for name in ("verifier", "evidence_id")
            )
            and isinstance(steps, list)
            and all(
                isinstance(s, dict)
                and s.keys() == {"action", "trace_step"}
                and isinstance(s["action"], str)
                and s["action"] in ROUTABLE_ACTIONS
                for s in steps
            )
            and _sequences([s["trace_step"] for s in steps]),
            "invalid verified card",
        )
        return card

    def freeze(self, revisions: list[str]) -> str:
        pins = []
        used = set()
        for revision in revisions:
            card = self.card(revision)
            key = (card["card_id"], card["branch"])
            _require(
                key not in used,
                "snapshot may pin only one revision per card branch",
            )
            used.add(key)
            pins.append(
                {"card_id": key[0], "branch": key[1], "revision": revision},
            )
        pins.sort(key=lambda pin: (pin["card_id"], pin["branch"]))
        return self._publish("snapshots", {"schema_version": 1, "cards": pins})

    def snapshot(self, revision: str) -> dict:
        snap = self._load("snapshots", revision)
        _require(
            snap.keys() == {"schema_version", "cards"}
            and snap.get("schema_version") == 1
            and isinstance(snap.get("cards"), list),
            "invalid snapshot",
        )
        keys = []
        for pin in snap["cards"]:
            _require(
                isinstance(pin, dict)
                and pin.keys() == {"card_id", "branch", "revision"},
                "invalid snapshot pin",
            )
            card = self.card(pin["revision"])
            _require(
                (card["card_id"], card["branch"])
                == (pin["card_id"], pin["branch"]),
                "snapshot card mismatch",
            )
            keys.append((card["card_id"], card["branch"]))
        _require(keys == sorted(set(keys)), "snapshot pins are not canonical")
        return snap


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Local, host-operated procedural path library",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("trace-digest").add_argument("run_id")
    commands.add_parser("promote").add_argument("receipt", type=Path)
    commands.add_parser("freeze").add_argument("revisions", nargs="*")
    commands.add_parser("show").add_argument("revision")
    args = parser.parse_args()
    library = PathLibrary(Path.cwd())
    try:
        if args.command == "trace-digest":
            print(library.trace_digest(args.run_id))
        elif args.command == "promote":
            print(library.promote_file(args.receipt))
        elif args.command == "freeze":
            print(library.freeze(args.revisions))
        else:
            print(json.dumps(library.snapshot(args.revision), indent=2))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
