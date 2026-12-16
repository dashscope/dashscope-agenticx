# -*- coding: utf-8 -*-
"""B04 spike 3: persistent child-Run recovery + F3 wakeup merge (J04/J10/J11).

Unique child slot survives parent restart (no re-spawn). The completion side
and the wait-registration side both re-check authoritative facts in the same
transaction, so "child finished before parent registered WAITING" never
strands the parent. Outbox wakeup delivery is idempotent per suspension
revision; either side may restart between steps.
"""

# pylint: disable=redefined-outer-name,unused-variable,protected-access
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.execution import (
    ChildRegistry,
    Journal,
    digest_of,
)


@pytest.fixture
def env(tmp_path, identity):
    journal = Journal(tmp_path / "journal.json")
    checkpoint = {
        "schema_version": 1,
        "contract_id": "RunCheckpointManifest",
        "scope": identity.scope,
        "task_id": identity.task_id,
        "run_id": identity.run_id,
        "deployment_recovery_generation": (
            identity.deployment_recovery_generation
        ),
        "revision": 0,
        "previous_revision": None,
        "fencing_token": identity.fencing_token,
        "expert_digest": identity.expert_digest,
        "tool_binding_revisions": {},
        "policy_revision": identity.policy_revision,
        "execution_environment_ref": identity.environment_ref,
        "environment_generation": 1,
        "workspace_revision": 0,
        "model_history_ref": {
            "ref": "sha256:" + "0" * 64,
            "digest": "sha256:" + "0" * 64,
            "schema_version": 1,
        },
        "pending_action_refs": [],
        "completed_result_refs": [],
        "artifact_manifest_ref": None,
        "content_digests": ["sha256:" + "0" * 64],
        "state": "COMMITTED",
    }
    journal.commit(
        lambda state: journal.put_record(
            state,
            "checkpoint:run-spike:0",
            checkpoint,
        ),
    )
    ref = {
        "ref": "checkpoint:run-spike:0",
        "digest": digest_of(checkpoint),
        "schema_version": 1,
    }
    return journal, identity, ref


def test_unique_slot_no_respawn_on_parent_restart(env):
    journal, identity, ref = env
    reg = ChildRegistry(journal, identity)
    first = reg.spawn("deleg-1", 0, "child-task", "child-run-1")
    assert reg.spawned == 1
    # Parent process rebuild: fresh registry over the same durable journal.
    rebuilt = ChildRegistry(journal, identity)
    again = rebuilt.spawn("deleg-1", 0, "child-task", "child-run-1")
    assert again["child_run_id"] == first["child_run_id"]
    assert rebuilt.spawned == 0
    assert rebuilt.reused == 1
    assert len(journal.records_of("ChildExecutionRef")) == 1


def test_unknown_child_never_auto_respawn(env):
    journal, identity, ref = env
    reg = ChildRegistry(journal, identity)
    key = reg._key("deleg-1", 0)
    reg.spawn("deleg-1", 0, "child-task", "child-run-1")

    def mark_unknown(state):
        state["records"][key]["state"] = "UNKNOWN"

    journal.commit(mark_unknown)
    rebuilt = ChildRegistry(journal, identity)
    again = rebuilt.spawn("deleg-1", 0, "child-task", "child-run-2")
    assert again["state"] == "UNKNOWN"
    assert again["child_run_id"] == "child-run-1"
    assert rebuilt.spawned == 0


def test_f3_child_completes_before_registration(env):
    journal, identity, ref = env
    reg = ChildRegistry(journal, identity)
    key = reg._key("deleg-1", 0)
    reg.spawn("deleg-1", 0, "child-task", "child-run-1")
    reg.start(key)
    reg.complete(key, {"answer": 42})
    # Registration re-checks the already-committed child fact in the same tx.
    suspension = reg.register_parent_wait(
        "susp-1",
        [key],
        ref,
        "children:susp-1",
    )
    assert suspension["state"] == "WAKE_PENDING"
    assert any(
        w["suspension_id"] == "susp-1" for w in journal.state()["outbox"]
    )
    assert reg.deliver_wakeup("susp-1", 0) is True
    assert journal.get_record("susp-1")["state"] == "RESUMING"
    reg.resolve("susp-1")
    assert journal.get_record("susp-1")["state"] == "RESOLVED"


def test_f3_registration_before_completion(env):
    journal, identity, ref = env
    reg = ChildRegistry(journal, identity)
    key = reg._key("deleg-1", 0)
    reg.spawn("deleg-1", 0, "child-task", "child-run-1")
    reg.start(key)
    suspension = reg.register_parent_wait(
        "susp-1",
        [key],
        ref,
        "children:susp-1",
    )
    assert suspension["state"] == "WAITING"
    # Completion side merges the wakeup durably; parent does not sleep forever.
    reg.complete(key, {"answer": 42})
    assert journal.get_record("susp-1")["state"] == "WAKE_PENDING"
    assert reg.deliver_wakeup("susp-1", 0) is True
    assert journal.get_record("susp-1")["state"] == "RESUMING"


def test_outbox_duplicate_delivery_is_idempotent(env):
    journal, identity, ref = env
    reg = ChildRegistry(journal, identity)
    key = reg._key("deleg-1", 0)
    reg.spawn("deleg-1", 0, "child-task", "child-run-1")
    reg.register_parent_wait("susp-1", [key], ref, "children:susp-1")
    reg.complete(key, {"answer": 42})
    assert reg.deliver_wakeup("susp-1", 0) is True
    revision_after_first = journal.get_record("susp-1")["revision"]
    # Duplicate Outbox row (same suspension revision) must not resume twice.
    assert reg.deliver_wakeup("susp-1", 0) is False
    assert journal.get_record("susp-1")["revision"] == revision_after_first
    assert journal.get_record("susp-1")["state"] == "RESUMING"


def test_either_side_restart_between_steps(env):
    journal, identity, ref = env
    parent = ChildRegistry(journal, identity)
    key = parent._key("deleg-1", 0)
    parent.spawn("deleg-1", 0, "child-task", "child-run-1")
    parent.register_parent_wait("susp-1", [key], ref, "children:susp-1")
    # Child worker restarts and completes against the durable journal.
    child_side = ChildRegistry(journal, identity)
    child_side.complete(key, {"answer": 42})
    # Parent worker restarts and consumes the wakeup.
    parent_rebuilt = ChildRegistry(journal, identity)
    assert parent_rebuilt.deliver_wakeup("susp-1", 0) is True
    assert parent_rebuilt.spawned == 0
    assert journal.get_record("susp-1")["state"] == "RESUMING"
    assert journal.get_record(key)["state"] == "SUCCEEDED"
