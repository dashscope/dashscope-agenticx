# -*- coding: utf-8 -*-
"""M8 contract snapshot registry (infra-independent, single source of truth).

The Web/BFF layer is generated FROM the frozen M0-D ``PlatformAPIContract``
catalog, never from a second hand-written JSON model:

* a catalog is validated against the frozen schema, then PINNED by
  ``catalog_id`` + ``revision`` with a canonical interface digest;
* a drift guard rejects a backend interface change that arrives without a
  revision bump (same catalog/revision, different digest => contract_drift);
* typed-client and schema-form descriptors are derived purely from the
  pinned snapshot, so a contract change regenerates the client surface;
* positive/negative fixture catalogs are loaded from the FROZEN M0-D
  fixtures shipped with the contract sign-out.

Pins stage into the caller's :class:`InMemoryUnitOfWork`; no HTTP client,
browser bundle or database driver is imported.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..assets._schema import contract_errors, contract_validator
from ..contracts.paths import contracts_dir
from ..contracts.uow import InMemoryUnitOfWork
from ..repositories.base import MemoryStore, _now, new_record
from ..skills.definition import DefinitionValidation
from .dto import WebRejected, content_digest

_CONTRACT = "PlatformAPIContract"
_BATCH = "M0-D"
_ENTITY = "ContractSnapshot"


def _fixtures_dir() -> Path:
    """Frozen M0-D fixture directory for the web contract snapshot."""
    return contracts_dir() / "fixtures" / _BATCH / _CONTRACT


_WAVE_FILES = {
    "API-A": "wave-a-task-admission-and-list.json",
    "API-B": "wave-b-task-retry-and-event-stream.json",
    "API-C": "wave-c-reconciliation-and-recovery-signout.json",
    "API-D": "wave-d-attachment-export-disposition.json",
}


def interface_digest(interface: dict) -> str:
    """Canonical digest of ONE frozen interface declaration."""
    return content_digest(interface)


def catalog_digest(catalog: dict) -> str:
    """Canonical digest of the catalog's interfaces (drift-guard input)."""
    return content_digest(catalog.get("interfaces", []))


def validate_catalog(catalog: dict) -> DefinitionValidation:
    """Frozen-schema validation plus catalog-level uniqueness invariants."""
    errors = contract_errors(_CONTRACT, catalog, batch=_BATCH)
    if errors:
        return DefinitionValidation(
            "REJECTED",
            "schema_invalid",
            tuple(errors),
        )
    names: set[str] = set()
    routes: set[tuple[str, str]] = set()
    for interface in catalog["interfaces"]:
        if interface["name"] in names:
            return DefinitionValidation("REJECTED", "duplicate_interface_name")
        names.add(interface["name"])
        route = (interface["method"], interface["path"])
        if route in routes:
            return DefinitionValidation(
                "REJECTED",
                "duplicate_interface_route",
            )
        routes.add(route)
    return DefinitionValidation("VALID")


def contract_def_errors(def_name: str, instance: dict) -> list[str]:
    """Validate against ONE frozen M0-D ``$def`` (refs stay resolved)."""
    base = contract_validator(_CONTRACT, batch=_BATCH)
    validator = base.evolve(
        schema={"$ref": f"#/$defs/{def_name}", "$defs": base.schema["$defs"]},
    )
    return [e.message for e in validator.iter_errors(instance)]


@dataclass(frozen=True)
class TypedClientDescriptor:
    """One generated typed-client method, derived from the snapshot only."""

    name: str
    wave: str
    path: str
    method: str
    interface_kind: str
    request_schema_ref: str | None
    response_schema_ref: str
    error_model_ref: str
    resource: str
    action: str
    purposes: tuple[str, ...]
    independent_capabilities: tuple[str, ...]
    returns_safe_refs_only: bool


@dataclass(frozen=True)
class SchemaFormDescriptor:
    """One generated schema-driven form/list descriptor (no local model)."""

    interface_name: str
    method: str
    request_schema_ref: str | None
    requires_body: bool
    idempotency_domain: str | None
    idempotency_ttl_seconds: int | None
    cursor_based: bool
    max_page_size: int | None
    sort_fields: tuple[tuple[str, str], ...]
    filter_fields: tuple[tuple[str, tuple[str, ...]], ...]
    attachment_protocol: str | None


def typed_client_descriptor(interface: dict) -> TypedClientDescriptor:
    """Derive a typed-client descriptor from a frozen interface dict."""
    authorization = interface["authorization"]
    return TypedClientDescriptor(
        name=interface["name"],
        wave=interface["wave"],
        path=interface["path"],
        method=interface["method"],
        interface_kind=interface["interface_kind"],
        request_schema_ref=interface["request_schema_ref"],
        response_schema_ref=interface["response_schema_ref"],
        error_model_ref=interface["error_model_ref"],
        resource=authorization["resource"],
        action=authorization["action"],
        purposes=tuple(authorization["purposes"]),
        independent_capabilities=tuple(
            authorization["independent_capabilities"],
        ),
        returns_safe_refs_only=interface["returns_safe_refs_only"],
    )


def schema_form_descriptor(interface: dict) -> SchemaFormDescriptor:
    """Derive a schema-form descriptor from a frozen interface dict."""
    idempotency = interface.get("idempotency") or {}
    pagination = interface.get("pagination") or {}
    attachment = interface.get("attachment_flow") or {}
    return SchemaFormDescriptor(
        interface_name=interface["name"],
        method=interface["method"],
        request_schema_ref=interface["request_schema_ref"],
        requires_body=interface["method"] in {"POST", "PUT", "PATCH"},
        idempotency_domain=idempotency.get("domain"),
        idempotency_ttl_seconds=idempotency.get("ttl_seconds"),
        cursor_based=bool(pagination.get("cursor_based", False)),
        max_page_size=pagination.get("max_page_size"),
        sort_fields=tuple(
            (s["field"], s["direction"]) for s in pagination.get("sort", [])
        ),
        filter_fields=tuple(
            (f["field"], tuple(f["operators"]))
            for f in pagination.get("filters", [])
        ),
        attachment_protocol=attachment.get("upload_protocol"),
    )


@dataclass(frozen=True)
class ContractSnapshot:
    """An immutable pinned catalog revision."""

    catalog_id: str
    revision: int
    delivery_wave: str
    digest: str
    interfaces: tuple[dict, ...]
    pinned_at: str

    def catalog(self) -> dict[str, Any]:
        """Rebuild the catalog dict from the pin (never a second model)."""
        return {
            "schema_version": 1,
            "contract_id": _CONTRACT,
            "catalog_id": self.catalog_id,
            "revision": self.revision,
            "delivery_wave": self.delivery_wave,
            "interfaces": [dict(i) for i in self.interfaces],
        }

    def interface(self, name: str) -> dict:
        for interface in self.interfaces:
            if interface["name"] == name:
                return dict(interface)
        raise WebRejected("unknown_interface")

    def typed_clients(self) -> tuple[TypedClientDescriptor, ...]:
        return tuple(typed_client_descriptor(i) for i in self.interfaces)

    def schema_forms(self) -> tuple[SchemaFormDescriptor, ...]:
        return tuple(schema_form_descriptor(i) for i in self.interfaces)


def _rid(catalog_id: str, revision: int) -> str:
    return f"{catalog_id}@{revision}"


def _snapshot(record: dict) -> ContractSnapshot:
    return ContractSnapshot(
        catalog_id=record["catalog_id"],
        revision=record["revision"],
        delivery_wave=record["delivery_wave"],
        digest=record["digest"],
        interfaces=tuple(dict(i) for i in record["interfaces"]),
        pinned_at=record["pinned_at"],
    )


class SnapshotRegistry:
    """Scope-bound pin store with a revision/digest drift guard."""

    def __init__(self, store: MemoryStore, scope: dict) -> None:
        self._store = store
        self._scope = dict(scope)

    @property
    def scope(self) -> dict:
        return dict(self._scope)

    def pin(
        self,
        uow: InMemoryUnitOfWork,
        catalog: dict,
    ) -> ContractSnapshot:
        """Validate + pin a catalog revision; reject un-bumped drift."""
        validation = validate_catalog(catalog)
        if not validation.valid:
            raise WebRejected(validation.reason or "invalid_catalog")
        catalog_id = catalog["catalog_id"]
        revision = catalog["revision"]
        digest = catalog_digest(catalog)
        rid = _rid(catalog_id, revision)
        previous = self._store.get(self._scope, _ENTITY, rid)
        if previous is not None:
            if previous["digest"] != digest:
                raise WebRejected("contract_drift")
            return _snapshot(previous)
        current = self._store.get(self._scope, _ENTITY, catalog_id)
        if current is not None and revision < current["revision"]:
            raise WebRejected("stale_revision")
        record = new_record(
            _ENTITY,
            self._scope,
            "PINNED",
            catalog_id=catalog_id,
            revision=revision,
            delivery_wave=catalog["delivery_wave"],
            digest=digest,
            interfaces=[dict(i) for i in catalog["interfaces"]],
            pinned_at=_now(),
        )
        stored = dict(record)
        uow.stage(lambda: self._store.put(self._scope, _ENTITY, rid, stored))
        uow.stage(
            lambda: self._store.put(
                self._scope,
                _ENTITY,
                catalog_id,
                dict(stored),
            ),
        )
        return _snapshot(record)

    def get(self, catalog_id: str) -> ContractSnapshot | None:
        record = self._store.get(self._scope, _ENTITY, catalog_id)
        return _snapshot(record) if record is not None else None

    def require(self, catalog_id: str) -> ContractSnapshot:
        snapshot = self.get(catalog_id)
        if snapshot is None:
            raise WebRejected("unknown_catalog")
        return snapshot

    def pinned(
        self,
        catalog_id: str,
        revision: int,
    ) -> ContractSnapshot | None:
        record = self._store.get(
            self._scope,
            _ENTITY,
            _rid(catalog_id, revision),
        )
        return _snapshot(record) if record is not None else None

    def guard_drift(self, catalog: dict) -> DefinitionValidation:
        """Pure drift check of a candidate catalog against the current pin."""
        snapshot = self.get(catalog["catalog_id"])
        if snapshot is None:
            return DefinitionValidation("VALID")
        if catalog["revision"] < snapshot.revision:
            return DefinitionValidation("REJECTED", "stale_revision")
        if (
            catalog["revision"] == snapshot.revision
            and catalog_digest(catalog) != snapshot.digest
        ):
            return DefinitionValidation("REJECTED", "contract_drift")
        return DefinitionValidation("VALID")


@lru_cache(maxsize=1)
def _fixture_json(kind: str) -> tuple[tuple[str, str], ...]:
    base = _fixtures_dir() / kind
    return tuple(
        (path.stem, path.read_text(encoding="utf-8"))
        for path in sorted(base.glob("*.json"))
    )


def frozen_positive_catalogs() -> tuple[dict, ...]:
    """The FROZEN valid M0-D catalogs (deep copies, safe to mutate)."""
    return tuple(
        copy.deepcopy(json.loads(raw)) for _, raw in _fixture_json("valid")
    )


def frozen_negative_catalogs() -> tuple[tuple[str, dict], ...]:
    """The FROZEN invalid M0-D catalogs, keyed by fixture name."""
    return tuple(
        (name, copy.deepcopy(json.loads(raw)))
        for name, raw in _fixture_json("invalid")
    )


def fixture_catalog(wave: str = "API-A") -> dict:
    """One frozen valid catalog by delivery wave (deep copy)."""
    if wave not in _WAVE_FILES:
        raise WebRejected("unknown_delivery_wave")
    path = _fixtures_dir() / "valid" / _WAVE_FILES[wave]
    return json.loads(path.read_text(encoding="utf-8"))


def fixture_interface(wave: str, name: str) -> dict:
    """One frozen interface declaration by wave + name (deep copy)."""
    for interface in fixture_catalog(wave)["interfaces"]:
        if interface["name"] == name:
            return copy.deepcopy(interface)
    raise WebRejected("unknown_interface")
