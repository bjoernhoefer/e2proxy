"""Validated routing configuration and deterministic, offline source planning."""
import hashlib
import glob
import ipaddress
import json
import os
import re
import tempfile
import threading
import time

from e2proxy import config, favorites, iptv, node
from e2proxy.logs import log
from e2proxy.paths import DATA_DIR

_ID = re.compile(r"[A-Za-z0-9._-]{1,100}\Z")
_lock = threading.RLock()
MAX_BYTES = 256 * 1024


def _path():
    return os.path.join(DATA_DIR, "routing.json")


def empty():
    return {"policies": [], "profile_policies": {}, "site_policies": {}}


def configured():
    """True for an existing configuration, including a quarantined corrupt one."""
    return os.path.exists(_path()) or bool(glob.glob(_path() + ".corrupt-*"))


def valid_id(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def validate(data, *, check_profiles=True):
    """Validate a complete policy document; dangling policy references are rejected."""
    if not isinstance(data, dict) or set(data) - set(empty()):
        raise ValueError("Invalid routing configuration")
    policies = data.get("policies", [])
    if not isinstance(policies, list) or len(policies) > 100:
        raise ValueError("At most 100 policies")
    clean, ids = [], set()
    for policy in policies:
        if not isinstance(policy, dict) or set(policy) != {"id", "name", "allowed_types", "order"}:
            raise ValueError("Invalid policy")
        ident, name = policy["id"], policy["name"]
        allowed, order = policy["allowed_types"], policy["order"]
        if not valid_id(ident) or ident in ids:
            raise ValueError("Invalid or duplicate policy id")
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or any(ord(c) < 32 for c in name):
            raise ValueError("Invalid policy name")
        if (not isinstance(allowed, list) or len(allowed) > 2
                or any(x not in ("sat", "iptv") for x in allowed)
                or len(set(allowed)) != len(allowed)):
            raise ValueError("Invalid allowed types")
        if not isinstance(order, list) or len(order) > 100:
            raise ValueError("Invalid policy order")
        groups = []
        for group in order:
            if not isinstance(group, dict) or set(group) - {"type", "site", "node_id", "provider_id"}:
                raise ValueError("Invalid source group")
            kind = group.get("type")
            if kind not in ("sat", "iptv"):
                raise ValueError("Invalid source group type")
            for key in ("site", "node_id", "provider_id"):
                if key in group and group[key] != "" and not valid_id(group[key]):
                    raise ValueError(f"Invalid {key}")
            if kind == "sat" and group.get("provider_id"):
                raise ValueError("SAT groups cannot specify a provider")
            groups.append({k: v for k, v in group.items() if v != ""})
        ids.add(ident)
        clean.append({"id": ident, "name": name.strip(), "allowed_types": list(allowed), "order": groups})
    result = {"policies": clean}
    profiles = config.get_config().get("device_profiles", {}) if check_profiles else {}
    for key in ("profile_policies", "site_policies"):
        mapping = data.get(key, {})
        if not isinstance(mapping, dict) or len(mapping) > 100:
            raise ValueError(f"Invalid {key}")
        for ident, policy_id in mapping.items():
            if not valid_id(ident) or not valid_id(policy_id) or policy_id not in ids:
                raise ValueError(f"Invalid {key} reference")
            if key == "profile_policies" and check_profiles and ident not in profiles:
                raise ValueError(f"Unknown profile: {ident}")
        result[key] = dict(mapping)
    if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > MAX_BYTES:
        raise ValueError("Routing configuration too large")
    return result


def load():
    """Read routing configuration. Corrupt files are quarantined and fail closed."""
    with _lock:
        try:
            with open(_path(), encoding="utf-8") as file:
                if os.fstat(file.fileno()).st_size > MAX_BYTES:
                    raise ValueError("Routing configuration too large")
                return validate(json.load(file), check_profiles=False)
        except FileNotFoundError:
            if configured():
                raise ValueError("Invalid routing configuration (quarantined)") from None
            return empty()
        except (ValueError, UnicodeError) as exc:
            bad = f"{_path()}.corrupt-{time.time_ns()}"
            try:
                os.replace(_path(), bad)
            except OSError:
                log.exception("Could not quarantine corrupt routing configuration")
            raise ValueError("Invalid routing configuration") from exc


def save(data, *, check_profiles=True):
    clean = validate(data, check_profiles=check_profiles)
    with _lock:
        os.makedirs(DATA_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".routing-", dir=DATA_DIR)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(clean, file, ensure_ascii=False, indent=2)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp, _path())
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return clean


def source_id(ref, node_id="", receiver=""):
    return hashlib.sha256(json.dumps([ref, node_id, receiver], ensure_ascii=False).encode()).hexdigest()


def bindings(favorite):
    """Expand legacy sources and explicit bindings without probing any receiver."""
    explicit = favorite.get("source_bindings", [])
    explicit = explicit if isinstance(explicit, list) else []
    result = [dict(item) for item in explicit if isinstance(item, dict) and item.get("ref")]
    if "source_bindings" in favorite:
        return result
    represented = {item["ref"] for item in result}
    for ref in favorites.source_refs(favorite):
        if ref not in represented:
            owner = ""
            result.append({"ref": ref, "node_id": owner, "receiver": "",
                           "source_id": source_id(ref, owner, "")})
    return result


def resolve_plan(favorite, profile, site, routing, nodes, preferred_providers=()):
    """Resolve a validated in-memory routing document and node snapshot, without I/O.

    ``site`` is the already selected client site; ``nodes`` has local ``id`` and
    ``site`` and a ``peers`` list of node ``id``/``site`` dictionaries.
    """
    try:
        policies = {p["id"]: p for p in routing["policies"]}
        profile_id = routing["profile_policies"].get(profile, "")
        site_id = routing["site_policies"].get(site, "")
        if any(ident and ident not in policies for ident in (profile_id, site_id)):
            raise ValueError("Unknown referenced policy")
        selected = policies.get(site_id or profile_id)
        allowed = {"sat", "iptv"}
        for ident in (profile_id, site_id):
            if ident:
                allowed.intersection_update(policies[ident]["allowed_types"])
        if selected and not allowed:
            raise ValueError("Empty allowed source types")
        candidates = bindings(favorite)
        if selected:
            for item in candidates:
                if not item["ref"].startswith("iptv:") and not item.get("node_id"):
                    item["node_id"] = nodes["id"]
        sites = {nodes["id"]: nodes.get("site", "")}
        sites.update({peer["id"]: peer.get("site", "") for peer in nodes.get("peers", [])})
        if selected:
            ordered, seen = [], set()
            for group in selected["order"]:
                for item in candidates:
                    ref = item["ref"]
                    kind = "iptv" if ref.startswith("iptv:") else "sat"
                    owner = item.get("node_id", "")
                    provider = ref.split(":", 2)[1] if kind == "iptv" and ref.count(":") >= 2 else ""
                    if (kind not in allowed or group["type"] != kind
                            or (group.get("site") and sites.get(owner) != group["site"])
                            or (group.get("node_id") and owner != group["node_id"])
                            or (group.get("provider_id") and provider != group["provider_id"])):
                        continue
                    key = (ref, owner, item.get("receiver", ""))
                    if key not in seen:
                        seen.add(key)
                        ordered.append(item)
            candidates = ordered
        else:
            refs = favorites.source_refs(favorite, preferred_providers)
            ranks = {ref: i for i, ref in enumerate(refs)}
            candidates.sort(key=lambda item: ranks.get(item["ref"], len(ranks)))
        return {"candidates": [{k: item.get(k, "") for k in ("ref", "node_id", "receiver", "source_id")}
                               for item in candidates], "policy_id": site_id or profile_id, "error": ""}
    except ValueError as exc:
        return {"candidates": [], "policy_id": "", "error": str(exc)}


def resolve(favorite, profile, client_ip):
    """Return ordered candidates without network access or liveness checks."""
    try:
        data = load()
        if client_ip:
            ipaddress.ip_address(client_ip)
        site = node.site_for_ip(client_ip) if client_ip else ""
        preferred = ()
        if not (data["profile_policies"].get(profile) or data["site_policies"].get(site)):
            preferred = {p["id"] for p in iptv.get_providers() if p.get("stream") and p.get("id")}
        return resolve_plan(favorite, profile, site, data, node.settings(), preferred)
    except (ValueError, OSError) as exc:
        return {"candidates": [], "policy_id": "", "error": str(exc)}


def run_selftest():
    """Exercise site ordering and a hard IPTV-only profile entirely in memory."""
    data = validate({
        "policies": [
            {"id": "site", "name": "Site", "allowed_types": ["sat", "iptv"],
             "order": [{"type": "sat", "site": "wien"}, {"type": "sat", "site": "porto"},
                       {"type": "iptv"}]},
            {"id": "iptv-only", "name": "IPTV", "allowed_types": ["iptv"],
             "order": [{"type": "iptv"}]},
        ],
        "profile_policies": {"jellyfin": "iptv-only"},
        "site_policies": {"wien": "site"},
    }, check_profiles=False)
    nodes = {"id": "wien-node", "site": "wien", "peers": [{"id": "porto-node", "site": "porto"}]}
    favorite = {"ref": "1:0:1:A", "source_bindings": [
        {"source_id": "porto", "ref": "1:0:1:B", "node_id": "porto-node", "receiver": ""},
        {"source_id": "a", "ref": "iptv:a:1", "node_id": "", "receiver": ""},
        {"source_id": "wien", "ref": "1:0:1:A", "node_id": "wien-node", "receiver": ""},
        {"source_id": "b", "ref": "iptv:b:2", "node_id": "", "receiver": ""},
    ]}
    standard = resolve_plan(favorite, "standard", "wien", data, nodes)
    jellyfin = resolve_plan(favorite, "jellyfin", "wien", data, nodes)
    return (not standard["error"] and not jellyfin["error"]
            and [c["source_id"] for c in standard["candidates"]] == ["wien", "porto", "a", "b"]
            and [c["source_id"] for c in jellyfin["candidates"]] == ["a", "b"])
