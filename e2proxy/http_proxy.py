"""Main HTTP API/UI handler (port 8888)."""
import http.server
import json
import os
import select
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from e2proxy import probe as e2probe

from e2proxy.version import BUILD_BRANCH, BUILD_SEQ, INTERNAL_VERSION, START_TIME, VERSION
from e2proxy.paths import DATA_DIR, FAVORITES_FILE
from e2proxy.logs import (
    LOG_COMPONENTS,
    _LOG_LEVEL_NAMES,
    _current_display_level,
    get_log_entries,
    get_log_entries_from_disk,
    log,
    set_log_level,
)
from e2proxy.config import (
    get_config,
    get_default_profile,
    get_device_profile,
    get_configured_proxy_host,
    get_proxy_host,
    request_host_from_header,
    set_request_host,
    get_receiver_by_id,
    get_receivers,
    get_transcode_profile,
    is_receiver_locked,
    update_config,
)
from e2proxy.favorites import (
    add_iptv_favorite, favorites_lock, get_channel_folders, get_favorites,
    load_favorites, migrate_favorite_data, normalize_ref, save_channel_folders,
    save_favorites, source_refs,
)
from e2proxy.channels import channel_cache, channel_cache_lock, get_channels, get_favorite_channels
from e2proxy.logos import (
    CUSTOM_LOGO_DIR,
    LOGO_CACHE_DIR,
    _fetch_image_bytes,
    convert_and_store_custom_logo,
    custom_logo_local_url,
    delete_custom_logo,
    get_favorite_logo_overview,
    get_logo_for_epg,
    refresh_logo_cache,
)
from e2proxy.switching import (
    analyze_switch_stats,
    get_switch_global,
    get_switch_settings,
    get_switch_stats_snapshot,
    reset_switch_stats,
    set_switch_override,
)
from e2proxy.receivers import (
    _init_receiver_state,
    acquire_receiver,
    attach_receiver,
    do_zap,
    get_free_receiver,
    get_ref_lock,
    is_receiver_online,
    kill_stream,
    receiver_health_snapshot,
    receiver_lock,
    release_receiver,
    stream_info_public,
    zap_with_failover,
)
from e2proxy.diag import (
    DIAG_SAMPLE_SEC,
    DIAG_STALL_SEC,
    diag_active_streams,
    diag_enabled,
    diag_log,
)
from e2proxy.streaming import (
    ScrambledStreamError,
    build_ffmpeg_cmd,
    open_shared_passthrough,
    stream_passthrough,
    stream_shared_passthrough,
    stream_transcoded,
)
from e2proxy.hdhr import (
    build_hdhr_device_xml,
    build_hdhr_discover,
    build_hdhr_lineup,
    build_hdhr_lineup_plex,
    build_hdhr_lineup_status,
)
from e2proxy.plex import _plex_dvr_refresh_guide
from e2proxy.epg import (
    EPG_RUNS_FILE,
    apply_custom_logos_to_epg_cache,
    check_favorite_logos,
    epg_run_lock,
    epg_run_state,
    get_epg_schedule_hour,
    get_epg_xml,
    run_epg_update,
)
from e2proxy.usage import (
    build_usage_report,
    classify_endpoint,
    note_endpoint,
    client_of,
    record_usage_session,
    reset_usage_stats,
)
from e2proxy.playlist import build_m3u
from e2proxy.recordings import (
    _active_recordings,
    _active_recordings_lock,
    get_recording_status,
    get_recordings_config,
    get_tuner_status,
    start_recording,
    stop_recording,
)
from e2proxy.compression import (
    COMPRESSION_PROFILES,
    _compression_lock,
    _compression_state,
    _is_in_window,
    _load_compression_history,
    cancel_compression,
    compress_next_pending,
    compress_selected,
    find_pending_compressions,
    get_compression_config,
    has_compression_backlog,
    pause_compression,
    resume_compression,
)
from e2proxy.notify import (
    MAINT_NOTIFY_DEFAULT,
    RECEIVER_ALERT_DEFAULT,
    get_maint_notify_config,
    get_receiver_alert_config,
    send_maintenance_notification,
    send_receiver_alert,
)
from e2proxy.accesslog import (
    API_ACCESS_LOG_FILE,
    is_api_logging_enabled,
    read_access_log,
    write_access_log,
)
from e2proxy.interfaces import interface_snapshot, interface_stream_test
from e2proxy.webui.page_main import build_web_ui
from e2proxy.webui.page_help import build_help_ui
from e2proxy.webui.page_favorites import build_favorites_ui
from e2proxy.webui.page_epg import build_epg_browser
from e2proxy.webui.page_settings import build_settings_ui
from e2proxy.webui.page_iptv import build_iptv_ui
from e2proxy.webui.page_channel_media import build_channel_media_ui
from e2proxy.webui.page_media import build_media_rules_ui
from e2proxy import receivers
import e2proxy.backup  # noqa: F401  (registers the /api/backups routes)
from e2proxy import interfaces
from e2proxy import extensions
import e2proxy.channel_media  # noqa: F401  registers logo / EPG link routes
import e2proxy.unified_channels  # noqa: F401  registers the unified sender workspace
import e2proxy.iptv  # noqa: F401  registers IPTV settings routes
import e2proxy.iptv_catalog  # noqa: F401  registers catalogue routes
import e2proxy.central_catalog  # noqa: F401  registers the shared catalogue routes
import e2proxy.iptv_adopt  # noqa: F401  registers provider renewal routes
import e2proxy.iptv_duplicates  # noqa: F401  registers duplicate search routes
import e2proxy.iptv_undo  # noqa: F401  registers undo routes for duplicate moves
import e2proxy.iptv_vod  # noqa: F401  registers IPTV VOD routes
import e2proxy.iptv_pool  # noqa: F401  registers /api/iptv/connections
import e2proxy.xtream_config  # noqa: F401  registers Xtream settings routes
from e2proxy import node
from e2proxy import peer_relay
from e2proxy import sync  # noqa: F401  registers config sync routes (inert until enabled)

_iptv_transcode_slot = threading.BoundedSemaphore(1)
_REMUX_CODECS = ("fmp4", "remux", "remux-ac3")
_iptv_transcode_owner = {}  # client IP and kill() of the running IPTV transcode
_iptv_transcode_lock = threading.Lock()


def _acquire_iptv_transcode(client_ip):
    """Take the single IPTV transcode slot; the same client's older transcode yields.

    A WebUI reconnect or channel change arrives while the previous ffmpeg of that
    browser may still wait up to 45 s for input; ending it frees the slot at once.
    Another client's transcode is never interrupted.
    """
    if _iptv_transcode_slot.acquire(blocking=False):
        return True
    with _iptv_transcode_lock:
        owner = dict(_iptv_transcode_owner)
    if owner.get("client") == client_ip and owner.get("kill"):
        log.info("IPTV transcode of %s replaced by its new request", client_ip,
                 extra={"component": "iptv"})
        owner["kill"]()
    return _iptv_transcode_slot.acquire(timeout=5)


def _note_iptv_failure(handler, status, reason=""):
    """Remember why an IPTV source was skipped so the last one can be reported."""
    handler.iptv_failure_status = status if status in (403, 429, 503) else 502
    handler.iptv_failure_reason = "".join(ch for ch in str(reason)[:200] if ch.isprintable())


def send_iptv_failure(handler, message="No working IPTV source for this favorite", headers=()):
    """Answer with the last provider refusal once every source has been tried."""
    status = getattr(handler, "iptv_failure_status", None) or 502
    reason = getattr(handler, "iptv_failure_reason", "")
    body = (reason or {
        403: "IPTV provider connection rejected",
        429: "IPTV provider connection rejected",
        503: "IPTV provider connection unavailable",
    }.get(status, message)).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/plain; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    if status == 503:
        handler.send_header("Retry-After", "3")
    for name, value in headers:
        handler.send_header(name, value)
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(body)


def iptv_available(handler):
    """True when this request may be served from IPTV (locally or via the IPTV node)."""
    return node.has_iptv() or (not handler.headers.get(peer_relay.RELAY_HEADER)
                               and peer_relay.iptv_relay_active())


def _serve_iptv_stream(handler, service_ref, profile=None):
    """Serve one Xtream live stream without exposing account credentials.

    Nodes with a dedicated IPTV peer fetch it there (relay); otherwise, or when
    that peer is unreachable and the local fallback is allowed, from the local
    provider under its account connection limit. Returns False when the next
    source should be tried; the reason is kept for ``send_iptv_failure``.
    """
    parts = service_ref.split(":", 2)
    if len(parts) != 3 or not parts[1] or not parts[2]:
        handler.send_text("Invalid IPTV channel reference", 400)
        return True
    from e2proxy import iptv, iptv_catalog

    if not handler.headers.get(peer_relay.RELAY_HEADER) and peer_relay.iptv_relay_active():
        client_ip = handler.client_address[0]
        handler.iptv_relay_outcome = ""
        served = _serve_shared_iptv(
            handler, "relay:" + service_ref,
            lambda: peer_relay.open_iptv(service_ref, client_ip, node.site_for_ip(client_ip),
                                         recording=_is_recording(handler)),
            profile, service_ref, name=_iptv_name(handler, service_ref))
        if served is not None:
            return served
        if getattr(handler, "iptv_relay_outcome", "") == peer_relay.UNREACHABLE:
            if not (node.has_iptv() and peer_relay.iptv_local_fallback()):
                _note_iptv_failure(handler, 503, "IPTV node unreachable")
                return False
            log.info("IPTV node unreachable, using local provider for %s", service_ref,
                     extra={"component": "iptv"})
    if not node.has_iptv():
        return False
    provider_id, item_id = parts[1], parts[2]
    provider = iptv.get_provider(provider_id)
    item = iptv_catalog.get_live_item(provider_id, item_id)
    if not provider or not item:
        return False
    return _proxy_iptv_stream(handler, provider_id, item_id, provider, item, profile)


def _is_recording(handler):
    """True for the recorder's own ffmpeg, which must not count as watching."""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(getattr(handler, "path", "")).query)
    return query.get("source_role") == ["record"] or "preacquired" in query


class _DeliveryMeter:
    """Bytes and start time of one delivered IPTV live stream, booked when it ends."""

    def __init__(self):
        self.started = None
        self.first = self.last = 0.0
        self.bytes = 0

    def add(self, size):
        self.last = time.monotonic()
        if self.started is None:
            self.started, self.first = time.time(), self.last
        self.bytes += size

    def book(self, handler, key, name, profile):
        if self.started is None or _is_recording(handler):
            return
        relayed = key.startswith("relay:")
        via = "/stream" if getattr(handler, "path", "").startswith("/stream") else "OpenWebif"
        record_usage_session(
            key.removeprefix("relay:"), name, profile=(profile or {}).get("label", ""),
            source=f"IPTV ({via}{', via IPTV node' if relayed else ''})",
            started_ts=self.started, duration_sec=self.last - self.first,
            bytes_sent=self.bytes, **client_of(handler))


class _SubscriptionReader:
    """File-like ``read1`` over a shared-stream subscription (transcoder input)."""

    def __init__(self, subscription):
        self._subscription = subscription

    def read1(self, _size=-1):
        from e2proxy import stream_share
        try:
            return next(self._subscription)
        except StopIteration:
            return b""
        except stream_share.SharedStreamError as error:
            raise OSError(str(error)) from None

    read = read1


def _iptv_name(handler, service_ref):
    """Channel name for the WebUI stream list (request ``name`` or the catalogue)."""
    name = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query).get("name", [""])[0]
    if not name and node.has_iptv():
        from e2proxy import iptv_catalog
        parts = service_ref.split(":", 2)
        try:
            name = (iptv_catalog.get_live_item(parts[1], parts[2]) or {}).get("name", "")
        except Exception:  # noqa: BLE001 - display only
            name = ""
    return "".join(ch for ch in (name or service_ref)[:120] if ch.isprintable())


def _serve_shared_iptv(handler, key, opener, profile, label, name=""):
    """Join or open the shared upstream ``key`` and serve it (passthrough or transcode).

    Returns True when answered, False to try the next source and None when the
    IPTV node was unreachable (caller may fall back to the local provider).
    """
    from e2proxy import iptv_pool, iptv_route, iptv_stream, stream_share

    transcode = bool(profile) and profile.get("codec") != "pass"
    # Only real re-encoding (VP8/x264) needs the single transcode slot; a remux is cheap.
    heavy = transcode and profile.get("codec") not in _REMUX_CODECS
    meter = _DeliveryMeter()
    if heavy and not _acquire_iptv_transcode(handler.client_address[0]):
        log.info("IPTV transcoder busy, trying next source", extra={"component": "iptv"})
        _note_iptv_failure(handler, 503, "IPTV transcoder busy")
        return False
    try:
        try:
            info = dict(iptv_pool.consumer_from(handler), transcode=transcode,
                        profile=(profile or {}).get("label", "") if transcode else "")
            subscription = stream_share.subscribe(key, opener, info=info, label=name)
        except stream_share.SharedStreamError as error:
            cause = error.cause
            if isinstance(cause, peer_relay.RelayError) and cause.outcome != peer_relay.REFUSED:
                handler.iptv_relay_outcome = cause.outcome
                return None
            log.warning("IPTV stream %s could not be opened: %s", label, error,
                        extra={"component": "iptv"})
            explained = isinstance(cause, (peer_relay.RelayError, iptv_pool.LimitReached,
                                           iptv_route.RouteError))
            reason = str(cause) if explained else ""
            if isinstance(cause, iptv_stream.StreamOpenError) and not explained:
                handler.iptv_provider_status = cause.status
            _note_iptv_failure(handler, error.status, reason)
            return False
        lease = getattr(subscription.hub.source, "lease", None)
        handle = lease.attach(iptv_pool.consumer_from(handler)) if lease else None
        try:
            content_type = subscription.content_type.lower()
            if (content_type.startswith("text/") or
                    any(kind in content_type for kind in ("json", "xml", "html", "mpegurl"))):
                _note_iptv_failure(handler, 502, "Provider returned an invalid stream")
                return False
            if transcode and not heavy:
                return _transcode_iptv_stream(handler, _SubscriptionReader(subscription),
                                              profile, label, meter=meter)
            if transcode:
                def kill():
                    subscription.close()
                    proc = owner.get("proc")
                    if proc and proc.poll() is None:
                        try:
                            proc.kill()
                        except OSError:
                            pass

                owner = {"client": handler.client_address[0], "kill": kill}
                with _iptv_transcode_lock:
                    _iptv_transcode_owner.clear()
                    _iptv_transcode_owner.update(owner)
                try:
                    return _transcode_iptv_stream(handler, _SubscriptionReader(subscription),
                                                  profile, label, owner=owner, meter=meter)
                finally:
                    with _iptv_transcode_lock:
                        if _iptv_transcode_owner.get("kill") is kill:
                            _iptv_transcode_owner.clear()
            handler.send_response(200)
            handler.send_header("Content-Type", subscription.content_type)
            handler.send_header("Cache-Control", "no-cache")
            handler.send_header("Connection", "close")
            handler.end_headers()
            try:
                for chunk in subscription:
                    handler.wfile.write(chunk)
                    meter.add(len(chunk))
            except (OSError, stream_share.SharedStreamError):
                pass
        finally:
            if handle:
                lease.detach(handle)
            subscription.close()
            meter.book(handler, key, name, profile if transcode else None)
        return True
    finally:
        if heavy:
            _iptv_transcode_slot.release()


def _proxy_iptv_stream(handler, provider_id, item_id, provider, item, profile):
    from e2proxy import iptv_pool, iptv_route, stream_share

    user_agent = handler.headers.get("User-Agent", "e2proxy")
    name = item.get("name", "")
    client_ip = handler.client_address[0]

    def open_upstream():
        lease = iptv_pool.acquire(provider, f"live:{provider_id}:{item_id}", "live",
                                  item_id, name)
        lease.stop = lambda: stream_share.stop(hub_key)
        try:
            response = iptv_route.open_upstream(provider, "live", item_id, item["extension"],
                                                user_agent, client_ip=client_ip)
        except BaseException:
            iptv_pool.count(provider_id, "provider_errors")
            lease.release()
            raise
        return iptv_pool.LeasedResponse(response, lease)

    hub_key = f"iptv:{provider_id}:{item_id}"
    return _serve_shared_iptv(handler, hub_key, open_upstream, profile, provider_id, name=name)


def _transcode_iptv_stream(handler, response, profile, provider_id, owner=None, meter=None):
    """Feed ffmpeg through a pipe so provider credentials never enter its arguments."""
    try:
        # A remux only needs the H.264 parameter sets: a short probe starts in ~1-2 s
        # instead of waiting for the default 15 s analysis window.
        probe = (5_000_000, 3_000_000) if profile.get("codec") in _REMUX_CODECS else (None, None)
        cmd, content_type = build_ffmpeg_cmd(None, "", profile, probesize=probe[0],
                                             analyzeduration=probe[1], input_url="pipe:0")
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, bufsize=0)
        if owner is not None:
            owner["proc"] = proc
    except (OSError, ValueError) as error:
        log.warning("IPTV transcode could not start for provider %s: %s",
                    provider_id, type(error).__name__, extra={"component": "iptv"})
        _note_iptv_failure(handler, 502, "IPTV transcoding could not start")
        return False

    def feed():
        try:
            while True:
                data = response.read1(64 * 1024)
                if not data:
                    break
                pending = memoryview(data)
                while pending:
                    written = proc.stdin.write(pending)
                    if not written:
                        raise OSError("ffmpeg input closed")
                    pending = pending[written:]
        except BrokenPipeError:
            pass
        except OSError as error:
            log.warning("IPTV input interrupted for provider %s: %s", provider_id,
                        type(error).__name__, extra={"component": "iptv"})
        finally:
            proc.stdin.close()

    feeder = threading.Thread(target=feed, daemon=True, name="iptv-transcode-input")
    feeder.start()
    ended_on_eof = False
    meter = meter or _DeliveryMeter()
    try:
        ready, _, _ = select.select([proc.stdout], [], [], 45)
        first = proc.stdout.read(64 * 1024) if ready else b""
        if not first:
            log.warning("IPTV transcode produced no data for provider %s", provider_id,
                        extra={"component": "iptv"})
            _note_iptv_failure(handler, 502, "IPTV transcoding produced no data")
            return False
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(first)
        meter.add(len(first))
        while True:
            ready, _, _ = select.select([proc.stdout], [], [], 45)
            if not ready:
                log.warning("IPTV transcode timed out for provider %s", provider_id,
                            extra={"component": "iptv"})
                break
            data = proc.stdout.read(64 * 1024)
            if not data:
                ended_on_eof = True
                break
            handler.wfile.write(data)
            meter.add(len(data))
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        if ended_on_eof:
            try:
                code = proc.wait(timeout=3)
                if code:
                    log.warning("IPTV transcode exited with status %s for provider %s",
                                code, provider_id, extra={"component": "iptv"})
            except subprocess.TimeoutExpired:
                log.warning("IPTV transcode did not exit for provider %s", provider_id,
                            extra={"component": "iptv"})
        if proc.poll() is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        feeder.join(timeout=16)
    return True


# ── HTTP Handler ──────────────────────────────────────────


def _receiver_locked_id(rid):
    """Gesperrter Receiver (Aufnahme-Reserve) – Live-Clients hängen sich nicht an."""
    r = get_receiver_by_id(rid)
    return bool(r and is_receiver_locked(r))


class ProxyHandler(http.server.BaseHTTPRequestHandler):

    # HTTP/1.1 global fuer alle Endpoints — Plex lehnt HTTP/1.0 Responses ab.
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def parse_request(self):
        ok = super().parse_request()
        forwarded = ok and any(name.lower().startswith("x-forwarded-") or name.lower() == "forwarded"
                               for name in self.headers.keys())
        set_request_host(request_host_from_header(self.headers.get("Host", ""), forwarded)
                         if ok else None)
        return ok

    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, html, status=200):
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, text, status=200, content_type="text/plain"):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        """Kodi schickt HEAD Request zum Testen — wir antworten mit 200 OK."""
        parsed = urllib.parse.urlparse(self.path)
        from e2proxy.xtream_gateway import handle
        if handle(self, parsed):
            return
        if parsed.path == "/iptv/plexfs" or parsed.path.startswith("/iptv/plexfs/"):
            from e2proxy.iptv_vod import serve_plexfs
            serve_plexfs(self, "HEAD", parsed.path)
            return
        if parsed.path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        body_data = self.rfile.read(length)

        try:
            data = json.loads(body_data.decode("utf-8")) if body_data.strip() else {}
        except Exception as e:
            self.send_json({"ok": False, "message": f"JSON Fehler: {e}"})
            return

        if extensions.dispatch(self, "POST", data if isinstance(data, dict) else {}):
            return

        if parsed.path == "/api/config":
            ok = update_config(data)
            _init_receiver_state()
            self.send_json({"ok": ok})
            return

        if parsed.path == "/api/config-update":
            # Partial update für einzelne Keys (z.B. default_device_profile)
            cfg = get_config()
            cfg.update(data)
            ok = update_config(cfg)
            self.send_json({"ok": ok})
            return

        if parsed.path == "/api/switch/settings":
            # Globale Umschalt-Defaults und/oder Per-Sender-Override setzen.
            g = data.get("global")
            if isinstance(g, dict):
                cfg = get_config()
                for k in ("no_latency", "zap_wait_sec", "probe_default",
                          "no_latency_probesize", "no_latency_analyzeduration",
                          "switch_monitor_sec", "switch_max_retries",
                          "nolatency_fail_threshold"):
                    if k in g and g[k] is not None:
                        cfg[k] = g[k]
                update_config(cfg)
            ref = data.get("ref")
            if ref:
                set_switch_override(
                    ref,
                    no_latency=data.get("no_latency"),
                    zap_wait=data.get("zap_wait"),
                    probesize=data.get("probesize"),
                    channel_name=data.get("name"),
                )
            self.send_json({"ok": True})
            return

        if parsed.path == "/api/switch/reset":
            reset_switch_stats(data.get("ref"))
            self.send_json({"ok": True})
            return

        if parsed.path == "/api/switch/analyze":
            result = analyze_switch_stats(
                apply=bool(data.get("apply")),
                min_samples=data.get("min_samples"),
            )
            result["ok"] = True
            self.send_json(result)
            return

        if parsed.path == "/api/usage/reset":
            reset_usage_stats()
            self.send_json({"ok": True})
            return

        if parsed.path == "/api/favorites/add":
            result, status = add_iptv_favorite(data)
            self.send_json(result, status)
            return

        if parsed.path == "/api/folders":
            try:
                if isinstance(data, list):
                    folders = save_channel_folders(data)
                elif isinstance(data, dict):
                    import uuid
                    current = get_channel_folders()
                    folder_id = data.get("id") or uuid.uuid4().hex
                    item = {
                        "id": folder_id,
                        "name": data.get("name", ""),
                        "position": data.get("position", len(current)),
                    }
                    item.update({key: data[key] for key in ("jellyfin", "plex", "enigma", "jellyfin_scope")
                                 if key in data})
                    replaced = False
                    payload = []
                    for folder in current:
                        value = {key: folder[key] for key in ("id", "name", "position")}
                        if folder["id"] == folder_id:
                            value = item
                            replaced = True
                        payload.append(value)
                    if not replaced:
                        payload.append(item)
                    folders = save_channel_folders(payload)
                else:
                    raise ValueError("Expected a folder or folder list")
            except ValueError as exc:
                self.send_json({"ok": False, "error": str(exc)}, 400)
                return
            except OSError:
                self.send_json({"ok": False, "error": "Could not save channel folders"}, 500)
                return
            self.send_json({"ok": True, "folders": folders})
            return

        if parsed.path == "/api/favorites":
            if not isinstance(data, list) or len(data) > 2000:
                self.send_json({"ok": False, "message": "Expected a list of at most 2000 favorites"}, 400)
                return
            used_channel_numbers = {
                fav.get("channel_number") for fav in data if isinstance(fav, dict)
                and isinstance(fav.get("channel_number"), int)
                and not isinstance(fav.get("channel_number"), bool)
                and 1 <= fav["channel_number"] <= 99999
            }
            for fav in data:
                if (not isinstance(fav, dict) or not isinstance(fav.get("ref"), str) or
                        len(fav["ref"]) > 500 or not isinstance(fav.get("name"), str) or
                        not fav["name"].strip() or len(fav["name"]) > 500):
                    self.send_json({"ok": False, "message": "Favorite needs a valid ref and name"}, 400)
                    return
                sources = fav.get("sources", [])
                if (not isinstance(sources, list) or len(sources) > 20 or
                        any(not isinstance(ref, str) or not ref or len(ref) > 500 for ref in sources)):
                    self.send_json({"ok": False, "message": "Favorite sources are invalid"}, 400)
                    return
                for key in ("group", "category"):
                    if key in fav and (not isinstance(fav[key], str) or len(fav[key]) > 100):
                        self.send_json({"ok": False, "message": f"Favorite {key} is invalid"}, 400)
                        return
                for key in ("jellyfin", "plex", "enigma", "custom_name"):
                    if key in fav and type(fav[key]) is not bool:
                        self.send_json({"ok": False, "message": f"Favorite {key} flag is invalid"}, 400)
                        return
                if "epg_ref" in fav and (not isinstance(fav["epg_ref"], str)
                                         or len(fav["epg_ref"]) > 500):
                    self.send_json({"ok": False, "message": "Favorite EPG link is invalid"}, 400)
                    return
                if fav.get("epg_ref") == "":
                    del fav["epg_ref"]
                fav["name"] = fav["name"].strip()
                folders = fav.get("folders")
                folder_sources = fav.get("folder_sources", {})
                number = fav.get("channel_number")
                if (folders is not None and
                        (not isinstance(folders, list) or len(folders) > 100 or
                         any(not isinstance(folder_id, str) for folder_id in folders))):
                    self.send_json({"ok": False, "message": "Favorite folders are invalid"}, 400)
                    return
                if (not isinstance(folder_sources, dict) or
                        any(not isinstance(key, str) or not isinstance(value, str)
                            for key, value in folder_sources.items())):
                    self.send_json({"ok": False, "message": "Favorite folder sources are invalid"}, 400)
                    return
                if number is None:
                    number = 1
                    while number in used_channel_numbers:
                        number += 1
                    used_channel_numbers.add(number)
                    fav["channel_number"] = number
                elif (not isinstance(number, int) or isinstance(number, bool)
                      or not 1 <= number <= 99999):
                    self.send_json({"ok": False, "message": "Favorite channel number is invalid"}, 400)
                    return
                if number is not None:
                    previous_numbers = [
                        entry.get("channel_number") for entry in data[:data.index(fav)]
                        if isinstance(entry, dict)
                    ]
                    if number in previous_numbers:
                        self.send_json(
                            {"ok": False, "message": "Favorite channel numbers must be unique"},
                            400)
                        return
                if folders is not None:
                    fav["folders"] = list(dict.fromkeys(folders))
                fav_ref = normalize_ref(fav["ref"])
                fav["ref"] = fav_ref
                fav["sources"] = list(dict.fromkeys(
                    normalized for ref in sources
                    if (normalized := normalize_ref(ref)) != fav_ref))
            migrate_favorite_data(data)
            with favorites_lock:
                ok = save_favorites(data)
            if ok:
                log.info(f"Favoriten gespeichert: {len(data)} Sender")
            self.send_json({"ok": ok, "count": len(data),
                           "message": None if ok else f"Schreiben nach {FAVORITES_FILE} fehlgeschlagen"})
            return

        if parsed.path == "/api/favorites/logo":
            try:
                name = (data.get("name") or "").strip()
                if not name:
                    self.send_json({"ok": False, "message": "Sendername fehlt"})
                    return
                url = (data.get("url") or "").strip()
                data_uri = data.get("data") or ""
                if url:
                    img_bytes = _fetch_image_bytes(url)
                elif data_uri:
                    # data:image/...;base64,<payload>  oder reines Base64
                    b64 = data_uri.split(",", 1)[1] if "," in data_uri else data_uri
                    import base64
                    img_bytes = base64.b64decode(b64)
                    if len(img_bytes) > 8 * 1024 * 1024:
                        self.send_json({"ok": False, "message": "Bild zu groß (max 8 MB)"})
                        return
                else:
                    self.send_json({"ok": False, "message": "Weder URL noch Bild angegeben"})
                    return
                convert_and_store_custom_logo(name, img_bytes, source_url=url or None)
                threading.Thread(target=apply_custom_logos_to_epg_cache, daemon=True).start()
                self.send_json({"ok": True, "logo_url": custom_logo_local_url(name)})
            except Exception as e:
                self.send_json({"ok": False, "message": str(e)})
            return

        if parsed.path == "/api/favorites/logo/reset":
            name = (data.get("name") or "").strip()
            if not name:
                self.send_json({"ok": False, "message": "Sendername fehlt"})
                return
            delete_custom_logo(name)
            threading.Thread(target=apply_custom_logos_to_epg_cache, daemon=True).start()
            self.send_json({"ok": True, "logo_url": get_logo_for_epg(name)})
            return

        if parsed.path == "/api/access-log/toggle":
            cfg = get_config()
            cfg["api_logging"] = data.get("enabled", not cfg.get("api_logging", False))
            update_config(cfg)
            log.info(f"API Logging: {'enabled' if cfg['api_logging'] else 'deenabled'}")
            self.send_json({"ok": True, "enabled": cfg["api_logging"]})
            return

        if parsed.path == "/api/access-log/clear":
            import glob
            try:
                for fp in glob.glob(f"{API_ACCESS_LOG_FILE}*"):
                    os.remove(fp)
                self.send_json({"ok": True})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)})
            return

        if parsed.path == "/api/log/level":
            level = data.get("level", "INFO").upper()
            if level not in _LOG_LEVEL_NAMES:
                self.send_json({"ok": False, "message": "Ungültiger Level"})
                return
            set_log_level(level)
            log.info(f"Log-Level geändert auf {level}")
            self.send_json({"ok": True, "level": level})
            return

        if parsed.path == "/api/record/start":
            try:
                service_ref  = data.get("ref", "")
                # Normalisierung: Underscores → Doppelpunkte (Enigma2 erwaitingt Doppelpunkte)
                if service_ref and "_" in service_ref and ":" not in service_ref:
                    service_ref = service_ref.replace("_", ":")
                title        = data.get("title", "Aufnahme")
                duration     = data.get("duration")
                profile      = data.get("profile")
                path_override= data.get("path")
                description  = data.get("description", "")
                image_url    = data.get("image_url", "")
                kind         = data.get("kind")  # "movie" | "series" | None
                episode_title= data.get("episode_title", "")
                season_override = data.get("season")   # int|None — overrides TVDB
                episode_override = data.get("episode") # int|None — overrides TVDB
                year         = data.get("year")        # int|None — for movie titles
                client_ip    = self.client_address[0]
                if not service_ref:
                    self.send_json({"ok": False, "message": "ref fehlt"})
                    return
                rec_id, filepath, receiver_id, shared, classification = start_recording(
                    service_ref, title, duration, profile,
                    path_override, description, image_url, client_ip,
                    kind=kind, episode_title=episode_title,
                    season=season_override, episode=episode_override, year=year,
                )
                self.send_json({
                    "ok": True,
                    "recording_id": rec_id,
                    "file": filepath,
                    "receiver": receiver_id,
                    "shared_tuner": shared,
                    "classification": {
                        "kind": classification.get("kind"),
                        "season": classification.get("season"),
                        "episode": classification.get("episode"),
                        "synthetic": classification.get("synthetic", False),
                    },
                })
            except Exception as e:
                self.send_json({"ok": False, "message": str(e)})
            return

        if parsed.path == "/api/record/stop":
            try:
                rec_id = data.get("recording_id", "")
                if not rec_id:
                    self.send_json({"ok": False, "message": "recording_id fehlt"})
                    return
                filepath = stop_recording(rec_id)
                self.send_json({"ok": True, "file": filepath})
            except KeyError as e:
                self.send_json({"ok": False, "message": str(e)})
            except Exception as e:
                self.send_json({"ok": False, "message": str(e)})
            return

        if parsed.path == "/api/maintenance/notify":
            try:
                nc = dict(MAINT_NOTIFY_DEFAULT)
                existing = get_config().get("maintenance_notifications", {})
                if isinstance(existing, dict):
                    nc.update(existing)
                if "enabled" in data:
                    nc["enabled"] = bool(data.get("enabled"))
                if "url" in data:
                    nc["url"] = str(data.get("url") or "").strip()
                if "method" in data:
                    nc["method"] = "GET" if str(data.get("method")).upper() == "GET" else "POST"
                if "hour" in data:
                    nc["hour"] = max(0, min(23, int(data.get("hour"))))
                if "minute" in data:
                    nc["minute"] = max(0, min(59, int(data.get("minute"))))
                if "days" in data:
                    days = data.get("days") or []
                    nc["days"] = sorted({int(d) for d in days if 0 <= int(d) <= 6})
                if "idle_mode" in data:
                    nc["idle_mode"] = "idle_only" if data.get("idle_mode") == "idle_only" else "always"
                cfg = get_config()
                cfg["maintenance_notifications"] = nc
                ok = update_config(cfg)
                self.send_json({"ok": ok, "config": get_maint_notify_config()})
            except Exception as e:
                self.send_json({"ok": False, "message": str(e)})
            return

        if parsed.path == "/api/maintenance/notify/test":
            ok, msg = send_maintenance_notification(reason="test")
            self.send_json({"ok": ok, "message": msg})
            return

        if parsed.path == "/api/receiver-alerts":
            try:
                ac = dict(RECEIVER_ALERT_DEFAULT)
                existing = get_config().get("receiver_alerts", {})
                if isinstance(existing, dict):
                    ac.update(existing)
                if "enabled" in data:
                    ac["enabled"] = bool(data.get("enabled"))
                if "after_min" in data:
                    ac["after_min"] = max(1, min(1440, int(data.get("after_min") or 10)))
                if "url" in data:
                    ac["url"] = str(data.get("url") or "").strip()
                if "method" in data:
                    ac["method"] = "GET" if str(data.get("method")).upper() == "GET" else "POST"
                cfg = get_config()
                cfg["receiver_alerts"] = ac
                ok = update_config(cfg)
                self.send_json({"ok": ok, "config": get_receiver_alert_config()})
            except Exception as e:
                self.send_json({"ok": False, "message": str(e)})
            return

        if parsed.path == "/api/receiver-alerts/test":
            rcv = next(iter(get_receivers()), None) or {"id": "test", "name": "Test"}
            ok, msg = send_receiver_alert("receiver_down", rcv, time.time(), test=True)
            self.send_json({"ok": ok, "message": msg})
            return

        if parsed.path == "/api/interfaces/check":
            if interfaces._interface_monitor is None:
                self.send_json({"ok": False, "message": "e2probe.py nicht gefunden"})
                return
            interfaces._interface_monitor.run_once()
            self.send_json({"ok": True, "interfaces": interface_snapshot()})
            return

        if parsed.path == "/api/interfaces/stream-test":
            kind = "openwebif" if data.get("kind") == "openwebif" else "plex"
            res = interface_stream_test(kind, str(data.get("ref") or ""))
            self.send_json(res)
            return

        if parsed.path == "/api/epg/schedule":
            hour = data.get("hour")
            if hour is None or not (0 <= int(hour) <= 23):
                self.send_json({"ok": False, "message": "Ungueltige Stunde"})
                return
            cfg = get_config()
            cfg["epg_schedule_hour"] = int(hour)
            ok = update_config(cfg)
            self.send_json({"ok": ok, "hour": int(hour)})
            return

        if parsed.path == "/api/restart":
            self.send_json({"ok": True, "message": "Neustart wird ausgeführt"})
            # Kurz waitingn damit Response noch gesendet wird
            def do_restart():
                time.sleep(1)
                os.execv(sys.executable, [sys.executable] + sys.argv)
            threading.Thread(target=do_restart, daemon=True).start()
            return

        if parsed.path == "/api/compression/run":
            # Manually trigger compression.
            # Body: {} → next pending file; {"paths":[...]} → those files; {"all":true} → all pending
            with _compression_lock:
                if _compression_state["current"] is not None:
                    self.send_json({"ok": False, "message": "Compression already running",
                                    "current": _compression_state["current"]})
                    return
            paths = data.get("paths") if isinstance(data, dict) else None
            do_all = bool(data.get("all")) if isinstance(data, dict) else False
            if do_all:
                paths = [p for p, _ in find_pending_compressions()]
            if paths:
                def _bg_sel():
                    compress_selected(paths, manual=True)
                threading.Thread(target=_bg_sel, daemon=True, name="manual-compress").start()
                self.send_json({"ok": True, "message": "Compression started", "count": len(paths)})
            else:
                def _bg():
                    compress_next_pending(manual=True)
                threading.Thread(target=_bg, daemon=True, name="manual-compress").start()
                self.send_json({"ok": True, "message": "Compression started", "count": 1})
            return

        if parsed.path == "/api/compression/pause":
            self.send_json({"ok": pause_compression()})
            return

        if parsed.path == "/api/compression/resume":
            self.send_json({"ok": resume_compression()})
            return

        if parsed.path == "/api/compression/cancel":
            self.send_json({"ok": cancel_compression()})
            return

        self.send_json({"ok": False, "message": "Not found"}, 404)

    def do_PUT(self):
        if not extensions.dispatch(self, "PUT", extensions.read_json_body(self)):
            self.send_json({"ok": False, "message": "Not found"}, 404)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length)) if length > 0 else {}
        except Exception:
            data = {}

        if extensions.dispatch(self, "DELETE", data if isinstance(data, dict) else {}):
            return

        if path == "/api/recordings/delete":
            # Löscht eine Aufnahme-Datei (für e2recorder)
            filepath = data.get("path", "")
            rcfg = get_recordings_config()
            base = rcfg["path"]
            if not filepath:
                self.send_json({"ok": False, "error": "path fehlt"})
                return

            # Sicherheits-Check: nur Dateien unter recordings_path löschen
            if not os.path.abspath(filepath).startswith(os.path.abspath(base)):
                self.send_json({"ok": False, "error": "Ungültiger Pfad"})
                return
            try:
                if os.path.exists(filepath):
                    os.remove(filepath)
                    # Auch .nfo löschen falls vorhanden
                    nfo = filepath.rsplit(".", 1)[0] + ".nfo"
                    if os.path.exists(nfo):
                        os.remove(nfo)
                    # Leere Verzeichnisse aufräumen
                    dirpath = os.path.dirname(filepath)
                    try:
                        if dirpath != base and not os.listdir(dirpath):
                            os.rmdir(dirpath)
                        parent = os.path.dirname(dirpath)
                        if parent != base and not os.listdir(parent):
                            os.rmdir(parent)
                    except Exception:
                        pass
                    log.info(f"Aufnahme gelöscht: {filepath}")
                    self.send_json({"ok": True, "deleted": filepath})
                else:
                    self.send_json({"ok": False, "error": "Datei nicht gefunden"})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)})
            return

        if path == "/api/folders":
            folder_id = data.get("id") if isinstance(data, dict) else None
            if folder_id == "favorites":
                self.send_json(
                    {"ok": False, "error": "The default folder cannot be deleted"}, 400)
                return
            current = get_channel_folders()
            payload = [
                {key: folder[key] for key in ("id", "name", "position")}
                for folder in current if folder["id"] != folder_id
            ]
            if len(payload) == len(current):
                self.send_json({"ok": False, "error": "Channel folder not found"}, 404)
                return
            try:
                folders = save_channel_folders(payload)
            except (OSError, ValueError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, 500)
                return
            self.send_json({"ok": True, "folders": folders})
            return

        self.send_response(404)
        self.end_headers()

    def do_GET(self):
        import time as _t
        _t0 = _t.time()
        _probe = e2probe is not None and e2probe.is_probe_request(self.headers)
        if not _probe:
            note_endpoint(classify_endpoint(self.path, "proxy"))
        try:
            self._do_GET_inner()
            _dur = int((_t.time() - _t0) * 1000)
            if not _probe:
                write_access_log("GET", self.path, self.client_address[0], 200, _dur)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Client hat Verbindung getrennt — normal, kein Fehler
        except Exception as e:
            import traceback
            _dur = int((_t.time() - _t0) * 1000)
            write_access_log("GET", self.path, self.client_address[0], 500, _dur)
            from e2proxy.accesslog import _redact_path
            safe_path = _redact_path(self.path)
            if safe_path.startswith(("/live/", "/movie/", "/series/", "/player_api.php", "/xmltv.php")):
                log.error("Xtream request failed (%s): %s", safe_path, type(e).__name__)
            else:
                log.error(f"do_GET Fehler ({safe_path}): {e}\n{traceback.format_exc()}")
            try:
                self.send_response(500)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"Internal Server Error")
            except Exception:
                pass

    def _do_GET_inner(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = urllib.parse.parse_qs(parsed.query)
        client_ip = self.client_address[0]

        from e2proxy.xtream_gateway import handle
        if handle(self, parsed):
            return

        if path == "/iptv/plexfs" or path.startswith("/iptv/plexfs/"):
            from e2proxy.iptv_vod import serve_plexfs
            serve_plexfs(self, "GET", path)
            return

        if path == "/iptv/preview":
            from e2proxy.iptv_vod import serve_preview
            serve_preview(self, params)
            return

        if path == "/api/node/iptv/exit":
            from e2proxy.iptv_route import serve_exit
            serve_exit(self, params)
            return

        if extensions.dispatch(self, "GET"):
            return

        # ── Static Pages ──────────────────────────────────
        if path in ("/", ""):
            self.send_html(build_web_ui(get_favorite_channels()))
            return

        if path == "/help":
            self.send_html(build_help_ui())
            return

        if path in ("/favorites", "/settings/senders"):
            # Channel management lives only in the IPTV workspace; old links keep working.
            self.send_response(302)
            self.send_header("Location", "/iptv?tab=channels")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path == "/epg-browser":
            self.send_html(build_epg_browser())
            return

        if path == "/iptv":
            tab = params.get("tab", ["vod"])[0]
            if not node.has_iptv() and tab not in ("channels", "logos", "rules"):
                tab = "channels"
            if tab == "channels":
                self.send_html(build_favorites_ui([]))
            elif tab == "logos":
                self.send_html(build_channel_media_ui())
            elif tab == "settings":
                self.send_html(build_settings_ui(iptv_mode=True))
            elif tab == "rules":
                self.send_html(build_media_rules_ui())
            else:
                self.send_html(build_iptv_ui())
            return

        if path == "/settings":
            self.send_html(build_settings_ui())
            return

        if path == "/refresh":
            get_channels(force_refresh=True)
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
            return

        # ── API ───────────────────────────────────────────
        # ── Pre-Zap ───────────────────────────────────────
        # Kodi ruft die Stream-URL manchmal doppelt auf.
        # Wir geben beim ersten Aufruf sofort 200 + leere Daten
        # zurück damit Kodi nicht abbricht.
        if path == "/prezap":
            ref = params.get("ref", [""])[0]
            if ref:
                # Zappt im Hintergrund vor
                rid_pre = get_free_receiver(purpose="stream")
                if rid_pre:
                    threading.Thread(
                        target=do_zap, args=(rid_pre, ref), daemon=True
                    ).start()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
            return

        # ── Short URL Routing ─────────────────────────────
        # Suche ob path einer short_url entspricht
        cfg = get_config()
        for pid, dp in cfg.get("device_profiles", {}).items():
            short = dp.get("short_url", "")
            if short and path == f"/{short}":
                proxy_host = get_proxy_host()
                proxy_port = int(cfg.get("proxy_port", 8888))
                redirect = f"http://{proxy_host}:{proxy_port}/playlist.m3u?profile={urllib.parse.quote(pid)}&list=favorites"
                self.send_response(302)
                self.send_header("Location", redirect)
                self.end_headers()
                return

        if path == "/health":
            self.send_json({"status": "ok", "channels": len(channel_cache["channels"])})
            return

        if path == "/api/version":
            self.send_json({
                "version": VERSION,
                "internal_version": INTERNAL_VERSION,
                "branch": BUILD_BRANCH,
                "build": BUILD_SEQ,
                "service": "e2proxy",
            })
            return

        if path == "/api/logs/files":
            files = []
            try:
                for fn in sorted(os.listdir(DATA_DIR), reverse=True):
                    if not (fn.startswith("e2proxy.log") and fn != "e2proxy.log" or fn == "e2proxy.log"):
                        continue
                    fp = os.path.join(DATA_DIR, fn)
                    if os.path.isfile(fp):
                        files.append({
                            "name":     fn,
                            "size":     os.path.getsize(fp),
                            "modified": datetime.fromtimestamp(os.path.getmtime(fp)).isoformat()
                        })
            except Exception as e:
                pass
            self.send_json(files)
            return

        if path == "/api/access-log":
            # Live aus File (ab "since" Timestamp falls gesetzt)
            since = params.get("since", [None])[0]
            n_param = params.get("n", ["100"])[0]
            try:
                since_f = float(since) if since else None
            except Exception:
                since_f = None
            try:
                n_int = int(n_param) if n_param != "all" else None
            except Exception:
                n_int = 100
            self.send_json({
                "ok": True,
                "enabled": is_api_logging_enabled(),
                "entries": read_access_log(n=n_int, since_unix=since_f),
                "now_unix": time.time(),
            })
            return

        if path == "/api/access-log/history":
            # Historisch: Zeitfenster in Stunden
            hours = params.get("hours", ["6"])[0]
            if hours == "all":
                since_f = None
            else:
                try:
                    since_f = time.time() - (float(hours) * 3600)
                except Exception:
                    since_f = time.time() - 6 * 3600
            entries = read_access_log(n=None, since_unix=since_f)
            self.send_json({
                "ok": True,
                "enabled": is_api_logging_enabled(),
                "hours": hours,
                "count": len(entries),
                "entries": entries,
            })
            return

        if path == "/api/interfaces":
            self.send_json(interface_snapshot())
            return

        if path == "/api/health":
            # Schneller Health-Check für e2recorder (kein EPG-Overhead)
            receivers_health = []
            health = receiver_health_snapshot()
            _isnap = interface_snapshot()
            for r in get_receivers():
                if not r.get("enabled", True):
                    continue
                locked = is_receiver_locked(r)
                state = receivers._receiver_state.get(r["id"])
                _h = health.get(r["id"], {})
                down = _h.get("down", False)
                receivers_health.append({
                    "id":     r["id"],
                    "name":   r["name"],
                    # Kein blockierender Probe: der Circuit Breaker kennt den
                    # Zustand bereits aus echten Zap-/Probe-Ergebnissen.
                    "online": not down,
                    "down":   down,
                    "fails":  _h.get("fails", 0),
                    "unreachable_sec": _h.get("unreachable_sec", 0),
                    "busy":   state is not None,
                    "locked": locked,
                    "channel": state.get("channel_name", "") if state else "",
                })
            self.send_json({
                "ok":          True,
                "version":     "2.1.0",
                "uptime_sec":  int(time.time() - START_TIME),
                "receivers":   receivers_health,
                "tuners_free": sum(1 for r in receivers_health
                                   if not r["busy"] and not r["locked"] and not r["down"]),
                # Aufnahmen dürfen zusätzlich gesperrte Receiver (Reserve) nutzen
                "tuners_free_record": sum(1 for r in receivers_health
                                          if not r["busy"] and not r["down"]),
                # Ergebnis der Schnittstellen-Probes (gecacht, kein Zusatz-Request)
                "interfaces_state": _isnap["state"],
                "interfaces_down": _isnap["down"],
                "node": {key: value for key, value in node.identity().items()
                         if key in ("id", "site", "role")},
            })
            return

        if path == "/api/status":
            rx_status = []
            health = receiver_health_snapshot()
            # Check which receivers have active recordings
            rec_by_receiver = {}
            with _active_recordings_lock:
                for rec in _active_recordings.values():
                    rid = rec.get("receiver")
                    if rid:
                        rec_by_receiver[rid] = {
                            "recording_id": rec.get("id", ""),
                            "title": rec.get("title", ""),
                            "started": rec.get("started", ""),
                        }
            for r in get_receivers():
                state = receivers._receiver_state.get(r["id"])
                _h = health.get(r["id"], {})
                rx_status.append({
                    "id": r["id"],
                    "name": r["name"],
                    "busy": state is not None,
                    "locked": is_receiver_locked(r),
                    "online": is_receiver_online(r["id"]),
                    "down": _h.get("down", False),
                    "fails": _h.get("fails", 0),
                    "unhealthy": _h.get("unhealthy", False),
                    "unreachable_sec": _h.get("unreachable_sec", 0),
                    "unreachable_since": _h.get("unreachable_since", ""),
                    "stream": stream_info_public(state),
                    "recording": rec_by_receiver.get(r["id"]),
                })
            self.send_json({"receivers": rx_status})
            return

        if path == "/api/config":
            self.send_json(get_config())
            return

        if path == "/api/switch/stats":
            g = get_switch_global()
            stats = get_switch_stats_snapshot()
            # Nach Aktivität sortiert (meiste Zaps zuerst)
            rows = []
            for ref, e in stats.items():
                z = e.get("zap", {})
                s = e.get("start", {})
                rows.append({
                    "ref": ref,
                    "name": e.get("name") or ref[:40],
                    "no_latency": e.get("no_latency"),
                    "zap_wait": e.get("zap_wait"),
                    "probesize": e.get("probesize"),
                    "nolatency_fail_streak": e.get("nolatency_fail_streak", 0),
                    "nolatency_fail_total": e.get("nolatency_fail_total", 0),
                    "zap_ok": z.get("ok", 0),
                    "zap_fail": z.get("fail", 0),
                    "zap_avg_ms": z.get("avg_ms", 0),
                    "zap_last_ms": z.get("last_ms", 0),
                    "start_ok": s.get("ok", 0),
                    "start_fail": s.get("fail", 0),
                    "start_retries": s.get("retries", 0),
                    "last_update": e.get("last_update"),
                })
            rows.sort(key=lambda r: (r["zap_ok"] + r["zap_fail"]), reverse=True)
            self.send_json({"global": g, "senders": rows})
            return

        if path == "/api/usage/stats":
            self.send_json(build_usage_report())
            return

        if path == "/api/favorites":
            self.send_json(get_favorites())
            return
        if path == "/api/folders":
            self.send_json(get_channel_folders())
            return
        if path == "/api/channels/reload":
            channels = get_channels(force_refresh=True)
            self.send_json({"ok": True, "count": len(channels)})
            return

        if path == "/api/diag":
            # Diagnose-Modus abfragen bzw. per Query-Parameter umschalten
            # (?on=1 / ?on=0). Zusätzlich der Live-Zustand aller Streams.
            want = params.get("on", [None])[0]
            if want is not None:
                cfg = get_config()
                cfg["diag_logging"] = want in ("1", "true", "on", "yes")
                update_config(cfg)
                diag_log("diag_mode", enabled=cfg["diag_logging"])
                log.info(f"Diagnose-Modus {'aktiviert' if cfg['diag_logging'] else 'deaktiviert'}")
            self.send_json({
                "ok": True,
                "enabled": diag_enabled(),
                "stall_threshold_s": DIAG_STALL_SEC,
                "sample_interval_s": DIAG_SAMPLE_SEC,
                "streams": diag_active_streams(),
            })
            return

        if path == "/api/logs":
            # Live-Abfrage aus RAM-Buffer (für laufenden Browser)
            level = params.get("level", ["INFO"])[0]
            since = params.get("since", [None])[0]
            n = params.get("n", ["100"])[0]
            components = params.get("component")
            if components and not set(components) <= (LOG_COMPONENTS | {"none"}):
                self.send_json({"ok": False, "error": "Invalid log component"}, 400)
                return
            try:
                since_f = float(since) if since else None
            except Exception:
                since_f = None
            try:
                n_int = int(n) if n != "all" else None
            except Exception:
                n_int = 100
            entries = get_log_entries(level, since=since_f, n=n_int, components=components)
            self.send_json({
                "ok": True,
                "level": level,
                "entries": entries,
                "now_unix": time.time(),
            })
            return

        if path == "/api/logs/history":
            # Historische Abfrage aus Disk-Logs (Reload-Button)
            level = params.get("level", ["INFO"])[0]
            # hours zurück (1, 6, 12, 24, 48, 120, oder "all")
            hours = params.get("hours", ["6"])[0]
            scope = params.get("scope", ["all"])[0]
            components = params.get("component")
            if scope not in ("all", "recent"):
                self.send_json({"ok": False, "error": "Invalid log history scope"}, 400)
                return
            if components and not set(components) <= (LOG_COMPONENTS | {"none"}):
                self.send_json({"ok": False, "error": "Invalid log component"}, 400)
                return
            if hours == "all":
                since_f = None
            else:
                try:
                    since_f = time.time() - (float(hours) * 3600)
                except Exception:
                    since_f = time.time() - 6 * 3600
            entries = get_log_entries_from_disk(level, since_unix=since_f, max_lines=20000,
                                                components=components,
                                                recent_bytes=1024 * 1024 if scope == "recent" else None)
            self.send_json({
                "ok": True,
                "level": level,
                "hours": hours,
                "scope": scope,
                "count": len(entries),
                "entries": entries,
            })
            return

        if path == "/api/log/level":
            # GET: aktuellen Level abfragen
            lvl_names = {10:"DEBUG", 20:"INFO", 30:"WARNING", 40:"ERROR"}
            self.send_json({"ok": True, "level": lvl_names.get(_current_display_level[0], "INFO")})
            return

        if path == "/api/epg/data":
            # Liefert EPG-Events als JSON fuer den Browser
            # Parsed den XMLTV-Cache und gibt Events pro Kanal zurueck
            try:
                import xml.etree.ElementTree as ET
                import re as _re
                xml_str = get_epg_xml()
                if not xml_str:
                    self.send_json({"ok": False, "channels": []})
                    return
                # Entferne ungueltige XML-Zeichen (Steuerzeichen ausser Tab/LF/CR)
                xml_str = _re.sub(r'[--]', '', xml_str)
                # Ersetze unescapte & die nicht Teil einer Entity sind
                xml_str = _re.sub('&(?!amp;|lt;|gt;|quot;|apos;|#[0-9]+;|#x[0-9a-fA-F]+;)', '&amp;', xml_str)
                try:
                    root = ET.fromstring(xml_str)
                except ET.ParseError as pe:
                    log.warning(f"EPG XML Parse-Fehler: {pe} — versuche Fallback")
                    xml_str = ''.join(c for c in xml_str if c in '\t\n\r' or (0x20 <= ord(c) <= 0x7e) or ord(c) > 0x7f)
                    root = ET.fromstring(xml_str)
                # Channels mit Logo
                channels = {}
                for ch in root.findall("channel"):
                    cid = ch.get("id", "")
                    name_el = ch.find("display-name")
                    icon_el = ch.find("icon")
                    channels[cid] = {
                        "id": cid,
                        "name": name_el.text if name_el is not None else cid,
                        "logo": icon_el.get("src", "") if icon_el is not None else ""
                    }
                # Events pro Kanal
                now_ts = time.time()
                day_start = now_ts - (now_ts % 86400) - 3600  # grob von jetzt - 1h
                day_end = day_start + 48 * 3600  # 48h

                events_by_channel = {}
                for prog in root.findall("programme"):
                    cid = prog.get("channel", "")
                    start_str = prog.get("start", "")
                    stop_str = prog.get("stop", "")
                    if not start_str or not stop_str:
                        continue
                    try:
                        # Parse XMLTV timestamp: "20260528130000 +0000"
                        from datetime import timezone
                        def parse_xmltv_ts(s):
                            s = s.strip()
                            if " " in s:
                                dt_part, tz_part = s.rsplit(" ", 1)
                                sign = 1 if tz_part[0] == "+" else -1
                                th, tm = int(tz_part[1:3]), int(tz_part[3:5])
                                tz_offset = sign * (th * 3600 + tm * 60)
                            else:
                                dt_part, tz_offset = s, 0
                            dt = datetime.strptime(dt_part, "%Y%m%d%H%M%S")
                            return dt.replace(tzinfo=timezone.utc).timestamp() - tz_offset
                        start_ts = parse_xmltv_ts(start_str)
                        stop_ts = parse_xmltv_ts(stop_str)
                    except Exception:
                        continue
                    if stop_ts < day_start or start_ts > day_end:
                        continue
                    title_el = prog.find("title")
                    desc_el = prog.find("desc")
                    sub_el = prog.find("sub-title")
                    ev = {
                        "start": int(start_ts),
                        "stop": int(stop_ts),
                        "title": title_el.text if title_el is not None else "",
                        "desc": desc_el.text if desc_el is not None else "",
                        "sub": sub_el.text if sub_el is not None else "",
                    }
                    events_by_channel.setdefault(cid, []).append(ev)

                # Favoriten-Reihenfolge + Namen aus Favoriten bevorzugen
                favs = load_favorites()
                fav_name = {f["ref"].rstrip("/"): f["name"] for f in favs}
                with channel_cache_lock:
                    all_ch = channel_cache.get("channels", [])
                ref_to_name = {ch["ref"].rstrip("/"): ch["name"] for ch in all_ch}
                ordered = []
                for f in favs:
                    ref = f["ref"].rstrip("/")
                    cid = ref.replace(":", "_")
                    # Channel-Objekt aufbauen — Name aus Favoriten/Cache, nicht aus XMLTV
                    best_name = (fav_name.get(ref)
                                 or ref_to_name.get(ref)
                                 or (channels[cid]["name"] if cid in channels else ref))
                    logo = channels[cid].get("logo", "") if cid in channels else get_logo_for_epg(best_name)
                    ch = {
                        "id": cid,
                        "name": best_name,
                        "logo": logo,
                        "events": sorted(events_by_channel.get(cid, []), key=lambda e: e["start"])
                    }
                    ordered.append(ch)

                self.send_json({"ok": True, "channels": ordered, "now": int(time.time())})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e), "channels": []})
            return

        if path == "/api/plex/sections":
            # Holt Plex Library Sections via Plex API
            rcfg = get_recordings_config()
            plex_url = rcfg.get("plex_url", "").rstrip("/")
            token = rcfg.get("plex_token", "")
            if not plex_url or not token:
                self.send_json({"ok": False, "error": "Plex URL und Token erforderlich"})
                return
            try:
                import urllib.request as _ur
                req = _ur.Request(
                    f"{plex_url}/library/sections?X-Plex-Token={token}",
                    headers={"Accept": "application/json", "User-Agent": "e2proxy/1.0"}
                )
                with _ur.urlopen(req, timeout=8) as r:
                    data = json.loads(r.read())
                sections = []
                for d in data.get("MediaContainer", {}).get("Directory", []):
                    sections.append({
                        "id": str(d.get("key", "")),
                        "title": d.get("title", ""),
                        "type": d.get("type", ""),
                    })
                self.send_json({"ok": True, "sections": sections})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)})
            return

        if path == "/api/plex/token":
            username = params.get("username", [None])[0]
            password = params.get("password", [None])[0]
            if not username or not password:
                self.send_json({"ok": False, "error": "username und password erforderlich"})
                return
            try:
                import urllib.request as _ur
                import urllib.parse as _up
                client_id = f"e2proxy-{get_configured_proxy_host().replace('.', '-')}"
                # Plex API v2: POST mit Form-Data (nicht Basic Auth)
                body = _up.urlencode({
                    "login": username,
                    "password": password,
                    "rememberMe": "0",
                }).encode()
                req = _ur.Request(
                    "https://plex.tv/api/v2/users/signin",
                    data=body,
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded",
                        "X-Plex-Client-Identifier": client_id,
                        "X-Plex-Product": "e2proxy",
                        "X-Plex-Version": "2.0",
                        "Accept": "application/json",
                    }
                )
                with _ur.urlopen(req, timeout=10) as r:
                    data = json.loads(r.read())
                token = data.get("authToken") or data.get("auth_token", "")
                if token:
                    log.info(f"Plex Token generiert für {username}")
                    self.send_json({"ok": True, "token": token,
                                    "username": data.get("username", username)})
                else:
                    self.send_json({"ok": False, "error": "Kein Token in Antwort"})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)})
            return

        if path == "/recording/stream":
            # Streamt eine aufgenommene Datei mit Range-Support für Browser-Seeking
            filepath = params.get("file", [""])[0]
            rcfg = get_recordings_config()
            base = os.path.abspath(rcfg["path"])
            if not filepath or not os.path.abspath(filepath).startswith(base):
                self.send_response(403)
                self.end_headers()
                return
            if not os.path.exists(filepath):
                self.send_response(404)
                self.end_headers()
                return
            file_size = os.path.getsize(filepath)
            range_header = self.headers.get("Range", "")
            start, end = 0, file_size - 1
            status = 200
            if range_header and range_header.startswith("bytes="):
                try:
                    r = range_header[6:].split("-")
                    start = int(r[0]) if r[0] else 0
                    end   = int(r[1]) if len(r) > 1 and r[1] else file_size - 1
                    end   = min(end, file_size - 1)
                    status = 206
                except Exception:
                    pass
            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.end_headers()
            try:
                with open(filepath, "rb") as f:
                    f.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = f.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        if path == "/api/tuners":
            self.send_json(get_tuner_status())
            return

        if path == "/api/record/status":
            self.send_json({"ok": True, "recordings": get_recording_status()})
            return

        if path == "/api/compression/status":
            # Returns current compression status, pending count, recent history, backlog warning
            try:
                cfg = get_compression_config()
                pending = find_pending_compressions()
                with _compression_lock:
                    current = dict(_compression_state["current"]) if _compression_state["current"] else None
                history = _load_compression_history()[-20:]  # last 20
                history.reverse()  # newest first
                self.send_json({
                    "ok": True,
                    "config": cfg,
                    "profiles": COMPRESSION_PROFILES,
                    "in_window": _is_in_window(),
                    "current": current,
                    "pending_count": len(pending),
                    "pending_size_bytes": sum(s for _, s in pending),
                    "pending_files": [{"path": p, "size": s} for p, s in pending[:50]],
                    "backlog": has_compression_backlog(),
                    "history": history,
                })
            except Exception as e:
                self.send_json({"ok": False, "message": str(e)})
            return
        
        if path == "/api/recordings":
            # Liste aller Aufnahme-Dateien auf Disk (für e2recorder)
            try:
                rcfg = get_recordings_config()
                rec_path = rcfg["path"]
                result = []
                if os.path.exists(rec_path):
                    for root_dir, dirs, files in os.walk(rec_path):
                        for fname in sorted(files):
                            if not fname.endswith((".ts", ".mkv", ".mp4")):
                                continue
                            fpath = os.path.join(root_dir, fname)
                            rel = os.path.relpath(fpath, rec_path)
                            parts = rel.split(os.sep)
                            size = os.path.getsize(fpath)
                            mtime = os.path.getmtime(fpath)
                            # Struktur: Serie / Staffel / Datei
                            series = parts[0] if len(parts) > 1 else ""
                            season = parts[1] if len(parts) > 2 else ""
                            result.append({
                                "path": fpath,
                                "relative": rel,
                                "filename": fname,
                                "series": series,
                                "season": season,
                                "size_mb": round(size / 1024 / 1024, 1),
                                "modified": datetime.fromtimestamp(mtime).isoformat(),
                            })
                self.send_json({"ok": True, "recordings": result, "base_path": rec_path})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e), "recordings": []})
            return

        if path == "/api/epg/history":
            try:
                runs = []
                if os.path.exists(EPG_RUNS_FILE):
                    with open(EPG_RUNS_FILE) as f:
                        runs = json.load(f)
                self.send_json({"ok": True, "runs": runs})
            except Exception as e:
                self.send_json({"ok": False, "runs": [], "error": str(e)})
            return

        if path == "/api/epg/status":
            with epg_run_lock:
                self.send_json({
                    "running": epg_run_state["running"],
                    "phase": epg_run_state["phase"],
                    "progress": epg_run_state["progress"],
                    "total": epg_run_state["total"],
                    "done": epg_run_state["done"],
                    "log": epg_run_state["log"][-50:],
                    "last_run": epg_run_state["last_run"],
                    "last_duration": epg_run_state["last_duration"],
                    "last_result": epg_run_state["last_result"],
                    "schedule_hour": get_epg_schedule_hour(),
                    "tmdb_total": epg_run_state["tmdb_total"],
                    "tmdb_done": epg_run_state["tmdb_done"],
                    "tmdb_items": list(epg_run_state["tmdb_items"]),
                    "tmdb_all": list(epg_run_state["tmdb_all"]),
                })
            return

        if path == "/api/epg/run":
            if epg_run_state["running"]:
                self.send_json({"ok": False, "message": "EPG-Run läuft bereits"})
            else:
                threading.Thread(target=lambda: run_epg_update("manual"), daemon=True).start()
                self.send_json({"ok": True, "message": "EPG-Run started"})
            return

        if path == "/api/plex/dvr-refresh":
            rcfg = get_recordings_config()
            if not (rcfg.get("plex_url") and rcfg.get("plex_token")):
                self.send_json({"ok": False, "message": "Plex URL/Token nicht konfiguriert"})
                return
            threading.Thread(target=_plex_dvr_refresh_guide, args=(rcfg,), daemon=True).start()
            self.send_json({"ok": True, "message": "Plex DVR guide refresh started"})
            return

        if path == "/api/logos/check":
            broken = check_favorite_logos()
            self.send_json({"ok": True, "broken": broken, "count": len(broken)})
            return

        if path == "/api/favorites/logos":
            self.send_json({"ok": True, "logos": get_favorite_logo_overview()})
            return

        if path == "/kill":
            rid = params.get("receiver", [None])[0]
            if rid and get_receiver_by_id(rid):
                kill_stream(rid)
                self.send_json({"ok": True, "message": f"Stream auf '{rid}' abgebrochen"})
            else:
                self.send_json({"ok": False, "message": f"Receiver '{rid}' nicht gefunden"})
            return

        # ── Logo Cache ────────────────────────────────────
        if path == "/logos/refresh":
            threading.Thread(target=lambda: refresh_logo_cache(force=True), daemon=True).start()
            self.send_response(302)
            self.send_header("Location", "/settings")
            self.send_header("Connection", "close")
            self.end_headers()
            return

        if path.startswith("/custom_logos/"):
            fname = path[len("/custom_logos/"):]
            if "/" in fname or ".." in fname:
                self.send_text("Not found", 404)
                return
            fpath = os.path.join(CUSTOM_LOGO_DIR, fname)
            if os.path.exists(fpath):
                with open(fpath, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_text("Not found", 404)
            return

        if path.startswith("/logos/"):
            fname = path[len("/logos/"):]
            # Sicherheit: kein path traversal
            if "/" in fname or ".." in fname:
                self.send_text("Not found", 404)
                return
            fpath = os.path.join(LOGO_CACHE_DIR, fname)
            if os.path.exists(fpath):
                with open(fpath, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_text("Not found", 404)
            return

        # ── EPG XML ───────────────────────────────────────
        if path == "/epg.xml":
            force = "refresh" in params
            xml = get_epg_xml(force_refresh=force)
            if xml:
                body = xml.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_text("EPG nicht verfügbar", 503)
            return

        # ── EPG Refresh ───────────────────────────────────
        if path == "/epg/refresh":
            threading.Thread(target=lambda: get_epg_xml(force_refresh=True), daemon=True).start()
            self.send_response(302)
            self.send_header("Location", "/settings")
            self.end_headers()
            return

        # ── HDHomeRun Emulation (Plex DVR) ───────────────
        if path == "/discover.json":
            self.send_json(build_hdhr_discover())
            return

        if path == "/lineup_status.json":
            self.send_json(build_hdhr_lineup_status())
            return

        if path == "/lineup.json":
            # Plex-spezifischer Endpoint liefert lineup mit profile=plex
            if params.get("_src", [""])[0] == "plex":
                self.send_json(build_hdhr_lineup_plex())
            else:
                self.send_json(build_hdhr_lineup())
            return

        # ── Plex-spezifische HDHomeRun Endpoints (/plex/...) ─────────
        # Eigenstaendige Endpoints fuer Plex damit Threadfin komplett
        # aus dem Spiel ist. Plex wird mit http://IP:PORT/plex konfiguriert.
        if path == "/plex/discover.json":
            disc = build_hdhr_discover()
            disc["LineupURL"] = f"http://{disc['BaseURL'].split('//')[1]}/plex/lineup.json"
            disc["BaseURL"]   = disc["BaseURL"] + "/plex"
            self.send_json(disc)
            return

        if path == "/plex/lineup_status.json":
            self.send_json(build_hdhr_lineup_status())
            return

        if path == "/plex/lineup.json":
            self.send_json(build_hdhr_lineup_plex())
            return

        if path == "/plex/device.xml":
            body = build_hdhr_device_xml().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path in ("/device.xml", "/capability"):
            body = build_hdhr_device_xml().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # ── M3U Playlist ──────────────────────────────────
        if path == "/playlist.m3u":
            profile_name = params.get("profile", [get_default_profile()])[0]
            list_type = params.get("list", ["all"])[0]
            if any(key in params for key in ("folder", "source", "provider")):
                # The folder-based Jellyfin playlist was removed in v8.0; use the Xtream gateway.
                self.send_text("Jellyfin playlists were replaced by the Xtream gateway", 410)
                return
            m3u = build_m3u(get_channels(), profile_name,
                            favorites_only=(list_type == "favorites"))
            fname = f"{profile_name.replace(' ','_')}-{list_type.replace(' ','_')}.m3u"
            body = m3u.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/x-mpegurl")
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # ── Stream ────────────────────────────────────────
        if path in ("/stream", "/stream/source"):
            if "ref" not in params and "channel" not in params:
                self.send_text("Missing: ref", 400)
                return

            from e2proxy import live_sources
            if path == "/stream/source":
                params["media_source"] = ["1"]
            # WebUI comparison: exactly this provider's channel, no alternatives.
            only = (path == "/stream" and params.get("exact") == ["1"]
                    and params.get("ref", [""])[0].startswith("iptv:"))
            if not only and live_sources.try_serve(
                    self, params, params.get("profile", [get_default_profile()])[0], client_ip):
                return
            if path == "/stream/source":
                self.send_text("Invalid exact-source request", 400)
                return

            # Hängender Consumer (z.B. Aufnahme-ffmpeg mit Disk-Stall) darf den Handler
            # nicht dauerhaft in wfile.write() blockieren — sonst bleibt der Tuner (und
            # bei Live das ref_lock) für immer belegt. Socket-Timeout → write wirft nach
            # 60s Stillstand → Handler räumt sauber auf.
            try:
                self.connection.settimeout(60)
            except Exception:
                pass

            service_ref = params["ref"][0].strip()
            from e2proxy import iptv
            role = params.get("source_role", ["stream"])[0]
            role_key = "record" if role == "record" else "stream"
            preferred_providers = {provider["id"] for provider in iptv.get_providers()
                                   if provider.get(role_key)}
            favorites = get_favorites()
            source_options = next(
                (source_refs(favorite, preferred_providers) for favorite in favorites
                 if service_ref in source_refs(favorite)), [service_ref])
            sat_fallback = None
            self.iptv_failure_status = None
            if only or (self.headers.get(peer_relay.RELAY_HEADER)
                        and service_ref.startswith("iptv:")):
                source_options = [service_ref]  # the relaying node walks the alternatives
            node_sat, node_iptv = node.has_sat(), iptv_available(self)
            for source_ref in source_options:
                if source_ref.startswith("iptv:"):
                    if not node_iptv:
                        continue
                    profile = None
                    if params.get("web_player", ["0"])[0] == "1":
                        profile_name = params.get("profile", [get_default_profile()])[0]
                        device_profile = get_device_profile(profile_name)
                        tp_name = device_profile.get("transcode_profile", "webm-sd") if device_profile else profile_name
                        profile = get_transcode_profile(tp_name)
                        if not profile:
                            self.send_text(f"Unbekanntes Profil: {profile_name}", 400)
                            return
                    if _serve_iptv_stream(self, source_ref, profile):
                        return
                else:
                    sat_fallback = source_ref
                    break
            if sat_fallback and not node_sat:
                if peer_relay.relay(self, sat_fallback,
                                    params.get("profile", [get_default_profile()])[0],
                                    params.get("name", [""])[0]):
                    return
                sat_fallback = None
                if not self.iptv_failure_status:
                    self.iptv_failure_status = 503
            if not sat_fallback:
                send_iptv_failure(self)
                return
            service_ref = sat_fallback
            profile_name = params.get("profile", [get_default_profile()])[0]
            # Channel-Name aus Cache nachschlagen (Plex übergibt keinen name Parameter)
            _ch_lookup = {ch["ref"].rstrip("/"): ch["name"] for ch in get_channels()}
            channel_name = params.get("name", [None])[0] or _ch_lookup.get(service_ref.rstrip("/"), service_ref[:30])

            dp = get_device_profile(profile_name)
            if not dp:
                # Fallback: profile als transcode profile id behandeln (legacy)
                tp = get_transcode_profile(profile_name)
                receiver_pref = "auto"
            else:
                tp_name = dp.get("transcode_profile", "webm-sd")
                tp = get_transcode_profile(tp_name)
                receiver_pref = dp.get("receiver", "auto")

            if not tp:
                self.send_text(f"Unbekanntes Profil: {profile_name}", 400)
                return

            ua = self.headers.get("User-Agent", "?")
            log.info(f"STREAM [{profile_name}] from {client_ip}: {channel_name} [{ua[:40]}]",
                     extra={"component": "sat"})
            shared_raw = bool(dp and (dp.get("shared_stream") or
                                      profile_name.casefold() == "jellyfin")
                              and tp.get("codec") == "pass")

            # Receiver wählen — preacquired hat Vorrang (Aufnahme hat ihn bereits belegt)
            #
            # Dedup-Lock NUR für Live-Anfragen (z.B. Jellyfin Probe + Stream, die fast
            # gleichzeitig denselben Sender öffnen). Aufnahmen (preacquired) sind bereits
            # über den Receiver koordiniert (jede belegt einen eigenen Tuner) und dürfen
            # Live-Zuschauer desselben Senders NICHT blockieren — sonst sperrt jede
            # laufende oder hängende VOX-Aufnahme das Live-Schauen von VOX (429).
            preacquired = params.get("preacquired", [None])[0]
            ref_lock = None
            attached_receiver = False
            if preacquired:
                rid = preacquired
                # Nicht neu acquiren, aber mitzählen: sonst gibt das finally
                # unten den Receiver der Aufnahme frei, obwohl sie weiterläuft.
                rcv_epoch = attach_receiver(rid)
                log.debug(f"Stream: Receiver '{rid}' bereits durch Aufnahme belegt — angehängt",
                          extra={"component": "sat"})
            else:
                if shared_raw:
                    with receiver_lock:
                        existing = next((
                            receiver_id
                            for receiver_id, state in receivers._receiver_state.items()
                            if isinstance(state, dict) and
                            not _receiver_locked_id(receiver_id) and
                            state.get("service_ref", "").rstrip("/") ==
                            service_ref.rstrip("/")
                        ), None)
                        if existing:
                            rid = existing
                            rcv_epoch = attach_receiver(rid, service_ref)
                            attached_receiver = rcv_epoch is not None
                if not shared_raw or not attached_receiver:
                    ref_lock = get_ref_lock(service_ref)
                    if shared_raw:
                        if not ref_lock.acquire(timeout=15):
                            self.send_text("Shared stream startup timed out", 503)
                            return
                    else:
                        if not ref_lock.acquire(blocking=False):
                            log.warning(f"Duplicate request for {service_ref} — rejected (429)",
                                        extra={"component": "sat"})
                            self.send_text("Stream für diesen Sender läuft bereits", 429)
                            return
                if shared_raw and attached_receiver:
                    pass
                else:
                    # Suchen und Belegen MÜSSEN atomar sein — sonst schnappt sich ein
                    # paralleler Request denselben "freien" Receiver.
                    acquire_kwargs = {
                        "client_ip": client_ip,
                        "service_ref": service_ref,
                        "channel_name": channel_name,
                        "user_agent": ua,
                        "profile": profile_name,
                        "transcode": {
                            "active": tp.get("codec") != "pass",
                            "codec": tp.get("codec", ""),
                            "label": tp.get("label", profile_name),
                        },
                    }
                    with receiver_lock:
                        if shared_raw:
                            existing = next((
                                receiver_id
                                for receiver_id, state in receivers._receiver_state.items()
                                if isinstance(state, dict) and
                                not _receiver_locked_id(receiver_id) and
                                state.get("service_ref", "").rstrip("/") ==
                                service_ref.rstrip("/")
                            ), None)
                            if existing:
                                rid = existing
                                rcv_epoch = attach_receiver(rid, service_ref)
                                attached_receiver = rcv_epoch is not None
                        if not attached_receiver:
                            rid = get_free_receiver(
                                receiver_pref if receiver_pref != "auto" else None,
                                purpose="stream")
                            if rid:
                                rcv_epoch = acquire_receiver(rid, **acquire_kwargs)
                    if not rid:
                        if ref_lock is not None:
                            ref_lock.release()
                        if peer_relay.relay(self, service_ref, profile_name, channel_name):
                            return
                        if shared_raw:
                            self.send_response(429)
                            self.send_header("Retry-After", "3")
                            self.end_headers()
                            self.wfile.write(
                                b"No receiver available for this channel or transponder")
                        else:
                            self.send_text("All receivers busy", 503)
                        return

            shared_subscription = None
            try:
                if preacquired:
                    zap_ok = do_zap(rid, service_ref, channel_name)
                elif attached_receiver:
                    zap_ok = True
                else:
                    # Defekter Tuner darf den Stream nicht scheitern lassen,
                    # solange ein anderer Receiver frei ist.
                    rid, rcv_epoch = zap_with_failover(
                        rid, rcv_epoch, service_ref, channel_name, acquire_kwargs,
                        preferred_id=(receiver_pref if receiver_pref != "auto" else None),
                        source="Stream")
                    zap_ok = rid is not None
                if not zap_ok:
                    self.send_text("Zap fehlgeschlagen", 502)
                    return

                # Warten bis Receiver umgeschaltet hat — pro Sender konfigurierbar
                # (globaler Default zap_wait_sec, Override im Switch-Store).
                zap_wait = (0 if attached_receiver else
                            get_switch_settings(service_ref)["zap_wait"])
                if zap_wait > 0:
                    time.sleep(zap_wait)

                if tp.get("codec") == "pass":
                    content_type = "video/mp2t"
                else:
                    _, content_type = build_ffmpeg_cmd(rid, service_ref, tp)

                # Plex DVR Segmenter braucht HTTP/1.1 + chunked encoding —
                # sonst bricht er den Stream sofort ab ("Stopping idle session").
                # Jellyfin und andere Clients bekommen normalen HTTP/1.0 Stream.
                # Erkennung: Plex verwendet profile=Threadfin.
                # chunked_http Flag im Device-Profil steuert HTTP/1.1 chunked streaming.
                # Plex DVR braucht das, Jellyfin nicht.
                # Fallback: profile_name == "Threadfin" oder "plex" fuer Abwaertskompatibilitaet.
                use_chunked = (
                    dp.get("chunked_http", False) if dp else False
                ) or profile_name.lower() in ("threadfin", "plex")

                if shared_raw:
                    try:
                        shared_subscription = open_shared_passthrough(rid, service_ref)
                    except Exception as error:
                        log.warning("Jellyfin shared stream could not start: %s",
                                    error, extra={"component": "sat"})
                        self.send_text("Receiver stream could not be opened", 502)
                        return
                    if ref_lock is not None:
                        ref_lock.release()
                        ref_lock = None

                if use_chunked:
                    self.protocol_version = "HTTP/1.1"
                    self.send_response(200)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Pragma", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.send_header("X-Content-Duration", "0")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Pragma", "no-cache")
                    self.send_header("Connection", "close")
                    self.send_header("X-Content-Duration", "0")
                    self.end_headers()

                if tp.get("codec") == "pass":
                    if shared_subscription is not None:
                        stream_shared_passthrough(
                            shared_subscription, rid, service_ref, self.wfile, use_chunked)
                    else:
                        stream_passthrough(rid, service_ref, self.wfile, use_chunked)
                else:
                    stream_transcoded(rid, service_ref, tp, self.wfile, use_chunked, channel_name)

            except ScrambledStreamError:
                log.warning(f"SCRAMBLED: {service_ref}", extra={"component": "sat"})
                # 451 zurückgeben damit Client nicht sofort neu versucht
                try:
                    self.send_error(451, "Sender verschluesselt")
                except:
                    pass
            except Exception as e:
                log.error(f"STREAM ERROR: {e}", extra={"component": "sat"})
            finally:
                close_subscription = getattr(shared_subscription, "close", None)
                if close_subscription is not None:
                    close_subscription()
                # Nutzung erfassen, BEVOR der Receiver-State verworfen wird
                # (dort stehen Startzeit und übertragene Bytes). Reine Aufnahmen
                # (preacquired = ffmpeg des Recorders) zählen nicht — nur echte
                # Streaming-Clients gehören in die Statistik.
                try:
                    _st = receivers._receiver_state.get(rid) or {}
                    _t0 = _st.get("started_ts")
                    if _t0 and not preacquired:
                        record_usage_session(
                            service_ref, channel_name, user_agent=ua,
                            client_ip=client_ip, profile=profile_name,
                            source="Streaming (/stream)", started_ts=_t0,
                            duration_sec=time.time() - _t0,
                            bytes_sent=_st.get("bytes_sent", 0))
                except Exception as _e:
                    log.debug(f"Usage-Hook (stream) fehlgeschlagen: {_e}", extra={"component": "sat"})
                # rid ist None, wenn das Failover auf allen Tunern scheiterte —
                # dann sind sie dort bereits freigegeben.
                if rid:
                    release_receiver(rid, epoch=rcv_epoch)
                if ref_lock is not None:
                    ref_lock.release()
            return

        self.send_text("Not found", 404)
