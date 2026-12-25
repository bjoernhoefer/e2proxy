import io
import threading

from e2proxy import live_sources, peer_relay


class Handler:
    def __init__(self, headers=None):
        self.headers = headers or {}
        self.client_address = ("192.0.2.10", 1234)
        self.path = "/stream?profile=jellyfin"
        self.wfile = io.BytesIO()
        self.status = None

    def send_text(self, text, status=200):
        self.status = status
        self.wfile.write(text.encode())

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        pass

    def end_headers(self):
        pass


def _plan(monkeypatch, candidates, error=""):
    from e2proxy import source_policy, unified_channels

    favorite = {"channel_id": "ard", "ref": "iptv:a:1", "name": "ARD"}
    monkeypatch.setattr(unified_channels, "find_channel", lambda value: favorite)
    monkeypatch.setattr(source_policy, "configured", lambda: True)
    monkeypatch.setattr(source_policy, "resolve", lambda *args: {
        "candidates": candidates, "error": error, "policy_id": "test"})
    monkeypatch.setattr(live_sources.node, "settings", lambda: {"id": "wien"})


def test_live_attempts_local_sat_peer_sat_then_iptv(monkeypatch):
    from e2proxy import http_proxy

    candidates = [{"ref": "sat:wien", "node_id": "wien"},
                  {"ref": "sat:porto", "node_id": "porto"},
                  {"ref": "iptv:a:1", "node_id": ""}]
    _plan(monkeypatch, candidates)
    attempts = []
    monkeypatch.setattr(live_sources, "_serve_sat",
                        lambda handler, candidate, *args: attempts.append(candidate["ref"]) or False)
    monkeypatch.setattr(peer_relay, "relay_source", lambda handler, candidate, *args, **kwargs:
                        (attempts.append(candidate["ref"]) or peer_relay.REFUSED, 503))
    monkeypatch.setattr(http_proxy, "_serve_iptv_stream",
                        lambda handler, ref, profile: attempts.append(ref) or True)
    handler = Handler()
    assert live_sources.try_serve(handler, {"channel": ["ard"]}, "standard", "192.0.2.10")
    assert attempts == ["sat:wien", "sat:porto", "iptv:a:1"]
    assert handler.status is None


def test_empty_iptv_only_plan_never_calls_sat(monkeypatch):
    _plan(monkeypatch, [], "No allowed source")
    monkeypatch.setattr(live_sources, "_serve_sat", lambda *args: (_ for _ in ()).throw(
        AssertionError("SAT must not be attempted")))
    handler = Handler()
    assert live_sources.try_serve(handler, {"channel": ["ard"]}, "jellyfin", "192.0.2.10")
    assert handler.status == 503
    assert handler.wfile.getvalue() == b"No allowed source"


def test_exact_source_rejects_forged_relay(monkeypatch):
    monkeypatch.setattr(live_sources.node, "authorized", lambda headers: False)
    handler = Handler({peer_relay.RELAY_HEADER: "other", peer_relay.CLIENT_HEADER: "192.0.2.20"})
    assert live_sources.try_serve(
        handler, {"ref": ["1:0:1:1:"], "media_source": ["1"]}, "pass", "192.0.2.10")
    assert handler.status == 403


def test_exact_source_skips_second_policy_and_uses_only_local_node(monkeypatch):
    from e2proxy import source_policy

    monkeypatch.setattr(live_sources.node, "authorized", lambda headers: True)
    monkeypatch.setattr(live_sources.node, "settings", lambda: {"id": "porto"})
    monkeypatch.setattr(source_policy, "resolve", lambda *args: (_ for _ in ()).throw(
        AssertionError("An exact relay must not resolve another plan")))
    attempted = []
    monkeypatch.setattr(live_sources, "_serve_sat",
                        lambda handler, candidate, profile, name, ip:
                        attempted.append((candidate, ip)) or True)
    handler = Handler({peer_relay.RELAY_HEADER: "wien", peer_relay.CLIENT_HEADER: "192.0.2.20"})
    assert live_sources.try_serve(
        handler, {"ref": ["1:0:1:1:"], "media_source": ["1"], "receiver": ["rx2"]},
        "pass", "192.0.2.10")
    assert attempted == [({"ref": "1:0:1:1:", "node_id": "porto", "receiver": "rx2"},
                          "192.0.2.20")]


def test_preacquired_recording_keeps_legacy_path():
    assert not live_sources.try_serve(
        Handler(), {"ref": ["1:0:1:1:"], "preacquired": ["rx1"]}, "pass", "192.0.2.10")


def test_failed_sat_open_releases_exact_receiver(monkeypatch):
    from e2proxy import config, receivers

    monkeypatch.setattr(live_sources.node, "has_sat", lambda: True)
    monkeypatch.setattr(config, "get_device_profile", lambda name: {})
    monkeypatch.setattr(config, "get_transcode_profile", lambda name: {"codec": "pass"})
    monkeypatch.setattr(config, "get_receivers",
                        lambda: [{"id": "rx1", "enabled": True}, {"id": "rx2", "enabled": True}])
    monkeypatch.setattr(config, "is_receiver_usable", lambda r: True)
    monkeypatch.setattr(receivers, "_receiver_state", {})
    lock = threading.Lock()
    monkeypatch.setattr(receivers, "get_ref_lock", lambda ref: lock)
    attempts = []
    monkeypatch.setattr(receivers, "get_free_receiver", lambda preferred, **kwargs:
                        attempts.append((preferred, kwargs["exclude"])) or "rx2")
    monkeypatch.setattr(receivers, "acquire_receiver", lambda *args, **kwargs: 42)
    monkeypatch.setattr(receivers, "do_zap", lambda *args: True)
    monkeypatch.setattr(live_sources, "get_switch_settings", lambda ref: {"zap_wait": 0})
    monkeypatch.setattr(live_sources.streaming, "open_shared_passthrough",
                        lambda *args: (_ for _ in ()).throw(OSError("synthetic upstream failure")))
    releases = []
    monkeypatch.setattr(receivers, "release_receiver",
                        lambda rid, epoch: releases.append((rid, epoch)))
    assert not live_sources._serve_sat(
        Handler(), {"ref": "1:0:1:1:", "receiver": "rx2"}, "pass", "ARD", "192.0.2.10")
    assert attempts == [("rx2", {"rx1"})]
    assert releases == [("rx2", 42)]
    assert not lock.locked()


def test_targeted_peer_does_not_probe_other_peers(monkeypatch):
    monkeypatch.setattr(peer_relay.node, "settings", lambda: {
        "id": "wien", "peers": [{"id": "other", "url": "http://other.invalid"},
                                {"id": "porto", "url": "http://porto.invalid"}]})
    monkeypatch.setattr(peer_relay.node, "token", lambda: "secret")
    probed = []
    monkeypatch.setattr(peer_relay.node, "_check_peer", lambda peer, secret:
                        probed.append(peer["id"]) or {
                            "status": "ok", "role": "both",
                            "capabilities": [peer_relay.node.MEDIA_SOURCE_CAPABILITY]})
    monkeypatch.setattr(peer_relay, "_roles", {})
    called = []

    class Response:
        status = 503

    class Connection:
        def close(self):
            called.append("closed")

    def open_stream(peer, secret, query, client):
        called.append((peer["id"], query))
        return Connection(), Response()

    monkeypatch.setattr(peer_relay, "_open_stream", open_stream)
    outcome, status = peer_relay.relay_source(
        Handler(), {"node_id": "porto", "ref": "1:0:1:1:", "receiver": "rx2"}, "pass", "ARD")
    assert (outcome, status) == (peer_relay.REFUSED, 503)
    assert probed == ["porto"]
    assert called == [("porto", {"ref": "1:0:1:1:", "profile": "pass",
                                "media_source": "1", "name": "ARD", "receiver": "rx2"}), "closed"]
