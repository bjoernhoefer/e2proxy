"""Xtream account settings and an explicit, lightweight connection test."""
import datetime
import json
import os
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.client import HTTPException

from e2proxy import extensions, iptv_access
from e2proxy.logs import log
from e2proxy.paths import DATA_DIR

SETTINGS_FILE = os.path.join(DATA_DIR, "iptv.json")
DEFAULT_CATALOG_LIMIT_MB = 48
MAX_CATALOG_LIMIT_MB = 256
CATALOG_KINDS = ("live", "movies", "series")
_lock = threading.Lock()


def _read():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    if not isinstance(data, dict):
        raise ValueError("Invalid IPTV settings file")
    if "providers" in data:
        providers = data["providers"]
        if not isinstance(providers, list) or not all(isinstance(p, dict) for p in providers):
            raise ValueError("Invalid IPTV provider list")
        for provider in providers:
            # Removed with the legacy Jellyfin playlist (v8.0); dropped on the next write.
            provider.pop("jellyfin_mode", None)
        return providers
    if not data:
        return []
    data.pop("jellyfin_mode", None)
    return [{"id": "legacy", "name": "IPTV 1", "stream": False, "record": False, **data}]


def drop_legacy_settings():
    """Persistently remove the legacy Jellyfin playlist mode from iptv.json (v8.0)."""
    with _lock:
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                raw = f.read()
            if "jellyfin_mode" not in raw:
                return False
            providers = _read()
        except (OSError, ValueError):
            return False
        _write(providers)
        return True


def _public(data):
    expiry = data.get("expires", "")
    warning = ""
    if expiry:
        days = (datetime.date.fromisoformat(expiry) - datetime.date.today()).days
        warning = "expired" if days < 0 else "soon" if days <= 7 else ""
    return {"url": data.get("url", ""),
            "urls": data.get("urls", [data["url"]] if data.get("url") else []),
            "jellyfin_url": data.get("jellyfin_url", ""),
            "username": data.get("username", ""),
            "expires": expiry, "has_password": bool(data.get("password")), "warning": warning}


def _public_provider(data):
    accesses = iptv_access.public(data, _public)
    active = next(access for access in accesses if access["state"] == "active")
    return {"id": data["id"], "name": data["name"],
            "stream": data.get("stream", False), "record": data.get("record", False),
            "catalog_limits_mb": catalog_limits_mb(data),
            "schema_notes": data.get("schema_notes", ""),
            "max_connections": data.get("max_connections"),
            **_public(data), "warning": active["warning"], "accesses": accesses}


def catalog_limit_mb(data):
    value = data.get("catalog_limit_mb", DEFAULT_CATALOG_LIMIT_MB)
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_CATALOG_LIMIT_MB:
        return value
    return DEFAULT_CATALOG_LIMIT_MB


def catalog_limits_mb(data):
    legacy = catalog_limit_mb(data)
    limits = data.get("catalog_limits_mb", {})
    if not isinstance(limits, dict):
        limits = {}
    return {kind: catalog_limit_mb({"catalog_limit_mb": limits.get(kind, legacy)})
            for kind in CATALOG_KINDS}


MAX_ACCOUNT_CONNECTIONS = 100


def get_provider(provider_id):
    """Return a private snapshot carrying the access valid now."""
    record = get_record(provider_id)
    return iptv_access.effective(record) if record else None


def get_record(provider_id):
    """Return the stored record with all accesses; use ``get_provider`` for operation."""
    with _lock:
        return next((dict(p) for p in _read() if p.get("id") == provider_id), None)


def get_providers():
    """Return private snapshots carrying the access valid now."""
    with _lock:
        providers = _read()
    return [iptv_access.effective(p) for p in providers]


def _validate_url(url):
    if not isinstance(url, str):
        raise ValueError("Invalid URL")
    url = url.strip().rstrip("/")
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
    return url


def direct_base_url(provider):
    """Use the optional legacy override or the provider's active server."""
    if not provider or not provider.get("username") or not provider.get("password"):
        raise ValueError("IPTV provider credentials are required")
    return _validate_url(provider.get("jellyfin_url") or provider.get("url", ""))


def _validate(data, old):
    for key in ("url", "jellyfin_url", "username", "password", "expires"):
        if key in data and not isinstance(data[key], str):
            raise ValueError("Invalid field: " + key)
    url = _validate_url(data.get("url", ""))
    old_urls = old.get("urls", [old["url"]] if old.get("url") else [])
    raw_urls = data.get("urls", list(dict.fromkeys([*old_urls, url])))
    if not isinstance(raw_urls, list) or not 1 <= len(raw_urls) <= 16:
        raise ValueError("Provide between 1 and 16 server URLs")
    urls = [_validate_url(item) for item in raw_urls]
    if len(set(urls)) != len(urls) or url not in urls:
        raise ValueError("Server URLs must be unique and include the active URL")
    jellyfin_url = data.get("jellyfin_url", old.get("jellyfin_url", "")).strip().rstrip("/")
    username = data.get("username", "").strip()
    password = data.get("password", "") or old.get("password", "")
    expires = data.get("expires", "").strip()
    if jellyfin_url:
        parsed_jellyfin = urllib.parse.urlsplit(jellyfin_url)
        try:
            jellyfin_port = parsed_jellyfin.port
        except ValueError as exc:
            raise ValueError("Invalid Jellyfin URL") from exc
        if (any(c.isspace() or ord(c) < 32 for c in jellyfin_url) or
                parsed_jellyfin.scheme not in ("http", "https") or not parsed_jellyfin.hostname
                or parsed_jellyfin.username is not None or parsed_jellyfin.password is not None
                or parsed_jellyfin.query or parsed_jellyfin.fragment or jellyfin_port == 0):
            raise ValueError(
                "Enter a Jellyfin HTTP(S) URL without credentials or query parameters")
    if not username or not password:
        raise ValueError("Username and password are required")
    if old.get("password") and not data.get("password") and (
            any(item not in old_urls for item in urls) or username != old.get("username")):
        raise ValueError("Enter the password again when adding a server or changing the username")
    if expires:
        try:
            if datetime.date.fromisoformat(expires).isoformat() != expires:
                raise ValueError
        except ValueError as exc:
            raise ValueError("Expiry must be a date in YYYY-MM-DD format") from exc
    return {"url": url, "urls": urls, "jellyfin_url": jellyfin_url,
            "username": username, "password": password, "expires": expires}


def _write(providers):
    os.makedirs(DATA_DIR, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".iptv-", dir=DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"providers": providers}, f, ensure_ascii=False)
        os.replace(path, SETTINGS_FILE)
    finally:
        if os.path.exists(path):
            os.unlink(path)


@extensions.route("GET", "/api/iptv/settings")
def get_settings(req):
    with _lock:
        providers = _read()
        return _public(providers[0] if providers else {})


@extensions.route("POST", "/api/iptv/settings")
def save_settings(req):
    try:
        with _lock:
            providers = _read()
            old = providers[0] if providers else {}
            data = {**old, **_validate(req.data, old)}
            if not old:
                data.update(id=uuid.uuid4().hex, name="IPTV 1", stream=False, record=False)
                providers.append(data)
            else:
                providers[0] = data
            _write(providers)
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
            providers = _read()
            if providers:
                providers.pop(0)
                if providers:
                    _write(providers)
                else:
                    os.unlink(SETTINGS_FILE)
        return {"ok": True}
    except OSError:
        log.error("IPTV settings could not be deleted")
        return {"ok": False, "error": "Could not delete IPTV settings"}, 500


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _connection_details(user):
    """Expose only known, bounded account metadata, never raw provider fields."""
    details = {}
    status = user.get("status")
    if isinstance(status, str) and status.lower() in ("active", "expired", "banned", "disabled"):
        details["status"] = status.lower()

    def number(key, maximum):
        value = user.get(key)
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            return None
        text = str(value)
        if not text.isascii() or not text.isdigit() or len(text) > 12:
            return None
        result = int(text)
        return result if result <= maximum else None

    expiry = number("exp_date", 253402300799)
    if expiry:
        details["expires"] = datetime.datetime.fromtimestamp(
            expiry, tz=datetime.timezone.utc).date().isoformat()
    for source, target in (("max_connections", "max_connections"),
                           ("active_cons", "active_connections")):
        value = number(source, 1_000_000)
        if value is not None:
            details[target] = value
    trial = number("is_trial", 1)
    if trial is not None:
        details["trial"] = bool(trial)
    return details


def _account_info(access):
    """Fetch ``user_info`` of one access from its active server."""
    query = urllib.parse.urlencode({"username": access["username"], "password": access["password"]})
    request = urllib.request.Request(access["url"] + "/player_api.php?" + query,
                                     headers={"User-Agent": "e2proxy"})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=8) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("Response too large")
    payload = json.loads(raw)
    user = payload.get("user_info", {}) if isinstance(payload, dict) else {}
    if not isinstance(user, dict):
        raise ValueError("Invalid user_info")
    return user


def probe_access(access):
    """(clearly rejected, reason, usable); unreachable or unclear answers are neither."""
    try:
        user = _account_info(access)
    except urllib.error.HTTPError as error:
        error.close()
        return error.code == 401, "credentials" if error.code == 401 else "", False
    except (OSError, ValueError, UnicodeError, KeyError, HTTPException):
        return False, "", False
    if "auth" not in user:
        return False, "", False
    if str(user["auth"]) != "1":
        return True, "credentials", False
    status = _connection_details(user).get("status")
    if status in ("expired", "banned", "disabled"):
        return True, status, False
    return False, "", True


@extensions.route("POST", "/api/iptv/test")
def test_connection(req):
    with _lock:
        providers = _read()
    provider_id, access_id = req.data.get("id"), req.data.get("access")
    if provider_id is None:
        record = providers[0] if providers else {}
    else:
        record = next((p for p in providers if p.get("id") == provider_id), {})
    data = record
    if record:
        data = (iptv_access.effective(record) if access_id is None
                else iptv_access.find(record, access_id) or {})
    if not all(data.get(k) for k in ("url", "username", "password")):
        return {"ok": False, "error": "Save IPTV settings first"}, 400
    try:
        user = _account_info(data)
        if str(user.get("auth", "")) != "1":
            return {"ok": False, "error": "Provider rejected the credentials"}, 401
        details = _connection_details(user)
    except (OSError, ValueError, UnicodeError, HTTPException):
        log.warning("IPTV connection test failed")
        return {"ok": False, "error": "Provider unreachable or invalid response"}, 502
    if access_id is not None and details.get("status", "active") == "active":
        accesses = iptv_access.chain(record)
        if accesses[iptv_access.position(record)[0]]["id"] == access_id:
            iptv_access.clear_early(record.get("id", ""))  # the scheduled access works again
    return {"ok": True, "details": details}


@extensions.route("GET", "/api/iptv/providers")
def list_providers(req):
    with _lock:
        return {"providers": [_public_provider(p) for p in _read()]}


@extensions.route("POST", "/api/iptv/providers")
def save_provider(req):
    try:
        with _lock:
            providers = _read()
            provider_id = req.data.get("id")
            if provider_id is not None and not isinstance(provider_id, str):
                raise ValueError("Invalid provider id")
            old = next((p for p in providers if p.get("id") == provider_id), None)
            if provider_id and old is None:
                return {"ok": False, "error": "Provider not found"}, 404
            old = old or {}
            name = req.data.get("name", "")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
                raise ValueError("Provider name is required (maximum 100 characters)")
            roles = {}
            for role in ("stream", "record"):
                value = req.data.get(role, False)
                if not isinstance(value, bool):
                    raise ValueError("Invalid role: " + role)
                roles[role] = value
            if "catalog_limits_mb" in req.data:
                limits = req.data["catalog_limits_mb"]
            elif "catalog_limit_mb" in req.data:
                limits = {kind: req.data["catalog_limit_mb"] for kind in CATALOG_KINDS}
            else:
                limits = catalog_limits_mb(old)
            if not isinstance(limits, dict) or set(limits) != set(CATALOG_KINDS):
                raise ValueError("Catalogue size limits must specify live, movies and series")
            if any(isinstance(v, bool) or not isinstance(v, int) or
                   not 1 <= v <= MAX_CATALOG_LIMIT_MB for v in limits.values()):
                raise ValueError(f"Catalogue size limits must be between 1 and {MAX_CATALOG_LIMIT_MB} MiB")
            max_connections = _connection_limit(
                req.data.get("max_connections", old.get("max_connections")))
            data = {**_validate(req.data, old), "id": provider_id or uuid.uuid4().hex,
                    "name": name.strip(), "catalog_limits_mb": limits,
                    "schema_notes": old.get("schema_notes", ""), **roles}
            if max_connections is not None:
                data["max_connections"] = max_connections
            if old.get("accesses"):
                data["accesses"] = old["accesses"]
            updated = [p for p in providers if p.get("id") != provider_id]
            for other in updated:
                for role, enabled in roles.items():
                    if enabled:
                        other[role] = False
            if old:
                index = next(i for i, p in enumerate(providers) if p["id"] == provider_id)
                updated.insert(index, data)
            else:
                updated.append(data)
            _write(updated)
            return {"ok": True, "provider": _public_provider(data)}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400
    except OSError:
        log.error("IPTV provider settings could not be saved")
        return {"ok": False, "error": "Could not save IPTV settings"}, 500


def _connection_limit(value):
    if value in (None, "", 0):
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_ACCOUNT_CONNECTIONS:
        raise ValueError(f"Connection limit must be empty or between 1 and {MAX_ACCOUNT_CONNECTIONS}")
    return value


@extensions.route("POST", "/api/iptv/providers/access")
def save_access(req):
    """Add or edit one planned access of an existing provider."""
    provider_id, access_id = req.data.get("provider"), req.data.get("id")
    try:
        with _lock:
            providers = _read()
            index = next((i for i, p in enumerate(providers) if p.get("id") == provider_id), None)
            if index is None:
                return {"ok": False, "error": "Provider not found"}, 404
            record = providers[index]
            old = {}
            if access_id is not None:
                old = iptv_access.find(record, access_id) if isinstance(access_id, str) else None
                if not old or access_id == iptv_access.BASE_ID:
                    return {"ok": False, "error": "Access not found"}, 404
            start = req.data.get("from")
            if start == "now":  # this node's date decides, not the browser's
                start = datetime.date.today().isoformat()
            if not iptv_access.is_date(start):
                raise ValueError("Start must be a date in YYYY-MM-DD format")
            access = {**_validate(req.data, old), "id": access_id or uuid.uuid4().hex, "from": start}
            limit = _connection_limit(req.data.get("max_connections", old.get("max_connections")))
            if limit is not None:
                access["max_connections"] = limit
            if old.get("was"):
                access["was"] = old["was"]
            if access["expires"] and access["expires"] < access["from"]:
                raise ValueError("The access expires before it starts")
            providers[index] = iptv_access.with_access(record, access)
            _write(providers)
            return {"ok": True, "id": access["id"], "provider": _public_provider(providers[index])}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400
    except OSError:
        log.error("IPTV access could not be saved")
        return {"ok": False, "error": "Could not save IPTV settings"}, 500


@extensions.route("DELETE", "/api/iptv/providers/access")
def delete_access(req):
    """Remove one access; removing the oldest promotes the next one."""
    provider_id, access_id = req.data.get("provider"), req.data.get("id")
    try:
        with _lock:
            providers = _read()
            index = next((i for i, p in enumerate(providers) if p.get("id") == provider_id), None)
            if index is None:
                return {"ok": False, "error": "Provider not found"}, 404
            providers[index] = iptv_access.without(providers[index], access_id)
            _write(providers)
            return {"ok": True, "provider": _public_provider(providers[index])}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400
    except OSError:
        log.error("IPTV access could not be removed")
        return {"ok": False, "error": "Could not save IPTV settings"}, 500


@extensions.route("POST", "/api/iptv/providers/schema")
def save_provider_schema(req):
    provider_id, notes = req.data.get("id"), req.data.get("schema_notes")
    if not isinstance(provider_id, str) or not provider_id:
        return {"ok": False, "error": "Provider id is required"}, 400
    if not isinstance(notes, str) or len(notes) > 8192:
        return {"ok": False, "error": "Schema notes must contain at most 8192 characters"}, 400
    try:
        with _lock:
            providers = _read()
            provider = next((p for p in providers if p.get("id") == provider_id), None)
            if provider is None:
                return {"ok": False, "error": "Provider not found"}, 404
            provider["schema_notes"] = notes
            _write(providers)
        return {"ok": True}
    except OSError:
        log.error("IPTV provider schema could not be saved")
        return {"ok": False, "error": "Could not save IPTV provider schema"}, 500


@extensions.route("DELETE", "/api/iptv/providers")
def delete_provider(req):
    provider_id = req.data.get("id")
    if not isinstance(provider_id, str) or not provider_id:
        return {"ok": False, "error": "Provider id is required"}, 400
    try:
        with _lock:
            providers = _read()
            updated = [p for p in providers if p.get("id") != provider_id]
            if len(updated) == len(providers):
                return {"ok": False, "error": "Provider not found"}, 404
            _write(updated)
        iptv_access.clear_early(provider_id)
        return {"ok": True}
    except OSError:
        log.error("IPTV provider settings could not be deleted")
        return {"ok": False, "error": "Could not delete IPTV settings"}, 500
