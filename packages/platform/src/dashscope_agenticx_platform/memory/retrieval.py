# -*- coding: utf-8 -*-
"""P02/P03 — deterministic memory retrieval, trimming and cache keys (M7).

Rank+trim is DETERMINISTIC: stable ordering by (scope, kind, relevance,
confidence, source_revision), then trim to total_budget/per_item_budget, so
the same inputs + revision always yield the same injected set and the same
sha256 audit digest over the injected ids/digests.

Hard rules enforced here (the policy schema cannot express them):

* only VALID records inject; non-VALID is never trimmed back to validity;
* mode OFF injects nothing; METADATA never returns bodies; AUTHORIZED_
  CONTENT/DIAGNOSTIC body reads need a live authorization (and DIAGNOSTIC
  an independent inspector purpose) — otherwise degrade to metadata;
* allowed_sources is an allow-list (empty -> nothing); relevance_threshold
  filters OPTIONAL context only;
* necessary facts (constraints, user corrections, pinned Oracle facts) are
  retained BEFORE optional context and never dropped by trimming; if they
  cannot fit the run degrades EXPLICITLY (omission reported);
* dedup NONE/FINGERPRINT/SOURCE_REVISION never loses a necessary fact;
* version_filter pins a min_version floor and (pin_digest) rejects silently
  changed bodies; TTL is evaluated against the platform clock;
* time_budget_ms: on timeout continue with the already-ranked necessary
  facts and record the degradation — never block;
* cache_key includes scope + permissions version + policy revision +
  revocation epoch so a snapshot never hits across tenants or after a
  revocation; revoked sources are re-validated on every retrieve.

Pure logic over frozen JSON; no model, gateway or database driver.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from ..repositories.base import _now
from .policy import validate_memory_policy
from .record import POLICY_KINDS, MemoryRejected


def _canonical(payload) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _as_utc(now: str | datetime | None) -> datetime:
    if now is None:
        return _parse_ts(_now())
    if isinstance(now, datetime):
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now
    return _parse_ts(now)


def _version_tuple(text) -> tuple[int, ...]:
    return tuple(
        int(piece) if piece.isdigit() else 0 for piece in str(text).split(".")
    )


def _version_at_least(version, floor: str) -> bool:
    left = _version_tuple(version)
    right = _version_tuple(floor)
    width = max(len(left), len(right))
    left = left + (0,) * (width - len(left))
    right = right + (0,) * (width - len(right))
    return left >= right


def cache_key(
    scope: dict,
    *,
    permissions_version: str | int,
    policy_revision: int,
    task: str,
    revocation_epoch: int = 0,
) -> str:
    """P03 snapshot key: scope+permission+version+policy+task+revocation.

    A key never collides across tenants/workspaces, permission versions,
    policy revisions or revocation epochs, so a cached snapshot can never
    serve a revoked source or another tenant's memory.
    """
    payload = {
        "scope": dict(scope),
        "permissions_version": permissions_version,
        "policy_revision": policy_revision,
        "task": task,
        "revocation_epoch": revocation_epoch,
    }
    return _sha256(_canonical(payload))


@dataclass(frozen=True)
class RetrievalResult:
    """Ordered injected set + audit digest + explicit degradation info."""

    injected: tuple[dict, ...]
    audit_digest: str
    degradations: tuple[str, ...] = ()
    omitted_necessary: tuple[str, ...] = ()


def _body_access(mode: str, ctx: dict, degradations: list[str]) -> bool:
    if mode not in {"AUTHORIZED_CONTENT", "DIAGNOSTIC"}:
        return False
    if not ctx.get("authorization_ref"):
        degradations.append("authorization_missing")
        return False
    if mode == "DIAGNOSTIC" and not ctx.get("inspector_purpose"):
        degradations.append("diagnostic_requires_inspector")
        return False
    return True


def _admit(
    records: list[dict],
    policy: dict,
    ctx: dict,
    now_dt: datetime,
    necessary_ids: frozenset,
    degradations: list[str],
) -> list[tuple[dict, float, bool]]:
    scope = policy["scope"]
    key = (
        scope["deployment_id"],
        scope["tenant_id"],
        scope["workspace_id"],
    )
    allowed = policy["allowed_sources"]
    vfilter = policy["version_filter"]
    pinned = ctx.get("pinned_digests", {})
    relevance_map = ctx.get("relevance", {})
    threshold = policy["relevance_threshold"]
    admitted: list[tuple[dict, float, bool]] = []
    for rec in records:
        rec_scope = rec.get("scope", {})
        rec_key = (
            rec_scope.get("deployment_id"),
            rec_scope.get("tenant_id"),
            rec_scope.get("workspace_id"),
        )
        if rec_key != key:
            continue
        if rec["validity"] != "VALID" or rec["kind"] in POLICY_KINDS:
            continue
        expires = rec["expires_at"]
        if expires is not None and _parse_ts(expires) <= now_dt:
            degradations.append("ttl_expired")
            continue
        if not any(rec["source_ref"].startswith(a) for a in allowed):
            continue
        if vfilter["min_version"] is not None and not _version_at_least(
            rec["content_ref"].get("schema_version", rec["schema_version"]),
            vfilter["min_version"],
        ):
            degradations.append("version_filtered")
            continue
        if vfilter["pin_digest"]:
            pin = pinned.get(rec["memory_id"])
            if pin is not None and pin != rec["content_ref"].get("digest"):
                degradations.append("digest_mismatch")
                continue
        relevance = float(
            relevance_map.get(rec["memory_id"], rec["confidence"]),
        )
        necessary = rec["memory_id"] in necessary_ids
        if not necessary and relevance < threshold:
            continue
        admitted.append((rec, relevance, necessary))
    return admitted


def _dedup_key(rec: dict, dedup: str):
    if dedup == "FINGERPRINT":
        return rec["content_ref"].get("digest")
    return (rec["source_ref"], rec["source_revision"])


def _rank(
    candidates: list[tuple[dict, float, bool]],
    policy: dict,
    ctx: dict,
    degradations: list[str],
    start: float,
) -> list[tuple[dict, float, bool]]:
    def _sort_key(item: tuple[dict, float, bool]):
        rec, relevance, _ = item
        rec_scope = rec["scope"]
        return (
            rec_scope["deployment_id"],
            rec_scope["tenant_id"],
            rec_scope["workspace_id"],
            rec["kind"],
            -relevance,
            -rec["confidence"],
            -rec["source_revision"],
            rec["memory_id"],
        )

    necessary = sorted((i for i in candidates if i[2]), key=_sort_key)
    optional = sorted((i for i in candidates if not i[2]), key=_sort_key)
    dedup = policy["dedup_policy"]
    seen: set = set()
    if dedup != "NONE":
        for rec, _, _ in necessary:
            seen.add(_dedup_key(rec, dedup))
    ordered = list(necessary)
    clock = ctx.get("clock") or time.monotonic
    deadline = policy["time_budget_ms"] / 1000.0
    timed_out = False
    for item in optional:
        if dedup != "NONE":
            key = _dedup_key(item[0], dedup)
            if key in seen:
                continue
            seen.add(key)
        if deadline > 0:
            if clock() - start > deadline:
                timed_out = True
                break
        ordered.append(item)
    if timed_out:
        degradations.append("time_budget_exceeded")
    return ordered


def _read_body(
    rec: dict,
    bodies_allowed: bool,
    vfilter: dict,
    objects: dict,
    degradations: list[str],
) -> tuple[bool, str | None]:
    """Return (skip_record, body). Bodies come only from the object double."""
    if not bodies_allowed:
        return False, None
    raw = objects.get(rec["content_ref"]["ref"])
    if raw is None:
        degradations.append("body_unavailable")
        return False, None
    if vfilter["pin_digest"] and _sha256(raw) != rec["content_ref"].get(
        "digest",
    ):
        degradations.append("digest_mismatch")
        return True, None
    return False, raw


def _fit_optional(
    item: dict,
    size: int,
    per_item: int,
    total: int,
    used: int,
    degradations: list[str],
) -> bool:
    if size > per_item:
        body = item.get("body")
        if body is None:
            degradations.append("per_item_trimmed")
            return False
        keep = per_item - (size - len(body))
        if keep <= 0:
            degradations.append("per_item_trimmed")
            return False
        item["body"] = body[:keep]
        degradations.append("body_trimmed")
        if len(_canonical(item)) > per_item:
            degradations.append("per_item_trimmed")
            return False
    if used + len(_canonical(item)) > total:
        degradations.append("budget_trimmed")
        return False
    return True


def _inject(
    ordered: list[tuple[dict, float, bool]],
    policy: dict,
    bodies_allowed: bool,
    ctx: dict,
    degradations: list[str],
) -> tuple[list[dict], list[str]]:
    injected: list[dict] = []
    omitted: list[str] = []
    used = 0
    total = policy["total_budget"]
    per_item = policy["per_item_budget"]
    objects = ctx.get("objects", {})
    for rec, relevance, necessary in ordered:
        item = {
            "memory_id": rec["memory_id"],
            "kind": rec["kind"],
            "relevance": relevance,
            "confidence": rec["confidence"],
            "source_ref": rec["source_ref"],
            "source_revision": rec["source_revision"],
            "content_digest": rec["content_ref"].get("digest"),
            "necessary": necessary,
        }
        skip, body = _read_body(
            rec,
            bodies_allowed,
            policy["version_filter"],
            objects,
            degradations,
        )
        if skip:
            continue
        if body is not None:
            item["body"] = body
        size = len(_canonical(item))
        if necessary:
            if size > per_item or used + size > total:
                omitted.append(rec["memory_id"])
                degradations.append("necessary_omitted")
                continue
        else:
            if not _fit_optional(
                item,
                size,
                per_item,
                total,
                used,
                degradations,
            ):
                continue
            size = len(_canonical(item))
        injected.append(item)
        used += size
    return injected, omitted


def _result(
    injected: list[dict],
    degradations: list[str],
    omitted: list[str] | tuple = (),
) -> RetrievalResult:
    audit = [
        {"memory_id": i["memory_id"], "content_digest": i["content_digest"]}
        for i in injected
    ]
    return RetrievalResult(
        injected=tuple(injected),
        audit_digest=_sha256(_canonical(audit)),
        degradations=tuple(dict.fromkeys(degradations)),
        omitted_necessary=tuple(omitted),
    )


def retrieve(
    records: list[dict],
    policy: dict,
    *,
    necessary_ids: frozenset = frozenset(),
    now: str | datetime | None = None,
    task_context: dict | None = None,
) -> RetrievalResult:
    """Deterministic rank+trim under the policy; never mutates inputs.

    ``task_context`` may carry: ``relevance`` (memory_id -> score overrides
    for optional ranking), ``authorization_ref`` (live body authorization),
    ``inspector_purpose`` (DIAGNOSTIC independent purpose), ``objects``
    (ref -> body object-store double), ``pinned_digests`` (memory_id ->
    expected digest) and ``clock`` (monotonic seconds callable).
    """
    validation = validate_memory_policy(policy)
    if not validation.valid:
        raise MemoryRejected(validation.reason or "policy_invalid")
    ctx = dict(task_context or {})
    clock = ctx.get("clock") or time.monotonic
    start = clock()
    degradations: list[str] = []
    if policy["mode"] == "OFF":
        return _result([], degradations)
    bodies_allowed = _body_access(policy["mode"], ctx, degradations)
    candidates = _admit(
        records,
        policy,
        ctx,
        _as_utc(now),
        necessary_ids,
        degradations,
    )
    ordered = _rank(candidates, policy, ctx, degradations, start)
    injected, omitted = _inject(
        ordered,
        policy,
        bodies_allowed,
        ctx,
        degradations,
    )
    return _result(injected, degradations, omitted)
