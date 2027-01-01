"""Shared configuration domains for ``e2proxy.sync``.

Each adapter exports {item_id: json_value} and applies changes through the owning
module's existing save functions, so their side effects (Jellyfin notification, logo
index invalidation) still fire. Local settings (receivers, recorder, keys, node.json …)
are deliberately not part of any domain.
"""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing

from e2proxy import node
from e2proxy.logs import log
from e2proxy.sync import IPTV_ROLES, MAX_BLOB_BYTES, ORDER, Domain

_PNG = b"\x89PNG\r\n\x1a\n"
_PROVIDER_ID = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
MAX_PROFILE_BYTES = 16 * 1024
MAX_PROVIDER_BYTES = 64 * 1024


def _text(value, limit=500):
    return isinstance(value, str) and 0 < len(value) <= limit and not any(ord(c) < 32 for c in value)


def _ordered(current, order, changes):
    """Apply set/delete ``changes`` to the ordered mapping ``current`` honouring ``order``."""
    for key, value in changes.items():
        if value is None:
            current.pop(key, None)
        else:
            current[key] = value
    ranked = [key for key in order if key in current] if isinstance(order, list) else []
    seen = set(ranked)
    return [*ranked, *[key for key in current if key not in seen]]


# ── profiles (config.json) ───────────────────────────────────

_PROFILE_KINDS = {"transcode": "transcode_profiles", "device": "device_profiles"}


def _profile_local(item_id):
    kind, _, name = item_id.partition("/")
    return kind in _PROFILE_KINDS and name in node.settings().get("local_profiles", [])


def profiles_export():
    from e2proxy.config import get_config
    cfg = get_config()
    items = {}
    for kind, key in _PROFILE_KINDS.items():
        profiles = cfg.get(key) or {}
        if isinstance(profiles, dict):
            for name, value in profiles.items():
                items[f"{kind}/{name}"] = value
    if isinstance(cfg.get("default_device_profile"), str):
        items["default_device_profile"] = cfg["default_device_profile"]
    return items


def profiles_apply(changes, _fetch=None):
    from e2proxy.config import get_config, update_config
    cfg = get_config()
    failed = []
    for item_id, value in changes.items():
        if item_id == "default_device_profile":
            if value is None:
                cfg.pop(item_id, None)
            elif _text(value, 100):
                cfg[item_id] = value
            else:
                failed.append(item_id)
            continue
        kind, _, name = item_id.partition("/")
        if kind not in _PROFILE_KINDS or not _text(name, 100):
            failed.append(item_id)
            continue
        profiles = cfg.setdefault(_PROFILE_KINDS[kind], {})
        if value is None:
            profiles.pop(name, None)
        elif isinstance(value, dict) and len(json.dumps(value)) <= MAX_PROFILE_BYTES:
            profiles[name] = value
        else:
            failed.append(item_id)
    if not update_config(cfg):
        return list(changes)
    return failed


# ── favorite bouquets (config.json channel_folders) ──────────

def folders_export():
    from e2proxy import favorites
    items = {}
    order = []
    for folder in favorites.channel_folder_definitions():
        folder = dict(folder)
        folder.pop("position", None)
        items["folder/" + folder["id"]] = folder
        order.append(folder["id"])
    items[ORDER] = order
    return items


def folders_apply(changes, _fetch=None):
    from e2proxy import favorites
    current = {f["id"]: {k: v for k, v in f.items() if k != "position"}
               for f in favorites.channel_folder_definitions()}
    order = changes.get(ORDER, list(current))
    failed, updates = [], {}
    for item_id, value in changes.items():
        if item_id == ORDER:
            if not isinstance(value, list):
                failed.append(item_id)
            continue
        ident = item_id[len("folder/"):]
        if not item_id.startswith("folder/") or (value is not None and (
                not isinstance(value, dict) or value.get("id") != ident)):
            failed.append(item_id)
            continue
        if value is None and ident == favorites.DEFAULT_FOLDER_ID:
            continue
        updates[ident] = value
    keys = _ordered(current, order if isinstance(order, list) else [], updates)
    folders, names = [], set()
    for position, ident in enumerate(keys):
        folder = dict(current[ident])
        name = str(folder.get("name", ident)).strip() or ident
        base, suffix = name[:96], 2
        while name.casefold() in names:  # concurrent renames to the same name
            name, suffix = f"{base} ({suffix})", suffix + 1
        names.add(name.casefold())
        folders.append({**folder, "id": ident, "name": name, "position": position})
    try:
        favorites.save_channel_folders(folders)
    except (ValueError, OSError) as error:
        log.warning("Sync: channel folders rejected: %s", error)
        return list(changes)
    return failed


# ── favorites (favorites.json) ───────────────────────────────

def favorites_export():
    from e2proxy import favorites
    with favorites.favorites_lock:
        favs = favorites.load_favorites(strict=True)
    items, order = {}, []
    for fav in favs:
        ref = fav.get("ref") if isinstance(fav, dict) else None
        if not isinstance(ref, str) or not ref or ref in items:
            continue
        items["fav/" + ref] = fav
        order.append(ref)
    items[ORDER] = order
    return items


def favorites_apply(changes, _fetch=None):
    from e2proxy import favorites
    failed, updates = [], {}
    for item_id, value in changes.items():
        if item_id == ORDER:
            if not isinstance(value, list):
                failed.append(item_id)
            continue
        ref = item_id[len("fav/"):]
        if not item_id.startswith("fav/") or (value is not None and (
                not isinstance(value, dict) or value.get("ref") != ref)):
            failed.append(item_id)
            continue
        updates[ref] = value
    with favorites.favorites_lock:
        favs = favorites.load_favorites(strict=True)
        current = {}
        for fav in favs:
            if isinstance(fav, dict) and isinstance(fav.get("ref"), str):
                current.setdefault(fav["ref"], fav)
        # Older peers do not know these fields. Never silently erase local catalog
        # identity, source bindings, or metadata when they send a legacy favorite.
        extension_fields = ("channel_id", "source_bindings", "legacy_refs", "epg_selection", "logo_name",
                            "export_source_refs")
        for ref, value in list(updates.items()):
            if value is None:
                continue
            value = dict(value)
            for key in extension_fields:
                if key not in value and key in current.get(ref, {}):
                    value[key] = current[ref][key]
            if any(key in value for key in extension_fields):
                from e2proxy import unified_channels
                try:
                    accepted = {"ref", "name", "channel_number", "folders", "folder_sources", "sources",
                                "source_bindings", "jellyfin", "plex", "enigma", "custom_name", "epg_ref",
                                "epg_selection", "logo_name", "group", "category", "channel_id", "legacy_refs",
                                "export_source_refs"}
                    unified_channels._validate_channel({k: v for k, v in value.items() if k in accepted},
                                                       current.get(ref), allow_alias_update=True)
                except (ValueError, TypeError):
                    failed.append("fav/" + ref)
                    del updates[ref]
                    continue
            updates[ref] = value
        refresh_epg = any(
            (value is None and ref in current)
            or (value is not None and any(value.get(key) != current.get(ref, {}).get(key)
                                          for key in ("epg_selection", "epg_ref", "logo_name")))
            for ref, value in updates.items())
        order = changes.get(ORDER)
        keys = _ordered(current, order if isinstance(order, list) else list(current), updates)
        if len(keys) > 5000:
            return list(changes)
        merged = [current[ref] for ref in keys]
        favorites.migrate_favorite_data(merged)
        if not favorites.save_favorites(merged):
            return list(changes)
    if refresh_epg:
        from e2proxy import unified_channels
        unified_channels.schedule_epg_refresh()
    return failed


# ── routing policies (no node settings or credentials) ──────

def policies_export():
    from e2proxy import source_policy
    if not source_policy.configured():
        return {}
    data = source_policy.load()
    local = set(node.settings().get("local_profiles", []))
    data["profile_policies"] = {name: ident for name, ident in data["profile_policies"].items()
                                if name not in local}
    return {"settings": data}


def policies_apply(changes, _fetch=None):
    from e2proxy import source_policy
    if set(changes) - {"settings"}:
        return list(changes)
    if "settings" not in changes:
        return []
    try:
        incoming = changes["settings"]
        if incoming is None:
            incoming = source_policy.empty()
        incoming = source_policy.validate(incoming)
        current = source_policy.load()
        local = set(node.settings().get("local_profiles", []))
        incoming["profile_policies"] = {
            **{name: ident for name, ident in incoming["profile_policies"].items() if name not in local},
            **{name: ident for name, ident in current["profile_policies"].items() if name in local},
        }
        source_policy.save(incoming)
    except (ValueError, OSError):
        return ["settings"]
    return []


# ── custom logos + aliases ───────────────────────────────────

_hash_cache = {}


def _file_digest(path):
    stat = os.stat(path)
    key = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    cached = _hash_cache.get(path)
    if cached and cached[0] == key:
        return cached[1], stat.st_size
    with open(path, "rb") as file:
        digest = hashlib.sha256(file.read()).hexdigest()
    _hash_cache[path] = (key, digest)
    return digest, stat.st_size


def _strict_json(path):
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{os.path.basename(path)} is not an object")
    return data


def logos_export():
    from e2proxy import logos
    with logos.custom_logos_lock:
        mapping = _strict_json(logos.CUSTOM_LOGOS_FILE)
        sources = _strict_json(logos.CUSTOM_LOGO_SOURCES_FILE)
        aliases = _strict_json(logos.LOGO_ALIASES_FILE)
    items = {}
    for name in mapping:
        if not _text(name):
            continue
        try:
            digest, size = _file_digest(logos.custom_logo_path(name))
        except OSError:
            continue
        if 100 < size <= MAX_BLOB_BYTES:
            source = sources.get(name)
            items["logo/" + name] = {"sha256": digest, "size": size,
                                     "source": source if isinstance(source, str) else ""}
    for name, target in aliases.items():
        if _text(name) and _text(target) and name != target:
            items["alias/" + name] = target
    return items


def logos_blob(item_id):
    from e2proxy import logos
    if not item_id.startswith("logo/"):
        return None
    name = item_id[len("logo/"):]
    with logos.custom_logos_lock:
        if name not in _strict_json(logos.CUSTOM_LOGOS_FILE):
            return None
    try:
        with open(logos.custom_logo_path(name), "rb") as file:
            return file.read(MAX_BLOB_BYTES + 1)
    except OSError:
        return None


def _store_logo(logos, name, value, fetch):
    if (not isinstance(value, dict) or not isinstance(value.get("sha256"), str)
            or type(value.get("size")) is not int or not 100 < value["size"] <= MAX_BLOB_BYTES):
        return False
    path = logos.custom_logo_path(name)
    try:
        if _file_digest(path)[0] == value["sha256"]:
            data = None
        else:
            raise OSError
    except OSError:
        data = fetch("logo/" + name)
        if (not isinstance(data, bytes) or len(data) != value["size"] or not data.startswith(_PNG)
                or hashlib.sha256(data).hexdigest() != value["sha256"]):
            return False
        os.makedirs(logos.CUSTOM_LOGO_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".sync-", suffix=".png", dir=logos.CUSTOM_LOGO_DIR)
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(data)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    source = value.get("source")
    with logos.custom_logos_lock:
        mapping = logos.load_custom_logos()
        mapping[name] = logos.logo_cache_filename(name)
        logos.save_custom_logos(mapping)
        logos._set_custom_logo_source(name, source if isinstance(source, str)
                                      and logos.is_public_url(source) else None)
    return True


def logos_apply(changes, fetch):
    from e2proxy import logos
    failed, aliases = [], {}
    for item_id, value in changes.items():
        kind, _, name = item_id.partition("/")
        if not _text(name):
            failed.append(item_id)
        elif kind == "logo":
            if value is None:
                logos.delete_custom_logo(name)
            else:
                try:
                    ok = _store_logo(logos, name, value, fetch)
                except Exception as error:
                    log.warning("Sync: custom logo %s not fetched: %s", name[:80], error)
                    ok = False
                if not ok:
                    failed.append(item_id)
        elif kind == "alias" and (value is None or (_text(value) and value != name)):
            aliases[name] = value
        else:
            failed.append(item_id)
    if aliases:
        with logos.custom_logos_lock:
            current = logos.load_logo_aliases()
            for name, target in aliases.items():
                if target is None:
                    current.pop(name, None)
                else:
                    current[name] = target
            os.makedirs(os.path.dirname(logos.LOGO_ALIASES_FILE), exist_ok=True)
            tmp = logos.LOGO_ALIASES_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as file:
                json.dump(current, file, indent=2, ensure_ascii=False, sort_keys=True)
            os.replace(tmp, logos.LOGO_ALIASES_FILE)
    logos.invalidate_logo_index()
    try:
        from e2proxy.epg import apply_custom_logos_to_epg_cache
        apply_custom_logos_to_epg_cache()
    except Exception:
        pass
    return failed


# ── IPTV providers (iptv.json, secret) ───────────────────────

def providers_export():
    from e2proxy import iptv
    with iptv._lock:
        providers = iptv._read()
    items = {"provider/" + p["id"]: p for p in providers if isinstance(p.get("id"), str)}
    items[ORDER] = [p["id"] for p in providers if isinstance(p.get("id"), str)]
    return items


def _valid_servers(iptv, value):
    try:
        iptv._validate_url(value.get("url", ""))
        urls = value.get("urls", [value.get("url")])
        if not isinstance(urls, list) or not 1 <= len(urls) <= 16:
            return False
        for url in urls:
            iptv._validate_url(url)
    except ValueError:
        return False
    return True


def _valid_credentials(value):
    return all(isinstance(value.get(key), str) and 0 < len(value[key]) <= 1024
               for key in ("username", "password"))


def _valid_provider(iptv, ident, value):
    from e2proxy import iptv_access
    if not isinstance(value, dict) or value.get("id") != ident or not _PROVIDER_ID.fullmatch(ident):
        return False
    if len(json.dumps(value)) > MAX_PROVIDER_BYTES or not _text(str(value.get("name", "")).strip(), 100):
        return False
    if not _valid_servers(iptv, value):
        return False
    return _valid_credentials(value) and iptv_access.valid_list(
        value.get("accesses", []), lambda access: _valid_servers(iptv, access)
        and _valid_credentials(access))


def providers_apply(changes, _fetch=None):
    from e2proxy import iptv
    failed, updates = [], {}
    for item_id, value in changes.items():
        if item_id == ORDER:
            if not isinstance(value, list):
                failed.append(item_id)
            continue
        ident = item_id[len("provider/"):]
        if not item_id.startswith("provider/") or (value is not None and not _valid_provider(iptv, ident, value)):
            failed.append(item_id)
            continue
        updates[ident] = value
    with iptv._lock:
        current = {p["id"]: p for p in iptv._read() if isinstance(p.get("id"), str)}
        order = changes.get(ORDER)
        keys = _ordered(current, order if isinstance(order, list) else list(current), updates)
        iptv._write([current[key] for key in keys])
    from e2proxy import iptv_adopt
    try:
        iptv_adopt.reconcile()
    except (OSError, ValueError, sqlite3.Error):
        log.exception("IPTV renewal: local selections could not be moved")  # retried hourly
    return failed


# ── Xtream gateway settings (xtream.json, secret) ────────────

def xtream_export():
    from e2proxy import iptv, xtream_config
    with xtream_config._lock:
        if not os.path.exists(os.path.join(iptv.DATA_DIR, "xtream.json")):
            return {}
        return {"settings": xtream_config._read()}


def xtream_apply(changes, _fetch=None):
    from e2proxy import iptv, jellyfin_sync, xtream_config
    if set(changes) != {"settings"}:
        return [key for key in changes if key != "settings"]
    value = changes["settings"]
    with xtream_config._lock:
        if value is None:
            try:
                os.unlink(os.path.join(iptv.DATA_DIR, "xtream.json"))
            except FileNotFoundError:
                pass
        elif xtream_config.valid(value):
            xtream_config._write(value)
        else:
            return ["settings"]
    jellyfin_sync.notify()
    return []


# ── selected movies, series and VOD folders (iptv_plex.sqlite3) ──

_VOD_KINDS = {"movie": ("movies", "item_id", "movies"), "series": ("series_rules", "series_id", "series")}


def _vod_name(name, ident):
    """Provider titles may contain tabs or line breaks, which peers would reject."""
    return " ".join(name.split())[:500] or ident


def vod_export():
    from e2proxy import iptv_backup, iptv_vod
    items = {}
    with closing(iptv_vod._db()) as db:
        db.execute("BEGIN")
        kinds = {}
        for ident, kind, name, position in db.execute("SELECT id,kind,name,position FROM vod_folders"):
            kinds[ident] = kind
            items[f"folder/{ident}"] = {"kind": kind, "name": name, "position": position}
        display = {row[:3]: row[3] for row in db.execute("SELECT kind,provider,item_id,name FROM display_names")}
        origins = {row[:3]: json.loads(row[3]) for row in db.execute(
            "SELECT kind,provider,item_id,origin FROM gateway_ids")}
        backups = iptv_backup.all_links(db)
        members = {}
        for folder, provider, ident in db.execute("SELECT folder_id,provider,item_id FROM vod_memberships"):
            members.setdefault((kinds.get(folder), provider, ident), []).append(folder)

        def common(kind, provider, ident):
            key = (kind, provider, ident)
            return {"display": display.get(key, ""), "folders": sorted(members.get(key, [])),
                    **({"gateway": origins[key]} if key in origins else {}),
                    **({"backup": backups[key]} if key in backups else {})}

        for provider, ident, name, extension in db.execute("SELECT provider,item_id,name,extension FROM movies"):
            items[f"movie/{provider}/{ident}"] = {
                "name": _vod_name(name, ident), "extension": extension, **common("movie", provider, ident)}
        for provider, ident, name, mode, seasons, episodes in db.execute(
                "SELECT provider,series_id,name,mode,seasons,episodes FROM series_rules"):
            items[f"series/{provider}/{ident}"] = {
                "name": _vod_name(name, ident), "mode": mode, "seasons": sorted(json.loads(seasons)),
                "episodes": sorted(json.loads(episodes)), **common("series", provider, ident)}
    return items


def _valid_vod_folder(ident, value):
    return (isinstance(value, dict) and value.get("kind") in _VOD_KINDS and _text(value.get("name"), 100)
            and type(value.get("position")) is int and 0 <= value["position"] <= 100000
            and (ident not in ("movies", "series")
                 or ident == _VOD_KINDS[value["kind"]][2]))


def _valid_origin(value):
    episodes = value.get("episodes") if isinstance(value, dict) else None
    return (isinstance(episodes, dict) and set(value) == {"provider", "id", "episodes"}
            and len(episodes) <= 5000
            and all(isinstance(ident, str) and bool(_PROVIDER_ID.match(ident))
                    for ident in (value["provider"], value["id"], *episodes, *episodes.values())))


def _valid_vod_item(kind, value):
    from e2proxy import iptv_backup

    if not isinstance(value, dict) or not _text(value.get("name")):
        return False
    if "gateway" in value and not _valid_origin(value["gateway"]):
        return False
    if "backup" in value and not iptv_backup.valid(kind, value["backup"]):
        return False
    display, folders = value.get("display"), value.get("folders")
    if (not isinstance(display, str) or len(display) > 200
            or any(ord(char) < 32 or char in "/\\" for char in display)
            or not isinstance(folders, list) or len(folders) > 100
            or not all(isinstance(folder, str) and _PROVIDER_ID.match(folder) for folder in folders)):
        return False
    if kind == "movie":
        return isinstance(value.get("extension"), str) and bool(
            re.fullmatch(r"[A-Za-z0-9]{1,10}", value["extension"]))
    seasons, episodes = value.get("seasons"), value.get("episodes")
    return (value.get("mode") in ("all", "custom")
            and isinstance(seasons, list) and len(seasons) <= 1000
            and all(type(season) is int and 0 <= season <= 999 for season in seasons)
            and isinstance(episodes, list) and len(episodes) <= 5000
            and all(isinstance(ident, str) and _PROVIDER_ID.match(ident) for ident in episodes))


def vod_join(item_id, local, remote):
    """Merge what two nodes selected before they first synced: customised beats default."""
    kind, _, ident = item_id.partition("/")
    if kind == "folder":
        if not _valid_vod_folder(ident, remote) or local["kind"] != remote["kind"]:
            return None
        default = {"movies": "Movies", "series": "Series"}.get(ident)
        names = {local["name"], remote["name"]} - {default}
        return {"kind": local["kind"], "name": max(names) if names else default,
                "position": min(local["position"], remote["position"])}, len(names) > 1
    if kind not in _VOD_KINDS or not _valid_vod_item(kind, remote):
        return None
    default = [_VOD_KINDS[kind][2]]
    folders = [value["folders"] for value in (local, remote) if value["folders"] not in ([], default)]
    displays = {local["display"], remote["display"]} - {""}
    merged = {"name": max(local["name"], remote["name"]), "display": max(displays, default=""),
              "folders": sorted(set().union(*folders)) if folders else default}
    if kind == "movie":
        merged["extension"] = max(local["extension"], remote["extension"])
    elif "all" in (local["mode"], remote["mode"]):
        merged.update(mode="all", seasons=[],
                      episodes=sorted({*local["episodes"], *remote["episodes"]}))
    else:
        merged.update(mode="custom", seasons=sorted({*local["seasons"], *remote["seasons"]}),
                      episodes=sorted({*local["episodes"], *remote["episodes"]}))
    for field in ("gateway", "backup"):
        known = [value[field] for value in (local, remote) if value.get(field)]
        if known:
            merged[field] = max(known, key=lambda entry: json.dumps(entry, sort_keys=True))
    return (merged, len(displays) > 1) if _valid_vod_item(kind, merged) else None


def _remove_vod(db, kind, provider, ident):
    table, column, _ = _VOD_KINDS[kind]
    db.execute(f"DELETE FROM {table} WHERE provider=? AND {column}=?", (provider, ident))
    for table in ("display_names", "gateway_ids", "backups"):
        db.execute(f"DELETE FROM {table} WHERE provider=? AND kind=? AND item_id=?", (provider, kind, ident))
    if kind == "series":
        db.execute("DELETE FROM episodes WHERE provider=? AND series_id=?", (provider, ident))


def _store_vod(db, kind, provider, ident, value):
    """Write one selection; True when its episodes have to be loaded."""
    from e2proxy import iptv_backup

    load = False
    if kind == "movie":
        db.execute("INSERT OR REPLACE INTO movies VALUES (?,?,?,?)",
                   (provider, ident, value["name"], value["extension"]))
    else:
        rule = (value["mode"], json.dumps(value["seasons"], separators=(",", ":")),
                json.dumps(value["episodes"], separators=(",", ":")))
        load = db.execute("SELECT mode,seasons,episodes FROM series_rules WHERE provider=? AND series_id=?",
                          (provider, ident)).fetchone() != rule
        db.execute("INSERT OR REPLACE INTO series_rules VALUES (?,?,?,?,?,?)",
                   (provider, ident, value["name"], *rule))
        if load and value["mode"] == "custom":
            keep, seasons = set(value["episodes"]), set(value["seasons"])
            stale = [row[0] for row in db.execute(
                "SELECT episode_id,season FROM episodes WHERE provider=? AND series_id=?",
                (provider, ident)).fetchall() if row[0] not in keep and row[1] not in seasons]
            db.executemany("DELETE FROM episodes WHERE provider=? AND series_id=? AND episode_id=?",
                           [(provider, ident, episode) for episode in stale])
    if value["display"]:
        db.execute("INSERT OR REPLACE INTO display_names VALUES (?,?,?,?)",
                   (provider, kind, ident, value["display"]))
    else:
        db.execute("DELETE FROM display_names WHERE provider=? AND kind=? AND item_id=?",
                   (provider, kind, ident))
    db.execute("DELETE FROM gateway_ids WHERE provider=? AND kind=? AND item_id=?", (provider, kind, ident))
    if value.get("gateway"):
        db.execute("INSERT INTO gateway_ids VALUES (?,?,?,?)",
                   (provider, kind, ident, json.dumps(value["gateway"], separators=(",", ":"))))
    if iptv_backup.put(db, kind, provider, ident, value.get("backup")) and value.get("backup"):
        load = load or kind == "series"
    if kind == "series":
        from e2proxy import iptv_vod
        iptv_vod.prune_series_exclusions(db, provider, ident)
    return load


def _set_vod_folders(db, kind, provider, ident, folders):
    db.execute("""DELETE FROM vod_memberships WHERE provider=? AND item_id=?
                  AND folder_id IN (SELECT id FROM vod_folders WHERE kind=?)""", (provider, ident, kind))
    known = {row[0] for row in db.execute("SELECT id FROM vod_folders WHERE kind=?", (kind,))}
    db.executemany("INSERT INTO vod_memberships VALUES (?,?,?)",
                   [(folder, provider, ident)
                    for folder in sorted(known & set(folders)) or [_VOD_KINDS[kind][2]]])


def vod_apply(changes, _fetch=None):
    from e2proxy import iptv_vod
    failed, load = [], []
    try:
        with closing(iptv_vod._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            kinds = dict(db.execute("SELECT id,kind FROM vod_folders"))
            selections, removed = [], []
            for item_id, value in changes.items():
                kind, _, rest = item_id.partition("/")
                if kind == "folder":
                    if not _PROVIDER_ID.match(rest) or value is None and rest in ("movies", "series"):
                        failed.append(item_id)
                    elif value is None:
                        removed.append(rest)
                    elif not _valid_vod_folder(rest, value) or kinds.get(rest, value["kind"]) != value["kind"]:
                        failed.append(item_id)
                    else:
                        db.execute("INSERT OR REPLACE INTO vod_folders VALUES (?,?,?,?)",
                                   (rest, value["kind"], value["name"], value["position"]))
                    continue
                provider, _, ident = rest.partition("/")
                if (kind not in _VOD_KINDS or not _PROVIDER_ID.match(provider) or not _PROVIDER_ID.match(ident)
                        or value is not None and not _valid_vod_item(kind, value)):
                    failed.append(item_id)
                else:
                    selections.append((kind, provider, ident, value))
            for kind, provider, ident, value in selections:
                if value is None:
                    _remove_vod(db, kind, provider, ident)
                    db.execute("""DELETE FROM vod_memberships WHERE provider=? AND item_id=?
                                  AND folder_id IN (SELECT id FROM vod_folders WHERE kind=?)""",
                               (provider, ident, kind))
                    continue
                if _store_vod(db, kind, provider, ident, value):
                    load.append((provider, ident))
                _set_vod_folders(db, kind, provider, ident, value["folders"])
            for ident in removed:
                default = _VOD_KINDS[kinds[ident]][2] if ident in kinds else None
                if default:
                    db.execute("""INSERT OR IGNORE INTO vod_memberships
                        SELECT ?,a.provider,a.item_id FROM vod_memberships a
                        WHERE a.folder_id=? AND NOT EXISTS
                          (SELECT 1 FROM vod_memberships other JOIN vod_folders f ON f.id=other.folder_id
                           WHERE other.folder_id<>a.folder_id AND f.kind=?
                           AND other.provider=a.provider AND other.item_id=a.item_id)""",
                               (default, ident, kinds[ident]))
                db.execute("DELETE FROM vod_memberships WHERE folder_id=?", (ident,))
                db.execute("DELETE FROM vod_folders WHERE id=?", (ident,))
    except (OSError, sqlite3.Error) as error:
        log.error("Synced VOD selection could not be saved: %s", type(error).__name__)
        return list(changes)
    if len(failed) < len(changes):
        iptv_vod._selection_changed()
    if load:
        iptv_vod.load_synced_series(load)
    return failed


def vod_exclusions_export():
    from e2proxy import iptv_vod
    with closing(iptv_vod._db()) as db:
        return {f"{provider}/{ident}": {"seasons": json.loads(seasons), "episodes": json.loads(episodes)}
                for provider, ident, seasons, episodes in db.execute(
                    "SELECT provider,series_id,seasons,episodes FROM series_exclusions")}


def _valid_exclusions(value):
    return (isinstance(value, dict) and set(value) == {"seasons", "episodes"} and
            isinstance(value["seasons"], list) and len(value["seasons"]) <= 1000 and
            all(type(season) is int and 0 <= season <= 999 for season in value["seasons"]) and
            isinstance(value["episodes"], list) and len(value["episodes"]) <= 5000 and
            all(isinstance(ident, str) and _PROVIDER_ID.fullmatch(ident) for ident in value["episodes"]) and
            len(json.dumps(value, separators=(",", ":")).encode()) <= 256 * 1024)


def vod_exclusions_apply(changes, _fetch=None):
    from e2proxy import iptv_vod
    failed, reload = [], []
    try:
        with closing(iptv_vod._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for key, value in changes.items():
                provider, _, ident = key.partition("/")
                # Deletions/missing legacy fields cannot erase durable negative rules.
                if (not _PROVIDER_ID.fullmatch(provider) or not _PROVIDER_ID.fullmatch(ident) or
                        not _valid_exclusions(value)):
                    failed.append(key)
                    continue
                iptv_vod.store_series_exclusions(db, provider, ident, set(value["seasons"]), set(value["episodes"]))
                reload.append((provider, ident))
    except (OSError, sqlite3.Error) as error:
        log.error("Synced series exclusions could not be saved: %s", type(error).__name__)
        return list(changes)
    if reload:
        iptv_vod._selection_changed()
        iptv_vod.load_synced_series(reload)
    return failed


def vod_exclusions_join(_key, local, remote):
    if not _valid_exclusions(local) or not _valid_exclusions(remote):
        return None
    merged = {key: sorted(set(local[key]) | set(remote[key])) for key in ("seasons", "episodes")}
    return (merged, local != remote) if _valid_exclusions(merged) else None


def wz_users_export():
    from e2proxy import wurlitzer_users
    return {user["id"]: wurlitzer_users.shared(user) for user in wurlitzer_users.users()}


def wz_users_apply(changes, _fetch=None):
    from e2proxy import wurlitzer_users
    return wurlitzer_users.apply_shared(changes)


def wz_users_merge(_user_id, winner, loser):
    """A removed or deactivated login must not come back through a concurrent edit."""
    if winner is None or loser is None:
        return None
    return {**winner, "active": winner["active"] and loser["active"],
            "epoch": max(winner["epoch"], loser["epoch"])}


def _per_user_export(export):
    """The same items as the shared selection, per Wurlitzer user: ``<user id>/<item>``."""
    from e2proxy import wurlitzer_users

    def run():
        result = {}
        for user in wurlitzer_users.users():
            with wurlitzer_users.use(user):
                result.update({f"{user['id']}/{key}": value for key, value in export().items()})
        return result
    return run


def _per_user_apply(apply):
    from e2proxy import wurlitzer_users

    def run(changes, _fetch=None):
        known = {user["id"]: user for user in wurlitzer_users.users()}
        grouped, failed = {}, []
        for item_id, value in changes.items():
            user_id, _, key = item_id.partition("/")
            if user_id in known:
                grouped.setdefault(user_id, {})[key] = value
            elif value is not None:
                failed.append(item_id)  # retried once the user is here (or removed there)
        for user_id, subset in grouped.items():
            with wurlitzer_users.use(known[user_id]):
                failed += [f"{user_id}/{key}" for key in apply(subset)]
        return failed
    return run


# A user's series rule is shared element by element (every chosen or excluded season and
# episode is its own item), so concurrent additions and removals on two nodes never
# overwrite each other. Only the series itself and its mode travel in ``wz_vod``.
_RULE_LISTS = ("pick-season", "pick-episode", "skip-season", "skip-episode")
_NO_PICKS = {"seasons": [], "episodes": []}


def _wz_vod_export():
    return {key: {k: v for k, v in value.items() if k not in _NO_PICKS} if key.startswith("series/")
            else value for key, value in vod_export().items()}


def _wz_vod_apply(changes, _fetch=None):
    from e2proxy import iptv_vod
    complete = {}
    with closing(iptv_vod._db()) as db:
        for key, value in changes.items():
            if key.startswith("series/") and isinstance(value, dict):
                rule = db.execute("SELECT seasons,episodes FROM series_rules WHERE provider=? AND series_id=?",
                                  tuple(key.split("/", 2)[1:])).fetchone()
                value = {**value, **({"seasons": json.loads(rule[0]), "episodes": json.loads(rule[1])}
                                     if rule else _NO_PICKS)}
            complete[key] = value
    return vod_apply(complete)


def wz_vod_join(item_id, local, remote):
    key = item_id.partition("/")[2]
    if not key.startswith("series/"):
        return vod_join(key, local, remote)
    joined = vod_join(key, {**local, **_NO_PICKS}, {**remote, **_NO_PICKS})
    return joined and ({k: v for k, v in joined[0].items() if k not in _NO_PICKS}, joined[1])


def wz_vod_merge(item_id, winner, loser):
    """"All episodes" must survive a concurrent change of the same series entry."""
    if winner and loser and item_id.split("/")[1] == "series" and "all" in (winner["mode"], loser["mode"]):
        return {**winner, "mode": "all"}
    return NotImplemented


def _wz_rules_export():
    from e2proxy import iptv_vod
    items = {}
    with closing(iptv_vod._db()) as db:
        db.execute("BEGIN")
        for lists, rows in (
                (_RULE_LISTS[:2], db.execute("SELECT provider,series_id,seasons,episodes FROM series_rules")),
                (_RULE_LISTS[2:], db.execute("SELECT * FROM series_exclusions"))):
            for provider, series, *values in rows.fetchall():
                for name, value in zip(lists, values):
                    items.update({f"{provider}/{series}/{name}/{entry}": True for entry in json.loads(value)})
    return items


def _wz_rules_apply(changes, _fetch=None):
    from e2proxy import iptv_vod
    failed, grouped, reload = [], {}, []
    for key, value in changes.items():
        provider, series, name, entry = (key.split("/") + [""] * 4)[:4]
        if name.endswith("season"):
            entry = int(entry) if entry.isdigit() and int(entry) <= 999 else None
        elif not _PROVIDER_ID.fullmatch(entry):
            entry = None
        if (entry is None or name not in _RULE_LISTS or value not in (True, None)
                or not _PROVIDER_ID.fullmatch(provider) or not _PROVIDER_ID.fullmatch(series)):
            failed.append(key)
        else:
            grouped.setdefault((provider, series), []).append((key, name, entry, value))
    try:
        with closing(iptv_vod._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for (provider, series), elements in grouped.items():
                rule = db.execute("SELECT seasons,episodes FROM series_rules WHERE provider=? AND series_id=?",
                                  (provider, series)).fetchone()
                lists = dict(zip(_RULE_LISTS, [set(json.loads(v)) for v in rule or ("[]", "[]")] +
                                 list(iptv_vod.series_exclusions(db, provider, series))))
                for key, name, entry, value in elements:
                    if value and not rule and name.startswith("pick"):
                        failed.append(key)  # retried in case the series itself arrives later
                    elif value:
                        lists[name].add(entry)
                    else:
                        lists[name].discard(entry)
                if any(len(lists[name]) > (1000 if name.endswith("season") else iptv_vod.MAX_EPISODES)
                       for name in _RULE_LISTS):
                    failed += [element[0] for element in elements]
                    continue
                picks = [iptv_vod._json_text(sorted(lists[name])) for name in _RULE_LISTS[:2]]
                if rule:
                    db.execute("UPDATE series_rules SET seasons=?,episodes=? WHERE provider=? AND series_id=?",
                               (*picks, provider, series))
                    reload.append((provider, series))
                iptv_vod.store_series_exclusions(db, provider, series,
                                                 lists["skip-season"], lists["skip-episode"])
    except (OSError, sqlite3.Error) as error:
        log.error("Synced series rules could not be saved: %s", type(error).__name__)
        return list(changes)
    if grouped:
        iptv_vod._selection_changed()
    if reload:
        iptv_vod.load_synced_series(reload)
    return failed


def default_domains():
    """Domains in apply order (bouquets before favorites: memberships need the bouquets)."""
    return [
        Domain("profiles", profiles_export, profiles_apply, local=_profile_local),
        Domain("folders", folders_export, folders_apply),
        Domain("favorites", favorites_export, favorites_apply),
        Domain("policies", policies_export, policies_apply),
        Domain("logos", logos_export, logos_apply, blob=logos_blob),
        Domain("iptv", providers_export, providers_apply, roles=IPTV_ROLES, secret=True),
        Domain("vod", vod_export, vod_apply, roles=IPTV_ROLES, join=vod_join),
        Domain("vod_exclusions", vod_exclusions_export, vod_exclusions_apply,
               roles=IPTV_ROLES, join=vod_exclusions_join),
        # Wurlitzer users before their lists: a new user's items need the login first.
        Domain("wz_users", wz_users_export, wz_users_apply, roles=IPTV_ROLES, secret=True,
               merge=wz_users_merge),
        Domain("wz_vod", _per_user_export(_wz_vod_export), _per_user_apply(_wz_vod_apply),
               roles=IPTV_ROLES, join=wz_vod_join, merge=wz_vod_merge),
        Domain("wz_vod_rules", _per_user_export(_wz_rules_export), _per_user_apply(_wz_rules_apply),
               roles=IPTV_ROLES),
        Domain("xtream", xtream_export, xtream_apply, roles=IPTV_ROLES, secret=True),
    ]
