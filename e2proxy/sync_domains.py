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
import tempfile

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


def _valid_provider(iptv, ident, value):
    if not isinstance(value, dict) or value.get("id") != ident or not _PROVIDER_ID.fullmatch(ident):
        return False
    if len(json.dumps(value)) > MAX_PROVIDER_BYTES or not _text(str(value.get("name", "")).strip(), 100):
        return False
    try:
        iptv._validate_url(value.get("url", ""))
        urls = value.get("urls", [value.get("url")])
        if not isinstance(urls, list) or not 1 <= len(urls) <= 16:
            return False
        for url in urls:
            iptv._validate_url(url)
    except ValueError:
        return False
    return all(isinstance(value.get(key), str) and 0 < len(value[key]) <= 1024
               for key in ("username", "password"))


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


def default_domains():
    """Domains in apply order (bouquets before favorites: memberships need the bouquets)."""
    return [
        Domain("profiles", profiles_export, profiles_apply, local=_profile_local),
        Domain("folders", folders_export, folders_apply),
        Domain("favorites", favorites_export, favorites_apply),
        Domain("policies", policies_export, policies_apply),
        Domain("logos", logos_export, logos_apply, blob=logos_blob),
        Domain("iptv", providers_export, providers_apply, roles=IPTV_ROLES, secret=True),
        Domain("xtream", xtream_export, xtream_apply, roles=IPTV_ROLES, secret=True),
    ]
