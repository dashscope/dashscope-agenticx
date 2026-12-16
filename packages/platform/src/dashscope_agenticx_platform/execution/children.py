# -*- coding: utf-8 -*-
"""Persistent child-Run recovery spike (M0-C, plan §4.3.5 + F3).

Unique (parent_run_id, delegation_action_id, child_slot) is enforced by the
journal key: a parent restart reuses the existing ref and never re-spawns.
Child completion and the parent's wait registration both re-check
authoritative facts in the SAME transaction; wakeup delivery is deduped per
(suspension_id, revision) so duplicate Outbox rows resume exactly once.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .store import Journal


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ChildRegistry:
    def __init__(self, journal: Journal, identity):
        self.journal = journal
        self.identity = identity
        self.spawned = 0
        self.reused = 0

    def _key(self, delegation_action_id: str, slot: int) -> str:
        return f"child:{self.identity.run_id}:{delegation_action_id}:{slot}"

    def spawn(
        self,
        delegation_action_id: str,
        slot: int,
        child_task_id: str,
        child_run_id: str,
        depth: int = 1,
    ) -> dict:
        key = self._key(delegation_action_id, slot)
        existing = self.journal.get_record(key)
        if existing is not None:
            self.reused += 1
            return existing
        identity = self.identity
        record = {
            "schema_version": 1,
            "contract_id": "ChildExecutionRef",
            "scope": identity.scope,
            "parent_run_id": identity.run_id,
            "delegation_action_id": delegation_action_id,
            "child_slot": slot,
            "child_task_id": child_task_id,
            "child_run_id": child_run_id,
            "checkpoint_ref": None,
            "environment_ref": None,
            "state": "ADMITTED",
            "root_task_id": identity.task_id,
            "depth": depth,
            "created_at": _now(),
        }
        self.journal.commit(
            lambda state: self.journal.put_record(state, key, record),
        )
        self.spawned += 1
        return record

    def start(self, key: str) -> None:
        def mut(state: dict) -> None:
            state["records"][key]["state"] = "RUNNING"

        self.journal.commit(mut)

    def complete(self, key: str, result: dict) -> None:
        """Child result + durable pending-wakeup Outbox row in ONE
        transaction."""

        def mut(state: dict) -> None:
            child = state["records"][key]
            child["state"] = "SUCCEEDED"
            result_ref = self.journal.put_object(state, result)
            child["checkpoint_ref"] = result_ref
            for suspension in state["records"].values():
                if (
                    suspension["contract_id"] == "SuspensionRecord"
                    and key in suspension["child_refs"]
                    and suspension["state"] in {"WAITING", "REGISTERING"}
                ):
                    suspension["state"] = "WAKE_PENDING"
                    suspension["updated_at"] = _now()
                    state["outbox"].append(
                        {
                            "kind": "wakeup",
                            "suspension_id": suspension["suspension_id"],
                            "revision": suspension["revision"],
                        },
                    )

        self.journal.commit(mut)

    def register_parent_wait(
        self,
        suspension_id: str,
        child_keys: list[str],
        checkpoint_ref: dict,
        cursor_ref: str,
    ) -> dict:
        identity = self.identity

        def mut(state: dict) -> None:
            # F3 same-tx re-check: children already SUCCEEDED => WAKE_PENDING,
            # never WAITING (the completion side may have committed first).
            all_done = all(
                state["records"][k]["state"] == "SUCCEEDED" for k in child_keys
            )
            suspension = {
                "schema_version": 1,
                "contract_id": "SuspensionRecord",
                "scope": identity.scope,
                "run_id": identity.run_id,
                "suspension_id": suspension_id,
                "reason": "WAIT_CHILDREN",
                "last_model_checkpoint_ref": checkpoint_ref,
                "batch_ref": None,
                "child_refs": child_keys,
                "pending_actions": [],
                "approval_refs": [],
                "environment_ref": identity.environment_ref,
                "resume_mode": "RESUME_CHILDREN",
                "resume_cursor_ref": cursor_ref,
                "revision": 0,
                "fencing_token": identity.fencing_token,
                "state": "WAKE_PENDING" if all_done else "WAITING",
                "created_at": _now(),
                "updated_at": _now(),
            }
            self.journal.put_record(state, suspension_id, suspension)
            if all_done:
                state["outbox"].append(
                    {
                        "kind": "wakeup",
                        "suspension_id": suspension_id,
                        "revision": 0,
                    },
                )

        self.journal.commit(mut)
        record = self.journal.get_record(suspension_id)
        if record is None:
            raise KeyError(f"suspension {suspension_id} not committed")
        return record

    def deliver_wakeup(self, suspension_id: str, revision: int) -> bool:
        """Idempotent Outbox consumer. True only for the first delivery."""
        dedup = f"{suspension_id}:{revision}"
        processed = self.journal.state().setdefault("processed", [])
        if dedup in processed:
            return False

        def mut(state: dict) -> None:
            state.setdefault("processed", []).append(dedup)
            suspension = state["records"][suspension_id]
            if suspension["state"] in {"WAITING", "WAKE_PENDING"}:
                suspension["state"] = "RESUMING"
                suspension["revision"] += 1
                suspension["updated_at"] = _now()

        self.journal.commit(mut)
        return True

    def resolve(self, suspension_id: str) -> None:
        def mut(state: dict) -> None:
            suspension = state["records"][suspension_id]
            suspension["state"] = "RESOLVED"
            suspension["revision"] += 1
            suspension["updated_at"] = _now()

        self.journal.commit(mut)
