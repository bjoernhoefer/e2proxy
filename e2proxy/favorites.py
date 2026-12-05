"""Favorite channels (favorites.json)."""
import json
import os
import tempfile
import threading

from e2proxy.paths import FAVORITES_FILE
from e2proxy.logs import log

# ── Favorites Management ──────────────────────────────────

favorites_lock = threading.Lock()


def normalize_ref(ref):
    if isinstance(ref, str) and "_" in ref and ":" not in ref and not ref.startswith("iptv_"):
        ref = ref.replace("_", ":")
        if not ref.endswith(":"):
            ref += ":"
    return ref


def load_favorites(*, strict=False):
    try:
        if os.path.exists(FAVORITES_FILE):
            with open(FAVORITES_FILE, 'r') as f:
                return json.load(f)
    except Exception as e:
        log.warning(f"Favoriten laden fehlgeschlagen: {e}")
        if strict:
            raise
    return []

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
        return True
    except Exception as e:
        log.error(f"Favoriten speichern fehlgeschlagen: {e}")
        return False

def get_favorites():
    with favorites_lock:
        return load_favorites()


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
        favs.append({"ref": ref, "name": name.strip()})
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


