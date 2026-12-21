# -*- coding: utf-8 -*-
"""Opt-in, workspace-local recording of observable execution paths."""

from __future__ import annotations

import json
import os
import re
import shlex
import tempfile
import time
from collections import defaultdict, deque
from pathlib import Path

from dashscope_agenticx.events import AgentEventType

_MAX_EVENTS = 256
_TOOLS = frozenset(
    {
        "read_file",
        "write_file",
        "edit_file",
        "list_directory",
        "search_files",
        "find_files",
        "create_directory",
        "delete_file",
        "delete_directory",
        "move_file",
        "run_command",
        "web_search",
        "create_plan",
        "complete_step",
        "clear_plan",
        "delegate",
        "delegate_parallel",
        "subagent_invoke",
    },
)
# Emit only fixed labels, never arbitrary executables, flags, targets, or args.
_SHELL_OPERATIONS = {
    ("git", "status"): "git.status",
    ("git", "diff"): "git.diff",
    ("git", "log"): "git.log",
    ("git", "show"): "git.show",
    ("git", "commit"): "git.commit",
    ("gh", "run", "view"): "ci.inspect_run",
    ("gh", "run", "list"): "ci.list_runs",
    ("gh", "run", "watch"): "ci.watch_run",
    ("gh", "run", "rerun"): "ci.rerun",
    ("gh", "api"): "gh.api",
    ("mkdocs", "build"): "docs.build",
    ("pytest",): "test.pytest",
    ("pre-commit", "run"): "test.pre_commit",
    ("curl",): "http.request",
}
# Only these normalized categories can become reusable path steps. Generic
# shell/tool labels do not identify a sufficiently precise action.
ROUTABLE_ACTIONS = (_TOOLS - {"run_command"}) | frozenset(
    (*_SHELL_OPERATIONS.values(), "ci.read_logs"),
)
_SIGNALS = frozenset(
    {
        "ok",
        "validation",
        "cancelled",
        "exception",
        "tool_reported",
        "exit_code",
    },
)
_REFUSALS = frozenset(
    {
        "not_allowed",
        "unknown_tool",
        "futility",
        "hook_blocked",
        "permission_declined",
    },
)


def _action(name: object, arguments: object) -> str:
    if not isinstance(name, str) or name not in _TOOLS:
        return "tool.other"
    if name != "run_command":
        return name
    command = arguments.get("command") if isinstance(arguments, dict) else None
    if not isinstance(command, str) or len(command) > 4096:
        return "shell.other"
    if re.search(r"[;&|<>()\n`]|\$\{", command):
        return "shell.compound"
    try:
        words = shlex.split(command)
    except ValueError:
        return "shell.other"
    if tuple(words[:3]) in {
        ("python", "-m", "pytest"),
        ("python3", "-m", "pytest"),
    }:
        return "test.pytest"
    for length in (3, 2, 1):
        operation = _SHELL_OPERATIONS.get(tuple(words[:length]))
        if operation is not None:
            if operation == "ci.inspect_run" and {
                "--log",
                "--log-failed",
            }.intersection(words[3:]):
                return "ci.read_logs"
            return operation
    return "shell.other"


class PathRecorder:
    """Keep an ordered projection of events, not a copy of the event stream."""

    def __init__(
        self,
        workspace: Path,
        run_id: str,
        series_id: str | None = None,
        turn_index: int = 1,
    ):
        series_id = series_id or run_id
        if not all(
            re.fullmatch(r"[a-f0-9]{32}", v) for v in (run_id, series_id)
        ):
            raise ValueError("invalid path run ID")
        self.workspace = workspace.resolve()
        self.run_id = run_id
        self.series_id = series_id
        self.turn_index = turn_index
        self.started = time.monotonic()
        self.events: list[dict] = []
        self.truncated_events = 0
        self._running: dict[str, deque[int]] = defaultdict(deque)

    @classmethod
    def from_env(
        cls,
        run_id: str,
        series_id: str | None,
        turn_index: int,
    ) -> PathRecorder | None:
        if os.environ.get("AGENTICX_RECORD_PATHS", "").strip().lower() not in {
            "1",
            "true",
            "yes",
            "on",
        }:
            return None
        try:
            return cls(Path.cwd(), run_id, series_id, turn_index)
        except OSError:
            return None

    def _add(self, kind: str, **fields) -> int | None:
        if len(self.events) >= _MAX_EVENTS:
            self.truncated_events += 1
            return None
        sequence = len(self.events) + 1
        self.events.append(
            {
                "seq": sequence,
                "at_ms": self._elapsed(),
                "kind": kind,
                **fields,
            },
        )
        return sequence

    def _elapsed(self) -> int:
        return max(0, round((time.monotonic() - self.started) * 1000))

    def observe(self, kind: AgentEventType, payload: dict) -> None:
        if kind == AgentEventType.TOOL_STARTED:
            seq = self._add(
                "action.started",
                action=_action(payload.get("name"), payload.get("arguments")),
            )
            key = payload.get("tool_call_id")
            if seq is not None and isinstance(key, str):
                self._running[key].append(seq)
        elif kind == AgentEventType.TOOL_FINISHED:
            key = payload.get("tool_call_id")
            waiting = self._running.get(key) if isinstance(key, str) else None
            signal = payload.get("signal_kind")
            exit_code = payload.get("exit_code")
            self._add(
                "action.finished",
                action_seq=waiting.popleft() if waiting else None,
                ok=payload.get("success") is True,
                signal=(
                    signal
                    if isinstance(signal, str) and signal in _SIGNALS
                    else "unknown"
                ),
                exit_code=(
                    exit_code
                    if type(exit_code) is int and -255 <= exit_code <= 255
                    else None
                ),
            )
        elif kind == AgentEventType.PERMISSION_RESOLVED:
            outcome = payload.get("outcome")
            if outcome in ("denied", "aborted"):
                self._add(
                    "permission.blocked",
                    action=_action(
                        payload.get("tool"),
                        payload.get("arguments"),
                    ),
                    outcome=outcome,
                )
        elif kind == AgentEventType.PLAN_UPDATED:
            plan = payload.get("plan")
            steps = plan.get("steps") if isinstance(plan, dict) else None
            if isinstance(steps, list):
                self._add(
                    "plan.progress",
                    steps=len(steps),
                    completed=sum(
                        isinstance(step, dict)
                        and step.get("completed") is True
                        for step in steps
                    ),
                )
            elif plan is None:
                self._add("plan.cleared")

    def refusal(self, tool_name: str, arguments: dict, reason: str) -> None:
        if reason in _REFUSALS:
            self._add(
                "action.skipped",
                action=_action(tool_name, arguments),
                reason=reason,
            )

    def verification(self, ok: bool, withheld: bool) -> None:
        self._add(
            "check.observed",
            passed=ok is True,
            answer_withheld=withheld is True,
        )

    def save(self, turn_state: str) -> Path | None:
        if not self.events:
            return None
        # Refuse redirected workspace storage, including a symlink pointing at
        # another location inside the current workspace or into a Git dir.
        directory = self.workspace
        for component in (".agenticx", "procedural-paths"):
            directory /= component
            if directory.is_symlink():
                raise OSError("procedural path directory is a symlink")
            directory.mkdir(mode=0o700, exist_ok=True)
            if directory.resolve() != directory:
                raise OSError("procedural path directory was redirected")
        target = directory / f"{self.run_id}.json"
        record = {
            "schema_version": 1,
            "run_id": self.run_id,
            "series_id": self.series_id,
            "turn_index": self.turn_index,
            "status": "candidate",
            "turn_state": (
                turn_state
                if turn_state in {"completed", "interrupted", "error"}
                else "error"
            ),
            "duration_ms": self._elapsed(),
            "truncated_events": self.truncated_events,
            "events": self.events,
        }
        temp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=directory,
                delete=False,
            ) as stream:
                temp = Path(stream.name)
                json.dump(record, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            temp.replace(target)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return target
