"""M3U playlist builder."""
import urllib.parse
import urllib.request

from e2proxy.config import get_config
from e2proxy.favorites import (
    DEFAULT_FOLDER_ID,
    get_channel_folders,
    load_favorites,
    normalize_ref,
    resolve_favorite_channel,
    source_refs,
)
from e2proxy.logos import get_channel_logo

# ── M3U Builder ───────────────────────────────────────────

def build_m3u(channels, profile_name, favorites_only=False):
    cfg = get_config()
    proxy_host = cfg.get("proxy_host", "127.0.0.1")
    proxy_port = int(cfg.get("proxy_port", 8888))

    dp = cfg.get("device_profiles", {}).get(profile_name, {})
    tp_name = dp.get("transcode_profile", "webm-sd")
    tp = cfg.get("transcode_profiles", {}).get(tp_name, {})
    label = tp.get("label", tp_name)

    lines = [f'#EXTM3U x-tvg-url="http://{proxy_host}:{proxy_port}/epg.xml"']

    if favorites_only:
        favs = load_favorites()
        from e2proxy import iptv
        preferred_providers = {provider["id"] for provider in iptv.get_providers()
                               if provider.get("stream")}
        ch_list = [(fav.get("channel_number", i + 1), channel, fav) for i, fav in enumerate(favs)
                   if (channel := resolve_favorite_channel(fav, channels, preferred_providers))]
    else:
        ch_list = [(i+1, ch, {}) for i, ch in enumerate(channels)]

    for chno, ch, fav in ch_list:
        name = fav.get("name") or ch["name"]
        name_enc = urllib.parse.quote(name)
        # Gruppe: custom group aus Favoriten > Bouquet vom Receiver
        group = fav.get("group", "") or ch.get("bouquet", "TV")
        # Logo aus Datenbank
        logo = get_channel_logo(name)
        # tvg-id muss exakt der channel id im XMLTV entsprechen
        favorite_ref = normalize_ref(fav.get("ref") or ch["ref"])
        tvg_id = favorite_ref.rstrip("/").replace(":", "_")
        stream_url = (f'http://{proxy_host}:{proxy_port}/stream'
                      f'?ref={urllib.parse.quote(favorite_ref, safe="")}&profile={urllib.parse.quote(profile_name)}&name={name_enc}')
        logo_attr = f' tvg-logo="{logo}"' if logo else ''
        lines.append(
            f'#EXTINF:-1 tvg-chno="{chno}" tvg-id="{tvg_id}" tvg-name="{name}"{logo_attr} group-title="{group}",{name}'
        )
        lines.append(f'#KODIPROP:inputstream.ffmpegdirect.is_realtime_stream=true')
        lines.append(f'#KODIPROP:inputstream=inputstream.ffmpegdirect')
        lines.append(f'#KODIPROP:mimetype=video/mp2t')
        lines.append(stream_url)

    return "\n".join(lines)


def ref_to_tvg_id(ref):
    return normalize_ref(ref).rstrip("/").replace(":", "_")


def _m3u_attr(value):
    return (str(value).replace("\r", " ").replace("\n", " ")
            .replace("&", "&amp;").replace('"', "&quot;"))


def _folder_rows(channels, folder_id, source=None, provider_id=None):
    from e2proxy import iptv

    if source not in (None, "sat", "direct"):
        raise ValueError("Invalid source filter")
    if (source == "direct") != bool(provider_id):
        raise ValueError("Direct source requires a provider id")
    if source == "direct":
        providers = iptv.get_providers()
        provider = next((p for p in providers if p.get("id") == provider_id), None)
        if (not provider or provider.get("jellyfin_mode") != "direct"
                or not provider.get("jellyfin_url") or provider.get("stream")
                or provider.get("record") or any(
                    p.get("id") != provider_id and p.get("username") == provider.get("username")
                    for p in providers)):
            raise ValueError("Direct source requires a dedicated Jellyfin provider")
    folders = get_channel_folders()
    by_id = {folder["id"]: folder for folder in folders}
    if folder_id != "all" and folder_id not in by_id:
        raise ValueError("Unknown channel folder")
    selected = folders if folder_id == "all" else [by_id[folder_id]]
    preferred = {provider["id"] for provider in iptv.get_providers()
                 if provider.get("stream")}
    by_ref = {channel["ref"]: channel for channel in channels}
    favorites = load_favorites()
    rows = []
    for folder in selected:
        for favorite in favorites:
            if folder["id"] not in favorite.get("folders", [DEFAULT_FOLDER_ID]):
                continue
            refs = source_refs(favorite, preferred)
            folder_ref = (favorite.get("folder_sources") or {}).get(folder["id"])
            if folder_ref in refs:
                refs.remove(folder_ref)
                refs.insert(0, folder_ref)
            if source == "sat":
                refs = [ref for ref in refs if not ref.startswith("iptv:")]
            elif source == "direct":
                refs = [ref for ref in refs if ref.startswith(f"iptv:{provider_id}:")]
            channel = next((by_ref[ref] for ref in refs if ref in by_ref), None)
            if channel:
                rows.append((folder, favorite, channel))
    return rows


def build_jellyfin_m3u(channels, folder_id, source=None, provider_id=None):
    """Build a stable Jellyfin playlist and report whether it contains secrets."""
    from e2proxy import iptv, iptv_catalog

    cfg = get_config()
    proxy_host = cfg.get("proxy_host", "127.0.0.1")
    proxy_port = int(cfg.get("proxy_port", 8888))
    guide_url = f"http://{proxy_host}:{proxy_port}/epg.xml?folder={urllib.parse.quote(folder_id)}"
    if source:
        guide_url += "&" + urllib.parse.urlencode(
            {"source": source, **({"provider": provider_id} if provider_id else {})})
    lines = [f'#EXTM3U x-tvg-url="{_m3u_attr(guide_url)}"']
    contains_credentials = False
    rows = (_folder_rows(channels, folder_id, source, provider_id) if source or provider_id
            else _folder_rows(channels, folder_id))
    for folder, favorite, channel in rows:
        name = favorite.get("name") or channel["name"]
        display_name = str(name).replace("\r", " ").replace("\n", " ")
        ref = channel["ref"]
        tvg_id = ref_to_tvg_id(favorite.get("ref") or ref)
        logo = get_channel_logo(name)
        number = favorite.get("channel_number", 1)
        attrs = [
            f'tvg-id="{_m3u_attr(tvg_id)}"',
            f'tvg-name="{_m3u_attr(name)}"',
        ]
        if logo:
            attrs.append(f'tvg-logo="{_m3u_attr(logo)}"')
        attrs.extend([
            f'tvg-chno="{number}"',
            f'group-title="{_m3u_attr(folder["name"])}"',
        ])
        lines.append(f"#EXTINF:-1 {' '.join(attrs)},{display_name}")

        if ref.startswith("iptv:"):
            _, provider_id, item_id = ref.split(":", 2)
            provider = iptv.get_provider(provider_id)
            item = iptv_catalog.get_live_item(provider_id, item_id)
            mode = (provider or {}).get("jellyfin_mode", "proxy")
            if source == "direct" and not (mode == "direct" and provider and item):
                raise ValueError("Direct source is missing provider catalogue data")
            if mode == "direct" and provider and item:
                base_url = provider.get("jellyfin_url") or provider["url"]
                extension = item["extension"]
                if not extension or not extension.isalnum():
                    extension = "ts"
                stream_url = "{}/live/{}/{}/{}.{}".format(
                    base_url.rstrip("/"),
                    urllib.parse.quote(provider["username"], safe=""),
                    urllib.parse.quote(provider["password"], safe=""),
                    urllib.parse.quote(item_id, safe=""),
                    extension,
                )
                contains_credentials = True
            else:
                stream_url = (
                    f"http://{proxy_host}:{proxy_port}/stream"
                    f"?ref={urllib.parse.quote(ref, safe='')}"
                    "&profile=jellyfin"
                    f"&name={urllib.parse.quote(name, safe='')}"
                )
        else:
            stream_url = (
                f"http://{proxy_host}:{proxy_port}/stream"
                f"?ref={urllib.parse.quote(ref, safe='')}"
                "&profile=jellyfin"
                f"&name={urllib.parse.quote(name, safe='')}"
            )
        lines.append(stream_url)
    return "\n".join(lines), contains_credentials


def refs_for_folder(folder_id, source=None, provider_id=None):
    """Return stable XMLTV channel IDs represented by a folder selection."""
    ids = set()
    from e2proxy.channels import get_channels

    channels = get_channels()
    rows = (_folder_rows(channels, folder_id, source, provider_id) if source or provider_id
            else _folder_rows(channels, folder_id))
    if source == "direct":
        from e2proxy import iptv_catalog
        for _, _, channel in rows:
            _, pid, item_id = channel["ref"].split(":", 2)
            if not iptv_catalog.get_live_item(pid, item_id):
                raise ValueError("Direct source is missing provider catalogue data")
    for _, favorite, _ in rows:
        ids.add(ref_to_tvg_id(favorite.get("ref", "")))
    return ids


