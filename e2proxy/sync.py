"""Leaderless configuration sync between e2proxy nodes (opt-in, pull-only anti-entropy).

Inert unless ``node.json`` has ``sync: true`` *and* a peer token *and* at least one peer:
no state file, no thread, the peer endpoint answers 404.

Every shared item (a favorite, a bouquet, a profile, a logo, an IPTV provider, …) carries
a version vector ``c`` ({node: counter}) for causality and a hybrid logical clock stamp
``v`` = [ms, node] for the deterministic winner of concurrent edits. Local changes are
found by hashing each domain's export every tick (no write path is instrumented); remote
changes are pulled from every peer and written through the owning module's save
functions. The loser of a concurrent edit lands in a bounded conflict log.
"""
import hashlib
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from e2proxy import extensions, iptv, node
from e2proxy.logs import log

FORMAT = 1
INTERVAL = 30
PEER_TIMEOUT = 5
SCAN_MIN_AGE = 5
MAX_DOC_BYTES = 8 * 1024 * 1024
MAX_ITEM_BYTES = 256 * 1024
MAX_BLOB_BYTES = 1024 * 1024
MAX_ITEMS = 20000
MAX_ID_LEN = 512
MAX_VECTOR = 64
MAX_CONFLICTS = 50
MAX_CONFLICT_VALUE = 1000
TOMBSTONE_TTL_MS = 90 * 86400 * 1000
MAX_FUTURE_MS = 7 * 86400 * 1000
ORDER = "__order__"
ALL_ROLES = ("sat", "iptv", "both")
IPTV_ROLES = ("iptv", "both")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


@dataclass
class Domain:
    """A group of shared items owned by one module.

    ``export()`` returns {item_id: json_value}; ``apply(changes, fetch_blob)`` writes
    {item_id: value or None (delete)} through the module's save functions and returns the
    ids it could not apply. ``local(item_id)`` marks items that this node never shares.
    """
    name: str
    export: Callable[[], dict]
    apply: Callable[[dict, Callable[[str], bytes]], object]
    roles: tuple = ALL_ROLES
    secret: bool = False
    local: Callable[[str], bool] | None = None
    blob: Callable[[str], bytes | None] | None = None
    # Both nodes joined with differing data: (item, local, remote) → (merged, something lost) or
    # None. Must be commutative, associative and idempotent so that all nodes converge.
    join: Callable[[str, dict, dict], tuple | None] | None = None
    # Concurrent edits: (item, winner, loser) → merged value (None = delete), or
    # NotImplemented to keep the winner. Must be commutative so both nodes converge.
    merge: Callable[[str, dict | None, dict | None], object] | None = None

    def is_local(self, item_id):
        return bool(self.local and self.local(item_id))


def item_hash(value):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def compare(local, remote):
    """Causal relation of two version vectors: equal, before (local < remote), after, concurrent."""
    keys = set(local) | set(remote)
    less = any(local.get(k, 0) < remote.get(k, 0) for k in keys)
    more = any(local.get(k, 0) > remote.get(k, 0) for k in keys)
    if less and more:
        return "concurrent"
    return "before" if less else "after" if more else "equal"


def _merge_vectors(a, b):
    return {k: max(a.get(k, 0), b.get(k, 0)) for k in set(a) | set(b)}


def _rank(entry):
    return (entry["v"][0], entry["v"][1], entry.get("h") or "")


class SyncError(Exception):
    pass


class Engine:
    """Sync state machine of one node; I/O (domains, clock, backup, state path) is injected."""

    def __init__(self, node_id, role, domains, state_path, *, mode="join",
                 clock=time.time, backup=None):
        self.node_id, self.role, self.mode = node_id, role, mode
        self.domains = list(domains)
        self.path, self.clock, self.backup = state_path, clock, backup
        self.lock = threading.RLock()
        self.values = {}
        self.last_scan = 0.0
        self._docs = {}
        self.state = self._load()

    # ── persistence ──────────────────────────────────────────
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as file:
                state = json.load(file)
            if isinstance(state, dict) and state.get("format") == FORMAT and isinstance(state.get("items"), dict):
                state.setdefault("conflicts", [])
                return state
            raise ValueError("unknown format")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, UnicodeError) as error:
            bad = f"{self.path}.corrupt-{int(self.clock())}"
            log.error("Sync state unreadable (%s), moved to %s – node joins again", error, bad)
            try:
                os.replace(self.path, bad)
            except OSError:
                pass
            self.mode = "join"
        return {"format": FORMAT, "hlc": 0, "mode": self.mode, "created": int(self.clock()),
                "backup_done": self.mode != "join", "items": {}, "conflicts": []}

    def save(self):
        directory = os.path.dirname(self.path)
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".sync-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                os.fchmod(file.fileno(), 0o600)
                json.dump(self.state, file, ensure_ascii=False, separators=(",", ":"))
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    # ── clock ────────────────────────────────────────────────
    def _now_ms(self):
        return int(self.clock() * 1000)

    def stamp(self):
        ms = max(self._now_ms(), self.state["hlc"] + 1)
        self.state["hlc"] = ms
        return [ms, self.node_id]

    def observe(self, ms):
        self.state["hlc"] = max(self.state["hlc"], ms)

    # ── local side ───────────────────────────────────────────
    def active(self, role=None):
        role = role or self.role
        return [d for d in self.domains if role in d.roles]

    def _init_domain(self, domain, values, mode):
        items = {}
        for item_id, value in values.items():
            if domain.is_local(item_id):
                continue
            if mode == "seed":
                items[item_id] = {"v": self.stamp(), "c": {self.node_id: 1}, "h": item_hash(value)}
            else:
                items[item_id] = {"v": [0, self.node_id], "c": {}, "h": item_hash(value)}
        self.state["items"][domain.name] = items

    def scan(self):
        """Version local changes since the last scan; True when something changed."""
        with self.lock:
            changed = False
            first = not self.state["items"]
            for domain in self.active():
                try:
                    values = domain.export()
                    if not isinstance(values, dict):
                        raise ValueError("export is not a mapping")
                except Exception as error:  # never tombstone data we could not read
                    log.warning("Sync export of %s failed: %s", domain.name, error)
                    continue
                self.values[domain.name] = values
                if domain.name not in self.state["items"]:
                    # A domain seen for the first time joins (existing cluster data wins),
                    # except on the very first enable in seed mode.
                    self._init_domain(domain, values, self.mode if first else "join")
                    if not first:
                        self.state["backup_done"] = False
                    changed = True
                    continue
                items = self.state["items"][domain.name]
                for item_id, value in values.items():
                    if domain.is_local(item_id):
                        continue
                    digest = item_hash(value)
                    entry = items.get(item_id)
                    if entry is None or entry["h"] != digest:
                        vector = dict(entry["c"]) if entry else {}
                        vector[self.node_id] = vector.get(self.node_id, 0) + 1
                        items[item_id] = {"v": self.stamp(), "c": vector, "h": digest}
                        changed = True
                for item_id, entry in items.items():
                    if entry["h"] is not None and item_id not in values and not domain.is_local(item_id):
                        vector = dict(entry["c"])
                        vector[self.node_id] = vector.get(self.node_id, 0) + 1
                        items[item_id] = {"v": self.stamp(), "c": vector, "h": None}
                        changed = True
            changed = self._prune() or changed
            self.last_scan = time.monotonic()
            if changed or first:
                self._docs.clear()
                self.save()
            return changed

    def _prune(self):
        limit = self._now_ms() - TOMBSTONE_TTL_MS
        pruned = False
        for items in self.state["items"].values():
            for item_id in [i for i, e in items.items() if e["h"] is None and e["v"][0] < limit]:
                del items[item_id]
                pruned = True
        return pruned

    # ── serving ──────────────────────────────────────────────
    def document(self, role):
        """Encoded state for a peer of ``role`` and its ETag (secret domains only for IPTV roles)."""
        if self.lock.acquire(blocking=False):
            try:
                if not self.values or time.monotonic() - self.last_scan >= SCAN_MIN_AGE:
                    self.scan()
                key = tuple(d.name for d in self.active() if role in d.roles)
                if key not in self._docs:
                    self._docs[key] = self._encode(key)
            finally:
                self.lock.release()
        else:  # a merge is running: serve the last snapshot rather than block the peer
            key = tuple(d.name for d in self.active() if role in d.roles)
        cached = self._docs.get(key)
        if cached is None:
            with self.lock:
                cached = self._docs.setdefault(key, self._encode(key))
        return cached

    def _encode(self, names):
        domains = {}
        for domain in self.domains:
            if domain.name not in names:
                continue
            values = self.values.get(domain.name, {})
            out = {}
            for item_id, entry in self.state["items"].get(domain.name, {}).items():
                if domain.is_local(item_id):
                    continue
                if entry["h"] is None:
                    out[item_id] = {"v": entry["v"], "c": entry["c"], "d": None}
                elif item_id in values:
                    out[item_id] = {"v": entry["v"], "c": entry["c"], "d": values[item_id]}
            domains[domain.name] = out
        body = json.dumps({"format": FORMAT, "node": self.node_id, "domains": domains},
                          ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return body, '"' + hashlib.sha256(body).hexdigest()[:32] + '"'

    # ── receiving ────────────────────────────────────────────
    def validate(self, doc, peer_id=None):
        """Strictly validate a peer document; returns (domains, rejected_count) or raises ValueError."""
        if not isinstance(doc, dict) or doc.get("format") != FORMAT:
            raise ValueError("unsupported sync format")
        sender = doc.get("node")
        if not isinstance(sender, str) or not _SLUG.fullmatch(sender) or (peer_id and sender != peer_id):
            raise ValueError("node id mismatch")
        domains = doc.get("domains")
        if not isinstance(domains, dict):
            raise ValueError("invalid domains")
        known = {d.name for d in self.domains}
        limit = self._now_ms() + MAX_FUTURE_MS
        clean, rejected = {}, 0
        for name, items in domains.items():
            if name not in known:
                continue
            if not isinstance(items, dict) or len(items) > MAX_ITEMS:
                raise ValueError(f"invalid domain {name}")
            good = {}
            for item_id, entry in items.items():
                if self._valid_entry(item_id, entry, limit):
                    good[item_id] = entry
                else:
                    rejected += 1
            clean[name] = good
        return clean, rejected

    @staticmethod
    def _valid_entry(item_id, entry, limit):
        if (not isinstance(item_id, str) or not 0 < len(item_id) <= MAX_ID_LEN
                or any(ord(ch) < 32 for ch in item_id) or not isinstance(entry, dict)):
            return False
        stamp, vector = entry.get("v"), entry.get("c")
        if (not isinstance(stamp, list) or len(stamp) != 2 or type(stamp[0]) is not int
                or not 0 <= stamp[0] <= limit or not isinstance(stamp[1], str)
                or not _SLUG.fullmatch(stamp[1])):
            return False
        if (not isinstance(vector, dict) or len(vector) > MAX_VECTOR
                or any(not _SLUG.fullmatch(k) or type(n) is not int or not 0 < n < 2 ** 53
                       for k, n in vector.items())):
            return False
        if "d" not in entry:
            return False
        if entry["d"] is not None and len(json.dumps(entry["d"], ensure_ascii=False)) > MAX_ITEM_BYTES:
            return False
        return True

    def merge(self, peer_id, doc, fetch_blob=None):
        """Merge a peer document. Returns {"applied", "rejected", "failed", "conflicts"}."""
        domains, rejected = self.validate(doc, peer_id)
        stats = {"applied": 0, "rejected": rejected, "failed": 0, "conflicts": 0}
        with self.lock:
            self.scan()  # version pending local edits before anything is overwritten
            dirty = False
            try:
                for domain in self.active():
                    remote = domains.get(domain.name)
                    if remote:
                        dirty = self._merge_domain(domain, remote, fetch_blob, stats) or dirty
            finally:
                if dirty:
                    self._docs.clear()
                    self.save()
        return stats

    def _merge_domain(self, domain, remote, fetch_blob, stats):
        items = self.state["items"].setdefault(domain.name, {})
        values = self.values.get(domain.name, {})
        changes, pending, dirty = {}, {}, False
        for item_id, entry in remote.items():
            if domain.is_local(item_id):
                continue
            self.observe(entry["v"][0])
            value = entry["d"]
            incoming = {"v": list(entry["v"]), "c": dict(entry["c"]),
                        "h": None if value is None else item_hash(value)}
            local = items.get(item_id)
            if local is None:
                if value is None:
                    items[item_id] = incoming
                    dirty = True
                else:
                    changes[item_id], pending[item_id] = value, incoming
                continue
            relation = compare(local["c"], incoming["c"])
            if relation == "after":
                continue
            if local["h"] == incoming["h"]:
                best = max(local, incoming, key=_rank)
                merged = {"v": list(best["v"]), "c": _merge_vectors(local["c"], incoming["c"]),
                          "h": local["h"]}
                if merged != local:
                    items[item_id] = merged
                    dirty = True
                continue
            if relation == "before":
                changes[item_id], pending[item_id] = value, incoming
                continue
            if relation == "equal" and local["c"]:
                # Same history, different bytes: only a module's normalisation differs.
                # Keep the local form; re-applying would loop.
                continue
            if relation == "equal" and domain.join and value is not None and item_id in values:
                joined = domain.join(item_id, values[item_id], value)
                if joined:
                    merged, lossy = joined
                    best = max(local, incoming, key=_rank)
                    entry = {"v": list(best["v"]), "c": {}, "h": item_hash(merged)}
                    if entry["h"] != local["h"]:
                        if lossy:
                            self._conflict(domain, item_id, loser=local, loser_value=values[item_id],
                                           winner=incoming)
                            stats["conflicts"] += 1
                        changes[item_id], pending[item_id] = merged, entry
                    elif entry != local:
                        items[item_id] = entry
                        dirty = True
                    continue
            # concurrent edits (or two nodes that both joined with differing data)
            vector = _merge_vectors(local["c"], incoming["c"])
            if domain.merge and (local["h"] is None or item_id in values):
                local_value = None if local["h"] is None else values[item_id]
                remote_wins = _rank(incoming) > _rank(local)
                winner, loser = (value, local_value) if remote_wins else (local_value, value)
                merged = domain.merge(item_id, winner, loser)
                if merged is not NotImplemented:
                    best = max(local, incoming, key=_rank)
                    entry = {"v": list(best["v"]), "c": vector,
                             "h": None if merged is None else item_hash(merged)}
                    if entry["h"] == local["h"]:
                        items[item_id] = entry
                    else:
                        self._conflict(domain, item_id, loser=local, loser_value=local_value,
                                       winner=incoming)
                        changes[item_id], pending[item_id] = merged, entry
                    stats["conflicts"] += 1
                    dirty = True
                    continue
            if _rank(incoming) > _rank(local):
                self._conflict(domain, item_id, loser=local, loser_value=values.get(item_id),
                               winner=incoming)
                changes[item_id], pending[item_id] = value, {**incoming, "c": vector}
            else:
                self._conflict(domain, item_id, loser=incoming, loser_value=value, winner=local)
                items[item_id] = {**local, "c": vector}
            stats["conflicts"] += 1
            dirty = True
        if not changes:
            return dirty
        if not self.state.get("backup_done"):
            if self.backup:
                try:
                    self.backup()
                except Exception as error:
                    raise SyncError(f"backup before first sync failed: {error}") from error
            self.state["backup_done"] = True
            dirty = True
        try:
            failed = set(domain.apply(changes, lambda item_id: fetch_blob(domain.name, item_id)
                                      if fetch_blob else None) or ())
        except Exception as error:
            log.warning("Sync apply of %s failed: %s", domain.name, error)
            failed = set(changes)
        try:
            values = domain.export()
            self.values[domain.name] = values
        except Exception as error:
            log.warning("Sync re-export of %s failed: %s", domain.name, error)
            stats["failed"] += len(changes)
            return True
        for item_id, incoming in pending.items():
            if item_id in failed:
                stats["failed"] += 1
                continue
            # Store the hash of what was actually written under the remote version, so a
            # module's normalisation never creates a new version (no ping-pong).
            incoming["h"] = item_hash(values[item_id]) if item_id in values else None
            items[item_id] = incoming
            stats["applied"] += 1
        return True

    def _conflict(self, domain, item_id, loser, loser_value, winner):
        if domain.secret or loser_value is None:
            summary = None if domain.secret else "(deleted)"
        else:
            summary = json.dumps(loser_value, ensure_ascii=False, sort_keys=True)
            if len(summary) > MAX_CONFLICT_VALUE:
                summary = summary[:MAX_CONFLICT_VALUE] + "…"
        record = {"time": int(self.clock()), "domain": domain.name, "item": item_id[:200],
                  "winner": winner["v"][1], "loser": loser["v"][1], "loser_v": loser["v"],
                  "value": summary}
        conflicts = [c for c in self.state["conflicts"]
                     if (c["domain"], c["item"], c.get("loser_v")) != (domain.name, record["item"], loser["v"])]
        conflicts.append(record)
        self.state["conflicts"] = conflicts[-MAX_CONFLICTS:]
        log.warning("Sync conflict %s/%s: %s wins over %s", domain.name, record["item"][:80],
                    record["winner"], record["loser"])

    def clear_conflicts(self):
        with self.lock:
            self.state["conflicts"] = []
            self.save()

    def counts(self):
        return {d.name: sum(1 for e in self.state["items"].get(d.name, {}).values() if e["h"] is not None)
                for d in self.active()}


# ── node wiring (only active when enabled) ───────────────────

_engine = None
_engine_lock = threading.Lock()
_thread = None
_wake = threading.Event()
_status = {"last_tick": None, "last_error": "", "peers": {}, "etags": {}, "served": {}}


def state_path():
    return os.path.join(node.DATA_DIR, "sync_state.json")


def enabled(settings=None):
    settings = settings or node.settings()
    return bool(settings.get("sync")) and bool(settings["peers"]) and bool(node.token())


def _backup():
    from e2proxy import backup
    backup.create("manual", version="pre-sync-join")


def engine():
    """The node's engine (created on first use; only call when sync is enabled)."""
    global _engine
    from e2proxy import sync_domains
    settings = node.settings()
    with _engine_lock:
        if (_engine is None or _engine.node_id != settings["id"] or _engine.role != settings["role"]
                or _engine.path != state_path()):
            _engine = Engine(settings["id"], settings["role"], sync_domains.default_domains(),
                             state_path(), mode=settings.get("sync_mode", "join"), backup=_backup)
        return _engine


def fetch_document(peer, secret, own, etag=None):
    """GET a peer's document; returns (doc or None when unchanged, etag)."""
    headers = {"Authorization": "Bearer " + secret, "User-Agent": "e2proxy-sync",
               "X-E2proxy-Node": own["id"], "X-E2proxy-Role": own["role"]}
    if etag:
        headers["If-None-Match"] = etag
    request = urllib.request.Request(peer["url"] + "/api/node/sync", headers=headers)
    try:
        with urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=PEER_TIMEOUT) as response:
            body = response.read(MAX_DOC_BYTES + 1)
            new_etag = response.headers.get("ETag") or ""
    except urllib.error.HTTPError as error:
        if error.code == 304:
            return None, etag
        raise
    if len(body) > MAX_DOC_BYTES:
        raise ValueError("document too large")
    return json.loads(body.decode("utf-8")), new_etag


def fetch_blob(peer, secret, own, domain, item_id):
    query = urllib.parse.urlencode({"domain": domain, "id": item_id})
    request = urllib.request.Request(peer["url"] + "/api/node/sync/blob?" + query, headers={
        "Authorization": "Bearer " + secret, "User-Agent": "e2proxy-sync",
        "X-E2proxy-Node": own["id"], "X-E2proxy-Role": own["role"]})
    with urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=PEER_TIMEOUT) as response:
        data = response.read(MAX_BLOB_BYTES + 1)
    if len(data) > MAX_BLOB_BYTES:
        raise ValueError("blob too large")
    return data


def _error_text(error):
    if isinstance(error, urllib.error.HTTPError):
        return "unauthorized" if error.code in (401, 403) else f"http_{error.code}"
    if isinstance(error, TimeoutError) or "timed out" in str(error):
        return "timeout"
    if isinstance(error, (ValueError, SyncError)):
        return str(error)[:120]
    return "unreachable"


def tick():
    """One anti-entropy round: version local edits, pull every peer, merge."""
    settings, secret = node.settings(), node.token()
    eng = engine()
    eng.scan()
    own = {"id": settings["id"], "role": settings["role"]}
    peers = settings["peers"]

    def pull(peer):
        try:
            return peer, fetch_document(peer, secret, own, _status["etags"].get(peer["id"])), None
        except Exception as error:
            return peer, (None, None), error

    with ThreadPoolExecutor(max_workers=min(4, len(peers))) as pool:
        results = list(pool.map(pull, peers))
    now = int(time.time())
    for peer, (doc, etag), error in results:
        status = _status["peers"].setdefault(peer["id"], {})
        if error is None and doc is not None:
            try:
                stats = eng.merge(peer["id"], doc, lambda d, i, p=peer: fetch_blob(p, secret, own, d, i))
                status.update(stats)
                if stats["failed"]:
                    _status["etags"].pop(peer["id"], None)  # retry the full document next round
                else:
                    _status["etags"][peer["id"]] = etag
                if stats["applied"] or stats["conflicts"]:
                    log.info("Sync from %s: %d applied, %d conflicts, %d rejected", peer["id"],
                             stats["applied"], stats["conflicts"], stats["rejected"])
            except Exception as merge_error:
                error = merge_error
                _status["etags"].pop(peer["id"], None)
        if error is None:
            status.update(status="ok" if doc is not None else "unchanged", last_ok=now, error="")
        else:
            status.update(status="error", error=_error_text(error), last_error=now)
            log.debug("Sync with %s failed: %s", peer["id"], _error_text(error))
    _status["last_tick"] = now


def _loop():
    global _thread
    log.info("Config sync started")
    while enabled():
        try:
            tick()
            _status["last_error"] = ""
        except Exception as error:
            _status["last_error"] = str(error)[:200]
            log.warning("Sync tick failed: %s", error)
        _wake.wait(INTERVAL)
        _wake.clear()
    with _engine_lock:
        _thread = None
    log.info("Config sync stopped")


def ensure_running():
    """Start the sync thread when enabled; a disabled node starts nothing and writes nothing."""
    global _thread
    if not enabled():
        _wake.set()  # a running loop notices and exits
        return False
    with _engine_lock:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_loop, daemon=True, name="config-sync")
            _thread.start()
        else:
            _wake.set()
    return True


def running():
    return _thread is not None and _thread.is_alive()


def status():
    settings = node.settings()
    result = {"enabled": enabled(settings), "configured": bool(settings.get("sync")),
              "has_peers": bool(settings["peers"]), "has_token": bool(node.token()),
              "running": running(), "initialized": os.path.exists(state_path()),
              "last_tick": _status["last_tick"], "last_error": _status["last_error"],
              "peers": [{"id": p["id"], **_status["peers"].get(p["id"], {"status": "pending"})}
                        for p in settings["peers"]],
              "served": dict(_status["served"]), "items": {}, "conflicts": []}
    if result["enabled"] or result["initialized"]:
        eng = engine()
        with eng.lock:
            result["items"] = eng.counts()
            result["conflicts"] = list(reversed(eng.state["conflicts"]))
            result["mode"] = eng.state.get("mode")
    return result


def _requester_role(req):
    value = (req.headers.get("X-E2proxy-Role") or "") if req.headers else ""
    return value if value in ALL_ROLES else "sat"


def _note_requester(req):
    requester = (req.headers.get("X-E2proxy-Node") or "").strip().lower() if req.headers else ""
    if _SLUG.fullmatch(requester) and (requester in _status["served"] or len(_status["served"]) < 32):
        _status["served"][requester] = int(time.time())


@extensions.route("GET", "/api/node/sync")
def sync_api(req):
    if not node.authorized(req.headers):
        return {"ok": False, "error": "Peer token required"}, 401
    if not enabled():
        return {"ok": False, "error": "Config sync disabled"}, 404
    _note_requester(req)
    body, etag = engine().document(_requester_role(req))
    if req.headers.get("If-None-Match") == etag:
        return extensions.RawResponse(b"", headers={"ETag": etag}), 304
    return extensions.RawResponse(body, headers={"ETag": etag})


@extensions.route("GET", "/api/node/sync/blob")
def blob_api(req):
    if not node.authorized(req.headers):
        return {"ok": False, "error": "Peer token required"}, 401
    if not enabled():
        return {"ok": False, "error": "Config sync disabled"}, 404
    eng = engine()
    role = _requester_role(req)
    domain = next((d for d in eng.active() if d.name == req.arg("domain") and role in d.roles), None)
    item_id = req.arg("id")
    if domain is None or domain.blob is None or domain.is_local(item_id):
        return {"ok": False, "error": "Not found"}, 404
    data = domain.blob(item_id)
    if not data or len(data) > MAX_BLOB_BYTES:
        return {"ok": False, "error": "Not found"}, 404
    return extensions.RawResponse(data, content_type="application/octet-stream")


@extensions.route("GET", "/api/node/sync/status")
def status_api(req):
    if not node._private(req):
        return {"ok": False, "error": "Private client required"}, 403
    return {"ok": True, **status()}


@extensions.route("POST", "/api/node/sync/conflicts/clear")
def clear_conflicts_api(req):
    if not node._private(req):
        return {"ok": False, "error": "Private client required"}, 403
    if os.path.exists(state_path()):
        engine().clear_conflicts()
    return {"ok": True}
