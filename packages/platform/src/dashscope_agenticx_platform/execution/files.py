# -*- coding: utf-8 -*-
"""File/content commit & recovery spike (M0-C, plan §4.3.2/§4.3.3).

Stage -> commit is atomic per file (tmp + os.replace) and the workspace
revision advances in the SAME journal transaction as the COMMITTED manifest.
A crash between stage and commit leaves a STAGING manifest that recovery
discards; committed content is restorable only when its digest verifies.
Checkpoint publish CAS-verifies generation/fencing/previous_revision.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from ..contracts.errors import FencingConflict
from .store import Journal


class WorkspaceCommitter:
    def __init__(self, journal: Journal, identity, workspace: Path):
        self.journal = journal
        self.identity = identity
        self.workspace = Path(workspace)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.staging_dir = self.workspace / ".staging"
        self.staging_dir.mkdir(exist_ok=True)

    def _ws_state(self, state: dict) -> dict:
        return state.setdefault("workspace", {"revision": 0, "manifests": {}})

    def stage(self, relpath: str, content: str) -> dict:
        raw = content.encode("utf-8")
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        staged = self.staging_dir / digest.removeprefix("sha256:")
        staged.write_bytes(raw)
        manifest = {
            "relpath": relpath,
            "digest": digest,
            "staged_path": str(staged),
            "state": "STAGING",
        }

        def mut(state: dict) -> None:
            self._ws_state(state)["manifests"][digest] = manifest

        self.journal.commit(mut)
        return manifest

    def commit(self, manifest: dict, expected_revision: int) -> dict:
        digest = manifest["digest"]

        def mut(state: dict) -> None:
            ws = self._ws_state(state)
            if ws["revision"] != expected_revision:
                raise FencingConflict(
                    f"workspace revision {ws['revision']} != expected "
                    f"{expected_revision}",
                )
            target = self.workspace / manifest["relpath"]
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
            with os.fdopen(fd, "wb") as fh:
                fh.write(Path(manifest["staged_path"]).read_bytes())
            os.replace(tmp, target)
            ws["revision"] += 1
            ws["manifests"][digest] = {
                **manifest,
                "state": "COMMITTED",
                "revision": ws["revision"],
            }

        self.journal.commit(mut)
        return self.journal.state()["workspace"]["manifests"][digest]

    def recover(self) -> dict:
        """Discard staged-but-uncommitted content; keep committed state."""
        ws = self.journal.state().get(
            "workspace",
            {"revision": 0, "manifests": {}},
        )
        discarded = []
        for digest, manifest in ws["manifests"].items():
            if manifest["state"] == "STAGING":
                staged = Path(manifest["staged_path"])
                if staged.exists():
                    staged.unlink()
                discarded.append(digest)

        def mut(state: dict) -> None:
            manifests = self._ws_state(state)["manifests"]
            for digest in discarded:
                del manifests[digest]

        if discarded:
            self.journal.commit(mut)
        return {"revision": ws["revision"], "discarded": discarded}

    def restore(self, relpath: str) -> bytes:
        ws = self.journal.state().get("workspace", {"manifests": {}})
        manifest = next(
            (
                m
                for m in ws["manifests"].values()
                if m["relpath"] == relpath and m["state"] == "COMMITTED"
            ),
            None,
        )
        if manifest is None:
            raise ValueError(f"no committed content for {relpath}")
        raw = (self.workspace / relpath).read_bytes()
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        if digest != manifest["digest"]:
            raise ValueError(
                f"content digest mismatch for {relpath}; restore rejected",
            )
        return raw


def cas_publish_checkpoint(
    journal: Journal,
    identity,
    manifest: dict,
    lease: dict,
) -> dict:
    """Publish a RunCheckpointManifest under CAS + a READY unexpired lease."""
    if lease["state"] != "READY":
        raise FencingConflict("lease not READY")
    if lease["fencing_token"] != identity.fencing_token:
        raise FencingConflict("stale fencing token")
    if lease["generation"] != identity.deployment_recovery_generation:
        raise FencingConflict("stale recovery generation")

    def mut(state: dict) -> None:
        committed = [
            r
            for r in state["records"].values()
            if r["contract_id"] == "RunCheckpointManifest"
            and r["run_id"] == identity.run_id
            and r["state"] == "COMMITTED"
        ]
        latest = max((r["revision"] for r in committed), default=None)
        if manifest["previous_revision"] != latest:
            raise FencingConflict(
                f"previous_revision {manifest['previous_revision']} "
                f"!= latest {latest}",
            )
        if manifest["fencing_token"] != identity.fencing_token:
            raise FencingConflict("manifest fencing token stale")
        if (
            manifest["deployment_recovery_generation"]
            != identity.deployment_recovery_generation
        ):
            raise FencingConflict("manifest recovery generation stale")
        for r in committed:
            r["state"] = "SUPERSEDED"
        record_id = f"checkpoint:{identity.run_id}:{manifest['revision']}"
        journal.put_record(
            state,
            record_id,
            {**manifest, "state": "COMMITTED"},
        )

    journal.commit(mut)
    record = journal.get_record(
        f"checkpoint:{identity.run_id}:{manifest['revision']}",
    )
    if record is None:
        raise KeyError(f"checkpoint {identity.run_id} not committed")
    return record
