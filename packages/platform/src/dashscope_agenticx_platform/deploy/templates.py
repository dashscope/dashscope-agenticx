# -*- coding: utf-8 -*-
"""A01 — static compose/Dockerfile/healthcheck artifact templates (M9).

Authors the Aliyun reference deployment artifacts as plain strings/dicts
(plan §17 A01): independent API/Worker/Web images, a one-shot migration
service, healthchecks, and immutable pre-release artifact binding (image,
package, schema and config digests pinned). The artifacts are NOT executed
here — real container startup, ACK provisioning and cloud acceptance are
infra-dependent and deferred. No secret is ever embedded; digests default to
an explicit build-time placeholder that the release pipeline must replace.
"""

from __future__ import annotations

import json
import re

from ..assets.contribution import scan_sensitive
from .manifest import DeployRejected

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
# Explicit build-time placeholder; the release pipeline pins the real digest.
_PLACEHOLDER_DIGEST = "sha256:" + "0" * 64
_IMAGE_REPO = "registry.example.com/agenticx"
_COMPONENTS = ("api", "worker", "web")
_DEPLOY_PROFILES = ("customer_sidecar", "customer_embedded", "reference_full")
_SECRET_CODES = ("api_key", "aliyun_ak", "aws_ak", "private_key", "password")
_HEALTH_PORT = {"api": 8000, "web": 3000}


def _healthcheck(component: str) -> dict:
    if component == "worker":
        test = [
            "CMD",
            "python",
            "-c",
            "import pathlib,sys; "
            "sys.exit(0 if pathlib.Path('/tmp/worker-alive').exists() else 1)",
        ]
    else:
        port = _HEALTH_PORT[component]
        test = [
            "CMD",
            "python",
            "-c",
            "import urllib.request as u; "
            f"u.urlopen('http://127.0.0.1:{port}/healthz')",
        ]
    return {"test": test, "interval": "10s", "timeout": "3s", "retries": 3}


def render_dockerfile(
    component: str,
    *,
    base_digest: str = _PLACEHOLDER_DIGEST,
) -> str:
    """A static Dockerfile for one independent component image. Starts FROM a
    digest-pinned base and installs immutable pre-release artifacts only."""
    if component not in _COMPONENTS:
        raise DeployRejected("unknown_component")
    if not _DIGEST_RE.match(base_digest):
        raise DeployRejected("artifact_digest_not_pinned")
    lines = [
        "# syntax=docker/dockerfile:1",
        f"FROM python:3.14-slim@{base_digest}",
        "WORKDIR /app",
        "# F6: immutable pre-release artifacts only; no live source checkout.",
        "COPY dist/ /app/dist/",
        "RUN pip install --no-cache-dir /app/dist/*.whl \\",
        "    && useradd --create-home appuser",
        "USER appuser",
    ]
    code = _healthcheck(component)["test"][3]
    lines.append("HEALTHCHECK --interval=10s --timeout=3s --retries=3 \\")
    lines.append(f'    CMD python -c "{code}"')
    if component == "api":
        lines.append("EXPOSE 8000")
        lines.append(
            'CMD ["python", "-m", "dashscope_agenticx_platform.api"]',
        )
    elif component == "worker":
        lines.append(
            'CMD ["python", "-m", "dashscope_agenticx_platform.kernel"]',
        )
    else:
        lines.append("EXPOSE 3000")
        lines.append(
            'CMD ["python", "-m", "dashscope_agenticx_platform.web.preview",'
            ' "--port", "3000"]',
        )
    return "\n".join(lines) + "\n"


def build_compose(profile: str, artifacts: dict) -> dict:
    """A static compose config bound to immutable artifact digests.

    ``artifacts`` carries ``images`` (component -> pinned sha256 digest) plus
    ``package``/``schema``/``config`` digests from the DeliveryManifest.
    """
    if profile == "local_sdk_compat":
        raise DeployRejected("sdk_compat_profile_not_deployable")
    if profile not in _DEPLOY_PROFILES:
        raise DeployRejected("unknown_profile")
    images = dict(artifacts.get("images") or {})
    required = {"api", "worker"}
    if profile == "reference_full":
        required.add("web")
    if required - set(images):
        raise DeployRejected("image_digest_missing")
    for digest in images.values():
        if not isinstance(digest, str) or not _DIGEST_RE.match(digest):
            raise DeployRejected("image_digest_not_pinned")
    for kind in ("package", "schema", "config"):
        if not _DIGEST_RE.match(str(artifacts.get(kind, ""))):
            raise DeployRejected("artifact_binding_missing")

    def _image(component: str) -> str:
        return f"{_IMAGE_REPO}/{component}@{images[component]}"

    migrate_done = {"migrate": {"condition": "service_completed_successfully"}}
    services = {
        "migrate": {
            "image": _image("api"),
            "command": [
                "python",
                "-m",
                "dashscope_agenticx_platform.db.migrate",
            ],
            "restart": "no",
        },
        "api": {
            "image": _image("api"),
            "depends_on": migrate_done,
            "healthcheck": _healthcheck("api"),
            "restart": "unless-stopped",
        },
        "worker": {
            "image": _image("worker"),
            "depends_on": migrate_done,
            "healthcheck": _healthcheck("worker"),
            "restart": "unless-stopped",
        },
    }
    if profile == "reference_full":
        services["web"] = {
            "image": _image("web"),
            "depends_on": {"api": {"condition": "service_healthy"}},
            "healthcheck": _healthcheck("web"),
            "restart": "unless-stopped",
        }
    return {
        "name": "agenticx-" + profile.replace("_", "-"),
        "x-artifact-digests": {
            "images": images,
            "package": artifacts["package"],
            "schema": artifacts["schema"],
            "config": artifacts["config"],
        },
        "services": services,
    }


def validate_template_structure(compose: dict) -> None:
    """Structural gate: required services, healthchecks, digest-pinned images
    (never ``latest``), immutable artifact binding and no inline secrets."""
    services = compose.get("services") or {}
    for required in ("api", "worker", "migrate"):
        if required not in services:
            raise DeployRejected("missing_service")
    for name, service in services.items():
        image = str(service.get("image", ""))
        if ":latest" in image or "@sha256:" not in image:
            raise DeployRejected("image_not_pinned")
        if not _DIGEST_RE.match(image.split("@", 1)[1]):
            raise DeployRejected("image_not_pinned")
        if name != "migrate" and not (service.get("healthcheck") or {}).get(
            "test",
        ):
            raise DeployRejected("missing_healthcheck")
    binding = compose.get("x-artifact-digests") or {}
    if not binding.get("images"):
        raise DeployRejected("artifact_binding_missing")
    for kind in ("package", "schema", "config"):
        if not _DIGEST_RE.match(str(binding.get(kind, ""))):
            raise DeployRejected("artifact_binding_missing")
    text = json.dumps(compose, sort_keys=True, default=str)
    if any(code in scan_sensitive(text) for code in _SECRET_CODES):
        raise DeployRejected("secret_in_template")
