"""Trigger the Jellyfin "Sync Xtream Library" task when the gateway's VOD selection changes,
and Jellyfin's "Refresh Guide" task when its live TV channel export changes.

Settings live in DATA_DIR/jellyfin_sync.json (0600). The API key (sent as `Authorization: MediaBrowser Token=…`) is write-only: it is
never returned to clients or logged. notify() is cheap and debounced; the worker compares
a fingerprint of the gateway's public VOD export and only calls Jellyfin on a real
change, so hourly refreshes without new episodes cost no Jellyfin sync.

After a triggered sync completes, cleanup() removes what the plugin leaves behind:
- superseded duplicates of a renamed title (the plugin writes the new folder but keeps the old
  one, because its .strm still points at a current stream): a folder all of whose gateway
  streams also exist in a newer sibling folder;
- orphans its own cleanup refuses (its safety threshold blocks removing > 20 % of a small
  library): folders/episodes none of whose gateway streams the gateway still exports.
Only items whose .strm URL carries this gateway's account are considered, at most
MAX_CLEANUP_DELETES folders and MAX_CLEANUP_EPISODES episodes per pass, otherwise none.
"""
import calendar
import hashlib
import json
import os
import posixpath
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from e2proxy import extensions, iptv, wurlitzer_users
from e2proxy.logs import log

TASK_KEY = "XtreamLibrarySync"
DEBOUNCE_SECONDS = 30
TIMEOUT_SECONDS = 5
TASK_WAIT_SECONDS = 600
POLL_SECONDS = 5
RETRY_SECONDS = 300  # a queued sync that could not start is retried
CLEANUP_DELAYS = (10, 30, 60, 120)
MAX_CLEANUP_DELETES = 20
MAX_CLEANUP_EPISODES = 200
GUIDE_TASK_KEY = "RefreshGuide"
# The Xtream plugin caches the live channel list (M3UCacheMinutes, default 15); one follow-up
# guide refresh after that window makes sure Jellyfin also sees a change the cache hid.
GUIDE_RECHECK_SECONDS = 16 * 60
# The plugin also caches its Epg.xml (EpgCacheMinutes, default 30). A guide refresh served from
# that stale copy maps a renumbered channel to the old channel with the same number (logo + EPG
# of the wrong channel), so both plugin caches are invalidated before every guide refresh.
PLUGIN_CACHE_PATH = "/XtreamLibrary/LiveTv/RefreshCache"
# Jellyfin's XMLTV listings provider keeps the downloaded Epg.xml for one hour and ignores
# guide refreshes meanwhile, so the follow-up waits until a pre-change copy has expired.
JELLYFIN_XMLTV_CACHE_SECONDS = 3600 + 60  # plus a margin
MAX_LIBRARY_ITEMS = 20000
PAGE_SIZE = 500
_STREAM_URL = re.compile(r"^https?://[^/]+/(movie|series)/([^/]+)/[^/]+/(\d+)\.\w+$")
_FILE = "jellyfin_sync.json"
_DEFAULT = {"enabled": False, "url": "", "api_key": ""}
_lock = threading.Lock()
_sync_lock = threading.Lock()
_wake = threading.Condition()
_state = {"due": 0.0, "running": False, "fingerprint": None, "live_fingerprint": None,
          "following": False, "requested": 0,
          "guide_generation": 0, "live_changed": 0.0,
          # unknown before the first fetch: assume Jellyfin cached a copy just before start-up
          "guide_fetch": time.monotonic(),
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


_opener = urllib.request.build_opener(iptv.NoRedirect)


def _call(settings, method, path, limit=1 << 20, body=None, timeout=None):
    headers = {"Authorization": f'MediaBrowser Token="{settings["api_key"]}"',
               "Accept": "application/json",
               "User-Agent": "e2proxy"}
    data = b"" if method == "POST" else None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        settings["url"].rstrip("/") + path, method=method, data=data, headers=headers)
    with _opener.open(request, timeout=timeout or TIMEOUT_SECONDS) as response:
        return response.status, response.read(limit)


def _task_id(settings, key=TASK_KEY):
    _status, body = _call(settings, "GET", "/ScheduledTasks?isHidden=false")
    task = next((t for t in json.loads(body) if isinstance(t, dict) and t.get("Key") == key), None)
    if not task or not isinstance(task.get("Id"), str) or not task["Id"].isalnum():
        return None
    return task["Id"]


def trigger(settings):
    """Start the Jellyfin task once; returns (ok, message) without secrets."""
    ok, message, _task = _start(settings)
    return ok, message


def _start(settings, key=TASK_KEY, label="Sync Xtream Library"):
    try:
        task_id = _task_id(settings, key)
        if not task_id:
            return False, f"Jellyfin task '{label}' not found", None
        status, _body = _call(settings, "POST", "/ScheduledTasks/Running/" + task_id)
        return status in (200, 204), f"HTTP {status}", task_id
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}", None
    except (OSError, ValueError) as exc:
        return False, type(exc).__name__, None


def _busy(settings, task_id):
    _status, body = _call(settings, "GET", "/ScheduledTasks/" + task_id)
    task = json.loads(body)
    return isinstance(task, dict) and task.get("State") in ("Running", "Cancelling")


def wait_idle(settings):
    """Wait until the sync task is not running: Jellyfin ignores a start request meanwhile,
    so a change made during a run needs a fresh run afterwards. False after the deadline."""
    task_id = _task_id(settings)
    deadline = time.monotonic() + TASK_WAIT_SECONDS
    while task_id and _busy(settings, task_id):
        if time.monotonic() >= deadline:
            return False
        time.sleep(POLL_SECONDS)
    return True


def _wait_for_task(settings, task_id, started):
    """Return the final status once the run started at `started` (epoch) has finished."""
    deadline = time.monotonic() + TASK_WAIT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        _status, body = _call(settings, "GET", "/ScheduledTasks/" + task_id)
        task = json.loads(body)
        last = task.get("LastExecutionResult") or {}
        end = _epoch(last.get("EndTimeUtc"))
        if task.get("State") == "Idle" and end is not None and end >= started - 2:
            return last.get("Status") or "Unknown"
    return "Timeout"


def _epoch(value):
    if not isinstance(value, str):
        return None
    match = re.match(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)", value)
    if not match:
        return None
    return calendar.timegm(tuple(int(part) for part in match.groups()) + (0, 0, 0))


def _library(settings, types, fields):
    items, start = [], 0
    while start < MAX_LIBRARY_ITEMS:
        query = urllib.parse.urlencode({"Recursive": "true", "IncludeItemTypes": types, "Fields": fields,
                                        "StartIndex": start, "Limit": PAGE_SIZE})
        _status, body = _call(settings, "GET", "/Items?" + query, limit=16 << 20)
        page = json.loads(body).get("Items") or []
        items.extend(item for item in page if isinstance(item, dict))
        if len(page) < PAGE_SIZE:
            return items
        start += PAGE_SIZE
    raise ValueError("Jellyfin library too large for cleanup")


def _streams(item, username):
    found = set()
    for source in item.get("MediaSources") or []:
        match = _STREAM_URL.match(source.get("Path") or "") if isinstance(source, dict) else None
        if match and (not username or urllib.parse.unquote(match.group(2)) == username):
            found.add((match.group(1), match.group(3)))
    return found


def find_stale(movies, series, episodes, username=""):
    """Jellyfin ids of movie/series folders fully superseded by a newer sibling folder."""
    units = {}
    for movie in movies:
        if isinstance(movie.get("Path"), str):
            units[movie.get("Id")] = {"folder": posixpath.dirname(movie["Path"]),
                                      "created": movie.get("DateCreated") or "",
                                      "streams": _streams(movie, username), "name": movie.get("Name")}
    for show in series:
        if isinstance(show.get("Path"), str):
            units[show.get("Id")] = {"folder": show["Path"], "created": show.get("DateCreated") or "",
                                     "streams": set(), "name": show.get("Name")}
    for episode in episodes:
        unit = units.get(episode.get("SeriesId"))
        if unit is not None:
            unit["streams"] |= _streams(episode, username)
    newest = {}
    for ident, unit in units.items():
        parent = posixpath.dirname(unit["folder"].rstrip("/"))
        for stream in unit["streams"]:
            key = (parent, stream)
            if key not in newest or unit["created"] > units[newest[key]]["created"]:
                newest[key] = ident
    stale = []
    for ident, unit in units.items():
        parent = posixpath.dirname(unit["folder"].rstrip("/"))
        if (isinstance(ident, str) and ident.isalnum() and unit["streams"]
                and all(units[newest[(parent, stream)]]["created"] > unit["created"]
                        for stream in unit["streams"])):
            stale.append((ident, unit["name"]))
    return stale


def find_orphans(movies, series, episodes, username, exported, wiped=False):
    """Folders and single episodes whose gateway streams are no longer exported at all.

    Returns (folders, episodes) as lists of (jellyfin_id, name). Items without a stream of
    this gateway account are never returned; an empty export returns nothing, because an
    empty selection is more likely a fault than a wish to wipe the library – unless
    ``wiped`` says the stored selection itself is empty.
    """
    if not exported and not wiped:
        return [], []
    folders, loose = [], []
    for movie in movies:
        streams = _streams(movie, username)
        if streams and not streams & exported:
            folders.append((movie.get("Id"), movie.get("Name")))
    by_series = {}
    for episode in episodes:
        streams = _streams(episode, username)
        if streams:
            by_series.setdefault(episode.get("SeriesId"), []).append((episode, streams))
    for show in series:
        members = by_series.get(show.get("Id"), [])
        if members and not any(streams & exported for _episode, streams in members):
            folders.append((show.get("Id"), show.get("Name")))
        else:
            loose.extend((episode.get("Id"), f"{show.get('Name')} – {episode.get('Name')}")
                         for episode, streams in members if not streams & exported)
    valid = [(ident, name) for ident, name in folders if isinstance(ident, str) and ident.isalnum()]
    return valid, [(ident, name) for ident, name in loose if isinstance(ident, str) and ident.isalnum()]


def _exported(user=None):
    """Streams the gateway currently exports to the shared account or to one user."""
    from e2proxy import xtream_config, xtream_gateway

    settings = xtream_config.get_settings()
    with wurlitzer_users.use(user):
        if user:
            settings = {**settings, "provider_id": wurlitzer_users.provider_for(user)}
        provider = xtream_gateway._provider(settings)
        _categories, movies, _series, episodes = xtream_gateway._vod_snapshot(provider)
    return ({("movie", str(item["stream_id"])) for item in movies}
            | {("series", str(item["id"])) for item in episodes})


def _accounts():
    """(gateway username, exported streams, emptied on purpose) of the shared and user accounts.

    Jellyfin skips a library folder that became completely empty, so a user who removed the
    last title needs the cleanup even though nothing is exported any more.
    """
    from e2proxy import iptv_vod, xtream_config

    username = xtream_config.get_settings().get("username", "")
    users = [user for user in wurlitzer_users.users() if user["gateway_username"]]
    # Without a name the shared filter would also match the user libraries.
    result = [(username, _exported(), False)] if username or not users else []
    for user in users:
        with wurlitzer_users.use(user):
            wiped = not iptv_vod.has_selection()
        result.append((user["gateway_username"], _exported(user), wiped))
    return result


def cleanup(settings):
    """Delete superseded duplicates and orphans once; returns the number of removed items."""
    fields = "Path,MediaSources,DateCreated"
    movies = _library(settings, "Movie", fields)
    series = _library(settings, "Series", "Path,DateCreated")
    episodes = _library(settings, "Episode", fields + ",SeriesId")
    stale, folders, loose = [], [], []
    for username, exported, wiped in _accounts():
        replaced = find_stale(movies, series, episodes, username)
        gone = {ident for ident, _name in replaced}
        orphaned, single = find_orphans(movies, series, episodes, username, exported, wiped)
        stale += replaced
        folders += [entry for entry in orphaned if entry[0] not in gone]
        loose += single
    if len(stale) + len(folders) > MAX_CLEANUP_DELETES or len(loose) > MAX_CLEANUP_EPISODES:
        log.warning(f"Jellyfin cleanup skipped: {len(stale) + len(folders)} folders / {len(loose)} episodes "
                    f"exceed the limit of {MAX_CLEANUP_DELETES} / {MAX_CLEANUP_EPISODES}",
                    extra={"component": "jellyfin"})
        return 0
    for reason, entries in (("superseded", stale), ("orphaned", folders), ("orphaned episode", loose)):
        for ident, name in entries:
            _call(settings, "DELETE", "/Items/" + ident)
            log.info(f"Jellyfin cleanup removed {reason} entry {name!r}", extra={"component": "jellyfin"})
    return len(stale) + len(folders) + len(loose)


def _scan_personal_libraries(settings):
    """Report the Wurlitzer users' folders as changed: Jellyfin does not watch new libraries by
    default, so synced titles would otherwise only appear with the next scheduled library scan."""
    from e2proxy.wurlitzer_jellyfin import KINDS

    paths = [posixpath.join(user["library_path"], sub) for user in wurlitzer_users.users()
             if user["library_path"] for _key, _type, sub in KINDS]
    if not paths:
        return
    try:
        _call(settings, "POST", "/Library/Media/Updated",
              body={"Updates": [{"Path": path, "UpdateType": "Modified"} for path in paths]})
    except (OSError, ValueError) as exc:
        log.warning(f"Jellyfin scan of user libraries failed: {type(exc).__name__}",
                    extra={"component": "jellyfin"})


def sync_and_cleanup(settings, task_id, started, earlier=0):
    """Wait for the triggered sync, then remove superseded duplicates in a few passes.

    The plugin skips a folder that already exists, even when its streams changed. If the
    cleanup removed something, one more sync recreates titles that are still selected.
    """
    try:
        status = _wait_for_task(settings, task_id, started)
        if status != "Completed":
            _record(False, f"sync {status}, cleanup skipped")
            return
        _scan_personal_libraries(settings)
        removed, waited = 0, 0
        for delay in CLEANUP_DELAYS:
            time.sleep(delay - waited)
            waited = delay
            removed += cleanup(settings)
            if removed and not earlier:
                break
        _record(True, f"sync completed, {earlier + removed} old entries removed")
        if removed and not earlier:
            if not wait_idle(settings):
                _record(False, "second sync skipped: sync task still running")
                return
            started = time.time()
            ok, message, task_id = _start(settings)
            if ok:
                sync_and_cleanup(settings, task_id, started, earlier=removed)
            else:
                _record(False, f"second sync {message}")
    except urllib.error.HTTPError as exc:
        _record(False, f"cleanup HTTP {exc.code}")
    except Exception as exc:  # background thread: report, never crash
        _record(False, f"cleanup {type(exc).__name__}")


def _start_and_follow(settings):
    """Start a sync that sees every change made before this call.

    One follower thread at a time; requests made while it works are covered by one further
    run that starts after it (and after any sync Jellyfin is already running).
    """
    queued = "queued after the running sync"
    with _sync_lock:
        _state["requested"] += 1
        if _state["following"]:
            _record(True, queued)
            return True, queued
        _state["following"] = True
        covered = _state["requested"]
    task_id, started, ok, message = None, 0.0, True, queued
    try:
        current = _task_id(settings)
        if not current or not _busy(settings, current):
            started = time.time()
            ok, message, task_id = _start(settings)
    except urllib.error.HTTPError as exc:
        ok, message = False, f"HTTP {exc.code}"
    except (OSError, ValueError) as exc:
        ok, message = False, type(exc).__name__
    _record(ok, message)
    if ok:
        threading.Thread(target=_follow, args=(settings, task_id, started, covered),
                         name="jellyfin-cleanup", daemon=True).start()
    else:
        with _sync_lock:
            _state["following"] = False
            pending = _state["requested"] != covered
        if pending:
            _retry_later()
    return ok, message


def _follow(settings, task_id, started, covered):
    try:
        while True:
            if task_id is None:  # queued: start once the running sync is done
                with _sync_lock:
                    covered = _state["requested"]
                if not wait_idle(settings):
                    _record(False, "sync task still running, retrying later")
                    break
                started = time.time()
                ok, message, task_id = _start(settings)
                _record(ok, message)
                if not ok:
                    break
            sync_and_cleanup(settings, task_id, started)
            with _sync_lock:
                if _state["requested"] == covered:
                    _state["following"] = False
                    return
            task_id = None
    except urllib.error.HTTPError as exc:
        _record(False, f"queued sync HTTP {exc.code}")
    except Exception as exc:  # background thread: report, never crash
        _record(False, f"queued sync {type(exc).__name__}")
    with _sync_lock:
        _state["following"] = False
    _retry_later()


def _retry_later():
    _state["fingerprint"] = None  # the pending change was not synced yet
    notify(RETRY_SECONDS)


def _record(ok, message):
    _state["last"] = {"time": int(time.time()), "ok": ok, "message": message}
    if ok:
        log.info(f"Jellyfin sync: {message}", extra={"component": "jellyfin"})
    else:
        log.warning(f"Jellyfin sync failed: {message}", extra={"component": "jellyfin"})


def _fingerprint():
    from e2proxy import xtream_config, xtream_gateway

    settings = xtream_config.get_settings()
    provider = xtream_gateway._provider(settings)
    accounts = [user for user in wurlitzer_users.users() if user["gateway_username"]]
    if not provider and not accounts:
        return None

    def visible():
        # Only what clients see: a title that merely moved to another provider needs no sync.
        return [[xtream_gateway._public_live(item) for item in items]
                for items in xtream_gateway._vod_snapshot(provider)]

    snapshot = visible() if provider else []
    for user in accounts:
        with wurlitzer_users.use(user):
            provider = xtream_gateway._provider(
                {**settings, "provider_id": wurlitzer_users.provider_for(user)})
            snapshot.append([user["gateway_username"], visible() if provider else []])
    content = json.dumps(snapshot, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("ascii")).hexdigest()


def _live_fingerprint():
    from e2proxy import xtream_config, xtream_gateway

    settings = xtream_config.get_settings()
    if not settings.get("enabled"):
        return None
    snapshot = xtream_gateway._live_snapshot(xtream_gateway._provider(settings))
    content = json.dumps(snapshot, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("ascii")).hexdigest()


def _refresh_guide(settings, generation=None):
    """Start Jellyfin's "Refresh Guide" task, which rebuilds the live TV channel list."""
    if generation is not None:
        if generation != _state["guide_generation"]:
            return False  # superseded by a newer live change
        settings = _read()
        if not settings["enabled"] or not settings["url"] or not settings["api_key"]:
            return False
    try:
        _call(settings, "POST", PLUGIN_CACHE_PATH)
    except (OSError, ValueError):
        pass  # older plugin without the endpoint: the follow-up refresh still applies
    ok, message, _task = _start(settings, GUIDE_TASK_KEY, "Refresh Guide")
    _record(ok, f"live TV guide refresh {message}")
    return ok


def guide_fetched():
    """Record that Jellyfin (through the plugin) just downloaded the gateway guide."""
    _state["guide_fetch"] = time.monotonic()


def _guide_delay(now):
    """Seconds until Jellyfin's cached guide reflects the last live change (0 = refresh now)."""
    fetched = _state["guide_fetch"]
    if fetched >= _state["live_changed"] + GUIDE_RECHECK_SECONDS:
        return 0.0  # fetched after the plugin's channel cache expired
    return max(0.0, fetched + JELLYFIN_XMLTV_CACHE_SECONDS - now)


def _schedule_recheck(generation, delay):
    timer = threading.Timer(delay, _guide_recheck, (generation,))
    timer.name, timer.daemon = "jellyfin-guide", True
    timer.start()


def _guide_recheck(generation):
    try:
        if generation != _state["guide_generation"]:
            return
        delay = _guide_delay(time.monotonic())
        if delay > 0:
            _schedule_recheck(generation, delay)
            return
        _refresh_guide(None, generation)
    except Exception as exc:  # background thread: report, never crash
        _record(False, f"live TV guide refresh {type(exc).__name__}")


def _sync_live(settings):
    fingerprint = _live_fingerprint()
    if fingerprint is None or fingerprint == _state["live_fingerprint"]:
        return
    changed = time.monotonic()
    if _refresh_guide(settings):
        _state["live_fingerprint"] = fingerprint
        _state["live_changed"] = changed
        _state["guide_generation"] += 1
        _schedule_recheck(_state["guide_generation"], GUIDE_RECHECK_SECONDS)


def _worker():
    with _wake:
        while (wait := _state["due"] - time.monotonic()) > 0:
            _wake.wait(wait)
        _state["running"] = False
    try:
        settings = _read()
        if not settings["enabled"] or not settings["url"] or not settings["api_key"]:
            return
    except Exception as exc:  # never let a background notification crash anything
        _record(False, type(exc).__name__)
        return
    try:
        fingerprint = _fingerprint()
        if fingerprint is not None and fingerprint != _state["fingerprint"]:
            ok, _message = _start_and_follow(settings)
            if ok:
                _state["fingerprint"] = fingerprint
    except Exception as exc:
        _record(False, type(exc).__name__)
    try:
        _sync_live(settings)
    except Exception as exc:
        _record(False, f"live TV {type(exc).__name__}")


def notify(delay=None):
    """Schedule a debounced check after a VOD selection, live favorite or folder change."""
    with _wake:
        _state["due"] = time.monotonic() + (DEBOUNCE_SECONDS if delay is None else delay)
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
    ok, message = _start_and_follow(settings)
    return {"ok": ok, "message": message}, (200 if ok else 502)
