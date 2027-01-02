"""Restricted listener for the Wurlitzer catalogue; LAN-only unless external access is enabled."""
import collections
import http.cookies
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

from e2proxy import (central_catalog, extensions, iptv, iptv_catalog, iptv_vod, jellyfin_sync, node,
                     wurlitzer_users, xtream_config)
from e2proxy import wurlitzer_jellyfin  # noqa: F401  registers the user administration routes
from e2proxy.logs import get_log_entries, get_log_entries_from_disk, log

DEFAULTS = {"enabled": True, "port": 8890, "providers": None,
            "prefixes": ["4K-DE -", "DE -"], "excluded": []}
_state_lock = threading.RLock()
_server = None
_status = {"running": False, "port": None, "error": ""}
_PROVIDER_ID = re.compile(r"[A-Za-z0-9._-]{1,100}")
_PRIVATE = tuple(ipaddress.ip_network(value) for value in
                 ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_PROXY_HEADERS = ("Forwarded", "X-Forwarded-For", "X-Real-IP", "CF-Connecting-IP")
# Name-only logins are guessable, so failed attempts from outside are capped.
_FAILED_LIMIT, _FAILED_WINDOW = 20, 300
_failed_logins = collections.deque()
_failed_lock = threading.Lock()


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


def _write(data, target=None):
    if target is None:
        _validate(data)
    os.makedirs(iptv.DATA_DIR, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".wurlitzer-", dir=iptv.DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            os.fchmod(file.fileno(), 0o600)
            json.dump(data, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(path, target or _settings_path())
    finally:
        if os.path.exists(path):
            os.unlink(path)


def _access_path():
    # A separate file: older versions reject unknown keys in wurlitzer.json after a rollback.
    return os.path.join(iptv.DATA_DIR, "wurlitzer_access.json")


def external_access():
    try:
        with open(_access_path(), encoding="utf-8") as file:
            return json.load(file) == {"external": True}
    except (OSError, ValueError, UnicodeError):
        return False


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


def _public_host(host):
    try:
        parsed = urllib.parse.urlsplit("http://" + host)
        return bool(parsed.hostname and parsed.username is None and parsed.password is None and
                    not parsed.path and not parsed.query and not parsed.fragment and parsed.port != 0)
    except ValueError:
        return False


def _same_origin(origin, host, schemes=("http",)):
    try:
        supplied = urllib.parse.urlsplit(origin)
        expected = urllib.parse.urlsplit("http://" + host)
        if supplied.scheme not in schemes:
            return False
        default = 443 if supplied.scheme == "https" else 80
        return (supplied.hostname is not None and expected.hostname is not None and
                supplied.username is None and supplied.password is None and
                not supplied.path and not supplied.query and not supplied.fragment and
                supplied.hostname == expected.hostname and
                (supplied.port or default) == (expected.port or default))
    except ValueError:
        return False


def _allowed_provider(provider_id, options):
    if not isinstance(provider_id, str) or not _PROVIDER_ID.fullmatch(provider_id):
        return False
    providers = {item["id"] for item in iptv.get_providers()}
    return provider_id in providers and (options["providers"] is None or provider_id in options["providers"])


def _sync_state(user=None):
    try:
        data = jellyfin_sync._read()
    except (OSError, ValueError, UnicodeError):
        return "unavailable"
    if not data["enabled"] or not data["url"] or not data["api_key"]:
        return "not_configured"
    gateway = xtream_config.get_settings()
    if not gateway["enabled"] or not gateway["provider_id"] or not iptv.get_providers():
        return "gateway_disabled"
    if user and not user["provisioned"]:
        return "library_missing"
    return "pending"


def _public_user(user, allowed):
    provider = iptv.get_provider(wurlitzer_users.provider_for(user, allowed))
    return {"name": user["name"], "movies_library": user["movies_library"],
            "series_library": user["series_library"],
            "provider_name": provider["name"] if provider else ""}


def _result(value):
    return value if isinstance(value, tuple) else (value, 200)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    _cookie = ""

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
        if self._cookie:
            headers = getattr(self, "headers", None) or {}
            https = (headers.get("X-Forwarded-Proto", "").lower() == "https" or
                     headers.get("Origin", "").startswith("https://"))
            self.send_header("Set-Cookie", self._cookie + ("; Secure" if https else ""))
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

    def _local(self):
        return (_private(self.client_address[0]) and
                not any(self.headers.get(name) for name in _PROXY_HEADERS) and
                _host_allowed(self.headers.get("Host", ""), self.server.server_port))

    def _guard(self, changing=False):
        host = self.headers.get("Host", "")
        self._external = not self._local()
        if (self.headers.get("Sec-Fetch-Site", "").lower() == "cross-site" or
                (self._external and not (external_access() and _public_host(host)))):
            self._json({"ok": False, "error": "Private direct client and local IP address required"}, 403)
            return False
        if self._external:
            try:
                named = bool(wurlitzer_users.users())
            except (OSError, ValueError, UnicodeError):
                named = False
            if not named:
                self._json({"ok": False, "error": "External access requires Wurlitzer users"}, 403)
                return False
        schemes = ("http", "https") if self._external else ("http",)
        if changing and (not _same_origin(self.headers.get("Origin", ""), host, schemes) or
                         self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json" or
                         self.headers.get("X-Wurlitzer") != "1"):
            self._json({"ok": False, "error": "Same-origin request required"}, 403)
            return False
        return True

    def _session(self):
        """(state, user). Without configured users there is no login; else renew the cookie."""
        try:
            if not wurlitzer_users.users():
                return "ok", None
            cookies = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
            morsel = cookies.get(wurlitzer_users.COOKIE)
            user = wurlitzer_users.session_user(morsel.value if morsel else "")
            if not user:
                return "login", None
            self._cookie = wurlitzer_users.cookie_header(wurlitzer_users.session_token(user))
            return "ok", user
        except (OSError, ValueError, UnicodeError, http.cookies.CookieError):
            log.error("Wurlitzer users could not be read")
            self._json({"ok": False, "error": "Login unavailable"}, 503)
            return "error", None

    def _login_required(self):
        self._cookie = wurlitzer_users.cookie_header()
        self._json({"ok": False, "error": "Login required", "login": True}, 401)

    def do_GET(self):
        self._cookie = ""
        if not self._guard():
            return
        from e2proxy.webui import wurlitzer_ui
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/favicon.ico":
            self._headers(404, "text/plain", 0)
            return
        state, user = self._session()
        if state == "error":
            return
        if parsed.path == "/":
            page = wurlitzer_ui.PAGE.encode("utf-8")
            self._headers(200, "text/html; charset=utf-8", len(page))
            self.wfile.write(page)
            return
        if state == "login" and parsed.path != "/api/session":
            self._login_required()
            return
        with wurlitzer_users.use(user):
            self._get(parsed, user)

    def _get(self, parsed, user):
        try:
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, max_num_fields=16)
            options = settings()
            providers = {p["id"]: p["name"] for p in iptv.get_providers()
                         if user or options["providers"] is None or p["id"] in options["providers"]}
            own_provider = wurlitzer_users.provider_for(user, options["providers"]) if user else None
            if parsed.path == "/api/session":
                self._json({"ok": True, "login_required": bool(wurlitzer_users.users()),
                            "user": _public_user(user, options["providers"]) if user else None})
                return
            if parsed.path == "/api/sync":
                since = int(query.get("since", ["0"])[0])
                state = _sync_state(user)
                last = jellyfin_sync._state["last"]
                result = {"ok": True, "sync": state}
                if state == "pending" and last["time"] >= since and last["ok"] is not None:
                    result["last_operation_ok"] = last["ok"]
                self._json(result)
                return
            if parsed.path == "/api/search":
                text = query.get("q", [""])[0]
                offset = int(query.get("offset", ["0"])[0])
                ids = ([own_provider] if own_provider else []) if user else list(providers)
                result = iptv_catalog.search_vod(ids, text, options["prefixes"], options["excluded"], 30, offset)
                _activity("search")
                self._json({"ok": True, **result})
                return
            if parsed.path == "/api/selected":
                offset = int(query.get("offset", ["0"])[0])
                result = iptv_vod.selected_titles(list(providers), offset)
                for item in result["items"]:
                    item["provider_name"] = providers[item["provider_id"]]
                self._json({"ok": True, **result})
                return
            if parsed.path == "/api/series":
                provider, item_id = query.get("provider", [""])[0], query.get("id", [""])[0]
                managed = query.get("managed") == ["1"]
                # Users search their own provider; existing selections stay manageable.
                if provider not in providers or (user and not managed and provider != own_provider):
                    self._json({"ok": False, "error": "Provider unavailable"}, 404)
                    return
                request = extensions.Request("GET", "", {"provider": provider, "id": item_id}, {},
                                             self.client_address[0], self.headers)
                result, status = _result(
                    iptv_vod.managed_series(provider, item_id) if managed
                    else iptv_vod.get_series(request))
                self._json(result, status)
                return
            if parsed.path == "/preview":
                provider, kind = query.get("provider", [""])[0], query.get("kind", [""])[0]
                if provider not in providers or kind not in ("movie", "episode"):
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
        self._cookie = ""
        if not self._guard(changing=True):
            return
        path = urllib.parse.urlsplit(self.path).path
        if path not in ("/api/add", "/api/remove", "/api/login", "/api/logout"):
            self._json({"ok": False, "error": "Not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16384:
                raise ValueError("Invalid request length")
            data = json.loads(self.rfile.read(length))
            if path == "/api/login":
                self._login(data)
                return
            if path == "/api/logout":
                self._cookie = wurlitzer_users.cookie_header()
                self._json({"ok": True})
                return
            if not isinstance(data, dict) or set(data) - {
                    "provider_id", "id", "kind", "mode", "seasons", "episodes", "scope", "target", "revision"}:
                raise ValueError("Invalid request")
            state, user = self._session()
            if state == "error":
                return
            if state == "login":
                self._login_required()
                return
            with wurlitzer_users.use(user):
                self._change(path, data, user)
        except (ValueError, OSError, UnicodeError, sqlite3.Error):
            self._json({"ok": False, "error": "Invalid request"}, 400)

    def _login(self, data):
        if not isinstance(data, dict) or set(data) != {"name"} or not isinstance(data["name"], str):
            raise ValueError("Invalid request")
        if self._external:
            with _failed_lock:
                while _failed_logins and _failed_logins[0] <= time.monotonic() - _FAILED_WINDOW:
                    _failed_logins.popleft()
                blocked = len(_failed_logins) >= _FAILED_LIMIT
            if blocked:
                self._json({"ok": False, "error": "Too many attempts, try again later"}, 429)
                return
        user = wurlitzer_users.find_login(data["name"])
        if not user:
            if self._external:
                with _failed_lock:
                    _failed_logins.append(time.monotonic())
                _activity("failed login from outside")
            self._json({"ok": False, "error": "Login not possible"}, 403)
            return
        self._cookie = wurlitzer_users.cookie_header(wurlitzer_users.session_token(user))
        _activity("login")
        self._json({"ok": True, "user": _public_user(user, settings()["providers"])})

    def _change(self, path, data, user):
        options = settings()
        provider = data.get("provider_id")
        adding = path == "/api/add"
        if user:
            # Adding uses the user's provider; removing own entries works for any existing one.
            known = (provider == wurlitzer_users.provider_for(user, options["providers"]) if adding
                     else bool(isinstance(provider, str) and iptv.get_provider(provider)))
        else:
            known = _allowed_provider(provider, options)
        if not known:
            self._json({"ok": False, "error": "Provider unavailable"}, 404)
            return
        kind = data.get("kind")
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
            result = {"ok": True, "sync": _sync_state(user), "since": started}
        self._json(result, status)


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
        return {"ok": True, "settings": {**settings(), "external": external_access()}, "status": dict(_status),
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
        data = dict(req.data) if isinstance(req.data, dict) else req.data
        external = data.pop("external", None) if isinstance(data, dict) else None
        if external is not None and type(external) is not bool:
            raise ValueError("Invalid settings")
        with _state_lock:
            previous = settings()
            _write(data)
            if external is not None:
                _write({"external": external}, _access_path())
            if (previous["enabled"] != data["enabled"] or previous["port"] != data["port"] or
                    (data["enabled"] and node.has_iptv() and not _status["running"])):
                restart()
        return {"ok": True, "status": dict(_status)}
    except ValueError:
        return {"ok": False, "error": "Invalid settings"}, 400
    except (OSError, UnicodeError):
        log.error("Wurlitzer settings could not be saved")
        return {"ok": False, "error": "Could not save settings"}, 500


extensions.register(extensions.Extension(name="wurlitzer", start=restart, enabled=node.has_iptv))
