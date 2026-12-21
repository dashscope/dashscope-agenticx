# -*- coding: utf-8 -*-
"""UI-C03: navigation is a pure function of principal roles + scope +
independent capabilities and the frozen AuthorizationMatrix. Admin is not a
super-permission; summary access never implies body access."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import copy

import pytest

from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.web import (
    navigation,
    navigation_for_session,
    page_visibility,
    visible_navigation,
)


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


def test_member_sees_the_business_catalog(principal, catalog):
    items = visible_navigation(principal, catalog["interfaces"])
    assert [i.name for i in items] == [
        "create_task",
        "list_tasks",
        "run_events",
    ]
    assert all(i.reason is None for i in items)


def test_no_active_role_hides_everything(make_principal, catalog):
    principal = make_principal(roles=())
    items = navigation(principal, catalog["interfaces"])
    assert not any(i.visible for i in items)
    assert {i.reason for i in items} == {"no_active_role"}


def test_auditor_is_read_only(make_principal, catalog):
    auditor = make_principal(roles=("VIEWER",))
    items = {i.name: i for i in navigation(auditor, catalog["interfaces"])}
    assert items["list_tasks"].visible
    assert items["run_events"].visible
    assert not items["create_task"].visible
    assert items["create_task"].reason == "role_read_only"


def test_admin_does_not_default_to_body_or_disposition(
    admin_principal,
    frozen_interface,
):
    cases = [
        (frozen_interface("API-D", "download_artifact"), "business"),
        (frozen_interface("API-D", "contain_incident"), "security_analysis"),
        (
            frozen_interface("API-D", "export_case_evidence"),
            "security_analysis",
        ),
    ]
    items = [
        page_visibility(admin_principal, interface, purpose=purpose)
        for interface, purpose in cases
    ]
    assert not any(i.visible for i in items)
    assert {i.reason for i in items} == {"capability_required"}


def test_platform_admin_claim_alone_grants_no_capability(
    make_principal,
    frozen_interface,
):
    principal = make_principal(roles=("ADMIN",), platform_admin=True)
    item = page_visibility(
        principal,
        frozen_interface("API-D", "download_artifact"),
    )
    assert not item.visible
    assert item.reason == "capability_required"


def test_independent_capability_unlocks_exactly_its_interface(
    make_principal,
    frozen_interface,
):
    principal = make_principal(
        roles=("ADMIN",),
        capabilities=("body_read",),
    )
    assert page_visibility(
        principal,
        frozen_interface("API-D", "download_artifact"),
    ).visible
    assert not page_visibility(
        principal,
        frozen_interface("API-D", "contain_incident"),
        purpose="security_analysis",
    ).visible


def test_summary_access_never_implies_body_access(
    principal,
    catalog,
    frozen_interface,
):
    interfaces = catalog["interfaces"] + [
        frozen_interface("API-D", "download_artifact"),
    ]
    items = {i.name: i for i in navigation(principal, interfaces)}
    assert items["list_tasks"].visible
    assert not items["download_artifact"].visible
    assert items["download_artifact"].required_capabilities == ("body_read",)


def test_cross_tenant_navigation_is_uniformly_denied(
    principal,
    catalog,
    other_scope,
):
    items = navigation(
        principal,
        catalog["interfaces"],
        target_scope=other_scope,
    )
    assert not any(i.visible for i in items)
    assert {i.reason for i in items} == {"denied"}
    for item in items:
        assert other_scope["tenant_id"] not in str(item.to_dict())


def test_non_sensitive_reason_policy_keeps_scope_denial_non_sensitive(
    principal,
    catalog,
    other_scope,
):
    interfaces = copy.deepcopy(catalog["interfaces"])
    for interface in interfaces:
        policy = interface["authorization"]["denial_policy"]
        policy["existence_oracle"] = "non_sensitive_reason"
    items = navigation(principal, interfaces, target_scope=other_scope)
    assert {i.reason for i in items} == {"scope_not_authorized"}
    assert not any(i.visible for i in items)


def test_purpose_is_part_of_navigation(
    make_principal,
    frozen_interface,
):
    principal = make_principal(
        actor_type="service",
        capabilities=("reconciliation_read",),
    )
    interface = frozen_interface("API-C", "get_reconciliation_status")
    assert (
        page_visibility(principal, interface).reason == "purpose_not_allowed"
    )
    assert page_visibility(
        principal,
        interface,
        purpose="maintenance",
    ).visible


def test_subject_type_is_checked(principal, make_principal, command_interface):
    interface = copy.deepcopy(command_interface)
    interface["authorization"]["allowed_subject_types"] = ["service"]
    assert (
        page_visibility(principal, interface).reason
        == "subject_type_not_allowed"
    )
    service = make_principal(actor_type="service", roles=("MEMBER",))
    assert page_visibility(service, interface).visible


def test_unenforced_matrix_hides_the_page(principal, command_interface):
    interface = copy.deepcopy(command_interface)
    interface["authorization"]["tenant_workspace_enforced"] = False
    assert not page_visibility(principal, interface).visible


async def test_navigation_for_session_uses_the_pinned_snapshot(
    registry,
    catalog,
    scope,
    session,
):
    snapshot = await _tx(scope, lambda u: registry.pin(u, catalog))
    items = navigation_for_session(session, snapshot)
    assert [i.name for i in items] == [
        "create_task",
        "list_tasks",
        "run_events",
    ]


def test_navigation_is_pure_and_does_not_mutate_the_catalog(
    principal,
    catalog,
):
    before = copy.deepcopy(catalog)
    first = navigation(principal, catalog["interfaces"])
    second = navigation(principal, catalog["interfaces"])
    assert first == second
    assert catalog == before


def test_hidden_items_still_declare_their_capability_requirement(
    principal,
    frozen_interface,
):
    item = page_visibility(
        principal,
        frozen_interface("API-D", "export_case_evidence"),
        purpose="security_analysis",
    )
    assert not item.visible
    assert item.required_capabilities == (
        "export",
        "investigation",
        "body_read",
    )


def test_workspace_scope_mismatch_is_denied(principal, catalog, scope):
    other_workspace = {**scope, "workspace_id": "ws-9"}
    items = navigation(
        principal,
        catalog["interfaces"],
        target_scope=other_workspace,
    )
    assert not any(i.visible for i in items)
    assert {i.reason for i in items} == {"denied"}


@pytest.mark.parametrize(
    ("name", "capability"),
    [
        ("export_case_evidence", "investigation"),
        ("contain_incident", "disposition"),
    ],
)
def test_audit_role_never_implies_investigation_or_disposition(
    make_principal,
    frozen_interface,
    name,
    capability,
):
    auditor = make_principal(roles=("AUDITOR",))
    interface = frozen_interface("API-D", name)
    item = page_visibility(
        auditor,
        interface,
        purpose="security_analysis",
    )
    assert not item.visible
    assert item.reason == "capability_required"
    assert capability in item.required_capabilities
