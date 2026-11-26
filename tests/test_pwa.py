import json

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
ICONS = ["/icon-192.png", "/icon-512.png", "/icon-maskable-512.png",
         "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.ico"]


def test_manifest_is_served_with_manifest_content_type():
    r = client.get("/manifest.json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/manifest+json")
    m = json.loads(r.content)
    assert (m["name"], m["short_name"]) == ("KamTech DB", "KamTech")
    assert (m["start_url"], m["scope"], m["display"]) == ("/", "/", "standalone")
    assert {(i["sizes"], i["purpose"]) for i in m["icons"]} == {
        ("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")}


def test_manifest_icons_exist():
    for icon in json.loads(client.get("/manifest.json").content)["icons"]:
        assert client.get(icon["src"]).status_code == 200


@pytest.mark.parametrize("path", ICONS)
def test_icons_are_served(path):
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
    assert len(r.content) > 500


def test_page_links_manifest_and_ios_tags():
    page = client.get("/").text
    for tag in ['rel="manifest" href="/manifest.json"', 'rel="apple-touch-icon" href="/apple-touch-icon.png"',
                'name="apple-mobile-web-app-capable" content="yes"', 'name="mobile-web-app-capable" content="yes"',
                'name="apple-mobile-web-app-title" content="KamTech"',
                'name="apple-mobile-web-app-status-bar-style" content="default"', "viewport-fit=cover"]:
        assert tag in page, tag
