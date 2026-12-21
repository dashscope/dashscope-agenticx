# -*- coding: utf-8 -*-
"""T02 HTTP/OpenAPI import + request validation tests (M3-A)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.tools import ImportRejected, OpenApiImporter


def test_get_classified_read():
    op = OpenApiImporter().import_operation(method="GET", path="/tickets")
    assert op["effect"] == "read"


def test_post_classified_write():
    op = OpenApiImporter().import_operation(method="POST", path="/tickets")
    assert op["effect"] == "write"


def test_read_only_hint_is_not_authorization():
    op = OpenApiImporter().import_operation(
        method="POST",
        path="/tickets",
        read_only_hint=True,
    )
    assert op["effect"] == "write"
    assert op["read_only_hint"] is True


def test_arbitrary_url_rejected():
    with pytest.raises(ImportRejected):
        OpenApiImporter().import_operation(
            method="GET",
            path="http://evil.example/x",
        )


@pytest.mark.parametrize("name", ["authorization", "host", "port", "scheme"])
def test_forbidden_param_rejected(name):
    importer = OpenApiImporter()
    op = importer.import_operation(method="GET", path="/tickets")
    with pytest.raises(ImportRejected):
        importer.validate_request(op, {name: "value"})


def test_valid_params_accepted():
    importer = OpenApiImporter()
    op = importer.import_operation(method="GET", path="/tickets")
    assert importer.validate_request(op, {"ticket_id": "t-1"})
