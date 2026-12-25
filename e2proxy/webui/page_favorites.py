"""Compatibility entry point for the media channel workspace."""
from e2proxy.webui.page_media import build_media_ui


def build_favorites_ui(channels):
    """Render the catalog; channels are requested in bounded pages by the browser."""
    return build_media_ui()
