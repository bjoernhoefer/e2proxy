"""Usage statistics (who watches what, which interfaces are used)."""
import copy
import json
import os
import re
import threading
import time
from datetime import datetime
from datetime import timedelta
from datetime import timezone

from e2proxy.paths import DATA_DIR
from e2proxy.logs import log
from e2proxy.switching import _norm_ref
from e2proxy.receivers import describe_client, human_bytes
from e2proxy.epg import epg_cache, epg_cache_lock

# ── Nutzungsstatistik (Usage / Auswertung) ────────────────
# Erfasst, WIE der e2proxy tatsächlich benutzt wird: welches Gerät streamt,
# welcher Sender wird geschaut, welche Sendungen wiederholt sich angesehen
# werden (→ Aufnahme-Vorschläge) und welche Schnittstellen wie oft laufen.
#
# Bewusst nur AGGREGIERTE Zähler (kein Roh-Eventlog): die Datei bleibt klein
# und es entsteht keine minutengenaue Verlaufsakte. Die Sehdauer dient
# zusätzlich als Exposure-Maß für die Umschalt-Analyse (mehr Nutzung → mehr
# absolute Fehler; erst die Normalisierung macht Sender vergleichbar).

USAGE_STATS_FILE = f"{DATA_DIR}/usage_stats.json"

_USAGE_MIN_SESSION_SEC = 5      # kürzere Zugriffe = Probe/Zapping, nicht "geschaut"
_USAGE_MAX_PROGRAMS    = 400    # Obergrenze Sendungs-Aggregat (älteste fliegen raus)
_USAGE_MAX_TITLES      = 400    # Obergrenze je Aggregat Filme / Serien

_IPTV_KINDS = ("live", "movie", "series")

_usage_lock = threading.Lock()
_usage = None
_usage_dirty = [False]

def _usage_empty():
    return {
        "since": datetime.now().isoformat(timespec="seconds"),
        "channels": {}, "devices": {}, "interfaces": {},
        "endpoints": {}, "programs": {},
        "kinds": {}, "movies": {}, "series": {},
        "hours": {}, "weekday": {},
        "totals": {"sessions": 0, "seconds": 0, "bytes": 0},
    }

def _load_usage():
    global _usage
    if _usage is not None:
        return _usage
    try:
        if os.path.exists(USAGE_STATS_FILE):
            with open(USAGE_STATS_FILE, encoding="utf-8") as f:
                _usage = json.load(f)
            if not isinstance(_usage, dict):
                raise ValueError("kein JSON-Objekt")
            for k, v in _usage_empty().items():
                _usage.setdefault(k, v)
            # Ältere Versionen (auch nach einem Rollback) zählen nur SAT und nur in totals.
            kinds = _usage["kinds"]
            kinds["sat"] = {
                key: max(0, _usage["totals"].get(key, 0)
                         - sum(kinds.get(kind, {}).get(key, 0) for kind in _IPTV_KINDS))
                for key in ("sessions", "seconds", "bytes")}
        else:
            _usage = _usage_empty()
    except Exception as e:
        log.warning(f"Usage-Stats laden fehlgeschlagen: {e}")
        if not isinstance(e, OSError):
            try:  # beschädigte Datei aufheben statt überschreiben
                os.replace(USAGE_STATS_FILE, f"{USAGE_STATS_FILE}.corrupt-{int(time.time())}")
            except OSError:
                pass
        _usage = _usage_empty()
    return _usage

def _save_usage():
    try:
        os.makedirs(os.path.dirname(USAGE_STATS_FILE), exist_ok=True)
        tmp = USAGE_STATS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_usage, f, ensure_ascii=False, indent=1)
        os.replace(tmp, USAGE_STATS_FILE)
        _usage_dirty[0] = False
    except Exception as e:
        log.warning(f"Usage-Stats speichern fehlgeschlagen: {e}")


def _xmltv_to_ts(digits, offset=None):
    """XMLTV-Zeitstempel ('20260729201500' + optional '+0000') → Unix-Zeit.
    e2proxy schreibt UTC — ohne Offset-Auswertung läge der Titel-Lookup
    um die lokale Zeitzone daneben."""
    dt = datetime.strptime(digits, "%Y%m%d%H%M%S")
    if offset:
        sign = 1 if offset[0] == "+" else -1
        delta = timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5]))
        return (dt.replace(tzinfo=timezone.utc) - sign * delta).timestamp()
    return dt.timestamp()


def epg_title_at(service_ref, ts):
    """Titel der Sendung, die zum Zeitpunkt `ts` auf diesem Sender lief.

    Liest den XMLTV-Cache (dieselbe Quelle wie EPG/Plex). Liefert "" wenn kein
    EPG vorliegt — die Auswertung funktioniert dann ohne Sendungsbezug weiter.
    """
    try:
        with epg_cache_lock:
            xml = epg_cache.get("xml")
        if not xml:
            return ""
        cid = _norm_ref(service_ref).replace(":", "_")
        # Nur den relevanten Ausschnitt scannen — XMLTV kann sehr groß sein.
        needle = f'channel="{cid}"'
        pos = 0
        best = ""
        while True:
            i = xml.find(needle, pos)
            if i < 0:
                break
            s = xml.rfind("<programme", 0, i)
            e = xml.find("</programme>", i)
            if s < 0 or e < 0:
                break
            pos = e
            block = xml[s:e]
            m_start = re.search(r'start="(\d{14})\s*([+-]\d{4})?', block)
            m_stop  = re.search(r'stop="(\d{14})\s*([+-]\d{4})?', block)
            if not (m_start and m_stop):
                continue
            try:
                t0 = _xmltv_to_ts(m_start.group(1), m_start.group(2))
                t1 = _xmltv_to_ts(m_stop.group(1), m_stop.group(2))
            except Exception:
                continue
            if t0 <= ts < t1:
                m_t = re.search(r"<title[^>]*>(.*?)</title>", block, re.S)
                if m_t:
                    best = re.sub(r"<[^>]+>", "", m_t.group(1)).strip()
                    best = (best.replace("&amp;", "&").replace("&lt;", "<")
                                .replace("&gt;", ">").replace("&quot;", '"'))
                break
        return best[:120]
    except Exception as e:
        log.debug(f"EPG-Titel-Lookup fehlgeschlagen: {e}")
        return ""


def client_of(handler):
    """Client eines IPTV-Requests; bei weitergeleiteten Streams der Zuschauer am Partnerknoten."""
    from e2proxy import iptv_pool
    consumer = iptv_pool.consumer_from(handler)
    headers = getattr(handler, "headers", None) or {}
    return {"client_ip": consumer["client"], "user_agent": headers.get("User-Agent", ""),
            "device": f"e2proxy ({consumer['node']})" if consumer["node"] else ""}


def _live_favorite(ref):
    """(EPG-Referenz, Anzeigename) des Favoriten, zu dem eine IPTV-Quelle gehört."""
    try:
        from e2proxy.favorites import get_favorites, source_refs
        favorite = next((f for f in get_favorites() if ref in source_refs(f)), None)
        if favorite:
            return _norm_ref(favorite.get("ref", "")) or ref, favorite.get("name", "")
    except Exception as e:
        log.debug(f"Usage: Favorit nicht ermittelbar: {e}")
    return ref, ""


def _add(bucket, key, defaults, sessions, seconds, size, stamp=None):
    row = bucket.setdefault(key, {**defaults, "sessions": 0, "seconds": 0, "bytes": 0})
    row["sessions"] += sessions
    row["seconds"] += seconds
    row["bytes"] += size
    if stamp:
        row["last"] = stamp
    return row


def _drop_oldest(bucket, limit):
    if len(bucket) > limit:
        for key, _ in sorted(bucket.items(), key=lambda kv: kv[1].get("last") or "")[:50]:
            bucket.pop(key, None)


def _book_common(u, kind, dt, device, client_ip, user_agent, profile, source,
                 sessions, seconds, size):
    """Summen, Art, Gerät, Schnittstelle und Uhrzeit einbuchen (Lock liegt beim Aufrufer)."""
    stamp = dt.isoformat(timespec="seconds")
    u["totals"]["sessions"] += sessions
    u["totals"]["seconds"] += seconds
    u["totals"]["bytes"] += size
    _add(u["kinds"], kind, {}, sessions, seconds, size)
    label = device or describe_client(user_agent)
    d = _add(u["devices"], f"{label}@{client_ip or '?'}",
             {"label": label, "ip": client_ip or "", "ua": (user_agent or "")[:120],
              "last": None, "profiles": {}}, sessions, seconds, size, stamp)
    if profile and sessions:
        d["profiles"][profile] = d["profiles"].get(profile, 0) + 1
    _add(u["interfaces"], source, {}, sessions, seconds, size)
    u["hours"][str(dt.hour)] = u["hours"].get(str(dt.hour), 0) + seconds
    u["weekday"][str(dt.weekday())] = u["weekday"].get(str(dt.weekday()), 0) + seconds
    return stamp


def record_usage_session(service_ref, channel_name, user_agent="", client_ip="",
                         profile="", source="stream", started_ts=None,
                         duration_sec=0, bytes_sent=0, device=""):
    """Eine abgeschlossene Live-Sitzung (SAT oder IPTV) in die Nutzungsstatistik einbuchen."""
    try:
        duration_sec = int(duration_sec or 0)
        if duration_sec < _USAGE_MIN_SESSION_SEC:
            return
        bytes_sent = int(bytes_sent or 0)
        started_ts = started_ts or time.time()
        ref = _norm_ref(service_ref)
        kind, epg_ref = "sat", ref
        if ref.startswith("iptv:"):
            kind = "live"
            epg_ref, favorite_name = _live_favorite(ref)
            channel_name = favorite_name or channel_name
        dt = datetime.fromtimestamp(started_ts)
        title = epg_title_at(epg_ref, started_ts + duration_sec / 2)

        with _usage_lock:
            u = _load_usage()
            stamp = _book_common(u, kind, dt, device, client_ip, user_agent, profile, source,
                                 1, duration_sec, bytes_sent)
            c = _add(u["channels"], ref, {"name": channel_name or ref[:40], "last": None},
                     1, duration_sec, bytes_sent, stamp)
            if channel_name:
                c["name"] = channel_name

            if title:
                pk = f"{epg_ref}|{title}"
                p = u["programs"].setdefault(pk, {"ref": epg_ref, "channel": channel_name or ref[:40],
                                                  "title": title, "count": 0, "seconds": 0,
                                                  "last": None, "slots": {}})
                p["count"]   += 1
                p["seconds"] += duration_sec
                p["last"] = stamp
                slot = f"{dt.weekday()}-{dt.hour}"
                p["slots"][slot] = p["slots"].get(slot, 0) + 1
                _drop_oldest(u["programs"], _USAGE_MAX_PROGRAMS)
            _save_usage()
        log.debug(f"Usage: {channel_name} {duration_sec}s via {source}")
    except Exception as e:
        log.debug(f"Usage-Erfassung fehlgeschlagen: {e}")


# ── Filme/Serien (VOD) ────────────────────────────────────
# Player holen eine Datei in vielen Range-Requests. Alle Requests eines Clients auf
# denselben Titel bilden eine Sitzung; gezählt wird die Zeit, in der Daten fließen, plus
# kurze Lücken. Kurze Zugriffe (Bibliotheks-Scan, ffprobe) bleiben über Mindestdauer
# und Mindestmenge draußen.
_VOD_MIN_SESSION_SEC = 60
_VOD_MIN_BYTES = 8 * 1024 * 1024
_VOD_BRIDGE_SEC = 120        # längster Stillstand, der noch als Sehen zählt
_VOD_SESSION_GAP_SEC = 600   # längere Pause = neue Sitzung

_vod_lock = threading.Lock()
_vod_sessions = {}


def begin_vod(provider, kind, item_id, series_id="", user_agent="", client_ip="",
              source="VOD", device="", now=None):
    """Beginn einer VOD-Übertragung; das Ergebnis gehört an ``end_vod``."""
    now = time.time() if now is None else now
    key = (client_ip, device or user_agent, provider, kind, item_id)
    with _vod_lock:
        for old, session in list(_vod_sessions.items()):
            if not session["open"] and now - session["last"] > _VOD_SESSION_GAP_SEC:
                del _vod_sessions[old]
        session = _vod_sessions.get(key)
        if session is None:
            session = _vod_sessions[key] = {
                "provider": provider, "kind": kind, "item_id": item_id, "series_id": series_id,
                "user_agent": user_agent, "client_ip": client_ip, "source": source,
                "device": device, "open": 0, "last": now,
                "seconds": 0.0, "bytes": 0, "booked": False}
        if session["open"] or now - session["last"] <= _VOD_BRIDGE_SEC:
            _advance_vod(session, now)
        session["last"] = now
        session["open"] += 1
    return session


def _advance_vod(session, now):
    """Zeit seit der letzten Aktivität anrechnen; Stillstand (Pause) nur begrenzt."""
    session["seconds"] += min(max(0, now - session["last"]), _VOD_BRIDGE_SEC)
    session["last"] = now


def progress_vod(session, size, now=None):
    """Ausgelieferten Block verbuchen (nur im Speicher)."""
    now = time.time() if now is None else now
    with _vod_lock:
        _advance_vod(session, now)
        session["bytes"] += size


def end_vod(session, now=None):
    """Ende einer VOD-Übertragung; bucht, sobald die Sitzung lang genug ist."""
    now = time.time() if now is None else now
    with _vod_lock:
        _advance_vod(session, now)
        session["open"] -= 1
        if session["open"]:
            return
    _settle_vod(session, now)


def _settle_vod(session, now):
    """Noch nicht gebuchte Zeit einer Sitzung übernehmen, wenn sie als Sehen gilt."""
    try:
        with _vod_lock:
            total, size = int(session["seconds"]), session["bytes"]
            if session["booked"]:
                if not total and not size:
                    return
            elif total < _VOD_MIN_SESSION_SEC or size < _VOD_MIN_BYTES:
                return
            first, session["booked"] = not session["booked"], True
            session["seconds"] -= total
            session["bytes"] = 0
        _book_vod(session, int(first), total, size, now)
    except Exception as e:
        log.debug(f"Usage-Erfassung (VOD) fehlgeschlagen: {e}")


def _book_vod(session, sessions, seconds, size, now):
    from e2proxy import iptv_vod

    try:
        item = iptv_vod.describe_item(session["provider"], session["kind"], session["item_id"],
                                      session["series_id"])
    except Exception as e:  # der Titel dient nur der Anzeige, die Sehzeit zählt trotzdem
        log.debug(f"Usage: Titel nicht ermittelbar: {e}")
        item_id = session["item_id"] if session["kind"] == "movie" else (
            session["series_id"] or "episode-" + session["item_id"])
        item = {"id": item_id, "name": "", "episode": ""}
    kind = "movie" if session["kind"] == "movie" else "series"
    dt = datetime.fromtimestamp(now - seconds)
    with _usage_lock:
        u = _load_usage()
        stamp = _book_common(u, kind, dt, session["device"], session["client_ip"],
                             session["user_agent"], "", session["source"],
                             sessions, seconds, size)
        bucket = u["movies" if kind == "movie" else "series"]
        row = _add(bucket, f"{session['provider']}:{item['id']}", {"name": "", "last": None},
                   sessions, seconds, size, stamp)
        row["name"] = item["name"] or row["name"]
        if item["episode"]:
            row["last_episode"] = item["episode"]
        _drop_oldest(bucket, _USAGE_MAX_TITLES)
        _usage_dirty[0] = True  # viele kleine Requests: Schreiben übernimmt der Flush-Loop


def note_endpoint(category):
    """Schnittstellen-Nutzung zählen (billig, im Speicher; Flush periodisch)."""
    if not category:
        return
    try:
        with _usage_lock:
            u = _load_usage()
            u["endpoints"][category] = u["endpoints"].get(category, 0) + 1
            _usage_dirty[0] = True
    except Exception:
        pass


def flush_usage_stats():
    """Laufende VOD-Sitzungen übernehmen und Gepuffertes schreiben (periodisch/beim Beenden)."""
    now = time.time()
    with _vod_lock:
        running = [session for session in _vod_sessions.values() if session["open"]]
    for session in running:
        _settle_vod(session, now)
    with _usage_lock:
        if _usage_dirty[0] and _usage is not None:
            _save_usage()


def usage_flush_loop(interval=60):
    """Schreibt die im Speicher gezählten Endpoint-Aufrufe periodisch weg.
    Einzelne Requests sollen keine Datei-I/O auslösen."""
    while True:
        time.sleep(interval)
        try:
            flush_usage_stats()
        except Exception as e:
            log.debug(f"Usage-Flush fehlgeschlagen: {e}")


def classify_endpoint(path, source="proxy"):
    """Ordnet einen Request-Pfad einer Schnittstellen-Kategorie zu."""
    p = (path or "").split("?")[0].lower().rstrip("/")
    if source == "openwebif":
        if "/picon" in p or p.endswith((".png", ".jpg", ".jpeg", ".gif", ".ico")):
            return None                      # Bild-Rauschen nicht zählen
        if "epg" in p:
            return "OpenWebif: EPG"
        if "getservices" in p or "bouquet" in p or "getallservices" in p:
            return "OpenWebif: Senderliste"
        if "movielist" in p:
            return "OpenWebif: Aufnahmen"
        if p.startswith("/1:") or p.startswith("/live"):
            return "OpenWebif: Streaming"
        return "OpenWebif: sonstige"
    if p.startswith("/stream"):
        return "Streaming (/stream)"
    if p in ("/discover.json", "/lineup.json", "/lineup_status.json",
             "/lineup_post", "/device.xml", "/capability", "/auto"):
        return "Plex/HDHomeRun"
    if p.startswith("/playlist") or p.endswith(".m3u"):
        return "M3U-Playlist"
    if p.startswith("/epg.xml") or p.startswith("/xmltv"):
        return "EPG (XMLTV)"
    if p == "/api/health":
        return None                          # Healthcheck alle 30 s: keine Nutzung
    if p.startswith("/api/"):
        return "REST-API"
    if p.startswith("/picon") or p.startswith("/logos") or p.startswith("/logo") \
            or p.endswith((".png", ".jpg", ".ico", ".css", ".js")):
        return None
    if p in ("", "/settings", "/favorites", "/epg", "/help", "/usage"):
        return "Web-UI"
    return None


def get_usage_snapshot():
    with _usage_lock:
        return copy.deepcopy(_load_usage())


def reset_usage_stats():
    global _usage
    with _vod_lock:
        for session in _vod_sessions.values():
            session.update(booked=False, seconds=0.0, bytes=0, last=time.time())
    with _usage_lock:
        _usage = _usage_empty()
        _save_usage()


def _fmt_duration(sec):
    sec = int(sec or 0)
    h, m = divmod(sec // 60, 60)
    if h >= 24:
        return f"{h // 24}d {h % 24}h"
    return f"{h}h {m:02d}m" if h else f"{m} Min"


_WEEKDAYS_DE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def _ranked(rows, total, top):
    rows = sorted(rows, key=lambda row: row.get("seconds", 0), reverse=True)[:top]
    for row in rows:
        row["share"] = round(100.0 * row.get("seconds", 0) / max(1, total), 1)
        row["duration_human"] = _fmt_duration(row.get("seconds", 0))
    return rows


def _gateway_redirects():
    """True, wenn das Xtream-Gateway Clients direkt zum Anbieter schickt (nicht messbar)."""
    try:
        from e2proxy import xtream_config
        settings = xtream_config.get_settings()
        return bool(settings.get("enabled")) and settings.get("delivery") != "proxy"
    except Exception:
        return False


def _iptv_channels(u):
    """IPTV-Sender, nach Anzeigename zusammengefasst (Quellen eines Favoriten teilen ihn)."""
    merged = {}
    for ref, row in u.get("channels", {}).items():
        if not ref.startswith("iptv:"):
            continue
        name = row.get("name") or ref
        target = merged.setdefault(name, {"ref": ref, "name": name, "sessions": 0, "seconds": 0,
                                          "bytes": 0, "last": None})
        for field in ("sessions", "seconds", "bytes"):
            target[field] += row.get(field, 0)
        target["last"] = max(target["last"] or "", row.get("last") or "") or None
    return list(merged.values())


def _iptv_report(u, top):
    kinds = u.get("kinds", {})
    rows = {k: kinds.get(k) or {"sessions": 0, "seconds": 0, "bytes": 0} for k in _IPTV_KINDS}
    total = {f: sum(row[f] for row in rows.values()) for f in ("sessions", "seconds", "bytes")}
    return {
        **total, "duration_human": _fmt_duration(total["seconds"]),
        "bytes_human": human_bytes(total["bytes"]),
        "gateway_redirect": _gateway_redirects(),
        "distribution": [
            {"kind": k, **row, "duration_human": _fmt_duration(row["seconds"]),
             "share": round(100.0 * row["seconds"] / max(1, total["seconds"]), 1)}
            for k, row in rows.items()],
        "channels": _ranked(_iptv_channels(u), rows["live"]["seconds"], top),
        "movies": _ranked(list(u.get("movies", {}).values()), rows["movie"]["seconds"], top),
        "series": _ranked(list(u.get("series", {}).values()), rows["series"]["seconds"], top),
    }


def build_usage_report(top=10):
    """Wertet die Rohzähler zu den vier Kernfragen aus."""
    u = get_usage_snapshot()
    tot = u.get("totals", {})

    sat = u.get("kinds", {}).get("sat") or {"sessions": 0, "seconds": 0}
    channels = _ranked(({"ref": r, **v} for r, v in u.get("channels", {}).items()
                        if not r.startswith("iptv:")), sat["seconds"], top)
    devices = sorted(
        ({"key": k, **v} for k, v in u.get("devices", {}).items()),
        key=lambda d: d.get("seconds", 0), reverse=True)
    interfaces = sorted(
        ({"name": k, **v} for k, v in u.get("interfaces", {}).items()),
        key=lambda i: i.get("seconds", 0), reverse=True)
    endpoints = sorted(
        ({"name": k, "count": v} for k, v in u.get("endpoints", {}).items()),
        key=lambda e: e["count"], reverse=True)

    total_sec = max(1, tot.get("seconds", 0))
    for d in devices:
        d["share"]        = round(100.0 * d.get("seconds", 0) / total_sec, 1)
        d["duration_human"] = _fmt_duration(d.get("seconds", 0))
        d["top_profile"]  = max(d.get("profiles", {}).items(),
                                key=lambda kv: kv[1])[0] if d.get("profiles") else ""
    for i in interfaces:
        i["duration_human"] = _fmt_duration(i.get("seconds", 0))

    # Aufnahme-Vorschläge: mehrfach geschaute Sendungen, gewichtet nach
    # Häufigkeit UND Sehdauer; zusätzlich der typische Sendeplatz.
    suggestions = []
    for p in u.get("programs", {}).values():
        if p.get("count", 0) < 2:
            continue
        slots = p.get("slots", {})
        slot_txt = ""
        if slots:
            best_slot, hits = max(slots.items(), key=lambda kv: kv[1])
            try:
                wd, hr = best_slot.split("-")
                slot_txt = f"{_WEEKDAYS_DE[int(wd)]} ~{int(hr):02d}:00"
                if hits >= 2:
                    slot_txt += f" ({hits}×)"
            except Exception:
                slot_txt = ""
        suggestions.append({
            "title": p.get("title", ""), "channel": p.get("channel", ""),
            "ref": p.get("ref", ""), "count": p.get("count", 0),
            "seconds": p.get("seconds", 0),
            "duration_human": _fmt_duration(p.get("seconds", 0)),
            "slot": slot_txt, "last": p.get("last"),
            "score": round(p.get("count", 0) * (p.get("seconds", 0) / 3600.0), 2),
        })
    suggestions.sort(key=lambda s: s["score"], reverse=True)

    return {
        "since": u.get("since"),
        "totals": {
            "sessions": tot.get("sessions", 0),
            "seconds":  tot.get("seconds", 0),
            "bytes":    tot.get("bytes", 0),
            "duration_human": _fmt_duration(tot.get("seconds", 0)),
            "bytes_human":    human_bytes(tot.get("bytes", 0)),
        },
        "sat": {"sessions": sat["sessions"], "seconds": sat["seconds"],
                "duration_human": _fmt_duration(sat["seconds"])},
        "iptv":        _iptv_report(u, top),
        "channels":    channels,
        "devices":     devices[:top],
        "interfaces":  interfaces,
        "endpoints":   endpoints[:top],
        "suggestions": suggestions[:top],
        "hours":       u.get("hours", {}),
        "weekday":     u.get("weekday", {}),
    }


