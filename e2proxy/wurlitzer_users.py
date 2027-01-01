"""Wurlitzer users: local registry, per-user selection store and the login cookie.

A login is a name only. It separates lists for convenience; it is not
authentication and no security boundary. Without any user the Wurlitzer
keeps working on the shared selection as before.

Users and their lists are synchronized between nodes (see ``sync_domains``); the cookie
secret, the library root folder and the setup progress stay local. Lists live in
``wurlitzer_users.json`` and ``wurlitzer_users/<id>.sqlite3``.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
from contextlib import contextmanager

from e2proxy import iptv, iptv_vod, xtream_config
from e2proxy.logs import log

COOKIE = "wz_session"
SESSION_SECONDS = 7 * 24 * 3600
MAX_USERS = 20
_NAME = re.compile(r"[^\W_](?:[\w .-]{0,38}[\w.-])?\Z")
_ID = re.compile(r"[0-9a-f]{12}\Z")
_lock = threading.RLock()
_FIELDS = {"id": "", "name": "", "active": True, "provider_id": "", "epoch": 0,
           "movies_library": "", "series_library": "", "jellyfin_user_id": "", "jellyfin_user": "",
           "gateway_username": "", "gateway_password_hash": "", "library_path": "",
           "provisioned": False, "provision": "", "provision_message": ""}
# Synced between nodes; the setup progress/message stays with the node that ran it.
SHARED_FIELDS = tuple(key for key in _FIELDS if key not in ("id", "provision", "provision_message"))


class UserError(ValueError):
    """Rejected change with a message that is safe to show."""


def _path():
    return os.path.join(iptv.DATA_DIR, "wurlitzer_users.json")


def _empty():
    return {"version": 1, "secret": "", "library_root": "", "users": []}


def _read():
    try:
        with open(_path(), encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return _empty()
    if (not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("users"), list) or
            not all(isinstance(user, dict) and isinstance(user.get("id"), str) and _ID.match(user["id"])
                    and isinstance(user.get("name"), str) for user in data["users"])):
        raise ValueError("Invalid Wurlitzer user registry")
    result = {**_empty(), **data}
    result["users"] = [{**_FIELDS, **user} for user in data["users"]]
    return result


def _write(data):
    os.makedirs(iptv.DATA_DIR, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".wurlitzer-users-", dir=iptv.DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            os.fchmod(file.fileno(), 0o600)
            json.dump(data, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, _path())
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load():
    with _lock:
        return _read()


def users():
    """All users; an unreadable registry raises, so login is never silently skipped."""
    return load()["users"]


def get(user_id):
    return next((user for user in users() if user["id"] == user_id), None)


def find_login(name):
    wanted = " ".join(str(name).split()).casefold()
    return next((user for user in users() if user["active"] and user["name"].casefold() == wanted), None)


def default_library_names(name):
    suffix = "' " if name.casefold().endswith(("s", "ß", "x", "z")) else "s "
    return f"{name}{suffix}Filme", f"{name}{suffix}Serien"


def _library_name(value):
    if not isinstance(value, str):
        raise UserError("Invalid library name")
    value = " ".join(value.split())
    if not value or len(value) > 80 or any(ord(char) < 32 or char in '/\\<>:"|?*' for char in value):
        raise UserError("Invalid library name")
    return value


def _check_library_names(data, user):
    own = (user["movies_library"].casefold(), user["series_library"].casefold())
    taken = {other[key].casefold() for other in data["users"] if other["id"] != user["id"]
             for key in ("movies_library", "series_library")}
    if own[0] == own[1] or set(own) & taken:
        raise UserError("Library names must be unique")


def _provider_value(value):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or not iptv.get_provider(value):
        raise UserError("Provider not found")
    return value


def create(name, provider_id="", movies_library="", series_library=""):
    if not isinstance(name, str):
        raise UserError("Invalid user name")
    name = " ".join(name.split())
    if not _NAME.match(name):
        raise UserError("Invalid user name (1–40 letters, digits, space, . _ -)")
    default_movies, default_series = default_library_names(name)
    with _lock:
        data = _read()
        if len(data["users"]) >= MAX_USERS:
            raise UserError(f"At most {MAX_USERS} users")
        if any(user["name"].casefold() == name.casefold() for user in data["users"]):
            raise UserError("User name already exists")
        # Id from the name, so creating the same user on two nodes merges into one;
        # the epoch keeps cookies of a removed namesake invalid.
        user_id = hashlib.sha256(f"wurlitzer-user\0{name.casefold()}".encode()).hexdigest()[:12]
        user = {**_FIELDS, "id": user_id, "name": name, "epoch": int(time.time()),
                "provider_id": _provider_value(provider_id),
                "movies_library": _library_name(movies_library or default_movies),
                "series_library": _library_name(series_library or default_series)}
        _check_library_names(data, user)
        with iptv_vod.use_store(store_name(user["id"])):
            iptv_vod.get_vod_folders()  # create the user's empty selection database
        data["users"].append(user)
        data["secret"] = data["secret"] or secrets.token_hex(32)
        _write(data)
    log.info("Wurlitzer: user added")
    return user


def update(user_id, changes):
    """Admin edit of name-independent settings; unknown keys are rejected."""
    allowed = {"active", "provider_id", "movies_library", "series_library"}
    if not isinstance(changes, dict) or set(changes) - allowed:
        raise UserError("Invalid user change")
    with _lock:
        data = _read()
        user = next((item for item in data["users"] if item["id"] == user_id), None)
        if not user:
            raise UserError("User not found")
        if "active" in changes:
            if type(changes["active"]) is not bool:
                raise UserError("Invalid activation")
            if user["active"] and not changes["active"]:
                user["epoch"] += 1  # reactivation must not revive old cookies
            user["active"] = changes["active"]
        if "provider_id" in changes:
            user["provider_id"] = _provider_value(changes["provider_id"])
        for key in ("movies_library", "series_library"):
            if key in changes:
                user[key] = _library_name(changes[key])
        _check_library_names(data, user)
        _write(data)
    return user


def set_fields(user_id, **fields):
    """Internal bookkeeping of the Jellyfin provisioning."""
    with _lock:
        data = _read()
        user = next((item for item in data["users"] if item["id"] == user_id), None)
        if not user:
            raise UserError("User not found")
        if set(fields) - set(_FIELDS) - {"id"}:
            raise UserError("Invalid user field")
        user.update(fields)
        _write(data)
    return user


def set_library_root(value):
    if not isinstance(value, str) or len(value) > 300 or (value and (
            not value.startswith("/") or "\\" in value or ".." in value.split("/")
            or any(ord(char) < 32 for char in value))):
        raise UserError("Invalid library folder")
    with _lock:
        data = _read()
        data["library_root"] = value.rstrip("/")
        _write(data)


def delete(user_id):
    """Remove the login and the personal lists; Jellyfin accounts and libraries stay."""
    with _lock:
        data = _read()
        user = next((item for item in data["users"] if item["id"] == user_id), None)
        if not user:
            raise UserError("User not found")
        data["users"] = [item for item in data["users"] if item["id"] != user_id]
        _write(data)
        _remove_store(user_id)
    log.info("Wurlitzer: user removed")
    return user


def shared(user):
    return {key: user[key] for key in SHARED_FIELDS}


def _valid_shared(value):
    if not isinstance(value, dict) or set(value) != set(SHARED_FIELDS):
        return False
    strings = ("name", "provider_id", "movies_library", "series_library", "jellyfin_user_id",
               "jellyfin_user", "gateway_username", "gateway_password_hash", "library_path")
    if not all(isinstance(value[key], str) and len(value[key]) <= 500 for key in strings):
        return False
    try:
        libraries = (_library_name(value["movies_library"]), _library_name(value["series_library"]))
    except UserError:
        return False
    return (bool(_NAME.match(value["name"])) and libraries == (value["movies_library"], value["series_library"])
            and type(value["active"]) is bool and type(value["provisioned"]) is bool
            and type(value["epoch"]) is int and value["epoch"] >= 0
            and (not value["library_path"] or value["library_path"].startswith("/")
                 and ".." not in value["library_path"].split("/")))


def apply_shared(changes):
    """Write users changed on another node (``None``: removed there); returns failed ids."""
    failed, removed = [], []
    with _lock:
        data = _read()
        users_by_id = {user["id"]: user for user in data["users"]}
        for user_id, value in changes.items():
            if not _ID.match(user_id):
                failed.append(user_id)
            elif value is None:
                if users_by_id.pop(user_id, None):
                    removed.append(user_id)
            elif not _valid_shared(value):
                failed.append(user_id)
            else:
                user = {**_FIELDS, **users_by_id.get(user_id, {}), **value, "id": user_id}
                if user["provision"] == "error" and user["provisioned"] or \
                        user["provision"] == "ok" and not user["provisioned"]:
                    user["provision"] = user["provision_message"] = ""
                with iptv_vod.use_store(store_name(user_id)):
                    iptv_vod.get_vod_folders()
                users_by_id[user_id] = user
        data["users"] = list(users_by_id.values())
        data["secret"] = data["secret"] or secrets.token_hex(32)
        _write(data)
        for user_id in removed:
            _remove_store(user_id)
    return failed


def _remove_store(user_id):
    try:
        os.unlink(os.path.join(iptv.DATA_DIR, store_name(user_id)))
    except FileNotFoundError:
        pass


def store_name(user_id):
    return os.path.join("wurlitzer_users", user_id + ".sqlite3")


@contextmanager
def use(user):
    """Run the block on the user's own selection (``None``: the shared selection)."""
    with iptv_vod.use_store(store_name(user["id"]) if user else None):
        yield


def provider_for(user, allowed=None):
    """Assigned provider, else the default: gateway provider, else the first one."""
    ids = [provider["id"] for provider in iptv.get_providers()]
    if user.get("provider_id") in ids:
        return user["provider_id"]
    if allowed is not None:
        ids = [ident for ident in ids if ident in allowed]
    default = xtream_config.get_settings().get("provider_id")
    return default if default in ids else (ids[0] if ids else "")


def gateway_user(username, password):
    """The user whose private gateway account matches, or None."""
    try:
        match = next((user for user in users() if user["gateway_username"]
                      and hmac.compare_digest(user["gateway_username"].encode(), username.encode())), None)
    except (OSError, ValueError, UnicodeError):
        log.error("Wurlitzer users could not be read")
        return None
    if not match or not xtream_config.get_settings()["enabled"]:
        return None
    return match if xtream_config.password_matches(password, match["gateway_password_hash"]) else None


def _sign(secret, value):
    return hmac.new(bytes.fromhex(secret), value.encode(), hashlib.sha256).hexdigest()


def session_token(user, now=None):
    expiry = int(now if now is not None else time.time()) + SESSION_SECONDS
    value = f"{user['id']}.{user['epoch']}.{expiry}"
    return f"{value}.{_sign(load()['secret'], value)}"


def session_user(token, now=None):
    """The active user of a signed, unexpired cookie, else None."""
    parts = (token or "").split(".")
    if len(parts) != 4 or not all(parts) or len(token) > 200:
        return None
    data = load()
    if not data["secret"] or not hmac.compare_digest(_sign(data["secret"], ".".join(parts[:3])), parts[3]):
        return None
    if not parts[2].isdecimal() or int(parts[2]) <= (now if now is not None else time.time()):
        return None
    return next((user for user in data["users"]
                 if user["id"] == parts[0] and user["active"] and str(user["epoch"]) == parts[1]), None)


def cookie_header(token=None):
    """``Set-Cookie`` value; without a token it removes the cookie."""
    age = SESSION_SECONDS if token else 0
    return f"{COOKIE}={token or ''}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict"
