"""Turn a second provider entry into the renewal of an existing one.

The kept entry (target) receives the other entry's access with a start date; every
selection of the absorbed entry moves to the target, whose identifiers never change.
VOD selections and traffic routes are node-local, so other nodes follow on their own:
the access remembers the absorbed id (``was``) and ``reconcile`` moves what is left.
"""
import copy
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing

from e2proxy import extensions, favorites, iptv, iptv_access, node, source_policy
from e2proxy.central_catalog import CentralError
from e2proxy.logs import log

MAX_DIFFERENCES = 100
MAX_SERIES_CHECKS = 10
SERIES_CHECK_SECONDS = 25
_VOD_TABLES = ("movies", "series_rules", "episodes", "sizes", "probes", "display_names",
               "vod_memberships")
_IPTV_REF = re.compile(r'"(iptv:[^":]+:[^":]+)"')
_adopt_lock = threading.Lock()


class AdoptError(ValueError):
    pass


def _live_ids(channels, provider_id):
    prefix = f"iptv:{provider_id}:"
    refs = dict.fromkeys(ref for fav in channels for ref in (
        *favorites.source_refs(fav), *(b["ref"] for b in source_policy.bindings(fav)))
        if ref.startswith(prefix))
    return [ref[len(prefix):] for ref in refs]


def _selected(provider_id):
    """[(kind, id, provider title)] chosen from one provider on this node."""
    from e2proxy import iptv_catalog, iptv_vod

    with closing(iptv_vod._db()) as db:
        rows = [("movies", ident, name) for ident, name in db.execute(
            "SELECT item_id,name FROM movies WHERE provider=? ORDER BY name", (provider_id,))]
        rows += [("series", ident, name) for ident, name in db.execute(
            "SELECT series_id,name FROM series_rules WHERE provider=? ORDER BY name", (provider_id,))]
    with closing(iptv_catalog._db()) as db:
        for ident in _live_ids(favorites.get_favorites(), provider_id):
            row = db.execute("SELECT name FROM items WHERE provider=? AND kind='live' AND item_id=?",
                             (provider_id, ident)).fetchone()
            rows.append(("live", ident, row[0] if row else ""))
    return rows


def _check_episodes(target_id, source, series):
    """Compare selected episode ids with the renewal's own series details (bounded)."""
    from e2proxy import iptv_vod

    result = {"checked": 0, "episodes": 0, "missing": 0, "failed": 0, "skipped": 0}
    deadline = time.monotonic() + SERIES_CHECK_SECONDS
    for index, series_id in enumerate(series):
        if index >= MAX_SERIES_CHECKS or time.monotonic() > deadline:
            result["skipped"] = len(series) - index
            break
        with closing(iptv_vod._db()) as db:
            wanted = {row[0] for row in db.execute(
                "SELECT episode_id FROM episodes WHERE provider=? AND series_id=?",
                (target_id, series_id))}
        try:
            found = {e["id"] for e in iptv_vod._load_series(source, series_id)["episodes"]}
        except (OSError, ValueError, UnicodeError, sqlite3.Error):
            result["failed"] += 1
            continue
        result["checked"] += 1
        result["episodes"] += len(wanted)
        result["missing"] += len(wanted - found)
    return result


def compare(target_id, source_id, check_episodes=False):
    """How far the selections of ``target_id`` exist under the same id in ``source_id``."""
    from e2proxy import iptv_catalog

    counts = {kind: {"total": 0, "same": 0, "renamed": 0, "missing": 0}
              for kind in ("live", "movies", "series")}
    differences, series, selected = [], [], _selected(target_id)
    wanted = {kind: [row[1] for row in selected if row[0] == kind] for kind in counts}
    names, imported = iptv_catalog.lookup_items(source_id, wanted)
    for kind, ident, name in selected:
        new_name = names[kind].get(ident)
        state = ("missing" if new_name is None else
                 "same" if not name or iptv_catalog.exact_name(new_name) == iptv_catalog.exact_name(name)
                 else "renamed")
        counts[kind]["total"] += 1
        counts[kind][state] += 1
        if state != "same" and len(differences) < MAX_DIFFERENCES:
            differences.append({"kind": kind, "id": ident, "name": name, "state": state,
                                "new_name": new_name or ""})
        if kind == "series" and state == "same":
            series.append(ident)
    result = {"counts": counts, "differences": differences,
              "catalog_missing": sorted(kind for kind, count in counts.items()
                                        if count["total"] and kind not in imported)}
    if check_episodes:
        result["episodes"] = _check_episodes(target_id, iptv.get_provider(source_id), series)
    different = sum(count["renamed"] + count["missing"] for count in counts.values())
    result["needs_confirmation"] = bool(
        different or result["catalog_missing"] or result.get("episodes", {}).get("missing"))
    return result


def _place(binding):
    return binding["ref"], binding.get("node_id", ""), binding.get("receiver", "")


def _rename_ref(ref, source_id, target_id):
    prefix = f"iptv:{source_id}:"
    return f"iptv:{target_id}:{ref[len(prefix):]}" if isinstance(ref, str) and ref.startswith(prefix) else ref


def _move_favorite(fav, move):
    """Rewrite all references of one favorite; the old ones stay as aliases."""
    old = [ref for ref in (*favorites.source_refs(fav),
                           *(b["ref"] for b in source_policy.bindings(fav)),
                           *fav.get("export_source_refs", {}).values()) if move(ref) != ref]
    result = copy.deepcopy(fav)
    if move(fav["ref"]) != fav["ref"]:
        result["ref"] = move(fav["ref"])
        result["channel_id"] = favorites.channel_id(result["ref"])
    result["legacy_refs"] = list(dict.fromkeys([*fav.get("legacy_refs", []), *old]))
    if not result["legacy_refs"]:
        del result["legacy_refs"]
    result["sources"] = [ref for ref in dict.fromkeys(move(r) for r in fav.get("sources", []))
                         if ref != result["ref"]]
    if "source_bindings" in fav:
        seen, bindings = set(), []
        for item in fav["source_bindings"]:
            moved = {**item, "ref": move(item["ref"])}
            if moved["ref"] != item["ref"]:
                moved["source_id"] = source_policy.source_id(
                    moved["ref"], item.get("node_id", ""), item.get("receiver", ""))
            if _place(moved) not in seen:
                seen.add(_place(moved))
                bindings.append(moved)
        result["source_bindings"] = bindings
    for key in ("folder_sources", "export_source_refs"):
        if key in fav:
            result[key] = {k: move(v) for k, v in fav[key].items()}
    if "epg_ref" in fav:
        result["epg_ref"] = move(fav["epg_ref"])
    if isinstance(fav.get("epg_selection"), dict):
        result["epg_selection"] = {**fav["epg_selection"], "ref": move(fav["epg_selection"].get("ref", ""))}
    return result


def _merge(kept, other):
    """Add memberships and sources of a favorite that now is the same channel."""
    kept["legacy_refs"] = list(dict.fromkeys([*kept.get("legacy_refs", []), *other.get("legacy_refs", [])]))
    kept["folders"] = favorites.bouquet_memberships({"folders": list(dict.fromkeys(
        [*favorites.bouquet_memberships(kept), *favorites.bouquet_memberships(other)]))})
    known = {_place(b) for b in source_policy.bindings(kept)}
    kept["source_bindings"] = [*source_policy.bindings(kept), *(
        b for b in source_policy.bindings(other) if _place(b) not in known)]
    kept["sources"] = [ref for ref in dict.fromkeys(
        [*kept.get("sources", []), *favorites.source_refs(other)]) if ref != kept["ref"]]
    for key in ("folder_sources", "export_source_refs"):
        for folder, value in other.get(key, {}).items():
            kept.setdefault(key, {}).setdefault(folder, value)


def move_favorites(channels, move):
    """New channel list plus the number of channels touched by the reference mapping."""
    result, by_ref, moved = [], {}, 0

    def renamed(fav):
        return move(fav["ref"]) != fav["ref"]

    # Channels that keep their identity win over ones that would take the same reference.
    for fav in sorted(channels, key=renamed):
        touched = any(move(ref) != ref for ref in _IPTV_REF.findall(json.dumps(fav)))
        new = _move_favorite(fav, move) if touched else copy.deepcopy(fav)
        moved += touched
        if renamed(fav) and new["ref"] in by_ref:
            _merge(by_ref[new["ref"]], new)
            continue
        result.append(new)
        for ref in favorites.source_refs(new) if not renamed(fav) else [new["ref"]]:
            by_ref.setdefault(ref, new)
    position = {}
    for index, fav in enumerate(channels):
        position.setdefault(move(fav["ref"]), index)
    return sorted(result, key=lambda fav: position[fav["ref"]]), moved


def check_series_exclusions(db, provider_id, series_id):
    """Episode IDs cannot be moved safely once excluded episode rows have been removed."""
    from e2proxy import iptv_vod
    if any(iptv_vod.series_exclusions(db, provider_id, series_id)):
        raise AdoptError("Series has partial-removal exclusions; moving it is not supported. "
                         "Keep it on this provider or explicitly re-add the whole series first.")


def _move_vod(db, source_id, target_id):
    """Inside the caller's transaction; an existing target selection wins."""
    for provider_id in (source_id, target_id):
        for (series_id,) in db.execute("SELECT series_id FROM series_rules WHERE provider=?", (provider_id,)):
            check_series_exclusions(db, provider_id, series_id)
    moved = 0
    # A series that both entries had selected keeps the target's rule and episodes only.
    db.execute("""DELETE FROM episodes WHERE provider=? AND series_id IN
                  (SELECT series_id FROM series_rules WHERE provider=?)""", (source_id, target_id))
    from e2proxy import iptv_backup, iptv_vod

    for kind, table, column in (("movie", "movies", "item_id"), ("series", "series_rules", "series_id")):
        for (ident,) in db.execute(f"""SELECT {column} FROM {table} WHERE provider=? AND {column} NOT IN
                (SELECT {column} FROM {table} WHERE provider=?)""", (source_id, target_id)).fetchall():
            iptv_vod.carry_origin(db, kind, (source_id, ident), (target_id, ident))
    db.execute("DELETE FROM gateway_ids WHERE provider=?", (source_id,))
    iptv_backup.rename_provider(db, source_id, target_id)
    for table in _VOD_TABLES:
        count = db.execute(f"UPDATE OR IGNORE {table} SET provider=? WHERE provider=?",
                           (target_id, source_id)).rowcount
        if table in ("movies", "series_rules"):
            moved += count
        db.execute(f"DELETE FROM {table} WHERE provider=?", (source_id,))
    return moved


def _drop_route(provider_id):
    with node._lock:
        data = node._read()
        if provider_id not in data["iptv_routes"]:
            return
        data["iptv_routes"] = {k: v for k, v in data["iptv_routes"].items() if k != provider_id}
        node._write(data)


def _move_policies(source_id, target_id):
    if not source_policy.configured():
        return
    with source_policy._lock:
        data = source_policy.load()
        changed = False
        for policy in data["policies"]:
            order = []
            for group in policy["order"]:
                if group.get("provider_id") == source_id:
                    group, changed = {**group, "provider_id": target_id}, True
                if group not in order:
                    order.append(group)
            policy["order"] = order
        if changed:
            source_policy.save(data, check_profiles=False)


def _move_gateway(source_id, target_id):
    from e2proxy import xtream_config

    with xtream_config._lock:
        data = xtream_config._read()
        if data["provider_id"] == source_id:
            xtream_config._write({**data, "provider_id": target_id})


def _snapshot():
    files = {}
    for path in (iptv.SETTINGS_FILE, favorites.FAVORITES_FILE, source_policy._path(), node._path(),
                 os.path.join(iptv.DATA_DIR, "xtream.json")):
        try:
            with open(path, "rb") as file:
                files[path] = (file.read(), os.fstat(file.fileno()).st_mode & 0o777)
        except FileNotFoundError:
            files[path] = None
    return files


def _restore(files):
    for path, content in files.items():
        try:
            if content is None:
                if os.path.exists(path):
                    os.unlink(path)
                continue
            with open(path, "rb") as file:
                if file.read() == content[0]:
                    continue
            tmp = f"{path}.restore-{uuid.uuid4().hex}"
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, content[1]), "wb") as file:
                file.write(content[0])
            os.replace(tmp, path)
        except OSError:
            log.error("IPTV adoption: %s could not be restored, use the backup",
                      os.path.basename(path), extra={"component": "iptv"})
    with node._lock:
        node._cache.update(mtime=None, data=None)


def _combined_record(target, source, start):
    """Target record whose access list ends with the source's access(es)."""
    base, *later = iptv_access.chain(source)
    if any(access["from"] <= start for access in later):
        raise AdoptError("The other entry already has a renewal starting before this date")
    record = target
    for access in [{**base, "id": uuid.uuid4().hex, "from": start, "was": source["id"]}, *later]:
        if access.get("expires") and access["expires"] < access["from"]:
            raise AdoptError("The access expires before it starts")
        record = iptv_access.with_access(record, access)
    return record


def _pair(data):
    target_id, source_id = data.get("provider"), data.get("source")
    if target_id == source_id:
        raise AdoptError("Choose two different providers")
    target = iptv.get_record(target_id) if isinstance(target_id, str) else None
    source = iptv.get_record(source_id) if isinstance(source_id, str) else None
    if not target or not source:
        raise AdoptError("Provider not found")
    return target, source


@extensions.route("POST", "/api/iptv/providers/adopt/preview")
def preview_api(req):
    try:
        target, source = _pair(req.data)
        result = compare(target["id"], source["id"], check_episodes=True)
        routes = node.iptv_routes()
        own = _selected(source["id"])
        result["moves"] = {kind: sum(row[0] == kind for row in own) for kind in ("live", "movies", "series")}
        result["route_dropped"] = routes.get(source["id"], "") not in ("", routes.get(target["id"], ""))
        return {"ok": True, **result}
    except AdoptError as error:
        return {"ok": False, "error": str(error)}, 400
    except CentralError as error:
        return error.response()
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("IPTV adoption preview failed: %s", type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": "Comparison failed"}, 500


@extensions.route("POST", "/api/iptv/providers/adopt")
def adopt_api(req):
    """Make ``source`` the renewal of ``provider`` from the given date on."""
    from e2proxy import backup, iptv_catalog, iptv_vod

    start = req.data.get("from")
    if not iptv_access.is_date(start):
        return {"ok": False, "error": "Start must be a date in YYYY-MM-DD format"}, 400
    if not _adopt_lock.acquire(blocking=False):
        return {"ok": False, "error": "Another adoption is running"}, 409
    try:
        target, source = _pair(req.data)
        record = _combined_record(target, source, start)
        with iptv_catalog._job_lock:
            if any(iptv_catalog._jobs.get(p["id"], {}).get("running") for p in (target, source)):
                return {"ok": False, "error": "A catalogue import is running, try again afterwards"}, 409
        comparison = compare(target["id"], source["id"])
        if comparison["needs_confirmation"] and req.data.get("confirm") is not True:
            return {"ok": False, "error": "Some selected entries differ, please confirm",
                    "comparison": comparison}, 409
        try:
            saved = backup.create(kind="manual")["name"]
        except (OSError, ValueError, backup.BackupError) as error:
            log.error("IPTV adoption stopped, backup failed: %s", type(error).__name__)
            return {"ok": False, "error": "Backup failed, nothing was changed"}, 500
        files = _snapshot()
        with iptv._lock:
            if any(p not in iptv._read() for p in (target, source)):
                raise AdoptError("The providers changed in the meantime, please try again")
        try:
            with closing(iptv_vod._db()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                vod = _move_vod(db, source["id"], target["id"])
                with favorites.favorites_lock:
                    channels, live = move_favorites(
                        favorites.load_favorites(strict=True),
                        lambda ref: _rename_ref(ref, source["id"], target["id"]))
                    if live and not favorites.save_favorites(channels):
                        raise OSError("favorites")
                _move_policies(source["id"], target["id"])
                _move_gateway(source["id"], target["id"])
                _drop_route(source["id"])
                with iptv._lock:
                    providers = iptv._read()
                    if any(p not in providers for p in (target, source)):
                        raise AdoptError("The providers changed in the meantime, please try again")
                    iptv._write([record if p["id"] == target["id"] else p for p in providers
                                 if p["id"] != source["id"]])
        except Exception:
            _restore(files)
            raise
        iptv_access.clear_early(source["id"])
        iptv_vod._selection_changed()
        if live:
            from e2proxy import unified_channels
            unified_channels.schedule_epg_refresh()
        log.info("IPTV provider %s adopted as renewal of %s from %s", source["id"], target["id"], start,
                 extra={"component": "iptv"})
        return {"ok": True, "backup": saved, "moved": {"live": live, "vod": vod},
                "provider": iptv._public_provider(record)}
    except AdoptError as error:
        return {"ok": False, "error": str(error)}, 400
    except CentralError as error:
        return error.response()
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("IPTV adoption failed: %s", type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": str(error) if type(error) is ValueError
                else "Adoption failed, nothing was changed"}, 400 if type(error) is ValueError else 500
    finally:
        _adopt_lock.release()


def reconcile():
    """Move node-local leftovers of entries another node has turned into renewals."""
    from e2proxy import iptv_vod

    with iptv._lock:
        providers = iptv._read()
    existing = {p.get("id") for p in providers}
    pairs = [(access["was"], p["id"]) for p in providers for access in iptv_access.chain(p)
             if access.get("was") and access["was"] not in existing]
    if not pairs:
        return
    moved = 0
    with closing(iptv_vod._db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for source_id, target_id in pairs:
            moved += _move_vod(db, source_id, target_id)
    for source_id, _ in pairs:
        _drop_route(source_id)
    if moved:
        iptv_vod._selection_changed()
        log.info("IPTV renewal: %d local VOD selections moved", moved, extra={"component": "iptv"})


extensions.register(extensions.Extension(name="iptv-adopt"))
