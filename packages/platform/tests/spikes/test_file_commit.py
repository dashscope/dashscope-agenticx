# -*- coding: utf-8 -*-
"""B04 spike 4: file/content commit & recovery + checkpoint publish CAS.

Stage -> commit advances the workspace revision in the same transaction as
the COMMITTED manifest; a crash between stage and commit leaves discardable
STAGING content. Restore verifies digests. Checkpoint publish CAS-verifies
generation/fencing/previous_revision and a READY unexpired lease.
"""

# pylint: disable=redefined-outer-name,unused-variable
# pylint: disable=use-implicit-booleaness-not-comparison
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.contracts.errors import FencingConflict
from dashscope_agenticx_platform.execution import (
    Journal,
    WorkspaceCommitter,
    cas_publish_checkpoint,
)


@pytest.fixture
def committer(tmp_path, identity):
    journal = Journal(tmp_path / "journal.json")
    workspace = tmp_path / "ws"
    return (
        WorkspaceCommitter(journal, identity, workspace),
        journal,
        workspace,
        identity,
    )


def _manifest(identity, revision=0, previous=None):
    return {
        "schema_version": 1,
        "contract_id": "RunCheckpointManifest",
        "scope": identity.scope,
        "task_id": identity.task_id,
        "run_id": identity.run_id,
        "deployment_recovery_generation": (
            identity.deployment_recovery_generation
        ),
        "revision": revision,
        "previous_revision": previous,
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
        "state": "STAGING",
    }


def test_stage_commit_restore(committer):
    wc, journal, workspace, identity = committer
    manifest = wc.stage("note.txt", "hello")
    assert manifest["state"] == "STAGING"
    assert not (workspace / "note.txt").exists()
    committed = wc.commit(manifest, expected_revision=0)
    assert committed["state"] == "COMMITTED"
    assert (workspace / "note.txt").read_text() == "hello"
    assert wc.restore("note.txt") == b"hello"
    assert journal.state()["workspace"]["revision"] == 1


def test_crash_between_stage_and_commit_discards(committer):
    wc, journal, workspace, identity = committer
    wc.stage("note.txt", "half-written")
    # Process rebuild before commit: recovery discards staged content.
    rebuilt = WorkspaceCommitter(journal, identity, workspace)
    report = rebuilt.recover()
    assert report["revision"] == 0
    assert len(report["discarded"]) == 1
    assert not (workspace / "note.txt").exists()
    assert not list((workspace / ".staging").glob("*"))
    with pytest.raises(ValueError):
        rebuilt.restore("note.txt")


def test_commit_cas_rejects_stale_revision(committer):
    wc, journal, workspace, identity = committer
    wc.commit(wc.stage("a.txt", "a"), expected_revision=0)
    second = wc.stage("b.txt", "b")
    with pytest.raises(FencingConflict):
        wc.commit(second, expected_revision=0)
    assert journal.state()["workspace"]["revision"] == 1
    assert not (workspace / "b.txt").exists()


def test_restore_rejects_tampered_content(committer):
    wc, journal, workspace, identity = committer
    wc.commit(wc.stage("note.txt", "original"), expected_revision=0)
    (workspace / "note.txt").write_text("tampered")
    with pytest.raises(ValueError, match="digest mismatch"):
        wc.restore("note.txt")


def test_committed_content_survives_rebuild(committer):
    wc, journal, workspace, identity = committer
    wc.commit(wc.stage("note.txt", "durable"), expected_revision=0)
    rebuilt = WorkspaceCommitter(journal, identity, workspace)
    assert rebuilt.recover()["discarded"] == []
    assert rebuilt.restore("note.txt") == b"durable"


def test_checkpoint_publish_cas(committer):
    wc, journal, workspace, identity = committer
    lease = {"state": "READY", "fencing_token": 1, "generation": 1}
    published = cas_publish_checkpoint(
        journal,
        identity,
        _manifest(identity),
        lease,
    )
    assert published["state"] == "COMMITTED"
    # Second checkpoint must chain previous_revision and supersede the first.
    second = cas_publish_checkpoint(
        journal,
        identity,
        _manifest(identity, revision=1, previous=0),
        lease,
    )
    assert second["state"] == "COMMITTED"
    assert (
        journal.get_record("checkpoint:run-spike:0")["state"] == "SUPERSEDED"
    )


def test_checkpoint_publish_rejects_stale_fencing(committer):
    wc, journal, workspace, identity = committer
    lease = {"state": "READY", "fencing_token": 0, "generation": 1}
    with pytest.raises(FencingConflict):
        cas_publish_checkpoint(journal, identity, _manifest(identity), lease)


def test_checkpoint_publish_rejects_stale_generation(committer):
    wc, journal, workspace, identity = committer
    lease = {"state": "READY", "fencing_token": 1, "generation": 0}
    with pytest.raises(FencingConflict):
        cas_publish_checkpoint(journal, identity, _manifest(identity), lease)


def test_checkpoint_publish_rejects_wrong_previous(committer):
    wc, journal, workspace, identity = committer
    lease = {"state": "READY", "fencing_token": 1, "generation": 1}
    cas_publish_checkpoint(journal, identity, _manifest(identity), lease)
    with pytest.raises(FencingConflict):
        cas_publish_checkpoint(
            journal,
            identity,
            _manifest(identity, revision=1, previous=None),
            lease,
        )


def test_checkpoint_publish_rejects_non_ready_lease(committer):
    wc, journal, workspace, identity = committer
    lease = {"state": "UPLOADING", "fencing_token": 1, "generation": 1}
    with pytest.raises(FencingConflict):
        cas_publish_checkpoint(journal, identity, _manifest(identity), lease)
