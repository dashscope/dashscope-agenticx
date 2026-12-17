# -*- coding: utf-8 -*-
"""J07 acceptance status / final artifact / idempotent event projection (M4-B).

turn.finished is NOT acceptance completion. A SUCCEEDED run without
verification evidence projects UNVERIFIED (counted separately from FAILED);
only a verified terminal success with a final artifact AND a trusted receipt
binding the evidence is ACCEPTED. Projection is idempotent: re-projecting the
same authoritative run state yields the same acceptance record, so duplicate
event delivery never double-counts. tally counts each ROOT task once (child
runs/retries never inflate acceptance), surfacing the most actionable state.
"""

from __future__ import annotations

_TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
# Lower index wins: an ACCEPTED root is accepted; otherwise surface the most
# actionable blocking state across its runs.
_STATE_PRIORITY = (
    "ACCEPTED",
    "NEEDS_RECONCILIATION",
    "UNVERIFIED",
    "FAILED",
    "CANCELLED",
    "IN_PROGRESS",
)
_RANK = {state: i for i, state in enumerate(_STATE_PRIORITY)}


class AcceptanceProjection:
    """Idempotent acceptance projection over authoritative Run state."""

    @staticmethod
    def project(
        run: dict,
        *,
        verified: bool,
        artifact_ref: str | None = None,
        receipt_ref: str | None = None,
        rule_version: str,
    ) -> dict:
        state = run["state"]
        if state == "SUCCEEDED":
            acceptance = (
                "ACCEPTED"
                if verified and artifact_ref and receipt_ref
                else "UNVERIFIED"
            )
        elif state == "FAILED":
            acceptance = "FAILED"
        elif state == "CANCELLED":
            acceptance = "CANCELLED"
        elif state == "NEEDS_RECONCILIATION":
            acceptance = "NEEDS_RECONCILIATION"
        else:
            acceptance = "IN_PROGRESS"
        accepted = acceptance == "ACCEPTED"
        return {
            "run_id": run["run_id"],
            "task_id": run["task_id"],
            "root_task_id": run.get("root_task_id", run["task_id"]),
            "run_state": state,
            "acceptance_state": acceptance,
            "artifact_ref": artifact_ref if accepted else None,
            "receipt_ref": receipt_ref if accepted else None,
            "acceptance_rule_version": rule_version,
        }

    @staticmethod
    def turn_finished(run: dict) -> bool:
        return run["state"] in _TERMINAL or run["state"] in (
            "WAITING_APPROVAL",
            "WAITING_EXTERNAL",
        )

    @staticmethod
    def tally(projections: list[dict]) -> dict:
        best: dict[str, str] = {}
        for projection in projections:
            root = projection["root_task_id"]
            state = projection["acceptance_state"]
            if root not in best or _RANK[state] < _RANK[best[root]]:
                best[root] = state
        counts: dict[str, int] = {}
        for state in best.values():
            counts[state] = counts.get(state, 0) + 1
        return counts
