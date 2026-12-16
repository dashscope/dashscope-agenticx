# -*- coding: utf-8 -*-
"""S05/S11 — LearningTrigger build/validate/dedup/throttle (M7, infra-free).

Builds a schema-valid LearningTrigger whose admission is single-sourced in
:mod:`admission` and whose dedup_key binds the frozen terminal snapshot. Adds
the cross-field guards JSON Schema cannot express:

* dedup uniqueness — re-delivery reuses the existing trigger, no second job;
* throttle — cooldown after a terminal snapshot, minimum spacing per lineage,
  and a max_jobs concurrency cap on the independent LOW queue;
* snapshot pinning — a live snapshot that no longer matches the pinned digest
  is rejected (snapshot_mismatch);
* a policy revision change creates a NEW dedup_key, never mutates an admitted
  trigger.

No model, gateway or database driver is touched.
"""

from __future__ import annotations

from ..assets._schema import schema_errors
from ..repositories.base import _now
from .admission import LearningRejected, decide_admission, dedup_key


def build_trigger(
    *,
    scope: dict,
    trigger_id: str,
    source_task_kind: str,
    source_origin: str,
    is_root_task: bool,
    is_child_run: bool,
    source_snapshot_digest: str,
    base_skill_digest: str | None,
    learning_policy_revision: int,
    candidate_type: str,
    policy_enabled: bool,
    source_origin_trusted: bool,
    window_budget_ref: dict,
    is_learning_output: bool = False,
    manual_selected: bool = False,
    authorization_ref: str | None = None,
    cooldown_seconds: int = 0,
    min_trigger_interval_seconds: int = 0,
    max_jobs: int = 1,
    created_at: str | None = None,
) -> dict:
    """Build a schema-valid LearningTrigger; admission/dedup single-sourced."""
    admission, reason = decide_admission(
        source_task_kind=source_task_kind,
        is_root_task=is_root_task,
        is_child_run=is_child_run,
        policy_enabled=policy_enabled,
        source_origin_trusted=source_origin_trusted,
        is_learning_output=is_learning_output,
        manual_selected=manual_selected,
        authorization_ref=authorization_ref,
    )
    key = dedup_key(
        scope,
        source_snapshot_digest,
        base_skill_digest,
        learning_policy_revision,
        candidate_type,
    )
    trigger = {
        "schema_version": 1,
        "contract_id": "LearningTrigger",
        "scope": dict(scope),
        "trigger_id": trigger_id,
        "source_task_kind": source_task_kind,
        "source_origin": source_origin,
        "is_root_task": is_root_task,
        "is_child_run": is_child_run,
        "source_snapshot_digest": source_snapshot_digest,
        "base_skill_digest": base_skill_digest,
        "learning_policy_revision": learning_policy_revision,
        "candidate_type": candidate_type,
        "dedup_key": key,
        "admission": admission,
        "exclusion_reason": reason,
        "cooldown_seconds": cooldown_seconds,
        "min_trigger_interval_seconds": min_trigger_interval_seconds,
        "window_budget_ref": dict(window_budget_ref),
        "max_jobs": max_jobs,
        "created_at": created_at or _now(),
    }
    errors = schema_errors("LearningTrigger", trigger)
    if errors:
        raise LearningRejected("trigger_schema_invalid")
    return trigger


def guard_snapshot(trigger: dict, live_snapshot_digest: str) -> None:
    """Reject when the live snapshot no longer matches the pinned digest."""
    if live_snapshot_digest != trigger["source_snapshot_digest"]:
        raise LearningRejected("snapshot_mismatch")


def may_fire(
    now: float,
    last_terminal_at: float | None,
    last_trigger_at: float | None,
    active_jobs: int,
    trigger: dict,
) -> tuple[bool, str | None]:
    """Throttle guard: cooldown + minimum spacing + max_jobs concurrency."""
    if active_jobs >= trigger["max_jobs"]:
        return False, "max_jobs_exceeded"
    if last_terminal_at is not None:
        if now - last_terminal_at < trigger["cooldown_seconds"]:
            return False, "cooldown_not_elapsed"
    if last_trigger_at is not None:
        if now - last_trigger_at < trigger["min_trigger_interval_seconds"]:
            return False, "min_interval_not_elapsed"
    return True, None


class TriggerLedger:
    """In-memory dedup ledger: re-delivery reuses the existing trigger."""

    def __init__(self) -> None:
        self._by_key: dict[str, dict] = {}

    def register(self, trigger: dict) -> tuple[dict, bool]:
        """Return ``(record, created)``; a known dedup_key makes no new job."""
        key = trigger["dedup_key"]
        existing = self._by_key.get(key)
        if existing is not None:
            return dict(existing), False
        stored = dict(trigger)
        self._by_key[key] = stored
        return dict(stored), True

    def contains(self, key: str) -> bool:
        return key in self._by_key
