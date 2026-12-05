"""Favorite channels (favorites.json)."""
import json
import os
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


def load_favorites():
    try:
        if os.path.exists(FAVORITES_FILE):
            with open(FAVORITES_FILE, 'r') as f:
                return json.load(f)
    except Exception as e:
        log.warning(f"Favoriten laden fehlgeschlagen: {e}")
    return []

def save_favorites(favs):
    try:
        os.makedirs(os.path.dirname(FAVORITES_FILE), exist_ok=True)
        with open(FAVORITES_FILE, 'w') as f:
            json.dump(favs, f, indent=2, ensure_ascii=False)
        return True
    except Exception as e:
        log.error(f"Favoriten speichern fehlgeschlagen: {e}")
        return False

def get_favorites():
    with favorites_lock:
        return load_favorites()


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


