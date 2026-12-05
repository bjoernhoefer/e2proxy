"""Logging: stdout, in-memory ring buffer for the UI and daily-rotated file log."""
import collections as _collections
import io
import logging
import os
import re
import sys
import time

from e2proxy.paths import DATA_DIR

# ──────────────────────────────────────────────────────────

# ── Log-Level Ring-Buffer ─────────────────────────────────────────────────

_LOG_BUFFER = _collections.deque(maxlen=500)  # RAM-Buffer, max 500 Einträge
_LOG_LEVEL_NAMES = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
LOG_COMPONENTS = frozenset({"iptv", "sat", "recorder", "epg", "system", "unknown"})
_current_display_level = [20]  # INFO default, als Liste für mutability


class _ComponentFilter(logging.Filter):
    def filter(self, record):
        relative = os.path.relpath(record.pathname, os.path.dirname(__file__))
        parts = relative.split(os.sep)
        if relative.startswith(".." + os.sep) or not relative.endswith(".py"):
            source = "unknown"
        else:
            source = ".".join(parts)[:-3]
        if parts[0] == "recorder" or source in ("recordings", "compression"):
            component = "recorder"
        elif source in ("iptv", "iptv_catalog"):
            component = "iptv"
        elif source in ("receivers", "switching", "streaming", "diag"):
            component = "sat"
        elif source == "epg":
            component = "epg"
        else:
            component = "system"
        record.component = getattr(record, "component", component)
        if record.component not in LOG_COMPONENTS:
            record.component = "unknown"
        record.source = source
        return True


class _RingBufferHandler(logging.Handler):
    """Speichert alle Log-Einträge in RAM-Buffer mit Unix-Timestamp."""
    def emit(self, record):
        try:
            _LOG_BUFFER.append({
                "ts_unix": record.created,
                "ts": self.formatter.formatTime(record, "%Y-%m-%d %H:%M:%S"),
                "level": record.levelname,
                "msg": record.getMessage(),
                "component": record.component,
                "source": record.source,
            })
        except Exception:
            pass

def set_log_level(level_name):
    """Setzt den Anzeige-Level ohne Restart."""
    lvl = _LOG_LEVEL_NAMES.get(level_name.upper(), 20)
    _current_display_level[0] = lvl
    log.setLevel(10)  # immer alles loggen, Filterung beim Abruf

def get_log_entries(level_name="INFO", since=None, n=100, components=None):
    """Gibt gefilterte Log-Einträge zurück.
    
    since: Unix-Timestamp — nur Einträge nach diesem Zeitpunkt
    n: Max Anzahl (None = alle)
    """
    min_lvl = _LOG_LEVEL_NAMES.get(level_name.upper(), 20)
    entries = [e for e in _LOG_BUFFER if _LOG_LEVEL_NAMES.get(e["level"], 0) >= min_lvl]
    if components is not None:
        entries = [e for e in entries if e.get("component", "unknown") in components]
    if since is not None:
        entries = [e for e in entries if e.get("ts_unix", 0) > since]
    if n is not None:
        return entries[-n:]
    return entries

def get_log_entries_from_disk(level_name="INFO", since_unix=None, max_lines=10000,
                              components=None, recent_bytes=None):
    """Liest Log-Einträge aus den File-Logs (RAM + Disk kombiniert).
    
    since_unix: nur Einträge ab diesem Zeitpunkt
    Liest alle e2proxy.log.* Dateien die im Bereich liegen.
    """
    import re, glob, datetime as _dt
    min_lvl = _LOG_LEVEL_NAMES.get(level_name.upper(), 20)
    log_file = os.path.join(DATA_DIR, "e2proxy.log")
    pattern = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:,\d+)?\s+\[(\w+)\]\s+(.*)$")
    tagged = re.compile(r"^\[component=([a-z]+) source=([A-Za-z0-9_.]+)\] (.*)$")
    results = []
    # Sammle alle Log-Dateien (aktuelle + rotierte)
    files = [log_file] if recent_bytes is not None else sorted(glob.glob(log_file + "*"))
    markers = tuple(f"[component={component} source=" for component in (components or ()))
    for fp in files:
        try:
            with open(fp, "rb") as f:
                if recent_bytes is not None:
                    start = max(0, os.fstat(f.fileno()).st_size - recent_bytes)
                    if start:
                        f.seek(start - 1)
                        previous = f.read(1)
                    else:
                        previous = b"\n"
                    data = f.read(recent_bytes)
                    if previous != b"\n":
                        _, separator, data = data.partition(b"\n")
                        if not separator:
                            data = b""
                    lines = (line.decode("utf-8", errors="replace") for line in data.split(b"\n"))
                else:
                    lines = io.TextIOWrapper(f, encoding="utf-8", errors="replace")
                for line in lines:
                    if components is not None and "unknown" not in components and not any(
                            marker in line for marker in markers):
                        continue
                    m = pattern.match(line)
                    if not m:
                        continue
                    ts_str, lvl, msg = m.groups()
                    if _LOG_LEVEL_NAMES.get(lvl, 0) < min_lvl:
                        continue
                    match = tagged.match(msg)
                    if match and match.group(1) in LOG_COMPONENTS:
                        component, source, msg = match.groups()
                    else:
                        component, source = "unknown", "unknown"
                    if components is not None and component not in components:
                        continue
                    try:
                        ts_unix = _dt.datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S").timestamp()
                    except Exception:
                        continue
                    if since_unix is not None and ts_unix < since_unix:
                        continue
                    results.append({
                        "ts_unix": ts_unix,
                        "ts": ts_str,
                        "level": lvl,
                        "msg": msg.rstrip(),
                        "component": component,
                        "source": source,
                    })
                    if len(results) >= max_lines:
                        break
            if len(results) >= max_lines:
                break
        except Exception:
            continue
    return results

# Lokale Zeit in Logs (nicht UTC)
logging.Formatter.converter = time.localtime
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
# Lokale Zeit statt UTC in Logs
logging.Formatter.converter = lambda *args: __import__('datetime').datetime.now().timetuple()
log = logging.getLogger("e2proxy")
log.addFilter(_ComponentFilter())
_ring_handler = _RingBufferHandler()
_ring_handler.setFormatter(logging.Formatter())
_ring_handler.setLevel(logging.DEBUG)
log.addHandler(_ring_handler)

def _setup_file_logging(retention_days=5):
    """
    Richtet File-Logging ein: tägliche Rotation, konfigurierbare Aufbewahrung.
    Wird zusätzlich zum bestehenden stdout-Handler gehängt.
    Nach load_config() aufrufen damit retention aus Config kommt.
    """
    import logging.handlers
    log_file  = os.path.join(DATA_DIR, "e2proxy.log")
    retention = int(retention_days)
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        fh = logging.handlers.TimedRotatingFileHandler(
            log_file,
            when="midnight",
            interval=1,
            backupCount=retention,
            encoding="utf-8",
        )
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] [component=%(component)s source=%(source)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        ))
        fh.suffix = "%Y-%m-%d.managed"
        fh.extMatch = re.compile(r"^\d{4}-\d{2}-\d{2}\.managed$", re.ASCII)
        log.addHandler(fh)
        log.info(f"File logging: {log_file} ({retention} days retention)")
    except Exception as e:
        log.warning(f"File-Logging konnte nicht eingerichtet werden: {e}")
