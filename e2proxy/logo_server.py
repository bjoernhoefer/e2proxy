"""Restricted loopback-only image server for public Plex logo tunnels."""
import hashlib
import hmac
import http.server
import os
import re
import secrets
import stat
import threading
import urllib.parse

from e2proxy import extensions
from e2proxy.config import get_config, update_config
from e2proxy.logs import log
from e2proxy.paths import DATA_DIR

PORT = 8889
KEY_FILE = os.path.join(DATA_DIR, "logo_server.key")
_key_lock = threading.Lock()
_key_cache = {}


def _key():
    with _key_lock:
        if KEY_FILE in _key_cache:
            return _key_cache[KEY_FILE]
        try:
            with open(KEY_FILE, "rb") as f:
                key = f.read()
        except FileNotFoundError:
            os.makedirs(DATA_DIR, exist_ok=True)
            key = secrets.token_bytes(32)
            try:
                fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                with open(KEY_FILE, "rb") as f:
                    key = f.read()
            else:
                with os.fdopen(fd, "wb") as f:
                    f.write(key)
        if len(key) != 32:
            raise ValueError("Invalid logo server key")
        _key_cache[KEY_FILE] = key
        return key


def _token(filename):
    return hmac.new(_key(), filename.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def public_logo_url(name):
    from e2proxy import logos

    base = get_config().get("logo_public_url", "")
    if not base:
        return ""
    if not (logos.has_custom_logo(name) or logos.get_channel_logo_urls(name)
            or os.path.isfile(os.path.join(logos.LOGO_CACHE_DIR, logos.logo_cache_filename(name)))):
        return ""
    filename = logos.logo_cache_filename(name)
    path = (logos.custom_logo_path(name) if logos.has_custom_logo(name)
            else os.path.join(logos.LOGO_CACHE_DIR, filename))
    try:
        version = f"?v={os.stat(path).st_mtime_ns}"
    except FileNotFoundError:
        version = ""
    return f"{base}/{_token(filename)}.png{version}"


def _image(filename):
    from e2proxy import logos

    if not re.fullmatch(r"[0-9a-f]{32}\.png", filename):
        return None
    for directory in (logos.CUSTOM_LOGO_DIR, logos.LOGO_CACHE_DIR):
        try:
            names = os.listdir(directory)
        except FileNotFoundError:
            continue
        for name in names:
            if not name.endswith(".png") or not hmac.compare_digest(_token(name), filename[:-4]):
                continue
            try:
                fd = os.open(os.path.join(directory, name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as f:
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                        return None
                    data = f.read(8 * 1024 * 1024 + 1)
            except OSError as exc:
                log.warning("Logo server cannot read image: %s", exc)
                return None
            if len(data) > 8 * 1024 * 1024 or not logos._is_plex_image(data):
                return None
            if data.startswith(b"\x89PNG"):
                mime = "image/png"
            elif data.startswith(b"\xff\xd8"):
                mime = "image/jpeg"
            elif data.startswith(b"GIF"):
                mime = "image/gif"
            else:
                mime = "image/webp"
            return data, mime
    return None


class LogoHandler(http.server.BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        image = _image(path[1:]) if path.startswith("/") else None
        if image is None:
            self.send_error(404)
            return
        data, mime = image
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "public, max-age=300")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_HEAD = do_GET

    def log_message(self, format, *args):
        pass


class LogoServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    _slots = threading.BoundedSemaphore(16)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def start():
    try:
        server = LogoServer(("127.0.0.1", PORT), LogoHandler)
    except OSError as exc:
        log.error("Logo server failed to start on 127.0.0.1:%s: %s", PORT, exc)
        return
    threading.Thread(target=server.serve_forever, daemon=True, name="logo-server").start()
    log.info("Logo server listening on 127.0.0.1:%s", PORT)


@extensions.route("POST", "/api/logo-server/settings", "logo-server")
def save_settings(req):
    from e2proxy import epg, logos

    value = req.data.get("url", "")
    if not isinstance(value, str):
        return {"ok": False, "message": "Invalid URL"}, 400
    value = value.strip().rstrip("/")
    try:
        parts = urllib.parse.urlsplit(value)
        valid = (parts.scheme == "https" and parts.hostname and not parts.username
                 and not parts.password and not parts.path and not parts.query
                 and not parts.fragment and parts.port in (None, 443)
                 and len(parts.hostname) <= 253
                 and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                         for label in parts.hostname.split("."))
                 and logos.is_public_url(value))
    except ValueError:
        valid = False
    if value and not valid:
        return {"ok": False, "message": "Enter a public HTTPS origin, e.g. https://logos.example.com"}, 400
    if value:
        try:
            _key()
        except (OSError, ValueError) as exc:
            log.error("Logo server key unavailable: %s", exc)
            return {"ok": False, "message": "Logo server key unavailable"}, 500
    cfg = get_config()
    cfg["logo_public_url"] = value
    if not update_config(cfg):
        return {"ok": False, "message": "Could not save settings"}, 500
    threading.Thread(target=epg.apply_custom_logos_to_epg_cache, daemon=True).start()
    return {"ok": True}


extensions.register(extensions.Extension(name="logo-server", start=start, enabled=lambda: True))
