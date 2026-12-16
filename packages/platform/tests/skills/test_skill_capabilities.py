# -*- coding: utf-8 -*-
"""S10 capability math: UNION requested, per-action INTERSECTION effective,
read-only subject cannot create, author permissions never merged (#21)."""

from __future__ import annotations

from dashscope_agenticx_platform.skills import (
    AuthorizationGrant,
    action_permitted,
    effective_capabilities,
    requested_capabilities,
)


def test_requested_is_deduped_union():
    req = requested_capabilities(
        [{"ticket:read"}, {"ticket:read"}, {"ticket:create"}],
    )
    assert req == frozenset({"ticket:read", "ticket:create"})


def test_read_only_subject_cannot_create():
    req = requested_capabilities([{"ticket:read"}, {"ticket:create"}])
    grant = AuthorizationGrant(
        subject_grants=frozenset({"ticket:read"}),
        policy_allowed=frozenset({"ticket:read", "ticket:create"}),
        connection_acl=frozenset({"ticket:read", "ticket:create"}),
    )
    assert action_permitted({"ticket:read"}, req, grant)
    assert not action_permitted({"ticket:create"}, req, grant)
    assert effective_capabilities({"ticket:create"}, req, grant) == frozenset()


def test_needs_are_not_intersected_directly():
    # read ∩ create would be empty; requested keeps BOTH (union), and a fully
    # granted subject can use both.
    req = requested_capabilities([{"ticket:read"}, {"ticket:create"}])
    grant = AuthorizationGrant(
        subject_grants=frozenset({"ticket:read", "ticket:create"}),
        policy_allowed=frozenset({"ticket:read", "ticket:create"}),
        connection_acl=frozenset({"ticket:read", "ticket:create"}),
    )
    assert req == frozenset({"ticket:read", "ticket:create"})
    assert action_permitted({"ticket:read", "ticket:create"}, req, grant)


def test_policy_constraint_blocks_capability():
    req = requested_capabilities([{"ticket:create"}])
    grant = AuthorizationGrant(
        subject_grants=frozenset({"ticket:create"}),
        policy_allowed=frozenset({"ticket:read"}),
        connection_acl=frozenset({"ticket:create"}),
    )
    assert not action_permitted({"ticket:create"}, req, grant)


def test_resource_guard_not_string_membership():
    req = requested_capabilities([{"ticket:read"}])
    grant = AuthorizationGrant(
        subject_grants=frozenset({"ticket:read"}),
        policy_allowed=frozenset({"ticket:read"}),
        connection_acl=frozenset({"ticket:read"}),
        resource_guard=lambda cap, res: res == "org/t-1/tickets",
    )
    assert action_permitted({"ticket:read"}, req, grant, "org/t-1/tickets")
    assert not action_permitted({"ticket:read"}, req, grant, "org/t-2/tickets")


def test_undeclared_capability_not_effective():
    req = requested_capabilities([{"ticket:read"}])
    grant = AuthorizationGrant(
        subject_grants=frozenset({"ticket:read", "ticket:create"}),
        policy_allowed=frozenset({"ticket:read", "ticket:create"}),
        connection_acl=frozenset({"ticket:read", "ticket:create"}),
    )
    # create is granted to the subject but never declared in requested.
    assert not action_permitted({"ticket:create"}, req, grant)


def test_empty_action_not_permitted():
    req = requested_capabilities([{"ticket:read"}])
    grant = AuthorizationGrant(
        frozenset({"ticket:read"}),
        frozenset({"ticket:read"}),
        frozenset({"ticket:read"}),
    )
    assert not action_permitted(set(), req, grant)
