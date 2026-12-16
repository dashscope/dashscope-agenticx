# -*- coding: utf-8 -*-
"""J07 acceptance status / final artifact / idempotent event projection (M4-B).

turn.finished is NOT acceptance completion. A SUCCEEDED run without
verification evidence projects UNVERIFIED (counted separately from FAILED);
only a verified terminal success with a final artifact is ACCEPTED.
Projection is idempotent: re-projecting the same authoritative run state
yields the same acceptance record, so duplicate event delivery never
double-counts.
"""

from __future__ import annotations

_TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


class AcceptanceProjection:
    """Idempotent acceptance projection over authoritative Run state."""

    @staticmethod
    def project(
        run: dict,
        *,
        verified: bool,
        artifact_ref: str | None = None,
    ) -> dict:
        state = run["state"]
        if state == "SUCCEEDED":
            acceptance = (
                "ACCEPTED" if verified and artifact_ref else "UNVERIFIED"
            )
        elif state == "FAILED":
            acceptance = "FAILED"
        elif state == "CANCELLED":
            acceptance = "CANCELLED"
        elif state == "NEEDS_RECONCILIATION":
            acceptance = "NEEDS_RECONCILIATION"
        else:
            acceptance = "IN_PROGRESS"
        return {
            "run_id": run["run_id"],
            "task_id": run["task_id"],
            "run_state": state,
            "acceptance_state": acceptance,
            "artifact_ref": artifact_ref if acceptance == "ACCEPTED" else None,
        }

    @staticmethod
    def turn_finished(run: dict) -> bool:
        return run["state"] in _TERMINAL or run["state"] in (
            "WAITING_APPROVAL",
            "WAITING_EXTERNAL",
        )

    @staticmethod
    def tally(projections: list[dict]) -> dict:
        counts: dict[str, int] = {}
        for projection in projections:
            key = projection["acceptance_state"]
            counts[key] = counts.get(key, 0) + 1
        return counts
