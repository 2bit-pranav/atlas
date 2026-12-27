"""The request guard (server/security.py): only the web UI and local programs may call the API."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import settings_file

from server.app import create_app
from server.security import guard, trusted_origins

PORTS = SimpleNamespace(backend=8000, client=5173)


def _client(*, dev: bool) -> TestClient:
    app = FastAPI()
    app.middleware("http")(guard(trusted_origins(PORTS, dev=dev)))

    @app.post("/api/mcp")
    def add_server() -> dict:
        return {"ok": True}

    return TestClient(app, base_url="http://127.0.0.1:8000")


def test_vite_port_is_trusted_only_in_dev() -> None:
    """Any page on localhost:5173 (Vite's default for every project) could
    call the API, POST /api/mcp included, while the backend served the UI."""
    vite = {"Origin": "http://localhost:5173"}
    assert _client(dev=False).post("/api/mcp", headers=vite).status_code == 403
    assert _client(dev=True).post("/api/mcp", headers=vite).status_code == 200


def test_the_backends_own_origin_is_always_trusted() -> None:
    for dev in (False, True):
        for origin in ("http://127.0.0.1:8000", "http://localhost:8000"):
            assert _client(dev=dev).post("/api/mcp", headers={"Origin": origin}).status_code == 200


@pytest.mark.parametrize("origin", ["https://evil.example", "http://localhost:3000", "null",
                                    "chrome-extension://abc", "extension://abc", "moz-extension://abc"])
def test_other_sites_and_browser_extensions_are_refused(origin) -> None:
    assert _client(dev=True).post("/api/mcp", headers={"Origin": origin}).status_code == 403


def test_another_host_name_is_refused() -> None:
    """DNS rebinding: a site whose name resolves to 127.0.0.1."""
    assert _client(dev=True).post("/api/mcp", headers={"Host": "evil.example:8000"}).status_code == 403


@pytest.fixture
def client(tmp_path):
    app = create_app(settings_file(tmp_path))
    yield TestClient(app, base_url="http://127.0.0.1:8000")
    app.state.backend.close()


@pytest.mark.parametrize("fetch", [
    {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "cors"},            # an extension's GET, as Edge sends it (measured)
    {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"},   # an <img> on some page
])
@pytest.mark.parametrize("path", ["/api/chats", "/api/settings", "/api/mcp", "/api/memories"])
def test_a_get_without_origin_from_elsewhere_is_refused(client, path, fetch) -> None:
    """Any installed extension with access to all sites could read every chat: its GETs carry no Origin."""
    assert client.get(path, headers=fetch).status_code == 403
    assert client.get(path, headers={**fetch, "Authorization": "Bearer anything"}).status_code == 403


def test_the_web_ui_local_tools_and_typed_addresses_work(client) -> None:
    assert client.get("/api/skills", headers={"Origin": "http://127.0.0.1:8000"}).status_code == 200
    assert client.get("/api/skills", headers={"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors"}).status_code == 200
    assert client.get("/api/skills").status_code == 200                       # curl, atlas
    navigate = {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"}      # typed in the address bar
    assert client.get("/api/health", headers=navigate).status_code == 200


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/pairing"), ("POST", "/api/pairing/reset"), ("GET", "/api/profile"), ("PUT", "/api/profile"),
    ("POST", "/api/extension/fill"), ("GET", "/api/extension/pdf"),
])
def test_the_extension_routes_are_gone(client, method, path) -> None:
    assert client.request(method, path, json={}).status_code in (404, 405)
