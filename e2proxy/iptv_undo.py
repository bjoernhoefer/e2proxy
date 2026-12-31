"""Take back the latest moves of "Find duplicates".

Every move leaves a small local record of the entries it touched, before and after.
Undo restores only those; whatever was edited since then wins and is reported instead
of being overwritten. Nothing is loaded from a provider: the old one may have expired.
"""
import copy
import json
import os
import sqlite3
import time
import uuid
from contextlib import closing

from e2proxy import extensions, favorites, iptv, iptv_adopt, iptv_backup, sync_domains
from e2proxy.logs import log

MAX_MOVES = 5
_VOD = {"movies": "movie", "series": "series"}
_SOURCE_FIELDS = ("ref", "channel_id", "sources", "source_bindings", "legacy_refs", "folder_sources",
                  "export_source_refs", "epg_ref", "epg_selection")


def _path():
    return os.path.join(iptv.DATA_DIR, "iptv_undo.json")


def _load():
    try:
        with open(_path(), encoding="utf-8") as file:
            moves = json.load(file)
        if not isinstance(moves, list) or not all(
                isinstance(move, dict) and all(isinstance(move.get(key), dict) for key in (
                    "source", "target", "moved", "before", "after", "episodes"))
                and isinstance(move.get("id"), str) and isinstance(move.get("pairs"), list)
                and isinstance(move.get("live"), list) for move in moves):
            raise ValueError
        return moves
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        log.warning("IPTV undo list unreadable, starting empty", extra={"component": "iptv"})
    return []


def _save(moves):
    tmp = _path() + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
        json.dump(moves[-MAX_MOVES:], file, ensure_ascii=False)
    os.replace(tmp, _path())


def _vod_state(pairs):
    keys = {key for pair in pairs for key in pair}
    return {key: value for key, value in sync_domains.vod_export().items() if key in keys}


def capture(source, target, chosen):
    """State before a move; pass the result to ``record`` afterwards."""
    from e2proxy import iptv_vod

    pairs = [[f"{_VOD[kind]}/{source['id']}/{old}", f"{_VOD[kind]}/{target['id']}/{new}"]
             for kind in _VOD for old, new in chosen[kind].items()]
    with closing(iptv_vod._db()) as db:
        episodes = {old: [list(row) for row in db.execute(
            "SELECT * FROM episodes WHERE provider=? AND series_id=?", (source["id"], old))]
            for old in chosen["series"]}
    return {"id": uuid.uuid4().hex, "time": int(time.time()), "pairs": pairs, "episodes": episodes,
            "source": {key: source[key] for key in ("id", "name")},
            "target": {key: target[key] for key in ("id", "name")},
            "before": _vod_state(pairs), "live": [],
            "refs": {f"iptv:{source['id']}:{old}": f"iptv:{target['id']}:{new}"
                     for old, new in chosen["live"].items()}}


def _channel_groups(before, after, refs):
    """Changed channels with everything they were made of (a move can merge channels)."""
    first = {channel["ref"]: channel for channel in after}
    groups = {}
    for index, old in enumerate(before):
        ref = refs.get(old["ref"], old["ref"])
        channel = first.get(ref) or next(
            channel for channel in after if ref in favorites.source_refs(channel))
        groups.setdefault(channel["ref"], {"after": channel, "before": []})["before"].append([index, old])
    return [group for group in groups.values()
            if any(old != group["after"] for _, old in group["before"])]


def record(state, action, moved, saved, channels):
    """Remember a finished move; the move itself stays valid if this fails."""
    try:
        refs = state.pop("refs")
        if moved["live"]:
            state["live"] = _channel_groups(channels, favorites.load_favorites(strict=True),
                                            refs if action != "add" else {})
        state.update(action=action, moved=moved, backup=saved, after=_vod_state(state["pairs"]))
        _save([*_load(), state])
        return True
    except (OSError, ValueError, KeyError, StopIteration, sqlite3.Error) as error:
        log.error("IPTV move cannot be undone, record failed: %s", type(error).__name__,
                  extra={"component": "iptv"})
        return False


def _restore_vod(db, move):
    """Restored counts per kind and names of titles that changed since the move."""
    now, before, after = sync_domains.vod_export(), move["before"], move["after"]
    counts, skipped, kept, finished = {"movies": 0, "series": 0}, [], set(), set()
    for old, new in move["pairs"]:
        if old not in before:
            continue
        kind, provider, ident = old.split("/", 2)
        if kind == "series":
            from e2proxy import iptv_vod
            _, new_provider, new_ident = new.split("/", 2)
            if (any(iptv_vod.series_exclusions(db, provider, ident)) or
                    any(iptv_vod.series_exclusions(db, new_provider, new_ident))):
                skipped.append(before[old]["display"] or before[old]["name"])
                kept.add(new)
                continue
        if old in after:  # was not moved, but may have got a backup connection
            link = before[old].get("backup")
            if after[old].get("backup") == link:
                continue
            if old not in now or now[old].get("backup") != after[old].get("backup"):
                skipped.append(before[old]["display"] or before[old]["name"])
                continue
            iptv_backup.put(db, kind, provider, ident, link)
            counts["movies" if kind == "movie" else "series"] += 1
            continue
        current, moved = now.get(new), after.get(new, {})
        if old in now or current is None or any(
                current.get(key) != moved.get(key) for key in ("mode", "seasons", "episodes")):
            skipped.append(before[old]["display"] or before[old]["name"])
            kept.add(new)
            continue
        value = {**before[old], **{key: current[key] for key in ("display", "folders")
                                   if current[key] != moved.get(key)}}
        sync_domains._store_vod(db, kind, provider, ident, value)
        sync_domains._set_vod_folders(db, kind, provider, ident, value["folders"])
        if kind == "series":
            db.executemany("INSERT OR REPLACE INTO episodes VALUES (?,?,?,?,?,?,?)",
                           move["episodes"].get(ident, []))
        counts["movies" if kind == "movie" else "series"] += 1
        finished.add(new)
    for new in finished - kept:
        kind, provider, ident = new.split("/", 2)
        if new not in before:
            sync_domains._remove_vod(db, kind, provider, ident)
            db.execute("""DELETE FROM vod_memberships WHERE provider=? AND item_id=?
                          AND folder_id IN (SELECT id FROM vod_folders WHERE kind=?)""",
                       (provider, ident, kind))
        elif now[new] == after.get(new):
            sync_domains._store_vod(db, kind, provider, ident, before[new])
            sync_domains._set_vod_folders(db, kind, provider, ident, before[new]["folders"])
    return counts, skipped


def _restore_channels(channels, groups):
    """New channel list, restored count and names of channels edited since the move."""
    result, restored, skipped, extra = copy.deepcopy(channels), 0, [], []
    for group in groups:
        after, parts = group["after"], group["before"]
        index = next((i for i, fav in enumerate(result) if fav["ref"] == after["ref"]), None)
        current = result[index] if index is not None else {}
        wanted = {ref for _, old in parts for ref in favorites.source_refs(old)}
        used = {ref for i, fav in enumerate(result) if i != index for ref in favorites.source_refs(fav)}
        same_sources = all(current.get(key) == after.get(key) for key in _SOURCE_FIELDS)
        if index is None or wanted & used or current != after and (len(parts) > 1 or not same_sources):
            skipped.append(after.get("name", ""))
            continue
        old = parts[0][1]
        if len(parts) > 1:  # merged: every channel returns to its own place
            del result[index]
            extra += parts
        elif current == after:
            result[index] = old
        else:
            result[index] = {**{key: value for key, value in current.items() if key not in _SOURCE_FIELDS},
                             **{key: old[key] for key in _SOURCE_FIELDS if key in old}}
        restored += len(parts)
    for index, favorite in sorted(extra, key=lambda part: part[0]):
        result.insert(min(index, len(result)), favorite)
    return result, restored, skipped


def _latest(moves):
    known = {item["id"] for item in iptv.get_providers()}
    move = moves[-1] if moves else None
    return move if move and {move["source"]["id"], move["target"]["id"]} <= known else None


@extensions.route("GET", "/api/iptv/duplicates/undo")
def last_api(_req):
    move = _latest(_load())
    return {"ok": True, "last": move and {key: move.get(key) for key in (
        "id", "time", "source", "target", "action", "moved")}}


@extensions.route("POST", "/api/iptv/duplicates/undo")
def undo_api(req):
    from e2proxy import backup, iptv_vod, unified_channels

    if not iptv_adopt._adopt_lock.acquire(blocking=False):
        return {"ok": False, "error": "Another move is running"}, 409
    try:
        moves = _load()
        move = _latest(moves)
        if not move or move["id"] != req.data.get("id"):
            return {"ok": False, "error": "Only the latest move can be undone, please reload"}, 409
        try:
            saved = backup.create(kind="manual")["name"]
        except (OSError, ValueError, backup.BackupError) as error:
            log.error("IPTV undo stopped, backup failed: %s", type(error).__name__)
            return {"ok": False, "error": "Backup failed, nothing was changed"}, 500
        files, live, names = iptv_adopt._snapshot(), 0, []
        try:
            with closing(iptv_vod._db()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                counts, skipped = _restore_vod(db, move)
                if move["live"]:
                    with favorites.favorites_lock:
                        channels, live, names = _restore_channels(
                            favorites.load_favorites(strict=True), move["live"])
                        if live and not favorites.save_favorites(channels):
                            raise OSError("favorites")
        except Exception:
            iptv_adopt._restore(files)
            raise
        try:
            _save(moves[:-1])
        except OSError as error:
            log.warning("IPTV undo list could not be saved: %s", type(error).__name__,
                        extra={"component": "iptv"})
        if any(counts.values()):
            iptv_vod._selection_changed()
        if live:
            unified_channels.schedule_epg_refresh()
        log.info("IPTV move from %s to %s undone: live=%d movies=%d series=%d skipped=%d",
                 move["source"]["id"], move["target"]["id"], live, counts["movies"], counts["series"],
                 len(skipped) + len(names), extra={"component": "iptv"})
        return {"ok": True, "backup": saved, "restored": {"live": live, **counts},
                "skipped": [*names, *skipped][:100]}
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        log.error("IPTV undo failed: %s", type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": "Undo failed, nothing was changed"}, 500
    finally:
        iptv_adopt._adopt_lock.release()


extensions.register(extensions.Extension(name="iptv-undo"))
