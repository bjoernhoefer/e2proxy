"""EPG: multi-source fetch, merged XMLTV, disk cache and daily scheduler."""
import gzip
import html
import io
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime

from e2proxy.paths import DATA_DIR
from e2proxy.logs import log
from e2proxy.config import get_config, get_receivers, is_receiver_usable
from e2proxy.favorites import load_favorites, normalize_ref, source_refs
from e2proxy.channels import BOUQUETS, channel_cache, channel_cache_lock
from e2proxy.logos import get_channel_logo_urls, get_logo_for_xmltv, logo_cache_filename
from e2proxy.receivers import is_receiver_unhealthy
from e2proxy.metadata import (
    _load_tmdb_cache,
    _save_tmdb_cache,
    _tmdb_cache_fresh,
    _tmdb_cache_lock,
    tmdb_get_poster,
)
from e2proxy.plex import _plex_dvr_refresh_guide
from e2proxy import receivers as receivers_mod

# ── EPG Cache ─────────────────────────────────────────────
EPG_CACHE_FILE = f"{DATA_DIR}/epg_cache.xml"
# DVB Genre-IDs für Kodi (ETSI EN 300 468)
DVB_GENRE_MAP = {
    "series":       "0x30",   # Show/Game Show
    "movie":        "0x10",   # Film/Drama
    "news":         "0x20",   # Nachrichten
    "sports":       "0x40",   # Sport
    "kids":         "0x50",   # Kinder
    "talk":         "0x30",   # Show
    "reality":      "0x30",   # Show
    "documentary":  "0x90",   # Bildung/Wissenschaft
    "music":        "0x60",   # Musik
}

EPG_RUNS_FILE  = f"{DATA_DIR}/epg_runs.json"
# Same title on the same channel starting within this window counts as one programme.
DUPLICATE_PROGRAMME_SECONDS = 300

epg_cache = {"xml": None, "last_update": 0}
epg_cache_lock = threading.Lock()
# Last known SAT events (own receivers or, without them, a peer). Served to peers via
# /api/node/epg and persisted so a restart (every deploy) keeps them.
SAT_EVENTS_FILE = f"{DATA_DIR}/epg_sat_events.json"
MAX_SAT_EVENTS_BYTES = 16 * 1024 * 1024
_SAT_EVENT_KEYS = ("begin_timestamp", "duration_sec", "title", "shortdesc", "longdesc")
_sat_events = {}
_sat_events_lock = threading.Lock()
_sat_stale_refs = None
_selection_update_lock = threading.Lock()
_selection_update_running = False
_selection_update_pending = False


def sat_events_stale(ref):
    global _sat_stale_refs
    with _sat_events_lock:
        if _sat_stale_refs is None:
            try:
                with open(SAT_EVENTS_FILE + ".stale", encoding="utf-8") as file:
                    data = json.load(file)
                _sat_stale_refs = set(data) if isinstance(data, list) else set()
            except (OSError, ValueError, TypeError):
                _sat_stale_refs = set()
        return ref in _sat_stale_refs


def _set_sat_stale(refs, stale):
    global _sat_stale_refs
    sat_events_stale("")
    with _sat_events_lock:
        _sat_stale_refs.difference_update(refs)
        _sat_stale_refs.update(stale)
        try:
            os.makedirs(os.path.dirname(SAT_EVENTS_FILE), exist_ok=True)
            path = SAT_EVENTS_FILE + ".stale"
            temp = path + ".tmp"
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(sorted(_sat_stale_refs), file)
            os.replace(temp, path)
        except OSError as exc:
            log.warning("SAT EPG freshness could not be saved: %s", exc)


def _load_sat_events():
    try:
        if os.path.getsize(SAT_EVENTS_FILE) > MAX_SAT_EVENTS_BYTES:
            log.warning("SAT EPG cache too large, ignored")
            return {}
        with open(SAT_EVENTS_FILE, encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning(f"SAT EPG cache unreadable, ignored: {exc}")
        return {}
    if not isinstance(data, dict):
        return {}
    return {ref: [ev for ev in evs if isinstance(ev, dict)]
            for ref, evs in data.items() if isinstance(ref, str) and isinstance(evs, list)}


def store_sat_events(events):
    """Remember ``events`` ({ref: [event]}) in memory and on disk (atomic, 0600)."""
    global _sat_events
    compact = {ref: [{key: ev.get(key, "") for key in _SAT_EVENT_KEYS} for ev in evs]
               for ref, evs in events.items() if evs}
    with _sat_events_lock:
        _sat_events = compact
    tmp = SAT_EVENTS_FILE + ".tmp"
    try:
        os.makedirs(os.path.dirname(SAT_EVENTS_FILE), exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(compact, file, separators=(",", ":"))
        os.replace(tmp, SAT_EVENTS_FILE)
    except OSError as exc:
        log.warning(f"SAT EPG cache could not be saved: {exc}")
        try:
            os.unlink(tmp)
        except OSError:
            pass


def sat_events_for(refs, include_expired=False):
    """Last known, unfinished SAT events for ``refs`` (receiver event format)."""
    global _sat_events
    with _sat_events_lock:
        if not _sat_events:
            _sat_events = _load_sat_events()
        events = _sat_events
    now = time.time()

    def unfinished(ev):
        try:
            return int(ev["begin_timestamp"]) + int(ev["duration_sec"]) > now
        except (KeyError, TypeError, ValueError):
            return False

    result = {}
    for ref in refs:
        upcoming = [ev for ev in events.get(ref, ()) if include_expired or unfinished(ev)]
        if upcoming:
            result[ref] = [{key: ev.get(key, "") for key in _SAT_EVENT_KEYS} for ev in upcoming]
    return result


def save_epg_to_disk(xml_str):
    """Speichert EPG XML auf Disk für Persistenz über Neustarts."""
    try:
        os.makedirs(os.path.dirname(EPG_CACHE_FILE), exist_ok=True)
        with open(EPG_CACHE_FILE, "w", encoding="utf-8") as f:
            f.write(xml_str)
        log.debug(f"EPG auf Disk gespeichert: {len(xml_str)//1024} KB")
    except Exception as e:
        log.warning(f"EPG Disk-Speicherung fehlgeschlagen: {e}")

def load_epg_from_disk():
    """Lädt EPG XML vom Disk-Cache falls vorhanden."""
    try:
        if os.path.exists(EPG_CACHE_FILE):
            age = time.time() - os.path.getmtime(EPG_CACHE_FILE)
            if age < 86400:  # max 24h alt
                with open(EPG_CACHE_FILE, "r", encoding="utf-8") as f:
                    xml = f.read()
                if xml:
                    log.info(f"EPG loaded from disk: {len(xml)//1024} KB (age: {int(age/3600)}h)")
                    return xml, os.path.getmtime(EPG_CACHE_FILE)
    except Exception as e:
        log.warning(f"EPG Disk-Laden fehlgeschlagen: {e}")
    return None, 0


def _xmltv_logo(name):
    """XML-attribute-safe logo URL for the XMLTV guide."""
    return html.escape(get_logo_for_xmltv(name), quote=True)


_EPG_CHANNEL_RE = re.compile(
    r'  <channel id="([^"]*)">\n'
    r'    <display-name>(.*?)</display-name>\n'
    r'(?:    <icon src="([^"]*)"/>\n)?'
    r'  </channel>')
_EPG_LOCAL_ICON_RE = re.compile(r'<icon src="https?://[^"/]+/(?:custom_)?logos/([^"?/]+)(?:\?[^"]*)?"/>')


def apply_custom_logos_to_epg_cache():
    """Aktualisiert die <icon>-Einträge im bereits gecachten EPG-XML anhand der
    aktuellen Logo-Auflösung (get_logo_for_xmltv: öffentliche URLs für Plex).

    Das EPG-XML wird nur bei einem vollständigen EPG-Run neu gebaut und danach
    24 h gecached. Ohne diese Funktion würden neu hinterlegte Custom-Logos erst
    beim nächsten Run im Plex-Guide erscheinen. Der Patch ist günstig (Regex auf
    den Kanalköpfen) und lässt die Event-Daten unangetastet."""
    with epg_cache_lock:
        xml = epg_cache["xml"]
    if not xml:
        return False

    def _unescape(s):
        return s.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")

    by_file = {}
    old_icons = {}
    selected_logos = {
        normalize_ref(f.get("ref", "")).rstrip("/").replace(":", "_"): f["logo_name"]
        for f in load_favorites() if f.get("logo_name")
    }

    def _repl(m):
        cid, name_esc = m.group(1), m.group(2)
        name = selected_logos.get(cid) or _unescape(name_esc)
        logo = _xmltv_logo(name)
        by_file.setdefault(logo_cache_filename(name), logo)
        if m.group(3) and logo:
            old_icons[m.group(3)] = logo
        block = f'  <channel id="{cid}">\n    <display-name>{name_esc}</display-name>\n'
        if logo:
            block += f'    <icon src="{logo}"/>\n'
        block += '  </channel>'
        return block

    def _repl_local(m):
        logo = by_file.get(m.group(1))
        return f'<icon src="{logo}"/>' if logo else m.group(0)

    new_xml, n = _EPG_CHANNEL_RE.subn(_repl, xml)
    # Programme icons that fell back to an old local channel-logo URL
    new_xml = _EPG_LOCAL_ICON_RE.sub(_repl_local, new_xml)
    new_xml = re.sub(r'<icon src="([^"]*)"/>',
                     lambda m: f'<icon src="{old_icons.get(m.group(1), m.group(1))}"/>', new_xml)
    if new_xml != xml:
        with epg_cache_lock:
            epg_cache["xml"] = new_xml
        save_epg_to_disk(new_xml)
        log.info(f"EPG-Logos im Cache aktualisiert ({n} Kanäle gepatcht)")
    return True


def fetch_epg_from_receiver(favorites_only=False):
    """Holt EPG von allen Bouquets vom Receiver und konvertiert nach XMLTV."""
    receivers = get_receivers()
    if not receivers:
        return None
    r = receivers[0]

    # Welche Service-Refs brauchen wir?
    favs = load_favorites()
    fav_refs = {normalize_ref(f["ref"]) for f in favs}
    
    # Alle Channels aus Cache für vollständiges EPG
    with channel_cache_lock:
        all_channels = channel_cache.get("channels", [])
    all_refs = {ch["ref"] for ch in all_channels}
    
    if favorites_only:
        target_refs = fav_refs
    else:
        target_refs = all_refs

    if not target_refs:
        return None

    # EPG von allen Bouquets holen
    all_events = []
    seen_ids = set()

    for bouquet in BOUQUETS:
        try:
            bref = f'1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "{bouquet}" ORDER BY bouquet'
            encoded = urllib.parse.quote(bref)
            url = f"http://{r['ip']}:{r['port']}/api/epgmulti?bRef={encoded}"
            with urllib.request.urlopen(url, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            for ev in data.get("events", []):
                ref = ev["sref"].rstrip("/")
                if ev["id"] not in seen_ids and ref in target_refs:
                    seen_ids.add(ev["id"])
                    all_events.append(ev)
        except Exception as e:
            log.warning(f"EPG Bouquet {bouquet} Fehler: {e}")

    log.info(f"EPG: {len(all_events)} events loaded")

    # Nach XMLTV konvertieren
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<tv generator-info-name="e2proxy" generator-info-url="http://github.com">')

    # Alle bekannten Kanäle als <channel> eintragen — auch ohne EPG-Events.
    # Plex matched über channel id (= service ref mit Unterstrichen).
    # display-name muss exakt mit GuideName aus lineup.json übereinstimmen.
    # Sender ohne Events: Dummy-Eintrag damit sie im Plex-Guide erscheinen.
    channel_ref_to_name = {ch["ref"].rstrip("/"): ch["name"] for ch in all_channels}
    for ref_raw, ch_name in channel_ref_to_name.items():
        safe_id = ref_raw.replace(":", "_")
        safe_name = ch_name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        lines.append(f'  <channel id="{safe_id}">')
        lines.append(f'    <display-name>{safe_name}</display-name>')
        logo_url = _xmltv_logo(ch_name)
        if logo_url:
            lines.append(f'    <icon src="{logo_url}"/>')
        lines.append('  </channel>')

    # Events nach channel-ref gruppieren um Sender ohne Events zu erkennen
    seen_channels = {}
    for ev in all_events:
        sref = ev["sref"].rstrip("/")
        seen_channels.setdefault(sref, []).append(ev)

    # Sender ohne EPG-Events bekommen keinen Dummy-Eintrag.
    # Plex zeigt sie trotzdem im Guide — einfach ohne Programminformation.

    # Programmes
    for ev in all_events:
        try:
            sref = ev["sref"].rstrip("/")
            safe_id = sref.replace(":", "_")
            start_ts = int(ev["begin_timestamp"])
            stop_ts = start_ts + int(ev["duration_sec"])

            def ts_to_xmltv(ts):
                from datetime import timezone
                dt = datetime.fromtimestamp(ts, tz=timezone.utc)
                return dt.strftime("%Y%m%d%H%M%S +0000")

            start = ts_to_xmltv(start_ts)
            stop = ts_to_xmltv(stop_ts)

            title = ev.get("title", "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            shortdesc = ev.get("shortdesc", "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            longdesc = ev.get("longdesc", "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

            lines.append(f'  <programme start="{start}" stop="{stop}" channel="{safe_id}">')
            lines.append(f'    <title lang="de">{title}</title>')
            if shortdesc:
                lines.append(f'    <sub-title lang="de">{shortdesc}</sub-title>')
            if longdesc:
                lines.append(f'    <desc lang="de">{longdesc}</desc>')
            lines.append('  </programme>')
        except Exception as e:
            log.debug(f"EPG Event Fehler: {e}")

    lines.append('</tv>')
    return "\n".join(lines)



# ── EPG Multi-Source System ───────────────────────────────
# Holt EPG aus mehreren Quellen und führt sie zusammen:
#  1. Beide Receiver (EIT/OTA via api/epgmulti)
#  2. Zap-Reload für Sender ohne EPG (auf Sender schalten, waitingn, neu lesen)
#  3. Rytec XMLTV Online-Quelle als Fallback
# Aktuellste/vollständigste Daten gewinnen beim Merge.


# Online-EPG Fallback URL — muss manuell konfiguriert werden.
# Optionen: tvprofil.net (per-Sender), globetvapp/epg (GitHub)
# Leer lassen um Online-Fallback zu deaktivieren.
RYTEC_URL = ""  # deenabled bis verifizierte URL bekannt ist

# Mapping: Favoriten-Sendername → Rytec Channel-ID
# Wird für Online-Fallback verwendet wenn Receiver kein EPG liefert.
RYTEC_CHANNEL_MAP = {
    "Das Erste HD": "ARD.de",
    "ZDF HD": "ZDF.de",
    "RTL HD": "RTL.de",
    "SAT.1 HD": "Sat1.de",
    "ProSieben HD": "Pro7.de",
    "VOX HD": "VOX.de",
    "kabel eins HD": "Kabel1.de",
    "RTLZWEI HD": "RTL2.de",
    "NITRO": "RTLNitro.de",
    "RTLup HD": "RTLplus.de",
    "VOXup HD": "VOXup.de",
    "Pro7 MAXX HD": "Pro7Maxx.de",
    "SUPER RTL HD": "SuperRTL.de",
    "ServusTV HD Oesterreich": "ServusTV.at",
    "WELT HD": "WELT.de",
    "DMAX HD": "DMAX.de",
    "ATV HD": "ATV.at",
    "ATV II HD": "ATV2.at",
    "TELE 5 HD": "Tele5.de",
}

# EPG-Run State für UI-Progress
epg_run_state = {
    "running": False,
    "phase": "",
    "progress": 0,        # 0-100
    "total": 0,
    "done": 0,
    "log": [],            # Liste von Strings
    "last_run": None,     # ISO timestamp
    "last_duration": 0,   # Sekunden
    "last_result": "",    # Zusammenfassung
    "tmdb_total": 0,      # Gesamt TMDB-Lookups
    "tmdb_done": 0,       # Abgeschlossene Lookups
    "tmdb_items": [],     # Letzte 20 Items für Live-Anzeige
    "tmdb_all": [],       # Alle Items für Abschluss-Zusammenfassung
}
epg_run_lock = threading.Lock()

# EPG Scheduler Konfiguration (Default: 3:00 Uhr)
def get_epg_schedule_hour():
    cfg = get_config()
    return int(cfg.get("epg_schedule_hour", 3))

def _epg_log(msg):
    """Fügt eine Log-Zeile zum EPG-Run State hinzu."""
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"{ts} {msg}"
    with epg_run_lock:
        epg_run_state["log"].append(line)
        if len(epg_run_state["log"]) > 200:
            epg_run_state["log"] = epg_run_state["log"][-200:]
    log.info(f"EPG run: {msg}")


def fetch_epg_events_from_receiver(receiver, target_refs):
    """Holt EPG-Events von EINEM bestimmten Receiver.
    Gibt dict zurück: {ref: [events]}
    """
    events_by_ref = {}
    seen_ids = set()
    for bouquet in BOUQUETS:
        try:
            bref = f'1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "{bouquet}" ORDER BY bouquet'
            encoded = urllib.parse.quote(bref)
            url = f"http://{receiver['ip']}:{receiver['port']}/api/epgmulti?bRef={encoded}"
            with urllib.request.urlopen(url, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            for ev in data.get("events", []):
                ref = ev["sref"].rstrip("/")
                uid = (ref, ev.get("begin_timestamp"))
                if uid not in seen_ids and ref in target_refs:
                    seen_ids.add(uid)
                    events_by_ref.setdefault(ref, []).append(ev)
        except Exception as e:
            _epg_log(f"Receiver {receiver['name']} Bouquet {bouquet}: Fehler {e}")
    return events_by_ref


def zap_and_fetch_epg(receiver, service_ref, wait_sec=30):
    """Schaltet Receiver auf Sender, waitingt, holt dann EPG für diesen Sender.
    Nur wenn Receiver frei ist (kein aktiver Stream).
    """
    rid = receiver["id"]
    # Nur zappen wenn Receiver frei
    if receivers_mod._receiver_state.get(rid) is not None:
        _epg_log(f"Receiver {receiver['name']} belegt — überspringe Zap")
        return []
    try:
        # Zap via OpenWebif
        zap_ref = urllib.parse.quote(service_ref)
        zap_url = f"http://{receiver['ip']}:{receiver['port']}/api/zap?sRef={zap_ref}"
        with urllib.request.urlopen(zap_url, timeout=10) as resp:
            resp.read()
        _epg_log(f"Zap to {service_ref[:30]}… — waiting {wait_sec}s")
        time.sleep(wait_sec)
        # EPG für diesen Sender holen
        ref_enc = urllib.parse.quote(service_ref)
        epg_url = f"http://{receiver['ip']}:{receiver['port']}/api/epgservice?sRef={ref_enc}"
        with urllib.request.urlopen(epg_url, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return data.get("events", [])
    except Exception as e:
        _epg_log(f"Zap-Fetch Fehler für {service_ref[:30]}: {e}")
        return []


def fetch_rytec_epg():
    """Lädt Online-XMLTV EPG herunter. Gibt dict zurück: {channel_id: [programme_dicts]}
    Deenabled wenn RYTEC_URL leer ist.
    """
    if not RYTEC_URL:
        _epg_log("Online-Fallback deenabled (RYTEC_URL nicht konfiguriert)")
        return {}
    try:
        req = urllib.request.Request(RYTEC_URL, headers={"User-Agent": "e2proxy/1.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
        xml_data = gzip.decompress(raw).decode("utf-8", errors="replace")
        # Simples Parsing der <programme> Einträge
        import xml.etree.ElementTree as ET
        root = ET.fromstring(xml_data)
        progs = {}
        for prog in root.findall("programme"):
            chan = prog.get("channel")
            progs.setdefault(chan, []).append(prog)
        _epg_log(f"Rytec geladen: {len(progs)} Sender")
        return progs
    except Exception as e:
        _epg_log(f"Rytec Fehler: {e}")
        return {}


def run_epg_update(triggered_by="manual"):
    """Haupt-EPG run: Multi-Source Merge mit Zap-Reload und Rytec-Fallback.
    Läuft als Hintergrund-Thread. Aktualisiert epg_run_state für UI.
    """
    with epg_run_lock:
        if epg_run_state["running"]:
            return False
        epg_run_state["running"] = True
        epg_run_state["progress"] = 0
        epg_run_state["done"] = 0
        epg_run_state["log"] = []
        epg_run_state["phase"] = "Initialisierung"

    start_time = time.time()
    _epg_log(f"EPG-Run started (Trigger: {triggered_by})")

    try:
        favs = load_favorites()
        fav_refs = {normalize_ref(f["ref"]) for f in favs
                    if (f.get("epg_selection") or {}).get("mode", "auto") == "auto"}
        with channel_cache_lock:
            all_channels = list(channel_cache.get("channels", []))
        from e2proxy.iptv_catalog import get_live_channels
        known_refs = {channel["ref"] for channel in all_channels}
        all_channels.extend(channel for channel in get_live_channels()
                            if channel["ref"] not in known_refs)
        ref_to_name = {ch["ref"].rstrip("/"): ch["name"] for ch in all_channels}
        target_refs = {r.rstrip("/") for r in fav_refs}
        # SAT channels whose EPG is borrowed by other favorites (IPTV mirrors).
        target_refs.update(normalize_ref(f["epg_ref"]).rstrip("/") for f in favs
                           if isinstance(f.get("epg_ref"), str) and f["epg_ref"]
                           and (f.get("epg_selection") or {}).get("mode", "auto") == "auto"
                           and not f["epg_ref"].startswith("iptv:"))
        auto_target_refs = set(target_refs)
        target_refs.update(normalize_ref(s["ref"]).rstrip("/") for f in favs
                           if (s := f.get("epg_selection") or {}).get("mode") == "sat"
                           and isinstance(s.get("ref"), str) and s["ref"])

        from e2proxy import online_epg
        if triggered_by != "startup":
            for feed_id, ids in online_epg.selected_by_feed(favs).items():
                try:
                    online_epg.refresh(feed_id, ids)
                except Exception:
                    _epg_log(f"Online-EPG {feed_id}: refresh failed; cached data retained")

        # The provider guide is a large download: never at start-up, otherwise only
        # when older than 20 h or when favorites need channels it does not hold.
        from e2proxy import node
        if triggered_by != "startup" and node.has_iptv():
            with epg_run_lock:
                epg_run_state["phase"] = "IPTV-Provider-EPG"
            try:
                from e2proxy.iptv_catalog import refresh_provider_epg
                if refresh_provider_epg():
                    _epg_log("IPTV-Provider-EPG aktualisiert")
            except Exception as exc:  # optional source; keep the receiver run going
                _epg_log(f"IPTV-Provider-EPG fehlgeschlagen: {exc}")

        # An IPTV-only node never touches a receiver (no zap); SAT EPG comes from peers.
        receivers = ([r for r in get_receivers() if is_receiver_usable(r)]
                     if node.has_sat() else [])
        if not receivers:
            _epg_log("Keine Receiver verfügbar — Provider-EPG wird trotzdem verarbeitet")
        # Ausgefallene Receiver überspringen (sonst läuft jedes Bouquet in den Timeout)
        healthy = [r for r in receivers if not is_receiver_unhealthy(r["id"])]
        for r in receivers:
            if r not in healthy:
                _epg_log(f"Receiver {r['name']} nicht erreichbar — übersprungen")
        receivers = healthy

        with epg_run_lock:
            epg_run_state["total"] = len(target_refs)

        # ── Phase 1: EPG von allen Receivern holen ──────────
        with epg_run_lock:
            epg_run_state["phase"] = "Receiver-EPG abrufen"
        merged = {}  # ref → [events]
        for rx in receivers:
            _epg_log(f"Fetching EPG from receiver {rx['name']}")
            ev_by_ref = fetch_epg_events_from_receiver(rx, target_refs)
            for ref, evs in ev_by_ref.items():
                # Merge: mehr Events gewinnen
                if ref not in merged or len(evs) > len(merged[ref]):
                    merged[ref] = evs
        sat_target_refs = {ref for ref in target_refs if not ref.startswith("iptv:")}
        cached_sat = sat_events_for(sat_target_refs)
        explicit_sat_refs = {normalize_ref(s["ref"]).rstrip("/") for f in favs
                             if (s := f.get("epg_selection") or {}).get("mode") == "sat"
                             and isinstance(s.get("ref"), str) and s["ref"]}
        cached_sat.update(sat_events_for(explicit_sat_refs, include_expired=True))
        fresh_sat = {ref for ref in sat_target_refs if merged.get(ref)}
        if not receivers and sat_target_refs:
            peer_events = {}
            try:
                from e2proxy import peer_relay
                peer_events = peer_relay.fetch_peer_epg(sat_target_refs)
            except Exception as exc:  # optional source
                _epg_log(f"SAT-EPG von Peer fehlgeschlagen: {exc}")
            if peer_events:
                fresh_sat.update(peer_events)
                _epg_log(f"SAT-EPG von Peer: {len(peer_events)} Sender")
                store_sat_events(peer_events)
            else:
                peer_events = sat_events_for(sat_target_refs)
                _epg_log(f"SAT-EPG: kein Peer lieferte Daten — {len(peer_events)} Sender "
                         "aus dem letzten bekannten Stand behalten")
            merged.update(peer_events)
        with epg_run_lock:
            epg_run_state["progress"] = 10

        # ── Phase 2: Fehlende Sender per Zap nachladen ──────
        with epg_run_lock:
            epg_run_state["phase"] = "Fehlende Sender nachladen (Zap)"
        missing = [r for r in sat_target_refs if r not in merged or not merged[r]]
        _epg_log(f"{len(missing)} channels without EPG — trying zap reload")

        # Auf beide Receiver verteilen
        for idx, ref in enumerate(missing):
            if not receivers:
                break
            rx = receivers[idx % len(receivers)]
            name = ref_to_name.get(ref, ref[:20])
            _epg_log(f"Reload {idx+1}/{len(missing)}: {name}")
            evs = zap_and_fetch_epg(rx, ref, wait_sec=30)
            if evs:
                merged[ref] = evs
                fresh_sat.add(ref)
                _epg_log(f"  → {len(evs)} events reloaded")
            with epg_run_lock:
                epg_run_state["done"] = idx + 1
                epg_run_state["progress"] = 10 + int(10 * (idx + 1) / max(len(missing), 1))

        for ref, events in cached_sat.items():
            if not merged.get(ref):
                merged[ref] = events
        if sat_target_refs:
            _set_sat_stale(sat_target_refs, {ref for ref in cached_sat if ref not in fresh_sat})

        # ── Phase 3: Rytec Online-Fallback ──────────────────
        with epg_run_lock:
            epg_run_state["phase"] = "Online-Quelle (Rytec)"
        still_missing = [r for r in sat_target_refs & auto_target_refs
                         if r not in merged or not merged[r]]
        rytec_progs = {}
        if still_missing:
            _epg_log(f"{len(still_missing)} Sender noch ohne EPG — lade Rytec")
            rytec_progs = fetch_rytec_epg()
        with epg_run_lock:
            epg_run_state["progress"] = 20

        # Kein einziges Event (Box aus, Netz weg): vorhandenes EPG behalten statt
        # es durch ein leeres XMLTV zu ersetzen — sonst ist der Guide bis zum
        # nächsten erfolgreichen Lauf leer (Startup-Run mit ausgeschalteter Box).
        provider_epg = _provider_epg_available(all_channels)
        online_data = False
        for feed_id, ids in online_epg.selected_by_feed(favs).items():
            data = online_epg.cache(feed_id).get("programmes", {})
            if any(data.get(channel_id) for channel_id in ids):
                online_data = True
                break
        if not any(merged.values()) and not rytec_progs and not provider_epg and not online_data:
            with epg_cache_lock:
                have_old = "<programme" in (epg_cache.get("xml") or "")
            if have_old:
                _epg_log("No EPG data received — keeping previous EPG")
                with epg_run_lock:
                    epg_run_state["phase"] = "Abgeschlossen"
                    epg_run_state["last_result"] = "no data — previous EPG kept"
                return False

        local_sat = {ref: evs for ref, evs in merged.items() if ref in sat_target_refs and evs}
        if receivers and local_sat:
            store_sat_events(local_sat)

        # ── Phase 4: XMLTV zusammenbauen ────────────────────
        with epg_run_lock:
            epg_run_state["phase"] = "XMLTV erzeugen"
        # TMDB nur bei manuellen/Scheduler-Runs, nicht beim Startup
        fetch_tmdb = triggered_by != "startup"
        xml = build_merged_xmltv(all_channels, merged, rytec_progs, ref_to_name, fetch_tmdb=fetch_tmdb)

        with epg_cache_lock:
            epg_cache["xml"] = xml
            epg_cache["last_update"] = time.time()
            save_epg_to_disk(xml)

        with_epg = len([r for r in target_refs if r in merged and merged[r]])
        result = f"{with_epg}/{len(target_refs)} channels with EPG, {len(xml)//1024} KB"
        _epg_log(f"Finished: {result}")
        # TMDB Cache sichern
        with _tmdb_cache_lock:
            _save_tmdb_cache()

        with epg_run_lock:
            epg_run_state["progress"] = 100
            epg_run_state["phase"] = "Abgeschlossen"
            epg_run_state["last_result"] = result

        # Plex DVR-Guide neu laden, damit die frischen EPG-Daten übernommen werden.
        # Nicht beim Startup-Run (Plex kann/soll da noch nicht angestoßen werden).
        if triggered_by != "startup":
            try:
                from e2proxy import recordings  # lazy: recordings depends on epg
                rcfg = recordings.get_recordings_config()
                if rcfg.get("plex_dvr_refresh") and rcfg.get("plex_url") and rcfg.get("plex_token"):
                    threading.Thread(target=_plex_dvr_refresh_guide, args=(rcfg,),
                                     daemon=True).start()
            except Exception as e:
                log.warning(f"Plex DVR-Guide-Refresh nach EPG-Run fehlgeschlagen: {e}")

        return True

    except Exception as e:
        _epg_log(f"FEHLER: {e}")
        return False
    finally:
        duration = int(time.time() - start_time)
        with epg_run_lock:
            epg_run_state["running"] = False
            epg_run_state["last_run"] = datetime.now().isoformat()
            epg_run_state["last_duration"] = duration
        # Laufzeit-Log schreiben
        try:
            runs = []
            if os.path.exists(EPG_RUNS_FILE):
                with open(EPG_RUNS_FILE) as _f:
                    runs = json.load(_f)
            runs.append({
                "ts": datetime.now().isoformat(),
                "trigger": triggered_by,
                "duration_sec": duration,
                "result": epg_run_state.get("last_result", ""),
            })
            runs = runs[-90:]  # max 90 Einträge behalten
            os.makedirs(os.path.dirname(EPG_RUNS_FILE), exist_ok=True)
            with open(EPG_RUNS_FILE, "w") as _f:
                json.dump(runs, _f)
        except Exception as _e:
            log.warning(f"EPG Runs Log Fehler: {_e}")


def build_merged_xmltv(all_channels, merged_events, rytec_progs, ref_to_name, fetch_tmdb=True):
    """Baut finales XMLTV aus Receiver-Events + Rytec-Fallback."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<tv generator-info-name="e2proxy" generator-info-url="http://github.com">')

    def esc(s):
        # Entferne invalide XML-Zeichen (inkl. Char 26 = \x1a und andere Steuerzeichen)
        s = ''.join(c for c in (s or '') if c in '\t\n\r' or (0x20 <= ord(c) <= 0xD7FF) or (0xE000 <= ord(c) <= 0xFFFD))
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def ts_to_xmltv(ts):
        from datetime import timezone
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        return dt.strftime("%Y%m%d%H%M%S +0000")

    # Priority per favorite: Xtream provider → (linked) SAT → online source.
    favorites = load_favorites()
    selections = {normalize_ref(f.get("ref", "")).rstrip("/"): f.get("epg_selection") or {}
                  for f in favorites}
    providers, provider_covered = _provider_epg_channels(all_channels, merged_events)
    merged_events = apply_epg_links(merged_events, provider_covered)
    original_events = dict(merged_events)
    # Explicit selections never inherit the currently playing source's guide.
    for ref, selection in selections.items():
        mode = selection.get("mode", "auto")
        if mode in ("online", "iptv"):
            merged_events.pop(ref, None)
        elif mode == "sat":
            source = normalize_ref(selection.get("ref") or "").rstrip("/")
            merged_events.pop(ref, None)
            if original_events.get(source):
                merged_events[ref] = original_events[source]
    favorite_refs = set()
    try:
        favorite_refs = {normalize_ref(f["ref"]).rstrip("/") for f in load_favorites()}
    except Exception:
        pass

    # Channels
    channel_ref_to_name = {ch["ref"].rstrip("/"): ch["name"] for ch in all_channels}
    favorite_by_ref = {normalize_ref(f.get("ref", "")).rstrip("/"): f for f in favorites}
    for fav in favorites:
        ref = normalize_ref(fav.get("ref", "")).rstrip("/")
        if ref:
            channel_ref_to_name.setdefault(ref, fav.get("name", ref))
    for ref_raw, ch_name in channel_ref_to_name.items():
        safe_id = ref_raw.replace(":", "_")
        lines.append(f'  <channel id="{safe_id}">')
        lines.append(f'    <display-name>{esc(ch_name)}</display-name>')
        favorite = favorite_by_ref.get(ref_raw, {})
        logo_url = _xmltv_logo(favorite.get("logo_name") or ch_name)
        if logo_url:
            lines.append(f'    <icon src="{logo_url}"/>')
        lines.append('  </channel>')

    # Kategorien aus Favoriten laden (ref → category)
    ref_to_category = {}
    try:
        for fav in load_favorites():
            ref_to_category[normalize_ref(fav["ref"]).rstrip("/")] = fav.get("category", "")
    except Exception:
        pass

    # TMDB: Anzahl eligible Sendungen vorab zählen für Progress (nur wenn fetch_tmdb)
    now_ts = time.time()
    window_end = now_ts + 28 * 3600
    tmdb_eligible = []
    for ref, events in merged_events.items():
        for ev in events:
            try:
                start_ts = int(ev["begin_timestamp"])
                stop_ts = start_ts + int(ev["duration_sec"])
                duration_min = (stop_ts - start_ts) // 60
                title = ev.get("title", "")
                if title and duration_min >= 20 and start_ts <= window_end:
                    cache = _load_tmdb_cache()
                    cat = ref_to_category.get(ref.rstrip("/"), "")
                    prefix = "s" if cat in ("series", "talk", "reality", "kids") else "m"
                    cache_key = f"{prefix}:{title.lower().strip()}"
                    entry = cache.get(cache_key)
                    if not (entry and _tmdb_cache_fresh(entry)):
                        tmdb_eligible.append(title)
            except Exception:
                pass
    tmdb_total = len(tmdb_eligible)
    with epg_run_lock:
        epg_run_state["tmdb_total"] = tmdb_total if fetch_tmdb else 0
        epg_run_state["tmdb_done"] = 0
        epg_run_state["tmdb_items"] = []
        epg_run_state["tmdb_all"] = []
        epg_run_state["phase"] = f"TMDB Artwork (0/{tmdb_total})" if fetch_tmdb else "XMLTV erzeugen"

    # Programmes aus Receiver-Events
    for ref, events in merged_events.items():
        safe_id = ref.replace(":", "_")
        cat = ref_to_category.get(ref, "")
        dvb_genre = DVB_GENRE_MAP.get(cat, "")
        for ev in events:
            try:
                start_ts = int(ev["begin_timestamp"])
                stop_ts = start_ts + int(ev["duration_sec"])
                duration_min = (stop_ts - start_ts) // 60
                title = esc(ev.get("title", ""))
                raw_title = ev.get("title", "")
                shortdesc = esc(ev.get("shortdesc", ""))
                longdesc = esc(ev.get("longdesc", ""))
                lines.append(f'  <programme start="{ts_to_xmltv(start_ts)}" stop="{ts_to_xmltv(stop_ts)}" channel="{safe_id}">')
                lines.append(f'    <title lang="de">{title}</title>')
                if shortdesc:
                    lines.append(f'    <sub-title lang="de">{shortdesc}</sub-title>')
                if longdesc:
                    lines.append(f'    <desc lang="de">{longdesc}</desc>')
                if cat:
                    if dvb_genre:
                        lines.append(f'    <category genreId="{dvb_genre}" lang="en">{esc(cat)}</category>')
                    else:
                        lines.append(f'    <category lang="en">{esc(cat)}</category>')
                # TMDB Poster für längere Sendungen (>= 20 Min) im 28h-Fenster
                if fetch_tmdb and raw_title and duration_min >= 20 and start_ts <= window_end:
                    is_series = cat in ("series", "talk", "reality", "kids")
                    # Status: pending → in Liste eintragen
                    with epg_run_lock:
                        items = epg_run_state["tmdb_items"]
                        items.append({"title": raw_title, "status": "pending"})
                        if len(items) > 20:
                            items.pop(0)
                    poster = tmdb_get_poster(raw_title, is_series=is_series)
                    # Status aktualisieren
                    with epg_run_lock:
                        done = epg_run_state["tmdb_done"] + 1
                        epg_run_state["tmdb_done"] = done
                        # Letztes pending → found/not_found
                        status = "found" if (poster and not poster.startswith("/logos")) else ("logo" if (poster and poster.startswith("/logos")) else "not_found")
                        for item in reversed(epg_run_state["tmdb_items"]):
                            if item["title"] == raw_title and item["status"] == "pending":
                                item["status"] = status
                                break
                        # Alle Items für Zusammenfassung
                        epg_run_state["tmdb_all"].append({"title": raw_title, "status": status})
                        # Progress: 20% Receiver + bis zu 80% TMDB
                        if tmdb_total > 0:
                            tmdb_pct = min(80, int(done / tmdb_total * 80))
                            epg_run_state["progress"] = 20 + tmdb_pct
                        epg_run_state["phase"] = f"TMDB Artwork ({done}/{tmdb_total})"
                    if not poster:
                        # Fallback: Sender-Logo verwenden
                        ch_name = channel_ref_to_name.get(ref, "")
                        poster = _xmltv_logo(ch_name) if ch_name else ""
                    if poster:
                        lines.append(f'    <icon src="{poster}"/>')
                lines.append('  </programme>')
            except Exception:
                pass

    # Rytec-Fallback für Sender ohne Receiver-Events
    if rytec_progs:
        for ref_raw, ch_name in channel_ref_to_name.items():
            if merged_events.get(ref_raw) or ref_raw in provider_covered:
                continue  # hat schon EPG
            if selections.get(ref_raw, {}).get("mode", "auto") != "auto":
                continue
            if ref_raw.startswith("iptv:") and ref_raw not in favorite_refs:
                continue
            rytec_id = RYTEC_CHANNEL_MAP.get(ch_name)
            if not rytec_id or rytec_id not in rytec_progs:
                continue
            safe_id = ref_raw.replace(":", "_")
            for prog in rytec_progs[rytec_id]:
                start = prog.get("start", "")
                stop = prog.get("stop", "")
                title_el = prog.find("title")
                title = esc(title_el.text) if title_el is not None and title_el.text else "Programm"
                lines.append(f'  <programme start="{start}" stop="{stop}" channel="{safe_id}">')
                lines.append(f'    <title lang="de">{title}</title>')
                desc_el = prog.find("desc")
                if desc_el is not None and desc_el.text:
                    lines.append(f'    <desc lang="de">{esc(desc_el.text)}</desc>')
                lines.append('  </programme>')

    _append_provider_epg(lines, providers)
    from e2proxy import online_epg
    online_caches = {}
    for ref, selection in selections.items():
        if selection.get("mode") != "online":
            continue
        try:
            feed_id = selection.get("feed_id", "")
            if feed_id not in online_caches:
                online_caches[feed_id] = online_epg.cache(feed_id)
            programmes = online_caches[feed_id].get("programmes", {})
            for xml in programmes.get(selection.get("channel_id", ""), []):
                element = ET.fromstring(xml)
                element.set("channel", ref.replace(":", "_"))
                lines.append("  " + ET.tostring(element, encoding="unicode"))
        except (ValueError, ET.ParseError):
            continue
    lines.append('</tv>')
    return "\n".join(lines)


def _provider_epg_channels(channels, merged_events=None):
    """Map provider XMLTV channel ids to the favorite refs that show them.

    Priority per favorite: an IPTV favorite takes the provider (Xtream) guide; a
    SAT favorite keeps its own receiver EPG and only falls back to the provider
    guide of its IPTV sources. Channels without an ``epg_channel_id`` use the
    name matches recorded while the provider XMLTV was filtered. Returns the
    mapping and the favorite refs that actually receive provider programmes."""
    from e2proxy import iptv_catalog
    from e2proxy.logos import logo_key

    merged_events = merged_events or {}
    providers, covered, metas, claimed = {}, set(), {}, set()
    known = {channel["ref"]: channel for channel in channels if channel.get("source") == "iptv"}

    def meta(provider_id):
        if provider_id not in metas:
            metas[provider_id] = iptv_catalog.load_epg_meta(provider_id)
        return metas[provider_id]

    def add(provider_id, epg_id, target):
        targets = providers.setdefault(provider_id, {}).setdefault(epg_id, [])
        if target not in targets:
            targets.append(target)
        info = meta(provider_id)
        # Files from before v8.7 have no sidecar: assume they cover the channel.
        if not info.get("fetched") or epg_id in info.get("programme_ids", ()):
            covered.add(target)

    for favorite in load_favorites():
        target = normalize_ref(favorite.get("ref", "")).rstrip("/")
        if not target:
            continue
        selection = favorite.get("epg_selection") or {}
        mode = selection.get("mode", "auto")
        all_refs = list(dict.fromkeys([target, *source_refs(favorite)]))
        claimed.update(all_refs)
        if mode in ("sat", "online"):
            continue
        refs = ([normalize_ref(selection.get("ref") or "").rstrip("/")]
                if mode == "iptv" else all_refs)
        claimed.update(refs)
        if mode == "auto" and not target.startswith("iptv:") and merged_events.get(target):
            continue
        for ref in refs:
            if not ref.startswith("iptv:") or ref.count(":") < 2:
                continue
            _, provider_id, item_id = ref.split(":", 2)
            try:
                row = iptv_catalog.get_live_item(provider_id, item_id)
            except Exception:  # catalogue database absent or damaged
                row = None
            row = row or known.get(ref)
            if not row:
                continue
            keys = meta(provider_id).get("keys") or {}
            epg_id = (row.get("epg_id") or keys.get(logo_key(row.get("name")))
                      or keys.get(logo_key(favorite.get("name"))))
            if epg_id:
                add(provider_id, epg_id, target)
                if target in covered:
                    break
    for channel in channels:
        if (channel.get("source") == "iptv" and channel.get("epg_id")
                and channel["ref"] not in claimed):
            add(channel["provider_id"], channel["epg_id"], channel["ref"])
    return providers, covered


def _provider_epg_available(channels):
    from e2proxy import iptv_catalog

    providers, _ = _provider_epg_channels(channels)
    return any(os.path.isfile(iptv_catalog.epg_path(provider_id))
               for provider_id in providers)


def _xmltv_epoch(value):
    try:
        return datetime.strptime((value or "").strip(), "%Y%m%d%H%M%S %z").timestamp()
    except ValueError:
        return None


def _duplicate_programme(seen, channel, element):
    """True when ``channel`` already has this title starting within a few minutes.

    Some providers list a channel twice with slightly shifted copies of the same
    programmes (seconds apart); Jellyfin then shows every programme twice."""
    start = _xmltv_epoch(element.get("start"))
    if start is None:
        return False
    starts = seen.setdefault((channel, element.findtext("title") or ""), [])
    if any(abs(start - other) <= DUPLICATE_PROGRAMME_SECONDS for other in starts):
        return True
    starts.append(start)
    return False


def _append_provider_epg(lines, providers):
    from e2proxy import iptv_catalog

    seen = {}
    for provider_id, source_ids in providers.items():
        path = iptv_catalog.epg_path(provider_id)
        if not os.path.isfile(path):
            continue
        try:
            for _, element in ET.iterparse(path, events=("end",)):
                if element.tag == "programme":
                    refs = source_ids.get(element.get("channel"), ())
                    if refs:
                        element.tail = None
                        for ref in refs:
                            channel = ref.replace(":", "_")
                            if _duplicate_programme(seen, channel, element):
                                continue
                            element.set("channel", channel)
                            lines.append("  " + ET.tostring(element, encoding="unicode"))
                    element.clear()
        except (OSError, ET.ParseError) as exc:
            _epg_log(f"Provider-EPG {provider_id} kann nicht gelesen werden: {exc}")


def apply_epg_links(merged_events, covered):
    """Copy the EPG of a linked SAT channel (``epg_ref``) to favorites without own data."""
    linked = dict(merged_events)
    for favorite in load_favorites():
        target = normalize_ref(favorite.get("ref", "")).rstrip("/")
        link = normalize_ref(favorite.get("epg_ref") or "").rstrip("/")
        if (link and target and target not in covered and not linked.get(target)
                and linked.get(link)):
            linked[target] = merged_events[link]
    return linked


def check_favorite_logos():
    """Prüft ob die Logo-URLs der Favoriten erreichbar sind.
    Gibt Liste der Sender mit fehlenden/kaputten Logos zurück.
    """
    favs = load_favorites()
    with channel_cache_lock:
        all_channels = channel_cache.get("channels", [])
    ref_to_name = {ch["ref"]: ch["name"] for ch in all_channels}
    broken = []
    for f in favs:
        name = ref_to_name.get(normalize_ref(f["ref"]), "")
        if not name:
            continue
        urls = get_channel_logo_urls(name)
        if not urls:
            broken.append({"name": name, "reason": "keine Logo-URL konfiguriert"})
            continue
        ok = False
        for url in urls:
            try:
                req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "e2proxy/1.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    if resp.status == 200:
                        ok = True
                        break
            except Exception:
                pass
        if not ok:
            broken.append({"name": name, "reason": "Logo nicht erreichbar"})
    return broken


# ── EPG Scheduler ─────────────────────────────────────────
def epg_scheduler_loop():
    """Hintergrund-Thread: startet EPG-Run täglich zur konfigurierten Stunde."""
    last_run_day = None
    while True:
        try:
            now = datetime.now()
            target_hour = get_epg_schedule_hour()
            if now.hour == target_hour and last_run_day != now.date():
                last_run_day = now.date()
                _epg_log(f"Scheduler: Starte geplanten EPG-Run ({target_hour}:00)")
                run_epg_update(triggered_by="scheduler")
        except Exception as e:
            log.warning(f"EPG Scheduler Fehler: {e}")
        time.sleep(60)




def get_epg_xml(force_refresh=False):
    """Gibt gecachtes EPG XML zurück. Auto-Refresh nur wenn Cache leer oder >24h alt.
    Der vollständige Run (mit Zap-Reload) wird vom Scheduler bzw. Startup gemacht."""
    with epg_cache_lock:
        age = time.time() - epg_cache["last_update"]
        xml = epg_cache["xml"]
    # Kein Auto-Refresh mehr nach 1h — das würde Zap-Reload überspringen.
    # Nur refreshen wenn Cache komplett leer ist.
    if force_refresh or xml is None:
        log.info("EPG: kein Cache vorhanden, starte Run...")
        try:
            # Im Hintergrund vollständigen Run starten
            import threading as _t
            _t.Thread(target=lambda: run_epg_update("auto"), daemon=True).start()
        except Exception as e:
            log.error(f"EPG Auto-Run Fehler: {e}")
    with epg_cache_lock:
        return epg_cache["xml"]


def _explicit_programmes(favorites):
    """Render explicit choices using cached data only, keyed by XMLTV channel ID."""
    from datetime import timezone
    from e2proxy import online_epg

    result, online_caches, iptv_targets = {}, {}, set()
    for favorite in favorites:
        selection = favorite.get("epg_selection") or {}
        mode = selection.get("mode", "auto")
        raw_target = normalize_ref(favorite.get("ref", "")).rstrip("/")
        target = raw_target.replace(":", "_")
        if not target or mode == "auto":
            continue
        result[target] = []
        if mode == "online":
            try:
                feed_id = selection.get("feed_id", "")
                if feed_id not in online_caches:
                    online_caches[feed_id] = online_epg.cache(feed_id)
                events = online_caches[feed_id].get("programmes", {}).get(
                    selection.get("channel_id", ""), ())
                for event in events:
                    node = ET.fromstring(event)
                    node.set("channel", target)
                    result[target].append(ET.tostring(node, encoding="unicode"))
            except (ValueError, ET.ParseError):
                continue
        elif mode == "sat":
            ref = normalize_ref(selection.get("ref") or "").rstrip("/")
            for event in sat_events_for({ref}, include_expired=True).get(ref, ()):
                try:
                    start = int(event["begin_timestamp"])
                    stop = start + int(event["duration_sec"])
                    node = ET.Element("programme", {
                        "channel": target,
                        "start": datetime.fromtimestamp(start, timezone.utc).strftime("%Y%m%d%H%M%S +0000"),
                        "stop": datetime.fromtimestamp(stop, timezone.utc).strftime("%Y%m%d%H%M%S +0000"),
                    })
                    for key, tag in (("title", "title"), ("shortdesc", "sub-title"), ("longdesc", "desc")):
                        if event.get(key):
                            ET.SubElement(node, tag).text = event[key]
                    result[target].append(ET.tostring(node, encoding="unicode"))
                except (KeyError, TypeError, ValueError, OverflowError, OSError):
                    continue
        elif mode == "iptv":
            iptv_targets.add(raw_target)
    if iptv_targets:
        providers, _ = _provider_epg_channels([])
        selected = {}
        for provider, ids in providers.items():
            for source_id, targets in ids.items():
                targets = [ref for ref in targets if ref in iptv_targets]
                if targets:
                    selected.setdefault(provider, {})[source_id] = targets
        lines = []
        _append_provider_epg(lines, selected)
        for line in lines:
            try:
                node = ET.fromstring(line)
                result.setdefault(node.get("channel"), []).append(line.strip())
            except ET.ParseError:
                continue
    return result


def filter_epg_xml(xml, channel_ids, links=None):
    """Return XMLTV containing only selected stable channel IDs, without duplicates.

    ``links`` maps a selected ID to the ID of its linked SAT channel (``epg_ref``);
    a selected channel without own programmes receives the linked ones, so a
    favorite added after the last EPG run already has a guide."""
    wanted = set(channel_ids)
    links = {target: link for target, link in (links or {}).items()
             if target in wanted and link and link != target}
    favorites = load_favorites()
    for favorite in favorites:
        selection = favorite.get("epg_selection") or {}
        mode = selection.get("mode", "auto")
        target = normalize_ref(favorite.get("ref", "")).rstrip("/").replace(":", "_")
        if target not in wanted or mode == "auto":
            continue
        links.pop(target, None)
    linked_ids = set(links.values())
    explicit_favorites = [favorite for favorite in favorites
                          if normalize_ref(favorite.get("ref", "")).rstrip("/").replace(":", "_")
                          in wanted | linked_ids
                          and (favorite.get("epg_selection") or {}).get("mode", "auto") != "auto"]
    explicit = _explicit_programmes(explicit_favorites)
    held, covered, seen, declared = {}, set(), {}, set()
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<tv generator-info-name="e2proxy" generator-info-url="http://github.com">']
    try:
        root = None
        for event, element in ET.iterparse(io.StringIO(xml), events=("start", "end")):
            if root is None and event == "start":
                root = element
            elif event != "end":
                continue
            elif element.tag == "channel":
                if element.get("id") in wanted:
                    declared.add(element.get("id"))
                    lines.append("  " + ET.tostring(element, encoding="unicode"))
                element.clear()
                root.clear()
            elif element.tag == "programme":
                channel = element.get("channel")
                if (channel not in explicit and (channel in wanted or channel in linked_ids)
                        and not _duplicate_programme(seen, channel, element)):
                    element.tail = None
                    if channel in wanted:
                        covered.add(channel)
                        lines.append("  " + ET.tostring(element, encoding="unicode"))
                    if channel in linked_ids:
                        held.setdefault(channel, []).append(ET.tostring(element, encoding="unicode"))
                element.clear()
                root.clear()
    except ET.ParseError as exc:
        raise ValueError("Invalid cached XMLTV") from exc
    for favorite in explicit_favorites:
        target = normalize_ref(favorite.get("ref", "")).rstrip("/").replace(":", "_")
        if target not in wanted or target in declared:
            continue
        node = ET.Element("channel", {"id": target})
        ET.SubElement(node, "display-name").text = favorite.get("name") or target
        logo = get_logo_for_xmltv(favorite.get("logo_name") or favorite.get("name", ""))
        if logo:
            ET.SubElement(node, "icon", {"src": logo})
        lines.insert(2, "  " + ET.tostring(node, encoding="unicode"))
        declared.add(target)
    for target, programmes in explicit.items():
        for programme in programmes:
            node = ET.fromstring(programme)
            if _duplicate_programme(seen, target, node):
                continue
            if target in wanted:
                covered.add(target)
                lines.append("  " + programme)
            if target in linked_ids:
                held.setdefault(target, []).append(programme)
    for target, link in links.items():
        if target in covered:
            continue
        for programme in held.get(link, ()):
            node = ET.fromstring(programme)
            node.set("channel", target)
            lines.append("  " + ET.tostring(node, encoding="unicode"))
    lines.append("</tv>")
    return "\n".join(lines)


def apply_explicit_selections_to_cache():
    """Update an existing guide after metadata edits, without network or tuner work."""
    with epg_cache_lock:
        xml = epg_cache.get("xml")
    if not xml:
        return False
    try:
        channel_ids = set()
        root = None
        for event, element in ET.iterparse(io.StringIO(xml), events=("start", "end")):
            if root is None and event == "start":
                root = element
            elif event == "end" and element.tag in ("channel", "programme"):
                if element.tag == "channel" and element.get("id"):
                    channel_ids.add(element.get("id"))
                element.clear()
                root.clear()
        channel_ids.update(
            normalize_ref(f.get("ref", "")).rstrip("/").replace(":", "_")
            for f in load_favorites()
            if (f.get("epg_selection") or {}).get("mode", "auto") != "auto" and f.get("ref")
        )
        updated = filter_epg_xml(xml, channel_ids)
    except (ValueError, ET.ParseError):
        return False
    with epg_cache_lock:
        if epg_cache.get("xml") != xml:
            return False
        epg_cache["xml"] = updated
        save_epg_to_disk(updated)
    return True


def schedule_explicit_selections_update():
    """Coalesce cache-only guide updates following metadata or feed changes."""
    global _selection_update_pending, _selection_update_running
    with _selection_update_lock:
        _selection_update_pending = True
        if _selection_update_running:
            return
        _selection_update_running = True

    def worker():
        global _selection_update_pending, _selection_update_running
        while True:
            with _selection_update_lock:
                if not _selection_update_pending:
                    _selection_update_running = False
                    return
                _selection_update_pending = False
            try:
                if not apply_explicit_selections_to_cache():
                    with epg_cache_lock:
                        have_cache = bool(epg_cache.get("xml"))
                    if have_cache:
                        apply_explicit_selections_to_cache()
            except Exception:
                log.exception("Could not update cached explicit EPG selections")

    try:
        threading.Thread(target=worker, daemon=True, name="epg-selection-patch").start()
    except RuntimeError:
        with _selection_update_lock:
            _selection_update_running = False
        log.exception("Could not start cached EPG selection update")
