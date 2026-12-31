"""Bounded Xtream catalogue import and local, paginated search."""
import gzip
import hashlib
import json
import os
import re
import socket
import sqlite3
import ssl
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
import zlib
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.client import HTTPException

from e2proxy import central_catalog, extensions, iptv
from e2proxy.logs import log

# Total hard cap for the three staged JSON lists, independent of the provider setting.
MAX_RESPONSE = 256 * 1024 * 1024
MAX_IMPORT_DB_BYTES = 512 * 1024 * 1024
MAX_ITEM_CHARS = 1024 * 1024
STAGED_CATALOG_TTL = 3600
MAX_EPG = 64 * 1024 * 1024
MAX_EPG_DOWNLOAD = 256 * 1024 * 1024
EPG_KEEP_PAST = 12 * 3600
EPG_SHARED_ID_NAMES = 32   # more distinct channel names per id = provider placeholder
EPG_MAX_AGE = 20 * 3600
VOD_SEARCH_TIMEOUT = 3.0
KINDS = {"live": ("get_live_streams", "stream_id"),
         "movies": ("get_vod_streams", "stream_id"),
         "series": ("get_series", "series_id")}
_job_lock = threading.Lock()
_jobs = {}
_staged_catalogues = {}
_exporting = False
_refresh_pipeline = threading.Lock()
_pipeline_provider = None
_scheduled_attempts = {}


class CatalogueError(ValueError):
    def __init__(self, reason, **details):
        super().__init__(reason)
        self.reason = reason
        self.details = details


def _failure(exc):
    """Return bounded diagnostics without exception text or provider data."""
    if isinstance(exc, CatalogueError):
        return exc.reason, exc.details
    if isinstance(exc, urllib.error.HTTPError):
        return "http_error", {"http_status": int(exc.code)}
    if isinstance(exc, urllib.error.URLError):
        exc = exc.reason
        if isinstance(exc, socket.gaierror):
            return "dns_error", {}
        if isinstance(exc, ssl.SSLError):
            return "tls_error", {}
        if isinstance(exc, TimeoutError):
            return "timeout", {}
        return "network_error", {}
    if isinstance(exc, TimeoutError):
        return "timeout", {}
    if isinstance(exc, json.JSONDecodeError):
        return "invalid_json", {"line": exc.lineno, "column": exc.colno}
    if isinstance(exc, UnicodeError):
        return "invalid_encoding", {}
    if isinstance(exc, ET.ParseError):
        return "invalid_xml", {"line": exc.position[0], "column": exc.position[1]}
    if isinstance(exc, (gzip.BadGzipFile, EOFError, zlib.error)):
        return "invalid_compression", {}
    if isinstance(exc, sqlite3.Error):
        return "database_error", {}
    if isinstance(exc, HTTPException):
        return "http_protocol_error", {}
    if isinstance(exc, OSError):
        return "io_error", {}
    return "invalid_data", {}


def _db():
    os.makedirs(iptv.DATA_DIR, exist_ok=True)
    db = sqlite3.connect(os.path.join(iptv.DATA_DIR, "iptv_catalog.sqlite3"), timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS items (
        provider TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL,
        name TEXT NOT NULL, category TEXT NOT NULL, epg_id TEXT NOT NULL,
        extension TEXT NOT NULL, search TEXT NOT NULL,
        PRIMARY KEY(provider, kind, item_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS live_categories (
        provider TEXT NOT NULL, category_id TEXT NOT NULL, name TEXT NOT NULL,
        PRIMARY KEY(provider, category_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS live_extra_categories (
        provider TEXT NOT NULL, category_id TEXT NOT NULL, item_id TEXT NOT NULL,
        PRIMARY KEY(provider, category_id, item_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS refresh_days (
        provider TEXT PRIMARY KEY, day TEXT NOT NULL)""")
    # Lists that hold only the rows of selected entries (see central_catalog).
    db.execute("""CREATE TABLE IF NOT EXISTS partial_catalogues (
        provider TEXT NOT NULL, kind TEXT NOT NULL, PRIMARY KEY(provider, kind))""")
    db.execute("CREATE TABLE IF NOT EXISTS central_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return db


def imported_kinds(db, provider_id):
    """Lists of one provider that were imported completely on this node."""
    return [kind for kind in KINDS if db.execute(
        "SELECT 1 FROM items WHERE provider=? AND kind=? LIMIT 1", (provider_id, kind)).fetchone()
        and not db.execute("SELECT 1 FROM partial_catalogues WHERE provider=? AND kind=?",
                           (provider_id, kind)).fetchone()]


@extensions.route("GET", "/api/iptv/bouquets")
def live_bouquets(req):
    provider_id = req.arg("id")
    if not iptv.get_provider(provider_id):
        return {"ok": False, "error": "Provider not found"}, 404
    remote = central_catalog.forward("bouquets", {"id": provider_id})
    if remote is not None:
        return remote
    with closing(_db()) as db:
        db.execute("""CREATE INDEX IF NOT EXISTS idx_live_bouquets
            ON items(provider, category, search, item_id) WHERE kind='live'""")
        rows = db.execute("""SELECT g.category, COALESCE(c.name, ''), COUNT(*)
            FROM (SELECT category FROM items WHERE provider=? AND kind='live'
                  UNION ALL
                  SELECT category_id FROM live_extra_categories WHERE provider=?) g
            LEFT JOIN live_categories c ON c.provider=? AND c.category_id=g.category
            GROUP BY g.category, c.name ORDER BY c.name, g.category""",
                          (provider_id, provider_id, provider_id)).fetchall()
    return {"ok": True, "bouquets": [
        {"id": category, "name": name or (f"Bouquet {category}" if category else "Ohne Bouquet"),
         "count": count, "named": bool(name) or not category}
        for category, name, count in rows]}


@extensions.route("POST", "/api/iptv/bouquets/refresh")
def refresh_live_bouquets(req):
    provider = iptv.get_provider(req.data.get("id"))
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    remote = central_catalog.forward("refresh_bouquets", {"id": provider["id"]})
    if remote is not None:
        return remote
    query = urllib.parse.urlencode({"username": provider["username"],
                                    "password": provider["password"],
                                    "action": "get_live_categories"})
    request = urllib.request.Request(provider["url"] + "/player_api.php?" + query,
                                     headers={"User-Agent": "e2proxy"})
    try:
        with urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=15) as response:
            data = response.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise CatalogueError("categories_too_large")
        categories = json.loads(data)
        if not isinstance(categories, list):
            raise CatalogueError("invalid_categories")
        rows = []
        seen = set()
        for entry in categories:
            if not isinstance(entry, dict):
                raise CatalogueError("invalid_categories")
            ident = _field(entry.get("category_id"), 100, "category_id", 0)
            name = _field(entry.get("category_name"), 500, "category_name", 0)
            if not ident or not name or ident in seen:
                raise CatalogueError("invalid_categories")
            seen.add(ident)
            rows.append((provider["id"], ident, name))
        if not rows or not _same_account(provider):
            raise CatalogueError("empty_categories" if not rows else "account_changed")
        with closing(_db()) as db, db:
            db.execute("DELETE FROM live_categories WHERE provider=?", (provider["id"],))
            db.executemany("INSERT INTO live_categories VALUES (?, ?, ?)", rows)
        return {"ok": True, "count": len(rows)}
    except (OSError, ValueError, UnicodeError, sqlite3.Error, HTTPException) as exc:
        reason, details = _failure(exc)
        log.warning("IPTV bouquet refresh failed provider=%s reason=%s details=%s",
                    provider["id"], reason, details)
        return {"ok": False, "error": "Bouquet names could not be loaded", "reason": reason}, 502


@extensions.route("GET", "/api/iptv/bouquet/channels")
def live_bouquet_channels(req):
    provider_id = req.arg("id")
    if not iptv.get_provider(provider_id):
        return {"ok": False, "error": "Provider not found"}, 404
    try:
        offset = int(req.arg("offset", "0"))
        if offset < 0:
            raise ValueError
    except ValueError:
        return {"ok": False, "error": "Invalid offset"}, 400
    remote = central_catalog.forward("bouquet", {
        "id": provider_id, "offset": str(offset), "category": req.arg("category"), "q": req.arg("q")})
    if remote is not None:
        return remote
    category = req.arg("category")
    query = _normalize(req.arg("q").strip())
    query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with closing(_db()) as db:
        rows = db.execute("""SELECT item_id,name,search FROM items
            WHERE provider=? AND kind='live' AND category=? AND search LIKE ? ESCAPE '\\'
            UNION ALL
            SELECT i.item_id,i.name,i.search FROM live_extra_categories e
            JOIN items i ON i.provider=e.provider AND i.kind='live' AND i.item_id=e.item_id
            WHERE e.provider=? AND e.category_id=? AND i.search LIKE ? ESCAPE '\\'
            ORDER BY search,item_id LIMIT 51 OFFSET ?""",
                          (provider_id, category, "%" + query + "%", provider_id,
                           category, "%" + query + "%", offset)).fetchall()
    return {"ok": True, "items": [
        {"ref": f"iptv:{provider_id}:{item_id}", "name": name}
        for item_id, name, _ in rows[:50]], "more": len(rows) > 50}


def search_live(provider_ids, query, limit, offset):
    """[[provider, id, name, category], …] across several providers."""
    remote = central_catalog.call("channels", {"providers": list(provider_ids), "q": query,
                                               "limit": limit, "offset": offset})
    if remote is not None:
        return remote
    search = _normalize(query).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    placeholders = ",".join("?" for _ in provider_ids)
    with closing(_db()) as db:
        return [list(row) for row in db.execute(f"""SELECT provider,item_id,name,category FROM items
            WHERE kind='live' AND provider IN ({placeholders}) AND search LIKE ? ESCAPE '\\'
            ORDER BY search,provider,item_id LIMIT ? OFFSET ?""",
                                                (*provider_ids, "%" + search + "%", limit, offset))]


def search_vod(provider_ids, query, prefixes, excluded, limit, offset):
    """Search movies and series together, applying ordering before pagination."""
    if (not isinstance(provider_ids, list) or len(provider_ids) > 64 or
            any(not isinstance(p, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", p)
                for p in provider_ids) or
            not isinstance(query, str) or not query.strip() or len(query) > 100 or
            not all(isinstance(items, list) and len(items) <= 20 and all(
                isinstance(item, str) and 0 < len(item) <= 100 for item in items)
                for items in (prefixes, excluded)) or
            type(limit) is not int or not 1 <= limit <= 50 or
            type(offset) is not int or not 0 <= offset <= 10000):
        raise ValueError("Invalid catalogue search")
    if not provider_ids:
        return {"items": [], "more": False}
    try:
        remote = central_catalog.call("wurlitzer_search", {
            "providers": provider_ids, "q": query, "prefixes": prefixes, "excluded": excluded,
            "limit": limit, "offset": offset,
        })
    except central_catalog.CentralError as error:
        if error.reason == "central_failed" and error.status == 400:
            raise central_catalog.CentralError(
                "central_search_unavailable", error.peer_id,
                "Combined search was refused; check the catalogue node's version and providers", 503
            ) from None
        raise
    if remote is not None:
        return remote
    placeholders = ",".join("?" for _ in provider_ids)
    escaped = _normalize(query.strip()).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rank = "CASE " + " ".join(
        f"WHEN substr(search,1,?)=? THEN {index}" for index in range(len(prefixes))
    ) + f" ELSE {len(prefixes)} END" if prefixes else "CASE WHEN 1 THEN 0 END"
    exclusion = "".join(" AND instr(search,?)=0" for _ in excluded)
    prefix_args = []
    for prefix in prefixes:
        normalized = _normalize(prefix)
        prefix_args.extend((len(normalized), normalized))
    with closing(_db()) as db:
        deadline = time.monotonic() + VOD_SEARCH_TIMEOUT
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        rows = db.execute(f"""SELECT provider,kind,item_id,name,category,extension FROM items
            WHERE provider IN ({placeholders}) AND kind IN ('movies','series')
              AND search LIKE ? ESCAPE '\\' {exclusion}
            ORDER BY {rank},search,provider,kind,item_id LIMIT ? OFFSET ?""",
                          (*provider_ids, "%" + escaped + "%",
                           *(_normalize(word) for word in excluded), *prefix_args,
                           limit + 1, offset)).fetchall()
    has_more = len(rows) > limit
    truncated = has_more and offset + limit > 10000
    return {"items": [dict(zip(("provider_id", "kind", "id", "name", "category", "extension"), row))
                      for row in rows[:limit]], "more": has_more and not truncated, "truncated": truncated}


def _normalize(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(c))


def _field(value, max_length, field, item_index):
    if value is None:
        return ""
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise CatalogueError("invalid_field", field=field, item_index=item_index)
    value = str(value).strip()
    if len(value) > max_length:
        raise CatalogueError("field_too_long", field=field, item_index=item_index,
                             limit=max_length)
    return value


def get_live_channels():
    """Return imported live channels in the common channel shape."""
    try:
        providers = {p["id"]: p for p in iptv.get_providers()}
        if not providers:
            return []
        with closing(_db()) as db:
            rows = db.execute(
                """SELECT provider, item_id, name, category, epg_id FROM items
                   WHERE kind = 'live' ORDER BY provider, search, item_id"""
            ).fetchall()
    except (OSError, ValueError, sqlite3.Error) as exc:
        log.warning("Imported IPTV channels unavailable: %s", exc)
        return []
    channels = []
    for provider_id, item_id, name, category, epg_id in rows:
        provider = providers.get(provider_id)
        if not provider:
            continue
        channels.append({
            "name": name,
            "ref": f"iptv:{provider_id}:{item_id}",
            "bouquet": provider["name"],
            "source": "iptv",
            "provider_id": provider_id,
            "stream_id": item_id,
            "epg_id": epg_id,
            "category_id": category,
        })
    return channels


def get_live_item(provider_id, item_id):
    """Return a live item by its stable provider-scoped ID."""
    with closing(_db()) as db:
        row = db.execute(
            """SELECT item_id, name, extension, epg_id FROM items
               WHERE provider = ? AND kind = 'live' AND item_id = ?""",
            (provider_id, item_id)).fetchone()
    return ({"id": row[0], "name": row[1], "extension": row[2], "epg_id": row[3] or ""}
            if row else None)


def _remote_rows(provider_id, wanted):
    """Rows held by the catalogue node, or None when this node holds the catalogue."""
    answer = central_catalog.call("items", {"wanted": {
        provider_id: {kind: list(idents) for kind, idents in wanted.items()}}})
    if answer is None:
        return None
    if provider_id not in answer:
        raise central_catalog.CentralError("central_provider_missing", "",
                                           "The catalogue node does not have this provider", 404)
    return answer[provider_id]


def lookup_items(provider_id, wanted):
    """``({kind: {id: name}}, imported kinds)`` for ``wanted`` = {kind: [ids]}."""
    remote = _remote_rows(provider_id, wanted)
    if remote is not None:
        return ({kind: {row[0]: row[1] for row in remote["items"].get(kind, [])} for kind in wanted},
                remote["imported"])
    with closing(_db()) as db:
        imported = imported_kinds(db, provider_id)
        names = {kind: {} for kind in wanted}
        for kind, idents in wanted.items():
            for ident in idents:
                row = db.execute("SELECT name FROM items WHERE provider=? AND kind=? AND item_id=?",
                                 (provider_id, kind, ident)).fetchone()
                if row:
                    names[kind][ident] = row[0]
    return names, imported


def item_extensions(provider_id, kind, idents):
    remote = _remote_rows(provider_id, {kind: idents})
    if remote is not None:
        return {row[0]: row[4] for row in remote["items"].get(kind, [])}
    with closing(_db()) as db:
        rows = [db.execute("SELECT item_id,extension FROM items WHERE provider=? AND kind=? AND item_id=?",
                           (provider_id, kind, ident)).fetchone() for ident in idents]
    return {row[0]: row[1] for row in rows if row}


# Decoration providers put around titles: country/quality tags, never the year.
_TAGS = re.compile(r"\b(?:uhd|fhd|qhd|hd|sd|4k|8k|hevc|h\.?26[45]|raw|1080p?|720p?|2160p?|50fps|60fps)\b")
_COUNTRY = re.compile(r"^\s*(?:[|\[(]\s*[A-Za-z0-9+ ]{2,8}\s*[|\])]|[A-Z]{2,5}\s*(?:[:|]|\s-\s))\s*")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")


def exact_name(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def loose_name(value):
    """(comparable title without decoration, last year mentioned or '')"""
    text = unicodedata.normalize("NFKC", str(value or ""))
    for _ in range(3):
        stripped = _COUNTRY.sub("", text)
        if stripped == text or not stripped.strip():
            break
        text = stripped
    text = _normalize(text)
    years = _YEAR.findall(text)
    plain = _YEAR.sub(" ", _TAGS.sub(" ", text))
    plain = " ".join(re.sub(r"[^\w+]+", " ", plain).split())
    # A title that only consists of tags or a year ("1917") is compared as it is.
    return (plain, years[-1] if years else "") if plain else (" ".join(text.split()), "")


MAX_CANDIDATES = 20


def match_items(provider_id, wanted):
    """Candidates in one provider catalogue for ``wanted`` = {kind: [[id, name], …]}.

    Result per kind and id: {"match": "id"|"name"|"similar"|"", "candidates": […], "count": n};
    only the best level is reported. One pass per kind, no per-entry name search.
    """
    remote = central_catalog.call("match", {"provider": provider_id, "wanted": {
        kind: [[ident, name or ""] for ident, name in entries] for kind, entries in wanted.items()}})
    if remote is not None:
        return remote
    result = {}
    with closing(_db()) as db:
        categories = dict(db.execute(
            "SELECT category_id,name FROM live_categories WHERE provider=?", (provider_id,)))
        for kind, entries in wanted.items():
            exact, loose, found = {}, {}, {}
            for ident, name in entries:
                found[ident] = {"id": [], "name": [], "similar": []}
                if name:
                    exact.setdefault(exact_name(name), []).append(ident)
                    title, year = loose_name(name)
                    loose.setdefault(title, []).append((ident, year))
            if not found:
                result[kind] = {}
                continue
            for item_id, name, category in db.execute(
                    "SELECT item_id,name,category FROM items WHERE provider=? AND kind=?",
                    (provider_id, kind)):
                same = exact.get(exact_name(name), ())
                title, year = loose_name(name)
                near = [ident for ident, wanted_year in loose.get(title, ())
                        if not (year and wanted_year and year != wanted_year)]
                if not same and not near:
                    continue
                item = {"id": item_id, "name": name,
                        "category": categories.get(category, "") if kind == "live" else ""}
                for ident in dict.fromkeys([*same, *near]):
                    level = "similar" if ident not in same else "id" if ident == item_id else "name"
                    found[ident][level].append(item)
            result[kind] = {}
            for ident, levels in found.items():
                level = next((key for key in ("id", "name", "similar") if levels[key]), "")
                items = levels[level] if level else []
                result[kind][ident] = {"match": level, "candidates": items[:MAX_CANDIDATES],
                                       "count": len(items)}
    return result


def _catalog_request(provider, kind):
    action = KINDS[kind][0]
    query = urllib.parse.urlencode({"username": provider["username"],
                                    "password": provider["password"], "action": action})
    return urllib.request.Request(provider["url"] + "/player_api.php?" + query,
                                  headers={"User-Agent": "e2proxy"})


def _epg_request(provider):
    query = urllib.parse.urlencode({"username": provider["username"], "password": provider["password"]})
    return urllib.request.Request(provider["url"] + "/xmltv.php?" + query,
                                  headers={"User-Agent": "e2proxy", "Accept-Encoding": "gzip"})


def _cleanup_staged_catalogue(staged):
    if not staged:
        return
    timer = staged.get("expiry_timer")
    if timer:
        timer.cancel()
    for path in staged.get("files", {}).values():
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError:
            log.warning("Could not remove temporary IPTV catalogue file")
    directory = staged.get("directory")
    if directory:
        try:
            os.rmdir(directory)
        except FileNotFoundError:
            pass
        except OSError:
            log.warning("Could not remove temporary IPTV catalogue directory")


def _expire_staged_catalogues():
    now = time.monotonic()
    expired = [provider_id for provider_id, staged in _staged_catalogues.items()
               if now - staged["created"] > STAGED_CATALOG_TTL]
    for provider_id in expired:
        _cleanup_staged_catalogue(_staged_catalogues.pop(provider_id))


def _expire_staged_catalogue(provider_id, staged):
    with _job_lock:
        if _staged_catalogues.get(provider_id) is staged:
            _staged_catalogues.pop(provider_id, None)
            _cleanup_staged_catalogue(staged)


def _cleanup_orphaned_stage_directories():
    cutoff = time.time() - STAGED_CATALOG_TTL
    try:
        entries = os.scandir(iptv.DATA_DIR)
    except FileNotFoundError:
        return
    with entries:
        for entry in entries:
            if not entry.name.startswith(".iptv-catalog-stage-") or not entry.is_dir(follow_symlinks=False):
                continue
            try:
                if entry.stat(follow_symlinks=False).st_mtime >= cutoff:
                    continue
                with os.scandir(entry.path) as files:
                    for child in files:
                        if child.name in {kind + ".json" for kind in KINDS} and child.is_file(follow_symlinks=False):
                            os.unlink(child.path)
                os.rmdir(entry.path)
            except FileNotFoundError:
                continue
            except OSError:
                log.warning("Could not remove expired temporary IPTV catalogue data")


def _cleanup_orphaned_import_databases():
    cutoff = time.time() - STAGED_CATALOG_TTL
    try:
        entries = os.scandir(iptv.DATA_DIR)
    except FileNotFoundError:
        return
    with entries:
        for entry in entries:
            if not entry.name.startswith((".iptv-import-", ".iptv-export-")) or not entry.is_file(follow_symlinks=False):
                continue
            try:
                if entry.stat(follow_symlinks=False).st_mtime < cutoff:
                    os.unlink(entry.path)
            except FileNotFoundError:
                continue
            except OSError:
                log.warning("Could not remove expired temporary IPTV import database")


def _download_catalogue(provider, kind, path, byte_limit, progress):
    request = _catalog_request(provider, kind)
    with urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=15) as response:
        raw_length = response.headers.get("Content-Length")
        try:
            declared_length = int(raw_length) if raw_length is not None else None
        except ValueError:
            declared_length = None
        if declared_length is not None and declared_length > byte_limit:
            raise CatalogueError("catalog_too_large", limit_bytes=byte_limit,
                                 declared_bytes=declared_length)
        total = 0
        with open(path, "wb") as target:
            while True:
                chunk = response.read(min(65536, byte_limit - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > byte_limit:
                    raise CatalogueError("catalog_too_large", limit_bytes=byte_limit,
                                         at_least_bytes=total)
                target.write(chunk)
                progress(total)
    return total


def _iter_json_array(source):
    """Decode a top-level JSON array one bounded item at a time."""
    decoder = json.JSONDecoder()
    buffer = ""
    position = 0
    eof = False

    def compact():
        nonlocal buffer, position
        if position:
            buffer = buffer[position:]
            position = 0

    def fill():
        nonlocal buffer, eof
        chunk = source.read(65536)
        if chunk:
            buffer += chunk
            return True
        eof = True
        return False

    def skip_whitespace():
        nonlocal position
        while True:
            while position < len(buffer) and buffer[position].isspace():
                position += 1
            if position < len(buffer) or eof:
                return
            compact()
            fill()

    def next_char():
        nonlocal position
        skip_whitespace()
        if position >= len(buffer):
            raise CatalogueError("invalid_json")
        char = buffer[position]
        position += 1
        return char

    def ensure_end():
        while True:
            skip_whitespace()
            if position < len(buffer):
                raise CatalogueError("invalid_json")
            if eof:
                return
            compact()
            fill()

    skip_whitespace()
    if position >= len(buffer) and not eof:
        fill()
        skip_whitespace()
    if next_char() != "[":
        raise CatalogueError("invalid_catalog")

    item_index = 0
    separator = next_char()
    if separator == "]":
        ensure_end()
        return
    position -= 1
    while True:
        skip_whitespace()
        compact()
        while True:
            try:
                item_start = position
                entry, end = decoder.raw_decode(buffer, position)
                position = end
                if end - item_start > MAX_ITEM_CHARS:
                    raise CatalogueError("catalog_item_too_large", item_index=item_index + 1)
                break
            except json.JSONDecodeError as exc:
                if eof:
                    raise exc
                if len(buffer) - position > MAX_ITEM_CHARS:
                    raise CatalogueError("catalog_item_too_large", item_index=item_index + 1)
                compact()
                fill()
            except RecursionError as exc:
                raise CatalogueError("invalid_json") from exc
        item_index += 1
        yield item_index, entry
        separator = next_char()
        if separator == "]":
            ensure_end()
            return
        if separator != ",":
            raise CatalogueError("invalid_json")


def _catalogue_rows(provider, kind, path):
    id_key = KINDS[kind][1]
    try:
        with open(path, encoding="utf-8") as source:
            for item_index, entry in _iter_json_array(source):
                if not isinstance(entry, dict):
                    raise CatalogueError("invalid_item", item_index=item_index)
                ident = _field(entry.get(id_key), 100, id_key, item_index)
                name = _field(entry.get("name"), 500, "name", item_index)
                if not ident or not re.fullmatch(r"[A-Za-z0-9._-]+", ident):
                    raise CatalogueError("invalid_identifier", item_index=item_index)
                if not name:
                    raise CatalogueError("missing_name", item_index=item_index)
                category = _field(entry.get("category_id"), 100, "category_id", item_index)
                extra_categories = []
                if kind == "live":
                    category_ids = entry.get("category_ids", [])
                    if category_ids is None:
                        category_ids = []
                    if isinstance(category_ids, (str, int)) and not isinstance(category_ids, bool):
                        category_ids = [category_ids]
                    if not isinstance(category_ids, list) or len(category_ids) > 100:
                        raise CatalogueError("invalid_field", field="category_ids", item_index=item_index)
                    for value in category_ids:
                        ident_category = _field(value, 100, "category_ids", item_index)
                        if ident_category and ident_category != category and ident_category not in extra_categories:
                            extra_categories.append(ident_category)
                    if not category and extra_categories:
                        category = extra_categories.pop(0)
                epg_id = _field(entry.get("epg_channel_id"), 250, "epg_channel_id", item_index)
                extension = _field(entry.get("container_extension"), 20, "container_extension", item_index)
                yield ((provider["id"], kind, ident, name, category, epg_id,
                        extension, _normalize(name)), extra_categories)
    except UnicodeError as exc:
        raise CatalogueError("invalid_encoding") from exc


def _import_catalogue_kind(provider, kind, path):
    """Validate a staged list off to the side, then replace its cache atomically."""
    _cleanup_orphaned_import_databases()
    fd, staging_path = tempfile.mkstemp(prefix=".iptv-import-", dir=iptv.DATA_DIR)
    os.close(fd)
    count = 0
    try:
        with closing(sqlite3.connect(staging_path)) as staging, staging:
            staging.execute("""CREATE TABLE items (
                provider TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL,
                name TEXT NOT NULL, category TEXT NOT NULL, epg_id TEXT NOT NULL,
                extension TEXT NOT NULL, search TEXT NOT NULL,
                PRIMARY KEY(provider, kind, item_id))""")
            staging.execute("""CREATE TABLE live_extra_categories (
                provider TEXT NOT NULL, category_id TEXT NOT NULL, item_id TEXT NOT NULL,
                PRIMARY KEY(provider, category_id, item_id))""")
            for row, extra_categories in _catalogue_rows(provider, kind, path):
                try:
                    staging.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row)
                    staging.executemany("INSERT INTO live_extra_categories VALUES (?, ?, ?)",
                                        ((row[0], category, row[2]) for category in extra_categories))
                except sqlite3.IntegrityError as exc:
                    raise CatalogueError("duplicate_identifier", item_index=count + 1) from exc
                count += 1
                if count % 500 == 0:
                    staging.commit()
                    if os.path.getsize(staging_path) > MAX_IMPORT_DB_BYTES:
                        raise CatalogueError("catalog_storage_too_large",
                                             limit_bytes=MAX_IMPORT_DB_BYTES)
            staging.commit()
            if os.path.getsize(staging_path) > MAX_IMPORT_DB_BYTES:
                raise CatalogueError("catalog_storage_too_large",
                                     limit_bytes=MAX_IMPORT_DB_BYTES)
        with closing(_db()) as db, db:
            if not count and db.execute(
                    "SELECT 1 FROM items WHERE provider = ? AND kind = ? LIMIT 1",
                    (provider["id"], kind)).fetchone():
                raise CatalogueError("empty_catalog_preserved")
            db.execute("DELETE FROM items WHERE provider = ? AND kind = ?",
                       (provider["id"], kind))
            db.execute("DELETE FROM partial_catalogues WHERE provider=? AND kind=?",
                       (provider["id"], kind))
            if kind == "live":
                db.execute("DELETE FROM live_extra_categories WHERE provider=?", (provider["id"],))
            with closing(sqlite3.connect(staging_path)) as staging:
                db.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                               staging.execute("SELECT * FROM items"))
                if kind == "live":
                    db.executemany("INSERT INTO live_extra_categories VALUES (?, ?, ?)",
                                   staging.execute("SELECT * FROM live_extra_categories"))
        return count
    finally:
        try:
            os.unlink(staging_path)
        except FileNotFoundError:
            pass


def epg_path(provider_id):
    """Local XMLTV cache path; provider ids never become filesystem paths."""
    digest = hashlib.sha256(provider_id.encode("utf-8")).hexdigest()
    return os.path.join(iptv.DATA_DIR, "iptv_epg", digest + ".xml")


def _same_account(provider):
    current = iptv.get_provider(provider["id"])
    return current and all(current.get(k) == provider.get(k) for k in ("url", "username", "password"))


def epg_meta_path(provider_id):
    return epg_path(provider_id) + ".json"


def load_epg_meta(provider_id):
    """Sidecar of the filtered provider XMLTV: kept channel ids and name matches."""
    try:
        with open(epg_meta_path(provider_id), encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return {"ids": [], "keys": {}, "wanted_keys": [], "programme_ids": [], "fetched": 0}
    if not isinstance(meta, dict):
        return {"ids": [], "keys": {}, "wanted_keys": [], "programme_ids": [], "fetched": 0}
    return meta


def wanted_epg(provider_id):
    """Provider EPG channel ids and name keys needed by the favorites.

    Channels without an ``epg_channel_id`` in the catalogue are matched by name
    against the provider XMLTV ``display-name`` (e.g. "PRIME: DAS ERSTE ᴿᴬᵂ")."""
    from e2proxy.favorites import load_favorites, normalize_ref, source_refs
    from e2proxy.logos import logo_key

    prefix = f"iptv:{provider_id}:"
    ids, keys = set(), set()
    for favorite in load_favorites():
        selection = favorite.get("epg_selection") or {}
        mode = selection.get("mode", "auto")
        if mode in ("sat", "online"):
            continue
        refs = ([normalize_ref(selection.get("ref", ""))] if mode == "iptv" else
                [normalize_ref(favorite.get("ref", "")), *source_refs(favorite)])
        for ref in dict.fromkeys(refs):
            if not ref.startswith(prefix):
                continue
            row = get_live_item(provider_id, ref[len(prefix):])
            if not row:
                continue
            if row.get("epg_id"):
                ids.add(row["epg_id"])
            else:
                keys.update(k for k in (logo_key(row["name"]), logo_key(favorite.get("name")))
                            if k)
    return ids, keys


def _xmltv_time(value):
    try:
        stamp = datetime.strptime(value[:14], "%Y%m%d%H%M%S")
    except (TypeError, ValueError):
        return None
    offset = (value or "")[14:].strip()
    if re.fullmatch(r"[+-]\d{4}", offset):
        sign = 1 if offset[0] == "+" else -1
        stamp -= sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5]))
    return stamp.replace(tzinfo=timezone.utc).timestamp()


def _fetch_epg(provider, wanted=None):
    """Stream the provider XMLTV and keep only the favorites' channels.

    Up to ``MAX_EPG_DOWNLOAD`` decompressed bytes are validated and parsed
    incrementally; the stored file holds at most ``MAX_EPG`` bytes of the wanted
    channels and programmes that have not ended more than 12 h ago."""
    from e2proxy.logos import logo_key

    ids, keys = wanted if wanted is not None else wanted_epg(provider["id"])
    request = _epg_request(provider)
    target = epg_path(provider["id"])
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".epg-", dir=os.path.dirname(target))
    kept_ids, candidates, programme_ids = set(ids), {}, set()
    # Some providers reuse a placeholder id (e.g. "TS" for 400+ channels); a name
    # match to it would show a dummy guide. Real ids share only a few variants.
    names_of, ambiguous = {}, set()
    cutoff = time.time() - EPG_KEEP_PAST
    try:
        parser = expat.ParserCreate()
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)

        def doctype(name, system_id, public_id, internal_subset):
            if name != "tv" or internal_subset:
                raise CatalogueError("xml_dtd", internal_subset=bool(internal_subset))

        def reject_entity(*args):
            raise CatalogueError("xml_dtd")

        parser.StartDoctypeDeclHandler = doctype
        parser.EntityDeclHandler = reject_entity
        parser.ExternalEntityRefHandler = reject_entity
        pull = ET.XMLPullParser(events=("start", "end"))
        state = {"root": None, "programmes": 0, "kept": 0, "written": 0}

        def write(out, text):
            data = text.encode("utf-8")
            state["written"] += len(data)
            if state["written"] > MAX_EPG:
                raise CatalogueError("epg_too_large", limit_bytes=MAX_EPG)
            out.write(data)

        def drain(out):
            for event, elem in pull.read_events():
                if state["root"] is None:
                    if event != "start" or elem.tag != "tv":
                        raise CatalogueError("invalid_xml_root")
                    state["root"] = elem
                    continue
                if event != "end" or elem.tag not in ("channel", "programme"):
                    continue
                if elem.tag == "channel":
                    ident = elem.get("id", "")
                    names = [logo_key(name.text) for name in elem.iterfind("display-name")]
                    seen = names_of.setdefault(ident, set())
                    if ident not in ambiguous:
                        seen.update(hash(key) for key in names)
                    if len(seen) > EPG_SHARED_ID_NAMES and ident not in ambiguous:
                        ambiguous.add(ident)
                        seen.clear()
                        if ident not in ids:
                            kept_ids.discard(ident)
                    if keys and ident not in ambiguous:
                        for key in names:
                            if key in keys:
                                candidates.setdefault(key, []).append(ident)
                                kept_ids.add(ident)
                    if ident in kept_ids:
                        elem.tail = None
                        write(out, "  " + ET.tostring(elem, encoding="unicode") + "\n")
                else:
                    state["programmes"] += 1
                    stop = _xmltv_time(elem.get("stop") or elem.get("start"))
                    if elem.get("channel") in kept_ids and (stop is None or stop >= cutoff):
                        state["kept"] += 1
                        programme_ids.add(elem.get("channel"))
                        elem.tail = None
                        write(out, "  " + ET.tostring(elem, encoding="unicode") + "\n")
                state["root"].clear()

        with os.fdopen(fd, "wb") as out, \
             urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=30) as response:
            out.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<tv>\n')
            stream = gzip.GzipFile(fileobj=response) if response.headers.get("Content-Encoding", "").lower() == "gzip" else response
            total = 0
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_EPG_DOWNLOAD:
                    raise CatalogueError("epg_too_large", limit_bytes=MAX_EPG_DOWNLOAD)
                if b"\x00" in chunk:
                    raise CatalogueError("invalid_encoding")
                try:
                    parser.Parse(chunk, False)
                    pull.feed(chunk)
                    drain(out)
                except (expat.ExpatError, ET.ParseError) as exc:
                    line, column = getattr(exc, "lineno", None), getattr(exc, "offset", None)
                    if isinstance(exc, ET.ParseError):
                        line, column = exc.position
                    raise CatalogueError("invalid_xml", line=line, column=column) from exc
            try:
                parser.Parse(b"", True)
                pull.close()
                drain(out)
            except (expat.ExpatError, ET.ParseError) as exc:
                raise CatalogueError("invalid_xml") from exc
            if state["root"] is None:
                raise CatalogueError("invalid_xml_root")
            out.write(b"</tv>\n")
        if not state["programmes"]:
            raise CatalogueError("empty_epg")
        if not _same_account(provider):
            raise CatalogueError("account_changed")
        matched = {}
        for key, idents in candidates.items():
            usable = [ident for ident in idents if ident not in ambiguous]
            if usable:
                matched[key] = usable[0]
        meta = {"ids": sorted(kept_ids), "keys": matched, "wanted_keys": sorted(keys),
                "programme_ids": sorted(programme_ids), "fetched": int(time.time())}
        meta_temp = temp + ".json"
        with open(meta_temp, "w", encoding="utf-8") as f:
            json.dump(meta, f)
        os.replace(temp, target)
        os.replace(meta_temp, epg_meta_path(provider["id"]))
        return total, state["kept"]
    finally:
        for path in (temp, temp + ".json"):
            if os.path.exists(path):
                os.unlink(path)


def refresh_provider_epg(force=False):
    """Refresh the filtered EPG of every provider with IPTV favorites.

    Skipped while the stored file is younger than ``EPG_MAX_AGE`` and already
    covers all wanted channels; failures keep the previous file."""
    refreshed = 0
    for provider in iptv.get_providers():
        provider_id = provider["id"]
        try:
            ids, keys = wanted_epg(provider_id)
        except (OSError, ValueError, sqlite3.Error) as exc:
            log.warning("IPTV EPG provider=%s skipped: %s", provider_id, exc)
            continue
        if not ids and not keys:
            continue
        meta = load_epg_meta(provider_id)
        fresh = (os.path.isfile(epg_path(provider_id))
                 and time.time() - meta.get("fetched", 0) < EPG_MAX_AGE
                 and ids <= set(meta.get("ids", []))
                 and keys <= set(meta.get("wanted_keys", [])))
        if fresh and not force:
            continue
        started = time.monotonic()
        try:
            total, kept = _fetch_epg(provider, (ids, keys))
        except (OSError, ValueError, UnicodeError, HTTPException, ET.ParseError, EOFError,
                zlib.error) as exc:
            reason, details = _failure(exc)
            log.warning("IPTV EPG refresh failed provider=%s reason=%s details=%s",
                        provider_id, reason, json.dumps(details, sort_keys=True))
            continue
        refreshed += 1
        log.info("IPTV EPG refreshed provider=%s bytes=%d programmes=%d duration_s=%.1f",
                 provider_id, total, kept, time.monotonic() - started)
    return refreshed


def _inspect(provider):
    provider_id = provider["id"]
    staged = {"directory": None, "files": {}, "sizes": {},
              "created": time.monotonic(),
              "account": tuple(provider.get(k) for k in ("url", "username", "password"))}
    total_bytes = 0
    stage = "live"
    started = time.monotonic()
    try:
        os.makedirs(iptv.DATA_DIR, exist_ok=True)
        _cleanup_orphaned_stage_directories()
        directory = tempfile.mkdtemp(prefix=".iptv-catalog-stage-", dir=iptv.DATA_DIR)
        staged["directory"] = directory
        log.info("IPTV catalogue size check started provider=%s", provider_id)
        for kind in KINDS:
            stage = kind
            with _job_lock:
                _jobs[provider_id].update(stage=stage, bytes_read=0)
            path = os.path.join(directory, kind + ".json")
            staged["files"][kind] = path

            def progress(count):
                with _job_lock:
                    _jobs[provider_id]["bytes_read"] = count

            size = _download_catalogue(provider, kind, path, MAX_RESPONSE - total_bytes, progress)
            total_bytes += size
            staged["files"][kind] = path
            staged["sizes"][kind] = size
            log.info("IPTV catalogue size provider=%s kind=%s bytes=%d",
                     provider_id, kind, size)
        if not _same_account(provider):
            raise CatalogueError("account_changed")
        expiry = threading.Timer(STAGED_CATALOG_TTL, _expire_staged_catalogue,
                                 args=(provider_id, staged))
        expiry.daemon = True
        staged["expiry_timer"] = expiry
        with _job_lock:
            _expire_staged_catalogues()
            for old_id, old_stage in list(_staged_catalogues.items()):
                _cleanup_staged_catalogue(old_stage)
                del _staged_catalogues[old_id]
            _staged_catalogues[provider_id] = staged
            _jobs[provider_id].update(running=False, ok=True, stage=None, sizes=dict(staged["sizes"]),
                                      total_bytes=total_bytes, bytes_read=0)
        expiry.start()
        log.info("IPTV catalogue size check complete provider=%s total_bytes=%d duration_s=%.1f",
                 provider_id, total_bytes, time.monotonic() - started)
    except Exception as exc:
        _cleanup_staged_catalogue(staged)
        reason, details = _failure(exc)
        log.warning("IPTV catalogue size check failed provider=%s stage=%s reason=%s error=%s details=%s",
                    provider_id, stage, reason, type(exc).__name__, json.dumps(details, sort_keys=True))
        with _job_lock:
            _jobs[provider_id].update(running=False, ok=False, stage=stage, reason=reason,
                                      details=details, sizes=dict(staged["sizes"]),
                                      total_bytes=total_bytes, bytes_read=0)


def _run(provider, staged):
    provider_id = provider["id"]
    stage = "live"
    started = time.monotonic()
    log.info("IPTV catalogue import started provider=%s", provider_id)
    try:
        for kind in KINDS:
            stage = kind
            with _job_lock:
                _jobs[provider_id]["stage"] = stage
            stage_started = time.monotonic()
            log.info("IPTV catalogue import provider=%s stage=%s started", provider_id, stage)
            if not _same_account(provider):
                raise CatalogueError("account_changed")
            count = _import_catalogue_kind(provider, kind, staged["files"][kind])
            if kind == "live":
                from e2proxy import channels
                with channels.channel_cache_lock:
                    channels.channel_cache["last_update"] = 0
            with _job_lock:
                _jobs[provider_id]["completed"].append(kind)
            log.info("IPTV catalogue import provider=%s stage=%s items=%d duration_s=%.1f",
                     provider_id, stage, count, time.monotonic() - stage_started)
        stage = "epg"
        with _job_lock:
            _jobs[provider_id]["stage"] = stage
        stage_started = time.monotonic()
        log.info("IPTV catalogue import provider=%s stage=%s started", provider_id, stage)
        epg_bytes, programmes = _fetch_epg(provider)
        log.info("IPTV catalogue import provider=%s stage=epg bytes=%d programmes=%d duration_s=%.1f",
                 provider_id, epg_bytes, programmes, time.monotonic() - stage_started)
        log.info("IPTV catalogue import complete provider=%s duration_s=%.1f",
                 provider_id, time.monotonic() - started)
        with _job_lock:
            _jobs[provider_id]["completed"].append("epg")
            _jobs[provider_id].update(running=False, ok=True, stage=None)
    except (OSError, ValueError, UnicodeError, sqlite3.Error, HTTPException, ET.ParseError, EOFError, zlib.error) as exc:
        reason, details = _failure(exc)
        log.warning("IPTV catalogue import failed provider=%s stage=%s reason=%s details=%s duration_s=%.1f",
                    provider_id, stage, reason, json.dumps(details, sort_keys=True),
                    time.monotonic() - started)
        with _job_lock:
            _jobs[provider_id].update(running=False, ok=False, error="Catalogue import failed",
                                      stage=stage, reason=reason, details=details,
                                      sizes=dict(staged["sizes"]), total_bytes=sum(staged["sizes"].values()))
    finally:
        with _job_lock:
            if _staged_catalogues.get(provider_id) is staged:
                _staged_catalogues.pop(provider_id, None)
        _cleanup_staged_catalogue(staged)


@extensions.route("POST", "/api/iptv/catalog/url")
def catalogue_url(req):
    provider_id = req.data.get("id")
    kind = req.data.get("kind")
    if not isinstance(provider_id, str) or not isinstance(kind, str) or kind not in (*KINDS, "epg"):
        return {"ok": False, "error": "Provider and catalogue kind are required"}, 400
    provider = iptv.get_provider(provider_id)
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    request = _epg_request(provider) if kind == "epg" else _catalog_request(provider, kind)
    return {"ok": True, "url": request.full_url}


@extensions.route("GET", "/api/iptv/catalog/download")
def download_catalogue(req):
    global _exporting
    provider_id, kind = req.arg("id"), req.arg("kind")
    if not provider_id or kind not in (*KINDS, "epg"):
        return {"ok": False, "error": "Provider and catalogue kind are required"}, 400
    provider = iptv.get_provider(provider_id)
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    with _job_lock:
        if _exporting or _pipeline_provider is not None or any(job["running"] for job in _jobs.values()):
            return {"ok": False, "error": "A catalogue operation is already running"}, 409
        _exporting = True
    path = None

    def cleanup():
        global _exporting
        try:
            if path:
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
                except OSError:
                    log.warning("Could not remove temporary IPTV export")
        finally:
            with _job_lock:
                _exporting = False

    handed_off = False
    try:
        os.makedirs(iptv.DATA_DIR, exist_ok=True)
        _cleanup_orphaned_import_databases()
        fd, path = tempfile.mkstemp(prefix=".iptv-export-", dir=iptv.DATA_DIR)
        os.close(fd)
        if kind == "epg":
            with urllib.request.build_opener(iptv.NoRedirect).open(_epg_request(provider), timeout=15) as response:
                stream = gzip.GzipFile(fileobj=response) if response.headers.get("Content-Encoding", "").lower() == "gzip" else response
                total = 0
                with open(path, "wb") as target:
                    while chunk := stream.read(65536):
                        total += len(chunk)
                        if total > MAX_EPG:
                            raise CatalogueError("epg_too_large", limit_bytes=MAX_EPG)
                        target.write(chunk)
        else:
            _download_catalogue(provider, kind, path, MAX_RESPONSE, lambda count: None)
        if not _same_account(provider):
            raise CatalogueError("account_changed")
        result = extensions.FileResponse(path, "iptv-" + kind + (".xml" if kind == "epg" else ".json"), cleanup)
        handed_off = True
        return result
    except (OSError, ValueError, UnicodeError, HTTPException, EOFError, zlib.error) as exc:
        reason, details = _failure(exc)
        log.warning("IPTV catalogue download failed provider=%s kind=%s reason=%s details=%s",
                    provider_id, kind, reason, json.dumps(details, sort_keys=True))
        return {"ok": False, "error": "Catalogue download failed", "reason": reason, "details": details}, 502
    finally:
        if not handed_off:
            cleanup()


@extensions.route("POST", "/api/iptv/catalog/inspect")
def inspect(req, *, pipeline=False):
    provider_id = req.data.get("id")
    if not isinstance(provider_id, str) or not provider_id:
        return {"ok": False, "error": "Provider id is required"}, 400
    provider = iptv.get_provider(provider_id)
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    remote = None if pipeline else central_catalog.forward("inspect", {"id": provider_id})
    if remote is not None:
        return remote
    with _job_lock:
        if (_exporting or any(job["running"] for job in _jobs.values())
                or (_pipeline_provider is not None and not pipeline)):
            return {"ok": False, "error": "A catalogue operation is already running"}, 409
        _expire_staged_catalogues()
        for old_stage in _staged_catalogues.values():
            _cleanup_staged_catalogue(old_stage)
        _staged_catalogues.clear()
        _jobs[provider_id] = {"running": True, "ok": None, "mode": "inspect",
                              "completed": [], "sizes": {}, "total_bytes": 0}
    if pipeline:
        _inspect(provider)
    else:
        threading.Thread(target=_inspect, args=(provider,), daemon=True,
                         name="iptv-catalog-size").start()
    return {"ok": True, "max_catalog_bytes": MAX_RESPONSE}


@extensions.route("POST", "/api/iptv/catalog/refresh")
def refresh(req, *, pipeline=False):
    provider_id = req.data.get("id")
    if not isinstance(provider_id, str) or not provider_id:
        return {"ok": False, "error": "Provider id is required"}, 400
    provider = iptv.get_provider(provider_id)
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    remote = None if pipeline else central_catalog.forward("refresh", {"id": provider_id})
    if remote is not None:
        return remote
    with _job_lock:
        _expire_staged_catalogues()
        if (_exporting or any(job["running"] for job in _jobs.values())
                or (_pipeline_provider is not None and not pipeline)):
            return {"ok": False, "error": "A catalogue operation is already running"}, 409
        staged = _staged_catalogues.get(provider_id)
        if not staged:
            return {"ok": False, "error": "Check catalogue sizes before importing",
                    "reason": "catalogue_not_inspected"}, 409
        account = tuple(provider.get(k) for k in ("url", "username", "password"))
        if account != staged["account"]:
            _staged_catalogues.pop(provider_id, None)
            _cleanup_staged_catalogue(staged)
            return {"ok": False, "error": "Provider account changed; check catalogue sizes again",
                    "reason": "account_changed"}, 409
        limits = {kind: value * 1024 * 1024
                  for kind, value in iptv.catalog_limits_mb(provider).items()}
        total_bytes = sum(staged["sizes"].values())
        exceeded = [kind for kind in KINDS if staged["sizes"][kind] > limits[kind]]
        if exceeded:
            return {"ok": False, "error": "Catalogue exceeds this provider's configured category limit",
                    "reason": "catalog_too_large", "exceeded": exceeded, "provider_limit_bytes": limits,
                    "sizes": dict(staged["sizes"]), "total_bytes": total_bytes}, 413
        _staged_catalogues.pop(provider_id)
        if staged.get("expiry_timer"):
            staged["expiry_timer"].cancel()
        _jobs[provider_id] = {"running": True, "ok": None, "mode": "import",
                              "completed": [], "stage": None, "sizes": dict(staged["sizes"]),
                              "total_bytes": total_bytes}
    if pipeline:
        _run(provider, staged)
    else:
        threading.Thread(target=_run, args=(provider, staged), daemon=True,
                         name="iptv-catalog").start()
    return {"ok": True}


@extensions.route("GET", "/api/iptv/catalog/status")
def status(req):
    provider_id = req.arg("id")
    provider = iptv.get_provider(provider_id)
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    remote = central_catalog.forward("status", {"id": provider_id})
    if remote is not None:
        return remote
    with _job_lock:
        _expire_staged_catalogues()
        job = dict(_jobs.get(provider_id, {"running": False, "ok": None, "completed": []}))
        job["completed"] = list(job["completed"])
        running = job["running"] or _pipeline_provider == provider_id
    return {"ok": True, "running": running, "result": job["ok"],
            "completed": job["completed"], "error": job.get("error"),
            "stage": job.get("stage"), "reason": job.get("reason"),
            "details": job.get("details", {}), "mode": job.get("mode"),
            "sizes": job.get("sizes", {}), "total_bytes": job.get("total_bytes", 0),
            "bytes_read": job.get("bytes_read", 0), "max_catalog_bytes": MAX_RESPONSE,
            "provider_limit_bytes": {kind: value * 1024 * 1024
                                     for kind, value in iptv.catalog_limits_mb(provider).items()}}


def _idle_provider(provider_id):
    """Require an authenticated provider-reported zero before downloading."""
    from e2proxy.diag import diag_active_streams
    from e2proxy.iptv_vod import has_provider_activity

    if diag_active_streams() or has_provider_activity():
        return False
    request = extensions.Request("POST", "", {}, {"id": provider_id}, "127.0.0.1")
    response = iptv.test_connection(request)
    if isinstance(response, tuple):
        return False
    return response.get("ok") is True and response.get("details", {}).get("active_connections") == 0


def _in_refresh_window(day):
    now = datetime.now()
    return now.date().isoformat() == day and 3 <= now.hour < 6


def _combined_refresh(provider_id, day):
    global _pipeline_provider
    attempted = False
    deferred = False
    try:
        if day and not _in_refresh_window(day):
            with _job_lock:
                _jobs[provider_id].update(ok=False, reason="outside_refresh_window")
            return
        if not _idle_provider(provider_id):
            with _job_lock:
                _jobs[provider_id] = {"running": False, "ok": False, "completed": [],
                                      "reason": "provider_busy_or_unknown"}
            log.info("IPTV catalogue refresh deferred provider=%s: busy or unknown", provider_id)
            return
        attempted = True
        request = extensions.Request("POST", "", {}, {"id": provider_id}, "127.0.0.1")
        for operation in (inspect, refresh):
            result = operation(request, pipeline=True)
            if isinstance(result, tuple):
                payload, _ = result
                log.warning("IPTV catalogue refresh rejected provider=%s reason=%s",
                            provider_id, payload.get("reason", "operation_busy"))
                with _job_lock:
                    job = _jobs.setdefault(provider_id, {"completed": []})
                    job.update(running=False, ok=False, error=payload.get("error"),
                               reason=payload.get("reason"))
                return
            with _job_lock:
                job = dict(_jobs[provider_id])
            if job["ok"] is not True:
                return
            if operation is inspect and day and not _in_refresh_window(day):
                deferred = True
                with _job_lock:
                    _jobs[provider_id].update(ok=False, reason="outside_refresh_window")
                return
            if operation is inspect and not _idle_provider(provider_id):
                deferred = True
                with _job_lock:
                    _jobs[provider_id].update(ok=False, reason="provider_busy_or_unknown")
                return
    except Exception as error:
        log.error("IPTV catalogue refresh failed provider=%s error=%s", provider_id, type(error).__name__)
        with _job_lock:
            job = _jobs.setdefault(provider_id, {"completed": []})
            job.update(running=False, ok=False, error="Catalogue refresh failed")
    finally:
        if day and attempted and not deferred:
            try:
                with closing(_db()) as db, db:
                    db.execute("INSERT OR REPLACE INTO refresh_days(provider,day) VALUES (?,?)",
                               (provider_id, day))
            except (OSError, sqlite3.Error) as error:
                log.error("IPTV refresh schedule could not be saved: %s", type(error).__name__)
        with _job_lock:
            _pipeline_provider = None
        _refresh_pipeline.release()


def _start_combined_refresh(provider_id, day=None):
    global _pipeline_provider
    if not isinstance(provider_id, str) or not provider_id:
        return {"ok": False, "error": "Provider id is required"}, 400
    if not iptv.get_provider(provider_id):
        return {"ok": False, "error": "Provider not found"}, 404
    if not _refresh_pipeline.acquire(blocking=False):
        return {"ok": False, "error": "A catalogue operation is already running"}, 409
    with _job_lock:
        if _exporting or any(job["running"] for job in _jobs.values()):
            _refresh_pipeline.release()
            return {"ok": False, "error": "A catalogue operation is already running"}, 409
        _pipeline_provider = provider_id
        _jobs[provider_id] = {"running": False, "ok": None, "completed": [], "stage": None}
    try:
        threading.Thread(target=_combined_refresh, args=(provider_id, day),
                         daemon=True, name="iptv-catalog-refresh").start()
    except Exception:
        with _job_lock:
            _pipeline_provider = None
        _refresh_pipeline.release()
        raise
    return {"ok": True}


@extensions.route("POST", "/api/iptv/catalog/update")
def update_catalogue(req):
    provider_id = req.data.get("id")
    if isinstance(provider_id, str) and iptv.get_provider(provider_id):
        remote = central_catalog.forward("update", {"id": provider_id})
        if remote is not None:
            return remote
    return _start_combined_refresh(provider_id)


def _scheduled_refresh():
    from e2proxy import node

    if not node.has_iptv():
        return
    now = datetime.now()
    if not 3 <= now.hour < 6:
        return
    try:
        if central_catalog.owner() is not None:
            return
    except central_catalog.CentralError:
        return
    own_id = node.settings()["id"]
    peers = node.check_peers()
    if any(peer.get("status") != "ok" or
           peer.get("role") != "sat" and peer.get("catalog_node") != own_id for peer in peers):
        log.warning("IPTV scheduled refresh deferred: IPTV peer or unavailable peer")
        return
    day = now.date().isoformat()
    with closing(_db()) as db:
        done = {row[0] for row in db.execute("SELECT provider FROM refresh_days WHERE day=?", (day,))}
    pending = [provider["id"] for provider in iptv.get_providers() if provider["id"] not in done]
    if pending:
        provider_id = min(pending, key=lambda ident: _scheduled_attempts.get(ident, 0))
        result = _start_combined_refresh(provider_id, day)
        if not isinstance(result, tuple):
            _scheduled_attempts[provider_id] = time.monotonic()


def _refresh_scheduler():
    while True:
        time.sleep(600)
        try:
            _scheduled_refresh()
        except (OSError, ValueError, sqlite3.Error) as error:
            log.error("IPTV scheduled refresh failed: %s", type(error).__name__)


def _start_refresh_scheduler():
    from e2proxy import node

    if not node.has_iptv():
        return
    threading.Thread(target=_refresh_scheduler, name="iptv-catalog-scheduler", daemon=True).start()


extensions.register(extensions.Extension(name="iptv_catalog_refresh", start=_start_refresh_scheduler))


@extensions.route("GET", "/api/iptv/catalog")
def search(req):
    provider_id = req.arg("id")
    kind = req.arg("kind", "live")
    if not iptv.get_provider(provider_id):
        return {"ok": False, "error": "Provider not found"}, 404
    if kind not in KINDS:
        return {"ok": False, "error": "Invalid catalogue type"}, 400
    try:
        offset = int(req.arg("offset", "0"))
        if offset < 0:
            raise ValueError
    except ValueError:
        return {"ok": False, "error": "Invalid offset"}, 400
    remote = central_catalog.forward("search", {
        "id": provider_id, "kind": kind, "offset": str(offset), "q": req.arg("q")})
    if remote is not None:
        return remote
    query = _normalize(req.arg("q").strip())
    query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with closing(_db()) as db:
        rows = db.execute("""SELECT item_id,name,category,epg_id,extension FROM items
             WHERE provider=? AND kind=? AND search LIKE ? ESCAPE '\\'
             ORDER BY search,item_id LIMIT 51 OFFSET ?""",
                          (provider_id, kind, "%" + query + "%", offset)).fetchall()
    return {"ok": True, "items": [dict(zip(("id", "name", "category", "epg_id", "extension"), row))
                                  for row in rows[:50]], "more": len(rows) > 50}
