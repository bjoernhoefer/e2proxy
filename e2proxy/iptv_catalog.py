"""Bounded Xtream catalogue import and local, paginated search."""
import gzip
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from contextlib import closing
from http.client import HTTPException

from e2proxy import extensions, iptv
from e2proxy.logs import log

MAX_RESPONSE = 16 * 1024 * 1024
MAX_EPG = 64 * 1024 * 1024
KINDS = {"live": ("get_live_streams", "stream_id"),
         "movies": ("get_vod_streams", "stream_id"),
         "series": ("get_series", "series_id")}
_job_lock = threading.Lock()
_jobs = {}


def _db():
    os.makedirs(iptv.DATA_DIR, exist_ok=True)
    db = sqlite3.connect(os.path.join(iptv.DATA_DIR, "iptv_catalog.sqlite3"), timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS items (
        provider TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL,
        name TEXT NOT NULL, category TEXT NOT NULL, epg_id TEXT NOT NULL,
        extension TEXT NOT NULL, search TEXT NOT NULL,
        PRIMARY KEY(provider, kind, item_id))""")
    return db


def _normalize(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(c))


def _field(value, max_length):
    if value is None:
        return ""
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise ValueError("Invalid catalogue field")
    value = str(value).strip()
    if len(value) > max_length:
        raise ValueError("Catalogue field too long")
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
            """SELECT item_id, name, extension FROM items
               WHERE provider = ? AND kind = 'live' AND item_id = ?""",
            (provider_id, item_id)).fetchone()
    return {"id": row[0], "name": row[1], "extension": row[2]} if row else None


def _fetch(provider, kind):
    action, id_key = KINDS[kind]
    query = urllib.parse.urlencode({"username": provider["username"],
                                    "password": provider["password"], "action": action})
    request = urllib.request.Request(provider["url"] + "/player_api.php?" + query,
                                     headers={"User-Agent": "e2proxy"})
    with urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=15) as response:
        data = response.read(MAX_RESPONSE + 1)
    if len(data) > MAX_RESPONSE:
        raise ValueError("Catalogue too large")
    entries = json.loads(data)
    if not isinstance(entries, list):
        raise ValueError("Invalid catalogue")
    result = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid catalogue item")
        ident = _field(entry.get(id_key), 100)
        name = _field(entry.get("name"), 500)
        if (not ident or not re.fullmatch(r"[A-Za-z0-9._-]+", ident) or
                not name or ident in seen):
            raise ValueError("Missing or duplicate catalogue identifier")
        seen.add(ident)
        category = _field(entry.get("category_id"), 100)
        epg_id = _field(entry.get("epg_channel_id"), 250)
        extension = _field(entry.get("container_extension"), 20)
        result.append((provider["id"], kind, ident, name, category, epg_id,
                       extension, _normalize(name)))
    return result


def epg_path(provider_id):
    """Local XMLTV cache path; provider ids never become filesystem paths."""
    digest = hashlib.sha256(provider_id.encode("utf-8")).hexdigest()
    return os.path.join(iptv.DATA_DIR, "iptv_epg", digest + ".xml")


def _same_account(provider):
    current = iptv.get_provider(provider["id"])
    return current and all(current.get(k) == provider.get(k) for k in ("url", "username", "password"))


def _fetch_epg(provider):
    query = urllib.parse.urlencode({"username": provider["username"], "password": provider["password"]})
    request = urllib.request.Request(provider["url"] + "/xmltv.php?" + query,
                                     headers={"User-Agent": "e2proxy", "Accept-Encoding": "gzip"})
    target = epg_path(provider["id"])
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".epg-", dir=os.path.dirname(target))
    try:
        with os.fdopen(fd, "wb") as out, \
             urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=15) as response:
            stream = gzip.GzipFile(fileobj=response) if response.headers.get("Content-Encoding", "").lower() == "gzip" else response
            total = 0
            tail = b""
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_EPG:
                    raise ValueError("EPG too large")
                if b"\x00" in chunk:
                    raise ValueError("Unsupported XMLTV encoding")
                check = (tail + chunk).upper()
                if b"<!DOCTYPE" in check or b"<!ENTITY" in check:
                    raise ValueError("EPG document contains a DTD")
                tail = check[-16:]
                out.write(chunk)
        root = None
        programmes = 0
        for event, elem in ET.iterparse(temp, events=("start", "end")):
            if root is None:
                if event != "start" or elem.tag != "tv":
                    raise ValueError("Invalid XMLTV root")
                root = elem
            if event == "end" and elem.tag == "programme":
                programmes += 1
                root.clear()
            elif event == "end" and elem.tag == "channel":
                root.clear()
        if not programmes:
            raise ValueError("EPG contains no programmes")
        if not _same_account(provider):
            raise ValueError("Provider changed during EPG import")
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _run(provider):
    provider_id = provider["id"]
    try:
        for kind in KINDS:
            rows = _fetch(provider, kind)
            if not _same_account(provider):
                raise ValueError("Provider changed during import")
            with closing(_db()) as db, db:
                if not rows and db.execute(
                        "SELECT 1 FROM items WHERE provider = ? AND kind = ? LIMIT 1",
                        (provider_id, kind)).fetchone():
                    raise ValueError("Empty catalogue would remove existing items")
                db.execute("DELETE FROM items WHERE provider = ? AND kind = ?", (provider_id, kind))
                db.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            if kind == "live":
                from e2proxy import channels
                with channels.channel_cache_lock:
                    channels.channel_cache["last_update"] = 0
            with _job_lock:
                _jobs[provider_id]["completed"].append(kind)
        _fetch_epg(provider)
        with _job_lock:
            _jobs[provider_id]["completed"].append("epg")
        with _job_lock:
            _jobs[provider_id].update(running=False, ok=True)
    except (OSError, ValueError, UnicodeError, sqlite3.Error, HTTPException, ET.ParseError, EOFError, zlib.error):
        log.warning("IPTV catalogue import failed for provider %s", provider_id)
        with _job_lock:
            _jobs[provider_id].update(running=False, ok=False, error="Catalogue import failed")


@extensions.route("POST", "/api/iptv/catalog/refresh")
def refresh(req):
    provider_id = req.data.get("id")
    if not isinstance(provider_id, str) or not provider_id:
        return {"ok": False, "error": "Provider id is required"}, 400
    provider = iptv.get_provider(provider_id)
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    with _job_lock:
        if any(job["running"] for job in _jobs.values()):
            return {"ok": False, "error": "A catalogue import is already running"}, 409
        _jobs[provider_id] = {"running": True, "ok": None, "completed": []}
    threading.Thread(target=_run, args=(provider,), daemon=True, name="iptv-catalog").start()
    return {"ok": True}


@extensions.route("GET", "/api/iptv/catalog/status")
def status(req):
    provider_id = req.arg("id")
    if not iptv.get_provider(provider_id):
        return {"ok": False, "error": "Provider not found"}, 404
    with _job_lock:
        job = dict(_jobs.get(provider_id, {"running": False, "ok": None, "completed": []}))
        job["completed"] = list(job["completed"])
    return {"ok": True, "running": job["running"], "result": job["ok"],
            "completed": job["completed"], "error": job.get("error")}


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
    query = _normalize(req.arg("q").strip())
    query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with closing(_db()) as db:
        rows = db.execute("""SELECT item_id,name,category,epg_id,extension FROM items
             WHERE provider=? AND kind=? AND search LIKE ? ESCAPE '\\'
             ORDER BY search,item_id LIMIT 51 OFFSET ?""",
                          (provider_id, kind, "%" + query + "%", offset)).fetchall()
    return {"ok": True, "items": [dict(zip(("id", "name", "category", "epg_id", "extension"), row))
                                  for row in rows[:50]], "more": len(rows) > 50}
