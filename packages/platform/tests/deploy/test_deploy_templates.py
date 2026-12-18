# -*- coding: utf-8 -*-
"""A01 static deployment artifacts: compose/Dockerfile generation, structural
validation (services, healthchecks, pinned digests, no secrets) and the
authored static files under packages/platform/deploy/compose/."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from dashscope_agenticx_platform.assets.contribution import scan_sensitive
from dashscope_agenticx_platform.deploy import (
    DeployRejected,
    build_compose,
    render_dockerfile,
    validate_template_structure,
)

_COMPOSE_DIR = Path(__file__).resolve().parents[2] / "deploy" / "compose"
_PLACEHOLDER = "sha256:" + "0" * 64


@pytest.mark.parametrize("component", ["api", "worker", "web"])
def test_render_dockerfile_pinned_and_healthy(component):
    text = render_dockerfile(component)
    assert f"FROM python:3.14-slim@{_PLACEHOLDER}" in text
    assert "HEALTHCHECK" in text
    assert "COPY dist/ /app/dist/" in text
    assert not scan_sensitive(text)


def test_render_dockerfile_custom_base_digest():
    digest = "sha256:" + "b" * 64
    assert f"@{digest}" in render_dockerfile("api", base_digest=digest)


def test_render_dockerfile_unknown_component():
    with pytest.raises(DeployRejected) as exc:
        render_dockerfile("scheduler")
    assert exc.value.reason == "unknown_component"


def test_render_dockerfile_unpinned_base():
    with pytest.raises(DeployRejected) as exc:
        render_dockerfile("api", base_digest="sha256:short")
    assert exc.value.reason == "artifact_digest_not_pinned"


@pytest.mark.parametrize(
    ("profile", "has_web"),
    [
        ("customer_sidecar", False),
        ("customer_embedded", False),
        ("reference_full", True),
    ],
)
def test_build_compose_services(artifacts, profile, has_web):
    compose = build_compose(profile, artifacts)
    validate_template_structure(compose)
    services = compose["services"]
    assert {"api", "migrate"} <= set(services)
    assert ("web" in services) is has_web
    assert services["migrate"]["restart"] == "no"
    assert (
        services["api"]["depends_on"]["migrate"]["condition"]
        == "service_completed_successfully"
    )
    for name in ("api", "web"):
        if name in services:
            assert services[name]["healthcheck"]["test"]


def test_deployable_profiles_never_start_the_unwired_worker(artifacts):
    for profile in ("customer_sidecar", "customer_embedded", "reference_full"):
        assert "worker" not in build_compose(profile, artifacts)["services"]


def test_diagnostic_profile_runs_the_worker_once(artifacts):
    compose = build_compose("worker_diagnostic", artifacts)
    validate_template_structure(compose)
    worker = compose["services"]["worker"]
    assert worker["restart"] == "no"
    assert "depends_on" not in worker


def test_diagnostic_profile_needs_the_worker_image(artifacts):
    del artifacts["images"]["worker"]
    with pytest.raises(DeployRejected) as exc:
        build_compose("worker_diagnostic", artifacts)
    assert exc.value.reason == "image_digest_missing"


def test_build_compose_binds_artifact_digests(artifacts):
    compose = build_compose("reference_full", artifacts)
    binding = compose["x-artifact-digests"]
    assert binding["package"] == artifacts["package"]
    assert binding["schema"] == artifacts["schema"]
    assert binding["config"] == artifacts["config"]
    assert binding["images"] == artifacts["images"]
    for service in compose["services"].values():
        assert "@sha256:" in service["image"]


def test_build_compose_sdk_compat_not_deployable(artifacts):
    with pytest.raises(DeployRejected) as exc:
        build_compose("local_sdk_compat", artifacts)
    assert exc.value.reason == "sdk_compat_profile_not_deployable"


def test_build_compose_unknown_profile(artifacts):
    with pytest.raises(DeployRejected) as exc:
        build_compose("full_enterprise", artifacts)
    assert exc.value.reason == "unknown_profile"


def test_build_compose_missing_image_digest(artifacts):
    del artifacts["images"]["api"]
    with pytest.raises(DeployRejected) as exc:
        build_compose("reference_full", artifacts)
    assert exc.value.reason == "image_digest_missing"


def test_build_compose_unpinned_image(artifacts):
    artifacts["images"]["api"] = "latest"
    with pytest.raises(DeployRejected) as exc:
        build_compose("reference_full", artifacts)
    assert exc.value.reason == "image_digest_not_pinned"


def test_build_compose_missing_config_binding(artifacts):
    del artifacts["config"]
    with pytest.raises(DeployRejected) as exc:
        build_compose("reference_full", artifacts)
    assert exc.value.reason == "artifact_binding_missing"


def test_validate_missing_service(artifacts):
    compose = build_compose("reference_full", artifacts)
    del compose["services"]["api"]
    with pytest.raises(DeployRejected) as exc:
        validate_template_structure(compose)
    assert exc.value.reason == "missing_service"


def test_validate_worker_that_would_be_restarted(artifacts):
    compose = build_compose("worker_diagnostic", artifacts)
    compose["services"]["worker"]["restart"] = "unless-stopped"
    with pytest.raises(DeployRejected) as exc:
        validate_template_structure(compose)
    assert exc.value.reason == "worker_restart_not_allowed"


def test_validate_missing_healthcheck(artifacts):
    compose = build_compose("reference_full", artifacts)
    del compose["services"]["api"]["healthcheck"]
    with pytest.raises(DeployRejected) as exc:
        validate_template_structure(compose)
    assert exc.value.reason == "missing_healthcheck"


def test_validate_unpinned_image(artifacts):
    compose = build_compose("reference_full", artifacts)
    compose["services"]["api"]["image"] = "agenticx/api:latest"
    with pytest.raises(DeployRejected) as exc:
        validate_template_structure(compose)
    assert exc.value.reason == "image_not_pinned"


def test_validate_secret_in_environment(artifacts):
    compose = build_compose("reference_full", artifacts)
    compose["services"]["api"]["environment"] = {
        "API_KEY": "sk-abcdef0123456789abcdef",
    }
    with pytest.raises(DeployRejected) as exc:
        validate_template_structure(compose)
    assert exc.value.reason == "secret_in_template"


def test_validate_missing_artifact_binding(artifacts):
    compose = build_compose("reference_full", artifacts)
    del compose["x-artifact-digests"]
    with pytest.raises(DeployRejected) as exc:
        validate_template_structure(compose)
    assert exc.value.reason == "artifact_binding_missing"


def test_static_compose_file_valid():
    compose = yaml.safe_load(
        (_COMPOSE_DIR / "docker-compose.yml").read_text("utf-8"),
    )
    validate_template_structure(compose)
    assert "worker" not in compose["services"]
    assert not scan_sensitive(str(compose))


@pytest.mark.parametrize("component", ["api", "worker", "web"])
def test_static_dockerfiles(component):
    text = (_COMPOSE_DIR / f"Dockerfile.{component}").read_text("utf-8")
    assert text == render_dockerfile(component)
    assert not scan_sensitive(text)


@pytest.mark.parametrize("component", ["api", "worker", "web"])
def test_dockerfiles_require_core_and_platform_wheels(component):
    assert (
        "dist/ MUST hold BOTH the Core and Platform wheels"
        in render_dockerfile(component)
    )


def test_compose_declares_the_entrypoint_environment(artifacts):
    compose = build_compose("reference_full", artifacts)
    validate_template_structure(compose)
    services = compose["services"]
    assert services["migrate"]["environment"] == {
        "ALEMBIC_DATABASE_URL": "${ALEMBIC_DATABASE_URL}",
    }
    api_env = services["api"]["environment"]
    assert set(api_env) == {
        "AGENTICX_DATABASE_URL",
        "AGENTICX_OIDC_ISSUER",
        "AGENTICX_OIDC_AUDIENCE",
        "AGENTICX_API_HOST",
    }
    assert api_env["AGENTICX_API_HOST"] == "0.0.0.0"
    interpolated = {
        name: value
        for name, value in api_env.items()
        if name != "AGENTICX_API_HOST"
    }
    assert all(
        value == "${" + name + "}" for name, value in interpolated.items()
    )


def test_static_compose_matches_the_generated_environment(artifacts):
    generated = build_compose("reference_full", artifacts)["services"]
    static = yaml.safe_load(
        (_COMPOSE_DIR / "docker-compose.yml").read_text("utf-8"),
    )["services"]
    for name in ("api", "migrate"):
        assert static[name]["environment"] == generated[name]["environment"]
