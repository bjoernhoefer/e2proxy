"""Trigger the Jellyfin "Sync Xtream Library" task when the gateway's VOD selection changes.

Settings live in DATA_DIR/jellyfin_sync.json (0600). The API key (sent as `Authorization: MediaBrowser Token=…`) is write-only: it is
never returned to clients or logged. notify() is cheap and debounced; the worker compares
a fingerprint of the gateway provider's VOD snapshot and only calls Jellyfin on a real
change, so hourly refreshes without new episodes cost no Jellyfin sync.
"""
import hashlib
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from e2proxy import extensions, iptv
from e2proxy.logs import log

TASK_KEY = "XtreamLibrarySync"
DEBOUNCE_SECONDS = 30
TIMEOUT_SECONDS = 5
_FILE = "jellyfin_sync.json"
_DEFAULT = {"enabled": False, "url": "", "api_key": ""}
_lock = threading.Lock()
_wake = threading.Condition()
_state = {"due": 0.0, "running": False, "fingerprint": None,
          "last": {"time": 0, "ok": None, "message": ""}}


def _path():
    return os.path.join(iptv.DATA_DIR, _FILE)


def _valid_url(value):
    if not isinstance(value, str) or len(value) > 256 or any(ord(c) < 33 or ord(c) == 127 for c in value):
        return False
    if not value:
        return True
    parts = urllib.parse.urlsplit(value)
    return (parts.scheme in ("http", "https") and bool(parts.hostname) and not parts.username
            and not parts.password and not parts.query and not parts.fragment)


def _valid_key(value):
    return isinstance(value, str) and len(value) <= 128 and all(c.isalnum() or c in "-_" for c in value)


def _read():
    try:
        with open(_path(), encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return dict(_DEFAULT)
    if (not isinstance(data, dict) or set(data) != set(_DEFAULT) or type(data["enabled"]) is not bool
            or not _valid_url(data["url"]) or not _valid_key(data["api_key"])):
        raise ValueError("Invalid Jellyfin sync settings")
    return data


def _write(data):
    os.makedirs(iptv.DATA_DIR, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".jellyfin-sync-", dir=iptv.DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            os.fchmod(file.fileno(), 0o600)
            json.dump(data, file, ensure_ascii=True)
            file.flush()
            os.fsync(file.fileno())
        os.replace(path, _path())
    finally:
        if os.path.exists(path):
            os.unlink(path)


def _public(data):
    return {"enabled": data["enabled"], "url": data["url"], "has_api_key": bool(data["api_key"]),
            "last": dict(_state["last"])}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _call(settings, method, path):
    request = urllib.request.Request(
        settings["url"].rstrip("/") + path, method=method,
        data=b"" if method == "POST" else None,
        headers={"Authorization": f'MediaBrowser Token="{settings["api_key"]}"',
                 "Accept": "application/json",
                 "User-Agent": "e2proxy"})
    with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        return response.status, response.read(1 << 20)


def trigger(settings):
    """Start the Jellyfin task once; returns (ok, message) without secrets."""
    try:
        _status, body = _call(settings, "GET", "/ScheduledTasks?isHidden=false")
        tasks = json.loads(body)
        task = next((t for t in tasks if isinstance(t, dict) and t.get("Key") == TASK_KEY), None)
        if not task or not isinstance(task.get("Id"), str) or not task["Id"].isalnum():
            return False, "Jellyfin task 'Sync Xtream Library' not found"
        status, _body = _call(settings, "POST", "/ScheduledTasks/Running/" + task["Id"])
        return status in (200, 204), f"HTTP {status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except (OSError, ValueError) as exc:
        return False, type(exc).__name__


def _record(ok, message):
    _state["last"] = {"time": int(time.time()), "ok": ok, "message": message}
    if ok:
        log.info(f"Jellyfin sync triggered ({message})", extra={"component": "jellyfin"})
    else:
        log.warning(f"Jellyfin sync trigger failed: {message}", extra={"component": "jellyfin"})


def _fingerprint():
    from e2proxy import iptv_vod, xtream_config

    provider_id = xtream_config.get_settings().get("provider_id", "")
    if not provider_id:
        return None
    snapshot = iptv_vod.get_vod_snapshot(provider_id)
    content = json.dumps(snapshot, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("ascii")).hexdigest()


def _worker():
    with _wake:
        while (wait := _state["due"] - time.monotonic()) > 0:
            _wake.wait(wait)
        _state["running"] = False
    try:
        settings = _read()
        if not settings["enabled"] or not settings["url"] or not settings["api_key"]:
            return
        fingerprint = _fingerprint()
        if fingerprint is None or fingerprint == _state["fingerprint"]:
            return
        ok, message = trigger(settings)
        _record(ok, message)
        if ok:
            _state["fingerprint"] = fingerprint
    except Exception as exc:  # never let a background notification crash anything
        _record(False, type(exc).__name__)


def notify():
    """Schedule a debounced check after a VOD selection or folder change."""
    with _wake:
        _state["due"] = time.monotonic() + DEBOUNCE_SECONDS
        _wake.notify_all()
        if _state["running"]:
            return
        _state["running"] = True
    threading.Thread(target=_worker, name="jellyfin-sync", daemon=True).start()


def _allowed(req):
    from e2proxy.xtream_gateway import _direct_private_client

    return _direct_private_client(req.client_ip, req.headers)


@extensions.route("GET", "/api/jellyfin/sync/settings")
def settings_api(req):
    if not _allowed(req):
        return {"ok": False, "error": "Private client required"}, 403
    try:
        with _lock:
            return _public(_read())
    except (OSError, ValueError, UnicodeError):
        return {"ok": False, "error": "Could not read Jellyfin sync settings"}, 500


@extensions.route("POST", "/api/jellyfin/sync/settings")
def save_settings_api(req):
    if not _allowed(req):
        return {"ok": False, "error": "Private client required"}, 403
    payload = req.data
    if not isinstance(payload, dict) or set(payload) - set(_DEFAULT):
        return {"ok": False, "error": "Invalid settings fields"}, 400
    try:
        with _lock:
            data = _read()
            if "enabled" in payload:
                if type(payload["enabled"]) is not bool:
                    raise ValueError("Invalid field: enabled")
                data["enabled"] = payload["enabled"]
            if "url" in payload:
                url = payload["url"].strip() if isinstance(payload["url"], str) else None
                if not _valid_url(url):
                    raise ValueError("Invalid Jellyfin URL")
                data["url"] = url
            if payload.get("api_key"):
                if not _valid_key(payload["api_key"].strip()):
                    raise ValueError("Invalid API key")
                data["api_key"] = payload["api_key"].strip()
            if data["enabled"] and (not data["url"] or not data["api_key"]):
                raise ValueError("URL and API key are required to enable")
            _write(data)
            return {"ok": True, "settings": _public(data)}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400
    except (OSError, UnicodeError):
        log.error("Jellyfin sync settings could not be saved")
        return {"ok": False, "error": "Could not save Jellyfin sync settings"}, 500


@extensions.route("POST", "/api/jellyfin/sync/run")
def run_api(req):
    if not _allowed(req):
        return {"ok": False, "error": "Private client required"}, 403
    try:
        settings = _read()
    except (OSError, ValueError, UnicodeError):
        return {"ok": False, "error": "Could not read Jellyfin sync settings"}, 500
    if not settings["url"] or not settings["api_key"]:
        return {"ok": False, "error": "URL and API key are required"}, 400
    ok, message = trigger(settings)
    _record(ok, message)
    return {"ok": ok, "message": message}, (200 if ok else 502)
