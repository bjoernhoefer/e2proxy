"""Channel list cache, fetched from the Enigma2 receivers' bouquets."""
import re
import threading
import time
import urllib.parse
import urllib.request

from e2proxy.logs import log
from e2proxy.config import get_receivers
from e2proxy import extensions

# ── Channel Cache ─────────────────────────────────────────

channel_cache = {"channels": [], "last_update": 0}
channel_cache_lock = threading.Lock()

BOUQUETS = [
    "userbouquet.Free_TV.tv",
    "userbouquet.Free_HDTV_und_HDplus.tv",
    "userbouquet.Oesterreich_TV.tv",
    "userbouquet.Schweizer_TV.tv",
    "userbouquet.Sport_Sender.tv",
    "userbouquet.Kinder_Sender.tv",
    "userbouquet.Musik_Sender.tv",
    "userbouquet.UHD_TV.tv",
    "userbouquet.MTV.tv",
    "userbouquet.Terrestrisch.tv",
]

def fetch_channels_from_receiver(include_iptv=True):
    receivers = get_receivers()
    from e2proxy.iptv_catalog import get_live_channels
    channels = get_live_channels() if include_iptv else []
    seen_refs = set()
    if receivers:
        r = receivers[0]

        for bouquet in BOUQUETS:
            try:
                bref = f'1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "{bouquet}" ORDER BY bouquet'
                encoded = urllib.parse.quote(bref)
                url = f"http://{r['ip']}:{r['port']}/web/services.m3u?bRef={encoded}"
                with urllib.request.urlopen(url, timeout=10) as resp:
                    content = resp.read().decode("utf-8", errors="replace")

                lines = content.splitlines()
                i = 0
                while i < len(lines):
                    line = lines[i].strip()
                    if line.startswith("#EXTINF"):
                        name_match = re.search(r',(.+)$', line)
                        name = name_match.group(1).strip() if name_match else "Unbekannt"
                        j = i + 1
                        while j < len(lines) and lines[j].strip().startswith("#"):
                            j += 1
                        if j < len(lines):
                            url_line = lines[j].strip()
                            ref_match = re.search(r':8001/(.+)$', url_line)
                            if ref_match:
                                ref = ref_match.group(1).rstrip('/')
                                if ref not in seen_refs and name and not name.startswith('.'):
                                    seen_refs.add(ref)
                                    channels.append({
                                        "name": name,
                                        "ref": ref,
                                        "bouquet": bouquet.replace("userbouquet.", "").replace(".tv", "")
                                    })
                        i = j + 1
                        continue
                    i += 1
            except Exception as e:
                log.warning(f"Bouquet {bouquet} Fehler: {e}")

    log.info(f"Channel list: {len(channels)} channels loaded")
    return channels


def get_channels(force_refresh=False):
    if force_refresh:
        with _sat_cache_lock:
            _sat_cache["last_update"] = 0
    with channel_cache_lock:
        age = time.time() - channel_cache["last_update"]
        if force_refresh or age > 3600 or not channel_cache["channels"]:
            log.info("Updating channel list...")
            try:
                channels = fetch_channels_from_receiver()
                channel_cache["channels"] = channels
                channel_cache["last_update"] = time.time()
            except Exception as e:
                log.error(f"Senderliste Fehler: {e}")
        return channel_cache["channels"]


_sat_cache = {"channels": [], "last_update": 0}
_sat_cache_lock = threading.Lock()


def get_sat_channels():
    with _sat_cache_lock:
        if time.time() - _sat_cache["last_update"] > 3600:
            _sat_cache["channels"] = fetch_channels_from_receiver(include_iptv=False)
            _sat_cache["last_update"] = time.time()
        return _sat_cache["channels"]


def get_favorite_channels():
    from contextlib import closing
    from e2proxy import iptv, iptv_catalog
    from e2proxy.favorites import get_favorites, source_refs

    favorites = get_favorites()
    if not favorites:
        return []
    providers = iptv.get_providers()
    provider_ids = {p["id"] for p in providers}
    preferred = {p["id"] for p in providers if p.get("stream")}
    need_sat = any(not ref.startswith("iptv:")
                   for fav in favorites for ref in source_refs(fav, preferred))
    sat = {ch["ref"]: ch for ch in get_sat_channels()} if need_sat else {}
    result = []
    with closing(iptv_catalog._db()) as db:
        for fav in favorites:
            for ref in source_refs(fav, preferred):
                if ref in sat:
                    result.append(sat[ref])
                    break
                if ref.startswith("iptv:"):
                    parts = ref.split(":", 2)
                    if len(parts) != 3 or parts[1] not in provider_ids:
                        continue
                    row = db.execute("""SELECT name FROM items
                        WHERE provider=? AND kind='live' AND item_id=?""", parts[1:]).fetchone()
                    if row:
                        result.append({"ref": ref, "name": row[0], "bouquet": "IPTV"})
                        break
    return result


@extensions.route("GET", "/api/channel-bouquets")
def browse_bouquets(req):
    from e2proxy import iptv, iptv_catalog

    source = req.arg("source")
    if source not in ("", "sat", "iptv"):
        return {"ok": False, "error": "Invalid source"}, 400
    sat = {}
    if source != "iptv":
        for channel in get_sat_channels():
            name = channel.get("bouquet", "")
            sat[name] = sat.get(name, 0) + 1
    bouquets = [{"source": "sat", "id": name, "name": name, "count": count}
                for name, count in sorted(sat.items())]
    missing = []
    for provider in iptv.get_providers() if source != "sat" else ():
        response = iptv_catalog.live_bouquets(extensions.Request(
            "GET", "", {"id": provider["id"]}, {}, req.client_ip))
        for bouquet in response["bouquets"]:
            bouquets.append({"source": "iptv", "provider": provider["id"],
                             "provider_name": provider["name"], **bouquet})
            if not bouquet["named"] and provider["id"] not in missing:
                missing.append(provider["id"])
    return {"ok": True, "bouquets": bouquets, "missing_names": missing}


@extensions.route("GET", "/api/channel-bouquet")
def browse_bouquet(req):
    if req.arg("source") == "iptv":
        from e2proxy import iptv_catalog
        return iptv_catalog.live_bouquet_channels(req)
    if req.arg("source") != "sat":
        return {"ok": False, "error": "Invalid source"}, 400
    try:
        offset = int(req.arg("offset", "0"))
        if offset < 0:
            raise ValueError
    except ValueError:
        return {"ok": False, "error": "Invalid offset"}, 400
    bouquet = req.arg("category")
    query = req.arg("q").strip().casefold()
    matches = [ch for ch in get_sat_channels()
               if ch.get("bouquet", "") == bouquet and query in ch["name"].casefold()]
    return {"ok": True, "items": [
        {"ref": ch["ref"], "name": ch["name"]} for ch in matches[offset:offset + 50]],
        "more": len(matches) > offset + 50}


@extensions.route("GET", "/api/channel-search")
def search_channels(req):
    from contextlib import closing
    from e2proxy import iptv, iptv_catalog

    query = req.arg("q").strip()
    if not query or len(query) > 100:
        return {"ok": False, "error": "Search must contain 1 to 100 characters"}, 400
    source = req.arg("source")
    if source not in ("", "sat"):
        return {"ok": False, "error": "Invalid source"}, 400
    try:
        offset = int(req.arg("offset", "0"))
        if offset < 0:
            raise ValueError
    except ValueError:
        return {"ok": False, "error": "Invalid offset"}, 400
    sat = [{"ref": ch["ref"], "name": ch["name"], "bouquet": ch.get("bouquet", "")}
           for ch in get_sat_channels() if query.casefold() in ch["name"].casefold()]
    items = sat[offset:offset + 51]
    ids = [p["id"] for p in iptv.get_providers()] if source != "sat" else []
    if len(items) < 51 and ids:
        search = iptv_catalog._normalize(query).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        placeholders = ",".join("?" for _ in ids)
        with closing(iptv_catalog._db()) as db:
            rows = db.execute(f"""SELECT provider,item_id,name,category FROM items
                WHERE kind='live' AND provider IN ({placeholders}) AND search LIKE ? ESCAPE '\\'
                ORDER BY search,provider,item_id LIMIT ? OFFSET ?""",
                              (*ids, "%" + search + "%", 51 - len(items),
                               max(0, offset - len(sat)))).fetchall()
        items.extend({"ref": f"iptv:{provider}:{ident}", "name": name, "bouquet": category}
                     for provider, ident, name, category in rows)
    return {"ok": True, "items": items[:50], "more": len(items) > 50}


@extensions.route("GET", "/api/channel-favorite-sources")
def browse_favorite_sources(req):
    from e2proxy import favorites, source_policy

    source = req.arg("source")
    if source not in ("sat", "iptv"):
        return {"ok": False, "error": "Invalid source"}, 400
    try:
        offset = int(req.arg("offset", "0"))
        if offset < 0:
            raise ValueError
    except ValueError:
        return {"ok": False, "error": "Invalid offset"}, 400
    items, seen = [], set()
    for favorite in favorites.get_favorites():
        for binding in source_policy.bindings(favorite):
            ref = binding["ref"]
            if (ref.startswith("iptv:")) != (source == "iptv") or ref in seen:
                continue
            seen.add(ref)
            items.append({"ref": ref, "name": favorite.get("name", ref)})
    return {"ok": True, "items": items[offset:offset + 50],
            "more": len(items) > offset + 50}


