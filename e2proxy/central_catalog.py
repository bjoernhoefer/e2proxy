"""One shared IPTV catalogue for all connected nodes (opt-in by having peers).

The owner imports and searches the provider catalogues; other nodes ask it live over the
token-protected ``POST /api/node/catalog`` and keep only the rows of entries they selected,
so playback, EPG, Plex, Jellyfin and recordings go on without the owner. Answers carry
titles and ids, never URLs or credentials. When the owner cannot be reached the caller gets
a clear error: an old local catalogue is never used silently.
"""
import http.client
import json
import sqlite3
import threading
from contextlib import closing

from e2proxy import extensions, iptv, node
from e2proxy.logs import log

PATH = "/api/node/catalog"
MAX_ANSWER = 16 * 1024 * 1024
MAX_IDS = 20000
FETCH_DELAY = 1.0
KINDS = ("live", "movies", "series")
_TIMEOUTS = {"match": 60, "refresh_bouquets": 30, "inspect": 15, "update": 15}
_serving = threading.local()
_timer = None
_timer_lock = threading.Lock()
_fetch_lock = threading.Lock()


class CentralError(OSError):
    """The owner did not answer usefully; ``reason`` is translated by the pages."""

    def __init__(self, reason, peer_id, message, status=503):
        super().__init__(message)
        self.reason, self.peer_id, self.status = reason, peer_id, status

    def response(self):
        return {"ok": False, "error": str(self), "reason": self.reason, "node": self.peer_id}, self.status


# ── who holds the catalogue ──────────────────────────────────

def _remembered():
    from e2proxy import iptv_catalog
    try:
        with closing(iptv_catalog._db()) as db:
            row = db.execute("SELECT value FROM central_state WHERE key='auto_owner'").fetchone()
        return row[0] if row else None
    except (OSError, sqlite3.Error):
        return None


def _remember(peer_id):
    from e2proxy import iptv_catalog
    if _remembered() == peer_id:
        return
    try:
        with closing(iptv_catalog._db()) as db, db:
            db.execute("INSERT OR REPLACE INTO central_state VALUES ('auto_owner',?)", (peer_id,))
    except (OSError, sqlite3.Error) as error:
        log.warning("Central catalogue: owner not remembered: %s", type(error).__name__)
    log.info("Central catalogue: %s", f"held by {peer_id}" if peer_id else "held locally",
             extra={"component": "iptv"})


def _auto_owner(data, secret):
    """The only peer that is a pure IPTV node, else None (this node keeps its own)."""
    from e2proxy import peer_relay

    if data.get("role", "both") != "both":
        return None
    found, unclear = [], False
    for peer in data["peers"]:
        role, can_serve = peer_relay.catalog_status(peer, secret)
        if role is None:
            unclear = True
        elif role == "iptv":
            found.append((peer, can_serve))
    if unclear:
        # An outage must not move the catalogue: stay with the last clear decision.
        last = _remembered()
        return next((peer for peer in data["peers"] if peer["id"] == last), None)
    peer = found[0][0] if len(found) == 1 and found[0][1] else None
    _remember(peer["id"] if peer else "")
    return peer


def owner():
    """Peer that holds the catalogue for this node, or None when this node does."""
    data = node.settings()
    mode, secret = data.get("iptv_catalog", "auto"), node.token()
    if mode == "own" or data.get("role", "both") == "sat" or not data.get("peers") or not secret:
        return None
    if mode == "auto":
        return _auto_owner(data, secret)
    wanted = mode.partition(":")[2]
    peer = next((peer for peer in data["peers"] if peer["id"] == wanted), None)
    if not peer:
        raise CentralError("central_unreachable", wanted, f"Catalogue node {wanted} is not configured")
    return peer


def known_owner_id():
    """Owner id without any network call (reported to peers); '' while undecided."""
    data = node.settings()
    mode = data.get("iptv_catalog", "auto")
    if data.get("role", "both") == "sat":
        return ""
    if mode == "own" or data.get("role", "both") == "iptv" and mode == "auto" or not data.get("peers"):
        return data["id"]
    if mode != "auto":
        return mode.partition(":")[2]
    last = _remembered()
    return "" if last is None else last or data["id"]


# ── asking the owner ─────────────────────────────────────────

def _post(peer, op, args):
    from e2proxy import peer_relay

    name = peer["id"]
    body = json.dumps({"op": op, "args": args}).encode("utf-8")
    try:
        conn, parts = peer_relay._connect(peer["url"], peer_relay.CONNECT_TIMEOUT)
        try:
            conn.sock.settimeout(_TIMEOUTS.get(op, 10))
            conn.request("POST", (parts.path or "") + PATH, body=body, headers={
                "Authorization": "Bearer " + node.token(), "Content-Type": "application/json",
                "User-Agent": "e2proxy-node"})
            response = conn.getresponse()
            raw = response.read(MAX_ANSWER + 1)
        finally:
            conn.close()
    except (OSError, http.client.HTTPException) as error:
        log.warning("Central catalogue: peer %s unreachable: %s", name, type(error).__name__,
                    extra={"component": "iptv"})
        raise CentralError("central_unreachable", name,
                           f"The catalogue node {name} cannot be reached") from None
    try:
        answer = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_ANSWER else None
    except ValueError:
        answer = None
    if response.status == 401:
        raise CentralError("central_unauthorized", name, f"The catalogue node {name} rejected the peer token")
    if response.status == 404 and not (isinstance(answer, dict) and "reason" in answer):
        raise CentralError("central_unsupported", name,
                           f"The catalogue node {name} needs a newer e2proxy version")
    if not isinstance(answer, dict):
        raise CentralError("central_unreachable", name, f"The catalogue node {name} sent an invalid answer")
    return answer, response.status


def forward(op, args):
    """Answer of the owner for one web request, or None when this node answers itself."""
    if getattr(_serving, "active", False):
        return None
    try:
        peer = owner()
        if peer is None:
            return None
        answer, status = _post(peer, op, args)
    except CentralError as error:
        return error.response()
    answer = {**answer, "central": peer["id"]}
    if status != 200:
        answer.setdefault("node", peer["id"])
    return answer if status == 200 else (answer, status)


def call(op, args):
    """Like ``forward`` for internal lookups; every refusal raises ``CentralError``."""
    if getattr(_serving, "active", False):
        return None
    peer = owner()
    if peer is None:
        return None
    answer, status = _post(peer, op, args)
    if status != 200 or "result" not in answer:
        raise CentralError(str(answer.get("reason", "central_failed"))[:40], peer["id"],
                           str(answer.get("error", "The catalogue node refused the request"))[:200],
                           status if status >= 400 else 502)
    return answer["result"]


# ── answering as owner ───────────────────────────────────────

def _items(args):
    """Full rows of the asked ids: {provider: {"imported": [...], "items": {kind: rows}}}."""
    from e2proxy import iptv_catalog

    wanted, result, count = args.get("wanted"), {}, 0
    if not isinstance(wanted, dict):
        raise ValueError
    known = {p["id"] for p in iptv.get_providers()}
    with closing(iptv_catalog._db()) as db:
        for provider_id, kinds in wanted.items():
            if provider_id not in known:
                continue
            rows = {}
            for kind in KINDS:
                idents = _strings(kinds.get(kind, []))
                count += len(idents)
                if count > MAX_IDS:
                    raise ValueError
                found = (db.execute("""SELECT item_id,name,category,epg_id,extension FROM items
                    WHERE provider=? AND kind=? AND item_id=?""", (provider_id, kind, ident)).fetchone()
                    for ident in idents)
                rows[kind] = [list(row) for row in found if row]
            result[provider_id] = {"imported": iptv_catalog.imported_kinds(db, provider_id), "items": rows}
    return result


def _strings(values):
    if not isinstance(values, list) or len(values) > MAX_IDS or not all(
            isinstance(value, str) and len(value) <= 100 for value in values):
        raise ValueError
    return values


def _overview(_args=None):
    """{provider: {kind: complete count}} of the locally held catalogues."""
    from e2proxy import iptv_catalog

    with closing(iptv_catalog._db()) as db:
        result = {}
        for provider in iptv.get_providers():
            complete = iptv_catalog.imported_kinds(db, provider["id"])
            result[provider["id"]] = {kind: db.execute(
                "SELECT COUNT(*) FROM items WHERE provider=? AND kind=?",
                (provider["id"], kind)).fetchone()[0] for kind in complete}
    return result


def _match(args):
    from e2proxy import iptv_catalog

    wanted = args.get("wanted")
    if not isinstance(wanted, dict) or set(wanted) - set(KINDS):
        raise ValueError
    for entries in wanted.values():
        if not isinstance(entries, list) or len(entries) > MAX_IDS:
            raise ValueError
        for entry in entries:
            if not isinstance(entry, list) or len(entry) != 2:
                raise ValueError
            _strings([entry[0]])
            if not isinstance(entry[1], str) or len(entry[1]) > 1000:
                raise ValueError
    provider_id = str(args.get("provider"))
    name = node.settings()["id"]
    if not iptv.get_provider(provider_id):
        raise CentralError("central_provider_missing", name, f"The node {name} does not have this provider", 404)
    with closing(iptv_catalog._db()) as db:
        imported = iptv_catalog.imported_kinds(db, provider_id)
    if any(wanted.values()) and not any(entries and kind in imported for kind, entries in wanted.items()):
        raise CentralError("central_empty", name, f"The node {name} has not imported this catalogue yet", 409)
    return iptv_catalog.match_items(provider_id, wanted)


def _channels(args):
    from e2proxy import iptv_catalog

    limit, offset = args.get("limit"), args.get("offset")
    if type(limit) is not int or type(offset) is not int or not 0 < limit <= 100 or offset < 0:
        raise ValueError
    return iptv_catalog.search_live(_strings(args.get("providers")), str(args.get("q", ""))[:100],
                                    limit, offset)


def _wurlitzer_search(args):
    from e2proxy import iptv_catalog

    providers = _strings(args.get("providers"))
    known = {provider["id"] for provider in iptv.get_providers()}
    if any(provider not in known for provider in providers):
        raise ValueError("Unknown provider")
    return iptv_catalog.search_vod(providers, args.get("q"), args.get("prefixes"),
                                   args.get("excluded"), args.get("limit"), args.get("offset"))


def _page_ops():
    """Web handlers a client forwards unchanged: op → (handler, HTTP method)."""
    from e2proxy import iptv_catalog as catalog
    return {"search": (catalog.search, "GET"), "bouquets": (catalog.live_bouquets, "GET"),
            "bouquet": (catalog.live_bouquet_channels, "GET"), "status": (catalog.status, "GET"),
            "refresh_bouquets": (catalog.refresh_live_bouquets, "POST"),
            "inspect": (catalog.inspect, "POST"), "refresh": (catalog.refresh, "POST"),
            "update": (catalog.update_catalogue, "POST")}


_LOOKUPS = {"items": _items, "overview": _overview, "match": _match, "channels": _channels,
            "wurlitzer_search": _wurlitzer_search}
_NEEDS = {"bouquets": "live", "bouquet": "live"}


def _refused(reason, error, status):
    return {"ok": False, "reason": reason, "error": error}, status


@extensions.route("POST", PATH)
def answer_api(req):
    from e2proxy import iptv_catalog

    if not node.authorized(req.headers):
        return {"ok": False, "error": "Peer token required"}, 401
    data = req.data if isinstance(req.data, dict) else {}
    op, args = data.get("op"), data.get("args")
    if not isinstance(args, dict) or not isinstance(op, str):
        return _refused("central_failed", "Invalid request", 400)
    name = node.settings()["id"]
    try:
        held_elsewhere = not node.has_iptv() or owner() is not None
    except CentralError:
        held_elsewhere = True
    if held_elsewhere:
        return _refused("central_not_owner", f"The node {name} does not hold the catalogue itself", 409)
    _serving.active = True
    try:
        if op in _LOOKUPS:
            return {"ok": True, "result": _LOOKUPS[op](args)}
        handler, method = _page_ops().get(op, (None, None))
        if not handler or not all(isinstance(value, str) and len(value) <= 500 for value in args.values()):
            return _refused("central_failed", "Invalid request", 400)
        provider_id = args.get("id", "")
        if not iptv.get_provider(provider_id):
            return _refused("central_provider_missing", f"The node {name} does not have this provider", 404)
        kind = _NEEDS.get(op) or (args.get("kind", "live") if op == "search" else "")
        if kind:
            with closing(iptv_catalog._db()) as db:
                if kind in KINDS and kind not in iptv_catalog.imported_kinds(db, provider_id):
                    return _refused("central_empty", f"The node {name} has not imported this catalogue yet", 409)
        return handler(extensions.Request(method, "", args if method == "GET" else {},
                                          args if method == "POST" else {}, req.client_ip))
    except CentralError as error:
        return error.response()
    except (ValueError, AttributeError, TypeError):
        return _refused("central_failed", "Invalid request", 400)
    except (OSError, sqlite3.Error) as error:
        log.error("Central catalogue query failed op=%s error=%s", op[:20], type(error).__name__,
                  extra={"component": "iptv"})
        return _refused("central_failed", "Catalogue query failed", 500)
    finally:
        _serving.active = False


# ── rows of selected entries on the other nodes ──────────────

def _store(db, provider_id, answer, wanted):
    from e2proxy import iptv_catalog

    imported = iptv_catalog.imported_kinds(db, provider_id)
    for kind in KINDS:
        rows = answer.get("items", {}).get(kind, [])
        rows = [row for row in rows if isinstance(row, list) and len(row) == 5
                and all(isinstance(value, str) for value in row) and row[0] in wanted.get(kind, ())]
        if rows and kind not in imported:
            db.execute("INSERT OR IGNORE INTO partial_catalogues VALUES (?,?)", (provider_id, kind))
        db.executemany("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?,?)",
                       [(provider_id, kind, *row, iptv_catalog._normalize(row[1])) for row in rows])
        # Entries the owner does not know keep their row: its catalogue may simply be older.


def ensure(provider_id, kind, ident):
    """Make sure the row of an entry about to be selected exists on this node."""
    from e2proxy import iptv_catalog

    with closing(iptv_catalog._db()) as db:
        if db.execute("SELECT 1 FROM items WHERE provider=? AND kind=? AND item_id=?",
                      (provider_id, kind, ident)).fetchone():
            return
    wanted = {provider_id: {kind: [ident]}}
    answer = call("items", {"wanted": wanted})
    if answer and provider_id in answer:
        with closing(iptv_catalog._db()) as db, db:
            _store(db, provider_id, answer[provider_id], wanted[provider_id])


def _wanted():
    from e2proxy import iptv_adopt, iptv_vod

    rows = {}
    for store in [None, *iptv_vod.user_stores()]:  # personal lists need their rows too
        with iptv_vod.use_store(store):
            for provider in iptv.get_providers():
                rows.setdefault(provider["id"], []).extend(iptv_adopt._selected(provider["id"]))
    result = {}
    for provider_id, selected in rows.items():
        kinds = {kind: list(dict.fromkeys(row[1] for row in selected if row[0] == kind)) for kind in KINDS}
        if any(kinds.values()):
            result[provider_id] = kinds
    return result


def fetch_selected():
    """Refresh the local rows of everything selected; None when this node is the owner."""
    from e2proxy import iptv_catalog

    if owner() is None:
        return None
    with _fetch_lock:
        wanted = _wanted()
        answer = call("items", {"wanted": wanted}) if wanted else {}
        if answer is None:
            return None
        with closing(iptv_catalog._db()) as db, db:
            for provider_id, kinds in wanted.items():
                if provider_id in answer:
                    _store(db, provider_id, answer[provider_id], kinds)
    return wanted


def _fetch_quietly():
    try:
        fetch_selected()
    except (OSError, ValueError, sqlite3.Error) as error:
        log.warning("Central catalogue: selected entries not refreshed: %s", error,
                    extra={"component": "iptv"})


def schedule():
    """Fetch rows shortly after a selection changed (coalesced; inert on single nodes)."""
    global _timer
    data = node.settings()
    if data.get("iptv_catalog", "auto") == "own" or data.get("role", "both") == "sat" or not data.get("peers"):
        return
    with _timer_lock:
        if _timer and _timer.is_alive():
            _timer.cancel()
        _timer = threading.Timer(FETCH_DELAY, _fetch_quietly)
        _timer.daemon = True
        _timer.start()


# ── settings card ────────────────────────────────────────────

def _surplus(db, wanted):
    """Local rows that only an own catalogue needs."""
    total = db.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    kept = sum(1 for provider_id, kinds in wanted.items() for kind, idents in kinds.items()
               for ident in idents if db.execute(
                   "SELECT 1 FROM items WHERE provider=? AND kind=? AND item_id=?",
                   (provider_id, kind, ident)).fetchone())
    return total - kept


@extensions.route("GET", "/api/node/catalog/state")
def state_api(req):
    from e2proxy import iptv_catalog, peer_relay

    if not node._private(req):
        return {"ok": False, "error": "Private client required"}, 403
    data, secret = node.settings(), node.token()
    candidates = [peer["id"] for peer in data["peers"]
                  if secret and peer_relay.catalog_status(peer, secret)[0] in (None, "iptv", "both")] \
        if data.get("role", "both") != "sat" else []
    result = {"ok": True, "mode": data.get("iptv_catalog", "auto"), "self": data["id"],
              "candidates": candidates, "owner": data["id"], "surplus": 0}
    try:
        peer = owner()
        if peer:
            result["owner"] = peer["id"]
            overview = call("overview", {}) or {}
        else:
            overview = _overview()
        result["providers"] = [{"id": p["id"], "name": p["name"], "known": p["id"] in overview,
                                "counts": overview.get(p["id"], {})} for p in iptv.get_providers()]
        if peer:
            with closing(iptv_catalog._db()) as db:
                result["surplus"] = _surplus(db, _wanted())
    except CentralError as error:
        result.update(owner=error.peer_id, reason=error.reason, error=str(error))
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("Central catalogue state failed: %s", type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": "Catalogue state could not be read"}, 500
    return result


@extensions.route("POST", "/api/node/catalog/prune")
def prune_api(req):
    """Delete the unused own catalogue; rows of selected entries stay."""
    from e2proxy import iptv_catalog

    if not node._private(req):
        return {"ok": False, "error": "Private client required"}, 403
    if req.data.get("confirm") is not True:
        return {"ok": False, "error": "Confirmation required"}, 400
    try:
        wanted = fetch_selected()
        overview = call("overview", {})
        if wanted is None or overview is None:
            return {"ok": False, "error": "This node holds the catalogue itself"}, 409
        with iptv_catalog._job_lock:
            if any(job.get("running") for job in iptv_catalog._jobs.values()):
                return {"ok": False, "error": "A catalogue operation is already running"}, 409
        with closing(iptv_catalog._db()) as db:
            missing = [p["name"] for p in iptv.get_providers()
                       if set(iptv_catalog.imported_kinds(db, p["id"])) - set(overview.get(p["id"], {}))]
            if missing:
                return {"ok": False, "reason": "central_empty", "names": missing,
                        "error": "The catalogue node has not imported everything yet: "
                                 + ", ".join(missing)}, 409
            with db:
                db.execute("CREATE TEMP TABLE keep (provider TEXT, kind TEXT, item_id TEXT)")
                db.executemany("INSERT INTO keep VALUES (?,?,?)", [
                    (provider_id, kind, ident) for provider_id, kinds in wanted.items()
                    for kind, idents in kinds.items() for ident in idents])
                db.execute("CREATE INDEX temp.keep_key ON keep(provider,kind,item_id)")
                db.execute("""INSERT OR IGNORE INTO partial_catalogues
                              SELECT DISTINCT provider,kind FROM items""")
                removed = db.execute("""DELETE FROM items WHERE NOT EXISTS (SELECT 1 FROM keep k
                    WHERE k.provider=items.provider AND k.kind=items.kind
                      AND k.item_id=items.item_id)""").rowcount
                for table in ("live_categories", "live_extra_categories", "refresh_days"):
                    db.execute(f"DELETE FROM {table}")
            try:
                db.execute("VACUUM")
            except sqlite3.Error:
                log.warning("Old catalogue deleted; its disk space is reused later",
                            extra={"component": "iptv"})
    except CentralError as error:
        return error.response()
    except (OSError, ValueError, sqlite3.Error) as error:
        log.error("Old catalogue could not be deleted: %s", type(error).__name__, extra={"component": "iptv"})
        return {"ok": False, "error": "The old catalogue could not be deleted"}, 500
    log.info("Central catalogue: %d unused local rows deleted", removed, extra={"component": "iptv"})
    return {"ok": True, "removed": removed}


extensions.register(extensions.Extension(name="central-catalog"))
