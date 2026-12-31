"""LAN-only, restricted listener for the Wurlitzer catalogue."""
import http.server
import ipaddress
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import urllib.parse

from e2proxy import central_catalog, extensions, iptv, iptv_catalog, iptv_vod, jellyfin_sync, node, xtream_config
from e2proxy.logs import get_log_entries, get_log_entries_from_disk, log

DEFAULTS = {"enabled": True, "port": 8890, "providers": None,
            "prefixes": ["4K-DE -", "DE -"], "excluded": []}
_state_lock = threading.RLock()
_server = None
_status = {"running": False, "port": None, "error": ""}
_PROVIDER_ID = re.compile(r"[A-Za-z0-9._-]{1,100}")
_PRIVATE = tuple(ipaddress.ip_network(value) for value in
                 ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _settings_path():
    return os.path.join(iptv.DATA_DIR, "wurlitzer.json")


def _validate(data):
    if not isinstance(data, dict) or set(data) != set(DEFAULTS):
        raise ValueError("Invalid settings")
    if type(data["enabled"]) is not bool or type(data["port"]) is not int or not 1 <= data["port"] <= 65535:
        raise ValueError("Invalid service settings")
    providers = data["providers"]
    if providers is not None and (not isinstance(providers, list) or len(providers) > 64 or
                                  any(not isinstance(p, str) or not _PROVIDER_ID.fullmatch(p)
                                      for p in providers) or len(set(providers)) != len(providers)):
        raise ValueError("Invalid providers")
    for key in ("prefixes", "excluded"):
        entries = data[key]
        if (not isinstance(entries, list) or len(entries) > 20 or
                any(not isinstance(item, str) or not item.strip() or len(item) > 100 or
                    any(ord(char) < 32 for char in item) for item in entries)):
            raise ValueError("Invalid search preferences")
    return data


def settings():
    try:
        with open(_settings_path(), encoding="utf-8") as file:
            return _validate(json.load(file))
    except FileNotFoundError:
        return {key: value.copy() if isinstance(value, list) else value for key, value in DEFAULTS.items()}


def _write(data):
    _validate(data)
    os.makedirs(iptv.DATA_DIR, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".wurlitzer-", dir=iptv.DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            os.fchmod(file.fileno(), 0o600)
            json.dump(data, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(path, _settings_path())
    finally:
        if os.path.exists(path):
            os.unlink(path)


def _activity(message):
    log.info("Wurlitzer: %s", message)


def _private(address):
    try:
        ip = ipaddress.ip_address(address)
        return ip.version == 4 and any(ip in network for network in _PRIVATE)
    except ValueError:
        return False


def _host_allowed(host, port):
    try:
        parsed = urllib.parse.urlsplit("http://" + host)
        return (parsed.username is None and parsed.password is None and
                not parsed.path and not parsed.query and not parsed.fragment and
                (parsed.port or 80) == port and
                (parsed.hostname == "localhost" or _private(parsed.hostname or "")))
    except ValueError:
        return False


def _same_origin(origin, host):
    try:
        supplied = urllib.parse.urlsplit(origin)
        expected = urllib.parse.urlsplit("http://" + host)
        return (supplied.scheme == "http" and supplied.hostname is not None and expected.hostname is not None and
                supplied.username is None and supplied.password is None and
                not supplied.path and not supplied.query and not supplied.fragment and
                supplied.hostname == expected.hostname and (supplied.port or 80) == (expected.port or 80))
    except ValueError:
        return False


def _allowed_provider(provider_id, options):
    if not isinstance(provider_id, str) or not _PROVIDER_ID.fullmatch(provider_id):
        return False
    providers = {item["id"] for item in iptv.get_providers()}
    return provider_id in providers and (options["providers"] is None or provider_id in options["providers"])


def _sync_state():
    try:
        data = jellyfin_sync._read()
    except (OSError, ValueError, UnicodeError):
        return "unavailable"
    if not data["enabled"] or not data["url"] or not data["api_key"]:
        return "not_configured"
    gateway = xtream_config.get_settings()
    if not gateway["enabled"] or not gateway["provider_id"] or not iptv.get_providers():
        return "gateway_disabled"
    return "pending"


def _result(value):
    return value if isinstance(value, tuple) else (value, 200)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, _format, *args):
        pass

    def _headers(self, status, content_type, length):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "media-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                         "form-action 'self'")
        super().end_headers()

    def _json(self, data, status=200):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(payload))
        self.wfile.write(payload)

    def _guard(self, changing=False):
        host = self.headers.get("Host", "")
        if (not _private(self.client_address[0]) or
                any(self.headers.get(name) for name in ("Forwarded", "X-Forwarded-For", "X-Real-IP")) or
                self.headers.get("Sec-Fetch-Site", "").lower() == "cross-site" or
                not _host_allowed(host, self.server.server_port)):
            self._json({"ok": False, "error": "Private direct client and local IP address required"}, 403)
            return False
        if changing and (not _same_origin(self.headers.get("Origin", ""), host) or
                         self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json" or
                         self.headers.get("X-Wurlitzer") != "1"):
            self._json({"ok": False, "error": "Same-origin request required"}, 403)
            return False
        return True

    def do_GET(self):
        if not self._guard():
            return
        from e2proxy.webui import wurlitzer_ui
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/":
            page = wurlitzer_ui.PAGE.encode("utf-8")
            self._headers(200, "text/html; charset=utf-8", len(page))
            self.wfile.write(page)
            return
        try:
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, max_num_fields=16)
            options = settings()
            if parsed.path == "/api/sync":
                since = int(query.get("since", ["0"])[0])
                state = _sync_state()
                last = jellyfin_sync._state["last"]
                result = {"ok": True, "sync": state}
                if last["time"] >= since and last["ok"] is not None:
                    result["last_operation_ok"] = last["ok"]
                self._json(result)
                return
            if parsed.path == "/api/search":
                text = query.get("q", [""])[0]
                offset = int(query.get("offset", ["0"])[0])
                ids = [p["id"] for p in iptv.get_providers()
                       if options["providers"] is None or p["id"] in options["providers"]]
                result = iptv_catalog.search_vod(ids, text, options["prefixes"], options["excluded"], 30, offset)
                _activity("search")
                self._json({"ok": True, **result})
                return
            if parsed.path == "/api/selected":
                offset = int(query.get("offset", ["0"])[0])
                providers = {p["id"]: p["name"] for p in iptv.get_providers()
                             if options["providers"] is None or p["id"] in options["providers"]}
                result = iptv_vod.selected_titles(list(providers), offset)
                for item in result["items"]:
                    item["provider_name"] = providers[item["provider_id"]]
                self._json({"ok": True, **result})
                return
            if parsed.path == "/api/series":
                provider, item_id = query.get("provider", [""])[0], query.get("id", [""])[0]
                if not _allowed_provider(provider, options):
                    self._json({"ok": False, "error": "Provider unavailable"}, 404)
                    return
                request = extensions.Request("GET", "", {"provider": provider, "id": item_id}, {},
                                             self.client_address[0], self.headers)
                result, status = _result(
                    iptv_vod.managed_series(provider, item_id) if query.get("managed") == ["1"]
                    else iptv_vod.get_series(request))
                self._json(result, status)
                return
            if parsed.path == "/preview":
                provider, kind = query.get("provider", [""])[0], query.get("kind", [""])[0]
                if not _allowed_provider(provider, options) or kind not in ("movie", "episode"):
                    self._json({"ok": False, "error": "Preview unavailable"}, 404)
                    return
                if kind == "episode":
                    series = query.get("series", [""])[0]
                    episode = query.get("id", [""])[0]
                    request = extensions.Request("GET", "", {"provider": provider, "id": series}, {},
                                                 self.client_address[0], self.headers)
                    details, status = _result(iptv_vod.get_series(request))
                    match = next((e for season in details.get("seasons", []) for e in season["episodes"]
                                  if e["id"] == episode), None) if status == 200 else None
                    if not match or not match["extension"]:
                        self._json({"ok": False, "error": "Episode unavailable"}, 404)
                        return
                    query["ext"] = [match["extension"]]
                _activity("preview")
                iptv_vod.serve_preview(self, query)
                return
            self._json({"ok": False, "error": "Not found"}, 404)
        except central_catalog.CentralError as error:
            result, status = error.response()
            self._json(result, status)
        except sqlite3.OperationalError as error:
            log.warning("Wurlitzer database request failed: %s", type(error).__name__)
            self._json({"ok": False, "error": "Catalogue search unavailable or timed out"}, 503)
        except (ValueError, OSError, sqlite3.Error) as error:
            log.warning("Wurlitzer request failed: %s", type(error).__name__)
            self._json({"ok": False, "error": "Request failed"}, 400)

    def do_POST(self):
        if not self._guard(changing=True):
            return
        path = urllib.parse.urlsplit(self.path).path
        if path not in ("/api/add", "/api/remove"):
            self._json({"ok": False, "error": "Not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16384:
                raise ValueError("Invalid request length")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict) or set(data) - {
                    "provider_id", "id", "kind", "mode", "seasons", "episodes", "scope", "target", "revision"}:
                raise ValueError("Invalid request")
            if not _allowed_provider(data.get("provider_id"), settings()):
                self._json({"ok": False, "error": "Provider unavailable"}, 404)
                return
            kind = data.get("kind")
            adding = path == "/api/add"
            if kind == "movies":
                payload = {"provider_id": data["provider_id"], "id": data.get("id"), "selected": adding}
                function = iptv_vod.select_movie
            elif kind == "series":
                payload = {"provider_id": data["provider_id"], "id": data.get("id"), "selected": adding}
                if adding:
                    payload.update(mode=data.get("mode"), seasons=data.get("seasons", []),
                                   episodes=data.get("episodes", []), additive=True)
                    function = iptv_vod.select_series
                else:
                    payload.update(scope=data.get("scope"), target=data.get("target"),
                                   revision=data.get("revision"))
                    function = iptv_vod.remove_series_items
            else:
                raise ValueError("Invalid kind")
            request = extensions.Request("POST", "", {}, payload, self.client_address[0], self.headers)
            started = int(time.time())
            result, status = _result(function(request))
            if status == 200 and result.get("ok"):
                _activity("selection added" if adding else "selection removed")
                result = {"ok": True, "sync": _sync_state(), "since": started}
            self._json(result, status)
        except (ValueError, OSError, UnicodeError, sqlite3.Error):
            self._json({"ok": False, "error": "Invalid request"}, 400)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address):
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def restart():
    global _server
    with _state_lock:
        if _server:
            _server.shutdown()
            _server.server_close()
            _server = None
        _status.update(running=False, port=None, error="")
        try:
            config = settings()
            if not config["enabled"] or not node.has_iptv():
                return
            _server = Server(("0.0.0.0", config["port"]))
            _status.update(running=True, port=config["port"])
            threading.Thread(target=_server.serve_forever, name="wurlitzer", daemon=True).start()
            _activity(f"listener started on port {config['port']}")
        except (OSError, ValueError, UnicodeError) as error:
            _status["error"] = type(error).__name__
            log.error("Wurlitzer listener failed: %s", type(error).__name__)


@extensions.route("GET", "/api/wurlitzer/settings")
def settings_api(req):
    from e2proxy.xtream_gateway import _direct_private_client
    if not _direct_private_client(req.client_ip, req.headers):
        return {"ok": False, "error": "Private client required"}, 403
    try:
        disk = get_log_entries_from_disk("INFO", recent_bytes=256 * 1024)
        activity = [entry for entry in disk if entry.get("source") == "wurlitzer"]
        if not activity:
            activity = [entry for entry in get_log_entries(n=500) if entry.get("source") == "wurlitzer"]
        return {"ok": True, "settings": settings(), "status": dict(_status),
                "providers": [{"id": p["id"], "name": p["name"]} for p in iptv.get_providers()],
                "activity": activity[-50:]}
    except (OSError, ValueError, UnicodeError):
        return {"ok": False, "error": "Could not read settings"}, 500


@extensions.route("POST", "/api/wurlitzer/settings")
def save_settings_api(req):
    from e2proxy.xtream_gateway import _direct_private_client
    if not _direct_private_client(req.client_ip, req.headers):
        return {"ok": False, "error": "Private client required"}, 403
    headers = req.headers or {}
    origin = headers.get("Origin", "")
    if (headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json" or
            headers.get("Sec-Fetch-Site", "").lower() == "cross-site" or
            (origin and not _same_origin(origin, headers.get("Host", "")))):
        return {"ok": False, "error": "Same-origin JSON request required"}, 403
    try:
        with _state_lock:
            previous = settings()
            _write(req.data)
            if (previous["enabled"] != req.data["enabled"] or previous["port"] != req.data["port"] or
                    (req.data["enabled"] and node.has_iptv() and not _status["running"])):
                restart()
        return {"ok": True, "status": dict(_status)}
    except ValueError:
        return {"ok": False, "error": "Invalid settings"}, 400
    except (OSError, UnicodeError):
        log.error("Wurlitzer settings could not be saved")
        return {"ok": False, "error": "Could not save settings"}, 500


extensions.register(extensions.Extension(name="wurlitzer", start=restart, enabled=node.has_iptv))
