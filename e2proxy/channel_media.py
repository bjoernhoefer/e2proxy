"""Channel logos and EPG links shared between SAT and IPTV favorites.

IPTV favorites often mirror SAT channels under another name. This module lets a
favorite reuse an existing logo (logo alias, stored once) and the EPG of another
channel (``epg_ref`` on the favorite). The guide priority for a favorite is
Xtream provider EPG → linked/own SAT EPG → online source (see ``epg.py``).
"""
import re
import os
import threading
import time

from e2proxy import extensions, logos, online_epg  # imports feed routes
from e2proxy.channels import channel_cache, channel_cache_lock
from e2proxy.favorites import favorites_lock, load_favorites, normalize_ref, save_favorites

MAX_CANDIDATES = 50
_CHANNEL_ATTR = re.compile(r'<programme [^>]*channel="([^"]+)"')
_epg_ids = {"stamp": None, "ids": frozenset()}
_epg_ids_lock = threading.Lock()


def sat_channel_names():
    with channel_cache_lock:
        channels = list(channel_cache.get("channels", []))
    return {normalize_ref(ch["ref"]): ch["name"] for ch in channels
            if not ch.get("ref", "").startswith("iptv:")}


def _iptv_item(ref):
    from e2proxy import iptv_catalog

    try:
        _, provider_id, item_id = ref.split(":", 2)
        return iptv_catalog.get_live_item(provider_id, item_id)
    except (ValueError, OSError, Exception):  # absent catalogue or damaged database
        return None


def channel_name(ref, fallback="", sat_names=None):
    """Original channel name of ``ref`` (the key used for logos)."""
    ref = normalize_ref(ref or "")
    if ref.startswith("iptv:"):
        item = _iptv_item(ref)
        return (item or {}).get("name") or fallback
    names = sat_names if sat_names is not None else sat_channel_names()
    return names.get(ref) or fallback


def logo_source_name(name, display=""):
    """Name to take the logo from: the channel name, else the favorite display name."""
    if display and display != name and logos.logo_origin(name) == "none" \
            and logos.logo_origin(display) != "none":
        return display
    return name


def favorite_logo_url(favorite, sat_names=None):
    """LAN logo URL of a favorite (Jellyfin/M3U clients); '' when none exists."""
    display = favorite.get("name", "")
    name = favorite.get("logo_name") or channel_name(favorite.get("ref", ""), display, sat_names)
    name = logo_source_name(name, display) if not favorite.get("logo_name") else name
    return logos.get_logo_for_epg(name) if name else ""


def _channels_with_epg():
    from e2proxy import epg

    with epg.epg_cache_lock:
        xml = epg.epg_cache.get("xml") or ""
        stamp = (epg.epg_cache.get("last_update"), len(xml))
    with _epg_ids_lock:
        if _epg_ids["stamp"] != stamp:
            _epg_ids.update(stamp=stamp, ids=frozenset(_CHANNEL_ATTR.findall(xml)))
        return _epg_ids["ids"]


def _epg_id(ref):
    return normalize_ref(ref).rstrip("/").replace(":", "_")


def _selected_epg_status(selection, online_caches, feed_ids=None):
    from e2proxy import epg, iptv_catalog

    mode = selection.get("mode", "auto")
    if mode == "online":
        try:
            feed_id = selection.get("feed_id", "")
            if feed_ids is None:
                feed_ids = {feed["id"] for feed in online_epg.feeds()}
            if feed_id not in feed_ids:
                return "missing_feed"
            if feed_id not in online_caches:
                online_caches[feed_id] = online_epg.cache(feed_id)
            return online_epg.status(feed_id, selection.get("channel_id", ""), online_caches[feed_id])
        except ValueError:
            return "missing"
    ref = normalize_ref(selection.get("ref") or "").rstrip("/")
    if mode == "sat":
        events = epg.sat_events_for({ref}, include_expired=True) if ref else {}
        if not events:
            return "missing"
        try:
            old = time.time() - os.path.getmtime(epg.SAT_EVENTS_FILE) > online_epg.STALE_AFTER
        except OSError:
            old = True
        expired = not epg.sat_events_for({ref})
        return "stale" if old or expired or epg.sat_events_stale(ref) else "current"
    if mode == "iptv" and ref.startswith("iptv:") and ref.count(":") >= 2:
        _, provider, _ = ref.split(":", 2)
        item = _iptv_item(ref) or {}
        meta = iptv_catalog.load_epg_meta(provider)
        channel_id = item.get("epg_id")
        if not channel_id:
            channel_id = (meta.get("keys") or {}).get(logos.logo_key(item.get("name", "")))
        if not channel_id or not os.path.isfile(iptv_catalog.epg_path(provider)):
            return "missing"
        if meta.get("fetched") and channel_id not in meta.get("programme_ids", []):
            return "missing"
        return "current" if time.time() - meta.get("fetched", 0) <= online_epg.STALE_AFTER else "stale"
    return "missing"


def overview():
    sat_names = sat_channel_names()
    with_epg = _channels_with_epg()
    online_caches = {}
    feed_ids = {feed["id"] for feed in online_epg.feeds()}
    rows, seen = [], set()
    for favorite in load_favorites():
        ref = normalize_ref(favorite.get("ref", ""))
        if not ref or ref in seen:
            continue
        seen.add(ref)
        iptv = ref.startswith("iptv:")
        item = _iptv_item(ref) if iptv else None
        name = ((item or {}).get("name") if iptv else sat_names.get(ref)) or favorite.get("name", "")
        source = favorite.get("logo_name") or logo_source_name(name, favorite.get("name", ""))
        resolved = logos.resolve_logo_name(source)
        origin = logos.logo_origin(source)
        if source != name and not favorite.get("logo_name"):
            origin = "match"
        epg_ref = favorite.get("epg_ref") or ""
        selection = favorite.get("epg_selection") or {"mode": "auto"}
        mode = selection.get("mode", "auto")
        status = "current" if _epg_id(ref) in with_epg else "missing"
        if mode != "auto":
            status = _selected_epg_status(selection, online_caches, feed_ids)
        rows.append({
            "ref": ref, "name": favorite.get("name") or name, "channel_name": name,
            "iptv": iptv, "provider_epg_id": (item or {}).get("epg_id", "") if iptv else "",
            "logo_url": logos.logo_preview_url(resolved) if origin != "none" else "",
            "logo_origin": origin, "logo_name": resolved if origin != "none" else "",
            "custom": logos.has_custom_logo(source),
            "plex_ok": logos.is_public_url(logos.get_logo_for_xmltv(source)),
            "epg_ref": epg_ref, "epg_ref_name": sat_names.get(epg_ref, epg_ref),
            "has_epg": status in ("current", "stale"), "epg_mode": mode, "epg_status": status,
            "epg_selection": selection,
        })
    return rows


def epg_candidates(query="", for_name=""):
    """SAT channels to borrow EPG from: name matches first, then search hits."""
    sat_names = sat_channel_names()
    with_epg = _channels_with_epg()
    key = logos.logo_key(for_name)
    needle = query.casefold().strip()
    matches, hits = [], []
    for ref, name in sat_names.items():
        if key and logos.logo_key(name) == key:
            matches.append((ref, name))
        elif needle and needle in name.casefold():
            hits.append((ref, name))
    favorites = {normalize_ref(f.get("ref", "")) for f in load_favorites()}
    hits.sort(key=lambda item: (item[0] not in favorites, _epg_id(item[0]) not in with_epg,
                                item[1].casefold()))
    return [{"ref": ref, "name": name, "has_epg": _epg_id(ref) in with_epg,
             "favorite": ref in favorites, "suggested": index < len(matches)}
            for index, (ref, name) in enumerate((matches + hits)[:MAX_CANDIDATES])]


def set_epg_link(ref, epg_ref):
    ref = normalize_ref(ref) if isinstance(ref, str) else ""
    if not ref or len(ref) > 500:
        raise ValueError("Invalid favorite")
    if not isinstance(epg_ref, str) or len(epg_ref) > 500:
        raise ValueError("Invalid EPG channel")
    epg_ref = normalize_ref(epg_ref) if epg_ref else ""
    if epg_ref and (epg_ref == ref or epg_ref.startswith("iptv:")
                    or epg_ref not in sat_channel_names()):
        raise ValueError("Unknown SAT channel")
    with favorites_lock:
        favorites = load_favorites(strict=True)
        favorite = next((f for f in favorites if normalize_ref(f.get("ref", "")) == ref), None)
        if favorite is None:
            raise LookupError("Favorite not found")
        if epg_ref:
            favorite["epg_ref"] = epg_ref
        else:
            favorite.pop("epg_ref", None)
        if not save_favorites(favorites):
            raise OSError("Favorites could not be saved")


def _error(exc, status=400):
    return {"ok": False, "error": str(exc)}, status


@extensions.route("GET", "/api/channel-media")
def _overview_route(req):
    return {"ok": True, "channels": overview(), "generated": int(time.time())}


@extensions.route("GET", "/api/channel-media/logos")
def _logos_route(req):
    return {"ok": True, "logos": logos.list_available_logos()}


@extensions.route("POST", "/api/channel-media/logo-alias")
def _logo_alias_route(req):
    try:
        logos.set_logo_alias(req.data.get("name"), req.data.get("target", ""))
    except ValueError as exc:
        return _error(exc)
    _refresh_epg_logos()
    return {"ok": True}


@extensions.route("GET", "/api/channel-media/epg-candidates")
def _epg_candidates_route(req):
    query, name = req.arg("q")[:100], req.arg("for")[:500]
    return {"ok": True, "channels": epg_candidates(query, name)}


@extensions.route("POST", "/api/channel-media/epg-link")
def _epg_link_route(req):
    try:
        set_epg_link(req.data.get("ref"), req.data.get("epg_ref", ""))
    except LookupError as exc:
        return _error(exc, 404)
    except ValueError as exc:
        return _error(exc)
    except OSError as exc:
        return _error(exc, 500)
    return {"ok": True}


def _refresh_epg_logos():
    from e2proxy import epg

    threading.Thread(target=epg.apply_custom_logos_to_epg_cache, daemon=True,
                     name="epg-logo-patch").start()
