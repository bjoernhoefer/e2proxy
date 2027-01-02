"""Several consecutive accesses (subscriptions) for one IPTV provider entry.

The provider record keeps its first access in the top-level fields, so older nodes
still read it; renewals are stored in ``accesses`` with a start date. Resolving the
access valid today never writes the synchronised record. If the provider clearly
rejects the current access *and* accepts the planned one, this node switches early
and remembers that locally in ``iptv_access.json`` (never synced).
"""
import datetime
import hashlib
import json
import os
import re
import threading
import time

from e2proxy import paths
from e2proxy.logs import log

BASE_ID = "base"
MAX_ACCESSES = 12
CHECK_INTERVAL = 300
ACCESS_FIELDS = ("url", "urls", "jellyfin_url", "username", "password", "expires", "max_connections")
_ID = re.compile(r"[a-f0-9]{32}")
_PROVIDER = re.compile(r"[A-Za-z0-9._-]{1,100}")

_lock = threading.Lock()
_state = {"path": None, "early": {}}
_checked = {}


def _path():
    return os.path.join(paths.DATA_DIR, "iptv_access.json")


def _early():
    """Local early switches; caller holds ``_lock``."""
    if _state["path"] == _path():
        return _state["early"]
    data = {}
    try:
        with open(_path(), encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        log.warning("IPTV access state unreadable, starting empty", extra={"component": "iptv"})
    _state.update(path=_path(), early={
        key: value for key, value in (data if isinstance(data, dict) else {}).items()
        if isinstance(value, dict) and all(isinstance(value.get(k), str) for k in ("old", "new"))})
    return _state["early"]


def _save(early):
    tmp = _path() + ".tmp"
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                  encoding="utf-8") as file:
            json.dump(early, file)
        os.replace(tmp, _path())
    except OSError:
        log.warning("IPTV access state could not be saved", extra={"component": "iptv"})


def _fingerprint(access):
    text = "\0".join(str(access.get(key, "")) for key in ("url", "username", "password"))
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def is_date(value):
    try:
        return isinstance(value, str) and datetime.date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def chain(record):
    """All accesses of a raw provider record, oldest first; index 0 is the base access."""
    base = {key: record[key] for key in ACCESS_FIELDS if key in record}
    base.update(id=BASE_ID)
    base["from"] = ""
    planned = record.get("accesses")
    planned = [a for a in planned if isinstance(a, dict) and is_date(a.get("from"))] \
        if isinstance(planned, list) else []
    return [base, *sorted(planned, key=lambda access: access["from"])]


def position(record, today=None):
    """(scheduled index, effective index, early-switch details or None) for this node."""
    accesses = chain(record)
    if len(accesses) == 1:
        return 0, 0, None
    today = (today or datetime.date.today()).isoformat()
    scheduled = max(i for i, access in enumerate(accesses) if access["from"] <= today)
    with _lock:
        early = _early().get(record.get("id", ""))
    if early and early["old"] == _fingerprint(accesses[scheduled]):
        for index in range(scheduled + 1, len(accesses)):
            if _fingerprint(accesses[index]) == early["new"]:
                return scheduled, index, early
    return scheduled, scheduled, None


def effective(record, today=None):
    """Copy of a provider record carrying the access valid now (``accesses`` removed)."""
    result = {key: value for key, value in record.items() if key != "accesses"}
    accesses = chain(record)
    if len(accesses) == 1:
        return result
    current = accesses[position(record, today)[1]]
    if current["id"] == BASE_ID:
        return result
    for key in ACCESS_FIELDS:
        if key != "max_connections":
            result.pop(key, None)
        if key in current:
            result[key] = current[key]
    return result


def find(record, access_id):
    return next((a for a in chain(record) if a["id"] == access_id), None)


def without(record, access_id):
    """Record without one access; removing the base promotes the next access."""
    accesses = chain(record)
    if len(accesses) == 1 or not any(a["id"] == access_id for a in accesses):
        raise ValueError("The only access cannot be removed")
    result = {k: v for k, v in record.items() if k != "accesses"}
    rest = accesses[1:]
    if access_id == BASE_ID:
        promoted = rest.pop(0)
        for key in ACCESS_FIELDS:
            if key != "max_connections":
                result.pop(key, None)
            if key in promoted:
                result[key] = promoted[key]
    else:
        rest = [a for a in rest if a["id"] != access_id]
    if rest:
        result["accesses"] = rest
    return result


def with_access(record, access):
    """Record with one planned access added or replaced (matched by id)."""
    rest = [a for a in chain(record)[1:] if a["id"] != access["id"]]
    if any(a["from"] == access["from"] for a in rest):
        raise ValueError("Another access already starts on this date")
    if len(rest) + 2 > MAX_ACCESSES:
        raise ValueError(f"At most {MAX_ACCESSES} accesses per provider; remove old ones first")
    return {**record, "accesses": sorted([*rest, access], key=lambda a: a["from"])}


def valid_list(value, valid_access):
    """Strict check of peer data; ``valid_access`` checks server and credential fields."""
    if not isinstance(value, list) or len(value) >= MAX_ACCESSES:
        return False
    dates, ids = set(), set()
    for access in value:
        if (not isinstance(access, dict) or set(access) - {"id", "from", "was", *ACCESS_FIELDS}
                or not isinstance(access.get("id"), str) or not _ID.fullmatch(access["id"])
                or not is_date(access.get("from")) or not valid_access(access)):
            return False
        expires, limit = access.get("expires", ""), access.get("max_connections")
        if (expires and not is_date(expires)) or not isinstance(access.get("jellyfin_url", ""), str):
            return False
        if "was" in access and not (isinstance(access["was"], str)
                                    and _PROVIDER.fullmatch(access["was"])):
            return False
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int)
                                  or not 1 <= limit <= 100):
            return False
        dates.add(access["from"])
        ids.add(access["id"])
    return len(dates) == len(ids) == len(value)


def clear_early(provider_id):
    with _lock:
        early = _early()
        if early.pop(provider_id, None) is not None:
            _save(early)


def _probe(provider_id, access):
    """(rejected, reason, usable) over all servers playback would try, not only the active one.

    One accepting server means the subscription is fine, whatever a retired server answers.
    """
    from e2proxy import iptv, iptv_servers

    refusal = ""
    for base in iptv_servers.candidates({**access, "id": provider_id}):
        rejected, reason, usable = iptv.probe_access({**access, "url": base})
        if usable:
            return False, "", True
        if rejected:
            refusal = refusal or reason
    return bool(refusal), refusal, False


def rejection(provider):
    """Why no server accepts this access ("expired", "credentials", …), else ""."""
    rejected, reason = _probe(provider.get("id", ""), provider)[:2]
    return reason if rejected else ""


def check(provider_id, force=False):
    """Switch early when the current access is rejected and the next one works.

    Timeouts, HTTP errors and busy accounts are never a rejection. Returns True only
    when this call switched. Throttled, and without network use unless a renewal is planned.
    """
    from e2proxy import iptv

    record = iptv.get_record(provider_id)
    if not record:
        return False
    accesses = chain(record)
    _, current, _ = position(record)
    if current + 1 >= len(accesses):
        return False
    with _lock:
        now = time.monotonic()
        if not force and now - _checked.get(provider_id, -CHECK_INTERVAL) < CHECK_INTERVAL:
            return False
        _checked[provider_id] = now
    rejected, reason = _probe(provider_id, accesses[current])[:2]
    if not rejected:
        return False
    following = accesses[current + 1]
    refused, _, reachable = _probe(provider_id, following)
    if refused or not reachable:
        log.warning("IPTV provider %s: current access rejected (%s), planned access not usable yet",
                    provider_id, reason, extra={"component": "iptv"})
        return False
    # Re-read: a slow probe must not overrule a change made in the meantime.
    record = iptv.get_record(provider_id)
    if not record or [_fingerprint(a) for a in chain(record)] != [_fingerprint(a) for a in accesses]:
        return False
    scheduled = position(record)[0]
    with _lock:
        early = _early()
        early[provider_id] = {"old": _fingerprint(accesses[scheduled]),
                              "new": _fingerprint(following),
                              "reason": reason, "since": int(time.time())}
        _save(early)
    log.warning("IPTV provider %s: access rejected (%s), switched early to the renewal of %s",
                provider_id, reason, following["from"], extra={"component": "iptv"})
    return True


def check_planned():
    """Hourly: notice a rejection even when only redirects are delivered."""
    from e2proxy import iptv, iptv_route

    for provider in iptv.get_providers():
        try:
            # A routed provider sees the exit site's address; asking from here proves nothing.
            routed = iptv_route.peer_of(provider.get("id"))
        except iptv_route.RouteError:
            continue
        if provider.get("id") and not routed:
            check(provider["id"])


def public(record, public_access):
    """Credential-free access list for the settings page."""
    accesses = chain(record)
    scheduled, current, early = position(record)
    rows = []
    for index, access in enumerate(accesses):
        following = accesses[index + 1] if index + 1 < len(accesses) else None
        row = {"id": access["id"], "from": access["from"],
               "max_connections": access.get("max_connections"), **public_access(access),
               "state": "active" if index == current else "past" if index < current else "planned"}
        if following:
            # An expiring access with a renewal is only a problem if days stay uncovered.
            row["warning"] = ""
            if row["expires"] and row["state"] != "past":
                end = datetime.date.fromisoformat(row["expires"])
                row["warning"] = "gap" if (datetime.date.fromisoformat(following["from"])
                                           - end).days > 1 else ""
        rows.append(row)
    if early and scheduled != current:
        rows[current]["early"] = {"reason": early.get("reason", ""), "since": early.get("since", 0)}
    return rows
