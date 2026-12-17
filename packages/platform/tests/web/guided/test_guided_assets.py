# -*- coding: utf-8 -*-
"""A7: the guided page and its vanilla assets are served by the same
loopback app; the quick-preview index links to it; unknown assets 404."""

# pylint: disable=redefined-outer-name

from __future__ import annotations


def test_guided_page_and_assets_are_served(client):
    page = client.get("/guided")
    assert page.status_code == 200
    assert "/assets/guided.js" in page.text
    assert "/assets/guided.css" in page.text
    assert "重启即失" in page.text
    script = client.get("/assets/guided.js")
    assert script.status_code == 200
    assert "innerHTML" not in script.text
    assert "X-AgenticX-Preview" in script.text
    style = client.get("/assets/guided.css")
    assert style.status_code == 200
    assert "/assets/logo.svg" in page.text
    logo = client.get("/assets/logo.svg")
    assert logo.status_code == 200
    assert logo.headers["content-type"].startswith("image/svg+xml")
    unknown = client.get("/assets/other.js")
    assert unknown.status_code == 404


def test_index_links_to_guided(client):
    index = client.get("/")
    assert index.status_code == 200
    assert 'href="/guided"' in index.text
