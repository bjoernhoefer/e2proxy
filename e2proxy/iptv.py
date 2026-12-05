"""Xtream account settings and an explicit, lightweight connection test."""
import datetime
import json
import os
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

from e2proxy import extensions
from e2proxy.logs import log
from e2proxy.paths import DATA_DIR

SETTINGS_FILE = os.path.join(DATA_DIR, "iptv.json")
_lock = threading.Lock()


def _read():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Invalid IPTV settings file")
    return data


def _public(data):
    expiry = data.get("expires", "")
    warning = ""
    if expiry:
        days = (datetime.date.fromisoformat(expiry) - datetime.date.today()).days
        warning = "expired" if days < 0 else "soon" if days <= 7 else ""
    return {"url": data.get("url", ""), "username": data.get("username", ""),
            "expires": expiry, "has_password": bool(data.get("password")), "warning": warning}


def _validate(data, old):
    for key in ("url", "username", "password", "expires"):
        if key in data and not isinstance(data[key], str):
            raise ValueError("Invalid field: " + key)
    url = data.get("url", "").strip().rstrip("/")
    username = data.get("username", "").strip()
    password = data.get("password", "") or old.get("password", "")
    expires = data.get("expires", "").strip()
    parsed = urllib.parse.urlsplit(url)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid URL") from exc
    if (any(c.isspace() or ord(c) < 32 for c in url) or
            parsed.scheme not in ("http", "https") or not parsed.hostname or
            parsed.username is not None or parsed.password is not None or
            parsed.query or parsed.fragment or port == 0):
        raise ValueError("Enter an HTTP(S) server URL without credentials or query parameters")
    if not username or not password:
        raise ValueError("Username and password are required")
    if old.get("password") and not data.get("password") and (
            url != old.get("url") or username != old.get("username")):
        raise ValueError("Enter the password again when changing the server or username")
    if expires:
        try:
            if datetime.date.fromisoformat(expires).isoformat() != expires:
                raise ValueError
        except ValueError as exc:
            raise ValueError("Expiry must be a date in YYYY-MM-DD format") from exc
    return {"url": url, "username": username, "password": password, "expires": expires}


def _write(data):
    os.makedirs(DATA_DIR, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".iptv-", dir=DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(path, SETTINGS_FILE)
    finally:
        if os.path.exists(path):
            os.unlink(path)


@extensions.route("GET", "/api/iptv/settings")
def get_settings(req):
    with _lock:
        return _public(_read())


@extensions.route("POST", "/api/iptv/settings")
def save_settings(req):
    try:
        with _lock:
            data = _validate(req.data, _read())
            _write(data)
            return {"ok": True, "settings": _public(data)}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400
    except OSError:
        log.error("IPTV settings could not be saved")
        return {"ok": False, "error": "Could not save IPTV settings"}, 500


@extensions.route("DELETE", "/api/iptv/settings")
def delete_settings(req):
    try:
        with _lock:
            try:
                os.unlink(SETTINGS_FILE)
            except FileNotFoundError:
                pass
        return {"ok": True}
    except OSError:
        log.error("IPTV settings could not be deleted")
        return {"ok": False, "error": "Could not delete IPTV settings"}, 500


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@extensions.route("POST", "/api/iptv/test")
def test_connection(req):
    with _lock:
        data = _read()
    if not all(data.get(k) for k in ("url", "username", "password")):
        return {"ok": False, "error": "Save IPTV settings first"}, 400
    query = urllib.parse.urlencode({"username": data["username"], "password": data["password"]})
    request = urllib.request.Request(data["url"] + "/player_api.php?" + query,
                                     headers={"User-Agent": "e2proxy"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=8) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Response too large")
        payload = json.loads(raw)
        user = payload.get("user_info", {}) if isinstance(payload, dict) else {}
        if not isinstance(user, dict):
            raise ValueError("Invalid user_info")
        if str(user.get("auth", "")) != "1":
            return {"ok": False, "error": "Provider rejected the credentials"}, 401
        return {"ok": True}
    except (OSError, ValueError, UnicodeError):
        log.warning("IPTV connection test failed")
        return {"ok": False, "error": "Provider unreachable or invalid response"}, 502
