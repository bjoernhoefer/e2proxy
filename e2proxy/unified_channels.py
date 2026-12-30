"""Logical channel catalog and routing extension endpoints."""
import copy
import re

from e2proxy import config, extensions, favorites, iptv, node, source_policy

_HASH = re.compile(r"[0-9a-f]{64}\Z")
_MAX_CHANNELS = 5000


def schedule_epg_refresh():
    """Schedule an offline cache rewrite without blocking an HTTP or sync thread."""
    from e2proxy import epg
    epg.schedule_explicit_selections_update()


def _text(value, limit, *, empty=False):
    return (isinstance(value, str) and (empty or bool(value)) and len(value) <= limit
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value))


def _ref(value):
    if not _text(value, 500) or value.strip() != value:
        return False
    value = favorites.normalize_ref(value)
    if value.startswith("iptv:"):
        parts = value.split(":")
        return len(parts) == 3 and source_policy.valid_id(parts[1]) and source_policy.valid_id(parts[2])
    return bool(re.fullmatch(r"[0-9A-Fa-f]+:[0-9A-Fa-f:]+", value))


def _validate_channel(data, existing=None, *, allow_alias_update=False):
    if not isinstance(data, dict):
        raise ValueError("Invalid channel")
    # These are computed locally and can be echoed by a client, but never persisted.
    data = {k: v for k, v in data.items() if k not in ("epg_status", "epg_error")}
    channel = copy.deepcopy(existing or {})
    # Unknown incoming fields are not persisted; existing legacy fields survive edits.
    permitted = {"ref", "name", "channel_number", "folders", "folder_sources", "sources",
                 "source_bindings", "jellyfin", "plex", "enigma", "custom_name",
                 "epg_ref", "epg_selection", "logo_name", "group", "channel_id", "legacy_refs", "category",
                 "export_source_refs"}
    if set(data) - permitted:
        raise ValueError("Unknown channel field")
    channel.update(copy.deepcopy(data))
    ref = channel.get("ref")
    if not _ref(ref):
        raise ValueError("Invalid channel ref")
    ident = channel.get("channel_id", favorites.channel_id(ref))
    if not isinstance(ident, str) or not _HASH.fullmatch(ident):
        raise ValueError("Invalid channel id")
    if existing and (ref != existing["ref"] or ident != existing["channel_id"]):
        raise ValueError("Channel identity cannot change")
    if not existing and ident != favorites.channel_id(ref):
        raise ValueError("Channel id must match legacy ref")
    channel["channel_id"] = ident
    aliases = channel.get("legacy_refs", [])
    if (not isinstance(aliases, list) or len(aliases) > 500
            or any(not _ref(x) for x in aliases) or len(set(aliases)) != len(aliases)):
        raise ValueError("Invalid legacy aliases")
    if existing:
        previous_aliases = existing.get("legacy_refs", [])
        if ((not allow_alias_update and aliases != previous_aliases)
                or (allow_alias_update and not set(previous_aliases).issubset(aliases))):
            raise ValueError("Legacy aliases cannot be removed")
    export_refs = channel.get("export_source_refs", {})
    if (not isinstance(export_refs, dict) or len(export_refs) > 100
            or any(not source_policy.valid_id(k) or not _ref(v) for k, v in export_refs.items())):
        raise ValueError("Invalid export source references")
    # A provider renewal replaces a reference; the old one must survive as an alias.
    if existing and any(export_refs.get(k) != v and not (allow_alias_update and k in export_refs and v in aliases)
                        for k, v in existing.get("export_source_refs", {}).items()):
        raise ValueError("Export identities cannot change")
    if not _text(channel.get("name"), 500) or not channel["name"].strip():
        raise ValueError("Invalid channel name")
    number = channel.get("channel_number")
    if number is not None and (type(number) is not int or not 1 <= number <= 99999):
        raise ValueError("Invalid channel number")
    for key in ("jellyfin", "plex", "enigma", "custom_name"):
        if key in channel and type(channel[key]) is not bool:
            raise ValueError(f"Invalid {key} flag")
    folders = channel.get("folders", [favorites.DEFAULT_FOLDER_ID])
    known = {f["id"] for f in favorites.channel_folder_definitions()}
    if (not isinstance(folders, list) or len(folders) > 100 or
            any(not isinstance(x, str) or x not in known for x in folders) or len(set(folders)) != len(folders)):
        raise ValueError("Invalid channel folders")
    channel["folders"] = favorites.bouquet_memberships({"folders": folders})
    folder_sources = channel.get("folder_sources", {})
    if (not isinstance(folder_sources, dict) or len(folder_sources) > 100 or
            any(k not in known or not isinstance(v, str) or len(v) > 500 for k, v in folder_sources.items())):
        raise ValueError("Invalid folder sources")
    channel["folder_sources"] = folder_sources
    sources = channel.get("sources", [])
    if (not isinstance(sources, list) or len(sources) > 100
            or any(not _ref(x) for x in sources) or len(set(sources)) != len(sources)):
        raise ValueError("Invalid channel sources")
    channel["sources"] = sources
    if "source_bindings" in channel:
        bindings = channel["source_bindings"]
        if not isinstance(bindings, list) or len(bindings) > 100:
            raise ValueError("Invalid source bindings")
        cleaned, seen = [], set()
        for item in bindings:
            if not isinstance(item, dict) or set(item) - {"source_id", "ref", "node_id", "receiver"}:
                raise ValueError("Invalid source binding")
            source_ref = item.get("ref")
            owner, receiver = item.get("node_id", ""), item.get("receiver", "")
            if (not _ref(source_ref) or (owner and not source_policy.valid_id(owner))
                    or (receiver and not source_policy.valid_id(receiver))
                    or not isinstance(owner, str) or not isinstance(receiver, str)
                    or (source_ref.startswith("iptv:") and receiver)):
                raise ValueError("Invalid source binding")
            source_id = item.get("source_id", source_policy.source_id(source_ref, owner, receiver))
            if not source_policy.valid_id(source_id) or source_id in seen:
                raise ValueError("Invalid or duplicate source id")
            seen.add(source_id)
            cleaned.append({"source_id": source_id, "ref": source_ref, "node_id": owner, "receiver": receiver})
        channel["source_bindings"] = cleaned
        # Legacy consumers still see all concrete refs.
        channel["sources"] = list(dict.fromkeys([*sources, *(x["ref"] for x in cleaned if x["ref"] != ref)]))
        if len(channel["sources"]) > 100:
            raise ValueError("Too many channel sources")
    elif not existing:
        channel["source_bindings"] = source_policy.bindings(channel)
    if "epg_ref" in channel and not _ref(channel["epg_ref"]):
        raise ValueError("Invalid EPG ref")
    if "logo_name" in channel and not _text(channel["logo_name"], 255, empty=True):
        raise ValueError("Invalid logo name")
    if "epg_selection" in channel:
        selection = channel["epg_selection"]
        if (not isinstance(selection, dict) or set(selection) - {"mode", "ref", "feed_id", "channel_id"}
                or selection.get("mode") not in ("auto", "sat", "online", "iptv")):
            raise ValueError("Invalid EPG selection")
        selection = {key: selection.get(key, "") for key in ("mode", "ref", "feed_id", "channel_id")}
        if (not all(_text(selection[k], 500, empty=True) for k in ("ref", "feed_id", "channel_id"))
                or (selection["ref"] and not _ref(selection["ref"]))
                or (selection["feed_id"] and not source_policy.valid_id(selection["feed_id"]))):
            raise ValueError("Invalid EPG selection")
        mode, ref = selection["mode"], selection["ref"]
        if ((mode == "sat" and (not ref or ref.startswith("iptv:")))
                or (mode == "iptv" and not ref.startswith("iptv:"))
                or (mode == "online" and (not selection["feed_id"] or not selection["channel_id"]))):
            raise ValueError("Incomplete EPG selection")
        channel["epg_selection"] = selection
    return channel


def find_channel(value):
    """Look up a persisted channel by stable id, source ref, or merged legacy ref."""
    if not isinstance(value, str):
        return None
    channels = favorites.get_favorites()
    return next((fav for fav in channels if fav.get("channel_id") == value), None) or favorites.find_by_ref(
        channels, value)


def _error(error, status=400):
    return {"ok": False, "error": str(error)}, status


def _convert_jellyfin_scope(channels, before, target, folders):
    """Materialize legacy all-scope members, rejecting unrelated export changes."""
    memberships = set(favorites.bouquet_memberships(target))
    affected = {folder["id"] for folder in folders
                if folder["id"] in memberships and folder.get("jellyfin_scope") == "all"}
    if not affected:
        return [], []
    wanted = target.get("jellyfin", True)
    for channel in channels:
        if affected.intersection(favorites.bouquet_memberships(channel)):
            channel["jellyfin"] = True
    target["jellyfin"] = wanted
    old_by_id = {channel["channel_id"]: channel for channel in before}
    conflicts = []
    for folder in folders:
        if folder["id"] in affected or folder.get("jellyfin_scope") != "selected":
            continue
        for channel in channels:
            previous = old_by_id.get(channel["channel_id"])
            if not previous:
                continue
            # A membership changed explicitly in this request is not an implicit
            # side effect of materializing legacy flags.
            if (channel is target and
                    (folder["id"] in favorites.bouquet_memberships(previous)) !=
                    (folder["id"] in favorites.bouquet_memberships(channel))):
                continue
            if favorites.exports_favorite(previous, folder, "jellyfin") != favorites.exports_favorite(
                    channel, folder, "jellyfin"):
                conflicts.append({"channel_id": channel["channel_id"], "folder_id": folder["id"]})
    return sorted(affected), conflicts


@extensions.route("GET", "/api/media/channels", "unified_channels")
def channels_api(req):
    try:
        from e2proxy import online_epg

        offset, limit = int(req.arg("offset", "0")), int(req.arg("limit", "25"))
        query, bouquet = req.arg("q").strip(), req.arg("bouquet")
        if not 0 <= offset <= _MAX_CHANNELS or not 1 <= limit <= 100 or len(query) > 200:
            raise ValueError("Invalid pagination or search")
        folders = favorites.get_channel_folders()
        if bouquet and bouquet not in {f["id"] for f in folders}:
            raise ValueError("Unknown bouquet")
        matches = [f for f in favorites.get_favorites()
                   if (not bouquet or bouquet in favorites.bouquet_memberships(f))
                   and (not query or query.casefold() in f.get("name", "").casefold())]
        feeds = {f.get("id") for f in online_epg.feeds() if isinstance(f, dict)}
        page = []
        for favorite in matches[offset:offset + limit]:
            item = {**favorite, "source_bindings": source_policy.bindings(favorite)}
            selection = favorite.get("epg_selection") or {}
            if (isinstance(selection, dict) and selection.get("mode") == "online"
                    and selection.get("feed_id") not in feeds):
                item["epg_status"] = "missing_feed"
                item["epg_error"] = "Selected EPG feed is not configured on this node"
            page.append(item)
        return {"ok": True, "channels": page, "total": len(matches),
                "more": offset + limit < len(matches), "folders": folders}
    except ValueError as exc:
        return _error(exc)


@extensions.route("POST", "/api/media/channel", "unified_channels")
def channel_api(req):
    try:
        data = req.data.get("channel")
        if not isinstance(data, dict):
            raise ValueError("Expected channel object")
        requested_edit = req.data.get("jellyfin_edit", False)
        if type(requested_edit) is not bool or (requested_edit and "jellyfin" not in data):
            raise ValueError("Invalid Jellyfin edit")
        with favorites.favorites_lock:
            channels = favorites.load_favorites(strict=True)
            before = copy.deepcopy(channels)
            ident, ref = data.get("channel_id"), data.get("ref")
            old = next ( (f for f in channels if (ident and f.get("channel_id") == ident)
                          or (not ident and f.get("ref") == ref)), None)
            if ident and not old and any(f.get("ref") == ref for f in channels):
                raise ValueError("Channel identity cannot change")
            clean = _validate_channel(data, old)
            refresh = any(clean.get(key) != (old or {}).get(key)
                          for key in ("epg_selection", "epg_ref", "logo_name"))
            if clean.get("channel_number") is not None and any(
                    f is not old and f.get("channel_number") == clean["channel_number"] for f in channels):
                raise ValueError("Channel number already in use")
            if old:
                channels[channels.index(old)] = clean
            else:
                if len(channels) >= _MAX_CHANNELS:
                    raise ValueError("Too many channels")
                channels.append(clean)
            edit = requested_edit or (old is not None and
                                       old.get("jellyfin", True) != clean.get("jellyfin", True))
            folders = favorites.channel_folder_definitions()
            affected, conflicts = _convert_jellyfin_scope(channels, before, clean, folders) if edit else ([], [])
            if conflicts:
                return {"ok": False, "error": "Jellyfin export conflict in selected bouquets",
                        "conflicts": conflicts}, 409
            favorites.migrate_favorite_data(channels)
            if not favorites.save_favorites(channels):
                raise OSError("Could not save channels")
            if affected:
                cfg = config.get_config()
                cfg["channel_folders"] = [
                    {**folder, "jellyfin_scope": "selected"} if folder["id"] in affected else folder
                    for folder in folders]
                if not config.update_config(cfg):
                    if not favorites.save_favorites(before):
                        raise OSError("Could not save bouquets or roll back favorites")
                    raise OSError("Could not save bouquets; favorites restored")
        if affected:
            from e2proxy import jellyfin_sync
            jellyfin_sync.notify()
        if refresh:
            schedule_epg_refresh()
        return {"ok": True, "channel": clean}
    except (ValueError, OSError) as exc:
        return _error(exc, 500 if isinstance(exc, OSError) else 400)


@extensions.route("POST", "/api/media/channel/merge", "unified_channels")
def merge_api(req):
    try:
        target_id, ids = req.data.get("target_id"), req.data.get("source_ids")
        confirm = req.data.get("confirm_conflicts", False)
        if (not isinstance(target_id, str) or not _HASH.fullmatch(target_id) or not isinstance(ids, list)
                or not ids or len(ids) > 100 or any(not isinstance(x, str) or not _HASH.fullmatch(x) for x in ids)
                or len(set(ids)) != len(ids) or target_id in ids or type(confirm) is not bool):
            raise ValueError("Invalid merge request")
        with favorites.favorites_lock:
            channels = favorites.load_favorites(strict=True)
            by_id = {f.get("channel_id"): f for f in channels}
            if target_id not in by_id or any(ident not in by_id for ident in ids):
                raise ValueError("Unknown channel id")
            target = copy.deepcopy(by_id[target_id])
            sources = [by_id[ident] for ident in ids]
            conflicts = [{"channel_id": f["channel_id"], "fields": [
                key for key in favorites.EXPORT_TARGETS if f.get(key, True) != target.get(key, True)]}
                for f in sources]
            conflicts = [item for item in conflicts if item["fields"]]
            if conflicts and not confirm:
                return {"ok": False, "error": "Export conflicts require confirmation", "conflicts": conflicts}, 409
            target["source_bindings"] = source_policy.bindings(target)
            target.setdefault("legacy_refs", [])
            for other in sources:
                target["legacy_refs"] = list(dict.fromkeys(
                    [*target["legacy_refs"], other["ref"], *other.get("legacy_refs", [])]))
                target["folders"] = list(dict.fromkeys([*target.get("folders", []), *other.get("folders", [])]))
                for key, value in other.get("folder_sources", {}).items():
                    target.setdefault("folder_sources", {}).setdefault(key, value)
                for key, value in other.get("export_source_refs", {}).items():
                    target.setdefault("export_source_refs", {}).setdefault(key, value)
                target["sources"] = list(dict.fromkeys([*target.get("sources", []),
                                                       *favorites.source_refs(other)]))
                known = {x["source_id"] for x in target["source_bindings"]}
                target["source_bindings"].extend(x for x in source_policy.bindings(other)
                                                 if x["source_id"] not in known)
            target = _validate_channel(target, target)
            remaining = [target if f["channel_id"] == target_id else f for f in channels
                         if f["channel_id"] not in ids]
            if not favorites.save_favorites(remaining):
                raise OSError("Could not save channels")
        schedule_epg_refresh()
        return {"ok": True, "channel": target}
    except (ValueError, OSError) as exc:
        return _error(exc, 500 if isinstance(exc, OSError) else 400)


@extensions.route("POST", "/api/media/channel/remove", "unified_channels")
def remove_api(req):
    ident = req.data.get("channel_id")
    if not isinstance(ident, str) or not _HASH.fullmatch(ident):
        return _error("Invalid channel id")
    try:
        with favorites.favorites_lock:
            channels = favorites.load_favorites(strict=True)
            remaining = [f for f in channels if f.get("channel_id") != ident]
            if len(remaining) == len(channels):
                return _error("Unknown channel id", 404)
            if not favorites.save_favorites(remaining):
                raise OSError("Could not save channels")
        schedule_epg_refresh()
        return {"ok": True}
    except (ValueError, OSError) as exc:
        return _error(exc, 500)


@extensions.route("GET", "/api/media/rules", "unified_channels")
def rules_api(req):
    try:
        data = source_policy.load()
        cfg, settings = config.get_config(), node.settings()
        profiles = [{"id": ident, "name": item.get("label", ident)}
                    for ident, item in cfg.get("device_profiles", {}).items() if isinstance(item, dict)]
        providers = [{"id": p["id"], "name": p.get("name", p["id"])}
                     for p in iptv.get_providers() if p.get("id")]
        nodes = [{"id": settings["id"], "site": settings.get("site", "")}]
        nodes.extend({"id": p["id"], "site": p.get("site", "")} for p in settings.get("peers", []))
        receivers = [{"id": r["id"], "name": r.get("name", r["id"])}
                     for r in cfg.get("receivers", []) if r.get("id")]
        return {"ok": True, **data, "profiles": profiles, "sites": list(settings["sites"]),
                "providers": providers, "nodes": nodes, "receivers": receivers}
    except (ValueError, OSError) as exc:
        return _error(exc, 500)


@extensions.route("POST", "/api/media/rules", "unified_channels")
def save_rules_api(req):
    try:
        return {"ok": True, **source_policy.save(req.data)}
    except (ValueError, OSError) as exc:
        return _error(exc, 500 if isinstance(exc, OSError) else 400)


@extensions.route("GET", "/api/media/rules/simulate", "unified_channels")
def simulate_api(req):
    channel = find_channel(req.arg("channel_id"))
    if channel is None:
        return _error("Unknown channel id", 404)
    result = source_policy.resolve(channel, req.arg("profile"), req.arg("client_ip"))
    return {"ok": not bool(result["error"]), **result}


extensions.register(extensions.Extension(name="unified_channels"))
