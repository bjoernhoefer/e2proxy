"""Bounded, opt-in XMLTV feeds; no network access on cache reads."""
import gzip
import hashlib
import io
import json
import os
import re
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from xml.parsers import expat

from e2proxy import extensions
from e2proxy.paths import DATA_DIR

MAX_DOWNLOAD = 64 * 1024 * 1024
MAX_CACHE = 16 * 1024 * 1024
MAX_FEEDS = 16
MAX_CHANNELS = 50000
STALE_AFTER = 24 * 3600
_lock = threading.RLock()
_refresh_lock = threading.Lock()


def _config_path():
    return os.path.join(DATA_DIR, "online_epg.json")


def _cache_path(feed_id):
    if not isinstance(feed_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", feed_id):
        raise ValueError("Invalid feed ID")
    return os.path.join(DATA_DIR, "online_epg_cache", feed_id + ".json")


def _atomic_json(path, value):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".online-epg-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(value, out, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _read(path, limit):
    try:
        if os.path.getsize(path) > limit:
            return {}
        with open(path, encoding="utf-8") as file:
            value = json.load(file)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def feeds():
    with _lock:
        data = _read(_config_path(), 128 * 1024)
    value = data.get("feeds", [])
    return ([item for item in value if isinstance(item, dict)
             and isinstance(item.get("id"), str) and isinstance(item.get("url"), str)]
            if isinstance(value, list) else [])


def save_feeds(value):
    if not isinstance(value, list) or len(value) > MAX_FEEDS:
        raise ValueError("Invalid feeds")
    result, seen = [], set()
    for feed in value:
        if not isinstance(feed, dict) or set(feed) != {"id", "name", "url"}:
            raise ValueError("Invalid feed")
        ident, name, url = feed["id"], feed["name"], feed["url"]
        _cache_path(ident)
        if ident in seen or not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise ValueError("Invalid feed name or duplicate ID")
        if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 33 for c in url):
            raise ValueError("Invalid feed URL")
        try:
            parts = urllib.parse.urlsplit(url)
            if (parts.scheme not in ("http", "https") or not parts.hostname
                    or parts.username is not None or parts.password is not None
                    or parts.fragment or parts.query or parts.port == 0):
                raise ValueError("Invalid feed URL")
        except ValueError as exc:
            raise ValueError("Invalid feed URL") from exc
        seen.add(ident)
        result.append({"id": ident, "name": name.strip(), "url": url})
    with _lock:
        _atomic_json(_config_path(), {"feeds": result})
    return result


def cache(feed_id):
    with _lock:
        path = _cache_path(feed_id)
        feed = next((f for f in feeds() if f.get("id") == feed_id), None)
        if not feed:
            return {}
        data = _read(path, MAX_CACHE)
        signature = hashlib.sha256(feed["url"].encode()).hexdigest()
        return data if data.get("url_hash") == signature else {}


def candidates(feed_id, query=""):
    data = cache(feed_id)
    needle = str(query).strip().casefold()[:100]
    channels = data.get("channels", [])
    return {"ok": True, "channels": [c for c in channels if needle in c["name"].casefold()
                                      or needle in c["id"].casefold()][:50],
            "updated": data.get("updated", 0)}


def status(feed_id, channel_id, data=None):
    if data is None:
        data = cache(feed_id)
    events = data.get("programmes", {}).get(channel_id)
    if not events:
        return "missing"
    if (data.get("failed") or channel_id in data.get("stale_channels", [])
            or time.time() - data.get("updated", 0) > STALE_AFTER):
        return "stale"
    ends = []
    for event in events:
        match = re.search(r'\bstop="([^"]+)"', event)
        try:
            ends.append(datetime.strptime(match.group(1).strip(), "%Y%m%d%H%M%S %z").timestamp())
        except (AttributeError, ValueError):
            break
    if len(ends) == len(events) and max(ends) <= time.time():
        return "stale"
    return "current"


def programmes(feed_id, channel_id):
    return cache(feed_id).get("programmes", {}).get(channel_id, [])


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def refresh(feed_id, wanted=None):
    if not _refresh_lock.acquire(blocking=False):
        raise ValueError("An online feed refresh is already running")
    try:
        return _refresh_feed(feed_id, wanted)
    finally:
        _refresh_lock.release()


def _refresh_feed(feed_id, wanted=None):
    feed = next((f for f in feeds() if f.get("id") == feed_id), None)
    if not feed:
        raise ValueError("Unknown feed")
    wanted = set(wanted or ())
    # The catalog is searchable before a channel is selected; only selected programmes are kept.
    channels, programmes = [], {}
    total_stored = 0
    parser = expat.ParserCreate()
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)

    def doctype(name, system_id, public_id, internal_subset):
        if name != "tv" or internal_subset:
            raise ValueError("Internal XML entities are not permitted")

    def reject(*args):
        raise ValueError("XML entities are not permitted")

    parser.StartDoctypeDeclHandler = doctype
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    pull = ET.XMLPullParser(events=("start", "end"))
    root = None
    try:
        request = urllib.request.Request(feed["url"], headers={"Accept-Encoding": "gzip"})
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=30) as response:
            buffered = io.BufferedReader(response)
            compressed = (response.headers.get("Content-Encoding", "").lower() == "gzip"
                          or urllib.parse.urlsplit(feed["url"]).path.lower().endswith(".gz")
                          or buffered.peek(2).startswith(b"\x1f\x8b"))
            stream = gzip.GzipFile(fileobj=buffered) if compressed else buffered
            total = 0
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD or b"\x00" in chunk:
                    raise ValueError("XMLTV download too large or invalid encoding")
                parser.Parse(chunk, False)
                pull.feed(chunk)
                for event, elem in pull.read_events():
                    if root is None:
                        if event != "start" or elem.tag != "tv":
                            raise ValueError("Invalid XMLTV root")
                        root = elem
                    elif event == "end" and elem.tag in ("channel", "programme"):
                        if elem.tag == "channel":
                            ident, name = elem.get("id", ""), elem.findtext("display-name") or ""
                            if ident and name and len(ident) <= 500 and len(name) <= 500:
                                channels.append({"id": ident, "name": name})
                                total_stored += len(ident.encode()) + len(name.encode()) + 64
                                if len(channels) > MAX_CHANNELS:
                                    raise ValueError("Too many channels")
                        elif elem.get("channel") in wanted:
                            ident = elem.get("channel")
                            elem.tail = None
                            xml = ET.tostring(elem, encoding="unicode")
                            total_stored += len(xml.encode()) + 16
                            programmes.setdefault(ident, []).append(xml)
                        if total_stored > MAX_CACHE // 2:
                            raise ValueError("XMLTV cache too large")
                        root.clear()
            parser.Parse(b"", True)
            pull.close()
            if root is None:
                raise ValueError("Empty XMLTV")
        old = cache(feed_id)
        stale = []
        for ident in wanted:
            if not programmes.get(ident) and old.get("programmes", {}).get(ident):
                programmes[ident] = old["programmes"][ident]
                stale.append(ident)
        data = {"updated": time.time(), "channels": channels, "programmes": programmes,
                "url_hash": hashlib.sha256(feed["url"].encode()).hexdigest(),
                "stale_channels": stale}
        if len(json.dumps(data, ensure_ascii=False).encode("utf-8")) > MAX_CACHE:
            raise ValueError("XMLTV cache too large")
        with _lock:
            if not any(f.get("id") == feed_id and f.get("url") == feed["url"] for f in feeds()):
                raise ValueError("Feed configuration changed during refresh")
            _atomic_json(_cache_path(feed_id), data)
        return data
    except Exception:
        with _lock:
            data = cache(feed_id)
            if data:
                data["failed"] = True
                _atomic_json(_cache_path(feed_id), data)
        raise


def selected_by_feed(favorites):
    result = {}
    for fav in favorites:
        selection = fav.get("epg_selection") or {}
        if selection.get("mode") == "online" and selection.get("feed_id") and selection.get("channel_id"):
            result.setdefault(selection["feed_id"], set()).add(selection["channel_id"])
    return result


@extensions.route("GET", "/api/channel-media/online-feeds")
def _feeds_get(req):
    return {"ok": True, "feeds": feeds()}


@extensions.route("POST", "/api/channel-media/online-feeds")
def _feeds_post(req):
    try:
        result = save_feeds(req.data.get("feeds"))
        from e2proxy import epg
        epg.schedule_explicit_selections_update()
        return {"ok": True, "feeds": result}
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}, 400


@extensions.route("GET", "/api/channel-media/online-candidates")
def _candidates(req):
    try:
        return candidates(req.arg("feed_id"), req.arg("q"))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400


@extensions.route("POST", "/api/channel-media/online-refresh")
def _refresh(req):
    from e2proxy.favorites import load_favorites
    try:
        ident = req.data.get("feed_id")
        data = refresh(ident, selected_by_feed(load_favorites()).get(ident, set()))
        from e2proxy import epg
        epg.schedule_explicit_selections_update()
        return {"ok": True, "updated": data["updated"]}
    except Exception:
        return {"ok": False, "error": "Feed refresh failed"}, 400
