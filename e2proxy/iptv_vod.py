"""Plex VOD for selected Xtream movies and series episodes.

Selected items are published as a read-only virtual directory tree under
``/iptv/plexfs/`` (autoindex-style HTML, consumed by an rclone ``http`` mount).
Files carry the provider's real container extension; GET/HEAD are proxied to
the provider with single byte-range passthrough. File sizes come from a local
cache so directory scans never open provider connections.
"""
import contextvars
import hashlib
import html
import http.client
import json
import os
import re
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import closing, contextmanager
from email.utils import formatdate

from e2proxy import central_catalog, extensions, iptv, iptv_backup, iptv_catalog, jellyfin_sync
from e2proxy.logs import log

MAX_SERIES_INFO = 4 * 1024 * 1024
SERIES_TIMEOUT = 12  # per provider server
SERIES_BUDGET = 25  # all servers together, so a browser request cannot hang for minutes
MAX_EPISODES = 5000
MAX_EXPORT_FILES = 50000
MAX_STREAMS_LIMIT = 8
SLOT_GRACE_SECONDS = 3.0
FAILOVER_WAIT_SECONDS = 0.5  # another title keeps the main provider busy: use the backup soon
PROBE_RETRY_SECONDS = 600  # failed probes (often: account connection busy) retry after this
# A failed probe waits as long as it has been failing (≈ doubling), capped at one day:
# on a one-connection account every probe blocks the provider slot for minutes.
PROBE_MAX_RETRY_SECONDS = 86400
PLEXFS_PREFIX = "/iptv/plexfs/"
# Selection database of the current thread: None = the shared one, else a Wurlitzer user's
# own (path relative to DATA_DIR). Only the selection differs; providers, limits and
# playback are common.
_store = contextvars.ContextVar("vod_store", default=None)
_USER_STORE = re.compile(r"[0-9a-f]{12}\.sqlite3\Z")
USER_STORE_DIR = "wurlitzer_users"
_refresh_lock = threading.Lock()
_refresh_status_lock = threading.Lock()
_refresh_status = {"running": False, "done": 0, "total": 0, "errors": 0,
                   "last_run": None}
_slot_cond = threading.Condition()
_active_streams = {}
_max_streams = None
_tree_lock = threading.Lock()
_tree_cache = {"version": 0, "built": -1, "tree": None}
_probe_wake = threading.Event()
_CONTENT_TYPES = {"mkv": "video/x-matroska", "mp4": "video/mp4", "m4v": "video/mp4",
                  "avi": "video/x-msvideo", "ts": "video/mp2t", "mov": "video/quicktime",
                  "webm": "video/webm", "flv": "video/x-flv", "wmv": "video/x-ms-wmv",
                  "mpg": "video/mpeg", "mpeg": "video/mpeg"}


@contextmanager
def use_store(name):
    """Run the block on another selection database (``None``: the shared one)."""
    token = _store.set(name)
    try:
        yield
    finally:
        _store.reset(token)


def user_stores():
    """Relative paths of all per-user selection databases."""
    try:
        names = os.listdir(os.path.join(iptv.DATA_DIR, USER_STORE_DIR))
    except FileNotFoundError:
        return []
    return [os.path.join(USER_STORE_DIR, name) for name in sorted(names) if _USER_STORE.match(name)]


def _db(shared=False):
    store = None if shared else _store.get()
    os.makedirs(os.path.join(iptv.DATA_DIR, USER_STORE_DIR) if store else iptv.DATA_DIR, exist_ok=True)
    db = sqlite3.connect(os.path.join(iptv.DATA_DIR, store or "iptv_plex.sqlite3"), timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS movies (
        provider TEXT NOT NULL, item_id TEXT NOT NULL, name TEXT NOT NULL,
        extension TEXT NOT NULL, PRIMARY KEY(provider,item_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS series_rules (
        provider TEXT NOT NULL, series_id TEXT NOT NULL, name TEXT NOT NULL,
        mode TEXT NOT NULL, seasons TEXT NOT NULL, episodes TEXT NOT NULL,
        PRIMARY KEY(provider,series_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS series_exclusions (
        provider TEXT NOT NULL, series_id TEXT NOT NULL,
        seasons TEXT NOT NULL, episodes TEXT NOT NULL,
        PRIMARY KEY(provider,series_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS episodes (
        provider TEXT NOT NULL, series_id TEXT NOT NULL, episode_id TEXT NOT NULL,
        name TEXT NOT NULL, season INTEGER NOT NULL, episode INTEGER NOT NULL,
        extension TEXT NOT NULL,
        PRIMARY KEY(provider,series_id,episode_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS sizes (
        provider TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL,
        size INTEGER, mtime INTEGER NOT NULL, checked INTEGER NOT NULL,
        PRIMARY KEY(provider,kind,item_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS probes (
        provider TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL,
        error TEXT NOT NULL, checked INTEGER NOT NULL,
        PRIMARY KEY(provider,kind,item_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS display_names (
        provider TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL, name TEXT NOT NULL,
        PRIMARY KEY(provider,kind,item_id))""")
    # Identity a moved title keeps for gateway clients: {provider, id, episodes: {new id: first id}}
    db.execute("""CREATE TABLE IF NOT EXISTS gateway_ids (
        provider TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL, origin TEXT NOT NULL,
        PRIMARY KEY(provider,kind,item_id))""")
    iptv_backup.create_tables(db)
    db.execute("""CREATE TABLE IF NOT EXISTS vod_folders (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, position INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS vod_memberships (
        folder_id TEXT NOT NULL, provider TEXT NOT NULL, item_id TEXT NOT NULL,
        PRIMARY KEY(folder_id,provider,item_id))""")
    if not db.execute("SELECT 1 FROM settings WHERE key='vod_folders_migrated'").fetchone():
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM settings WHERE key='vod_folders_migrated'").fetchone():
                db.executemany("INSERT INTO vod_folders VALUES (?,?,?,?)",
                               [("movies", "movie", "Filme" if store else "Movies", 0),
                                ("series", "series", "Serien" if store else "Series", 0)])
                db.execute("INSERT INTO vod_memberships SELECT 'movies',provider,item_id FROM movies")
                db.execute("INSERT INTO vod_memberships SELECT 'series',provider,series_id FROM series_rules")
                db.execute("INSERT INTO settings VALUES ('vod_folders_migrated','1')")
    return db


def _id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9._-]{1,100}", value))


def _json_text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _settings():
    with closing(_db(shared=True)) as db:
        return dict(db.execute("SELECT key,value FROM settings"))


def _providers():
    return {p["id"]: p for p in iptv.get_providers()}


def gateway_origins():
    """{(kind, provider, item id): first identity} of titles that were moved between providers."""
    with closing(_db()) as db:
        return {tuple(row[:3]): json.loads(row[3]) for row in db.execute(
            "SELECT kind,provider,item_id,origin FROM gateway_ids")}


def carry_origin(db, kind, source, target, episodes=None):
    """Keep the exported identity when a selection moves; source/target are (provider, id).

    ``episodes`` maps new to previous episode IDs of a series, None means they are unchanged.
    Without a target (it was selected already) the previous identity is only dropped.
    """
    row = db.execute("SELECT origin FROM gateway_ids WHERE provider=? AND kind=? AND item_id=?",
                     (source[0], kind, source[1])).fetchone()
    db.execute("DELETE FROM gateway_ids WHERE provider=? AND kind=? AND item_id=?",
               (source[0], kind, source[1]))
    if not target:
        return
    origin = json.loads(row[0]) if row else {"provider": source[0], "id": source[1], "episodes": {}}
    if episodes is not None:
        first = origin["episodes"]
        if first:
            episodes = {new: first[old] for new, old in episodes.items() if old in first}
        if not episodes or len(episodes) > 3000:  # keeps the synced record small
            return
        origin["episodes"] = ({} if not first and all(new == old for new, old in episodes.items())
                              else episodes)
    if (origin["provider"], origin["id"]) != tuple(target):
        db.execute("INSERT OR REPLACE INTO gateway_ids VALUES (?,?,?,?)",
                   (target[0], kind, target[1], _json_text(origin)))


def get_vod_folders():
    """Return ordered VOD folders and their currently selected movie/series members.

    Each folder has id, kind ('movie' or 'series'), name and items. Items have
    provider_id, id and name; series also have mode, seasons and episodes.
    Membership is independent of Plex's virtual directory layout.
    """
    with closing(_db()) as db:
        db.execute("BEGIN")
        folders = [{"id": ident, "kind": kind, "name": name, "items": []}
                   for ident, kind, name in db.execute(
                       "SELECT id,kind,name FROM vod_folders ORDER BY kind,position,id")]
        by_id = {folder["id"]: folder for folder in folders}
        for folder_id, provider, ident, name in db.execute("""
                SELECT a.folder_id,m.provider,m.item_id,m.name FROM vod_memberships a
                JOIN vod_folders f ON f.id=a.folder_id AND f.kind='movie'
                JOIN movies m ON m.provider=a.provider AND m.item_id=a.item_id
                ORDER BY m.name COLLATE NOCASE,m.provider,m.item_id"""):
            by_id[folder_id]["items"].append({"provider_id": provider, "id": ident, "name": name})
        for folder_id, provider, ident, name, mode, seasons, episodes in db.execute("""
                SELECT a.folder_id,s.provider,s.series_id,s.name,s.mode,s.seasons,s.episodes
                FROM vod_memberships a JOIN vod_folders f ON f.id=a.folder_id AND f.kind='series'
                JOIN series_rules s ON s.provider=a.provider AND s.series_id=a.item_id
                ORDER BY s.name COLLATE NOCASE,s.provider,s.series_id"""):
            by_id[folder_id]["items"].append({"provider_id": provider, "id": ident, "name": name,
                                               "mode": mode, "seasons": json.loads(seasons),
                                               "episodes": json.loads(episodes)})
    return folders


def get_vod_snapshot(provider_id):
    """Return one provider's selected VOD and ordered folders, bounded to 50,000 rows.

    The result has folders, movies, series and episodes lists. Each item has
    provider_id, id, item_id, name and folder_ids; episodes additionally have
    series_id, extension, season and episode. Series contain mode, seasons and
    selected_episode_ids. Raises ValueError for an invalid ID or an oversized
    snapshot, rather than silently truncating it. No provider credentials are returned.
    """
    if not _id(provider_id):
        raise ValueError("Invalid provider ID")
    budget = MAX_EXPORT_FILES
    with closing(_db()) as db:
        db.execute("BEGIN")

        def rows(sql, params=()):
            nonlocal budget
            result = db.execute(sql + " LIMIT ?", (*params, budget + 1)).fetchall()
            if len(result) > budget:
                raise ValueError("VOD snapshot exceeds row limit")
            budget -= len(result)
            return result

        folders = [{"id": ident, "kind": kind, "name": name, "position": position}
                   for ident, kind, name, position in rows(
                       "SELECT id,kind,name,position FROM vod_folders ORDER BY kind,position,id")]
        movies = [{"provider_id": provider_id, "id": ident, "item_id": ident,
                   "name": name, "extension": extension, "folder_ids": []}
                  for ident, name, extension in rows(
                      """SELECT m.item_id,COALESCE(d.name,m.name),m.extension FROM movies m
                         """ + _MOVIE_NAME_JOIN + """ WHERE m.provider=? ORDER BY m.item_id""",
                      (provider_id,))]
        series = [{"provider_id": provider_id, "id": ident, "item_id": ident,
                   "name": name, "mode": mode, "seasons": json.loads(seasons),
                   "selected_episode_ids": json.loads(episodes), "folder_ids": []}
                  for ident, name, mode, seasons, episodes in rows(
                      """SELECT s.series_id,COALESCE(d.name,s.name),s.mode,s.seasons,s.episodes
                         FROM series_rules s """ + _SERIES_NAME_JOIN + """
                         WHERE s.provider=? ORDER BY s.series_id""", (provider_id,))]
        episodes = [{"provider_id": provider_id, "id": ident, "item_id": ident,
                     "series_id": series_id, "name": name, "extension": extension,
                     "season": season, "episode": episode}
                    for series_id, ident, name, extension, season, episode in rows(
                        """SELECT e.series_id,e.episode_id,e.name,e.extension,e.season,e.episode
                           FROM episodes e JOIN series_rules s
                             ON s.provider=e.provider AND s.series_id=e.series_id
                           WHERE e.provider=? ORDER BY e.series_id,e.season,e.episode,e.episode_id""",
                        (provider_id,))]
        lookup = {(kind, item["id"]): item for kind, items in
                  (("movie", movies), ("series", series)) for item in items}
        for kind, ident, folder_id in rows(
                """SELECT f.kind,a.item_id,a.folder_id FROM vod_memberships a
                   JOIN vod_folders f ON f.id=a.folder_id WHERE a.provider=?
                   ORDER BY f.kind,f.position,f.id,a.item_id""", (provider_id,)):
            item = lookup.get((kind, ident))
            if item is not None:
                item["folder_ids"].append(folder_id)
        for episode in episodes:
            episode["folder_ids"] = list(lookup[("series", episode["series_id"])]["folder_ids"])
    return {"folders": folders, "movies": movies, "series": series, "episodes": episodes}


@extensions.route("POST", "/api/iptv/plex/folders")
def manage_folder(req):
    """Create, rename, delete or reorder VOD folders."""
    data = req.data
    action, kind = data.get("action"), data.get("kind")
    if action not in ("create", "rename", "delete", "reorder") or kind not in ("movie", "series"):
        return {"ok": False, "error": "Invalid folder action or kind"}, 400
    name = data.get("name")
    if action in ("create", "rename") and (
            not isinstance(name, str) or not name.strip() or len(name.strip()) > 100 or
            any(ord(c) < 32 or ord(c) == 127 for c in name)):
        return {"ok": False, "error": "Invalid folder name"}, 400
    ident = data.get("id")
    if action in ("rename", "delete") and not _id(ident):
        return {"ok": False, "error": "Invalid folder ID"}, 400
    try:
        with closing(_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            folders = db.execute("SELECT id,name FROM vod_folders WHERE kind=? ORDER BY position,id",
                                 (kind,)).fetchall()
            ids = [row[0] for row in folders]
            if action in ("rename", "delete") and ident not in ids:
                return {"ok": False, "error": "Folder not found"}, 404
            if action == "delete" and ident == ("movies" if kind == "movie" else "series"):
                return {"ok": False, "error": "Default folder cannot be deleted"}, 400
            if action in ("create", "rename") and any(
                    (action == "create" or row_id != ident) and
                    existing.casefold() == name.strip().casefold()
                    for row_id, existing in folders):
                return {"ok": False, "error": "Folder name already exists"}, 400
            if action == "create":
                if len(ids) >= 100:
                    return {"ok": False, "error": "Too many folders"}, 400
                ident = uuid.uuid4().hex
                db.execute("""INSERT INTO vod_folders
                    SELECT ?,?,?,COALESCE(MAX(position),-1)+1 FROM vod_folders WHERE kind=?""",
                           (ident, kind, name.strip(), kind))
            elif action == "rename":
                db.execute("UPDATE vod_folders SET name=? WHERE id=?", (name.strip(), ident))
            elif action == "delete":
                default = "movies" if kind == "movie" else "series"
                db.execute("""INSERT OR IGNORE INTO vod_memberships
                    SELECT ?,a.provider,a.item_id FROM vod_memberships a
                    WHERE a.folder_id=? AND NOT EXISTS
                      (SELECT 1 FROM vod_memberships other WHERE other.folder_id<>a.folder_id
                       AND other.provider=a.provider AND other.item_id=a.item_id
                       AND other.folder_id IN (SELECT id FROM vod_folders WHERE kind=?))""",
                           (default, ident, kind))
                db.execute("DELETE FROM vod_memberships WHERE folder_id=?", (ident,))
                db.execute("DELETE FROM vod_folders WHERE id=?", (ident,))
            else:
                order = data.get("ids")
                if (not isinstance(order, list) or any(not _id(value) for value in order) or
                        len(order) != len(ids) or set(order) != set(ids)):
                    return {"ok": False, "error": "Invalid folder order"}, 400
                db.executemany("UPDATE vod_folders SET position=? WHERE id=?",
                               [(index, folder_id) for index, folder_id in enumerate(order)])
        jellyfin_sync.notify()
        return {"ok": True, "id": ident}
    except (OSError, sqlite3.Error):
        log.error("IPTV VOD folders could not be saved")
        return {"ok": False, "error": "Could not save folders"}, 500


@extensions.route("POST", "/api/iptv/plex/folder-assignment")
def assign_folders(req):
    """Replace a selected movie or series' folder memberships atomically."""
    kind, provider, ident, folders = (req.data.get(key) for key in
                                      ("kind", "provider_id", "id", "folder_ids"))
    if (kind not in ("movie", "series") or not _id(provider) or not _id(ident) or
            not isinstance(folders, list) or not folders or len(folders) > 100 or
            any(not _id(folder) for folder in folders) or len(set(folders)) != len(folders)):
        return {"ok": False, "error": "Invalid folder assignment"}, 400
    try:
        with closing(_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            table, column = ("movies", "item_id") if kind == "movie" else ("series_rules", "series_id")
            if not db.execute(f"SELECT 1 FROM {table} WHERE provider=? AND {column}=?",
                              (provider, ident)).fetchone():
                return {"ok": False, "error": "Selection not found"}, 404
            valid = {row[0] for row in db.execute("SELECT id FROM vod_folders WHERE kind=?", (kind,))}
            if not set(folders) <= valid:
                return {"ok": False, "error": "Invalid folder assignment"}, 400
            db.execute("""DELETE FROM vod_memberships WHERE provider=? AND item_id=?
                          AND folder_id IN (SELECT id FROM vod_folders WHERE kind=?)""",
                       (provider, ident, kind))
            db.executemany("INSERT INTO vod_memberships VALUES (?,?,?)",
                           [(folder, provider, ident) for folder in folders])
        jellyfin_sync.notify()
        return {"ok": True}
    except (OSError, sqlite3.Error):
        log.error("IPTV VOD assignment could not be saved")
        return {"ok": False, "error": "Could not save assignment"}, 500


def _series_catalog_name(provider_id, series_id):
    central_catalog.ensure(provider_id, "series", series_id)
    with closing(iptv_catalog._db()) as db:
        row = db.execute(
            "SELECT name FROM items WHERE provider=? AND kind='series' AND item_id=?",
            (provider_id, series_id),
        ).fetchone()
    return row[0] if row else None


def _fetch_series(provider, series_id):
    """``get_series_info`` from the first provider server that delivers it."""
    from e2proxy import iptv_servers

    path = "/player_api.php?" + urllib.parse.urlencode({
        "username": provider["username"], "password": provider["password"],
        "action": "get_series_info", "series_id": series_id,
    })
    deadline = time.monotonic() + SERIES_BUDGET

    def fetch(url):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("series_info_budget")
        request = urllib.request.Request(url, headers={"User-Agent": "e2proxy"})
        try:
            with urllib.request.build_opener(iptv.NoRedirect).open(
                    request, timeout=min(SERIES_TIMEOUT, remaining)) as response:
                raw = response.read(MAX_SERIES_INFO + 1)
        except urllib.error.HTTPError as error:
            error.close()
            raise
        if len(raw) > MAX_SERIES_INFO:
            raise ValueError("series_info_too_large")
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not isinstance(payload.get("episodes"), dict):
            raise ValueError("invalid_series_info")
        return payload

    return iptv_servers.open_with_failover(provider, path, fetch, remember_success=False)


def _account_may_be_rejected(provider_id, error):
    """The provider answered, but not with data: worth verifying the account."""
    from e2proxy import iptv_route

    if getattr(error, "status", None) == 429 or not (
            getattr(error, "refused", False) or
            isinstance(error, (urllib.error.HTTPError, ValueError))):
        return False
    try:
        # A routed provider sees the exit site's address; asking from here proves nothing.
        return not iptv_route.peer_of(provider_id)
    except iptv_route.RouteError:
        return False


_REJECTIONS = {
    "expired": "The IPTV provider reports this subscription as expired",
    "banned": "The IPTV provider reports this account as banned",
    "disabled": "The IPTV provider reports this account as disabled",
    "credentials": "The IPTV provider rejects the account credentials",
}


def _series_failure(provider_id, error, message):
    """Log a failed series request and name a verified account problem."""
    from e2proxy import iptv_access

    reason = ""
    if _account_may_be_rejected(provider_id, error):
        provider = iptv.get_provider(provider_id)
        if provider:
            reason = iptv_access.rejection(provider)
    log.warning("IPTV series request failed provider=%s error=%s status=%s account=%s",
                provider_id, type(error).__name__, getattr(error, "status", None) or "-",
                reason or "-", extra={"component": "iptv"})
    return {"ok": False, "error": _REJECTIONS.get(reason, message)}, 502


def _load_series(provider, series_id):
    try:
        payload = _fetch_series(provider, series_id)
    except (OSError, ValueError, http.client.HTTPException) as error:
        if not _account_may_be_rejected(provider.get("id"), error):
            raise
        from e2proxy import iptv_access

        # Like playback: only a verified rejection switches early to a working renewal.
        iptv_access.check(provider.get("id"))
        current = iptv.get_provider(provider.get("id"))
        if not current or all(current.get(key) == provider.get(key)
                              for key in ("username", "password")):
            raise
        provider = current
        payload = _fetch_series(provider, series_id)
    info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
    name = info.get("name")
    if not isinstance(name, str) or not name.strip():
        with closing(iptv_catalog._db()) as db:
            row = db.execute(
                "SELECT name FROM items WHERE provider=? AND kind='series' AND item_id=?",
                (provider["id"], series_id),
            ).fetchone()
        name = row[0] if row else series_id
    episodes = []
    seen = set()
    for season_key, season_items in payload["episodes"].items():
        if not isinstance(season_items, list):
            raise ValueError("invalid_series_info")
        for item in season_items:
            if not isinstance(item, dict):
                raise ValueError("invalid_series_info")
            episode_id = item.get("id")
            if isinstance(episode_id, int) and not isinstance(episode_id, bool):
                episode_id = str(episode_id)
            if not _id(episode_id) or episode_id in seen:
                raise ValueError("invalid_series_info")
            season = item.get("season", season_key)
            number = item.get("episode_num", item.get("episode_number"))
            if isinstance(season, str) and season.isdecimal():
                season = int(season)
            if isinstance(number, str) and number.isdecimal():
                number = int(number)
            if (isinstance(season, bool) or not isinstance(season, int) or
                    not 0 <= season <= 999 or isinstance(number, bool) or
                    not isinstance(number, int) or not 0 <= number <= 9999):
                raise ValueError("invalid_series_info")
            title = item.get("title", item.get("name", ""))
            extension = item.get("container_extension", "")
            if not isinstance(title, str) or len(title) > 500:
                raise ValueError("invalid_series_info")
            if not isinstance(extension, str) or (
                    extension and not re.fullmatch(r"[A-Za-z0-9]{1,10}", extension)):
                raise ValueError("invalid_series_info")
            seen.add(episode_id)
            episodes.append({
                "id": episode_id, "name": title.strip() or f"Episode {number}",
                "season": season, "episode": number, "extension": extension.lower(),
            })
            if len(episodes) > MAX_EPISODES:
                raise ValueError("too_many_episodes")
    if not episodes:
        raise ValueError("empty_series_info")
    return {"name": name.strip()[:500], "episodes": episodes}


def series_exclusions(db, provider_id, series_id):
    """Durable negative rules, separate from legacy selections for rollback preservation."""
    row = db.execute("SELECT seasons,episodes FROM series_exclusions WHERE provider=? AND series_id=?",
                     (provider_id, series_id)).fetchone()
    return (set(json.loads(row[0])), set(json.loads(row[1]))) if row else (set(), set())


def store_series_exclusions(db, provider_id, series_id, seasons, episodes):
    db.execute("INSERT OR REPLACE INTO series_exclusions VALUES (?,?,?,?)",
               (provider_id, series_id, _json_text(sorted(seasons)), _json_text(sorted(episodes))))
    prune_series_exclusions(db, provider_id, series_id)


def prune_series_exclusions(db, provider_id, series_id):
    seasons, episodes = series_exclusions(db, provider_id, series_id)
    rule = db.execute("SELECT episodes FROM series_rules WHERE provider=? AND series_id=?",
                      (provider_id, series_id)).fetchone()
    explicit = set(json.loads(rule[0])) if rule else set()
    stale = [(provider_id, series_id, ident) for ident, season in db.execute(
        "SELECT episode_id,season FROM episodes WHERE provider=? AND series_id=?",
        (provider_id, series_id)) if ident in episodes or season in seasons and ident not in explicit]
    db.executemany("DELETE FROM episodes WHERE provider=? AND series_id=? AND episode_id=?", stale)


def _episode_selected(item, mode, seasons, episodes, excluded_seasons, excluded_episodes):
    return (item["id"] not in excluded_episodes and
            (item["id"] in episodes or
             item["season"] not in excluded_seasons and (mode == "all" or item["season"] in seasons)))


def _series_revision(db, provider_id, series_id):
    rule = db.execute("SELECT mode,seasons,episodes FROM series_rules WHERE provider=? AND series_id=?",
                      (provider_id, series_id)).fetchone()
    exclusions = [sorted(values) for values in series_exclusions(db, provider_id, series_id)]
    return hashlib.sha256(_json_text([rule, exclusions]).encode()).hexdigest()


def managed_series(provider_id, series_id):
    """Management never needs the provider: use the last saved selected episode rows."""
    with closing(_db()) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT name FROM series_rules WHERE provider=? AND series_id=?",
                         (provider_id, series_id)).fetchone()
        if not row:
            return {"ok": False, "error": "Selection changed; reload the shared selection"}, 409
        details = {"name": row[0], "episodes": [
            {"id": ident, "name": name, "season": season, "episode": episode, "extension": extension}
            for ident, name, season, episode, extension in db.execute(
                """SELECT episode_id,name,season,episode,extension FROM episodes
                   WHERE provider=? AND series_id=? ORDER BY season,episode,episode_id""",
                (provider_id, series_id))]}
        return _series_response(provider_id, series_id, details, db)


def _series_response(provider_id, series_id, details, db=None):
    if db is None:
        with closing(_db()) as connection:
            connection.execute("BEGIN")
            return _series_response(provider_id, series_id, details, connection)
    rule = db.execute(
        "SELECT mode,seasons,episodes FROM series_rules WHERE provider=? AND series_id=?",
        (provider_id, series_id),
    ).fetchone()
    excluded_seasons, excluded_episodes = series_exclusions(db, provider_id, series_id)
    groups = []
    selected_seasons = set(json.loads(rule[1])) if rule else set()
    selected_episodes = set(json.loads(rule[2])) if rule else set()
    seasons = sorted({item["season"] for item in details["episodes"]} | selected_seasons)
    for season in seasons:
        groups.append({
            "number": season,
            "episodes": [
                {**item, "selected": bool(rule and item["extension"] and _episode_selected(
                    item, rule[0], selected_seasons, selected_episodes, excluded_seasons, excluded_episodes)),
                 "selected_by_season": season in selected_seasons,
                 "selected_by_episode": item["id"] in selected_episodes}
                for item in details["episodes"] if item["season"] == season
            ],
        })
    return {"ok": True, "name": details["name"], "seasons": groups,
            "mode": rule[0] if rule else "none", "selected_seasons": sorted(selected_seasons),
            "excluded_seasons": sorted(excluded_seasons), "excluded_episodes": sorted(excluded_episodes),
            "revision": _series_revision(db, provider_id, series_id)}


def remove_series_items(req):
    """Apply a confirmed narrow removal to the latest rule, rejecting stale UI snapshots."""
    data = req.data
    provider, ident = data.get("provider_id"), data.get("id")
    scope, target, revision = data.get("scope"), data.get("target"), data.get("revision")
    if (not _id(provider) or not _id(ident) or scope not in ("episode", "season", "series") or
            not isinstance(revision, str) or
            scope == "episode" and not _id(target) or
            scope == "season" and (type(target) is not int or not 0 <= target <= 999)):
        return {"ok": False, "error": "Invalid removal"}, 400
    try:
        with closing(_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rule = db.execute("SELECT mode,seasons,episodes FROM series_rules WHERE provider=? AND series_id=?",
                              (provider, ident)).fetchone()
            if not rule or revision != _series_revision(db, provider, ident):
                return {"ok": False, "error": "Selection changed; collapse and expand the series to reload"}, 409
            seasons, episodes = set(json.loads(rule[1])), set(json.loads(rule[2]))
            excluded_seasons, excluded_episodes = series_exclusions(db, provider, ident)
            if scope == "series":
                db.execute("DELETE FROM series_rules WHERE provider=? AND series_id=?", (provider, ident))
                db.execute("DELETE FROM episodes WHERE provider=? AND series_id=?", (provider, ident))
                for table in ("display_names", "gateway_ids", "backups"):
                    db.execute(f"DELETE FROM {table} WHERE provider=? AND kind='series' AND item_id=?",
                               (provider, ident))
                db.execute("""DELETE FROM vod_memberships WHERE provider=? AND item_id=?
                              AND folder_id IN (SELECT id FROM vod_folders WHERE kind='series')""",
                           (provider, ident))
            else:
                if scope == "episode":
                    if not db.execute("""SELECT 1 FROM episodes WHERE provider=? AND series_id=?
                                         AND episode_id=?""", (provider, ident, target)).fetchone():
                        return {"ok": False, "error": "Episode changed; reload the series"}, 409
                    episodes.discard(target)
                    excluded_episodes.add(target)
                else:
                    members = {row[0] for row in db.execute(
                        "SELECT episode_id FROM episodes WHERE provider=? AND series_id=? AND season=?",
                        (provider, ident, target))}
                    if target not in seasons and not members:
                        return {"ok": False, "error": "Season changed; reload the series"}, 409
                    seasons.discard(target)
                    episodes -= members
                    excluded_seasons.add(target)
                if (len(excluded_episodes) > MAX_EPISODES or len(excluded_seasons) > 1000 or
                        len(_json_text({"seasons": sorted(excluded_seasons),
                                        "episodes": sorted(excluded_episodes)}).encode()) > 256 * 1024):
                    return {"ok": False, "error": "Too many exclusions"}, 400
                db.execute("UPDATE series_rules SET seasons=?,episodes=? WHERE provider=? AND series_id=?",
                           (_json_text(sorted(seasons)), _json_text(sorted(episodes)), provider, ident))
                store_series_exclusions(db, provider, ident, excluded_seasons, excluded_episodes)
        _selection_changed()
        return {"ok": True}
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("Series removal failed: %s", type(error).__name__)
        return {"ok": False, "error": "Could not save series removal"}, 500


@extensions.route("GET", "/api/iptv/plex")
def get_state(req):
    providers = _providers()
    with closing(_db()) as db:
        settings = dict(db.execute("SELECT key,value FROM settings"))
        movies = [{"provider_id": p, "id": item, "name": custom or name,
                   "original_name": name, "display_name": custom or ""}
                  for p, item, name, custom in db.execute(
                      """SELECT m.provider,m.item_id,m.name,d.name FROM movies m """ +
                      _MOVIE_NAME_JOIN + " ORDER BY COALESCE(d.name,m.name)")]
        series = [{"provider_id": p, "id": ident, "name": custom or name, "original_name": name,
                   "display_name": custom or "", "mode": mode,
                   "seasons": json.loads(seasons), "episodes": json.loads(episodes)}
                  for p, ident, name, custom, mode, seasons, episodes in db.execute(
                      """SELECT s.provider,s.series_id,s.name,d.name,s.mode,s.seasons,s.episodes
                         FROM series_rules s """ + _SERIES_NAME_JOIN +
                      " ORDER BY COALESCE(d.name,s.name)")]
        backups = iptv_backup.all_links(db)
        pending = db.execute(f"""SELECT COUNT(*) FROM ({_SELECTED_SQL}) AS s
                                WHERE s.size IS NULL OR s.size <= 0"""
                             ).fetchone()[0]
        deliveries = {}
        for provider, kind, ident, error, count, checked in db.execute(f"""
                SELECT s.provider,s.kind,
                       CASE WHEN s.kind='movie' THEN s.item_id ELSE s.series_id END,
                       COALESCE(p.error,CASE WHEN s.size > 0 THEN 'unverified'
                                            ELSE 'pending' END),COUNT(*),MAX(p.checked)
                FROM ({_SELECTED_SQL}) s LEFT JOIN probes p
                  ON p.provider=s.provider AND p.kind=s.kind AND p.item_id=s.item_id
                GROUP BY 1,2,3,4"""):
            delivery = deliveries.setdefault((provider, kind, ident), {
                "total": 0, "ready": 0, "pending": 0, "unverified": 0,
                "failures": [], "checked": None})
            delivery["total"] += count
            if error == "pending":
                delivery["pending"] += count
            elif error == "unverified":
                delivery["unverified"] += count
            elif not error:
                delivery["ready"] += count
            else:
                delivery["failures"].append({"error": error, "count": count})
            if checked:
                delivery["checked"] = max(delivery["checked"] or 0, checked)
    for kind, titles in (("movie", movies), ("series", series)):
        for title in titles:
            backup = backups.get((kind, title["provider_id"], title["id"]))
            title["backup"] = providers.get(backup["provider"], {}).get("name", "") if backup else ""
    for movie in movies:
        movie["provider_name"] = providers.get(movie["provider_id"], {}).get("name", "")
        movie["delivery"] = deliveries.get((movie["provider_id"], "movie", movie["id"]))
    for show in series:
        show["provider_name"] = providers.get(show["provider_id"], {}).get("name", "")
        show["delivery"] = deliveries.get((show["provider_id"], "episode", show["id"]), {
            "total": 0, "ready": 0, "pending": 0, "unverified": 0,
            "failures": [], "checked": None})
    with _refresh_status_lock:
        status = dict(_refresh_status)
    with _slot_cond:
        active = len(_active_streams)
    return {
        "ok": True,
        "section_id": settings.get("section_id", ""),
        "max_streams": _stream_limit(),
        "active_streams": active,
        "pending_sizes": pending,
        "plexfs_path": PLEXFS_PREFIX,
        "movies": movies,
        "series": series,
        "folders": get_vod_folders(),
        "refresh": status,
        "providers": [{"id": p["id"], "name": p["name"]} for p in providers.values()],
    }


def has_selection():
    """Whether anything is selected in the current store, whatever the provider."""
    with closing(_db()) as db:
        return bool(db.execute("SELECT EXISTS(SELECT 1 FROM movies) OR EXISTS(SELECT 1 FROM series_rules) "
                               "OR EXISTS(SELECT 1 FROM episodes)").fetchone()[0])


def selected_titles(provider_ids, offset=0, limit=30):
    """Return a bounded page of selected titles for the supplied providers."""
    if not 0 <= offset <= 10000 or not 1 <= limit <= 100:
        raise ValueError("Invalid selection page")
    if not provider_ids:
        return {"items": [], "more": False, "truncated": False}
    placeholders = ",".join("?" for _ in provider_ids)
    with closing(_db()) as db:
        rows = db.execute(f"""
            SELECT provider, item_id, name, kind, mode, seasons FROM (
                SELECT m.provider, m.item_id, COALESCE(d.name,m.name) AS name,
                       'movies' AS kind, '' AS mode, '[]' AS seasons
                FROM movies m {_MOVIE_NAME_JOIN}
                UNION ALL
                SELECT s.provider, s.series_id, COALESCE(d.name,s.name),
                       'series', s.mode, s.seasons
                FROM series_rules s {_SERIES_NAME_JOIN}
            ) WHERE provider IN ({placeholders})
            ORDER BY name COLLATE NOCASE, provider, kind, item_id
            LIMIT ? OFFSET ?""", (*provider_ids, limit + 1, offset)).fetchall()
    items = [{"provider_id": provider, "id": item, "name": name, "kind": kind,
              "mode": mode, "seasons": json.loads(seasons)}
             for provider, item, name, kind, mode, seasons in rows[:limit]]
    more = len(rows) > limit
    return {"items": items, "more": more and offset + limit <= 10000,
            "truncated": more and offset + limit > 10000}


@extensions.route("POST", "/api/iptv/plex/settings")
def save_settings(req):
    global _max_streams
    section_id = req.data.get("section_id", "")
    max_streams = req.data.get("max_streams", _stream_limit())
    if not isinstance(section_id, str) or len(section_id) > 20:
        return {"ok": False, "error": "Invalid settings"}, 400
    if section_id and not section_id.isdecimal():
        return {"ok": False, "error": "Plex library ID must be numeric"}, 400
    if (isinstance(max_streams, bool) or not isinstance(max_streams, int) or
            not 1 <= max_streams <= MAX_STREAMS_LIMIT):
        return {"ok": False, "error": f"Concurrent streams must be 1–{MAX_STREAMS_LIMIT}"}, 400
    try:
        with closing(_db()) as db, db:
            db.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
                           (("section_id", section_id), ("max_streams", str(max_streams))))
        with _slot_cond:
            _max_streams = max_streams
            _slot_cond.notify_all()
        return {"ok": True}
    except (OSError, sqlite3.Error):
        log.error("IPTV Plex settings could not be saved")
        return {"ok": False, "error": "Could not save IPTV Plex settings"}, 500


@extensions.route("GET", "/api/iptv/plex/series")
def get_series(req):
    provider_id, series_id = req.arg("provider"), req.arg("id")
    if not _id(provider_id) or not _id(series_id):
        return {"ok": False, "error": "Invalid provider or series ID"}, 400
    provider = iptv.get_provider(provider_id)
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    with closing(_db()) as db:
        selected = db.execute(
            "SELECT 1 FROM series_rules WHERE provider=? AND series_id=?",
            (provider_id, series_id),
        ).fetchone()
    try:
        if not selected and not _series_catalog_name(provider_id, series_id):
            return {"ok": False, "error": "Series not found in imported catalogue"}, 404
    except central_catalog.CentralError as error:
        return error.response()
    try:
        return _series_response(provider_id, series_id, _load_series(provider, series_id))
    except (OSError, ValueError, UnicodeError, sqlite3.Error, http.client.HTTPException) as error:
        return _series_failure(provider_id, error, "Series details could not be loaded")


@extensions.route("POST", "/api/iptv/plex/movie")
def select_movie(req):
    provider_id, item_id, selected = (
        req.data.get("provider_id"), req.data.get("id"), req.data.get("selected"))
    if not _id(provider_id) or not _id(item_id) or not isinstance(selected, bool):
        return {"ok": False, "error": "Invalid movie selection"}, 400
    if selected and not iptv.get_provider(provider_id):
        return {"ok": False, "error": "Provider not found"}, 404
    try:
        if selected:
            central_catalog.ensure(provider_id, "movies", item_id)
        with closing(iptv_catalog._db()) as catalog:
            item = catalog.execute(
                """SELECT name,extension FROM items
                   WHERE provider=? AND kind='movies' AND item_id=?""",
                (provider_id, item_id),
            ).fetchone()
        if selected and not item:
            return {"ok": False, "error": "Movie not found in imported catalogue"}, 404
        if selected and not re.fullmatch(r"[A-Za-z0-9]{1,10}", item[1] or ""):
            return {"ok": False, "error": "Movie has no supported stream format"}, 409
        with closing(_db()) as db, db:
            if selected:
                if not db.execute("SELECT 1 FROM movies WHERE provider=? AND item_id=?",
                                  (provider_id, item_id)).fetchone():
                    for table in ("sizes", "probes"):
                        db.execute(f"DELETE FROM {table} WHERE provider=? AND kind='movie' AND item_id=?",
                                   (provider_id, item_id))
                db.execute("INSERT OR REPLACE INTO movies VALUES (?,?,?,?)",
                           (provider_id, item_id, item[0], item[1]))
                db.execute("""INSERT INTO vod_memberships
                    SELECT 'movies',?,? WHERE NOT EXISTS (
                      SELECT 1 FROM vod_memberships a JOIN vod_folders f ON f.id=a.folder_id
                      WHERE f.kind='movie' AND a.provider=? AND a.item_id=?)""",
                           (provider_id, item_id, provider_id, item_id))
            else:
                db.execute("DELETE FROM movies WHERE provider=? AND item_id=?",
                           (provider_id, item_id))
                for table in ("display_names", "gateway_ids", "backups"):
                    db.execute(f"DELETE FROM {table} WHERE provider=? AND kind='movie' AND item_id=?",
                               (provider_id, item_id))
                db.execute("""DELETE FROM vod_memberships WHERE provider=? AND item_id=?
                              AND folder_id IN (SELECT id FROM vod_folders WHERE kind='movie')""",
                           (provider_id, item_id))
        _selection_changed()
        return {"ok": True}
    except central_catalog.CentralError as error:
        return error.response()
    except (OSError, sqlite3.Error):
        log.error("IPTV movie selection could not be saved")
        return {"ok": False, "error": "Could not save movie selection"}, 500


MAX_DISPLAY_NAME = 200


@extensions.route("POST", "/api/iptv/plex/name")
def save_display_name(req):
    """Override the provider title of a selected movie or series; empty name resets it."""
    provider_id, item_id = req.data.get("provider_id"), req.data.get("id")
    kind, name = req.data.get("kind"), req.data.get("name", "")
    if not _id(provider_id) or not _id(item_id) or kind not in ("movie", "series"):
        return {"ok": False, "error": "Invalid display name request"}, 400
    if not isinstance(name, str):
        return {"ok": False, "error": "Display name must be text"}, 400
    name = " ".join(name.split())
    if len(name) > MAX_DISPLAY_NAME or any(ord(char) < 32 or char in "/\\" for char in name):
        return {"ok": False, "error": "Display name is too long or contains / or \\"}, 400
    table, column = ("movies", "item_id") if kind == "movie" else ("series_rules", "series_id")
    try:
        with closing(_db()) as db, db:
            row = db.execute(f"SELECT name FROM {table} WHERE provider=? AND {column}=?",
                             (provider_id, item_id)).fetchone()
            if not row:
                return {"ok": False, "error": "Only selected movies and series can be renamed"}, 404
            if not name or name == row[0]:
                db.execute("DELETE FROM display_names WHERE provider=? AND kind=? AND item_id=?",
                           (provider_id, kind, item_id))
                name = ""
            else:
                db.execute("INSERT OR REPLACE INTO display_names VALUES (?,?,?,?)",
                           (provider_id, kind, item_id, name))
    except (OSError, sqlite3.Error):
        log.error("IPTV display name could not be saved", extra={"component": "iptv"})
        return {"ok": False, "error": "Could not save display name"}, 500
    _selection_changed()
    return {"ok": True, "display_name": name, "name": name or row[0]}


@extensions.route("POST", "/api/iptv/plex/series")
def select_series(req):
    provider_id, series_id = req.data.get("provider_id"), req.data.get("id")
    mode, selected = req.data.get("mode"), req.data.get("selected", True)
    additive = req.data.get("additive", False)
    if (not _id(provider_id) or not _id(series_id) or not isinstance(selected, bool) or
            type(additive) is not bool or (additive and not selected) or
            (selected and mode not in ("all", "custom"))):
        return {"ok": False, "error": "Invalid series selection"}, 400
    provider = iptv.get_provider(provider_id)
    if selected and not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    if selected:
        with closing(_db()) as db:
            existing = db.execute(
                "SELECT 1 FROM series_rules WHERE provider=? AND series_id=?",
                (provider_id, series_id),
            ).fetchone()
        try:
            if not existing and not _series_catalog_name(provider_id, series_id):
                return {"ok": False, "error": "Series not found in imported catalogue"}, 404
        except central_catalog.CentralError as error:
            return error.response()
    try:
        if not selected:
            with closing(_db()) as db, db:
                db.execute("DELETE FROM series_rules WHERE provider=? AND series_id=?",
                           (provider_id, series_id))
                for table in ("display_names", "gateway_ids", "backups"):
                    db.execute(f"DELETE FROM {table} WHERE provider=? AND kind='series' AND item_id=?",
                               (provider_id, series_id))
                db.execute("DELETE FROM episodes WHERE provider=? AND series_id=?",
                           (provider_id, series_id))
                db.execute("""DELETE FROM vod_memberships WHERE provider=? AND item_id=?
                              AND folder_id IN (SELECT id FROM vod_folders WHERE kind='series')""",
                           (provider_id, series_id))
            _selection_changed()
            return {"ok": True}
        details = _load_series(provider, series_id)
        available_seasons = {episode["season"] for episode in details["episodes"]}
        all_episodes = {episode["id"]: episode for episode in details["episodes"]}
        seasons = req.data.get("seasons", []) if mode == "custom" else []
        episode_ids = req.data.get("episodes", []) if mode == "custom" else []
        if (not isinstance(seasons, list) or len(seasons) > 1000 or
                any(isinstance(v, bool) or not isinstance(v, int) or v not in available_seasons
                    for v in seasons) or len(set(seasons)) != len(seasons) or
                not isinstance(episode_ids, list) or len(episode_ids) > MAX_EPISODES or
                any(not _id(v) or v not in all_episodes for v in episode_ids) or
                len(set(episode_ids)) != len(episode_ids)):
            return {"ok": False, "error": "Invalid season or episode selection"}, 400
        with closing(_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            excluded_seasons, excluded_episodes = series_exclusions(db, provider_id, series_id)
            requested_seasons, requested_episodes = set(seasons), set(episode_ids)
            requested_all = mode == "all"
            if additive:
                rule = db.execute(
                    "SELECT mode,seasons,episodes FROM series_rules WHERE provider=? AND series_id=?",
                    (provider_id, series_id),
                ).fetchone()
                if rule and rule[0] == "all":
                    mode = "all"
                if rule and not requested_all:
                    seasons = sorted(set(seasons) | set(json.loads(rule[1])))
                    episode_ids = sorted(set(episode_ids) | set(json.loads(rule[2])))
            if mode == "all" and not additive:
                seasons, episode_ids = [], []
            if additive:
                if requested_all:
                    excluded_seasons, excluded_episodes = set(), set()
                    seasons, episode_ids = [], []
                else:
                    excluded_seasons -= requested_seasons
                    excluded_episodes -= requested_episodes | {
                        item["id"] for item in details["episodes"] if item["season"] in requested_seasons}
            chosen = [episode for episode in details["episodes"]
                      if _episode_selected(episode, mode, seasons, episode_ids,
                                           excluded_seasons, excluded_episodes)]
            previous = {row[0] for row in db.execute(
                "SELECT episode_id FROM episodes WHERE provider=? AND series_id=?",
                (provider_id, series_id))}
            db.execute("INSERT OR REPLACE INTO series_rules VALUES (?,?,?,?,?,?)",
                       (provider_id, series_id, details["name"], mode,
                        _json_text(seasons), _json_text(episode_ids)))
            store_series_exclusions(db, provider_id, series_id, excluded_seasons, excluded_episodes)
            db.execute("""INSERT INTO vod_memberships
                SELECT 'series',?,? WHERE NOT EXISTS (
                  SELECT 1 FROM vod_memberships a JOIN vod_folders f ON f.id=a.folder_id
                  WHERE f.kind='series' AND a.provider=? AND a.item_id=?)""",
                       (provider_id, series_id, provider_id, series_id))
            if not additive:
                db.execute("DELETE FROM episodes WHERE provider=? AND series_id=?",
                           (provider_id, series_id))
            for episode in chosen:
                if episode["extension"]:
                    if episode["id"] not in previous:
                        for table in ("sizes", "probes"):
                            db.execute(f"""DELETE FROM {table}
                                WHERE provider=? AND kind='episode' AND item_id=?""",
                                       (provider_id, episode["id"]))
                    db.execute("INSERT OR REPLACE INTO episodes VALUES (?,?,?,?,?,?,?)",
                               (provider_id, series_id, episode["id"], episode["name"],
                                episode["season"], episode["episode"], episode["extension"]))
        _selection_changed()
        return {"ok": True, "selected_episodes": sum(bool(item["extension"]) for item in chosen),
                "series": _series_response(provider_id, series_id, details)}
    except (OSError, ValueError, UnicodeError, sqlite3.Error, http.client.HTTPException) as error:
        return _series_failure(provider_id, error, "Could not load or save series selection")


_MOVIE_NAME_JOIN = """LEFT JOIN display_names d
      ON d.provider=m.provider AND d.kind='movie' AND d.item_id=m.item_id"""
_SERIES_NAME_JOIN = """LEFT JOIN display_names d
      ON d.provider=s.provider AND d.kind='series' AND d.item_id=s.series_id"""
_SELECTED_SQL = """
    SELECT 'movie' AS kind, m.provider, '' AS series_id, m.item_id, COALESCE(d.name,m.name),
           0 AS season, 0 AS episode, m.extension, z.size, z.mtime, z.checked
    FROM movies m """ + _MOVIE_NAME_JOIN + """ LEFT JOIN sizes z
      ON z.provider=m.provider AND z.kind='movie' AND z.item_id=m.item_id
    UNION ALL
    SELECT 'episode', e.provider, e.series_id, e.episode_id, e.name,
           e.season, e.episode, e.extension, z.size, z.mtime, z.checked
    FROM episodes e LEFT JOIN sizes z
      ON z.provider=e.provider AND z.kind='episode' AND z.item_id=e.episode_id"""


class _File:
    __slots__ = ("provider", "kind", "series_id", "item_id", "extension", "size", "mtime")

    def __init__(self, provider, kind, series_id, item_id, extension, size, mtime):
        self.provider, self.kind, self.series_id = provider, kind, series_id
        self.item_id, self.extension, self.size, self.mtime = item_id, extension, size, mtime


def _safe_name(value):
    clean = "".join(char if char.isalnum() or char in " ._()-" else "_"
                    for char in value).strip(" .")
    return (clean[:80].rstrip(" .") or "Untitled")


def _tag(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def _stream_limit():
    global _max_streams
    if _max_streams is None:
        try:
            value = int(_settings().get("max_streams", "1"))
        except (ValueError, OSError, sqlite3.Error):
            value = 1
        _max_streams = min(max(value, 1), MAX_STREAMS_LIMIT)
    return _max_streams


def _build_tree():
    """Directory tree of selected items whose size is known (dict = directory)."""
    providers = _providers()
    with closing(_db()) as db:
        rows = db.execute(_SELECTED_SQL + " ORDER BY 2,1,3,6,7,4").fetchall()
        shows = {(p, sid): name for p, sid, name in db.execute(
            "SELECT s.provider,s.series_id,COALESCE(d.name,s.name) FROM series_rules s " +
            _SERIES_NAME_JOIN)}
    root = {"Movies": {}, "TV": {}}
    count = 0
    for kind, provider_id, series_id, item_id, name, season, number, extension, size, mtime, _ in rows:
        if (provider_id not in providers or size is None or size <= 0 or
                not re.fullmatch(r"[A-Za-z0-9]{1,10}", extension or "")):
            continue
        count += 1
        if count > MAX_EXPORT_FILES:
            log.warning("IPTV Plex tree truncated at %d files", MAX_EXPORT_FILES,
                        extra={"component": "iptv"})
            break
        extension = extension.lower()
        entry = _File(provider_id, kind, series_id, item_id, extension, size, mtime)
        provider_tag, item_tag = _tag(provider_id), _tag(item_id)
        if kind == "movie":
            folder = f"{_safe_name(name)} [{provider_tag}-{item_tag}]"
            root["Movies"].setdefault(folder, {})[f"{folder}.{extension}"] = entry
        else:
            show = _safe_name(shows.get((provider_id, series_id), "Series"))
            season_dir = root["TV"].setdefault(f"{show} [{provider_tag}]", {}).setdefault(
                f"Season {season:02d}", {})
            season_dir[(f"{show} - S{season:02d}E{number:02d} - {_safe_name(name)} "
                        f"[{provider_tag}-{item_tag}].{extension}")] = entry
    return root


def _tree():
    with _tree_lock:
        cache = _tree_cache
        if (cache["tree"] is None or cache["built"] != cache["version"] or
                cache.get("data_dir") != iptv.DATA_DIR or
                time.monotonic() - cache.get("at", 0) > 60):
            version = cache["version"]
            cache.update(tree=_build_tree(), built=version, data_dir=iptv.DATA_DIR,
                         at=time.monotonic())
        return cache["tree"]


def _invalidate_tree():
    with _tree_lock:
        _tree_cache["version"] += 1


def _record_size(provider_id, kind, item_id, size):
    """Persist a known size (or a failed probe when ``size`` is None)."""
    now = int(time.time())
    with closing(_db()) as db, db:
        old = db.execute("SELECT size FROM sizes WHERE provider=? AND kind=? AND item_id=?",
                         (provider_id, kind, item_id)).fetchone()
        if size is None:
            db.execute("""INSERT INTO sizes VALUES (?,?,?,NULL,?,?)
                          ON CONFLICT(provider,kind,item_id) DO UPDATE SET checked=excluded.checked""",
                       (provider_id, kind, item_id, now, now))
            return False
        db.execute("""INSERT INTO sizes VALUES (?,?,?,?,?,?)
                      ON CONFLICT(provider,kind,item_id) DO UPDATE
                      SET size=excluded.size, checked=excluded.checked""",
                   (provider_id, kind, item_id, size, now, now))
    if not old or old[0] != size:
        _invalidate_tree()
        return True
    return False


def _size_from_response(response):
    if response.status == 206:
        match = re.fullmatch(r"bytes \d+-\d+/(\d+)", response.headers.get("Content-Range", ""))
        return int(match.group(1)) if match else None
    length = response.headers.get("Content-Length", "")
    return int(length) if response.status == 200 and length.isdecimal() else None


def _shutdown(connection):
    try:
        connection.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _acquire(key, connection, wait, provider=None):
    """Take a connection slot of ``provider``; never queue longer than ``wait`` seconds.

    A new reader of the same file pre-empts the older one: rclone/Plex seek by
    abandoning a range request and opening another, which must not be refused
    while the old connection drains under a one-connection provider limit.
    """
    deadline = time.monotonic() + wait
    token = object()
    with _slot_cond:
        while sum(provider is None or len(other) < 3 or other[0] == provider
                  for other, _ in _active_streams.values()) >= _stream_limit():
            for other_key, other_connection in list(_active_streams.values()):
                if other_key == key and other_connection is not None:
                    _shutdown(other_connection)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            _slot_cond.wait(remaining)
        _active_streams[token] = (key, connection)
    return token


def _release(token):
    with _slot_cond:
        _active_streams.pop(token, None)
        _slot_cond.notify_all()


def has_provider_activity():
    """Report local VOD connections and series refreshes."""
    with _slot_cond:
        active = bool(_active_streams)
    with _refresh_status_lock:
        return active or _refresh_status["running"]


def _send_simple(handler, method, status, message, headers=()):
    body = message.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/plain; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    for name, value in headers:
        handler.send_header(name, value)
    handler.send_header("Connection", "close")
    handler.end_headers()
    if method != "HEAD":
        handler.wfile.write(body)


def _send_file_head(handler, entry):
    handler.send_response(200)
    handler.send_header("Content-Type", _CONTENT_TYPES.get(entry.extension, "application/octet-stream"))
    handler.send_header("Content-Length", str(entry.size))
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Last-Modified", formatdate(entry.mtime, usegmt=True))
    handler.send_header("Connection", "close")
    handler.end_headers()


def describe_item(provider_id, kind, item_id, series_id=""):
    """Title for the usage report; episodes are grouped under their series.

    Returns ``{"id", "name", "episode"}`` from the selection, else the catalogue.
    """
    episode = ""
    with closing(_db()) as db:
        if kind == "episode":
            row = db.execute(
                "SELECT series_id,name,season,episode FROM episodes WHERE provider=? AND episode_id=?",
                (provider_id, item_id)).fetchone()
            if row:
                series_id = row[0]
                episode = f"S{row[2]:02d}E{row[3]:02d} – {row[1]}"
            if not series_id:
                return {"id": "episode-" + item_id, "name": "", "episode": ""}
            item_id = series_id
        name_kind, table, column, catalog_kind = (
            ("movie", "movies", "item_id", "movies") if kind == "movie"
            else ("series", "series_rules", "series_id", "series"))
        row = (db.execute("SELECT name FROM display_names WHERE provider=? AND kind=? AND item_id=?",
                          (provider_id, name_kind, item_id)).fetchone()
               or db.execute(f"SELECT name FROM {table} WHERE provider=? AND {column}=?",
                             (provider_id, item_id)).fetchone())
    if not row:
        with closing(iptv_catalog._db()) as catalog:
            row = catalog.execute(
                "SELECT name FROM items WHERE provider=? AND kind=? AND item_id=?",
                (provider_id, catalog_kind, item_id)).fetchone()
    return {"id": item_id, "name": row[0] if row else "", "episode": episode}


class _Refused(Exception):
    """One provider could not serve the file; nothing was sent to the client yet."""

    def __init__(self, status, message, headers=(), final=False):
        super().__init__(message)
        self.status, self.message, self.headers, self.final = status, message, headers, final


def _open_file(handler, entry, range_header, wait, peer):
    """Open one provider: (response, lease, slot token) or ``_Refused``."""
    from e2proxy import iptv_pool, iptv_route, iptv_stream

    provider = iptv.get_provider(entry.provider)
    if not provider:
        raise _Refused(404, "Not found")
    key, connection = (entry.provider, entry.kind, entry.item_id), handler.connection
    token = _acquire(key, connection, wait, entry.provider)
    if token is None:
        log.info("IPTV VOD stream refused: provider connection limit reached provider=%s",
                 entry.provider, extra={"component": "iptv"})
        raise _Refused(503, "IPTV VOD stream limit reached", (("Retry-After", "5"),))
    lease = None
    try:
        lease = iptv_pool.acquire(provider, ("vod",) + key, entry.kind, entry.item_id,
                                  consumer=iptv_pool.consumer_from(handler),
                                  wait=wait, cancel=lambda: _shutdown(connection))
        response = iptv_route.open_upstream(
            provider, entry.kind, entry.item_id, entry.extension,
            handler.headers.get("User-Agent", "e2proxy"), range_header,
            handler.client_address[0])
        lease.via = getattr(response, "peer_id", "")
        return response, lease, token
    except BaseException as error:
        if lease:
            lease.release()
        _release(token)
        if isinstance(error, iptv_pool.LimitReached):
            raise _Refused(503, str(error), (("Retry-After", "5"),)) from None
        if not isinstance(error, iptv_stream.StreamOpenError):
            raise
        iptv_pool.count(entry.provider, "provider_errors")
        status = error.status if error.status and 400 <= error.status < 600 else 502
        log.warning("IPTV VOD stream failed provider=%s kind=%s status=%s",
                    entry.provider, entry.kind, status, extra={"component": "iptv"})
        routed = isinstance(error, iptv_route.RouteError)
        raise _Refused(status, str(error) if routed else "IPTV stream unavailable",
                       () if not peer or routed else iptv_route.status_headers(error.status or 502),
                       final=status == 416) from None


def _reading(entry):
    with _slot_cond:
        return any(key == (entry.provider, entry.kind, entry.item_id)
                   for key, _ in _active_streams.values())


def _open_any(handler, entry, range_header, failover, peer):
    """Open the main provider or, when it refuses, the backup of this title.

    A seek must continue in the same file: another provider may only take over in the
    middle when its file has the same size.
    """
    from_start = not range_header or bool(re.fullmatch(r"bytes=0-\d*", range_header))
    client = handler.client_address[0]
    backup, size = iptv_backup.resolve(entry) if failover else (None, 0)
    current, current_size = iptv_backup.remembered(client, entry, from_start) if backup else (None, 0)
    candidates = [item for item in (entry, backup) if item]
    if backup and current == backup.provider:
        candidates.reverse()
    first = None
    for index, item in enumerate(candidates):
        last = index == len(candidates) - 1
        wait = (SLOT_GRACE_SECONDS if last or item.provider == current or _reading(item)
                else FAILOVER_WAIT_SECONDS)
        try:
            response, lease, token = _open_file(handler, item, range_header, wait, peer)
        except _Refused as error:
            first = first or error
            if error.final:
                break
            continue
        found = _size_from_response(response)
        problem = ""
        if not from_start and response.status == 200:
            # Forwarding the full body for an offset request would corrupt seeks.
            log.warning("IPTV VOD provider ignored Range provider=%s", item.provider,
                        extra={"component": "iptv"})
            problem = "Provider does not support byte ranges"
        elif item.provider != (current or entry.provider) and (not from_start or entry.size):
            if not found or found != (current_size or size):
                log.info("IPTV VOD backup not used, the file differs provider=%s", item.provider,
                         extra={"component": "iptv"})
                problem = "The backup connection has a different file"
        if problem:
            response.close()
            lease.release()
            _release(token)
            first = first or _Refused(502, problem)
            continue
        if backup:
            iptv_backup.remember(client, entry, item.provider, found)
            if item is backup and item.provider != current:
                log.info("IPTV VOD served by the backup connection kind=%s item=%s provider=%s",
                         entry.kind, entry.item_id, item.provider, extra={"component": "iptv"})
        return item, response, lease, token, found
    raise first


def _proxy_file(handler, entry, record=True, source="Plex (plexfs)", failover=True, title=None):
    """Stream one file with Range support; ``source=None`` serves a peer (no usage booking).

    ``title`` books the usage when ``entry`` is the file of a selected title elsewhere."""
    if not iptv.get_provider(entry.provider):
        _send_simple(handler, "GET", 404, "Not found")
        return
    range_header = handler.headers.get("Range")
    if range_header and (len(range_header) > 100 or range_header == "bytes=-" or
                         not re.fullmatch(r"bytes=\d*-\d*", range_header)):
        _send_simple(handler, "GET", 416, "Only a single byte range is supported",
                     (("Content-Range", f"bytes */{entry.size}"),) if entry.size else ())
        return
    from e2proxy import usage
    try:
        served, response, lease, token, size = _open_any(
            handler, entry, range_header, failover and source is not None, source is None)
    except _Refused as error:
        _send_simple(handler, "GET", error.status, error.message, error.headers)
        return
    session = None
    try:
        try:
            if record and served is entry and size is not None and size != entry.size:
                _record_size(entry.provider, entry.kind, entry.item_id, size)
            handler.send_response(response.status)
            handler.send_header("Content-Type",
                                _CONTENT_TYPES.get(served.extension, "application/octet-stream"))
            for header in ("Content-Length", "Content-Range"):
                value = response.headers.get(header)
                if value and "\r" not in value and "\n" not in value:
                    handler.send_header(header, value)
            handler.send_header("Accept-Ranges", "bytes")
            if entry.mtime:
                handler.send_header("Last-Modified", formatdate(entry.mtime, usegmt=True))
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Connection", "close")
            handler.end_headers()
            if source:
                title = title or entry
                session = usage.begin_vod(title.provider, title.kind, title.item_id, title.series_id,
                                          source=source, **usage.client_of(handler))
            while chunk := response.read1(64 * 1024):
                handler.wfile.write(chunk)
                if session:
                    usage.progress_vod(session, len(chunk))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except OSError as error:
            log.info("IPTV VOD client disconnected provider=%s error=%s",
                     served.provider, type(error).__name__, extra={"component": "iptv"})
        finally:
            response.close()
    finally:
        lease.release()
        _release(token)
        if session:
            usage.end_vod(session)


def _listing_html(url_path, directory):
    def stamp(node):
        if isinstance(node, _File):
            return node.mtime
        return max((stamp(child) for child in node.values()), default=0)

    title = html.escape(url_path)
    lines = ['<a href="../">../</a>'] if url_path != PLEXFS_PREFIX else []
    entries = sorted(directory.items(), key=lambda item: (isinstance(item[1], _File), item[0]))
    for name, node in entries:
        is_dir = isinstance(node, dict)
        label = name + ("/" if is_dir else "")
        href = urllib.parse.quote(name, safe="") + ("/" if is_dir else "")
        when = time.strftime("%d-%b-%Y %H:%M", time.gmtime(stamp(node)))
        size = "-" if is_dir else str(node.size)
        lines.append(f'<a href="{html.escape(href)}">{html.escape(label)}</a>'
                     f'{" " * max(1, 60 - len(label))}{when} {size:>19}')
    return (f"<html>\n<head><title>Index of {title}</title></head>\n<body>\n"
            f"<h1>Index of {title}</h1><hr><pre>" + "\n".join(lines) +
            "\n</pre><hr></body>\n</html>\n")


def serve_plexfs(handler, method, path):
    """GET/HEAD on the read-only virtual tree under ``/iptv/plexfs/``."""
    if path == PLEXFS_PREFIX.rstrip("/"):
        handler.send_response(301)
        handler.send_header("Location", PLEXFS_PREFIX)
        handler.send_header("Content-Length", "0")
        handler.send_header("Connection", "close")
        handler.end_headers()
        return
    relative = path[len(PLEXFS_PREFIX):]
    want_dir = relative == "" or relative.endswith("/")
    segments = [urllib.parse.unquote(part) for part in relative.split("/")]
    if want_dir:
        segments = segments[:-1]
    if any(part in ("", ".", "..") or "/" in part for part in segments):
        _send_simple(handler, method, 404, "Not found")
        return
    try:
        node = _tree()
    except (OSError, sqlite3.Error) as error:
        log.error("IPTV Plex tree unavailable: %s", type(error).__name__,
                  extra={"component": "iptv"})
        _send_simple(handler, method, 503, "IPTV Plex tree unavailable", (("Retry-After", "5"),))
        return
    for part in segments:
        if not isinstance(node, dict) or part not in node:
            _send_simple(handler, method, 404, "Not found")
            return
        node = node[part]
    if isinstance(node, dict):
        if not want_dir:
            handler.send_response(301)
            handler.send_header("Location", path + "/")
            handler.send_header("Content-Length", "0")
            handler.send_header("Connection", "close")
            handler.end_headers()
            return
        body = _listing_html(path, node).encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "close")
        handler.end_headers()
        if method != "HEAD":
            handler.wfile.write(body)
        return
    if want_dir:
        _send_simple(handler, method, 404, "Not found")
    elif method == "HEAD":
        _send_file_head(handler, node)  # from the size cache, no provider connection
    else:
        _proxy_file(handler, node)


def serve_preview(handler, params):
    """Stream one catalogue movie or episode to the WebUI player, selected or not.

    Shares the provider connection limit with Plex; never records sizes or probes.
    """
    def arg(name):
        return (params.get(name) or [""])[0]

    provider_id, kind, item_id = arg("provider"), arg("kind"), arg("id")
    extension = arg("ext").lower()
    if not _id(provider_id) or not _id(item_id) or kind not in ("movie", "episode"):
        _send_simple(handler, "GET", 400, "Invalid preview request")
        return
    if kind == "movie":
        try:
            try:
                central_catalog.ensure(provider_id, "movies", item_id)
            except central_catalog.CentralError:
                pass  # a selected movie is still known locally
            with closing(iptv_catalog._db()) as catalog:
                row = catalog.execute(
                    "SELECT extension FROM items WHERE provider=? AND kind='movies' AND item_id=?",
                    (provider_id, item_id)).fetchone()
            if not row:
                with closing(_db()) as db:
                    row = db.execute("SELECT extension FROM movies WHERE provider=? AND item_id=?",
                                     (provider_id, item_id)).fetchone()
        except (OSError, sqlite3.Error):
            row = None
        extension = (row[0] or "").lower() if row else ""
    if not re.fullmatch(r"[a-z0-9]{1,10}", extension):
        _send_simple(handler, "GET", 404, "No supported stream format")
        return
    series_id = arg("series") if _id(arg("series")) else ""
    _proxy_file(handler, _File(provider_id, kind, series_id, item_id, extension, 0, 0),
                record=False, source="WebUI preview", failover=False)


def _record_probe(provider_id, kind, item_id, error):
    with closing(_db()) as db, db:
        db.execute("INSERT OR REPLACE INTO probes VALUES (?,?,?,?,?)",
                   (provider_id, kind, item_id, error, int(time.time())))


def _probe_one(provider, kind, item_id, extension):
    """Learn one file size with a ``bytes=0-0`` request.

    Returns None when no local slot is free, otherwise whether the provider answered.
    """
    token = _acquire((provider["id"], "probe", item_id), None, 0, provider["id"])
    if token is None:
        return None
    from e2proxy import iptv_pool, iptv_route, iptv_stream
    try:
        lease = iptv_pool.acquire(provider, ("probe",), "probe", item_id, wait=0)
    except iptv_pool.LimitReached:
        _release(token)
        return None
    size = None
    failure = ""
    try:
        response = iptv_route.open_upstream(provider, kind, item_id, extension.lower(),
                                            "e2proxy", "bytes=0-0")
        try:
            if not response.read(1):
                failure = "empty"
            else:
                size = _size_from_response(response)
                if size is None or size <= 0:
                    size = None
                    failure = "size"
        finally:
            response.close()
    except iptv_route.RouteError:
        return False  # says nothing about the file: skip the provider now, no backoff
    except (iptv_stream.StreamOpenError, OSError, http.client.HTTPException) as error:
        failure = (f"HTTP {error.status}" if isinstance(error, iptv_stream.StreamOpenError)
                   and error.status else "connection")
    finally:
        lease.release()
        _release(token)
    _record_size(provider["id"], kind, item_id, size)
    _record_probe(provider["id"], kind, item_id, failure)
    if failure:
        log.info("IPTV VOD delivery probe failed provider=%s kind=%s item=%s error=%s",
                 provider["id"], kind, item_id, failure, extra={"component": "iptv"})
    return size is not None


def _probe_pending():
    """Probe selected files of unknown size; returns how many became visible."""
    found = 0
    refused = set()  # providers that refused a probe this round (e.g. account connection in use)
    while True:
        providers = _providers()
        with closing(_db()) as db:
            rows = [row for row in db.execute(
                f"""SELECT kind,provider,item_id,extension FROM ({_SELECTED_SQL}) AS s
                    WHERE (s.size IS NULL OR s.size <= 0) AND (s.checked IS NULL OR s.checked <
                          ? - MAX(?, MIN(?, s.checked - s.mtime)))
                    ORDER BY s.checked IS NOT NULL, s.checked""",
                (int(time.time()), PROBE_RETRY_SECONDS, PROBE_MAX_RETRY_SECONDS))
                if row[1] not in refused][:50]
        if not rows:
            return found
        for kind, provider_id, item_id, extension in rows:
            if provider_id in refused:
                continue
            provider = providers.get(provider_id)
            if not provider or not re.fullmatch(r"[A-Za-z0-9]{1,10}", extension or ""):
                _record_size(provider_id, kind, item_id, None)
                _record_probe(provider_id, kind, item_id, "provider" if not provider else "format")
                continue
            answered = _probe_one(provider, kind, item_id, extension)
            if answered is None:
                refused.add(provider_id)  # playback takes priority; the next wake retries
                continue
            if answered:
                found += 1
            else:
                # One refusal per round and provider: never hammer a full account.
                refused.add(provider_id)
            time.sleep(0.2)


def _probe_loop():
    while True:
        _probe_wake.wait(PROBE_RETRY_SECONDS)
        _probe_wake.clear()
        try:
            if _probe_pending():
                _notify_plex(_settings())
        except (OSError, sqlite3.Error) as error:
            log.warning("IPTV VOD size probing failed: %s", type(error).__name__,
                        extra={"component": "iptv"})
            time.sleep(60)


def _selection_changed():
    if not _store.get():  # user lists are not part of the Plex tree
        _invalidate_tree()
        _probe_wake.set()
        threading.Thread(target=lambda: _notify_plex(_settings()), name="iptv-plex-notify",
                         daemon=True).start()
    if _store.get():  # a person just changed their own list: push it to Jellyfin almost at once
        jellyfin_sync.notify(3)
    else:
        jellyfin_sync.notify()
    central_catalog.schedule()


def _notify_plex(settings):
    section_id = settings.get("section_id", "")
    if not section_id:
        return
    try:
        from e2proxy.recordings import get_recordings_config
        from e2proxy.plex import _plex_refresh
        recording = get_recordings_config()
        if recording.get("plex_url") and recording.get("plex_token"):
            _plex_refresh({"plex_url": recording["plex_url"],
                           "plex_token": recording["plex_token"],
                           "plex_section": section_id})
    except (OSError, ValueError, sqlite3.Error) as error:
        log.warning("Targeted Plex library refresh failed: %s", type(error).__name__,
                    extra={"component": "iptv"})


_LEGACY_STRM = re.compile(r".+ \[[0-9a-f]{8}-[0-9a-f]{8}\]\.strm")


def _cleanup_legacy_export():
    """Remove the ``.strm`` files and empty folders written by e2proxy ≤ 6.10."""
    output = os.path.join(iptv.DATA_DIR, "iptv_plex")
    if not os.path.isdir(output) or os.path.islink(output):
        return 0
    removed = 0
    for directory, _subdirs, files in os.walk(output, topdown=False):
        for filename in files:
            path = os.path.join(directory, filename)
            if os.path.islink(path):
                continue
            if filename.startswith(".iptv-vod-"):
                os.unlink(path)
                continue
            if not _LEGACY_STRM.fullmatch(filename):
                continue
            with open(path, "rb") as file:
                content = file.read(2049)
            if re.fullmatch(rb"https?://[^\s]+/iptv/vod/[^\s]+\n", content):
                os.unlink(path)
                removed += 1
        try:
            os.rmdir(directory)  # only succeeds when empty
        except OSError:
            pass
    with closing(_db()) as db, db:
        db.execute("DELETE FROM settings WHERE key='base_url'")
    if removed:
        log.info("Removed %d legacy IPTV .strm files", removed, extra={"component": "iptv"})
    return removed


def _refresh_series(provider, series_id):
    """Load a selected series again and add episodes its rule now covers."""
    iptv_backup.refresh(provider["id"], series_id)
    details = _load_series(provider, series_id)
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        rule = db.execute("""SELECT mode,seasons,episodes FROM series_rules
                             WHERE provider=? AND series_id=?""",
                          (provider["id"], series_id)).fetchone()
        if not rule:
            return
        prune_series_exclusions(db, provider["id"], series_id)
        seasons, episode_ids = json.loads(rule[1]), json.loads(rule[2])
        excluded_seasons, excluded_episodes = series_exclusions(db, provider["id"], series_id)
        chosen = [item for item in details["episodes"]
                  if _episode_selected(item, rule[0], seasons, episode_ids, excluded_seasons, excluded_episodes)]
        db.execute("UPDATE series_rules SET name=? WHERE provider=? AND series_id=?",
                   (details["name"], provider["id"], series_id))
        for item in chosen:
            if item["extension"]:
                db.execute("INSERT OR REPLACE INTO episodes VALUES (?,?,?,?,?,?,?)",
                           (provider["id"], series_id, item["id"], item["name"],
                            item["season"], item["episode"], item["extension"]))


def load_synced_series(pairs):
    """Fetch the episodes of series selected on another node (background, one by one)."""
    store = _store.get()  # threads do not inherit the caller's selection database

    def run():
        with use_store(store):
            load()

    def load():
        providers = _providers()
        for provider_id, series_id in pairs:
            try:
                if provider_id in providers:
                    _refresh_series(providers[provider_id], series_id)
            except (OSError, ValueError, UnicodeError, sqlite3.Error) as error:
                log.warning("Synced IPTV series not loaded yet provider=%s error=%s",
                            provider_id, type(error).__name__, extra={"component": "iptv"})
        _selection_changed()

    threading.Thread(target=run, name="iptv-vod-sync", daemon=True).start()


def _series_rules(provider_id=None):
    """(store, provider, series) of all selected series, shared list first.

    ``provider_id`` narrows the shared list (the gateway's provider); user lists use
    their own providers and are always complete.
    """
    rules = []
    for store in [None, *user_stores()]:
        query, values = "SELECT provider,series_id FROM series_rules", ()
        if provider_id is not None and not store:
            query, values = query + " WHERE provider=?", (provider_id,)
        with use_store(store), closing(_db()) as db:
            rules += [(store, *row) for row in db.execute(query + " ORDER BY provider,series_id", values)]
    return rules


@extensions.route("POST", "/api/iptv/plex/refresh")
def refresh_selected(req, provider_id=None):
    if not _refresh_lock.acquire(blocking=False):
        return {"ok": False, "error": "Refresh already running"}, 409
    try:
        rules = _series_rules(provider_id)
    except Exception:
        _refresh_lock.release()
        raise
    with _refresh_status_lock:
        _refresh_status.update(running=True, done=0, total=len(rules), errors=0)

    def run():
        try:
            providers = _providers()
            for store, provider_id, series_id in rules:
                try:
                    provider = providers.get(provider_id)
                    if not provider:
                        raise ValueError("provider_missing")
                    if store and not os.path.exists(os.path.join(iptv.DATA_DIR, store)):
                        continue  # the user was removed meanwhile
                    with use_store(store):
                        _refresh_series(provider, series_id)
                except (OSError, ValueError, UnicodeError, sqlite3.Error) as error:
                    with _refresh_status_lock:
                        _refresh_status["errors"] += 1
                    log.warning("IPTV selected series refresh failed provider=%s error=%s",
                                provider_id, type(error).__name__, extra={"component": "iptv"})
                finally:
                    with _refresh_status_lock:
                        _refresh_status["done"] += 1
            _selection_changed()
        except Exception as error:
            with _refresh_status_lock:
                _refresh_status["errors"] += 1
            log.error("IPTV selected series refresh failed: %s", type(error).__name__,
                      extra={"component": "iptv"})
        finally:
            with _refresh_status_lock:
                _refresh_status["running"] = False
                _refresh_status["last_run"] = int(time.time())
            _refresh_lock.release()

    try:
        threading.Thread(target=run, name="iptv-plex-refresh", daemon=True).start()
    except Exception:
        with _refresh_status_lock:
            _refresh_status["running"] = False
        _refresh_lock.release()
        raise
    return {"ok": True, "total": len(rules)}


def _daily_refresh():
    while True:
        time.sleep(24 * 60 * 60)
        result = refresh_selected(None)
        if isinstance(result, tuple) and result[1] == 409:
            log.info("IPTV daily refresh skipped; previous refresh still running",
                     extra={"component": "iptv"})


def _refresh_xtream_series():
    from e2proxy import xtream_config

    settings = xtream_config.get_settings()
    if not settings.get("enabled"):
        return
    provider_id = settings.get("provider_id")
    if not _id(provider_id):
        log.warning("IPTV hourly Xtream refresh skipped; invalid provider", extra={"component": "iptv"})
        return
    result = refresh_selected(None, provider_id=provider_id)
    if isinstance(result, tuple) and result[1] == 409:
        log.info("IPTV hourly Xtream refresh skipped; previous refresh still running",
                 extra={"component": "iptv"})


def _hourly_refresh():
    while True:
        time.sleep(60 * 60)
        from e2proxy import iptv_access, iptv_adopt

        for step in (iptv_adopt.reconcile, iptv_access.check_planned, central_catalog.schedule,
                     _refresh_xtream_series):
            try:
                step()
            except Exception as error:
                log.error("IPTV hourly %s failed: %s", step.__name__, type(error).__name__,
                          extra={"component": "iptv"})


def _startup():
    try:
        _cleanup_legacy_export()
    except (OSError, sqlite3.Error) as error:
        log.warning("Legacy IPTV .strm cleanup failed: %s", type(error).__name__,
                    extra={"component": "iptv"})
    _probe_wake.set()
    _probe_loop()


def _start():
    from e2proxy import node
    if not node.has_iptv():
        log.info("IPTV VOD background jobs disabled (node role %s)", node.role(),
                 extra={"component": "node"})
        return
    threading.Thread(target=_daily_refresh, name="iptv-plex-daily", daemon=True).start()
    threading.Thread(target=_hourly_refresh, name="iptv-xtream-hourly", daemon=True).start()
    threading.Thread(target=_startup, name="iptv-plex-sizes", daemon=True).start()


extensions.register(extensions.Extension(name="iptv_vod", start=_start))
