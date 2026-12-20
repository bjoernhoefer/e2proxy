"""Shared navigation for the IPTV workspace."""


def iptv_nav(active):
    tabs = (
        ("vod", "hub.vod", "Movies & series", "role-iptv"),
        ("channels", "hub.channels", "TV channels & favorites", ""),
        ("logos", "hub.logos", "Logos & EPG", ""),
        ("settings", "hub.settings", "Providers & settings", "role-iptv"),
    )
    links = "".join(
        f'<a class="btn {css}" href="/iptv?tab={tab}"'
        + (' aria-current="page" style="border-color:var(--accent)"' if tab == active else "")
        + f' data-i18n="{key}">{label}</a>'
        for tab, key, label, css in tabs
    )
    return (
        '<section style="max-width:1000px;margin:20px auto;padding:0 18px">'
        '<h1 data-i18n="hub.title">IPTV workspace</h1>'
        '<nav aria-label="IPTV" style="display:flex;flex-wrap:wrap;gap:8px">'
        + links + "</nav></section>"
    )
