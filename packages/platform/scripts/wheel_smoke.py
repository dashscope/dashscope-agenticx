# -*- coding: utf-8 -*-
"""Installed-artifact smoke for the platform wheel.

Run with the interpreter of a CLEAN environment that installed the built
Core + Platform wheels, from a directory OUTSIDE the source tree. It proves
the artifact is usable without a checkout: the frozen contracts and
migrations come from the packaged ``_resources`` copy, a ``$ref`` schema
validates a shipped fixture, Alembic discovers the head revision and the
preview app serves ``/guided`` plus a static asset. No database, no IdP, no
network.

``AGENTICX_SMOKE_ALLOW_SOURCE=1`` skips only the installed-location
assertions, so the same checks can be dry-run against a checkout; the CI job
never sets it.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import dashscope_agenticx_platform as platform
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient

from dashscope_agenticx_platform.assets._schema import contract_errors
from dashscope_agenticx_platform.contracts.paths import contracts_dir
from dashscope_agenticx_platform.contracts.statemachine import StateMachine
from dashscope_agenticx_platform.db.migrate import migrations_dir
from dashscope_agenticx_platform.web.preview import create_preview_app

STRICT = os.environ.get("AGENTICX_SMOKE_ALLOW_SOURCE") != "1"
HEAD = "0005"


def _require(condition: object, message: str) -> None:
    if not condition:
        raise SystemExit(f"wheel smoke failed: {message}")


def _installed() -> None:
    if not STRICT:
        return
    package = Path(platform.__file__).resolve()
    _require(
        package.is_relative_to(Path(sys.prefix).resolve()),
        f"package is not installed under {sys.prefix}: {package}",
    )


def _contracts() -> None:
    base = contracts_dir()
    if STRICT:
        _require(
            "_resources" in base.parts,
            f"contracts are not the packaged copy: {base}",
        )
    table = json.loads(
        (base / "state_machines" / "M0-B.json").read_text(encoding="utf-8"),
    )
    entity = sorted(table["entities"])[0]
    _require(
        bool(StateMachine.load().states(entity)),
        f"state machine has no states for {entity}",
    )
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["contracts"]:
        if entry["status"] == "PLANNED":
            continue
        schema = json.loads(
            (base / entry["schema"]).read_text(encoding="utf-8"),
        )
        if "$ref" not in json.dumps(schema):
            continue
        fixtures = sorted((base / entry["fixtures"] / "valid").glob("*.json"))
        if not fixtures:
            continue
        instance = json.loads(fixtures[0].read_text(encoding="utf-8"))
        errors = contract_errors(entry["id"], instance, entry["batch"])
        _require(not errors, f"{entry['id']} fixture rejected: {errors[:1]}")
        return
    raise SystemExit("wheel smoke failed: no $ref contract with a fixture")


def _migrations() -> None:
    base = migrations_dir()
    if STRICT:
        _require(
            "_resources" in base.parts,
            f"migrations are not the packaged copy: {base}",
        )
    config = Config()
    config.set_main_option("script_location", str(base))
    heads = ScriptDirectory.from_config(config).get_heads()
    _require(heads == [HEAD], f"unexpected migration heads: {heads}")


def _web() -> None:
    # The preview app trusts loopback hosts only; it is a local preview, not
    # a production ASGI entry point.
    with TestClient(
        create_preview_app(),
        base_url="http://127.0.0.1",
    ) as client:
        page = client.get("/guided")
        _require(page.status_code == 200, f"/guided -> {page.status_code}")
        asset = client.get("/assets/logo.svg")
        _require(
            asset.status_code == 200,
            f"/assets/logo.svg -> {asset.status_code}",
        )


def main() -> int:
    _installed()
    _contracts()
    _migrations()
    _web()
    print("wheel smoke passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
