"""Xtream gateway settings and credential isolation."""
import json
import os

import pytest

from conftest import http
from e2proxy import iptv, xtream_config


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.delenv("E2PROXY_XTREAM_ADMIN_TOKEN", raising=False)
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    (tmp_path / "iptv.json").write_text(json.dumps({"providers": [
        {"id": "p1", "name": "First", "url": "https://example.test",
         "jellyfin_url": "https://example.test", "jellyfin_mode": "direct",
         "username": "provider-user", "password": "provider-secret"}]}))
    return tmp_path / "xtream.json"


def post(url, data):
    return http(url, "POST", data)


def test_roundtrip_authentication_and_redaction(server, store):
    path = server + "/api/xtream/settings"
    initial = json.loads(http(path)[1])
    assert initial == {"enabled": False, "username": "", "has_password": False,
                       "provider_id": "", "max_connections": 1, "delivery": "redirect"}
    data = {"enabled": True, "username": "üser", "password": "gateway-secret",
            "provider_id": "p1", "max_connections": 3}
    status, body = post(path, data)
    assert status == 200 and json.loads(body)["settings"]["has_password"]
    stored = json.loads(store.read_text())
    assert store.stat().st_mode & 0o777 == 0o600
    assert stored["password_hash"].startswith("pbkdf2_sha256$")
    assert "gateway-secret" not in store.read_text()
    for text in (body, http(path)[1], http(server + "/settings")[1]):
        assert "gateway-secret" not in text and stored["password_hash"] not in text
    assert xtream_config.verify_credentials("üser", "gateway-secret")
    assert not xtream_config.verify_credentials("other", "gateway-secret")
    assert not xtream_config.verify_credentials("üser", "wrong")
    data.update(password="", max_connections=2)
    assert post(path, data)[0] == 200
    assert json.loads(store.read_text())["password_hash"] == stored["password_hash"]
    assert xtream_config.verify_credentials("üser", "gateway-secret")
    data.update(enabled=False, password="new-secret")
    assert post(path, data)[0] == 200
    assert not xtream_config.verify_credentials("üser", "new-secret")
    assert post(path, {"enabled": True})[0] == 200
    assert xtream_config.verify_credentials("üser", "new-secret")
    assert not xtream_config.verify_credentials("üser", "gateway-secret")


@pytest.mark.parametrize("data", [
    {"enabled": True}, {"enabled": "true"}, {"username": None}, {"password": 1},
    {"username": "bad\nname"}, {"password": "\ud800"}, {"provider_id": "unknown"},
    {"max_connections": 0}, {"max_connections": 1001}, {"max_connections": True},
    {"max_connections": "2"}, {"unexpected": "field"}, {"delivery": "tunnel"},
    {"delivery": None},
])
def test_invalid_input_does_not_write(server, store, data):
    assert post(server + "/api/xtream/settings", data)[0] == 400
    assert not store.exists()


def test_invalid_file_fails_closed_and_is_not_overwritten(server, store):
    store.write_text('{"enabled":true,"password_hash":"broken"}')
    assert not xtream_config.get_settings()["enabled"]
    assert not xtream_config.verify_credentials("alice", "secret")
    assert http(server + "/api/xtream/settings")[0] == 500
    assert post(server + "/api/xtream/settings", {"enabled": False})[0] == 500
    assert store.read_text() == '{"enabled":true,"password_hash":"broken"}'


def test_missing_credentials_disable_gateway(server, store):
    store.write_text(json.dumps({"enabled": True, "username": "u", "password_hash": "",
                                 "provider_id": "p1", "max_connections": 1}))
    assert not xtream_config.get_settings()["enabled"]
    assert not json.loads(http(server + "/api/xtream/settings")[1])["enabled"]
    assert not xtream_config.verify_credentials("u", "")


def test_settings_require_private_clients_but_no_admin_token(server, store):
    from e2proxy.extensions import Request

    url = server + "/api/xtream/settings"
    assert http(url, "POST", {"username": "someone"})[0] == 200
    before = store.read_bytes()
    request = Request("POST", "/api/xtream/settings", {},
                      {"username": "attacker"}, "8.8.8.8")
    assert xtream_config.save_settings_api(request)[1] == 403
    request.client_ip = "127.0.0.1"
    request.headers = {"X-Forwarded-For": "8.8.8.8"}
    assert xtream_config.save_settings_api(request)[1] == 403
    assert store.read_bytes() == before


def test_non_object_settings_are_rejected(store):
    from e2proxy.extensions import Request

    request = Request("POST", "/api/xtream/settings", {}, [], "127.0.0.1")
    assert xtream_config.save_settings_api(request)[1] == 400
    assert not store.exists()


def test_shared_provider_can_enable_without_separate_direct_settings(server, store):
    provider_file = store.parent / "iptv.json"
    data = json.loads(provider_file.read_text())
    provider = data["providers"][0]
    payload = {"enabled": True, "username": "u", "password": "p", "provider_id": "p1"}
    provider.update(url="http://example.test", jellyfin_url="", jellyfin_mode="proxy",
                    stream=True, record=True)
    data["providers"].append({"id": "p2", "username": provider["username"]})
    provider_file.write_text(json.dumps(data))
    assert post(server + "/api/xtream/settings", payload)[0] == 200
    assert json.loads(store.read_text())["enabled"] is True
    assert json.loads(provider_file.read_text())["providers"][0] == provider


def test_missing_provider_credentials_cannot_enable(server, store):
    provider_file = store.parent / "iptv.json"
    data = json.loads(provider_file.read_text())
    del data["providers"][0]["password"]
    provider_file.write_text(json.dumps(data))
    assert post(server + "/api/xtream/settings", {
        "enabled": True, "username": "u", "password": "p", "provider_id": "p1"})[0] == 400
    assert not store.exists()


def test_can_disable_when_provider_is_deleted(server, store):
    path = server + "/api/xtream/settings"
    assert post(path, {"enabled": True, "username": "u", "password": "p",
                       "provider_id": "p1"})[0] == 200
    (store.parent / "iptv.json").write_text('{"providers":[]}')
    assert post(path, {"enabled": True})[0] == 400
    assert post(path, {"enabled": False})[0] == 200
    assert not xtream_config.verify_credentials("u", "p")


def test_atomic_replace_failure_preserves_previous_data(server, store, monkeypatch):
    path = server + "/api/xtream/settings"
    assert post(path, {"username": "first"})[0] == 200
    original = store.read_bytes()

    def fail_replace(*args):
        raise OSError("failure")

    monkeypatch.setattr(os, "replace", fail_replace)
    assert post(path, {"username": "second"})[0] == 500
    assert store.read_bytes() == original
    assert not list(store.parent.glob(".xtream-*"))


def test_settings_page_shows_gateway_controls(server, store):
    status, html = http(server + "/iptv?tab=settings")
    assert status == 200
    assert "xtream-enabled" not in http(server + "/settings")[1]
    for element in ("xtream-enabled", "xtream-username", "xtream-password",
                    "xtream-provider", "xtream-limit", "saveXtream", "loadXtream"):
        assert element in html
    assert "Direct connections share its slots" in html
    assert "HTTP exposes them beyond WireGuard" in html
    assert "xtream-admin-token" not in html
