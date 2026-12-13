"""M3U playlist builder."""
import urllib.parse

from e2proxy.config import get_config
from e2proxy.favorites import load_favorites, normalize_ref, resolve_favorite_channel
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
