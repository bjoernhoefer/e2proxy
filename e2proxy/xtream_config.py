"""Xtream gateway configuration; importing this module registers its settings API.

get_settings() returns a private snapshot including password_hash. Protocol handlers
should use verify_credentials() and must never return that snapshot to clients.
"""
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading

from e2proxy import extensions, iptv
from e2proxy.logs import log

_ITERATIONS = 310_000
_lock = threading.Lock()
# "vod_redirect": movies and series go straight to their provider, live TV stays pooled here.
DELIVERY_MODES = ("redirect", "vod_redirect", "proxy")
_DEFAULT = {"enabled": False, "username": "", "password_hash": "",
            "max_connections": 1, "provider_id": "", "delivery": "redirect"}


def _valid_hash(value):
    if not isinstance(value, str):
        return False
    parts = value.split("$")
    if len(parts) != 4 or parts[:2] != ["pbkdf2_sha256", str(_ITERATIONS)]:
        return False
    try:
        return (len(parts[2]) == 32 and len(bytes.fromhex(parts[2])) == 16
                and len(parts[3]) == 64 and len(bytes.fromhex(parts[3])) == 32)
    except ValueError:
        return False


def _read():
    try:
        with open(os.path.join(iptv.DATA_DIR, "xtream.json"), encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return dict(_DEFAULT)
    if not valid(data):
        raise ValueError("Invalid Xtream settings file")
    return data


def valid(data):
    """True when ``data`` is a complete, well-formed settings record (file or config sync)."""
    return (isinstance(data, dict) and set(data) | {"delivery"} == set(_DEFAULT)
            and data.get("delivery", "redirect") in DELIVERY_MODES
            and type(data["enabled"]) is bool
            and isinstance(data["username"], str) and len(data["username"]) <= 256
            and isinstance(data["provider_id"], str) and len(data["provider_id"]) <= 256
            and type(data["max_connections"]) is int
            and 1 <= data["max_connections"] <= 1000
            and (data["password_hash"] == "" or _valid_hash(data["password_hash"])))


def get_settings() -> dict:
    """Return private settings; invalid or missing credentials always disable the gateway."""
    try:
        with _lock:
            data = _read()
    except (OSError, ValueError, UnicodeError):
        log.error("Xtream settings could not be read")
        return dict(_DEFAULT)
    if not data["username"].strip() or not _valid_hash(data["password_hash"]):
        data["enabled"] = False
    return data


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${digest.hex()}"


def password_matches(password: str, encoded: str) -> bool:
    if not isinstance(password, str) or len(password) > 1024 or not _valid_hash(encoded) or not encoded:
        return False
    parts = encoded.split("$")
    try:
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     bytes.fromhex(parts[2]), _ITERATIONS)
        return hmac.compare_digest(digest, bytes.fromhex(parts[3]))
    except (UnicodeError, ValueError):
        return False


def verify_credentials(username: str, password: str) -> bool:
    """Authenticate gateway credentials, returning False when disabled or invalid."""
    if not isinstance(username, str) or not isinstance(password, str):
        return False
    if len(username) > 256 or len(password) > 1024:
        return False
    settings = get_settings()
    if not settings["enabled"]:
        return False
    parts = settings["password_hash"].split("$")
    try:
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     bytes.fromhex(parts[2]), _ITERATIONS)
        username_ok = hmac.compare_digest(username.encode("utf-8"),
                                          settings["username"].encode("utf-8"))
        password_ok = hmac.compare_digest(digest, bytes.fromhex(parts[3]))
        return username_ok and password_ok
    except (UnicodeError, ValueError):
        return False


def _public(data):
    return {"enabled": data["enabled"], "username": data["username"],
            "has_password": bool(data["password_hash"]),
            "max_connections": data["max_connections"], "provider_id": data["provider_id"],
            "delivery": data.get("delivery", "redirect")}


def _write(data):
    os.makedirs(iptv.DATA_DIR, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".xtream-", dir=iptv.DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            os.fchmod(file.fileno(), 0o600)
            json.dump(data, file, ensure_ascii=True)
            file.flush()
            os.fsync(file.fileno())
        os.replace(path, os.path.join(iptv.DATA_DIR, "xtream.json"))
    finally:
        if os.path.exists(path):
            os.unlink(path)


@extensions.route("GET", "/api/xtream/settings")
def settings_api(req):
    from e2proxy.xtream_gateway import _direct_private_client

    if not _direct_private_client(req.client_ip, req.headers):
        return {"ok": False, "error": "Private client required"}, 403
    try:
        with _lock:
            data = _read()
    except (OSError, ValueError, UnicodeError):
        log.error("Xtream settings could not be read")
        return {"ok": False, "error": "Could not read Xtream settings"}, 500
    if not data["username"].strip() or not data["password_hash"]:
        data["enabled"] = False
    return _public(data)


@extensions.route("POST", "/api/xtream/settings")
def save_settings_api(req):
    from e2proxy.xtream_gateway import _direct_private_client, _provider

    if not _direct_private_client(req.client_ip, req.headers):
        return {"ok": False, "error": "Private client required"}, 403
    if not isinstance(req.data, dict):
        return {"ok": False, "error": "Invalid settings fields"}, 400
    try:
        with _lock:
            try:
                old = _read()
            except (ValueError, UnicodeError):
                log.error("Xtream settings file is invalid")
                return {"ok": False, "error": "Could not read Xtream settings"}, 500
            payload = req.data
            if set(payload) - {"enabled", "username", "password", "provider_id",
                               "max_connections", "delivery"}:
                raise ValueError("Invalid settings fields")
            data = dict(old)
            for key in ("username", "provider_id", "password"):
                if key in payload and (not isinstance(payload[key], str)
                                       or len(payload[key]) > (1024 if key == "password" else 256)
                                       or any(ord(c) < 32 or ord(c) == 127 for c in payload[key])):
                    raise ValueError("Invalid field: " + key)
                if key in payload:
                    try:
                        payload[key].encode("utf-8")
                    except UnicodeError:
                        raise ValueError("Invalid field: " + key) from None
            for key in ("username", "provider_id"):
                if key in payload:
                    data[key] = payload[key].strip()
            if "enabled" in payload:
                if type(payload["enabled"]) is not bool:
                    raise ValueError("Invalid field: enabled")
                data["enabled"] = payload["enabled"]
            if "max_connections" in payload:
                limit = payload["max_connections"]
                if type(limit) is not int or not 1 <= limit <= 1000:
                    raise ValueError("Max connections must be an integer from 1 to 1000")
                data["max_connections"] = limit
            if "delivery" in payload:
                if payload["delivery"] not in DELIVERY_MODES:
                    raise ValueError("Invalid field: delivery")
                data["delivery"] = payload["delivery"]
            password = payload.get("password", "")
            if password:
                data["password_hash"] = hash_password(password)
            if (data["provider_id"]
                    and (data["enabled"] or data["provider_id"] != old["provider_id"])
                    and not iptv.get_provider(data["provider_id"])):
                raise ValueError("IPTV provider not found")
            if data["enabled"] and (not data["username"] or not data["password_hash"]
                                    or not data["provider_id"]):
                raise ValueError("Username, password and IPTV provider are required to enable")
            if data["enabled"]:
                _provider(data)
            _write(data)
            from e2proxy import jellyfin_sync  # lazy: avoids an import cycle via iptv_vod

            jellyfin_sync.notify()
            return {"ok": True, "settings": _public(data)}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400
    except UnicodeError:
        return {"ok": False, "error": "Invalid Xtream settings"}, 400
    except OSError:
        log.error("Xtream settings could not be saved")
        return {"ok": False, "error": "Could not save Xtream settings"}, 500
