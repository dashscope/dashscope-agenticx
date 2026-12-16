# -*- coding: utf-8 -*-
"""P02/P03 retrieval: deterministic rank+trim, mode/body authorization gates,
necessary-fact retention, dedup, version/digest pinning, TTL, time budget and
tenant-safe snapshot cache keys."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib
import json

import pytest

from dashscope_agenticx_platform.memory import (
    MemoryRejected,
    cache_key,
    retrieve,
)

_NOW = "2026-12-16T00:00:00Z"


def _ids(result):
    return [item["memory_id"] for item in result.injected]


def _item_size(item):
    return len(json.dumps(item, sort_keys=True, separators=(",", ":")))


def _with_body(make_record, body="memory body text", **kwargs):
    digest = "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()
    return make_record(digest=digest, **kwargs)


def test_off_injects_nothing(make_record, make_policy):
    policy = make_policy(
        mode="OFF",
        total_budget=0,
        per_item_budget=0,
        time_budget_ms=0,
        allowed_sources=[],
    )
    result = retrieve([make_record()], policy, now=_NOW)
    assert not result.injected
    assert not result.omitted_necessary


def test_metadata_never_returns_bodies(make_record, make_policy):
    record = _with_body(make_record)
    ctx = {
        "authorization_ref": "authz://read/1",
        "objects": {record["content_ref"]["ref"]: "memory body text"},
    }
    result = retrieve([record], make_policy(), now=_NOW, task_context=ctx)
    assert _ids(result) == ["mem-1"]
    assert all("body" not in item for item in result.injected)
    assert "authorization_missing" not in result.degradations


@pytest.mark.parametrize("validity", ["REVOKED", "SUPERSEDED", "EXPIRED"])
def test_non_valid_never_injected(make_record, make_policy, validity):
    record = make_record(
        validity=validity,
        expires_at="2026-12-15T00:00:00Z",
    )
    result = retrieve([record], make_policy(), now=_NOW)
    assert not result.injected


def test_empty_allowed_sources_injects_nothing(make_record, make_policy):
    policy = make_policy(allowed_sources=[])
    assert not retrieve([make_record()], policy, now=_NOW).injected


def test_allowed_sources_allow_list(make_record, make_policy):
    oracle = make_record("mem-oracle")
    correction = make_record("mem-corr", source_type="user_correction")
    policy = make_policy(allowed_sources=["oracle://"])
    result = retrieve([oracle, correction], policy, now=_NOW)
    assert _ids(result) == ["mem-oracle"]


def test_threshold_filters_optional_only(make_record, make_policy):
    low = make_record("mem-low", confidence=0.3)
    policy = make_policy(relevance_threshold=0.6)
    assert not retrieve([low], policy, now=_NOW).injected
    kept = retrieve(
        [low],
        policy,
        necessary_ids=frozenset({"mem-low"}),
        now=_NOW,
    )
    assert _ids(kept) == ["mem-low"]


def test_necessary_ranked_before_optional(make_record, make_policy):
    necessary = make_record("mem-nec", confidence=0.4)
    optional = make_record("mem-opt", confidence=0.99)
    result = retrieve(
        [optional, necessary],
        make_policy(),
        necessary_ids=frozenset({"mem-nec"}),
        now=_NOW,
    )
    assert _ids(result) == ["mem-nec", "mem-opt"]
    assert result.injected[0]["necessary"] is True
    assert result.injected[1]["necessary"] is False


def test_necessary_survives_budget_trim(make_record, make_policy):
    necessary = make_record("mem-nec", confidence=0.4)
    optional = make_record("mem-opt", confidence=0.99)
    base = retrieve(
        [necessary, optional],
        make_policy(),
        necessary_ids=frozenset({"mem-nec"}),
        now=_NOW,
    )
    size = _item_size(base.injected[0])
    tight = make_policy(total_budget=size + 100, per_item_budget=size + 100)
    result = retrieve(
        [necessary, optional],
        tight,
        necessary_ids=frozenset({"mem-nec"}),
        now=_NOW,
    )
    assert _ids(result) == ["mem-nec"]
    assert "budget_trimmed" in result.degradations
    assert not result.omitted_necessary


def test_necessary_omission_is_explicit(make_record, make_policy):
    necessary = make_record("mem-nec")
    tiny = make_policy(total_budget=5, per_item_budget=5)
    result = retrieve(
        [necessary],
        tiny,
        necessary_ids=frozenset({"mem-nec"}),
        now=_NOW,
    )
    assert not result.injected
    assert result.omitted_necessary == ("mem-nec",)
    assert "necessary_omitted" in result.degradations


def test_deterministic_order_and_audit_digest(make_record, make_policy):
    records = [
        make_record("mem-a", confidence=0.9),
        make_record("mem-b", kind="preference", confidence=0.8),
        make_record("mem-c", confidence=0.95),
    ]
    policy = make_policy()
    first = retrieve(records, policy, now=_NOW)
    second = retrieve(list(reversed(records)), policy, now=_NOW)
    assert _ids(first) == _ids(second)
    assert first.audit_digest == second.audit_digest
    assert first.audit_digest.startswith("sha256:")


def test_audit_digest_tracks_content_digest(make_record, make_policy):
    record = make_record()
    first = retrieve([record], make_policy(), now=_NOW)
    changed = make_record(digest="sha256:" + "f" * 64)
    second = retrieve([changed], make_policy(), now=_NOW)
    assert first.audit_digest != second.audit_digest


def test_relevance_ordering_desc(make_record, make_policy):
    records = [make_record("mem-a"), make_record("mem-b")]
    ctx = {"relevance": {"mem-a": 0.7, "mem-b": 0.95}}
    result = retrieve(records, make_policy(), now=_NOW, task_context=ctx)
    assert _ids(result) == ["mem-b", "mem-a"]


def test_dedup_none_keeps_duplicates(make_record, make_policy):
    shared = "oracle://business-result/shared"
    records = [
        make_record("mem-a", source_ref=shared),
        make_record("mem-b", source_ref=shared),
    ]
    policy = make_policy(dedup_policy="NONE")
    assert _ids(retrieve(records, policy, now=_NOW)) == ["mem-a", "mem-b"]


def test_dedup_source_revision_collapses(make_record, make_policy):
    shared = "oracle://business-result/shared"
    records = [
        make_record("mem-a", source_ref=shared),
        make_record("mem-b", source_ref=shared),
    ]
    policy = make_policy(dedup_policy="SOURCE_REVISION")
    assert _ids(retrieve(records, policy, now=_NOW)) == ["mem-a"]


def test_dedup_fingerprint_collapses(make_record, make_policy):
    digest = "sha256:" + "a" * 64
    records = [
        make_record("mem-a", digest=digest),
        make_record("mem-b", digest=digest),
    ]
    policy = make_policy(dedup_policy="FINGERPRINT")
    assert _ids(retrieve(records, policy, now=_NOW)) == ["mem-a"]


def test_dedup_never_loses_necessary(make_record, make_policy):
    shared = "oracle://business-result/shared"
    necessary = make_record("mem-nec", source_ref=shared, confidence=0.4)
    optional = make_record("mem-opt", source_ref=shared, confidence=0.99)
    policy = make_policy(dedup_policy="SOURCE_REVISION")
    result = retrieve(
        [optional, necessary],
        policy,
        necessary_ids=frozenset({"mem-nec"}),
        now=_NOW,
    )
    assert _ids(result) == ["mem-nec"]


def test_dedup_keeps_all_necessary_facts(make_record, make_policy):
    shared = "oracle://business-result/shared"
    records = [
        make_record("mem-n1", source_ref=shared),
        make_record("mem-n2", source_ref=shared),
    ]
    policy = make_policy(dedup_policy="SOURCE_REVISION")
    result = retrieve(
        records,
        policy,
        necessary_ids=frozenset({"mem-n1", "mem-n2"}),
        now=_NOW,
    )
    assert _ids(result) == ["mem-n1", "mem-n2"]


def test_min_version_floor(make_record, make_policy):
    record = make_record(content_schema_version=1)
    floored = make_policy(min_version="1.1.0")
    result = retrieve([record], floored, now=_NOW)
    assert not result.injected
    assert "version_filtered" in result.degradations
    assert _ids(retrieve([record], make_policy(min_version="1.0.0"))) == [
        "mem-1",
    ]


def test_pin_digest_rejects_changed_pin(make_record, make_policy):
    record = make_record()
    ctx = {"pinned_digests": {"mem-1": "sha256:" + "f" * 64}}
    result = retrieve([record], make_policy(), now=_NOW, task_context=ctx)
    assert not result.injected
    assert "digest_mismatch" in result.degradations


def test_authorized_content_requires_authorization(make_record, make_policy):
    record = _with_body(make_record)
    ctx = {"objects": {record["content_ref"]["ref"]: "memory body text"}}
    policy = make_policy(mode="AUTHORIZED_CONTENT")
    result = retrieve([record], policy, now=_NOW, task_context=ctx)
    assert _ids(result) == ["mem-1"]
    assert "body" not in result.injected[0]
    assert "authorization_missing" in result.degradations


def test_authorized_content_returns_body(make_record, make_policy):
    record = _with_body(make_record)
    ctx = {
        "authorization_ref": "authz://read/1",
        "objects": {record["content_ref"]["ref"]: "memory body text"},
    }
    policy = make_policy(mode="AUTHORIZED_CONTENT")
    result = retrieve([record], policy, now=_NOW, task_context=ctx)
    assert result.injected[0]["body"] == "memory body text"


def test_diagnostic_requires_inspector_purpose(make_record, make_policy):
    record = _with_body(make_record)
    ctx = {
        "authorization_ref": "authz://diag/1",
        "objects": {record["content_ref"]["ref"]: "memory body text"},
    }
    policy = make_policy(mode="DIAGNOSTIC")
    degraded = retrieve([record], policy, now=_NOW, task_context=ctx)
    assert "body" not in degraded.injected[0]
    assert "diagnostic_requires_inspector" in degraded.degradations
    ctx["inspector_purpose"] = True
    full = retrieve([record], policy, now=_NOW, task_context=ctx)
    assert full.injected[0]["body"] == "memory body text"


def test_pin_digest_rejects_swapped_body(make_record, make_policy):
    record = _with_body(make_record, body="original body")
    ctx = {
        "authorization_ref": "authz://read/1",
        "objects": {record["content_ref"]["ref"]: "silently swapped body"},
    }
    policy = make_policy(mode="AUTHORIZED_CONTENT")
    result = retrieve([record], policy, now=_NOW, task_context=ctx)
    assert not result.injected
    assert "digest_mismatch" in result.degradations


def test_body_trimmed_to_per_item_budget(make_record, make_policy):
    body = "x" * 1000
    record = _with_body(make_record, body=body)
    ctx = {
        "authorization_ref": "authz://read/1",
        "objects": {record["content_ref"]["ref"]: body},
    }
    policy = make_policy(
        mode="AUTHORIZED_CONTENT",
        total_budget=4096,
        per_item_budget=400,
    )
    result = retrieve([record], policy, now=_NOW, task_context=ctx)
    assert len(result.injected) == 1
    assert len(result.injected[0]["body"]) < len(body)
    assert "body_trimmed" in result.degradations


def test_necessary_body_never_silently_truncated(make_record, make_policy):
    body = "x" * 1000
    record = _with_body(make_record, body=body)
    ctx = {
        "authorization_ref": "authz://read/1",
        "objects": {record["content_ref"]["ref"]: body},
    }
    policy = make_policy(
        mode="AUTHORIZED_CONTENT",
        total_budget=4096,
        per_item_budget=400,
    )
    result = retrieve(
        [record],
        policy,
        necessary_ids=frozenset({"mem-1"}),
        now=_NOW,
        task_context=ctx,
    )
    assert not result.injected
    assert result.omitted_necessary == ("mem-1",)
    assert "necessary_omitted" in result.degradations


def test_ttl_expired_against_platform_clock(make_record, make_policy):
    record = make_record(expires_at="2026-12-15T00:00:00Z")
    result = retrieve([record], make_policy(), now=_NOW)
    assert not result.injected
    assert "ttl_expired" in result.degradations
    future = make_record("mem-2", expires_at="2026-12-17T00:00:00Z")
    assert _ids(retrieve([future], make_policy(), now=_NOW)) == ["mem-2"]


def test_cross_scope_records_never_leak(make_record, make_policy):
    record = make_record()
    record["scope"] = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-2",
    }
    assert not retrieve([record], make_policy(), now=_NOW).injected


def test_policy_kind_rows_never_injected(make_record, make_policy):
    record = make_record(kind="permission")
    assert not retrieve([record], make_policy(), now=_NOW).injected


def test_time_budget_degrades_not_blocks(make_record, make_policy):
    necessary = make_record("mem-nec", confidence=0.4)
    optional = make_record("mem-opt", confidence=0.99)
    ticks = iter([0.0, 1.0, 1.0, 1.0])
    ctx = {"clock": lambda: next(ticks)}
    policy = make_policy(time_budget_ms=10)
    result = retrieve(
        [optional, necessary],
        policy,
        necessary_ids=frozenset({"mem-nec"}),
        now=_NOW,
        task_context=ctx,
    )
    assert _ids(result) == ["mem-nec"]
    assert "time_budget_exceeded" in result.degradations


def test_cache_key_never_hits_across_boundaries(scope):
    base = {
        "permissions_version": "v1",
        "policy_revision": 3,
        "task": "task-1",
    }
    key = cache_key(scope, **base)
    assert key == cache_key(scope, **base)
    other_tenant = {**scope, "tenant_id": "t-2"}
    assert cache_key(other_tenant, **base) != key
    assert cache_key(scope, **{**base, "permissions_version": "v2"}) != key
    assert cache_key(scope, **{**base, "policy_revision": 4}) != key
    assert cache_key(scope, **{**base, "task": "task-2"}) != key
    assert cache_key(scope, revocation_epoch=1, **base) != key


def test_invalid_policy_rejected(make_record, make_policy):
    policy = make_policy(total_budget=1, per_item_budget=2)
    with pytest.raises(MemoryRejected) as exc:
        retrieve([make_record()], policy, now=_NOW)
    assert exc.value.reason == "per_item_exceeds_total"


def test_retrieve_never_mutates_inputs(make_record, make_policy):
    records = [make_record()]
    policy = make_policy()
    snapshot = json.dumps([records, policy], sort_keys=True)
    retrieve(records, policy, now=_NOW)
    assert json.dumps([records, policy], sort_keys=True) == snapshot
