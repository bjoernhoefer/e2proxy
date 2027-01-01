"""Admin side of the Wurlitzer users: registry changes and the Jellyfin provisioning.

Every Jellyfin write happens only on an explicit administrator action in the settings and is
idempotent, so a partly failed run can simply be started again:

- the Xtream Library plugin gets one extra "provider" per user (own gateway account, own
  library folder) appended at the end, so existing entries and live channel numbers stay;
- one movie and one series library are created for exactly those folders;
- a new Jellyfin user only sees those two libraries; other users change only through the
  separate "restrict" action, which removes the personal libraries of others and nothing
  else. Administrators are never touched and always see everything.

Passwords are generated here, used once and never stored or logged (the gateway keeps a hash).
"""
import json
import posixpath
import re
import secrets
import threading
import urllib.error
import urllib.parse

from e2proxy import extensions, iptv, jellyfin_sync, node, wurlitzer_users, xtream_config
from e2proxy.logs import log

PLUGIN_CONFIG_PATH = "/Plugins/63ba5fcd-c8ce-421a-83e8-ba0b11030d53/Configuration"
TIMEOUT_SECONDS = 30
KINDS = (("movies_library", "movies", "Movies"), ("series_library", "tvshows", "Series"))
_lock = threading.Lock()  # one Jellyfin writer at a time (the plugin config is replaced as a whole)
_running = set()


class ProvisionError(ValueError):
    """A precondition or step failed; the message is safe to show."""


def _settings():
    settings = jellyfin_sync._read()
    if not settings["enabled"] or not settings["url"] or not settings["api_key"]:
        raise ProvisionError("Enable the Jellyfin sync (Settings → IPTV) first")
    return settings


def _request(settings, method, path, body=None):
    try:
        _status, raw = jellyfin_sync._call(settings, method, path, limit=8 << 20, body=body,
                                           timeout=TIMEOUT_SECONDS)
        return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as exc:
        raise ProvisionError(f"Jellyfin {method} {path.split('?')[0]}: HTTP {exc.code}") from None
    except (OSError, ValueError) as exc:
        raise ProvisionError(f"Jellyfin not reachable ({type(exc).__name__})") from None


def _guid(value):
    return str(value or "").replace("-", "").lower()


def _slug(user):
    text = user["name"].casefold().translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:24] or "user"
    return f"{text}-{user['id'][:6]}"


def _overlaps(first, second):
    first, second = posixpath.normpath(first), posixpath.normpath(second)
    return first == second or first.startswith(second.rstrip("/") + "/") or second.startswith(
        first.rstrip("/") + "/")


def _folders(settings):
    result = _request(settings, "GET", "/Library/VirtualFolders")
    if not isinstance(result, list):
        raise ProvisionError("Unexpected Jellyfin library list")
    return [folder for folder in result if isinstance(folder, dict)]


def _live_tv_impact(settings, config, providers, username):
    """What adding the user's plugin provider does to live TV: "", "ungrouped" or "blocked".

    The plugin only groups live channels (and tags them) while exactly one provider is enabled.
    """
    enabled = [p for p in providers
               if p.get("IsEnabled", True) and p.get("BaseUrl") and p.get("Username")]
    if config.get("EnableLiveTv") is not True or len(enabled) != 1 or enabled[0]["Username"] == username:
        return ""
    if config.get("LiveTvCategoryAsTag") and any(
            (account.get("Policy") or {}).get("AllowedTags") for account in jellyfin_users(settings)):
        return "blocked"
    return "ungrouped"


LIVE_TV_BLOCKED = ("Not possible: Jellyfin users restricted by live TV channel tags would lose all "
                   "channels (the plugin only tags channels with a single provider)")


def live_tv_impact(user_id):
    settings = _settings()
    user = wurlitzer_users.get(user_id)
    config = _request(settings, "GET", PLUGIN_CONFIG_PATH)
    providers = config.get("Providers") if isinstance(config, dict) else None
    if not user or not isinstance(providers, list):
        raise ProvisionError("Xtream Library plugin 2.x with a provider list is required")
    return _live_tv_impact(settings, config, providers, user["gateway_username"] or "wz-" + _slug(user))


def _plugin_entry(settings, user):
    """Create or refresh the user's plugin provider; returns the library folder."""
    config = _request(settings, "GET", PLUGIN_CONFIG_PATH)
    providers = config.get("Providers") if isinstance(config, dict) else None
    if not isinstance(providers, list):
        raise ProvisionError("Xtream Library plugin 2.x with a provider list is required")
    shared = xtream_config.get_settings()
    if not shared["enabled"]:
        raise ProvisionError("Enable the Xtream gateway first")
    template = next((p for p in providers if p.get("Username") == shared["username"]), None)
    if not template:
        raise ProvisionError("No plugin provider uses the gateway account – configure it in Jellyfin first")
    username = user["gateway_username"] or "wz-" + _slug(user)
    if _live_tv_impact(settings, config, providers, username) == "blocked":
        raise ProvisionError(LIVE_TV_BLOCKED)
    root = wurlitzer_users.load()["library_root"] or posixpath.join(
        posixpath.dirname(str(template.get("LibraryPath") or "/config/xtream-library").rstrip("/")),
        "e2proxy-users")
    library_path = user["library_path"] or posixpath.join(root, _slug(user))
    if not library_path.startswith("/"):
        raise ProvisionError("The library folder must be an absolute path")
    own = [posixpath.join(library_path, sub) for _key, _type, sub in KINDS]
    foreign = [str(p.get("LibraryPath") or "") for p in providers if p.get("Username") != username]
    foreign += [location for folder in _folders(settings) for location in folder.get("Locations") or []
                if location not in own]
    if any(path and _overlaps(library_path, path) for path in foreign):
        raise ProvisionError(f"{library_path} overlaps an existing library – choose another folder")
    existing = next((p for p in providers if p.get("Username") == username), None)
    password = str(existing.get("Password") or "") if existing else ""
    if not xtream_config.password_matches(password, user["gateway_password_hash"]):
        password = secrets.token_urlsafe(24)
    # Stored first: the plugin may call the gateway as soon as the configuration is saved.
    wurlitzer_users.set_fields(user["id"], gateway_username=username, library_path=library_path,
                               gateway_password_hash=xtream_config.hash_password(password))
    entry = dict(template)
    entry.update({
        "Name": f"e2proxy {user['name']}", "Username": username, "Password": password,
        "LibraryPath": library_path, "IsEnabled": True, "SyncMovies": True, "SyncSeries": True,
        "MovieFolderMode": "Single", "SeriesFolderMode": "Single",
        "MovieFolderMappings": "", "SeriesFolderMappings": "",
        "MovieCategoriesMode": "Include", "SeriesCategoriesMode": "Include",
        "SelectedVodCategoryIds": [], "SelectedSeriesCategoryIds": [],
        "ExcludedVodStreamIds": [], "ExcludedSeriesIds": [],
        # the folder belongs to this user alone, so removing all of a small list is intended
        "CleanupOrphans": True, "OrphanSafetyThreshold": 1.0, "EnableDispatcharrMode": False,
        # an emptied list is kept in the plugin's snapshot, so an incremental run would never
        # rewrite a re-added title after its files were cleaned up
        "EnableIncrementalSync": False,
    })
    if existing:
        providers[providers.index(existing)] = {**existing, **entry}
    else:
        providers.append(entry)
    _request(settings, "POST", PLUGIN_CONFIG_PATH, body=config)
    return library_path


def _sync_and_wait(settings):
    import time

    try:  # a running sync would not include the new provider
        idle = jellyfin_sync.wait_idle(settings)
    except (OSError, ValueError) as exc:
        raise ProvisionError(f"Sync task not observable ({type(exc).__name__})") from None
    if not idle:
        raise ProvisionError("Sync task still running – try again later")
    started = time.time()
    ok, message, task_id = jellyfin_sync._start(settings)
    if not ok:
        raise ProvisionError(f"Sync task could not be started: {message}")
    try:
        status = jellyfin_sync._wait_for_task(settings, task_id, started)
    except (OSError, ValueError) as exc:
        raise ProvisionError(f"Sync task not observable ({type(exc).__name__})") from None
    if status != "Completed":
        raise ProvisionError(f"Sync task {status}")


def _own_libraries(settings, user):
    """{key: ItemId} of the libraries that contain exactly the user's folders."""
    folders = _folders(settings)
    result = {}
    for key, _type, sub in KINDS:
        path = posixpath.join(user["library_path"], sub)
        match = next((f for f in folders if f.get("Locations") == [path]), None)
        if match:
            result[key] = match
    return result


def _ensure_libraries(settings, user):
    found = _own_libraries(settings, user)
    names = {str(folder.get("Name", "")).casefold() for folder in _folders(settings)}
    for key, collection, sub in KINDS:
        name = user[key]
        match = found.get(key)
        if match and match.get("Name") == name:
            continue
        if name.casefold() in names and not (match and match["Name"].casefold() == name.casefold()):
            raise ProvisionError(f"A different Jellyfin library is already called '{name}'")
        if match:  # display name changed
            query = urllib.parse.urlencode({"name": match["Name"], "newName": name,
                                            "refreshLibrary": "false"})
            _request(settings, "POST", "/Library/VirtualFolders/Name?" + query)
        else:
            query = urllib.parse.urlencode({"name": name, "collectionType": collection,
                                            "paths": posixpath.join(user["library_path"], sub),
                                            "refreshLibrary": "false"})
            _request(settings, "POST", "/Library/VirtualFolders?" + query, body={"LibraryOptions": {}})
    found = _own_libraries(settings, user)
    if len(found) != len(KINDS):
        raise ProvisionError("Jellyfin did not create both libraries")
    return found


def provision(user_id):
    """Plugin provider → folders (one sync) → libraries → scan. Raises ProvisionError."""
    with _lock:
        user = wurlitzer_users.get(user_id)
        if not user:
            raise ProvisionError("User not found")
        settings = _settings()
        _plugin_entry(settings, user)
        user = wurlitzer_users.get(user_id)
        if len(_own_libraries(settings, user)) != len(KINDS):
            _sync_and_wait(settings)  # lets the plugin create the folders
        _ensure_libraries(settings, user)
        ok, message = jellyfin_sync._start_and_follow(settings)
        if not ok:
            raise ProvisionError(f"Sync task could not be started: {message}")
        _request(settings, "POST", "/Library/Refresh")


def _provision_worker(user_id):
    status, message = "error", ""
    try:
        provision(user_id)
        status = "ok"
    except (ProvisionError, wurlitzer_users.UserError) as exc:
        message = str(exc)
    except Exception as exc:  # background thread: report, never crash
        message = type(exc).__name__
    try:
        wurlitzer_users.set_fields(user_id, provision=status, provision_message=message,
                                   provisioned=status == "ok")
    except (OSError, ValueError):
        log.error("Wurlitzer provisioning result could not be saved")
    finally:
        _running.discard(user_id)
    log.log(20 if status == "ok" else 30, f"Wurlitzer Jellyfin setup: {status} {message}".strip(),
            extra={"component": "jellyfin"})


def start_provision(user_id):
    if not wurlitzer_users.get(user_id):
        raise ProvisionError("User not found")
    _settings()
    if user_id in _running:
        return
    _running.add(user_id)
    wurlitzer_users.set_fields(user_id, provision="running", provision_message="")
    threading.Thread(target=_provision_worker, args=(user_id,), name="wurlitzer-provision",
                     daemon=True).start()


def jellyfin_users(settings):
    result = _request(settings, "GET", "/Users")
    if not isinstance(result, list):
        raise ProvisionError("Unexpected Jellyfin user list")
    return [u for u in result if isinstance(u, dict) and u.get("Id") and u.get("Name")]


def _is_admin(account):
    return bool((account.get("Policy") or {}).get("IsAdministrator"))


def _visible(account, everything):
    policy = account.get("Policy") or {}
    if policy.get("EnableAllFolders") or _is_admin(account):
        return set(everything)
    return {_guid(item) for item in policy.get("EnabledFolders") or []}


def _set_folders(settings, account, folder_ids):
    policy = dict(account.get("Policy") or {})
    if not policy:
        raise ProvisionError("Jellyfin returned no user policy")
    policy.update({"EnableAllFolders": False, "EnabledFolders": folder_ids})
    _request(settings, "POST", f"/Users/{urllib.parse.quote(account['Id'])}/Policy", body=policy)


def assign_account(user_id, mode, account_id=""):
    """Map an existing Jellyfin user or create one; returns (name, one-time password or '')."""
    with _lock:
        user = wurlitzer_users.get(user_id)
        if not user:
            raise ProvisionError("User not found")
        settings = _settings()
        accounts = jellyfin_users(settings)
        if mode == "existing":
            account = next((a for a in accounts if _guid(a["Id"]) == _guid(account_id)), None)
            if not account:
                raise ProvisionError("Jellyfin user not found")
            wurlitzer_users.set_fields(user_id, jellyfin_user_id=account["Id"], jellyfin_user=account["Name"])
            return account["Name"], ""
        if mode != "new":
            raise ProvisionError("Invalid account mode")
        libraries = _own_libraries(settings, user) if user["library_path"] else {}
        if len(libraries) != len(KINDS):
            raise ProvisionError("Create the libraries first")
        if any(a["Name"].casefold() == user["name"].casefold() for a in accounts):
            raise ProvisionError("A Jellyfin user with this name exists – select it instead")
        password = secrets.token_urlsafe(9)
        account = _request(settings, "POST", "/Users/New", body={"Name": user["name"], "Password": password})
        if not isinstance(account, dict) or not account.get("Id"):
            raise ProvisionError("Jellyfin did not create the user")
        wurlitzer_users.set_fields(user_id, jellyfin_user_id=account["Id"], jellyfin_user=account["Name"])
        try:
            if not account.get("Policy"):
                account = _request(settings, "GET", "/Users/" + urllib.parse.quote(account["Id"]))
            _set_folders(settings, account, [folder["ItemId"] for folder in libraries.values()])
        except ProvisionError as exc:
            # the account exists and the password is only shown now, so report instead of failing
            return account["Name"], password + f"\n⚠️ {exc} – restrict the user's libraries manually"
        return account["Name"], password


def restrict(apply=False):
    """Who sees the personal libraries, and (``apply``) remove them from everybody but the owner.

    Other libraries keep their visibility. Administrators are only reported.
    """
    with _lock:
        settings = _settings()
        folders = _folders(settings)
        users = wurlitzer_users.users()
        own, personal = {}, {}
        for user in users:
            if not user["library_path"]:
                continue
            for folder in _own_libraries(settings, user).values():
                personal[_guid(folder["ItemId"])] = (folder["Name"], user["name"])
                if user["jellyfin_user_id"]:
                    own.setdefault(_guid(user["jellyfin_user_id"]), []).append(folder["ItemId"])
        ids = {_guid(folder["ItemId"]): folder["ItemId"] for folder in folders if folder.get("ItemId")}
        names = {_guid(folder["ItemId"]): folder.get("Name") for folder in folders if folder.get("ItemId")}
        changes, admins, visibility = [], [], {name: [] for name, _owner in personal.values()}
        for account in jellyfin_users(settings):
            before = _visible(account, ids)
            mine = {_guid(item) for item in own.get(_guid(account["Id"]), [])}
            if _is_admin(account):
                admins.append(account["Name"])
                after = before
            else:
                after = (before - set(personal)) | mine
            for ident, (name, _owner) in personal.items():
                if ident in (after if apply else before):
                    visibility[name].append(account["Name"])
            if after != before:
                changes.append({"user": account["Name"],
                                "added": sorted(str(names.get(i)) for i in after - before),
                                "removed": sorted(str(names.get(i)) for i in before - after)})
                if apply:
                    _set_folders(settings, account, sorted(ids[i] for i in after if i in ids))
        return {"changes": changes, "admins": admins, "visibility": visibility, "applied": apply}


def _disable_plugin_entry(username):
    if not username:
        return ""
    try:
        with _lock:
            settings = _settings()
            config = _request(settings, "GET", PLUGIN_CONFIG_PATH)
            for entry in (config or {}).get("Providers") or []:
                if entry.get("Username") == username:
                    entry.update({"IsEnabled": False, "Password": ""})
                    _request(settings, "POST", PLUGIN_CONFIG_PATH, body=config)
        return ""
    except ProvisionError as exc:
        return f"Plugin provider '{username}' not disabled: {exc}"


def overview():
    data = wurlitzer_users.load()
    providers = [{"id": p["id"], "name": p["name"]} for p in iptv.get_providers()]
    result = []
    for user in data["users"]:
        state, message = user["provision"], user["provision_message"]
        state = state or ("ok" if user["provisioned"] else "")  # set up on another node
        if state == "running" and user["id"] not in _running:
            state, message = "error", "Interrupted by a restart"
        result.append({key: user[key] for key in
                       ("id", "name", "active", "provider_id", "movies_library", "series_library",
                        "jellyfin_user", "library_path")}
                      | {"effective_provider": wurlitzer_users.provider_for(user),
                         "provision": state, "provision_message": message})
    try:
        settings = jellyfin_sync._read()
        configured = bool(settings["enabled"] and settings["url"] and settings["api_key"])
    except (OSError, ValueError):
        configured = False
    return {"ok": True, "users": result, "providers": providers, "library_root": data["library_root"],
            "jellyfin": configured, "gateway": xtream_config.get_settings()["enabled"],
            "default_provider": wurlitzer_users.provider_for({})}


def _action(data):
    action, user_id = data.get("action"), data.get("id", "")
    if action == "create":
        user = wurlitzer_users.create(data.get("name"), data.get("provider_id", ""),
                                      data.get("movies_library", ""), data.get("series_library", ""))
        return {"id": user["id"]}
    if action == "library_root":
        wurlitzer_users.set_library_root(data.get("value", ""))
        return {}
    if action == "restrict":
        return restrict(apply=data.get("apply") is True)
    if not isinstance(user_id, str) or not wurlitzer_users.get(user_id):
        raise ProvisionError("User not found")
    if action == "update":
        wurlitzer_users.update(user_id, data.get("changes"))
        jellyfin_sync.notify()
        return {}
    if action == "delete":
        user = wurlitzer_users.delete(user_id)
        warning = _disable_plugin_entry(user["gateway_username"])
        return {"warning": warning} if warning else {}
    if action == "provision":
        impact = live_tv_impact(user_id)
        if impact == "blocked":
            raise ProvisionError(LIVE_TV_BLOCKED)
        if impact and data.get("accept_ungrouped_livetv") is not True:
            return {"confirm": "livetv"}
        start_provision(user_id)
        return {}
    if action == "jellyfin_user":
        name, password = assign_account(user_id, data.get("mode"), data.get("jellyfin_user_id", ""))
        return {"jellyfin_user": name, **({"password": password} if password else {})}
    raise ProvisionError("Unknown action")


def _guard(req):
    from e2proxy.xtream_gateway import _direct_private_client

    if not node.has_iptv():
        return {"ok": False, "error": "IPTV is not enabled on this node"}, 404
    if not _direct_private_client(req.client_ip, req.headers):
        return {"ok": False, "error": "Private client required"}, 403
    return None


@extensions.route("GET", "/api/wurlitzer/users")
def users_api(req):
    rejected = _guard(req)
    if rejected:
        return rejected
    try:
        if req.arg("jellyfin") == "1":
            return {"ok": True, "jellyfin_users": [
                {"id": a["Id"], "name": a["Name"], "admin": _is_admin(a)} for a in jellyfin_users(_settings())]}
        return overview()
    except ProvisionError as exc:
        return {"ok": False, "error": str(exc)}, 502
    except (OSError, ValueError, UnicodeError):
        return {"ok": False, "error": "Could not read Wurlitzer users"}, 500


@extensions.route("POST", "/api/wurlitzer/users")
def change_users_api(req):
    from e2proxy.wurlitzer import _same_origin

    rejected = _guard(req)
    if rejected:
        return rejected
    headers = req.headers or {}
    origin = headers.get("Origin", "")
    if (headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json" or
            headers.get("Sec-Fetch-Site", "").lower() == "cross-site" or
            (origin and not _same_origin(origin, headers.get("Host", "")))):
        return {"ok": False, "error": "Same-origin JSON request required"}, 403
    if not isinstance(req.data, dict):
        return {"ok": False, "error": "Invalid request"}, 400
    try:
        return {"ok": True, **_action(req.data)}
    except (ProvisionError, wurlitzer_users.UserError) as exc:
        return {"ok": False, "error": str(exc)}, 400
    except (OSError, ValueError, UnicodeError):
        log.error("Wurlitzer user change failed")
        return {"ok": False, "error": "Could not save Wurlitzer users"}, 500
