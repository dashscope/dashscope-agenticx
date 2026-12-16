# -*- coding: utf-8 -*-
"""S11/S05 — single-source-of-truth source admission + anti-recursion.

This module is the ONLY place that decides whether a task snapshot may become
an auto-learning source (development plan §4.7, skills spec §5.2/§5.2.1). The
frozen TaskKind enum (M0-B) is read from the contract, never re-declared here.

Admission rule: ``AUTO_ALLOWED`` is reachable ONLY from a ROOT BUSINESS task
that is not a child run, under an enabled policy with a trusted origin, and
never from learning output. Every non-business kind and EVERY child run
(including business child runs) is EXCLUDED, or REQUIRES_AUTHORIZATION through
the separate manual path. Manual selection never relaxes the auto rule.

``dedup_key`` binds scope + frozen source snapshot digest + base skill digest +
policy revision + candidate_type so re-delivery is idempotent and a policy edit
creates a NEW key rather than mutating an admitted trigger.

Pure logic over frozen JSON; no model, gateway or database driver.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from ..contracts.errors import ContractError

_CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts"


class LearningRejected(ContractError):
    """A learning admission/build/lifecycle gate failed (SkillRejected)."""

    code = "learning_rejected"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@lru_cache(maxsize=1)
def task_kinds() -> frozenset[str]:
    """The frozen M0-B TaskKind enum (single source, never re-listed)."""
    schema = json.loads(
        (
            _CONTRACTS_DIR / "schemas" / "M0-B" / "TaskKind.schema.json"
        ).read_text(
            encoding="utf-8",
        ),
    )
    return frozenset(schema["properties"]["kind"]["enum"])


def decide_admission(
    *,
    source_task_kind: str,
    is_root_task: bool,
    is_child_run: bool,
    policy_enabled: bool,
    source_origin_trusted: bool,
    is_learning_output: bool = False,
    manual_selected: bool = False,
    authorization_ref: str | None = None,
) -> tuple[str, str | None]:
    """Return ``(admission, exclusion_reason)`` for a candidate source.

    ``AUTO_ALLOWED`` only for a root business task that is not a child run,
    under an enabled policy with a trusted origin and never learning output.
    ``EXCLUDED`` always carries a non-sensitive reason; the manual path
    (``REQUIRES_AUTHORIZATION``) and ``AUTO_ALLOWED`` carry ``None``.
    """
    if source_task_kind not in task_kinds():
        return "EXCLUDED", "unknown_kind"
    # Learning output is NEVER a source — no self-feeding loop, even manually.
    if is_learning_output:
        return "EXCLUDED", "learning_output_not_source"
    if not source_origin_trusted:
        return "EXCLUDED", "unknown_origin"
    # Manual selection requires an authenticated authorization record cited by
    # the source origin. It NEVER yields AUTO_ALLOWED and never relaxes the
    # auto rule for child runs / non-business kinds.
    if manual_selected and authorization_ref:
        return "REQUIRES_AUTHORIZATION", None
    if not policy_enabled:
        return "EXCLUDED", "policy_disabled"
    if is_child_run:
        return "EXCLUDED", "child_run"
    if source_task_kind != "business":
        return "EXCLUDED", "non_business_kind"
    if not is_root_task:
        return "EXCLUDED", "non_root_task"
    return "AUTO_ALLOWED", None


def dedup_key(
    scope: dict,
    source_snapshot_digest: str,
    base_skill_digest: str | None,
    learning_policy_revision: int,
    candidate_type: str,
) -> str:
    """Deterministic key: scope+snapshot+base skill+policy revision+type.

    Matches ``LearningTrigger.dedup_key`` construction; re-delivery of the same
    frozen terminal snapshot yields the SAME key (idempotent, proposes once).
    """
    payload = {
        "scope": {
            "deployment_id": scope["deployment_id"],
            "tenant_id": scope["tenant_id"],
            "workspace_id": scope["workspace_id"],
        },
        "source_snapshot_digest": source_snapshot_digest,
        "base_skill_digest": base_skill_digest,
        "learning_policy_revision": learning_policy_revision,
        "candidate_type": candidate_type,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
