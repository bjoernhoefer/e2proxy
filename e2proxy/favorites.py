"""Favorite channels (favorites.json)."""
import json
import os
import hashlib
import glob
import re
import tempfile
import threading
import time

from e2proxy.paths import FAVORITES_FILE
from e2proxy.logs import log
from e2proxy.config import get_config, update_config

# ── Favorites Management ──────────────────────────────────

favorites_lock = threading.Lock()
DEFAULT_FOLDER_ID = "favorites"
DEFAULT_FOLDER_NAME = "Favoriten"
_FOLDER_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
JELLYFIN_SCOPES = ("all", "selected")
EXPORT_TARGETS = ("jellyfin", "plex", "enigma")


def _folder_export(ident, item, previous=None):
    """Keep legacy exports; new bouquet defaults are supplied by the save path."""
    previous = previous or {}
    result = {}
    for target in EXPORT_TARGETS:
        enabled = item.get(target, previous.get(target, True))
        result[target] = enabled if type(enabled) is bool else True
    default_scope = "selected" if ident == DEFAULT_FOLDER_ID else "all"
    scope = item.get("jellyfin_scope", previous.get("jellyfin_scope", default_scope))
    result["jellyfin_scope"] = scope if scope in JELLYFIN_SCOPES else default_scope
    return result


def bouquet_memberships(favorite):
    """Custom bouquets replace the implicit legacy Favorites membership."""
    memberships = favorite.get("folders") or [DEFAULT_FOLDER_ID]
    custom = [ident for ident in memberships if ident != DEFAULT_FOLDER_ID]
    return custom or [DEFAULT_FOLDER_ID]


def exports_favorite(favorite, bouquet, target):
    if bouquet["id"] not in bouquet_memberships(favorite) or bouquet.get(target) is False:
        return False
    if target == "jellyfin":
        scope = bouquet.get("jellyfin_scope", "selected" if bouquet["id"] == DEFAULT_FOLDER_ID else "all")
        if scope == "all":
            return True
    return favorite.get(target) is not False


def normalize_ref(ref):
    if isinstance(ref, str) and "_" in ref and ":" not in ref and not ref.startswith("iptv_"):
        ref = ref.replace("_", ":")
        if not ref.endswith(":"):
            ref += ":"
    return ref


def channel_id(ref):
    """Stable catalog identity for a legacy reference."""
    return hashlib.sha256(ref.encode("utf-8")).hexdigest()


def find_by_ref(favorites, ref):
    """Find a channel by an active source or a merged legacy identity."""
    return next((fav for fav in favorites if ref in source_refs(fav)
                 or ref in fav.get("legacy_refs", [])), None)


def _folder_id_for_name(name):
    if name.casefold() == DEFAULT_FOLDER_NAME.casefold():
        return DEFAULT_FOLDER_ID
    digest = hashlib.sha1(name.casefold().encode("utf-8")).hexdigest()[:12]
    return f"folder-{digest}"


def _configured_folders():
    raw = get_config().get("channel_folders", [])
    folders = []
    seen = set()
    if isinstance(raw, list):
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                continue
            ident = item.get("id")
            name = item.get("name")
            if (not isinstance(ident, str) or not _FOLDER_ID_RE.fullmatch(ident)
                    or not isinstance(name, str) or not name.strip()
                    or len(name.strip()) > 100 or ident in seen):
                continue
            position = item.get("position", index)
            folders.append({
                "id": ident,
                "name": name.strip(),
                "position": position if isinstance(position, int) and not isinstance(position, bool)
                else index,
                **_folder_export(ident, item),
            })
            seen.add(ident)
    if DEFAULT_FOLDER_ID not in seen:
        folders.append({"id": DEFAULT_FOLDER_ID, "name": DEFAULT_FOLDER_NAME,
                        "position": 0 if not folders else len(folders),
                        **_folder_export(DEFAULT_FOLDER_ID, {})})
    folders.sort(key=lambda item: (item["position"], item["name"].casefold()))
    for position, folder in enumerate(folders):
        folder["position"] = position
    return folders


def channel_folder_definitions():
    """Ordered folder definitions without favorite counts (config sync export)."""
    return _configured_folders()


def _migrate_favorites(raw):
    if not isinstance(raw, list):
        raise ValueError("Invalid favorites data")
    folders = _configured_folders()
    by_name = {folder["name"].casefold(): folder for folder in folders}
    changed = False
    used_numbers = {
        favorite.get("channel_number") for favorite in raw
        if isinstance(favorite, dict) and isinstance(favorite.get("channel_number"), int)
        and not isinstance(favorite.get("channel_number"), bool)
        and 1 <= favorite["channel_number"] <= 99999
    }
    assigned_numbers = set()
    next_number = max(used_numbers, default=0) + 1
    from e2proxy import xtream_config  # lazy: avoid import cycles
    provider_id = xtream_config.get_settings().get("provider_id", "")
    for favorite in raw:
        if not isinstance(favorite, dict):
            raise ValueError("Invalid favorite entry")
        ref = favorite.get("ref")
        if isinstance(ref, str) and ref and not favorite.get("channel_id"):
            favorite["channel_id"] = channel_id(ref)
            changed = True
        memberships = favorite.get("folders")
        if not isinstance(memberships, list):
            memberships = [DEFAULT_FOLDER_ID]
            group = favorite.get("group")
            if isinstance(group, str) and group.strip():
                name = group.strip()[:100]
                folder = by_name.get(name.casefold())
                if folder is None:
                    ident = _folder_id_for_name(name)
                    folder = {"id": ident, "name": name, "position": len(folders),
                              **_folder_export(ident, {})}
                    folders.append(folder)
                    by_name[name.casefold()] = folder
                    changed = True
                memberships.append(folder["id"])
            favorite["folders"] = list(dict.fromkeys(bouquet_memberships({"folders": memberships})))
            changed = True
        else:
            valid = list(dict.fromkeys(
                ident for ident in memberships
                if isinstance(ident, str) and any(f["id"] == ident for f in folders)))
            valid = bouquet_memberships({"folders": valid})
            if valid != memberships:
                favorite["folders"] = valid
                changed = True
        sources = favorite.get("sources", [])
        if not isinstance(sources, list):
            favorite["sources"] = []
            changed = True
        folder_sources = favorite.get("folder_sources", {})
        if not isinstance(folder_sources, dict):
            favorite["folder_sources"] = {}
            changed = True
        export_refs = favorite.get("export_source_refs")
        if not isinstance(export_refs, dict):
            export_refs = {}
            favorite["export_source_refs"] = export_refs
            changed = True
        for folder in favorite["folders"]:
            if folder in export_refs:
                continue
            override = favorite.get("folder_sources", {}).get(folder)
            primary = normalize_ref(favorite.get("ref", ""))
            ordered = ([override] if override else list(dict.fromkeys([primary, *source_refs(favorite)])))
            selected = next((value for value in ordered if isinstance(value, str) and value
                             and (not value.startswith("iptv:")
                                  or (provider_id and value.startswith(f"iptv:{provider_id}:")))), None)
            if selected:
                export_refs[folder] = selected
                changed = True
        # Favorites from before v8.0 stay visible in Jellyfin until switched off.
        if type(favorite.get("jellyfin")) is not bool:
            favorite["jellyfin"] = True
            changed = True
        for target in ("plex", "enigma"):
            if type(favorite.get(target)) is not bool:
                favorite[target] = True
                changed = True
        if "custom_name" in favorite and type(favorite["custom_name"]) is not bool:
            favorite["custom_name"] = bool(favorite["custom_name"])
            changed = True
        if "epg_ref" in favorite:
            epg_ref = favorite["epg_ref"]
            if not isinstance(epg_ref, str) or not epg_ref or len(epg_ref) > 500:
                del favorite["epg_ref"]
                changed = True
            elif normalize_ref(epg_ref) != epg_ref:
                favorite["epg_ref"] = normalize_ref(epg_ref)
                changed = True
        number = favorite.get("channel_number")
        if (not isinstance(number, int) or isinstance(number, bool)
                or not 1 <= number <= 99999 or number in assigned_numbers):
            if next_number > 99999:
                next_number = 1
            while next_number in used_numbers:
                next_number += 1
                if next_number > 99999:
                    raise ValueError("No channel numbers available")
            favorite["channel_number"] = next_number
            used_numbers.add(next_number)
            next_number += 1
            changed = True
        assigned_numbers.add(favorite["channel_number"])
    configured = get_config().get("channel_folders")
    if configured != folders:
        cfg = get_config()
        cfg["channel_folders"] = folders
        changed = bool(update_config(cfg)) or changed
    return changed


def load_favorites(*, strict=False):
    try:
        if os.path.exists(FAVORITES_FILE):
            try:
                with open(FAVORITES_FILE, encoding="utf-8") as f:
                    favorites = json.load(f)
                if _migrate_favorites(favorites):
                    save_favorites(favorites)
                return favorites
            except (ValueError, UnicodeError):
                if not strict:
                    os.replace(FAVORITES_FILE, f"{FAVORITES_FILE}.corrupt-{time.time_ns()}")
                raise
        if glob.glob(FAVORITES_FILE + ".corrupt-*"):
            raise ValueError("Favorites file was quarantined")
    except (OSError, ValueError, UnicodeError) as e:
        log.warning(f"Favoriten laden fehlgeschlagen: {e}")
        if strict:
            raise
    return []

def _notify_jellyfin():
    from e2proxy import jellyfin_sync  # lazy: jellyfin_sync imports the gateway, which imports us

    jellyfin_sync.notify()


def _fetch_catalogue_rows():
    from e2proxy import central_catalog  # lazy: it imports the catalogue, which imports us

    central_catalog.schedule()


def save_favorites(favs):
    try:
        directory = os.path.dirname(FAVORITES_FILE)
        os.makedirs(directory, exist_ok=True)
        fd, path = tempfile.mkstemp(prefix=".favorites-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(favs, f, indent=2, ensure_ascii=False)
            os.replace(path, FAVORITES_FILE)
        finally:
            if os.path.exists(path):
                os.unlink(path)
        _notify_jellyfin()
        _fetch_catalogue_rows()
        return True
    except Exception as e:
        log.error(f"Favoriten speichern fehlgeschlagen: {e}")
        return False

def get_favorites():
    with favorites_lock:
        return load_favorites()


def migrate_favorite_data(favorites):
    return _migrate_favorites(favorites)


def get_channel_folders():
    """Return ordered folder metadata with current favorite counts."""
    with favorites_lock:
        favorites = load_favorites()
        folders = _configured_folders()
        counts = {folder["id"]: 0 for folder in folders}
        for favorite in favorites:
            for ident in favorite.get("folders", [DEFAULT_FOLDER_ID]):
                if ident in counts:
                    counts[ident] += 1
        return [{**folder, "channel_count": counts[folder["id"]]} for folder in folders]


def save_channel_folders(data):
    """Validate and atomically replace the ordered folder definitions."""
    if not isinstance(data, list) or len(data) > 100:
        raise ValueError("Expected at most 100 channel folders")
    current = {folder["id"]: folder for folder in _configured_folders()}
    folders = []
    ids, names = set(), set()
    for position, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValueError("Invalid channel folder")
        ident = item.get("id")
        name = item.get("name", "")
        if not isinstance(ident, str) or not _FOLDER_ID_RE.fullmatch(ident):
            raise ValueError("Invalid channel folder id")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            raise ValueError("Invalid channel folder name")
        if ident in ids or name.strip().casefold() in names:
            raise ValueError("Channel folder ids and names must be unique")
        requested_position = item.get("position", position)
        if (not isinstance(requested_position, int)
                or isinstance(requested_position, bool)
                or not 0 <= requested_position <= 9999):
            raise ValueError("Invalid channel folder position")
        for target in EXPORT_TARGETS:
            if target in item and type(item[target]) is not bool:
                raise ValueError(f"Invalid channel bouquet {target} flag")
        if "jellyfin_scope" in item and item["jellyfin_scope"] not in JELLYFIN_SCOPES:
            raise ValueError("Invalid channel folder Jellyfin scope")
        ids.add(ident)
        names.add(name.strip().casefold())
        # New bouquets require an explicit opt-in for every client.
        previous = current.get(ident, {**dict.fromkeys(EXPORT_TARGETS, False),
                                       "jellyfin_scope": "selected"})
        folders.append({"id": ident, "name": name.strip(),
                        "position": requested_position,
                        **_folder_export(ident, item, previous)})
    if DEFAULT_FOLDER_ID not in ids:
        if DEFAULT_FOLDER_NAME.casefold() in names:
            raise ValueError("The default folder name is reserved for id 'favorites'")
        folders.insert(0, {"id": DEFAULT_FOLDER_ID, "name": DEFAULT_FOLDER_NAME, "position": 0,
                           **_folder_export(DEFAULT_FOLDER_ID, {},
                                            current.get(DEFAULT_FOLDER_ID))})
        for position, folder in enumerate(folders):
            folder["position"] = position
    folders.sort(key=lambda item: item["position"])
    for position, folder in enumerate(folders):
        folder["position"] = position
    cfg = get_config()
    cfg["channel_folders"] = folders
    if not update_config(cfg):
        raise OSError("Could not save channel folders")
    _notify_jellyfin()
    return get_channel_folders()


def add_iptv_favorite(data):
    if not isinstance(data, dict):
        return {"ok": False, "message": "Favorite needs a valid IPTV ref and name"}, 400
    ref, name = data.get("ref"), data.get("name")
    parts = ref.split(":") if isinstance(ref, str) else []
    if (len(parts) != 3 or parts[0] != "iptv" or not all(parts[1:]) or len(ref) > 500 or
            not isinstance(name, str) or not name.strip() or len(name) > 500):
        return {"ok": False, "message": "Favorite needs a valid IPTV ref and name"}, 400
    with favorites_lock:
        try:
            favs = load_favorites(strict=True)
        except (OSError, ValueError):
            return {"ok": False, "message": "Could not read favorites"}, 500
        if not isinstance(favs, list) or any(
                not isinstance(fav, dict) or not isinstance(fav.get("ref"), str) for fav in favs):
            log.error("Favoriten hinzufügen fehlgeschlagen: ungültiges Datenformat")
            return {"ok": False, "message": "Invalid favorites data"}, 500
        if any(ref in source_refs(fav) for fav in favs):
            return {"ok": True, "added": False}, 200
        if len(favs) >= 2000:
            return {"ok": False, "message": "Maximum of 2000 favorites reached"}, 400
        used_numbers = {
            fav.get("channel_number") for fav in favs
            if isinstance(fav.get("channel_number"), int)
        }
        next_number = max(used_numbers or {0}) + 1
        if next_number > 99999:
            next_number = 1
        while next_number in used_numbers:
            next_number += 1
            if next_number > 99999:
                return {"ok": False, "message": "No channel numbers available"}, 400
        favs.append({"ref": ref, "name": name.strip(), "folders": [DEFAULT_FOLDER_ID],
                     "folder_sources": {}, "channel_number": next_number,
                     "jellyfin": False, "plex": True, "enigma": True})
        if not save_favorites(favs):
            return {"ok": False, "message": "Could not save favorite"}, 500
    log.info("IPTV-Favorit hinzugefügt: %s", ref)
    return {"ok": True, "added": True}, 200


def source_refs(favorite, preferred_providers=()):
    refs = [normalize_ref(favorite.get("ref", ""))]
    sources = favorite.get("sources", [])
    if isinstance(sources, list):
        refs.extend(normalize_ref(ref) for ref in sources if isinstance(ref, str))
    preferred = set(preferred_providers)

    def priority(ref):
        if ref.startswith("iptv:"):
            provider_id = ref.split(":", 2)[1]
            return (0 if provider_id in preferred else 1, refs.index(ref))
        return (2, refs.index(ref))

    return sorted(dict.fromkeys(ref for ref in refs if ref), key=priority)


def resolve_favorite_channel(favorite, channels, preferred_providers=()):
    by_ref = {channel.get("ref"): channel for channel in channels}
    return next((by_ref[ref] for ref in source_refs(favorite, preferred_providers)
                 if ref in by_ref), None)


