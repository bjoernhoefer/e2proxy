"""Plex .strm exports for selected Xtream movies and series episodes."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from contextlib import closing

from e2proxy import extensions, iptv, iptv_catalog
from e2proxy.logs import log

MAX_SERIES_INFO = 4 * 1024 * 1024
MAX_EPISODES = 5000
MAX_EXPORT_FILES = 50000
_refresh_lock = threading.Lock()
_refresh_status_lock = threading.Lock()
_file_sync_lock = threading.Lock()
_stream_slots = threading.BoundedSemaphore(4)
_refresh_status = {"running": False, "done": 0, "total": 0, "errors": 0,
                   "last_run": None}


def _db():
    os.makedirs(iptv.DATA_DIR, exist_ok=True)
    db = sqlite3.connect(os.path.join(iptv.DATA_DIR, "iptv_plex.sqlite3"), timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS movies (
        provider TEXT NOT NULL, item_id TEXT NOT NULL, name TEXT NOT NULL,
        extension TEXT NOT NULL, PRIMARY KEY(provider,item_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS series_rules (
        provider TEXT NOT NULL, series_id TEXT NOT NULL, name TEXT NOT NULL,
        mode TEXT NOT NULL, seasons TEXT NOT NULL, episodes TEXT NOT NULL,
        PRIMARY KEY(provider,series_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS episodes (
        provider TEXT NOT NULL, series_id TEXT NOT NULL, episode_id TEXT NOT NULL,
        name TEXT NOT NULL, season INTEGER NOT NULL, episode INTEGER NOT NULL,
        extension TEXT NOT NULL,
        PRIMARY KEY(provider,series_id,episode_id))""")
    return db


def _id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9._-]{1,100}", value))


def _json_text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _settings():
    with closing(_db()) as db:
        return dict(db.execute("SELECT key,value FROM settings"))


def _providers():
    return {p["id"]: p for p in iptv.get_providers()}


def _series_catalog_name(provider_id, series_id):
    with closing(iptv_catalog._db()) as db:
        row = db.execute(
            "SELECT name FROM items WHERE provider=? AND kind='series' AND item_id=?",
            (provider_id, series_id),
        ).fetchone()
    return row[0] if row else None


def _load_series(provider, series_id):
    query = urllib.parse.urlencode({
        "username": provider["username"], "password": provider["password"],
        "action": "get_series_info", "series_id": series_id,
    })
    request = urllib.request.Request(
        provider["url"] + "/player_api.php?" + query,
        headers={"User-Agent": "e2proxy"},
    )
    with urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=12) as response:
        raw = response.read(MAX_SERIES_INFO + 1)
    if len(raw) > MAX_SERIES_INFO:
        raise ValueError("series_info_too_large")
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("episodes"), dict):
        raise ValueError("invalid_series_info")
    info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
    name = info.get("name")
    if not isinstance(name, str) or not name.strip():
        with closing(iptv_catalog._db()) as db:
            row = db.execute(
                "SELECT name FROM items WHERE provider=? AND kind='series' AND item_id=?",
                (provider["id"], series_id),
            ).fetchone()
        name = row[0] if row else series_id
    episodes = []
    seen = set()
    for season_key, season_items in payload["episodes"].items():
        if not isinstance(season_items, list):
            raise ValueError("invalid_series_info")
        for item in season_items:
            if not isinstance(item, dict):
                raise ValueError("invalid_series_info")
            episode_id = item.get("id")
            if isinstance(episode_id, int) and not isinstance(episode_id, bool):
                episode_id = str(episode_id)
            if not _id(episode_id) or episode_id in seen:
                raise ValueError("invalid_series_info")
            season = item.get("season", season_key)
            number = item.get("episode_num", item.get("episode_number"))
            if isinstance(season, str) and season.isdecimal():
                season = int(season)
            if isinstance(number, str) and number.isdecimal():
                number = int(number)
            if (isinstance(season, bool) or not isinstance(season, int) or
                    not 0 <= season <= 999 or isinstance(number, bool) or
                    not isinstance(number, int) or not 0 <= number <= 9999):
                raise ValueError("invalid_series_info")
            title = item.get("title", item.get("name", ""))
            extension = item.get("container_extension", "")
            if not isinstance(title, str) or len(title) > 500:
                raise ValueError("invalid_series_info")
            if not isinstance(extension, str) or (
                    extension and not re.fullmatch(r"[A-Za-z0-9]{1,10}", extension)):
                raise ValueError("invalid_series_info")
            seen.add(episode_id)
            episodes.append({
                "id": episode_id, "name": title.strip() or f"Episode {number}",
                "season": season, "episode": number, "extension": extension.lower(),
            })
            if len(episodes) > MAX_EPISODES:
                raise ValueError("too_many_episodes")
    if not episodes:
        raise ValueError("empty_series_info")
    return {"name": name.strip()[:500], "episodes": episodes}


def _series_response(provider_id, series_id, details):
    with closing(_db()) as db:
        rule = db.execute(
            "SELECT mode,seasons,episodes FROM series_rules WHERE provider=? AND series_id=?",
            (provider_id, series_id),
        ).fetchone()
    seasons = sorted({item["season"] for item in details["episodes"]})
    groups = []
    selected_seasons = set(json.loads(rule[1])) if rule else set()
    selected_episodes = set(json.loads(rule[2])) if rule else set()
    for season in seasons:
        groups.append({
            "number": season,
            "episodes": [
                {**item, "selected": bool(rule and (
                    rule[0] == "all" or season in selected_seasons or
                    item["id"] in selected_episodes) and item["extension"]),
                 "selected_by_season": season in selected_seasons,
                 "selected_by_episode": item["id"] in selected_episodes}
                for item in details["episodes"] if item["season"] == season
            ],
        })
    return {"ok": True, "name": details["name"], "seasons": groups,
            "mode": rule[0] if rule else "none", "selected_seasons": sorted(selected_seasons)}


@extensions.route("GET", "/api/iptv/plex")
def get_state(req):
    providers = _providers()
    with closing(_db()) as db:
        settings = dict(db.execute("SELECT key,value FROM settings"))
        movies = [{"provider_id": p, "id": item, "name": name}
                  for p, item, name in db.execute(
                      "SELECT provider,item_id,name FROM movies ORDER BY name")]
        series = [{"provider_id": p, "id": ident, "name": name, "mode": mode,
                   "seasons": json.loads(seasons), "episodes": json.loads(episodes)}
                  for p, ident, name, mode, seasons, episodes in db.execute(
                      "SELECT provider,series_id,name,mode,seasons,episodes FROM series_rules ORDER BY name")]
    for movie in movies:
        movie["provider_name"] = providers.get(movie["provider_id"], {}).get("name", "")
    for show in series:
        show["provider_name"] = providers.get(show["provider_id"], {}).get("name", "")
    with _refresh_status_lock:
        status = dict(_refresh_status)
    return {
        "ok": True,
        "base_url": settings.get("base_url", ""),
        "section_id": settings.get("section_id", ""),
        "output_path": os.path.join(iptv.DATA_DIR, "iptv_plex"),
        "movies": movies,
        "series": series,
        "refresh": status,
        "providers": [{"id": p["id"], "name": p["name"]} for p in providers.values()],
    }


@extensions.route("POST", "/api/iptv/plex/settings")
def save_settings(req):
    base_url = req.data.get("base_url", "")
    section_id = req.data.get("section_id", "")
    if (not isinstance(base_url, str) or len(base_url) > 300 or
            not isinstance(section_id, str) or len(section_id) > 20):
        return {"ok": False, "error": "Invalid settings"}, 400
    base_url = base_url.strip().rstrip("/")
    if base_url:
        parsed = urllib.parse.urlsplit(base_url)
        try:
            port = parsed.port
        except ValueError:
            return {"ok": False, "error": "Invalid e2proxy URL"}, 400
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.query or parsed.fragment or parsed.path not in ("", "/") or port == 0):
            return {"ok": False, "error": "Enter a plain HTTP(S) e2proxy base URL"}, 400
    if section_id and not section_id.isdecimal():
        return {"ok": False, "error": "Plex library ID must be numeric"}, 400
    try:
        if not base_url:
            with closing(_db()) as db:
                if db.execute("SELECT 1 FROM movies LIMIT 1").fetchone() or db.execute(
                        "SELECT 1 FROM series_rules LIMIT 1").fetchone():
                    return {"ok": False, "error": "Remove selected media before clearing the e2proxy URL"}, 409
        with closing(_db()) as db, db:
            db.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
                           (("base_url", base_url), ("section_id", section_id)))
        if base_url:
            _sync_files()
        return {"ok": True}
    except (OSError, sqlite3.Error):
        log.error("IPTV Plex settings could not be saved")
        return {"ok": False, "error": "Could not save IPTV Plex settings"}, 500


@extensions.route("GET", "/api/iptv/plex/series")
def get_series(req):
    provider_id, series_id = req.arg("provider"), req.arg("id")
    if not _id(provider_id) or not _id(series_id):
        return {"ok": False, "error": "Invalid provider or series ID"}, 400
    provider = iptv.get_provider(provider_id)
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    with closing(_db()) as db:
        selected = db.execute(
            "SELECT 1 FROM series_rules WHERE provider=? AND series_id=?",
            (provider_id, series_id),
        ).fetchone()
    if not selected and not _series_catalog_name(provider_id, series_id):
        return {"ok": False, "error": "Series not found in imported catalogue"}, 404
    try:
        return _series_response(provider_id, series_id, _load_series(provider, series_id))
    except (OSError, ValueError, UnicodeError, sqlite3.Error) as error:
        log.warning("IPTV series details failed provider=%s error=%s",
                    provider_id, type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": "Series details could not be loaded"}, 502


@extensions.route("POST", "/api/iptv/plex/movie")
def select_movie(req):
    provider_id, item_id, selected = (
        req.data.get("provider_id"), req.data.get("id"), req.data.get("selected"))
    if not _id(provider_id) or not _id(item_id) or not isinstance(selected, bool):
        return {"ok": False, "error": "Invalid movie selection"}, 400
    if selected and not iptv.get_provider(provider_id):
        return {"ok": False, "error": "Provider not found"}, 404
    if selected and not _settings().get("base_url"):
        return {"ok": False, "error": "Save the e2proxy URL before selecting media"}, 409
    try:
        with closing(iptv_catalog._db()) as catalog:
            item = catalog.execute(
                """SELECT name,extension FROM items
                   WHERE provider=? AND kind='movies' AND item_id=?""",
                (provider_id, item_id),
            ).fetchone()
        if selected and not item:
            return {"ok": False, "error": "Movie not found in imported catalogue"}, 404
        if selected and not re.fullmatch(r"[A-Za-z0-9]{1,10}", item[1] or ""):
            return {"ok": False, "error": "Movie has no supported stream format"}, 409
        with closing(_db()) as db, db:
            if selected:
                db.execute("INSERT OR REPLACE INTO movies VALUES (?,?,?,?)",
                           (provider_id, item_id, item[0], item[1]))
            else:
                db.execute("DELETE FROM movies WHERE provider=? AND item_id=?",
                           (provider_id, item_id))
        if _settings().get("base_url"):
            _sync_files()
        return {"ok": True}
    except (OSError, sqlite3.Error):
        log.error("IPTV movie selection could not be saved")
        return {"ok": False, "error": "Could not save movie selection"}, 500


@extensions.route("POST", "/api/iptv/plex/series")
def select_series(req):
    provider_id, series_id = req.data.get("provider_id"), req.data.get("id")
    mode, selected = req.data.get("mode"), req.data.get("selected", True)
    if (not _id(provider_id) or not _id(series_id) or not isinstance(selected, bool) or
            (selected and mode not in ("all", "custom"))):
        return {"ok": False, "error": "Invalid series selection"}, 400
    provider = iptv.get_provider(provider_id)
    if selected and not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    if selected:
        with closing(_db()) as db:
            existing = db.execute(
                "SELECT 1 FROM series_rules WHERE provider=? AND series_id=?",
                (provider_id, series_id),
            ).fetchone()
        if not existing and not _series_catalog_name(provider_id, series_id):
            return {"ok": False, "error": "Series not found in imported catalogue"}, 404
    try:
        if not selected:
            with closing(_db()) as db, db:
                db.execute("DELETE FROM series_rules WHERE provider=? AND series_id=?",
                           (provider_id, series_id))
                db.execute("DELETE FROM episodes WHERE provider=? AND series_id=?",
                           (provider_id, series_id))
            if _settings().get("base_url"):
                _sync_files()
            return {"ok": True}
        details = _load_series(provider, series_id)
        available_seasons = {episode["season"] for episode in details["episodes"]}
        all_episodes = {episode["id"]: episode for episode in details["episodes"]}
        seasons = req.data.get("seasons", []) if mode == "custom" else []
        episode_ids = req.data.get("episodes", []) if mode == "custom" else []
        if (not isinstance(seasons, list) or len(seasons) > 1000 or
                any(isinstance(v, bool) or not isinstance(v, int) or v not in available_seasons
                    for v in seasons) or len(set(seasons)) != len(seasons) or
                not isinstance(episode_ids, list) or len(episode_ids) > MAX_EPISODES or
                any(not _id(v) or v not in all_episodes for v in episode_ids) or
                len(set(episode_ids)) != len(episode_ids)):
            return {"ok": False, "error": "Invalid season or episode selection"}, 400
        chosen = [episode for episode in details["episodes"]
                  if mode == "all" or episode["season"] in seasons or episode["id"] in episode_ids]
        with closing(_db()) as db, db:
            db.execute("INSERT OR REPLACE INTO series_rules VALUES (?,?,?,?,?,?)",
                       (provider_id, series_id, details["name"], mode,
                        _json_text(seasons), _json_text(episode_ids)))
            db.execute("DELETE FROM episodes WHERE provider=? AND series_id=?",
                       (provider_id, series_id))
            for episode in chosen:
                if episode["extension"]:
                    db.execute("INSERT OR REPLACE INTO episodes VALUES (?,?,?,?,?,?,?)",
                               (provider_id, series_id, episode["id"], episode["name"],
                                episode["season"], episode["episode"], episode["extension"]))
        _sync_files()
        return {"ok": True, "selected_episodes": sum(bool(item["extension"]) for item in chosen),
                "series": _series_response(provider_id, series_id, details)}
    except (OSError, ValueError, UnicodeError, sqlite3.Error) as error:
        log.warning("IPTV series selection failed provider=%s error=%s",
                    provider_id, type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": "Could not load or save series selection"}, 502


def _safe_name(value):
    clean = "".join(char if char.isalnum() or char in " ._()-" else "_"
                    for char in value).strip(" .")
    return (clean[:80].rstrip(" .") or "Untitled")


def _provider_tag(provider_id):
    return hashlib.sha256(provider_id.encode("utf-8")).hexdigest()[:8]


def _sync_files():
    with _file_sync_lock:
        count, settings = _write_export()
    _notify_plex(settings)
    return count


def _write_export():
    settings = _settings()
    base_url = settings.get("base_url", "").rstrip("/")
    if not base_url:
        raise ValueError("e2proxy URL is not configured")
    providers = _providers()
    with closing(_db()) as db:
        movies = db.execute(
            "SELECT provider,item_id,name,extension FROM movies ORDER BY name,provider,item_id"
        ).fetchall()
        episodes = db.execute(
            """SELECT provider,series_id,episode_id,name,season,episode,extension
               FROM episodes ORDER BY provider,series_id,season,episode,episode_id"""
        ).fetchall()
        shows = {(p, sid): name for p, sid, name in db.execute(
            "SELECT provider,series_id,name FROM series_rules")}
    output = os.path.join(iptv.DATA_DIR, "iptv_plex")
    if os.path.islink(output):
        raise OSError("IPTV Plex output directory must not be a symlink")
    os.makedirs(output, mode=0o755, exist_ok=True)
    desired = {}
    for provider_id, item_id, name, extension in movies:
        if provider_id not in providers or not re.fullmatch(r"[A-Za-z0-9]{1,10}", extension or ""):
            continue
        item_tag = hashlib.sha256(item_id.encode("utf-8")).hexdigest()[:8]
        filename = f"{_safe_name(name)} [{_provider_tag(provider_id)}-{item_tag}].strm"
        relpath = os.path.join("Movies", filename)
        url = f"{base_url}/iptv/vod/{provider_id}/movie/{item_id}"
        desired[relpath] = url + "\n"
    for provider_id, series_id, episode_id, name, season, number, extension in episodes:
        if provider_id not in providers or not re.fullmatch(r"[A-Za-z0-9]{1,10}", extension or ""):
            continue
        series_name = shows.get((provider_id, series_id), "Series")
        root = f"{_safe_name(series_name)} [{_provider_tag(provider_id)}]"
        item_tag = hashlib.sha256(episode_id.encode("utf-8")).hexdigest()[:8]
        filename = (f"{_safe_name(series_name)} - S{season:02d}E{number:02d} - "
                    f"{_safe_name(name)} [{_provider_tag(provider_id)}-{item_tag}].strm")
        relpath = os.path.join("TV", root, f"Season {season:02d}", filename)
        url = f"{base_url}/iptv/vod/{provider_id}/episode/{series_id}/{episode_id}"
        desired[relpath] = url + "\n"
    if len(desired) > MAX_EXPORT_FILES:
        raise ValueError("IPTV Plex export file limit exceeded")
    for relpath, content in desired.items():
        target = os.path.join(output, relpath)
        parent = output
        for component in relpath.split(os.sep)[:-1]:
            parent = os.path.join(parent, component)
            if os.path.islink(parent):
                raise OSError("IPTV Plex export path must not contain symlinks")
            os.makedirs(parent, mode=0o755, exist_ok=True)
        try:
            if not os.path.islink(target):
                with open(target, encoding="utf-8") as current:
                    if current.read() == content:
                        continue
        except FileNotFoundError:
            pass
        fd, temporary = tempfile.mkstemp(prefix=".iptv-vod-", dir=parent)
        try:
            os.fchmod(fd, 0o644)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(content)
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    for directory, subdirs, files in os.walk(output, followlinks=False):
        subdirs[:] = [name for name in subdirs
                      if not os.path.islink(os.path.join(directory, name))]
        for filename in files:
            path = os.path.join(directory, filename)
            if not filename.endswith(".strm") or os.path.islink(path):
                continue
            relpath = os.path.relpath(path, output)
            if relpath not in desired:
                os.unlink(path)
    return len(desired), settings


def _notify_plex(settings):
    section_id = settings.get("section_id", "")
    if not section_id:
        return
    try:
        from e2proxy.recordings import get_recordings_config
        from e2proxy.plex import _plex_refresh
        recording = get_recordings_config()
        if recording.get("plex_url") and recording.get("plex_token"):
            _plex_refresh({"plex_url": recording["plex_url"],
                           "plex_token": recording["plex_token"],
                           "plex_section": section_id})
    except (OSError, ValueError, sqlite3.Error) as error:
        log.warning("Targeted Plex library refresh failed: %s", type(error).__name__,
                    extra={"component": "iptv"})


def _stream_row(provider_id, kind, item_id, series_id=""):
    with closing(_db()) as db:
        if kind == "movie":
            row = db.execute(
                "SELECT extension FROM movies WHERE provider=? AND item_id=?",
                (provider_id, item_id),
            ).fetchone()
        elif series_id:
            row = db.execute(
                "SELECT extension FROM episodes WHERE provider=? AND series_id=? AND episode_id=?",
                (provider_id, series_id, item_id),
            ).fetchone()
        else:
            row = None
    return row[0] if row else None


def _send_stream_error(handler, method, message, status):
    body = message.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/plain; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Connection", "close")
    handler.end_headers()
    if method != "HEAD":
        handler.wfile.write(body)


def serve_stream(handler, method, path):
    parts = path.split("/")
    if len(parts) < 6 or parts[1] != "iptv" or parts[2] != "vod":
        _send_stream_error(handler, method, "Not found", 404)
        return
    provider_id = urllib.parse.unquote(parts[3])
    kind = parts[4]
    if kind == "movie" and len(parts) == 6:
        series_id, item_id = "", urllib.parse.unquote(parts[5])
    elif kind == "episode" and len(parts) == 7:
        series_id, item_id = urllib.parse.unquote(parts[5]), urllib.parse.unquote(parts[6])
    else:
        _send_stream_error(handler, method, "Not found", 404)
        return
    if not _id(provider_id) or not _id(item_id) or (series_id and not _id(series_id)):
        _send_stream_error(handler, method, "Not found", 404)
        return
    provider = iptv.get_provider(provider_id)
    extension = _stream_row(provider_id, kind, item_id, series_id)
    if not provider or not extension:
        _send_stream_error(handler, method, "Not found", 404)
        return
    if handler.headers.get("Range", "").count(","):
        _send_stream_error(handler, method, "Multiple byte ranges are not supported", 416)
        return
    if not _stream_slots.acquire(blocking=False):
        _send_stream_error(handler, method, "IPTV VOD stream limit reached", 503)
        return
    from e2proxy import iptv_stream

    stream_path = "/{}/{}/{}/{}.{}".format(
        "movie" if kind == "movie" else "series",
        urllib.parse.quote(provider["username"], safe=""),
        urllib.parse.quote(provider["password"], safe=""),
        urllib.parse.quote(item_id, safe=""),
        urllib.parse.quote(extension, safe=""),
    )
    try:
        response = iptv_stream.open_stream(
            provider["url"] + stream_path,
            handler.headers.get("User-Agent", "e2proxy"),
            method=method,
            range_header=handler.headers.get("Range"),
        )
    except iptv_stream.StreamOpenError as error:
        status = error.status if error.status and 400 <= error.status < 600 else 502
        log.warning("IPTV VOD stream failed provider=%s kind=%s status=%s",
                    provider_id, kind, status, extra={"component": "iptv"})
        _stream_slots.release()
        _send_stream_error(handler, method, "IPTV stream unavailable", status)
        return
    try:
        handler.send_response(response.status)
        handler.send_header("Content-Type", response.headers.get("Content-Type", "application/octet-stream"))
        for header in ("Content-Length", "Content-Range", "Accept-Ranges", "ETag", "Last-Modified"):
            value = response.headers.get(header)
            if value and "\r" not in value and "\n" not in value:
                handler.send_header(header, value)
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "close")
        handler.end_headers()
        if method != "HEAD":
            while chunk := response.read1(64 * 1024):
                handler.wfile.write(chunk)
    except (BrokenPipeError, ConnectionResetError):
        pass
    except OSError as error:
        log.warning("IPTV VOD client disconnected provider=%s error=%s",
                    provider_id, type(error).__name__, extra={"component": "iptv"})
    finally:
        response.close()
        _stream_slots.release()


@extensions.route("POST", "/api/iptv/plex/refresh")
def refresh_selected(req):
    if not _refresh_lock.acquire(blocking=False):
        return {"ok": False, "error": "Refresh already running"}, 409
    with closing(_db()) as db:
        rules = db.execute(
            "SELECT provider,series_id FROM series_rules ORDER BY provider,series_id"
        ).fetchall()
    with _refresh_status_lock:
        _refresh_status.update(running=True, done=0, total=len(rules), errors=0)

    def run():
        try:
            providers = _providers()
            for provider_id, series_id in rules:
                try:
                    provider = providers.get(provider_id)
                    if not provider:
                        raise ValueError("provider_missing")
                    details = _load_series(provider, series_id)
                    with closing(_db()) as db:
                        rule = db.execute(
                            """SELECT name,mode,seasons,episodes FROM series_rules
                               WHERE provider=? AND series_id=?""",
                            (provider_id, series_id),
                        ).fetchone()
                        if rule:
                            seasons, episode_ids = json.loads(rule[2]), json.loads(rule[3])
                            chosen = [item for item in details["episodes"]
                                      if rule[1] == "all" or item["season"] in seasons
                                      or item["id"] in episode_ids]
                            with db:
                                db.execute(
                                    "UPDATE series_rules SET name=? WHERE provider=? AND series_id=?",
                                    (details["name"], provider_id, series_id))
                                for item in chosen:
                                    if item["extension"]:
                                        db.execute(
                                            """INSERT OR REPLACE INTO episodes
                                               VALUES (?,?,?,?,?,?,?)""",
                                            (provider_id, series_id, item["id"], item["name"],
                                             item["season"], item["episode"], item["extension"]))
                except (OSError, ValueError, UnicodeError, sqlite3.Error) as error:
                    with _refresh_status_lock:
                        _refresh_status["errors"] += 1
                    log.warning("IPTV selected series refresh failed provider=%s error=%s",
                                provider_id, type(error).__name__, extra={"component": "iptv"})
                finally:
                    with _refresh_status_lock:
                        _refresh_status["done"] += 1
            try:
                _sync_files()
            except (OSError, ValueError, sqlite3.Error) as error:
                with _refresh_status_lock:
                    _refresh_status["errors"] += 1
                log.error("IPTV Plex file export failed: %s", type(error).__name__,
                          extra={"component": "iptv"})
        finally:
            with _refresh_status_lock:
                _refresh_status["running"] = False
                _refresh_status["last_run"] = int(time.time())
            _refresh_lock.release()

    threading.Thread(target=run, name="iptv-plex-refresh", daemon=True).start()
    return {"ok": True, "total": len(rules)}


def _daily_refresh():
    while True:
        time.sleep(24 * 60 * 60)
        result = refresh_selected(None)
        if isinstance(result, tuple) and result[1] == 409:
            log.info("IPTV daily refresh skipped; previous refresh still running",
                     extra={"component": "iptv"})


def _start():
    threading.Thread(target=_daily_refresh, name="iptv-plex-daily", daemon=True).start()


extensions.register(extensions.Extension(name="iptv_vod", start=_start))
