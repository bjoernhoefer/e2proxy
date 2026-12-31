"""Find selected entries again in another provider, then move them or link a backup.

Only what is already selected (favorites, movies, series) is compared, never the
complete catalogues. Nothing is matched automatically: the page preselects unique
hits, the user decides, and one backup is made before anything changes.
"""
import copy
import json
import sqlite3
import threading
import time
from contextlib import closing

from e2proxy import (
    extensions, favorites, iptv, iptv_adopt, iptv_backup, iptv_catalog, iptv_undo, source_policy,
)
from e2proxy.central_catalog import CentralError
from e2proxy.iptv_adopt import AdoptError
from e2proxy.logs import log

MAX_ENTRIES = 5000
MAX_ITEMS = 1000
SERIES_SECONDS = 90
KINDS = ("live", "movies", "series")
# replace: move, reserve: move and keep the old one as backup, add: only link the new one as backup
ACTIONS = ("replace", "reserve", "add")


def find(source_id, target_id):
    """Rows for every selected entry of ``source_id`` with its candidates in ``target_id``."""
    from e2proxy import iptv_vod

    selected = iptv_adopt._selected(source_id)
    names = {}
    for favorite in favorites.get_favorites():
        for ref in favorites.source_refs(favorite):
            names.setdefault(ref, favorite)
    with closing(iptv_vod._db()) as db:
        backups = iptv_backup.all_links(db)
    rows = []
    for kind, ident, name in selected[:MAX_ENTRIES]:
        favorite = names.get(f"iptv:{source_id}:{ident}") if kind == "live" else None
        row = {"kind": kind, "id": ident, "name": name or (favorite or {}).get("name", "") or ident}
        if favorite:
            row["channel"] = favorite.get("name", "")
            prefix = f"iptv:{target_id}:"
            row["linked"] = [ref[len(prefix):] for ref in favorites.source_refs(favorite)
                             if ref.startswith(prefix)]
        if kind != "live":
            link = backups.get((iptv_undo._VOD[kind], source_id, ident))
            row["linked"] = [link["id"]] if link and link["provider"] == target_id else []
        rows.append(row)
    found = iptv_catalog.match_items(target_id, {
        kind: [[row["id"], row["name"]] for row in rows if row["kind"] == kind] for kind in KINDS})
    for row in rows:
        row.update(found[row["kind"]][row["id"]])
        row["preselect"] = (row["candidates"][0]["id"]
                            if row["count"] == 1 and row["match"] in ("id", "name")
                            and not row.get("linked") else "")
    return {"items": rows, "truncated": len(selected) > MAX_ENTRIES}


def _checked_items(data):
    items = data.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise AdoptError(f"Choose 1 to {MAX_ITEMS} entries")
    seen, result = set(), {kind: {} for kind in KINDS}
    for item in items:
        kind = item.get("kind") if isinstance(item, dict) else None
        old, new = (item.get("id"), item.get("new_id")) if kind in KINDS else (None, None)
        if not all(isinstance(v, str) and source_policy.valid_id(v) for v in (old, new)):
            raise AdoptError("Invalid entry")
        if (kind, old) in seen:
            raise AdoptError("An entry was chosen twice")
        seen.add((kind, old))
        result[kind][old] = new
    return result


def _add_source(favorite, refs):
    known = {(b["ref"], b.get("node_id", ""), b.get("receiver", ""))
             for b in source_policy.bindings(favorite)}
    favorite["source_bindings"] = [*source_policy.bindings(favorite), *(
        {"source_id": source_policy.source_id(ref), "ref": ref, "node_id": "", "receiver": ""}
        for ref in refs if (ref, "", "") not in known)]
    favorite["sources"] = [ref for ref in dict.fromkeys([*favorite.get("sources", []), *refs])
                           if ref != favorite["ref"]]


def move_channels(channels, source_id, target_id, chosen, action):
    """New channel list, changed count and names skipped because the source is used elsewhere."""
    old_ref = {f"iptv:{source_id}:{old}": f"iptv:{target_id}:{new}" for old, new in chosen.items()}
    if action == "add":
        result, changed, skipped = copy.deepcopy(channels), 0, []
        owner = {ref: fav["ref"] for fav in channels for ref in favorites.source_refs(fav)}
        for favorite in result:
            refs = [old_ref[ref] for ref in favorites.source_refs(favorite) if ref in old_ref]
            free = [ref for ref in refs if owner.get(ref, favorite["ref"]) == favorite["ref"]]
            if len(free) < len(refs):
                skipped.append(favorite.get("name", ""))
            if free:
                _add_source(favorite, free)
                owner.update(dict.fromkeys(free, favorite["ref"]))
                changed += 1
        return result, changed, skipped
    result, changed = iptv_adopt.move_favorites(channels, lambda ref: old_ref.get(ref, ref))
    if action == "reserve":
        for favorite in result:
            reserve = [ref for ref in favorite.get("legacy_refs", [])
                       if ref in old_ref and old_ref[ref] in favorites.source_refs(favorite)]
            if reserve:
                _add_source(favorite, reserve)
    return result, changed, []


def _load_new_series(target, chosen):
    """Series details of the new provider, loaded before anything changes (bounded)."""
    from e2proxy import iptv_vod

    details, failed, deadline = {}, [], time.monotonic() + SERIES_SECONDS
    for new in dict.fromkeys(chosen.values()):
        if time.monotonic() > deadline:
            failed.append(new)
            continue
        try:
            details[new] = iptv_vod._load_series(target, new)
        except (OSError, ValueError, UnicodeError, sqlite3.Error) as error:
            log.warning("IPTV duplicates: series details failed provider=%s error=%s",
                        target["id"], type(error).__name__, extra={"component": "iptv"})
            failed.append(new)
    return details, failed


def _move_memberships(db, kind, source_id, old, target_id, new):
    """Folders and the user's own title follow; an existing own title wins."""
    folders = [row[0] for row in db.execute(
        """SELECT m.folder_id FROM vod_memberships m JOIN vod_folders f ON f.id=m.folder_id
           WHERE f.kind=? AND m.provider=? AND m.item_id=?""", (kind, source_id, old))]
    db.executemany("INSERT OR IGNORE INTO vod_memberships VALUES (?,?,?)",
                   [(folder, target_id, new) for folder in folders])
    db.executemany("DELETE FROM vod_memberships WHERE folder_id=? AND provider=? AND item_id=?",
                   [(folder, source_id, old) for folder in folders])
    db.execute("""UPDATE OR IGNORE display_names SET provider=?,item_id=?
                  WHERE provider=? AND kind=? AND item_id=?""", (target_id, new, source_id, kind, old))
    db.execute("DELETE FROM display_names WHERE provider=? AND kind=? AND item_id=?",
               (source_id, kind, old))


def _link_backups(db, source_id, target_id, chosen, catalogue, details):
    """The titles stay where they are; the new provider becomes their backup connection."""
    movies, series, lost, kept = 0, 0, 0, 0
    for old, new in chosen["movies"].items():
        if db.execute("SELECT 1 FROM movies WHERE provider=? AND item_id=?", (source_id, old)).fetchone():
            movies += iptv_backup.put(db, "movie", source_id, old, {
                "provider": target_id, "id": new, "extension": catalogue[new][1]})
    for old, new in chosen["series"].items():
        numbers = db.execute("SELECT season,episode FROM episodes WHERE provider=? AND series_id=?",
                             (source_id, old)).fetchall()
        if new not in details or not numbers:
            continue
        available = {(e["season"], e["episode"]) for e in details[new]["episodes"] if e["extension"]}
        missing = sum(number not in available for number in numbers)
        if missing == len(numbers):
            kept += 1
            continue
        lost += missing
        iptv_backup.put_episodes(db, target_id, new, details[new]["episodes"])
        series += iptv_backup.put(db, "series", source_id, old, {"provider": target_id, "id": new})
    return movies, series, lost, kept


def _move_movies(db, source_id, target_id, chosen, catalogue, reserve=False):
    from e2proxy import iptv_vod

    moved = 0
    for old, new in chosen.items():
        row = db.execute("SELECT extension FROM movies WHERE provider=? AND item_id=?",
                         (source_id, old)).fetchone()
        if not row:
            continue
        db.execute("DELETE FROM movies WHERE provider=? AND item_id=?", (source_id, old))
        iptv_backup.move(db, "movie", (source_id, old), (target_id, new), {
            "provider": source_id, "id": old, "extension": row[0]} if reserve else None)
        name, extension = catalogue[new]
        added = db.execute("INSERT OR IGNORE INTO movies VALUES (?,?,?,?)",
                           (target_id, new, name, extension)).rowcount
        iptv_vod.carry_origin(db, "movie", (source_id, old), (target_id, new) if added else None)
        if added:
            for table in ("sizes", "probes"):
                db.execute(f"DELETE FROM {table} WHERE provider=? AND kind='movie' AND item_id=?",
                           (target_id, new))
        _move_memberships(db, "movie", source_id, old, target_id, new)
        moved += 1
    return moved


def _move_series(db, source_id, target_id, chosen, details, reserve=False):
    """Rules and single episodes follow by season and episode number."""
    from e2proxy import iptv_vod

    moved, lost, kept = 0, 0, 0
    for old, new in chosen.items():
        iptv_adopt.check_series_exclusions(db, source_id, old)
        iptv_adopt.check_series_exclusions(db, target_id, new)
        rule = db.execute("SELECT mode,seasons,episodes FROM series_rules WHERE provider=? AND series_id=?",
                          (source_id, old)).fetchone()
        if new not in details or not rule:
            continue
        available = details[new]["episodes"]
        by_number = {(e["season"], e["episode"]): e["id"] for e in reversed(available)}
        previous = {row[0]: (row[1], row[2]) for row in db.execute(
            "SELECT episode_id,season,episode FROM episodes WHERE provider=? AND series_id=?",
            (source_id, old))}
        seasons = json.loads(rule[1])
        episodes = list(dict.fromkeys(by_number[previous[ident]] for ident in json.loads(rule[2])
                                      if previous.get(ident) in by_number))
        if not any(e["extension"] and (rule[0] == "all" or e["season"] in seasons or e["id"] in episodes)
                   for e in available):
            kept += 1  # nothing of the selection exists there: leave the old one alone
            continue
        lost += sum(number not in by_number for number in previous.values())
        exists = db.execute("SELECT 1 FROM series_rules WHERE provider=? AND series_id=?",
                            (target_id, new)).fetchone()
        if not exists:
            db.execute("INSERT INTO series_rules VALUES (?,?,?,?,?,?)",
                       (target_id, new, details[new]["name"], rule[0], json.dumps(seasons),
                        json.dumps(episodes)))
            for episode in available:
                if episode["extension"] and (rule[0] == "all" or episode["season"] in seasons
                                             or episode["id"] in episodes):
                    db.execute("INSERT OR REPLACE INTO episodes VALUES (?,?,?,?,?,?,?)",
                               (target_id, new, episode["id"], episode["name"], episode["season"],
                                episode["episode"], episode["extension"]))
        same = {}
        for ident, number in previous.items():
            if number in by_number:
                same.setdefault(by_number[number], ident)
        iptv_vod.carry_origin(db, "series", (source_id, old), None if exists else (target_id, new), same)
        if reserve:
            iptv_backup.put_episodes(db, source_id, old, [
                dict(zip(("id", "season", "episode", "extension"), row)) for row in db.execute(
                    "SELECT episode_id,season,episode,extension FROM episodes WHERE provider=? AND series_id=?",
                    (source_id, old)).fetchall()])
        iptv_backup.move(db, "series", (source_id, old), (target_id, new),
                         {"provider": source_id, "id": old} if reserve else None)
        db.execute("DELETE FROM series_rules WHERE provider=? AND series_id=?", (source_id, old))
        db.execute("DELETE FROM episodes WHERE provider=? AND series_id=?", (source_id, old))
        _move_memberships(db, "series", source_id, old, target_id, new)
        moved += 1
    return moved, lost, kept


def _catalogue_items(target_id, chosen):
    """Every new entry must exist in the imported catalogue; movies need a stream format."""
    names, _ = iptv_catalog.lookup_items(target_id, {kind: list(ids.values())
                                                     for kind, ids in chosen.items()})
    if any(new not in names[kind] for kind, ids in chosen.items() for new in ids.values()):
        raise AdoptError("An entry is missing in the catalogue of the new provider, please search again")
    extensions_ = iptv_catalog.item_extensions(target_id, "movies", chosen["movies"].values())
    if any(not extensions_.get(new, "").isalnum() for new in chosen["movies"].values()):
        raise AdoptError("A chosen movie has no supported stream format")
    return {new: (names["movies"][new], extensions_[new]) for new in chosen["movies"].values()}


@extensions.route("POST", "/api/iptv/duplicates")
def find_api(req):
    try:
        target, source = iptv_adopt._pair(req.data)
        return {"ok": True, **find(source["id"], target["id"])}
    except AdoptError as error:
        return {"ok": False, "error": str(error)}, 400
    except CentralError as error:
        return error.response()
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("IPTV duplicate search failed: %s", type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": "Search failed"}, 500


@extensions.route("GET", "/api/iptv/duplicates/hint")
def hint_api(req):
    """Offer a renewal or move for a provider that is imported but not used yet."""
    provider_id = req.arg("provider")
    record = iptv.get_record(provider_id)
    if not record:
        return {"ok": False, "error": "Provider not found"}, 404
    try:
        _, imported = iptv_catalog.lookup_items(provider_id, {})
        others = []
        if imported and not record.get("accesses") and not iptv_adopt._selected(provider_id):
            for other in iptv.get_providers():
                if other["id"] == provider_id:
                    continue
                counts = iptv_adopt.compare(other["id"], provider_id)["counts"].values()
                total = sum(count["total"] for count in counts)
                if total:
                    others.append({"id": other["id"], "name": other["name"], "total": total,
                                   "same": sum(count["same"] for count in counts)})
        others.sort(key=lambda item: item["same"] / item["total"], reverse=True)
        return {"ok": True, "others": others}
    except CentralError as error:
        return error.response()
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("IPTV provider hint failed: %s", type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": "Comparison failed"}, 500


@extensions.route("POST", "/api/iptv/duplicates/apply")
def apply_api(req):
    from e2proxy import backup, iptv_vod, unified_channels

    action = req.data.get("live_action", "reserve")
    if action not in ACTIONS:
        return {"ok": False, "error": "Invalid action"}, 400
    if not iptv_adopt._adopt_lock.acquire(blocking=False):
        return {"ok": False, "error": "Another move is running"}, 409
    try:
        target, source = iptv_adopt._pair(req.data)
        chosen = _checked_items(req.data)
        catalogue = _catalogue_items(target["id"], chosen)
        details, failed = _load_new_series(iptv.get_provider(target["id"]), chosen["series"])
        try:
            saved = backup.create(kind="manual")["name"]
        except (OSError, ValueError, backup.BackupError) as error:
            log.error("IPTV duplicates stopped, backup failed: %s", type(error).__name__)
            return {"ok": False, "error": "Backup failed, nothing was changed"}, 500
        files, live, skipped = iptv_adopt._snapshot(), 0, []
        previous = favorites.load_favorites(strict=True) if chosen["live"] else []
        undo = iptv_undo.capture(source, target, chosen)
        try:
            with closing(iptv_vod._db()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if action == "add":
                    movies, series, lost, kept = _link_backups(
                        db, source["id"], target["id"], chosen, catalogue, details)
                else:
                    reserve = action == "reserve"
                    movies = _move_movies(db, source["id"], target["id"], chosen["movies"], catalogue, reserve)
                    series, lost, kept = _move_series(
                        db, source["id"], target["id"], chosen["series"], details, reserve)
                if chosen["live"]:
                    with favorites.favorites_lock:
                        channels, live, skipped = move_channels(
                            favorites.load_favorites(strict=True), source["id"], target["id"],
                            chosen["live"], action)
                        for channel in channels:
                            if len(channel.get("sources", [])) > 100:
                                raise AdoptError("A channel would have more than 100 sources")
                        if live and not favorites.save_favorites(channels):
                            raise OSError("favorites")
        except Exception:
            iptv_adopt._restore(files)
            raise
        if movies or series:
            iptv_vod._selection_changed()
        if live:
            unified_channels.schedule_epg_refresh()
        log.info("IPTV duplicates %s from %s to %s: live=%d movies=%d series=%d", action, source["id"],
                 target["id"], live, movies, series, extra={"component": "iptv"})
        moved = {"live": live, "movies": movies, "series": series}
        if any(moved.values()):
            iptv_undo.record(undo, action, moved, saved, previous)
        return {"ok": True, "backup": saved, "moved": moved,
                "skipped_channels": skipped[:100], "series_failed": len(failed) + kept, "episodes_missing": lost}
    except AdoptError as error:
        return {"ok": False, "error": str(error)}, 400
    except CentralError as error:
        return error.response()
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("IPTV duplicates failed: %s", type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": "Move failed, nothing was changed"}, 500
    finally:
        iptv_adopt._adopt_lock.release()


extensions.register(extensions.Extension(name="iptv-duplicates"))
