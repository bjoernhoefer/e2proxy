"""Private Xtream-compatible metadata and redirect gateway for Jellyfin.

The gateway does not relay IPTV/VOD bytes. Provider credentials appear in
redirect responses, so access is restricted to private clients and configured
gateway credentials. SAT uses the existing raw-TS /stream endpoint.
"""
import hashlib
import ipaddress
import json
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from e2proxy import channel_media, epg, iptv, iptv_backup, iptv_catalog, iptv_route, iptv_vod, wurlitzer_users
from e2proxy.config import get_config, get_proxy_host
from e2proxy.favorites import exports_favorite, get_channel_folders, get_favorites, normalize_ref, source_refs
from e2proxy.logs import log
from e2proxy.playlist import ref_to_tvg_id

MAX_ITEMS = 50000
MAX_GUIDE_BYTES = 32 * 1024 * 1024
_SAFE_EXTENSION = re.compile(r"[A-Za-z0-9]{1,10}\Z")
_PRIVATE_NETWORKS = tuple(ipaddress.ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "127.0.0.0/8", "fc00::/7", "::1/128"))
_epg_slot = threading.BoundedSemaphore(1)
_auth_slot = threading.BoundedSemaphore(2)
_work_slot = threading.BoundedSemaphore(1)


def _private_client(address):
    try:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return any(ip.version == network.version and ip in network for network in _PRIVATE_NETWORKS)
    except ValueError:
        return False


def _direct_private_client(address, headers):
    if headers and any(headers.get(name) for name in (
            "Forwarded", "X-Forwarded-For", "X-Real-IP")):
        return False
    return _private_client(address)


def _stable_id(kind, *parts):
    key = "\0".join((kind, *parts)).encode("utf-8")
    return int.from_bytes(hashlib.sha256(key).digest()[:4], "big") % 2147483646 + 1


def _provider(settings):
    """The preferred provider; after its removal the first remaining one keeps the export alive."""
    ident = settings.get("provider_id")
    if not ident:
        return None
    providers = iptv.get_providers()
    provider = next((item for item in providers if item.get("id") == ident),
                    providers[0] if providers else None)
    if not provider:
        raise ValueError("IPTV provider not found")
    iptv.direct_base_url(provider)
    return provider


def _live_snapshot(provider):
    folders = get_channel_folders()
    favorites = get_favorites()
    categories, streams, seen, folder_ids = [], [], {}, {}
    provider_id = provider["id"] if provider else None
    known = {item["id"] for item in iptv.get_providers()} if provider else set()
    absent = 0
    sat_names, icons = channel_media.sat_channel_names(), {}
    for folder in folders:
        if folder.get("jellyfin") is False:
            continue
        category_id = _stable_id("tv-folder", folder["id"])
        if category_id in folder_ids and folder_ids[category_id] != folder["id"]:
            raise ValueError("Live folder identifier collision")
        folder_ids[category_id] = folder["id"]
        categories.append({"category_id": str(category_id),
                           "category_name": folder["name"], "parent_id": 0})
        for favorite in favorites:
            if not exports_favorite(favorite, folder, "jellyfin"):
                continue
            refs = source_refs(favorite)
            override = (favorite.get("folder_sources") or {}).get(folder["id"])
            primary = normalize_ref(favorite.get("ref", ""))
            ordered = ([override] if override else
                       list(dict.fromkeys([ref for ref in [primary, *refs] if ref])))
            ref = next((value for value in ordered
                        if not value.startswith("iptv:")
                        or (provider_id and value.startswith(f"iptv:{provider_id}:"))), None)
            if ref is None:
                ref = next((value for value in ordered if value.split(":", 2)[1] in known), None)
            from e2proxy import source_policy
            routed = source_policy.configured()
            if ref is None and routed:
                ref = next(iter(ordered), None)
            if not ref:
                continue
            extension = "ts"
            if ref.startswith("iptv:"):
                _, _, item_id = ref.split(":", 2)
                item = iptv_catalog.get_live_item(ref.split(":", 2)[1], item_id)
                if not item:
                    absent += 1
                    log.warning("Xtream gateway: %s is missing in the provider catalogue, skipped", ref,
                                extra={"component": "iptv"})
                    continue
                extension = item.get("extension") or "ts"
                if not _SAFE_EXTENSION.fullmatch(extension):
                    raise ValueError("Invalid selected live stream extension")
            identity_ref = (favorite.get("export_source_refs") or {}).get(folder["id"], ref)
            ident = _stable_id("live", folder["id"], favorite["ref"], identity_ref)
            key = (folder["id"], favorite["ref"], identity_ref)
            if ident in seen and seen[ident] != key:
                raise ValueError("Live stream identifier collision")
            seen[ident] = key
            if favorite["ref"] not in icons:
                icons[favorite["ref"]] = channel_media.favorite_logo_url(favorite, sat_names)
            streams.append({"stream_id": ident, "category_id": str(category_id),
                            "name": favorite.get("name") or ref,
                            # Jellyfin sorts live TV by number: export e2proxy's order, unique.
                            "num": len(streams) + 1, "stream_type": "live",
                            "stream_icon": icons[favorite["ref"]], "epg_channel_id": f"e2x-{ident}",
                            "tv_archive": 0, "tv_archive_duration": 0,
                            "_epg_id": ref_to_tvg_id(favorite["ref"]),
                            "_epg_link": (ref_to_tvg_id(favorite["epg_ref"])
                                          if favorite.get("epg_ref") else ""),
                            "_ref": ref, "_extension": extension,
                            "_favorite": favorite})
            if len(streams) > MAX_ITEMS:
                raise ValueError("Too many selected live channels")
    # Without any IPTV row the catalogue itself is gone: fail, so clients keep their list.
    if absent and not any(stream["_ref"].startswith("iptv:") for stream in streams):
        raise ValueError("No selected live stream is in the provider catalogue")
    return categories, streams


def _public_live(stream):
    return {key: value for key, value in stream.items() if not key.startswith("_")}


def _vod_snapshot(provider):
    """Selected VOD of all providers, the preferred one first.

    Exported IDs come from the entry a title was first selected as (``gateway_ids``), so
    moving it to another provider does not change what Jellyfin stored.
    """
    if not provider:
        return [], [], [], []
    ids = dict.fromkeys([provider["id"], *(item["id"] for item in iptv.get_providers())])
    snapshots = {ident: iptv_vod.get_vod_snapshot(ident) for ident in ids}
    origins = iptv_vod.gateway_origins()
    selected = {(kind, ident, item["id"]) for ident, snapshot in snapshots.items()
                for kind, items in (("movie", snapshot["movies"]), ("series", snapshot["series"]))
                for item in items}
    keys, used = {}, set()
    for entry in sorted(selected):
        kind, ident, item_id = entry
        origin = origins.get(entry)
        source = (kind, origin["provider"], origin["id"]) if origin else entry
        if source in used or (source != entry and source in selected):
            origin, source = None, entry
        used.add(source)
        keys[entry] = (source[1:], origin["episodes"] if origin else {})
    categories, movies, series, episodes = [], [], [], []
    category_ids = {}
    seen = {}

    def unique(kind, *key):
        ident = _stable_id(kind, *key)
        if (kind, ident) in seen and seen[(kind, ident)] != key:
            raise ValueError("VOD identifier collision")
        seen[(kind, ident)] = key
        return ident

    for folder in snapshots[provider["id"]]["folders"]:
        kind = folder["kind"]
        ident = unique("vod-folder", kind, folder["id"])
        category_ids[(kind, folder["id"])] = str(ident)
        categories.append({"category_id": str(ident), "category_name": folder["name"],
                           "parent_id": 0, "_kind": kind})
    for provider_id, snapshot in snapshots.items():
        for item in snapshot["movies"]:
            if not _SAFE_EXTENSION.fullmatch(item["extension"] or ""):
                raise ValueError("Invalid selected movie extension")
            ident = unique("movie", *keys["movie", provider_id, item["id"]][0])
            for folder in item["folder_ids"]:
                category = category_ids.get(("movie", folder))
                if category:
                    movies.append({"num": len(movies) + 1, "name": item["name"],
                                   "stream_type": "movie", "stream_id": ident,
                                   "category_id": category, "stream_icon": "",
                                   "container_extension": item["extension"].lower(),
                                   "_item_id": item["id"], "_provider": provider_id})
        exported_series = set()
        for item in snapshot["series"]:
            for folder in item["folder_ids"]:
                category = category_ids.get(("series", folder))
                if category:
                    exported_series.add(item["id"])
                    ident = unique("series", *keys["series", provider_id, item["id"]][0], folder)
                    series.append({"num": len(series) + 1, "name": item["name"],
                                   "series_id": ident, "category_id": category,
                                   "cover": "", "last_modified": "0", "_item_id": item["id"],
                                   "_provider": provider_id})
        for item in snapshot["episodes"]:
            if item["series_id"] not in exported_series:
                continue
            if not _SAFE_EXTENSION.fullmatch(item["extension"] or ""):
                raise ValueError("Invalid selected episode extension")
            source, mapped = keys["series", provider_id, item["series_id"]]
            key = ((*source, mapped.get(item["id"], item["id"])) if not mapped or item["id"] in mapped
                   else (provider_id, item["series_id"], item["id"]))
            episodes.append({"id": str(unique("episode", *key)), "episode_num": item["episode"],
                             "season": item["season"], "title": item["name"],
                             "container_extension": item["extension"].lower(),
                             "info": {}, "_item_id": item["id"], "_series_id": item["series_id"],
                             "_provider": provider_id})
    revisions = {}
    for episode in episodes:
        revisions.setdefault((episode["_provider"], episode["_series_id"]), []).append(
            (episode["id"], episode["season"], episode["episode_num"],
             episode["title"], episode["container_extension"]))
    for show in series:
        # Jellyfin's incremental sync compares this timestamp before fetching episodes.
        # The title is part of the revision so a display-name change is re-synced too.
        content = json.dumps([show["name"], sorted(revisions.get(
            (show["_provider"], show["_item_id"]), []))], ensure_ascii=True, separators=(",", ":")).encode("ascii")
        revision = int.from_bytes(hashlib.sha256(content).digest()[:8], "big")
        show["last_modified"] = str(revision % 4000000000 + 1)
    if len(movies) + len(series) + len(episodes) > MAX_ITEMS:
        raise ValueError("VOD selection exceeds row limit")
    return categories, movies, series, episodes


def _series_info(show, episodes):
    groups = {}
    for episode in episodes:
        if (episode["_provider"], episode["_series_id"]) == (show["_provider"], show["_item_id"]):
            groups.setdefault(str(episode["season"]), []).append(_public_live(episode))
    seasons = [{"season_number": int(season), "name": f"Season {season}",
                "episode_count": len(entries)} for season, entries in groups.items()]
    return {"info": {"name": show["name"]}, "seasons": seasons, "episodes": groups}


def _media_url(provider, kind, item_id, extension):
    if not _SAFE_EXTENSION.fullmatch(extension or ""):
        raise ValueError("Invalid media extension")
    return "{}/{}/{}/{}/{}.{}".format(
        iptv.direct_base_url(provider), kind,
        urllib.parse.quote(provider["username"], safe=""),
        urllib.parse.quote(provider["password"], safe=""),
        urllib.parse.quote(item_id, safe=""), extension)


def _live_url(stream, provider, proxy=False):
    from e2proxy import source_policy

    favorite = stream.get("_favorite", {})
    if source_policy.configured() and favorite.get("channel_id"):
        return "/stream?" + urllib.parse.urlencode(
            {"channel": favorite["channel_id"], "profile": "jellyfin", "name": stream["name"]})
    ref = stream["_ref"]
    if ref.startswith("iptv:") and not proxy:
        _, owner, ident = ref.split(":", 2)
        if not provider or provider["id"] != owner:
            provider = iptv.get_provider(owner)
            if not provider:
                raise ValueError("IPTV provider not found")
        return _media_url(provider, "live", ident, stream["_extension"])
    return "/stream?" + urllib.parse.urlencode({"ref": ref, "profile": "jellyfin",
                                                "name": stream["name"]})


def _send_redirect(handler, location):
    handler.send_response(302)
    handler.send_header("Location", location)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", "0")
    handler.send_header("Connection", "close")
    handler.end_headers()


def _send_xml(handler, text):
    body = text.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "application/xml; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def _account(settings, username, password):
    cfg = get_config()
    now = datetime.now(timezone.utc)
    return {
        "user_info": {"username": username, "password": password, "auth": 1,
                      "status": "Active", "exp_date": None, "is_trial": "0",
                      "max_connections": str(settings["max_connections"]),
                      "allowed_output_formats": ["ts", "m3u8"]},
        "server_info": {"url": get_proxy_host(),
                        "port": str(cfg.get("proxy_port", 8888)),
                        "server_protocol": "http", "timezone": "UTC",
                        "timestamp_now": int(time.time()),
                        "time_now": now.strftime("%Y-%m-%d %H:%M:%S")},
    }


def _select_category(items, category):
    return [item for item in items if not category or str(item["category_id"]) == category]


def _query_api(handler, query, settings, username, password, user=None):
    action = query.get("action", "")
    if not action:
        handler.send_json(_account(settings, username, password))
        return
    if user and action in ("get_live_categories", "get_live_streams"):
        handler.send_json([])  # user accounts carry only the personal VOD lists
        return
    provider = _provider(settings)
    if action in ("get_live_categories", "get_live_streams", "get_simple_data_table"):
        categories, streams = _live_snapshot(provider)
        if action == "get_live_categories":
            handler.send_json(categories)
        elif action == "get_live_streams":
            handler.send_json([_public_live(item) for item in
                               _select_category(streams, query.get("category_id", ""))])
        else:
            handler.send_json({"epg_listings": []})
        return
    vod_actions = ("get_vod_categories", "get_series_categories", "get_vod_streams",
                   "get_series", "get_vod_info", "get_series_info")
    if action in vod_actions:
        categories, movies, series, episodes = _vod_snapshot(provider)
        category = query.get("category_id", "")
        if action in ("get_vod_categories", "get_series_categories"):
            kind = "movie" if action == "get_vod_categories" else "series"
            handler.send_json([_public_live(item) for item in categories if item["_kind"] == kind])
        elif action == "get_vod_streams":
            handler.send_json([_public_live(item) for item in _select_category(movies, category)])
        elif action == "get_series":
            handler.send_json([_public_live(item) for item in _select_category(series, category)])
        elif action == "get_vod_info":
            movie = next((item for item in movies
                          if str(item["stream_id"]) == query.get("vod_id")), None)
            if movie:
                handler.send_json({"info": {"name": movie["name"]},
                                   "movie_data": _public_live(movie)})
            else:
                handler.send_text("Not found", 404)
        else:
            show = next((item for item in series
                         if str(item["series_id"]) == query.get("series_id")), None)
            if show:
                handler.send_json(_series_info(show, episodes))
            else:
                handler.send_text("Not found", 404)
        return
    handler.send_json({"error": "Unsupported Xtream action"}, 400)


def _query_guide(handler, settings):
    _, streams = _live_snapshot(_provider(settings))
    if not _epg_slot.acquire(timeout=3):
        handler.send_text("EPG filtering is busy", 503)
        return
    try:
        xml = epg.get_epg_xml()
        if not xml:
            handler.send_text("EPG unavailable", 503)
            return
        filtered = epg.filter_epg_xml(
            xml, {stream["_epg_id"] for stream in streams},
            {stream["_epg_id"]: stream["_epg_link"] for stream in streams if stream["_epg_link"]})
        root = ET.fromstring(filtered)
        aliases = {}
        for stream in streams:
            aliases.setdefault(stream["_epg_id"], set()).add(stream["epg_channel_id"])
        lines = ['<?xml version="1.0" encoding="UTF-8"?><tv generator-info-name="e2proxy">']
        size = len(lines[0])
        for node in root:
            attribute = "id" if node.tag == "channel" else "channel"
            original = node.get(attribute)
            for alias in aliases.get(original, ()):
                node.set(attribute, alias)
                entry = ET.tostring(node, encoding="unicode")
                size += len(entry.encode("utf-8"))
                if size > MAX_GUIDE_BYTES:
                    raise ValueError("Filtered guide exceeds size limit")
                lines.append(entry)
        lines.append("</tv>")
        from e2proxy import jellyfin_sync

        jellyfin_sync.guide_fetched()
    finally:
        _epg_slot.release()
    _send_xml(handler, "".join(lines))


def handle(handler, parsed):
    """Handle a private Xtream request; return False for unrelated routes."""
    path = parsed.path
    is_media = path.startswith(("/live/", "/movie/", "/series/"))
    if path not in ("/player_api.php", "/xmltv.php") and not is_media:
        return False
    from e2proxy import xtream_config

    if not _direct_private_client(handler.client_address[0], handler.headers):
        handler.send_text("Private client required", 403)
        return True
    query = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
    if is_media:
        parts = path.split("/")
        if len(parts) != 5:
            handler.send_text("Invalid request", 400)
            return True
        _, kind, user, password, filename = parts
        username, password = urllib.parse.unquote(user), urllib.parse.unquote(password)
    else:
        username, password = query.get("username", ""), query.get("password", "")
    if not _auth_slot.acquire(timeout=2):
        handler.send_response(429)
        handler.send_header("Retry-After", "2")
        handler.send_header("Content-Length", "0")
        handler.send_header("Connection", "close")
        handler.end_headers()
        return True
    try:
        user = wurlitzer_users.gateway_user(username, password)
        authenticated = bool(user) or xtream_config.verify_credentials(username, password)
    finally:
        _auth_slot.release()
    if not authenticated:
        handler.send_text("Unauthorized", 401)
        return True
    settings = xtream_config.get_settings()
    if user:
        # A Wurlitzer user's account: only the own selection, from the own provider, no live TV.
        settings = {**settings, "provider_id": wurlitzer_users.provider_for(user)}
    with wurlitzer_users.use(user):
        _serve(handler, path, query, settings, username, password, filename if is_media else "",
               kind if is_media else "", user)
    return True


def _serve(handler, path, query, settings, username, password, filename, kind, user):
    proxy_entry = title = live_channel = None  # streams start after the work slot is free
    direct_vod = settings.get("delivery") == "vod_redirect"
    requires_snapshot = path != "/player_api.php" or bool(query.get("action"))
    if requires_snapshot and not _work_slot.acquire(timeout=3):
        handler.send_response(503)
        handler.send_header("Retry-After", "3")
        handler.send_header("Content-Length", "0")
        handler.send_header("Connection", "close")
        handler.end_headers()
        return
    try:
        if path == "/player_api.php":
            if handler.command == "HEAD":
                handler.send_text("Method not allowed", 405)
            else:
                _query_api(handler, query, settings, username, password, user)
        elif path == "/xmltv.php":
            if user:
                _send_xml(handler, '<?xml version="1.0" encoding="UTF-8"?><tv generator-info-name="e2proxy"></tv>')
            else:
                _query_guide(handler, settings)
        else:
            match = re.fullmatch(r"([0-9]{1,10})\.([A-Za-z0-9]{1,10})", filename)
            if not match:
                handler.send_text("Invalid media identifier", 400)
                return
            provider = _provider(settings)
            # A redirect would bypass the exit site configured for this provider.
            def proxied(provider_id):
                return (settings.get("delivery") == "proxy" or direct_vod and kind == "live"
                        or bool(iptv_route.peer_of(provider_id)))

            if kind == "live" and user:
                handler.send_text("Not found", 404)
            elif kind == "live":
                _, streams = _live_snapshot(provider)
                stream = next((item for item in streams if item["stream_id"] == int(match[1])), None)
                if stream:
                    from e2proxy import source_policy

                    if source_policy.configured():
                        favorite = stream["_favorite"]
                        if proxied(provider["id"] if provider else ""):
                            live_channel = favorite["channel_id"]
                        else:
                            plan = source_policy.resolve(
                                favorite, "jellyfin", handler.client_address[0])
                            if plan["error"] or not plan["candidates"]:
                                handler.send_text(plan["error"] or "No allowed source", 503)
                            else:
                                selected = plan["candidates"][0]
                                _, provider_id, item_id = (selected["ref"].split(":", 2) + ["", ""])[:3]
                                if (selected["ref"].startswith("iptv:")
                                        and not iptv_route.peer_of(provider_id)):
                                    direct_provider = iptv.get_provider(provider_id)
                                    item = iptv_catalog.get_live_item(provider_id, item_id)
                                    if not direct_provider or not item:
                                        handler.send_text("Selected IPTV source unavailable", 503)
                                    else:
                                        _send_redirect(handler, _media_url(
                                            direct_provider, "live", item_id,
                                            item.get("extension") or "ts"))
                                else:
                                    live_channel = favorite["channel_id"]
                    else:
                        _, owner, _ = (stream["_ref"].split(":", 2) + ["", ""])[:3]
                        _send_redirect(handler, _live_url(stream, provider, stream["_ref"].startswith("iptv:")
                                                          and proxied(owner)))
                else:
                    handler.send_text("Not found", 404)
            else:
                _, movies, _, episodes = _vod_snapshot(provider)
                items = movies if kind == "movie" else episodes
                field = "stream_id" if kind == "movie" else "id"
                item = next((item for item in items if str(item[field]) == match[1]), None)
                if not item:
                    handler.send_text("Not found", 404)
                elif direct_vod:
                    title = _vod_entry(kind, item)
                    assigned = (user or {}).get("provider_id")
                    entry = (assigned and assigned != title.provider
                             and iptv_backup.at_provider(title, assigned)) or title
                    owner = iptv.get_provider(entry.provider)
                    if not owner:
                        raise ValueError("IPTV provider not found")
                    location = _media_url(owner, kind, entry.item_id, entry.extension)
                    if proxied(entry.provider):
                        proxy_entry = entry
                    else:
                        _send_redirect(handler, location)
                elif _SAFE_EXTENSION.fullmatch(item["container_extension"] or "") and (
                        proxied(item["_provider"]) or iptv_backup.resolve(_vod_entry(kind, item))[0]):
                    proxy_entry = _vod_entry(kind, item)  # a redirect could not change to the backup
                elif proxied(item["_provider"]):
                    raise ValueError("Invalid media extension")
                else:
                    owner = provider if item["_provider"] == provider["id"] else iptv.get_provider(
                        item["_provider"])
                    if not owner:
                        raise ValueError("IPTV provider not found")
                    _send_redirect(handler, _media_url(
                        owner, kind, item["_item_id"], item["container_extension"]))
    except (ValueError, KeyError, iptv_route.RouteError) as error:
        log.warning("Xtream gateway request failed: %s", type(error).__name__)
        handler.send_text("Xtream selection or provider unavailable", 503)
    finally:
        if requires_snapshot:
            _work_slot.release()
    if proxy_entry is not None:
        _proxy_vod(handler, proxy_entry, failover=not direct_vod, title=title)
    elif live_channel is not None:
        from e2proxy import live_sources

        live_sources.try_serve(handler, {"channel": [live_channel]}, "jellyfin", handler.client_address[0])


def _vod_entry(kind, item):
    return iptv_vod._File(item["_provider"], "movie" if kind == "movie" else "episode",
                          item.get("_series_id", ""), item["_item_id"],
                          item["container_extension"].lower(), 0, 0)


def _proxy_vod(handler, entry, failover=True, title=None):
    """Stream a selected movie/episode through this node (proxy delivery, routed provider)."""
    from e2proxy import iptv_vod

    if handler.command == "HEAD":
        handler.send_response(200)
        handler.send_header("Content-Type", iptv_vod._CONTENT_TYPES.get(
            entry.extension, "application/octet-stream"))
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Connection", "close")
        handler.end_headers()
        return
    iptv_vod._proxy_file(handler, entry, record=False, source="Xtream-Gateway",
                         failover=failover, title=title)
