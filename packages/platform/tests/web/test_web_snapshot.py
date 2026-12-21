# -*- coding: utf-8 -*-
"""M8 snapshot registry: frozen-catalog validation, revision pinning, drift
guard, snapshot-derived typed-client/schema-form descriptors, fixtures."""

# pylint: disable=redefined-outer-name,protected-access
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.assets._schema import contract_errors
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.web import (
    SnapshotRegistry,
    WebRejected,
    catalog_digest,
    fixture_catalog,
    frozen_negative_catalogs,
    frozen_positive_catalogs,
    interface_digest,
    validate_catalog,
)
from dashscope_agenticx_platform.web.snapshot import (
    ContractSnapshot,
    schema_form_descriptor,
    typed_client_descriptor,
)


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


def test_frozen_positive_catalogs_are_valid():
    catalogs = frozen_positive_catalogs()
    assert len(catalogs) == 4
    for catalog in catalogs:
        assert contract_errors("PlatformAPIContract", catalog, "M0-D") == []
        assert validate_catalog(catalog).valid


def test_frozen_negative_catalogs_are_rejected():
    negatives = frozen_negative_catalogs()
    assert len(negatives) == 7
    for name, catalog in negatives:
        validation = validate_catalog(catalog)
        assert not validation.valid, name
        assert validation.reason == "schema_invalid", name


def test_catalog_factory_is_schema_valid(catalog):
    assert contract_errors("PlatformAPIContract", catalog, "M0-D") == []
    kinds = {i["interface_kind"] for i in catalog["interfaces"]}
    assert kinds == {"command", "list", "event_stream"}


async def test_pin_stores_revision_and_digest(registry, catalog, scope):
    snapshot = await _tx(scope, lambda u: registry.pin(u, catalog))
    assert snapshot.revision == catalog["revision"]
    assert snapshot.digest == catalog_digest(catalog)
    assert snapshot.catalog_id == "web-catalog"
    assert registry.require("web-catalog").digest == snapshot.digest


async def test_pin_is_staged_until_commit(registry, catalog, scope):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    snapshot = registry.pin(uow, catalog)
    assert registry.get("web-catalog") is None
    await uow.commit()
    assert registry.require("web-catalog").digest == snapshot.digest


async def test_pin_rollback_discards_the_pin(registry, catalog, scope):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    registry.pin(uow, catalog)
    await uow.rollback()
    assert registry.get("web-catalog") is None


async def test_same_revision_same_digest_is_idempotent(
    registry,
    catalog,
    scope,
):
    first = await _tx(scope, lambda u: registry.pin(u, catalog))
    second = await _tx(scope, lambda u: registry.pin(u, catalog))
    assert first == second


async def test_drift_without_revision_bump_is_rejected(
    registry,
    catalog,
    make_catalog,
    scope,
):
    await _tx(scope, lambda u: registry.pin(u, catalog))
    changed = make_catalog(revision=catalog["revision"])
    changed["interfaces"][0]["path"] = "/api/v2/tasks"
    with pytest.raises(WebRejected) as exc:
        await _tx(scope, lambda u: registry.pin(u, changed))
    assert exc.value.reason == "contract_drift"
    assert registry.require("web-catalog").digest == catalog_digest(catalog)


async def test_revision_bump_accepts_changed_interfaces(
    registry,
    catalog,
    make_catalog,
    scope,
):
    await _tx(scope, lambda u: registry.pin(u, catalog))
    changed = make_catalog(revision=2)
    changed["interfaces"][0]["path"] = "/api/v2/tasks"
    snapshot = await _tx(scope, lambda u: registry.pin(u, changed))
    assert snapshot.revision == 2
    assert snapshot.digest != catalog_digest(catalog)
    assert registry.pinned("web-catalog", 1).digest == catalog_digest(catalog)


async def test_stale_revision_is_rejected(
    registry,
    catalog,
    make_catalog,
    scope,
):
    await _tx(scope, lambda u: registry.pin(u, make_catalog(revision=3)))
    with pytest.raises(WebRejected) as exc:
        await _tx(scope, lambda u: registry.pin(u, catalog))
    assert exc.value.reason == "stale_revision"


async def test_guard_drift_is_a_pure_check(registry, catalog, scope):
    await _tx(scope, lambda u: registry.pin(u, catalog))
    assert registry.guard_drift(catalog).valid
    drifted = {**catalog, "interfaces": list(catalog["interfaces"])}
    drifted["interfaces"][0] = {
        **drifted["interfaces"][0],
        "method": "PUT",
    }
    assert registry.guard_drift(drifted).reason == "contract_drift"


def test_unknown_catalog_and_interface_are_rejected(registry, catalog):
    with pytest.raises(WebRejected) as exc:
        registry.require("missing-catalog")
    assert exc.value.reason == "unknown_catalog"
    snapshot = _snapshot_of(catalog)
    with pytest.raises(WebRejected) as exc:
        snapshot.interface("nope")
    assert exc.value.reason == "unknown_interface"


def _snapshot_of(catalog):
    return ContractSnapshot(
        catalog_id=catalog["catalog_id"],
        revision=catalog["revision"],
        delivery_wave=catalog["delivery_wave"],
        digest=catalog_digest(catalog),
        interfaces=tuple(catalog["interfaces"]),
        pinned_at="2026-01-01T00:00:00Z",
    )


async def test_cross_scope_registry_never_sees_another_scope_pin(
    store,
    catalog,
    scope,
    other_scope,
):
    registry = SnapshotRegistry(store, scope)
    await _tx(scope, lambda u: registry.pin(u, catalog))
    foreign = SnapshotRegistry(store, other_scope)
    assert foreign.get("web-catalog") is None
    with pytest.raises(WebRejected):
        foreign.require("web-catalog")


def test_typed_client_descriptors_come_from_the_snapshot(catalog):
    snapshot = _snapshot_of(catalog)
    descriptors = snapshot.typed_clients()
    assert [d.name for d in descriptors] == [
        i["name"] for i in catalog["interfaces"]
    ]
    for descriptor, interface in zip(descriptors, catalog["interfaces"]):
        assert descriptor.path == interface["path"]
        assert descriptor.method == interface["method"]
        assert descriptor.interface_kind == interface["interface_kind"]
        assert descriptor.request_schema_ref == interface["request_schema_ref"]
        assert (
            descriptor.response_schema_ref == interface["response_schema_ref"]
        )
        assert descriptor.error_model_ref == interface["error_model_ref"]
        assert descriptor.resource == interface["authorization"]["resource"]
        assert descriptor.action == interface["authorization"]["action"]


def test_typed_client_tracks_snapshot_change(catalog, make_catalog):
    before = _snapshot_of(catalog).typed_clients()[0]
    changed = make_catalog(revision=2)
    changed["interfaces"][0]["response_schema_ref"] = "openapi://M0-D/v2:1"
    after = _snapshot_of(changed).typed_clients()[0]
    assert before.response_schema_ref != after.response_schema_ref
    assert before.name == after.name


def test_schema_form_descriptors_come_from_the_snapshot(catalog):
    forms = {f.interface_name: f for f in _snapshot_of(catalog).schema_forms()}
    command = forms["create_task"]
    assert command.requires_body
    assert command.idempotency_domain == "task-create"
    assert command.idempotency_ttl_seconds == 86400
    listing = forms["list_tasks"]
    assert not listing.requires_body
    assert listing.cursor_based
    assert listing.max_page_size == 100
    assert ("created_at", "desc") in listing.sort_fields
    assert ("state", ("eq", "in")) in listing.filter_fields
    stream = forms["run_events"]
    assert stream.idempotency_domain is None
    assert not stream.cursor_based


def test_schema_form_descriptor_reads_attachment_flow(frozen_interface):
    interface = frozen_interface("API-D", "upload_attachment")
    form = schema_form_descriptor(interface)
    assert form.attachment_protocol == "staging_then_committed"
    assert form.requires_body


def test_safe_refs_only_descriptor_is_derived(frozen_interface):
    interface = frozen_interface("API-C", "recovery_signout")
    descriptor = typed_client_descriptor(interface)
    assert descriptor.returns_safe_refs_only
    assert "recovery_signout" in descriptor.independent_capabilities


def test_snapshot_catalog_roundtrip(catalog):
    snapshot = _snapshot_of(catalog)
    assert snapshot.catalog() == catalog
    assert interface_digest(catalog["interfaces"][0]) == interface_digest(
        snapshot.interface("create_task"),
    )


def test_duplicate_names_and_routes_are_rejected(catalog, make_catalog):
    duplicated = make_catalog(
        interfaces=[catalog["interfaces"][0], catalog["interfaces"][0]],
    )
    assert validate_catalog(duplicated).reason == "duplicate_interface_name"
    renamed = make_catalog(
        interfaces=[
            catalog["interfaces"][0],
            {**catalog["interfaces"][0], "name": "create_task_copy"},
        ],
    )
    assert validate_catalog(renamed).reason == "duplicate_interface_route"


async def test_invalid_catalog_pin_is_rejected(registry, catalog, scope):
    broken = {**catalog, "interfaces": []}
    with pytest.raises(WebRejected) as exc:
        await _tx(scope, lambda u: registry.pin(u, broken))
    assert exc.value.reason == "schema_invalid"


def test_fixture_catalog_unknown_wave_is_rejected():
    with pytest.raises(WebRejected) as exc:
        fixture_catalog("API-Z")
    assert exc.value.reason == "unknown_delivery_wave"
