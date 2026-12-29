"""WebUI: main page (channel list, player, tuner status)."""
import json
import html
import urllib.parse
import urllib.request
from datetime import datetime

from e2proxy.config import get_config, get_proxy_host, get_receivers, is_receiver_locked
from e2proxy.favorites import bouquet_memberships, get_channel_folders, get_favorites, resolve_favorite_channel, source_refs
from e2proxy.receivers import is_receiver_online, receiver_health_snapshot
from e2proxy.recordings import _active_recordings, _active_recordings_lock
from e2proxy.webui.base import html_page
from e2proxy.webui.bouquet_browser import BOUQUET_JS
from e2proxy import receivers

def build_web_ui(channels):
    cfg = get_config()
    proxy_host = get_proxy_host()
    proxy_port = int(cfg.get("proxy_port", 8888))
    device_profiles = cfg.get("device_profiles", {})
    default_profile = cfg.get("default_device_profile", "Web-SD")

    # Receiver Status Bar
    rx_items = []
    for r in get_receivers():
        if not r.get("enabled", True):
            continue
        state = receivers._receiver_state.get(r["id"])
        online = is_receiver_online(r["id"])
        if is_receiver_locked(r) and state is None:
            color = "#64748b"
            status = "🔒 gesperrt · Aufnahme-Reserve"
            rx_items.append(
                f'<div class="rx-item">'
                f'<span class="rx-dot" id="rx-dot-{r["id"]}" style="background:{color}"></span>'
                f'<span>{r["name"]}</span>'
                f'<span class="rx-status" id="rx-status-{r["id"]}" '
                f'onclick="openStreamModal(\'{r["id"]}\')" title="Details">{status}</span>'
                f'</div>'
            )
            continue
        if state is None:
            color = "#22c55e" if online else "#ef4444"
            status = "free"
            _hs = receiver_health_snapshot().get(r["id"], {})
            if _hs.get("unhealthy"):
                color = "#ef4444"
                status = f"⚠ nicht erreichbar ({int(_hs.get('unreachable_sec', 0)) // 60} min)"
        else:
            # Check if this receiver has an active recording
            is_rec = False
            with _active_recordings_lock:
                for rec in _active_recordings.values():
                    if rec.get("receiver") == r["id"]:
                        is_rec = True
                        rec_title = rec.get("title", "")
                        break
            if is_rec:
                color = "#ef4444"
                dot_class = "rx-dot recording"
                ch = state.get("channel_name", "?")
                client = state.get("client_ip", "?")
                since = state.get("started", "?")
                status = f'🔴 REC {rec_title} · {ch} · {client} · {since}'
            else:
                color = "#f59e0b"
                dot_class = "rx-dot"
                ch = state.get("channel_name", "?")
                client = state.get("client_ip", "?")
                since = state.get("started", "?")
                status = f"{ch} · {client} · {since}"
        rx_items.append(
            f'<div class="rx-item">'
            f'<span class="{dot_class if state else "rx-dot"}" id="rx-dot-{r["id"]}" style="background:{color}"></span>'
            f'<span>{r["name"]}</span>'
            f'<span class="rx-status" id="rx-status-{r["id"]}" '
            f'onclick="openStreamModal(\'{r["id"]}\')" title="Details">{status}</span>'
            f'</div>'
        )
    rx_html = "\n".join(rx_items)

    # Profile options
    profile_options = "\n".join(
        f'<option value="{pid}"{" selected" if pid == default_profile else ""}>{dp.get("label", pid)}</option>'
        for pid, dp in device_profiles.items()
    )

    # Channel list
    favs = get_favorites()
    favorite_refs = json.dumps(list({ref for fav in favs for ref in source_refs(fav)})).replace("<", "\\u003c")
    from e2proxy import iptv
    preferred_providers = {provider["id"] for provider in iptv.get_providers()
                           if provider.get("stream")}
    def ch_row(ch):
        ref_enc = urllib.parse.quote(ch["ref"])
        name = ch["name"].replace("'", "\\'").replace("<", "&lt;").replace('"', '&quot;')
        name_d = ch["name"].replace("<", "&lt;")
        return (f'<div class="channel-row" data-name="{name.lower()}" '
                f'data-ref="{ref_enc}" data-chname="{name_d}">'
                f'<span class="ch-name">{name_d}</span>'
                f'<div class="ch-actions">'
                f'<button class="btn-play" onclick="playChannel(this)" title="Abspielen">▶</button>'
                f'<button class="btn-copy" onclick="copyStream(\'{ref_enc}\')" title="URL kopieren">⎘</button>'
                f'</div></div>')

    channels_html = ""
    bouquets = get_channel_folders()
    default_bouquet_name = json.dumps(next(
        (bouquet["name"] for bouquet in bouquets if bouquet["id"] == "favorites"),
        "Favoriten")).replace("<", "\\u003c")
    for bouquet in bouquets:
        fav_channels = [dict(channel, name=fav.get("name") or channel["name"]) for fav in favs
                        if bouquet["id"] in bouquet_memberships(fav)
                        and (channel := resolve_favorite_channel(fav, channels, preferred_providers))]
        if fav_channels:
            rows = "\n".join(ch_row(ch) for ch in fav_channels)
            ident = "group-" + bouquet["id"]
            channels_html += f'<div class="group-section open" id="{ident}"><div class="group-label" onclick="toggleGroup(\'{ident}\')"><span>⭐ {html.escape(bouquet["name"])}</span><span class="group-arrow">▾</span><span class="group-count">{len(fav_channels)}</span></div><div class="group-rows">{rows}</div></div>\n'

    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    total = len(channels)

    css = """
.rx-bar{background:var(--surface);border-bottom:1px solid var(--border);padding:7px 24px;display:flex;gap:16px;font-size:11px;font-family:'JetBrains Mono',monospace;flex-wrap:wrap;align-items:center;}
.rx-item{display:flex;align-items:center;gap:5px;}
.rx-dot{width:7px;height:7px;border-radius:50%;flex-shrink:0;transition:background 0.3s;}
.rx-dot.recording{background:#ef4444 !important;animation:rec-blink 1s infinite;}
@keyframes rec-blink{0%,100%{opacity:1;box-shadow:0 0 4px #ef4444}50%{opacity:0.3;box-shadow:none}}
.rx-status{color:var(--muted);cursor:pointer;border-bottom:1px dotted transparent;}
.rx-status:hover{color:var(--text);border-bottom-color:var(--muted);}
.rx-kill{background:none;border:1px solid var(--red);color:var(--red);width:16px;height:16px;border-radius:3px;cursor:pointer;font-size:9px;display:inline-flex;align-items:center;justify-content:center;margin-left:2px;}
.rx-kill:hover{background:var(--red);color:white;}
.iptv-bar{display:none;}
.iptv-bar.show{display:flex;}
.sm-client{font-size:11px;color:var(--muted);}
.sm-overlay{position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,0.7);display:none;align-items:center;justify-content:center;padding:20px;}
.sm-overlay.show{display:flex;}
.sm-card{background:var(--surface);border:1px solid var(--border);border-radius:10px;max-width:440px;width:100%;box-shadow:0 12px 48px rgba(0,0,0,0.5);overflow:hidden;}
.sm-head{display:flex;align-items:center;gap:10px;padding:14px 18px;border-bottom:1px solid var(--border);}
.sm-title{font-family:'JetBrains Mono',monospace;font-size:13px;color:var(--accent2);flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.sm-close{background:none;border:1px solid var(--border);color:var(--text);width:26px;height:26px;border-radius:5px;cursor:pointer;font-size:13px;flex-shrink:0;}
.sm-close:hover{border-color:var(--accent);}
.sm-body{padding:14px 18px;display:flex;flex-direction:column;gap:9px;}
.sm-row{display:flex;gap:10px;font-size:12px;align-items:flex-start;}
.sm-key{font-family:'JetBrains Mono',monospace;font-size:10px;text-transform:uppercase;letter-spacing:1px;color:var(--muted);width:120px;flex-shrink:0;padding-top:1px;}
.sm-val{color:var(--text);flex:1;word-break:break-word;}
.sm-foot{padding:12px 18px;border-top:1px solid var(--border);display:flex;justify-content:flex-end;}
.main{display:flex;flex:1;overflow:hidden;height:calc(100vh - 80px);gap:12px;padding:12px;}
.sidebar{width:320px;flex-shrink:0;display:flex;flex-direction:column;border:1px solid var(--border);border-radius:8px;overflow:hidden;background:var(--surface);}
.search-bar{padding:10px 12px;border-bottom:1px solid var(--border);background:var(--surface);}
.search-input{width:100%;background:var(--surface2);border:1px solid var(--border);color:var(--text);padding:7px 10px;border-radius:5px;font-size:12px;outline:none;}
.search-input:focus{border-color:var(--accent);}
.search-input::placeholder{color:var(--muted);}
.stats{font-size:10px;color:var(--muted);font-family:'JetBrains Mono',monospace;margin-top:5px;}
.channel-list{flex:1;overflow-y:auto;padding:2px 6px 12px;}
.channel-list::-webkit-scrollbar{width:3px;}
.channel-list::-webkit-scrollbar-thumb{background:var(--border);border-radius:2px;}
.group-section{margin-bottom:1px;}
.group-label{font-family:'JetBrains Mono',monospace;font-size:9px;font-weight:700;color:var(--accent);letter-spacing:2px;text-transform:uppercase;padding:10px 6px 6px;border-bottom:1px solid var(--border);cursor:pointer;display:flex;align-items:center;gap:5px;user-select:none;transition:background 0.1s;}
.group-label:hover{background:var(--surface2);border-radius:3px;}
.group-label span:first-child{flex:1;}
.group-arrow{font-size:9px;color:var(--muted);}
.group-count{font-size:9px;color:var(--muted);background:var(--surface2);padding:1px 4px;border-radius:6px;}
.group-rows{overflow:hidden;}
.channel-row{display:flex;align-items:center;justify-content:space-between;padding:7px 6px;border-radius:4px;transition:background 0.1s;cursor:pointer;}
.channel-row:hover{background:var(--surface2);}
.channel-row.active{background:var(--surface2);border-left:2px solid var(--accent);padding-left:4px;}
.channel-row.hidden{display:none;}
.ch-name{font-size:13px;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.ch-actions{display:flex;gap:3px;opacity:0;transition:opacity 0.1s;flex-shrink:0;}
.channel-row:hover .ch-actions,.channel-row:focus-within .ch-actions{opacity:1;}
@media(hover:none){.ch-actions{opacity:1;}}
.btn-play,.btn-copy,.btn-favorite{background:none;border:1px solid var(--border);color:var(--text);width:24px;height:24px;border-radius:4px;cursor:pointer;font-size:11px;display:flex;align-items:center;justify-content:center;transition:all 0.1s;}
.btn-favorite:disabled{color:var(--accent);cursor:default;}
.btn-play:hover{background:var(--accent);border-color:var(--accent);}
.btn-copy:hover{background:var(--surface2);border-color:var(--accent);}
.player-area{flex:1;display:flex;flex-direction:column;background:var(--bg);overflow:hidden;border:1px solid var(--border);border-radius:8px;}
.player-header{background:var(--surface);border-bottom:1px solid var(--border);padding:9px 16px;display:flex;align-items:center;gap:10px;min-height:44px;}
.now-playing{font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--accent2);}
.now-playing.idle{color:var(--muted);}
.player-controls{margin-left:auto;display:flex;gap:6px;}
.video-container{flex:1;display:flex;align-items:center;justify-content:center;background:var(--bg);position:relative;}
video{width:100%;height:100%;object-fit:contain;}
.placeholder{display:flex;flex-direction:column;align-items:center;gap:10px;color:var(--muted);}
.placeholder-icon{font-size:42px;opacity:0.3;}
.loading-overlay{position:absolute;inset:0;background:rgba(0,0,0,0.85);display:none;flex-direction:column;align-items:center;justify-content:center;gap:10px;}
.loading-overlay.show{display:flex;}
.spinner{width:32px;height:32px;border:3px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:spin 0.8s linear infinite;}
@keyframes spin{to{transform:rotate(360deg);}}
.loading-text{font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--muted);}
@media(max-width:700px){.main{flex-direction:column;height:auto;}.sidebar{width:100%;height:50vh;}.player-area{height:50vh;flex:0 0 50vh;}.ch-actions{opacity:1;}}
"""

    body = f"""
<div class="header">
  <a class="logo" href="/">e2<span>proxy</span></a>
  <div class="header-right">
    <select class="select" id="profile-select" onchange="onProfileChange()" data-i18n-title="main.device_profile" title="Device profile">
      {profile_options}
    </select>
    <a class="btn" href="/epg-browser">📺 EPG</a>
    <a class="btn" href="/iptv">📡 <span data-i18n="nav.iptv">Media Management</span></a>
    <a class="btn" href="/settings">⚙ <span data-i18n="nav.settings">Settings</span></a>
    <a class="btn btn-primary" href="/playlist.m3u?profile={default_profile}&list=favorites" id="m3u-link">↓ M3U</a>
    <a class="btn" href="/help" data-i18n-title="nav.help" title="Help" style="font-size:13px;padding:6px 10px">❓</a>
  </div>
</div>

<div class="rx-bar role-sat">
  {rx_html}
  <span style="margin-left:auto;color:var(--muted);font-size:10px"><span data-i18n="main.status">Status:</span> {now}</span>
</div>

<div class="rx-bar iptv-bar" id="iptv-bar"><span style="color:var(--accent)">📡 IPTV</span><span id="iptv-streams" style="display:flex;gap:16px;flex-wrap:wrap"></span></div>

<div class="sm-overlay" id="stream-modal" onclick="if(event.target===this)closeStreamModal()">
  <div class="sm-card">
    <div class="sm-head">
      <span class="sm-title" id="sm-title">Stream</span>
      <button class="sm-close" onclick="closeStreamModal()" title="Close">✕</button>
    </div>
    <div class="sm-body" id="sm-body"></div>
    <div class="sm-foot" id="sm-foot"></div>
  </div>
</div>

<div class="main layout-region" id="home-layout" data-layout-toolbar=".header-right">
  <div class="sidebar layout-card" id="home-channels" data-layout-label="layout.channels">
    <div class="search-bar">
      <input class="search-input" id="search" type="text" data-i18n-ph="common.search" placeholder="Search channels…" oninput="filterChannels(this.value)" autocomplete="off">
      <div class="stats" id="stats"><span id="favorite-count">{total}</span> <span data-i18n="browse.favorite_count">Favoriten</span></div>
      <button class="btn" onclick="loadBouquets(renderBouquets, true)" data-i18n="browse.refresh_names">Bouquetnamen aktualisieren</button>
    </div>
    <div class="channel-list" id="channel-list">
      {channels_html}
    </div>
  </div>

  <div class="player-area layout-card" id="home-player" data-layout-label="layout.player">
    <div class="player-header">
      <span class="now-playing idle" id="now-playing" data-i18n="main.select_channel">Select a channel…</span>
      <div class="player-controls">
        <button class="btn btn-danger" id="btn-stop" onclick="stopStream()" style="display:none">■ Stop</button>
        <button class="btn" onclick="toggleFullscreen()" data-i18n="main.fullscreen">⤢ Fullscreen</button>
      </div>
    </div>
    <div class="video-container" id="video-container">
      <div class="placeholder" id="placeholder">
        <div class="placeholder-icon">📺</div>
        <div style="font-family:'JetBrains Mono',monospace;font-size:12px;" data-i18n="main.pick_from_list">Pick a channel from the list</div>
      </div>
      <video id="player" controls style="display:none" playsinline></video>
      <div class="loading-overlay" id="loading">
        <div class="spinner"></div>
        <div class="loading-text" id="loading-text" data-i18n="main.connecting">Connecting…</div>
      </div>
    </div>
  </div>
</div>

<script>
{BOUQUET_JS}
const PROXY = 'http://{proxy_host}:{proxy_port}';
const favoriteRefs = new Set({favorite_refs});
let activeRow = null;

function getProfile() {{ return document.getElementById('profile-select').value; }}

function getStreamUrl(ref, name) {{
  const profile = getProfile();
  return PROXY + '/stream?ref=' + ref + '&profile=' + encodeURIComponent(profile) + (name ? '&name=' + encodeURIComponent(name) : '');
}}

function onProfileChange() {{
  const profile = getProfile();
  document.getElementById('m3u-link').href = PROXY + '/playlist.m3u?profile=' + encodeURIComponent(profile) + '&list=favorites';
  apiPost('/api/config-update', {{default_device_profile: profile}}).catch(()=>{{}});
  if (activeRow) startPlay(activeRow);
}}

function playChannel(btn) {{ startPlay(btn.closest('.channel-row')); }}

// Live streams over WireGuard or a busy Pi transcoder can stall; the watchdog
// reconnects when playback makes no progress instead of freezing silently.
// The player first asks for the built-in "web-direct" profile (H.264 copied into
// fragmented MP4, no re-encoding) and falls back to the selected transcode profile
// when the browser cannot play it. Start-up gets its own, longer limit.
const WATCHDOG_STALL_MS = 10000, WATCHDOG_MAX_RETRIES = 3;
const DIRECT_START_MS = 15000, TRANSCODE_START_MS = 45000;
let _watch = null;

function _stopWatchdog() {{
  if (_watch) clearInterval(_watch.timer);
  _watch = null;
}}

function _directSupported() {{
  const video = document.getElementById('player');
  return !!(video.canPlayType && video.canPlayType('video/mp4; codecs="avc1.640028, mp4a.40.2"'));
}}

// Direct play is fed through Media Source Extensions: an endless progressive MP4
// stutters in Chrome, and MSE lets the player keep a small jitter buffer. After a
// stall it resumes only with LIVE_REBUFFER_S buffered instead of stopping again at
// once. Browsers without MSE (older iOS) use the plain progressive URL.
const LIVE_REBUFFER_S = 4, LIVE_MAX_LAG_S = 45, LIVE_KEEP_S = 30;
const _MSE = window.ManagedMediaSource || window.MediaSource;
let _mse = null;

function _mseSupported() {{
  return !!(_MSE && _MSE.isTypeSupported && _MSE.isTypeSupported('video/mp4; codecs="avc1.640028,mp4a.40.2"'));
}}

function _stopMse() {{
  if (!_mse) return;
  _mse.abort.abort();
  URL.revokeObjectURL(_mse.objectUrl);
  _mse = null;
}}

function _avcType(bytes) {{
  for (let i = 0; i + 8 < bytes.length; i++) {{
    if (bytes[i] === 0x61 && bytes[i + 1] === 0x76 && bytes[i + 2] === 0x63 && bytes[i + 3] === 0x43) {{
      const hex = x => x.toString(16).padStart(2, '0');
      return 'video/mp4; codecs="avc1.' + hex(bytes[i + 5]) + hex(bytes[i + 6]) + hex(bytes[i + 7]) + ',mp4a.40.2"';
    }}
  }}
  return '';
}}

function _liveTick(state, sb) {{
  const video = document.getElementById('player');
  if (_mse !== state || !video.buffered.length) return;
  const start = video.buffered.start(0), end = video.buffered.end(video.buffered.length - 1);
  if (state.rebuffer) {{
    if (end - Math.max(video.currentTime, start) < LIVE_REBUFFER_S) return;
    state.rebuffer = false;
    if (video.currentTime < start) video.currentTime = start;
    document.getElementById('loading').classList.remove('show');
    video.play().catch(() => {{}});
  }} else {{
    // No seeking (decoders choke on it): drift slowly towards the live edge instead.
    video.playbackRate = end - video.currentTime > LIVE_MAX_LAG_S ? 1.05 : 1;
  }}
  if (!sb.updating && video.currentTime - start > LIVE_KEEP_S) sb.remove(0, video.currentTime - LIVE_KEEP_S / 2);
}}

function _loadMse(url) {{
  const video = document.getElementById('player');
  const ms = new _MSE();
  const state = {{abort: new AbortController(), objectUrl: URL.createObjectURL(ms), rebuffer: true}};
  _mse = state;
  const fail = () => {{ if (_mse === state) {{ _stopMse(); _playerFailed(); }} }};
  video.disableRemotePlayback = true;
  video.oncanplay = null;
  video.onwaiting = () => {{
    if (_mse !== state || state.rebuffer || !video.buffered.length) return;
    if (video.buffered.end(video.buffered.length - 1) - video.currentTime > 1) return; // decoder warm-up
    state.rebuffer = true;
    video.pause();
  }};
  video.src = state.objectUrl;
  ms.addEventListener('sourceopen', async () => {{
    try {{
      const res = await fetch(url, {{signal: state.abort.signal}});
      if (!res.ok || !res.body) throw new Error('HTTP ' + res.status);
      const reader = res.body.getReader(), queue = [];
      let sb = null, head = new Uint8Array(0);
      const pump = () => {{ if (sb && !sb.updating && queue.length && _mse === state) sb.appendBuffer(queue.shift()); }};
      for (;;) {{
        const {{value, done}} = await reader.read();
        if (done || _mse !== state) break;
        if (sb) {{
          queue.push(value);
          if (queue.length > 400) throw new Error('player too slow');
          pump();
          continue;
        }}
        const joined = new Uint8Array(head.length + value.length);
        joined.set(head); joined.set(value, head.length); head = joined;
        const type = _avcType(head);
        if (!type) {{ if (head.length > 2000000) throw new Error('no H.264'); continue; }}
        if (!_MSE.isTypeSupported(type)) throw new Error('unsupported ' + type);
        sb = ms.addSourceBuffer(type);
        sb.mode = 'sequence'; // ignore provider/relay timestamp jumps
        sb.addEventListener('updateend', () => {{ _liveTick(state, sb); pump(); }});
        sb.addEventListener('error', fail);
        queue.push(head);
        pump();
      }}
      fail(); // the live stream ended: reconnect
    }} catch (e) {{ fail(); }}
  }}, {{once: true}});
}}

function _playerFailed() {{
  if (_watch && _watch.direct && !_watch.started) {{ _fallbackTranscode(); return; }}
  if (_watch && _reconnect('error')) return;
  document.getElementById('loading').classList.remove('show');
  showToast(t('main.stream_failed'), 'error');
}}

function _loadPlayer(url) {{
  const video = document.getElementById('player');
  _stopMse();
  if (_watch) {{ _watch.started = false; _watch.loadedAt = Date.now(); }}
  video.style.display = 'block';
  video.onwaiting = null;
  video.onerror = () => {{
    if (!video.src || video.src === window.location.href) return; // Stop wurde gedrückt
    _stopMse();
    _playerFailed();
  }};
  if (_watch && _watch.direct && _mseSupported()) {{ _loadMse(url); return; }}
  video.src = url;
  video.oncanplay = () => {{ document.getElementById('loading').classList.remove('show'); video.play().catch(()=>{{}}); }};
}}

function _fallbackTranscode() {{
  _watch.direct = false;
  _watch.url = _watch.transcodeUrl;
  document.getElementById('loading').classList.add('show');
  document.getElementById('loading-text').textContent = t('main.transcoding');
  _loadPlayer(_watch.url);
}}

function _reconnect(reason) {{
  if (!_watch || _watch.retries >= WATCHDOG_MAX_RETRIES) {{
    _stopWatchdog();
    return false;
  }}
  _watch.retries += 1;
  document.getElementById('loading').classList.add('show');
  document.getElementById('loading-text').textContent = t('main.reconnecting') + ' (' + _watch.retries + '/' + WATCHDOG_MAX_RETRIES + ')';
  showToast(t('main.reconnecting'), 'info');
  _loadPlayer(_watch.url + '&retry=' + _watch.retries);
  return true;
}}

function _startWatchdog(directUrl, transcodeUrl) {{
  _stopWatchdog();
  const video = document.getElementById('player');
  const direct = !!directUrl;
  _watch = {{url: direct ? directUrl : transcodeUrl, transcodeUrl, direct, retries: 0,
            started: false, loadedAt: Date.now(), lastProgress: 0, lastTime: -1, stableSince: 0}};
  video.ontimeupdate = () => {{
    if (!_watch || video.currentTime === _watch.lastTime) return;
    _watch.lastTime = video.currentTime;
    _watch.lastProgress = Date.now();
    _watch.started = true;
    if (!_watch.stableSince) _watch.stableSince = Date.now();
    if (_watch.retries && Date.now() - _watch.stableSince > 60000) _watch.retries = 0;
  }};
  _watch.timer = setInterval(() => {{
    if (!_watch || video.paused && video.readyState >= 2 && !(_mse && _mse.rebuffer)) return; // user pause
    const now = Date.now();
    if (!_watch.started) {{
      if (now - _watch.loadedAt <= (_watch.direct ? DIRECT_START_MS : TRANSCODE_START_MS)) return;
      if (_watch.direct) {{ _fallbackTranscode(); return; }}
    }} else if (now - _watch.lastProgress <= WATCHDOG_STALL_MS) return;
    _watch.stableSince = 0;
    if (!_reconnect('stall')) {{
      document.getElementById('loading').classList.remove('show');
      showToast(t('main.stream_failed'), 'error');
    }}
  }}, 2000);
  _loadPlayer(_watch.url);
}}

function startPlay(row) {{
  const ref = row.dataset.ref;
  const name = row.dataset.chname;
  const transcodeUrl = getStreamUrl(ref, name) + '&web_player=1';
  const directUrl = _directSupported() ? PROXY + '/stream?ref=' + ref + '&profile=web-direct'
    + (name ? '&name=' + encodeURIComponent(name) : '') + '&web_player=1' : '';
  if (activeRow) activeRow.classList.remove('active');
  row.classList.add('active');
  activeRow = row;
  document.getElementById('now-playing').textContent = name;
  document.getElementById('now-playing').classList.remove('idle');
  document.getElementById('placeholder').style.display = 'none';
  document.getElementById('btn-stop').style.display = 'inline-block';
  document.getElementById('loading').classList.add('show');
  document.getElementById('loading-text').textContent = 'Zappt & verbindet…';
  _startWatchdog(directUrl, transcodeUrl);
}}

document.getElementById('channel-list').addEventListener('click', e => {{
  const row = e.target.closest('.channel-row');
  if (row && !e.target.closest('.btn-copy, .btn-favorite')) startPlay(row);
}});

function stopStream() {{
  _stopWatchdog();
  _stopMse();
  const v = document.getElementById('player');
  v.pause(); v.src = '';
  v.style.display = 'none';
  document.getElementById('placeholder').style.display = 'flex';
  document.getElementById('loading').classList.remove('show');
  document.getElementById('btn-stop').style.display = 'none';
  document.getElementById('now-playing').textContent = 'Sender auswählen…';
  document.getElementById('now-playing').classList.add('idle');
  if (activeRow) activeRow.classList.remove('active');
  activeRow = null;
}}

function toggleFullscreen() {{
  const c = document.getElementById('video-container');
  if (!document.fullscreenElement) c.requestFullscreen().catch(()=>{{}});
  else document.exitFullscreen();
}}

function copyStream(ref) {{
  const url = getStreamUrl(ref, '');
  navigator.clipboard.writeText(url).then(() => showToast('URL kopiert!', 'success')).catch(() => {{ showToast('Kopieren fehlgeschlagen', 'error'); }});
}}

function toggleGroup(id) {{
  const s = document.getElementById(id);
  if (!s) return;
  const rows = s.querySelector('.group-rows');
  const arrow = s.querySelector('.group-arrow');
  const open = s.classList.contains('open');
  rows.style.display = open ? 'none' : 'block';
  arrow.textContent = open ? '▸' : '▾';
  open ? s.classList.remove('open') : s.classList.add('open');
  if (!open && s._bouquet && !s._loaded) loadGroupPage(s);
}}

function renderBouquets(groups) {{
  const list = document.getElementById('channel-list');
  const existing = new Map(Array.from(list.querySelectorAll('[data-bouquet]')).map(node => [node.dataset.key, node]));
  groups.forEach(group => {{
    const key = JSON.stringify([group.source, group.provider || '', group.id]);
    const old = existing.get(key);
    if (old) {{
      old.querySelector('.group-label span:first-child').textContent =
        (group.provider_name ? group.provider_name + ' · ' : 'SAT · ') + group.name;
      old.querySelector('.group-count').textContent = group.count;
      existing.delete(key);
      return;
    }}
    const section = document.createElement('div');
    section.className = 'group-section';
    if (document.getElementById('search').value.trim()) section.style.display = 'none';
    section.id = 'bouquet-' + (nextBouquetId++);
    section.dataset.bouquet = 'true';
    section.dataset.key = key;
    section._bouquet = group;
    const label = document.createElement('div');
    label.className = 'group-label';
    const name = document.createElement('span');
    name.textContent = (group.provider_name ? group.provider_name + ' · ' : 'SAT · ') + group.name;
    const arrow = document.createElement('span');
    arrow.className = 'group-arrow'; arrow.textContent = '▸';
    const count = document.createElement('span');
    count.className = 'group-count'; count.textContent = group.count;
    label.append(name, arrow, count);
    label.addEventListener('click', () => toggleGroup(section.id));
    const rows = document.createElement('div');
    rows.className = 'group-rows'; rows.style.display = 'none';
    section.append(label, rows); list.appendChild(section);
  }});
  existing.forEach(node => node.remove());
}}

let nextBouquetId = 0;
function appendChannel(rows, ch, canFavorite=true) {{
  const row = document.createElement('div');
  row.className = 'channel-row';
  row.dataset.ref = encodeURIComponent(ch.ref);
  row.dataset.chname = ch.name;
  row.dataset.name = ch.name.toLowerCase();
  const name = document.createElement('span');
  name.className = 'ch-name'; name.textContent = ch.name;
  const actions = document.createElement('div');
  actions.className = 'ch-actions';
  const play = document.createElement('button');
  play.className = 'btn-play'; play.textContent = '▶'; play.title = 'Abspielen';
  const copy = document.createElement('button');
  copy.className = 'btn-copy'; copy.textContent = '⎘'; copy.title = 'URL kopieren';
  copy.addEventListener('click', () => copyStream(row.dataset.ref));
  actions.append(play, copy);
  if (canFavorite && ch.ref.startsWith('iptv:')) {{
    const favorite = document.createElement('button');
    favorite.className = 'btn-favorite';
    favorite.disabled = favoriteRefs.has(ch.ref);
    favorite.textContent = favorite.disabled ? '⭐' : '☆';
    favorite.title = favorite.disabled ? t('fav.already') : t('fav.add_to');
    favorite.setAttribute('aria-label', favorite.title);
    favorite.addEventListener('click', () => addFavorite(ch, favorite));
    actions.appendChild(favorite);
  }}
  row.append(name, actions); rows.appendChild(row);
}}

async function addFavorite(ch, button) {{
  button.disabled = true;
  try {{
    const response = await fetch('/api/favorites/add', {{
      method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ref:ch.ref, name:ch.name}})
    }});
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.message || t('fav.add_error'));
    favoriteRefs.add(ch.ref);
    document.querySelectorAll('.channel-row').forEach(row => {{
      if (row.dataset.ref !== encodeURIComponent(ch.ref)) return;
      const star = row.querySelector('.btn-favorite');
      if (star) {{
        star.disabled = true; star.textContent = '⭐';
        star.title = t('fav.already'); star.setAttribute('aria-label', star.title);
      }}
    }});
    if (result.added) {{
      let section = document.getElementById('group-favorites');
      if (!section) {{
        section = document.createElement('div');
        section.id = 'group-favorites'; section.className = 'group-section open';
        if (document.getElementById('search').value.trim()) section.style.display = 'none';
        const label = document.createElement('div');
        label.className = 'group-label';
        const title = document.createElement('span'); title.textContent = '⭐ ' + {default_bouquet_name};
        const arrow = document.createElement('span'); arrow.className = 'group-arrow'; arrow.textContent = '▾';
        const count = document.createElement('span'); count.className = 'group-count'; count.textContent = '0';
        label.append(title, arrow, count);
        label.addEventListener('click', () => toggleGroup(section.id));
        const rows = document.createElement('div'); rows.className = 'group-rows';
        section.append(label, rows);
        document.getElementById('channel-list').prepend(section);
      }}
      appendChannel(section.querySelector('.group-rows'), ch, false);
      const count = section.querySelector('.group-count');
      count.textContent = String(Number(count.textContent) + 1);
      const total = document.getElementById('favorite-count');
      total.textContent = String(Number(total.textContent) + 1);
    }}
    showToast(t(result.added ? 'fav.added' : 'fav.already'), 'success');
  }} catch (e) {{
    button.disabled = false;
    showToast(t('fav.add_error') + ': ' + e.message, 'error');
  }}
}}

async function loadGroupPage(section) {{
  if (section._loading) return;
  section._loading = true;
  const rows = section.querySelector('.group-rows');
  const more = rows.querySelector('.more-channels');
  if (more) more.remove();
  try {{
    const data = await loadChannelPage(section._bouquet, section._offset || 0, section._query || '');
    data.items.forEach(ch => appendChannel(rows, ch));
    section._offset = (section._offset || 0) + data.items.length;
    section._loaded = true;
    if (data.more) {{
      const button = document.createElement('button');
      button.className = 'btn more-channels'; button.textContent = t('browse.more');
      button.addEventListener('click', () => loadGroupPage(section));
      rows.appendChild(button);
    }}
  }} catch (e) {{ showToast(e.message, 'error'); }}
  finally {{ section._loading = false; }}
}}

let searchTimer = null;
function filterChannels(q) {{
  clearTimeout(searchTimer);
  const query = q.trim();
  document.querySelectorAll('#channel-list > .group-section').forEach(s => {{
    s.style.display = query ? 'none' : '';
  }});
  const previous = document.getElementById('search-results');
  if (previous) previous.remove();
  if (!query) return;
  searchTimer = setTimeout(() => {{
    const section = document.createElement('div');
    section.id = 'search-results'; section.className = 'group-section open';
    section._bouquet = {{source:'search'}}; section._query = query;
    const heading = document.createElement('div');
    heading.className = 'group-label'; heading.textContent = t('browse.search_results');
    const rows = document.createElement('div'); rows.className = 'group-rows';
    section.append(heading, rows); document.getElementById('channel-list').prepend(section);
    loadGroupPage(section);
  }}, 250);
}}
loadBouquets(renderBouquets);

let _lastStatus = [];
let _modalRxId = null;

function killReceiver(id) {{
  if (!confirm(t('sm.confirm_stop'))) return;
  fetch('/kill?receiver=' + id).then(r=>r.json()).then(d => {{
    showToast(d.message || 'Stream stopped', d.ok ? 'success' : 'error');
    closeStreamModal();
    refreshStatus();
  }});
}}

function _fmtDur(sec) {{
  sec = Math.max(0, parseInt(sec||0, 10));
  const h = Math.floor(sec/3600), m = Math.floor((sec%3600)/60), s = sec%60;
  const p = n => String(n).padStart(2,'0');
  return h > 0 ? `${{h}}:${{p(m)}}:${{p(s)}}` : `${{m}}:${{p(s)}}`;
}}

function _smRow(key, val) {{
  return `<div class="sm-row"><span class="sm-key">${{key}}</span><span class="sm-val">${{val}}</span></div>`;
}}

function _esc(s) {{
  return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}}

function openStreamModal(id) {{
  _modalRxId = id;
  document.getElementById('stream-modal').classList.add('show');
  renderStreamModal();
}}

function closeStreamModal() {{
  _modalRxId = null;
  _modalIptvId = null;
  document.getElementById('stream-modal').classList.remove('show');
}}

function renderStreamModal() {{
  if (_modalIptvId != null) {{ renderIptvModal(); return; }}
  if (_modalRxId == null) return;
  const rx = _lastStatus.find(r => r.id === _modalRxId);
  const titleEl = document.getElementById('sm-title');
  const bodyEl = document.getElementById('sm-body');
  const footEl = document.getElementById('sm-foot');
  if (!rx) {{ closeStreamModal(); return; }}
  const s = rx.stream;
  if (!s) {{
    titleEl.textContent = rx.name;
    const msg = rx.locked ? t('sm.locked') : t('sm.no_stream');
    bodyEl.innerHTML = `<div class="sm-row"><span class="sm-val" style="color:var(--muted)">${{_esc(msg)}}</span></div>`;
    footEl.innerHTML = '';
    return;
  }}
  const isRec = !!rx.recording;
  titleEl.textContent = (isRec ? '🔴 ' : '') + (s.channel_name || rx.name);
  let tc;
  if (s.transcode && s.transcode.active) {{
    const parts = [];
    if (s.transcode.label) parts.push(_esc(s.transcode.label));
    if (s.transcode.codec) parts.push('<code>'+_esc(s.transcode.codec)+'</code>');
    tc = '✅ ' + t('sm.yes') + (parts.length ? ' · ' + parts.join(' · ') : '');
  }} else {{
    tc = '➖ ' + t('sm.no_passthrough');
  }}
  let rows = '';
  rows += _smRow(t('sm.receiver'), _esc(rx.name));
  rows += _smRow(t('sm.channel'), _esc(s.channel_name || '?'));
  if (isRec) rows += _smRow(t('sm.recording'), '🔴 ' + _esc(rx.recording.title||''));
  rows += _smRow(t('sm.device'), _esc(s.client_ip || '?'));
  rows += _smRow(t('sm.software'), _esc(s.software || '?') + (s.user_agent ? ` <span style="color:var(--muted);font-size:10px">(${{_esc(s.user_agent)}})</span>` : ''));
  if (s.profile) rows += _smRow(t('sm.profile'), _esc(s.profile));
  rows += _smRow(t('sm.data'), _esc(s.bytes_human || '0 B'));
  rows += _smRow(t('sm.transcode'), tc);
  rows += _smRow(t('sm.runtime'), _fmtDur(s.duration_sec) + (s.started ? ` <span style="color:var(--muted);font-size:10px">(${{_esc(s.started)}})</span>` : ''));
  bodyEl.innerHTML = rows;
  footEl.innerHTML = `<button class="btn btn-danger" onclick="killReceiver('${{rx.id}}')">⏹ ${{t('sm.stop')}}</button>`;
}}


let _lastIptv = [];
let _modalIptvId = null;

function _fmtBytes(n) {{
  if (n == null) return '?';
  const units = ['B','KB','MB','GB','TB'];
  let i = 0; n = Number(n);
  while (n >= 1024 && i < units.length - 1) {{ n /= 1024; i++; }}
  return (i ? n.toFixed(1) : n) + ' ' + units[i];
}}

function _fmtClient(c) {{
  const who = [c.node ? c.node + ' →' : '', c.client || '?', c.app ? '· ' + c.app : ''].filter(Boolean).join(' ');
  const tc = c.transcode ? ' · ' + t('sm.transcode') + (c.profile ? ' ' + c.profile : '') : '';
  return _esc(who + tc) + (c.since ? ' <span class="sm-client">(' + _fmtDur(Date.now()/1000 - c.since) + ')</span>' : '');
}}

function openIptvModal(id) {{
  _modalRxId = null;
  _modalIptvId = id;
  document.getElementById('stream-modal').classList.add('show');
  renderIptvModal();
}}

function renderIptvModal() {{
  const s = _lastIptv.find(x => x.id === _modalIptvId);
  if (!s) {{ closeStreamModal(); return; }}
  document.getElementById('sm-title').textContent = '📡 ' + (s.name || s.item);
  let rows = '';
  rows += _smRow(t('sm.channel'), _esc(s.name || s.item));
  rows += _smRow(t('sm.source'), _esc((s.provider || '?') + ' · ' + s.kind + (s.via ? ' · → ' + s.via : '')));
  rows += _smRow(t('sm.viewers'), (s.clients || []).length ? s.clients.map(_fmtClient).join('<br>') : '<span class="sm-client">–</span>');
  rows += _smRow(t('sm.data'), _esc(_fmtBytes(s.bytes)));
  rows += _smRow(t('sm.runtime'), _fmtDur(s.duration));
  document.getElementById('sm-body').innerHTML = rows;
  document.getElementById('sm-foot').innerHTML = s.stoppable
    ? `<button class="btn btn-danger" onclick="stopIptvStream(${{JSON.stringify(s.id).replace(/"/g, '&quot;')}})">⏹ ${{t('sm.stop')}}</button>` : '';
}}

function stopIptvStream(id) {{
  if (!confirm(t('sm.confirm_stop'))) return;
  apiPost('/api/iptv/streams/stop', {{id}}).then(d => {{
    showToast(d.ok ? t('sm.stopped') : (d.error || 'Error'), d.ok ? 'success' : 'error');
    closeStreamModal();
    refreshIptvStreams();
  }}).catch(() => showToast('Error', 'error'));
}}

function refreshIptvStreams() {{
  fetch('/api/iptv/streams').then(r => r.ok ? r.json() : {{streams: []}}).then(data => {{
    _lastIptv = data.streams || [];
    const bar = document.getElementById('iptv-bar');
    const list = document.getElementById('iptv-streams');
    bar.classList.toggle('show', _lastIptv.length > 0);
    list.innerHTML = _lastIptv.map((s, i) => {{
      const n = (s.clients || []).length;
      return `<span class="rx-item"><span class="rx-dot" style="background:${{n ? '#f59e0b' : '#64748b'}}"></span>`
        + `<span class="rx-status" data-iptv="${{i}}">${{_esc(s.name || s.item)}} · ${{n}} 👁 · ${{_fmtDur(s.duration)}}</span></span>`;
    }}).join('');
    list.querySelectorAll('[data-iptv]').forEach(el => {{
      el.onclick = () => openIptvModal(_lastIptv[Number(el.dataset.iptv)].id);
    }});
    if (_modalIptvId != null) renderIptvModal();
  }}).catch(() => {{}});
}}

function refreshStatus() {{
  refreshIptvStreams();
  fetch('/api/status').then(r=>r.json()).then(data => {{
    _lastStatus = data.receivers || [];
    _lastStatus.forEach(rx => {{
      const dot = document.getElementById('rx-dot-' + rx.id);
      const st  = document.getElementById('rx-status-' + rx.id);
      if (!dot || !st) return;
      if (rx.locked && !rx.busy) {{
        dot.style.background = '#64748b';
        dot.className = 'rx-dot';
        st.textContent = '🔒 gesperrt · Aufnahme-Reserve';
      }} else if (rx.busy && rx.stream) {{
        const isRec = !!rx.recording;
        dot.style.background = isRec ? '#ef4444' : '#f59e0b';
        dot.className = isRec ? 'rx-dot recording' : 'rx-dot';
        const ch = rx.stream.channel_name || '?';
        const cl = rx.stream.client_ip || '?';
        const since = rx.stream.started || '?';
        const recLabel = isRec ? '🔴 REC ' + (rx.recording.title||'') + ' · ' : '';
        st.textContent = recLabel + ch + ' · ' + cl + ' · ' + since;
      }} else if (rx.unhealthy) {{
        dot.style.background = '#ef4444';
        dot.className = 'rx-dot';
        st.textContent = '⚠ ' + t('rx.unreachable') + ' ' + (rx.unreachable_sec ? new Date(Date.now() - rx.unreachable_sec*1000).toLocaleString([], {{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}}) : '?');
        st.title = t('rx.unreachable_hint');
      }} else {{
        dot.style.background = rx.online ? '#22c55e' : '#ef4444';
        dot.className = 'rx-dot';
        st.textContent = t('rec.tuner_free');
        st.title = 'Details';
      }}
    }});
    if (_modalRxId != null) renderStreamModal();
  }}).catch(()=>{{}});
}}

setInterval(refreshStatus, 5000);
refreshIptvStreams();
</script>

</script>
"""
    return html_page("Live TV", body, css)


