"""Backup connection of selected movies and series.

A title keeps its main provider and its exported identity. The backup names the same
title at another provider and is only opened when the main one refuses or is full.
Episodes are matched by season and number; their table is local and refilled from the
provider, only the link itself is synced.
"""
import json
import re
import sqlite3
import threading
import time
from contextlib import closing

from e2proxy import extensions, iptv
from e2proxy.logs import log

STICKY_SECONDS = 6 * 3600   # a paused film goes on with the file it started with
RESTART_SECONDS = 60        # after that, starting again prefers the main provider
MAX_VIEWERS = 500
_ID = re.compile(r"[A-Za-z0-9._-]{1,100}")
_lock = threading.Lock()
_viewers = {}


def create_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS backups (
        provider TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL, backup TEXT NOT NULL,
        PRIMARY KEY(provider,kind,item_id))""")
    # Not in ``episodes``: everything there is exported as a selected episode.
    db.execute("""CREATE TABLE IF NOT EXISTS backup_episodes (
        provider TEXT NOT NULL, series_id TEXT NOT NULL, season INTEGER NOT NULL,
        episode INTEGER NOT NULL, episode_id TEXT NOT NULL, extension TEXT NOT NULL,
        PRIMARY KEY(provider,series_id,season,episode))""")


def valid(kind, value):
    fields = {"provider", "id", "extension"} if kind == "movie" else {"provider", "id"}
    return (isinstance(value, dict) and set(value) == fields
            and all(isinstance(value[key], str) and bool(_ID.fullmatch(value[key]))
                    for key in ("provider", "id"))
            and (kind != "movie" or isinstance(value["extension"], str)
                 and bool(re.fullmatch(r"[A-Za-z0-9]{1,10}", value["extension"]))))


def get(db, kind, provider_id, item_id):
    row = db.execute("SELECT backup FROM backups WHERE provider=? AND kind=? AND item_id=?",
                     (provider_id, kind, item_id)).fetchone()
    return json.loads(row[0]) if row else None


def all_links(db):
    """{(kind, provider, item id): backup}"""
    return {tuple(row[:3]): json.loads(row[3])
            for row in db.execute("SELECT kind,provider,item_id,backup FROM backups")}


def put(db, kind, provider_id, item_id, value):
    """Set or (``value`` empty) remove the backup; True when it changed."""
    if value and value["provider"] == provider_id:
        value = None  # the same account cannot stand in for itself
    if get(db, kind, provider_id, item_id) == (value or None):
        return False
    db.execute("DELETE FROM backups WHERE provider=? AND kind=? AND item_id=?",
               (provider_id, kind, item_id))
    if value:
        db.execute("INSERT INTO backups VALUES (?,?,?,?)",
                   (provider_id, kind, item_id, json.dumps(value, sort_keys=True, separators=(",", ":"))))
    return True


def put_episodes(db, provider_id, series_id, episodes):
    db.execute("DELETE FROM backup_episodes WHERE provider=? AND series_id=?", (provider_id, series_id))
    db.executemany("INSERT OR IGNORE INTO backup_episodes VALUES (?,?,?,?,?,?)",
                   [(provider_id, series_id, e["season"], e["episode"], e["id"], e["extension"])
                    for e in episodes if e["extension"]])


def move(db, kind, source, target, keep=None):
    """The title moves from ``source`` to ``target`` (provider, id); ``keep`` is its new backup."""
    value = keep or get(db, kind, *source)
    put(db, kind, *source, None)
    if value and not get(db, kind, *target):
        put(db, kind, *target, value)


def rename_provider(db, source_id, target_id):
    """A renewal: the same titles continue under another provider entry."""
    for table in ("backups", "backup_episodes"):
        db.execute(f"UPDATE OR IGNORE {table} SET provider=? WHERE provider=?", (target_id, source_id))
        db.execute(f"DELETE FROM {table} WHERE provider=?", (source_id,))
    for (kind, provider_id, item_id), value in all_links(db).items():
        if value["provider"] in (source_id, target_id):  # drops a link to the title's own account
            put(db, kind, provider_id, item_id, {**value, "provider": target_id})


def refresh(provider_id, series_id):
    """Load the episodes of a series backup again; the old list stays if that fails."""
    from e2proxy import iptv_vod

    with closing(iptv_vod._db()) as db:
        value = get(db, "series", provider_id, series_id)
    provider = iptv.get_provider(value["provider"]) if value else None
    if not provider:
        return
    try:
        details = iptv_vod._load_series(provider, value["id"])
        with closing(iptv_vod._db()) as db, db:
            put_episodes(db, value["provider"], value["id"], details["episodes"])
    except (OSError, ValueError, UnicodeError, sqlite3.Error) as error:
        log.warning("IPTV backup series not refreshed provider=%s error=%s", value["provider"],
                    type(error).__name__, extra={"component": "iptv"})


def _series_of(db, entry):
    return db.execute("""SELECT series_id,season,episode FROM episodes
                         WHERE provider=? AND episode_id=? AND (?='' OR series_id=?)""",
                      (entry.provider, entry.item_id, entry.series_id, entry.series_id)).fetchone()


def resolve(entry):
    """(backup file or None, known size of the main file) for a movie or episode."""
    try:
        return _resolve(entry)
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("IPTV backup lookup failed: %s", type(error).__name__, extra={"component": "iptv"})
        return None, 0


def _resolve(entry):
    from e2proxy import iptv_vod

    with closing(iptv_vod._db()) as db:
        if entry.kind == "movie":
            value = get(db, "movie", entry.provider, entry.item_id)
            found = value and (value["id"], value["extension"])
        else:
            row = _series_of(db, entry)
            value = row and get(db, "series", entry.provider, row[0])
            found = value and db.execute(
                """SELECT episode_id,extension FROM backup_episodes
                   WHERE provider=? AND series_id=? AND season=? AND episode=?""",
                (value["provider"], value["id"], row[1], row[2])).fetchone()
        if not found or not iptv.get_provider(value["provider"]):
            return None, 0
        size = db.execute("SELECT size FROM sizes WHERE provider=? AND kind=? AND item_id=?",
                          (entry.provider, entry.kind, entry.item_id)).fetchone()
    backup = iptv_vod._File(value["provider"], entry.kind,
                            value["id"] if entry.kind == "episode" else "",
                            found[0], found[1].lower(), 0, 0)
    return backup, entry.size or (size[0] if size and size[0] else 0)


def at_provider(entry, provider_id):
    """The same title at ``provider_id`` when a backup link names it, in either direction.

    Links belong to the shared selection, the entry may come from a user's own one.
    """
    from e2proxy import iptv_vod

    if not iptv.get_provider(provider_id):
        return None
    try:
        kind, item_id, place = "movie", entry.item_id, None
        if entry.kind != "movie":
            with closing(iptv_vod._db()) as db:
                row = _series_of(db, entry)
            if not row:
                return None
            kind, item_id, place = "series", row[0], (row[1], row[2])
        with closing(iptv_vod._db(shared=True)) as db:
            value = get(db, kind, entry.provider, item_id)
            if value and value["provider"] == provider_id:
                target, table = value["id"], "backup_episodes"
                found = (target, value["extension"]) if kind == "movie" else None
            else:
                target = next((key[2] for key, link in all_links(db).items()
                               if key[:2] == (kind, provider_id)
                               and (link["provider"], link["id"]) == (entry.provider, item_id)), None)
                if target is None:
                    return None
                table = "episodes"
                found = db.execute("SELECT item_id,extension FROM movies WHERE provider=? AND item_id=?",
                                   (provider_id, target)).fetchone() if kind == "movie" else None
            if place:
                found = db.execute(f"""SELECT episode_id,extension FROM {table}
                                       WHERE provider=? AND series_id=? AND season=? AND episode=?""",
                                   (provider_id, target, *place)).fetchone()
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("IPTV backup lookup failed: %s", type(error).__name__, extra={"component": "iptv"})
        return None
    return found and iptv_vod._File(provider_id, entry.kind, target if place else "",
                                    found[0], found[1].lower(), 0, 0)


def remembered(client, entry, from_start):
    """(provider, size) of the file this client was reading, if it still counts."""
    now = time.monotonic()
    with _lock:
        seen = _viewers.get((client, entry.provider, entry.kind, entry.item_id))
        if seen and now - seen[2] < (RESTART_SECONDS if from_start else STICKY_SECONDS):
            return seen[0], seen[1]
    return None, 0


def remember(client, entry, provider_id, size):
    now = time.monotonic()
    with _lock:
        key = (client, entry.provider, entry.kind, entry.item_id)
        _viewers.pop(key, None)
        _viewers[key] = (provider_id, size or 0, now)
        while len(_viewers) > MAX_VIEWERS:
            _viewers.pop(next(iter(_viewers)))


@extensions.route("POST", "/api/iptv/plex/backup")
def remove_api(req):
    """Remove the backup connection of one title."""
    from e2proxy import iptv_vod

    provider_id, item_id, kind = (req.data.get(key) for key in ("provider_id", "id", "kind"))
    if kind not in ("movie", "series") or not all(
            isinstance(value, str) and _ID.fullmatch(value) for value in (provider_id, item_id)):
        return {"ok": False, "error": "Invalid backup request"}, 400
    try:
        with closing(iptv_vod._db()) as db, db:
            changed = put(db, kind, provider_id, item_id, None)
    except (OSError, sqlite3.Error):
        log.error("IPTV backup connection could not be removed", extra={"component": "iptv"})
        return {"ok": False, "error": "Could not remove the backup connection"}, 500
    if changed:
        iptv_vod._selection_changed()
    return {"ok": True, "removed": changed}
