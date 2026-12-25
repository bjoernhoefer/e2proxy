"""Execute a bounded, precomputed live-source plan without hidden fallbacks."""
import ipaddress
import time

from e2proxy import config, node, peer_relay, receivers, source_policy, streaming
from e2proxy.favorites import normalize_ref
from e2proxy.logs import log
from e2proxy.switching import get_switch_settings

START_BUDGET = 90


def try_serve(handler, params, profile, client_ip):
    """Handle logical channels, configured policies and authenticated exact relays."""
    from e2proxy import unified_channels

    exact = params.get("media_source") == ["1"]
    if not exact and ("preacquired" in params or params.get("source_role") == ["record"]):
        return False
    value = params.get("channel", params.get("ref", [""]))[0]
    if exact:
        if not (node.authorized(handler.headers)
                and handler.headers.get(peer_relay.RELAY_HEADER)):
            handler.send_text("Authenticated source relay required", 403)
            return True
        candidate = {"ref": normalize_ref(value), "node_id": node.settings()["id"],
                     "receiver": params.get("receiver", [""])[0]}
        favorite = {"ref": candidate["ref"], "name": params.get("name", [""])[0]}
        candidates, error = [candidate], ""
        original = handler.headers.get(peer_relay.CLIENT_HEADER, "")
        if original:
            try:
                ipaddress.ip_address(original)
            except ValueError:
                handler.send_text("Invalid relayed client address", 400)
                return True
        client_ip = original or client_ip
    else:
        favorite = unified_channels.find_channel(value)
        if not source_policy.configured() and "channel" not in params:
            return False
        if favorite is None:
            if "channel" in params:
                handler.send_text("Channel not found", 404)
                return True
            favorite = {"ref": normalize_ref(value), "name": params.get("name", [""])[0]}
        plan = source_policy.resolve(favorite, profile, client_ip)
        candidates, error = plan["candidates"], plan["error"]
    if error:
        log.warning("Live source policy refused %s: %s", favorite.get("channel_id", ""), error)
        handler.send_text(error, 503)
        return True
    from e2proxy.http_proxy import _note_iptv_failure, _serve_iptv_stream, send_iptv_failure

    deadline = time.monotonic() + START_BUDGET
    handler.iptv_failure_status = None
    for candidate in candidates:
        if time.monotonic() >= deadline:
            _note_iptv_failure(handler, 503, "Live source startup budget exhausted")
            break
        ref = candidate["ref"]
        owner = candidate.get("node_id", "")
        if owner and owner != node.settings()["id"]:
            if exact:
                continue
            outcome, status = peer_relay.relay_source(
                handler, candidate, profile, favorite.get("name", ""),
                web_player=params.get("web_player") == ["1"])
            if outcome == peer_relay.SERVED:
                return True
            _note_iptv_failure(handler, status or 503, "Selected source node unavailable")
        elif ref.startswith("iptv:"):
            tp = None
            if params.get("web_player") == ["1"]:
                device = config.get_device_profile(profile) or {}
                tp = config.get_transcode_profile(device.get("transcode_profile", profile))
                if not tp:
                    handler.send_text("Unknown playback profile", 400)
                    return True
            address = handler.client_address
            handler.client_address = (client_ip, address[1])
            try:
                served = _serve_iptv_stream(handler, ref, tp)
            finally:
                handler.client_address = address
            if served:
                return True
        else:
            if _serve_sat(handler, candidate, profile, favorite.get("name", ""), client_ip):
                return True
    send_iptv_failure(handler, "No allowed live source is available")
    return True


class _SatMeter:
    def __init__(self, ref, name, client_ip, profile):
        self.ref, self.name, self.client_ip, self.profile = ref, name, client_ip, profile
        self.started = None
        self.bytes = 0

    def add(self, size):
        if self.started is None:
            self.started = time.time()
        self.bytes += size

    def book(self, handler, key, name, profile):
        if self.started is None:
            return
        from e2proxy.http_proxy import _is_recording
        from e2proxy.usage import record_usage_session

        if not _is_recording(handler):
            record_usage_session(
                self.ref, self.name, client_ip=self.client_ip, profile=self.profile,
                user_agent=handler.headers.get("User-Agent", ""),
                source="Streaming (unified SAT)", started_ts=self.started,
                duration_sec=time.time() - self.started, bytes_sent=self.bytes)


def _serve_sat(handler, candidate, profile, name, client_ip):
    from e2proxy.http_proxy import _note_iptv_failure, _SubscriptionReader, _transcode_iptv_stream
    from e2proxy import stream_share

    if not node.has_sat():
        _note_iptv_failure(handler, 503, "Selected node cannot tune SAT")
        return False
    ref = candidate["ref"]
    device = config.get_device_profile(profile) or {}
    tp = config.get_transcode_profile(device.get("transcode_profile", profile))
    if not tp:
        _note_iptv_failure(handler, 502, "Unknown playback profile")
        return False
    selected = candidate.get("receiver", "")
    available = [r for r in config.get_receivers() if config.is_receiver_usable(r)]
    if selected:
        available = [r for r in available if r["id"] == selected]
    allowed = {r["id"] for r in available}
    excluded = {r["id"] for r in config.get_receivers()} - allowed
    lock = receivers.get_ref_lock(ref)
    if not lock.acquire(timeout=15):
        _note_iptv_failure(handler, 503, "SAT source startup busy")
        return False
    rid, epoch, subscription = None, None, None
    meter = _SatMeter(ref, name or ref, client_ip, profile)
    kwargs = {"client_ip": client_ip, "service_ref": ref, "channel_name": name,
              "user_agent": handler.headers.get("User-Agent", ""), "profile": profile,
              "transcode": {"active": tp.get("codec") != "pass", "codec": tp.get("codec", ""),
                            "label": tp.get("label", profile)}}
    try:
        with receivers.receiver_lock:
            for item in available:
                state = receivers._receiver_state.get(item["id"])
                if state and normalize_ref(state.get("service_ref", "")) == normalize_ref(ref):
                    rid = item["id"]
                    epoch = receivers.attach_receiver(rid, ref)
                    break
            shared = epoch is not None
            if not shared:
                rid = receivers.get_free_receiver(
                    selected or device.get("receiver"), exclude=excluded, purpose="stream")
                if rid:
                    epoch = receivers.acquire_receiver(rid, **kwargs)
        while rid and not shared:
            if receivers.do_zap(rid, ref, name):
                wait = get_switch_settings(ref)["zap_wait"]
                if wait > 0:
                    time.sleep(wait)
                break
            excluded.add(rid)
            receivers.release_receiver(rid, epoch=epoch)
            rid, epoch = None, None
            with receivers.receiver_lock:
                rid = receivers.get_free_receiver(
                    selected or device.get("receiver"), exclude=excluded, purpose="stream")
                if rid:
                    epoch = receivers.acquire_receiver(rid, **kwargs)
        if not rid:
            _note_iptv_failure(handler, 503, "Selected SAT source is busy or unavailable")
            return False
        try:
            subscription = streaming.open_shared_passthrough(rid, ref)
        except (OSError, stream_share.SharedStreamError) as error:
            log.warning("SAT source could not start: %s", type(error).__name__)
            _note_iptv_failure(handler, 502, "Selected SAT stream could not start")
            return False
    finally:
        lock.release()
        if subscription is None and rid:
            receivers.release_receiver(rid, epoch=epoch)
    try:
        if tp.get("codec") != "pass":
            return _transcode_iptv_stream(
                handler, _SubscriptionReader(subscription), tp, "sat", meter=meter)
        chunked = bool(device.get("chunked_http")) or profile.lower() in ("plex", "threadfin")
        handler.send_response(200)
        handler.send_header("Content-Type", "video/mp2t")
        handler.send_header("Cache-Control", "no-cache, no-store")
        if chunked:
            handler.send_header("Transfer-Encoding", "chunked")
        else:
            handler.send_header("Connection", "close")
        handler.end_headers()
        for chunk in subscription:
            if chunked:
                streaming.write_chunked(handler.wfile, chunk)
            else:
                handler.wfile.write(chunk)
            meter.add(len(chunk))
    except (OSError, stream_share.SharedStreamError) as error:
        log.info("Unified SAT delivery ended: %s", type(error).__name__)
    finally:
        subscription.close()
        meter.book(handler, "sat", name, tp)
        receivers.release_receiver(rid, epoch=epoch)
    return True
