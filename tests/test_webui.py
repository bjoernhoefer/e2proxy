"""WebUI integrity: embedded JS must parse on every page (v4.1 regression:
a stray escape killed switchTab() and every Settings tab but one)."""
import json
import re
import shutil
import subprocess

import pytest

from e2proxy.webui.selfcheck import webui_selfcheck


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_catalogue_status_distinguishes_epg_partial_success():
    from e2proxy.webui.i18n import I18N_JS
    from e2proxy.webui.iptv_nav import IPTV_CATALOG_STATUS_JS

    script = """
const assert = require('assert');
let language = 'en';
const localStorage = {getItem: () => language};
const document = {addEventListener: () => {}};
const navigator = {language: 'en'};
""" + I18N_JS.replace("<script>", "").replace("</script>", "") + IPTV_CATALOG_STATUS_JS + """
const partial = {result:false, stage:'epg', reason:'empty_epg',
                 completed:['live', 'movies', 'series']};
let text = iptvCatalogMessage(partial);
assert(text.includes('Channels, movies and series updated'));
assert(text.includes('Provider XMLTV contains no programmes'));
assert(text.includes('Channels, Movies, Series'));
language = 'de';
text = iptvCatalogMessage(partial);
assert(text.includes('Sender, Filme und Serien wurden aktualisiert'));
assert(text.includes('Provider-XMLTV enthält keine Sendungen'));
assert(text.includes('vorhandenes EPG bleibt erhalten'));
language = 'en';
assert(iptvCatalogMessage({...partial, completed:['live']}).startsWith('Catalogue import or search failed.'));
assert(iptvCatalogMessage({...partial, stage:'movies'}).startsWith('Catalogue import or search failed.'));
assert(iptvCatalogMessage({result:false, reason:'provider_busy_or_unknown'}).includes('in use'));
assert(iptvCatalogMessage({result:true}) === 'Catalogue updated.');
assert(iptvCatalogMessage({result:true, mode:'inspect'}).includes('not yet been imported'));
assert(!iptvCatalogMessage({running:true, mode:'inspect'}).includes('Updating catalogue'));
assert(iptvCatalogMessage({result:null}) === '');
assert(!iptvCatalogMessage({...partial, reason:'secret-value'}).includes('secret-value'));
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_main_page_keeps_named_bouquet_separate_from_favorites(monkeypatch):
    from e2proxy.webui import page_main

    channels = [{"ref": "sat:1", "name": "SAT channel"}, {"ref": "iptv:p:2", "name": "IPTV channel"}]
    monkeypatch.setattr(page_main, "get_channel_folders", lambda: [
        {"id": "favorites", "name": "Favoriten"},
        {"id": "custom", "name": "<IPTV & Sport>", "plex": False, "enigma": False}])
    monkeypatch.setattr(page_main, "get_favorites", lambda: [
        {**channels[0], "folders": ["favorites"]},
        {**channels[1], "folders": ["favorites", "custom"], "name": "My IPTV", "jellyfin": False}])
    html = page_main.build_web_ui(channels)
    default = re.search(r'id="group-favorites">(.*?)</div></div>', html, re.S)[1]
    custom = re.search(r'id="group-custom">(.*?)</div></div>', html, re.S)[1]
    assert "SAT channel" in default and "My IPTV" not in default
    assert "My IPTV" in custom and "SAT channel" not in custom
    assert "&lt;IPTV &amp; Sport&gt;" in custom


def _pages():
    from e2proxy.webui.page_main import build_web_ui
    from e2proxy.webui.page_help import build_help_ui
    from e2proxy.webui.page_favorites import build_favorites_ui
    from e2proxy.webui.page_epg import build_epg_browser
    from e2proxy.webui.page_settings import build_settings_ui
    from e2proxy.webui.page_iptv import build_iptv_ui
    from e2proxy.webui.page_channel_media import build_channel_media_ui
    from e2proxy.webui.wurlitzer_ui import PAGE as wurlitzer_page
    return {"main": lambda: build_web_ui([]), "help": build_help_ui,
            "favorites": lambda: build_favorites_ui([]),
            "epg": build_epg_browser,
            "settings": build_settings_ui, "iptv": build_iptv_ui,
            "iptv-settings": lambda: build_settings_ui(iptv_mode=True),
            "iptv-logos": build_channel_media_ui, "wurlitzer": lambda: wurlitzer_page}


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
@pytest.mark.parametrize("role", ["both", "sat", "iptv"])
def test_card_layout_can_be_reordered_saved_and_reset(tmp_path, monkeypatch, role):
    import functools
    import http.server
    import threading
    from e2proxy.webui import base

    monkeypatch.setattr(base, "_role", lambda: role)
    pages = _pages()
    stub = """<script>localStorage.setItem('e2proxy-lang', 'en');
      window.fetch = async (url, options) => {
        if (url === '/api/media/rules' && options && options.method === 'POST')
          window.savedRules = JSON.parse(options.body);
        return {ok:true,json:async () => ({ok:true,providers:[],policies:[],profiles:[],nodes:[],
          movies:[],series:[],folders:[],channels:[],total:0,items:[]})};
      };</script>"""
    for name in ("main", "favorites", "settings", "iptv", "iptv-logos", "iptv-settings", "help", "epg"):
        source = pages[name]().replace("</head>", stub + "</head>")
        (tmp_path / f"{name}.html").write_text(source, encoding="utf-8")
    probe = """
<iframe id="settings" src="settings.html"></iframe>
<iframe id="vod" src="/iptv?tab=vod"></iframe>
<iframe id="logos" src="/iptv?tab=logos"></iframe>
<iframe id="providers" src="iptv-settings.html"></iframe>
<iframe id="help" src="help.html"></iframe>
<iframe id="home" src="main.html" style="width:390px;height:850px"></iframe>
<iframe id="tv" src="favorites.html?tab=rules"></iframe>
<iframe id="epg" src="epg.html"></iframe>
<script>
async function loaded(frame) {
  if (frame.contentDocument.readyState === 'complete' &&
      frame.contentDocument.querySelector('.layout-toolbar, .epg-wrap')) return;
  await new Promise(resolve => frame.addEventListener('load', resolve, {once:true}));
}
async function run() {
  try {
    const frames = [...document.querySelectorAll('iframe')];
    await Promise.all(frames.map(loaded));
    for (const frame of frames) {
      const still = frame.contentDocument.createElement('style');
      still.textContent = '*{transition:none!important}';  // measure final sizes
      frame.contentDocument.head.append(still);
      const oldWidth = frame.style.width;
      frame.style.width = '1280px';
      const header = frame.contentDocument.querySelector('.header');
      const heights = [header, ...header.querySelectorAll('.btn, .select, .theme-toggle')]
        .filter(el => el.offsetParent || el === header)
        .map(el => Math.round(el.getBoundingClientRect().height));
      frame.style.width = oldWidth;
      if (heights[0] !== 60 || heights.slice(1).some(height => height !== 32))
        throw Error('inconsistent header: ' + frame.id + ' ' + heights);
    }
    const settings = frames[0].contentDocument;
    for (const panel of settings.querySelectorAll('.tab-panel')) {
      const cards = [...panel.children].filter(el => el.classList.contains('card'));
      if (cards.length >= 2 && !panel.querySelector(':scope > .layout-toolbar'))
        throw Error('missing toolbar: ' + panel.id);
    }
    for (const frame of frames.slice(1, 7)) {
      if (!frame.contentDocument.querySelector('.layout-toolbar')) throw Error('missing ' + frame.id);
    }
    for (const [frame, tab] of [[frames[1], 'vod'], [frames[2], 'logos']]) {
      const doc = frame.contentDocument, scope = doc.querySelector('main');
      scope.querySelector('.layout-toolbar button').click();
      scope.querySelector('.card .layout-controls button:nth-child(2)').click();
      if (!frame.contentWindow.localStorage.getItem('e2proxy-layout-v1:/iptv:' + tab + ':main'))
        throw Error('missing separate order: ' + tab);
    }
    const home = frames[5].contentDocument;
    const video = home.querySelector('#player'), player = home.querySelector('#home-player');
    home.querySelector('.header-right .layout-toolbar button').click();
    home.querySelector('#home-channels .layout-controls button:nth-child(2)').click();
    if (video !== home.querySelector('#player') || !player.contains(video) ||
        player.style.order !== '0' || !video.isConnected)
      throw Error('home layout interrupted the player');
    if (player.getBoundingClientRect().height < frames[5].contentWindow.innerHeight * .49)
      throw Error('mobile player is too short');
    const tv = frames[6].contentDocument;
    if (!tv.querySelector('#workspace-sources > .layout-toolbar') ||
        !tv.querySelector('#workspace-rules > .layout-toolbar'))
      throw Error('media cards missing customization');
    tv.querySelector('#workspace-tv > .layout-toolbar button').click();
    if (!tv.querySelector('#media-list-panel .layout-controls button:nth-child(2)').disabled)
      throw Error('TV list can move past the hidden details');
    tv.querySelector('#media-detail').hidden = false;
    await new Promise(resolve => setTimeout(resolve, 0));
    tv.querySelector('#media-list-panel .layout-controls button:nth-child(2)').click();
    if (tv.querySelector('#media-detail').style.order !== '0')
      throw Error('TV boxes did not move');
    await new Promise(resolve => setTimeout(resolve, 100));
    const add = tv.querySelector('#policy-add');
    if (add.disabled) throw Error('rules did not load');
    add.click();
    const fields = tv.querySelectorAll('#policy-list input');
    for (const [field, value] of [[fields[0], 'test'], [fields[1], 'Test']]) {
      field.value = value;
      field.dispatchEvent(new frames[6].contentWindow.Event('input', {bubbles:true}));
    }
    tv.querySelector('#rules-save').click();
    await new Promise(resolve => setTimeout(resolve, 100));
    if (!frames[6].contentWindow.savedRules ||
        frames[6].contentWindow.savedRules.policies[0].id !== 'test')
      throw Error('rules could not be saved');
    const epg = frames[7].contentDocument;
    if (!epg.querySelector('.epg-wrap .epg-toolbar') || !epg.querySelector('.epg-wrap #epg-scroll'))
      throw Error('EPG timeline is not grouped with its controls');
    const panel = settings.querySelector('#tab-config');
    const cards = () => [...panel.children].filter(el => el.classList.contains('card') &&
      frames[0].contentWindow.getComputedStyle(el).display !== 'none');
    const original = cards()[0];
    if (frames[0].contentWindow.getComputedStyle(panel.querySelectorAll('.layout-toolbar button')[1]).display !== 'none')
      throw Error('reset visible outside edit mode');
    panel.querySelector('.layout-toolbar button').click();
    cards()[0].querySelectorAll('.layout-controls button')[1].click();
    if (cards()[1] !== original)
      throw Error('card did not move');
    const saved = frames[0].contentWindow.localStorage.getItem('e2proxy-layout-v1:/settings.html:tab-config');
    if (!saved) throw Error('not saved');
    frames[0].src = 'settings.html?reload=1';
    await new Promise(resolve => frames[0].addEventListener('load', resolve, {once:true}));
    const restored = frames[0].contentDocument.querySelector('#tab-config');
    const restoredCards = () => [...restored.children].filter(el => el.classList.contains('card') &&
      frames[0].contentWindow.getComputedStyle(el).display !== 'none');
    if (!restoredCards()[1].querySelector('#logo-public-url')) throw Error('not restored');
    restored.querySelector('.layout-toolbar button').click();
    restored.querySelectorAll('.layout-toolbar button')[1].click();
    if (!restoredCards()[0].querySelector('#logo-public-url'))
      throw Error('not reset');
    document.body.dataset.result = 'ok';
  } catch (error) { document.body.dataset.result = error.message; }
}
run();
</script>
"""
    (tmp_path / "layout.html").write_text(probe, encoding="utf-8")
    class Handler(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/iptv?tab=vod":
                self.path = "/iptv.html"
            elif self.path == "/iptv?tab=logos":
                self.path = "/iptv-logos.html"
            super().do_GET()

    handler = functools.partial(Handler, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = subprocess.run(
            [shutil.which("google-chrome") or shutil.which("chromium"), "--headless", "--no-sandbox",
             "--disable-gpu", f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=5000",
             "--dump-dom", f"http://127.0.0.1:{server.server_port}/layout.html"],
            capture_output=True, text=True, timeout=30)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-result="ok"' in result.stdout, result.stdout[-3000:]


def test_iptv_workspace_routes_keep_shared_navigation_and_settings_isolated(server):
    from conftest import http
    _, main = http(server + "/")
    assert 'data-i18n="nav.iptv">Media Management' in main
    for tab, control in (("vod", "vod-provider"), ("channels", "media-list"),
                         ("logos", "cm-list"), ("settings", "iptv-providers")):
        status, body = http(server + "/iptv?tab=" + tab)
        assert status == 200 and f'id="{control}"' in body
        for name in ("channels", "vod", "settings", "rules"):
            assert f'href="/iptv?tab={name}"' in body
        assert 'aria-current="page"' in body
        assert body.count('class="media-workspace-nav"') == 1
        assert 'data-i18n="hub.title">Media Management' in body
        assert 'media-workspace-content' in body
        if tab == "settings":
            assert 'id="config-json"' not in body and 'id="tab-recording"' not in body
            assert 'id="xtream-provider"' in body and 'id="jfsync-key"' in body


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
@pytest.mark.parametrize("width", [390, 1280])
def test_media_workspace_navigation_has_same_rendered_geometry(tmp_path, monkeypatch, width):
    import functools
    import http.server
    import threading
    from e2proxy.webui import base

    monkeypatch.setattr(base, "_role", lambda: "both")
    pages = _pages()
    frames = []
    stub = """<script>localStorage.setItem('e2proxy-lang', 'en');
      window.fetch = async () => ({ok:true,json:async () => ({ok:true,providers:[],
        movies:[],series:[],folders:[],channels:[],total:0,more:false,
        policies:[],profiles:[],nodes:[],refresh:{running:false},items:[]})});</script>"""
    for page in ("iptv", "favorites", "iptv-logos", "iptv-settings"):
        source = pages[page]().replace("</head>", stub + "</head>")
        (tmp_path / f"{page}.html").write_text(source, encoding="utf-8")
        frames.append(f'<iframe style="width:{width}px;height:900px" src="{page}.html"></iframe>')
    probe = """
<script>
async function check() {
  const frames = [...document.querySelectorAll('iframe')];
  await Promise.all(frames.map(f => f.contentDocument.querySelector('.media-workspace-nav') ?
    Promise.resolve() : new Promise(resolve => f.addEventListener('load', resolve))));
  const values = frames.map((f, index) => {
    const doc = f.contentDocument, win = f.contentWindow;
    function box(selector) {
      const el = doc.querySelector(selector), r = el.getBoundingClientRect(), s = win.getComputedStyle(el);
      return [r.x, r.y, r.width, r.height, s.fontFamily, s.fontSize, s.fontWeight, s.lineHeight];
    }
    return [box('.media-workspace-title'), box('.media-workspace-tabs'),
      ...[...doc.querySelectorAll('.media-workspace-tabs a')].map(a => {
        const r = a.getBoundingClientRect(); return [r.x, r.y, r.width, r.height];
      }), box('.media-workspace-content').slice(0, 3)];
  });
  document.body.dataset.aligned = String(values.every(v => JSON.stringify(v) === JSON.stringify(values[0])));
  const favorites = frames[1].contentDocument;
  const header = favorites.querySelector('.header-right').getBoundingClientRect();
  document.body.dataset.actionsVisible = String(
    [...favorites.querySelectorAll('.header-right .btn')].every(button => {
      const r = button.getBoundingClientRect();
      return r.left >= header.left && r.right <= header.right;
    }));
  document.body.dataset.measurements = JSON.stringify(values);
}
check();
</script>"""
    page = tmp_path / "layout.html"
    page.write_text("<!doctype html><html><body>" + "".join(frames) + probe + "</body></html>",
                    encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = subprocess.run(
            [browser, "--headless", "--no-sandbox", "--disable-gpu",
             f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=2000",
             "--dump-dom", f"http://127.0.0.1:{server.server_port}/layout.html"],
            capture_output=True, text=True, timeout=30)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-aligned="true"' in result.stdout, result.stdout[-3000:]
    assert 'data-actions-visible="true"' in result.stdout, result.stdout[-3000:]


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
@pytest.mark.parametrize("tab", ["vod", "settings"])
def test_iptv_workspace_delivery_and_provider_controls_in_browser(tmp_path, tab):
    from e2proxy.webui.page_iptv import build_iptv_ui
    from e2proxy.webui.page_settings import build_settings_ui
    stub = """
<script>
window.errors = [];
window.catalogUpdates = [];
window.catalogResult = {running:false,result:true};
localStorage.setItem('e2proxy-lang', 'en');
window.onerror = message => window.errors.push(message);
window.fetch = async (url, options) => {
  let data = {ok:true};
  if (url === '/api/iptv/providers') data.providers = [
    {id:'p',name:'Demo',url:'https://example.invalid',username:'demo',has_password:true,
     catalog_limits_mb:{live:16,movies:32,series:48}},
    {id:'q',name:'Other',url:'https://example.invalid',username:'demo',has_password:true,
     catalog_limits_mb:{live:16,movies:32,series:48}}];
  if (url === '/api/xtream/settings') Object.assign(data, {
    enabled:false,username:'',has_password:false,provider_id:'p',max_connections:1});
  if (url === '/api/jellyfin/sync/settings') Object.assign(data, {
    enabled:false,url:'',has_api_key:false});
  if (url === '/api/iptv/plex') Object.assign(data, {providers:[{id:'p',name:'Demo'}],movies:[],series:[
    {id:'7',provider_id:'p',name:'Mobland',provider_name:'Demo',mode:'all',seasons:[],
      episodes:[],delivery:{total:3,ready:0,pending:1,checked:1,
        failures:[{error:'HTTP 406',count:1},{error:'empty',count:1}]}}],
    folders:[],plexfs_path:'/iptv/plexfs/',pending_sizes:3,active_streams:0,
    max_streams:1,section_id:'',refresh:{running:false}});
  if (url.startsWith('/api/iptv/catalog?')) Object.assign(data, {items:[],more:false});
  if (url === '/api/iptv/catalog/update') window.catalogUpdates.push(JSON.parse(options.body));
  if (url.startsWith('/api/iptv/catalog/status?')) Object.assign(data, window.catalogResult);
  return {ok:true,json:async () => data};
};
</script>
"""
    probe = """
<script>
(async () => {
  await new Promise(resolve => setTimeout(resolve, 100));
  const settings = !!document.getElementById('iptv-providers');
  let passed;
  if (settings) {
    const provider = document.querySelector('#iptv-providers > details');
    provider.open = true;
    await new Promise(resolve => setTimeout(resolve, 50));
    const initial = document.getElementById('iptv-name').value === 'Demo' &&
      document.getElementById('xtream-provider').value === 'p' &&
      getComputedStyle(document.getElementById('tab-iptv')).display !== 'none' &&
      !document.getElementById('config-json');
    const second = document.querySelectorAll('#iptv-providers > details')[1];
    second.open = true;
    await new Promise(resolve => setTimeout(resolve, 50));
    window.catalogResult = {running:false,result:false,stage:'epg',reason:'empty_epg',
                            completed:['live','movies','series']};
    Array.from(second.querySelectorAll('button')).find(
      button => button.textContent === 'Update catalogue now').click();
    await new Promise(resolve => setTimeout(resolve, 50));
    passed = initial && window.catalogUpdates.length === 1 && window.catalogUpdates[0].id === 'q' &&
      second.textContent.includes('Channels, movies and series updated') &&
      second.textContent.includes('Provider XMLTV contains no programmes');
  } else {
    const row = document.querySelector('#vod-selected .selected-row');
    document.getElementById('vod-catalog-refresh').click();
    await new Promise(resolve => setTimeout(resolve, 50));
    passed = row.textContent.includes('Mobland') &&
      row.textContent.includes('HTTP 406') && row.textContent.includes('0 bytes') &&
      row.textContent.includes('1 waiting') && row.querySelectorAll('button').length === 4 &&
      row.querySelector('.display-name-input').placeholder === 'Mobland' &&
      window.catalogUpdates.length === 1 && window.catalogUpdates[0].id === 'p' &&
      document.getElementById('vod-catalog-refresh-status').textContent === 'Catalogue updated.';
    window.catalogResult = {running:false,result:false,stage:'epg',reason:'empty_epg',
                            completed:['live','movies','series']};
    document.getElementById('vod-catalog-refresh').click();
    await new Promise(resolve => setTimeout(resolve, 50));
    passed = passed && document.getElementById('vod-catalog-refresh-status').textContent
      .includes('Provider XMLTV contains no programmes');
  }
  document.body.dataset.uiResult = String(passed && window.errors.length === 0);
  document.body.dataset.uiError = window.errors.join(';');
})();
</script>
"""
    page = tmp_path / "workspace.html"
    body = build_settings_ui(iptv_mode=True) if tab == "settings" else build_iptv_ui()
    page.write_text(body.replace("</head>", stub + "</head>")
                   .replace("</body>", probe + "</body>"), encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=2000",
         "--dump-dom", page.as_uri()], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-ui-result="true"' in result.stdout, result.stdout[-2000:]


@pytest.fixture(params=[False, True], ids=["recorder-off", "recorder-on"])
def recorder_mode(request, monkeypatch):
    import e2proxy.recorder as rec
    monkeypatch.setattr(rec, "is_enabled", lambda: request.param)
    import e2proxy.webui.page_epg as pe
    monkeypatch.setattr(pe, "recorder_enabled", lambda: request.param)
    return request.param


def test_builtin_selfcheck_clean(recorder_mode):
    assert webui_selfcheck() == []


def test_container_ui_selftest_checks_current_plex_warning(server, monkeypatch):
    import selftest

    monkeypatch.setattr(selftest, "BASE", server)
    selftest.check_ui()
    get = selftest.get

    def without_warning(path, timeout=5):
        status, body = get(path, timeout)
        return status, body.replace("remain to be verified", "verified")

    monkeypatch.setattr(selftest, "get", without_warning)
    with pytest.raises(AssertionError, match="Plex compatibility warning missing"):
        selftest.check_ui()


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_favorite_controls_fit_narrow_panel(tmp_path):
    from e2proxy.webui import page_favorites

    html = page_favorites.build_favorites_ui([])
    stub = """
<script>
window.fetch = async url => ({ok:true, json:async () =>
  url.startsWith('/api/media/channels?') ? {ok:true, total:1, more:false,
    folders:[{id:'favorites',name:'Favorites'}], channels:[{channel_id:'id1',
    ref:'sat:1', name:'A very long news channel name', folders:['favorites'],
    source_bindings:[{ref:'sat:1'}], sources:[], jellyfin:true, plex:true, enigma:true}]}
  : url === '/api/channel-media/logos' ? {ok:true,logos:[]}
  : url === '/api/channel-media/online-feeds' ? {ok:true,feeds:[]}
  : {ok:true}});
</script>
"""
    probe = """
<script>
(async () => {
  await new Promise(resolve => setTimeout(resolve, 100));
  document.querySelector('#media-list .media-row').click();
  const panel = document.getElementById('media-detail');
  const results = [300, 240].map(width => {
    panel.style.width = width + 'px';
    return ['general', 'bindings', 'metadata', 'exports'].every(tab => {
      document.querySelector(`[data-detail-tab="${tab}"]`).click();
      const bounds = panel.getBoundingClientRect();
      return [...panel.querySelectorAll('button,input,select,fieldset')].every(el => {
        const r = el.getBoundingClientRect();
        return !r.width || (r.left >= bounds.left - 1 && r.right <= bounds.right + 1);
      }) && panel.scrollWidth <= panel.clientWidth + 1;
    });
  });
  document.body.dataset.layoutResult = results.join(',');
})().catch(error => document.body.dataset.uiError = String(error));
</script>
"""
    page = tmp_path / "favorites.html"
    page.write_text(html.replace("</head>", stub + "</head>").replace("</body>", probe + "</body>"),
                    encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=3000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-layout-result="true,true"' in result.stdout


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
@pytest.mark.parametrize("scope", ["selected", "all"])
def test_favorite_jellyfin_toggle_saves_opt_in(tmp_path, monkeypatch, scope):
    import copy
    import html as html_module
    from e2proxy import config, extensions, favorites, jellyfin_sync, unified_channels
    from e2proxy.webui import page_favorites

    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(tmp_path / "favorites.json"))
    monkeypatch.setattr(favorites, "_notify_jellyfin", lambda: None)
    monkeypatch.setattr(jellyfin_sync, "notify", lambda: None)
    monkeypatch.setattr(unified_channels, "schedule_epg_refresh", lambda: None)
    folder = {"id": "favorites", "name": "Favoriten", "position": 0, "jellyfin": True,
              "plex": True, "enigma": True, "jellyfin_scope": scope}
    monkeypatch.setattr(config, "_config", {"channel_folders": [folder]})

    def update_config(cfg):
        monkeypatch.setattr(config, "_config", copy.deepcopy(cfg))
        return True

    monkeypatch.setattr(config, "update_config", update_config)
    monkeypatch.setattr(favorites, "update_config", update_config)
    assert favorites.save_favorites([
        {"ref": "1:0:1:A", "name": "On", "folders": ["favorites"], "sources": ["iptv:p:1"],
         "group": "Old", "category": "news", "jellyfin": False, "plex": True, "enigma": False},
        {"ref": "1:0:1:B", "name": "Other", "folders": ["favorites"],
         "jellyfin": False, "plex": True, "enigma": True},
    ])
    target_id = favorites.get_favorites()[0]["channel_id"]
    html = page_favorites.build_favorites_ui([])
    stub = """
<script>
window.saved = []; window.calls = [];
window.confirm = () => true;
window.items = [{channel_id:__TARGET_ID__, ref:'1:0:1:A', name:'On', folders:['favorites'],
  sources:['iptv:p:1'], source_bindings:[{ref:'1:0:1:A'},{ref:'iptv:p:1'}],
  group:'Old', category:'news', jellyfin:false, plex:true, enigma:false},
 {channel_id:'id2',ref:'sat:2',name:'Other',folders:['favorites'],
  sources:[],source_bindings:[{ref:'sat:2'}],jellyfin:false,plex:true,enigma:true}];
window.folderData = [{id:'favorites',name:'Favoriten',position:0,jellyfin:true,
  plex:true,enigma:true,jellyfin_scope:__SCOPE__}];
window.fetch = async (url, options) => {
  window.calls.push([url,options ? options.method : 'GET']);
  let data = {ok:true};
  if (url.startsWith('/api/media/channels?'))
    data = {ok:true,channels:window.items,folders:window.folderData,total:2,more:false};
  else if (url === '/api/media/channel' && options) {
    const body = JSON.parse(options.body); window.saved.push(body);
    if (body.jellyfin_edit && window.folderData[0].jellyfin_scope === 'all') {
      window.items[1].jellyfin = true;
      window.folderData[0].jellyfin_scope = 'selected';
    }
    window.items[0] = body.channel;
    data = {ok:true,channel:body.channel};
  } else if (url === '/api/channel-media/logos') data = {ok:true,logos:[]};
  else if (url === '/api/channel-media/online-feeds') data = {ok:true,feeds:[]};
  return {ok:true, json:async () => data};
};
</script>
""".replace("__SCOPE__", json.dumps(scope)).replace("__TARGET_ID__", json.dumps(target_id))
    probe = """
<script>
window.onerror = message => { document.body.dataset.uiError = message; };
(async () => {
  const wait = () => new Promise(resolve => setTimeout(resolve, 100));
  await wait();
  document.querySelector('#media-list .media-row').click();
  document.querySelector('[data-detail-tab="exports"]').click();
  const flags = [...document.querySelectorAll('#edit-exports input')];
  const scope = __SCOPE__;
  const initial = flags.map(input => input.checked).join('/');
  flags.forEach(input => input.click());
  document.getElementById('media-save').click(); await wait();
  const first = JSON.parse(JSON.stringify(window.saved[0]));
  const correct = first.jellyfin_edit === true &&
    first.channel.jellyfin === (scope === 'selected') &&
    first.channel.plex === false && first.channel.enigma === true &&
    first.channel.group === 'Old' && first.channel.category === 'news' &&
    first.channel.sources[0] === 'iptv:p:1';
  const migration = window.folderData[0].jellyfin_scope === 'selected' &&
    window.items[1].jellyfin === (scope === 'all');
  const firstPost = window.calls.findIndex(([url, method]) => url === '/api/media/channel' && method === 'POST');
  const freshRead = window.calls.slice(0, firstPost).some(([url]) => url.includes('/api/media/channels?') && url.includes('limit=100'));
  window.items[0].category = 'updated-elsewhere';
  const name = document.getElementById('edit-name');
  name.value = 'Mein Sender'; name.dispatchEvent(new Event('input'));
  document.getElementById('media-save').click(); await wait();
  const second = window.saved[1];
  const preserved = second.jellyfin_edit === false && second.channel.name === 'Mein Sender' &&
    second.channel.custom_name === true && second.channel.category === 'updated-elsewhere' &&
    second.channel.group === 'Old' && second.channel.plex === false && second.channel.enigma === true;
  document.body.dataset.uiResult = [initial,correct,migration,freshRead,preserved].join(',');
  document.body.dataset.firstPayload = JSON.stringify(first);
})().catch(error => document.body.dataset.uiError = String(error));
</script>
""".replace("__SCOPE__", json.dumps(scope))
    page = tmp_path / "favorites.html"
    page.write_text(html.replace("</head>", stub + "</head>").replace("</body>", probe + "</body>"),
                    encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=3000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    initial = "false/true/false" if scope == "selected" else "true/true/false"
    assert f'data-ui-result="{initial},true,true,true,true"' in result.stdout, result.stdout[-3000:]
    encoded = re.search(r'data-first-payload="([^"]*)"', result.stdout)
    assert encoded, result.stdout[-3000:]
    payload = json.loads(html_module.unescape(encoded.group(1)))
    response = unified_channels.channel_api(extensions.Request("POST", "", {}, payload, "127.0.0.1"))
    assert response["ok"], response
    stored = favorites.get_favorites()
    assert favorites.channel_folder_definitions()[0]["jellyfin_scope"] == "selected"
    assert stored[0]["jellyfin"] is (scope == "selected")
    assert stored[1]["jellyfin"] is (scope == "all")
    assert stored[0]["plex"] is False and stored[0]["enigma"] is True
    assert stored[0]["group"] == "Old" and stored[0]["category"] == "news"


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
@pytest.mark.parametrize("page_name", ["main", "favorites"])
def test_bouquet_channels_load_only_when_opened(page_name, monkeypatch, tmp_path):
    from e2proxy.webui import page_favorites, page_main

    favorites = [{"ref": "sat:1", "name": "Existing", "group": "Old", "category": "news"}]
    if page_name == "main":
        monkeypatch.setattr(page_main, "get_favorites", lambda: favorites)
        html = page_main.build_web_ui([])
    else:
        html = page_favorites.build_favorites_ui([])
    stub = """
<script>
window.calls = [];
window.saved = null;
window.fetch = async (url, options) => {
  window.calls.push(url);
  let data = {ok:true};
  if (url.includes('/api/channel-bouquets?source=iptv'))
    data = {ok:true, missing_names:[], bouquets:[
      {source:'iptv', provider:'p1', provider_name:'Provider', id:'3', name:'News', count:1}]};
  else if (url.includes('/api/channel-bouquets?source=sat'))
    data = {ok:true, missing_names:[], bouquets:[]};
  else if (url.startsWith('/api/channel-bouquet?'))
    data = {ok:true, items:[{ref:'iptv:p1:1', name:'Sky News'}], more:false};
  else if (url === '/api/media/rules') data = {ok:true,nodes:[],receivers:[],providers:[{id:'p1',name:'Provider'}]};
  else if (url === '/api/channel-media/logos') data = {ok:true,logos:[]};
  else if (url === '/api/channel-media/online-feeds') data = {ok:true,feeds:[]};
  else if (url.startsWith('/api/media/channels?'))
    data = {ok:true,channels:[],folders:[],total:0,more:false};
  return {ok:true, json:async () => data};
};
window.prompt = () => 'New';
</script>
"""
    probe = """
<script>
window.onerror = message => { document.body.dataset.uiError = message; };
(async () => {
  await new Promise(resolve => setTimeout(resolve, 100));
  const before = !window.calls.some(url => url.startsWith('/api/channel-bouquet?'));
  const isMedia = !!document.getElementById('media-add');
  if (isMedia) {
    const groupsBefore = !window.calls.some(url => url.startsWith('/api/channel-bouquets?'));
    if (!groupsBefore) { document.body.dataset.uiError = 'picker preloaded bouquets'; return; }
    document.getElementById('media-add').click(); await new Promise(resolve => setTimeout(resolve, 100));
    const source = document.getElementById('picker-source');
    source.value = 'iptv:p1'; source.dispatchEvent(new Event('change'));
  } else {
    const group = document.querySelector('[data-bouquet] .group-label');
    if (!group) { document.body.dataset.uiError = 'missing bouquet'; return; }
    group.click();
  }
  await new Promise(resolve => setTimeout(resolve, 100));
  const loaded = (isMedia ? document.getElementById('picker-list') :
    document.querySelector('[data-bouquet] .group-rows')).textContent.includes('Sky News');
  let lazy = window.calls.filter(url => url.startsWith('/api/channel-bouquet?')).length === 1;
  if (!isMedia) {
    const group = document.querySelector('[data-bouquet] .group-label');
    group.click(); group.click();
    await new Promise(resolve => setTimeout(resolve, 100));
    lazy = lazy && window.calls.filter(url => url.startsWith('/api/channel-bouquet?')).length === 1;
  }
  document.body.dataset.uiResult = [before, loaded, lazy].join(',');
})().catch(error => document.body.dataset.uiError = String(error));
</script>
"""
    page = tmp_path / f"{page_name}.html"
    page.write_text(html.replace("</head>", stub + "</head>").replace("</body>", probe + "</body>"),
                    encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=3000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-ui-result="true,true,true"' in result.stdout, result.stdout[-3000:]


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_favorites_bouquets_expand_inline_and_keep_editing(tmp_path):
    from e2proxy.webui import page_favorites

    html = page_favorites.build_favorites_ui([])
    stub = """
<script>
window.calls = [];
window.saved = null;
window.failedOnce = false;
window.favorite = {channel_id:'id1', ref:'sat:1', name:'Existing', group:'Old', category:'news',
  channel_number:8, folders:['favorites'], sources:['iptv:p:existing'], logo_name:'News Logo',
  source_bindings:[{ref:'sat:1'},{ref:'iptv:p:existing'}], jellyfin:false,plex:true,enigma:false};
window.fetch = async (url, options) => {
  window.calls.push(url);
  let data = {ok:true};
  if (url.includes('/api/channel-bouquets?source=iptv'))
    data = {ok:true, missing_names:[], bouquets:[
      {source:'iptv', provider:'p', provider_name:'Provider', id:'1', name:'News', count:51},
      {source:'iptv', provider:'p', provider_name:'Provider', id:'2', name:'World', count:2},
      {source:'iptv', provider:'p', provider_name:'Provider', id:'3', name:'Retry', count:1}]};
  else if (url.includes('/api/channel-bouquets?source=sat'))
    data = {ok:true, bouquets:[]};
  else if (url.startsWith('/api/channel-bouquet?')) {
    const params = new URL(url, location.href).searchParams;
    if (params.get('category') === '1' && params.get('offset') === '0')
      data = {ok:true, items:Array.from({length:50}, (_,i) => ({ref:'iptv:p:'+i,name:'News '+i})), more:true};
    else if (params.get('category') === '1')
      data = {ok:true, items:[{ref:'iptv:p:50',name:'News 50'}], more:false};
    else if (params.get('category') === '3' && !window.failedOnce) {
      window.failedOnce = true;
      return {ok:false, json:async () => ({ok:false})};
    } else if (params.get('category') === '3')
      data = {ok:true, items:[{ref:'iptv:p:retry',name:'Recovered'}], more:false};
    else data = {ok:true, items:[{ref:'iptv:p:existing',name:'Existing source'},
      {ref:'iptv:p:other',name:'Other'}], more:false};
  } else if (url === '/api/media/rules') data = {ok:true,nodes:[],receivers:[],providers:[{id:'p',name:'Provider'}]};
  else if (url === '/api/channel-media/logos') data = {ok:true,logos:[]};
  else if (url === '/api/channel-media/online-feeds') data = {ok:true,feeds:[]};
  else if (url.startsWith('/api/media/channels?'))
    data = {ok:true,channels:[window.favorite],folders:[{id:'favorites',name:'Favorites',
      jellyfin:true,plex:true,enigma:true,jellyfin_scope:'selected'}],total:1,more:false};
  else if (url === '/api/media/channel' && options) {
    window.saved = JSON.parse(options.body);
    window.favorite = window.saved.channel; data = {ok:true,channel:window.favorite};
  }
  return {ok:true, json:async () => data};
};
</script>
"""
    probe = """
<script>
window.onerror = message => { document.body.dataset.uiError = message; };
(async () => {
  const wait = () => new Promise(resolve => setTimeout(resolve, 100));
  await wait();
  const initial = document.querySelectorAll('#media-list .media-row').length === 1 &&
    !window.calls.some(u => u.startsWith('/api/channel-bouquet?')) &&
    window.calls.some(u => u.startsWith('/api/media/channels?') && u.includes('limit=25'));
  document.querySelector('#media-list .media-row').click();
  const name = document.getElementById('edit-name');
  name.value = 'Renamed'; name.dispatchEvent(new Event('input'));
  document.querySelector('[data-detail-tab="bindings"]').click();
  document.getElementById('add-binding').click(); await wait();
  const source = document.getElementById('picker-source');
  source.value = 'iptv:p'; source.dispatchEvent(new Event('change')); await wait();
  const first = document.querySelectorAll('#picker-list .media-row').length === 50 &&
    window.calls.filter(u => u.startsWith('/api/channel-bouquet?')).length === 1;
  document.getElementById('picker-more').click(); await wait();
  const requests = window.calls.filter(u => u.startsWith('/api/channel-bouquet?'));
  const paged = document.querySelectorAll('#picker-list .media-row').length === 51 &&
    document.getElementById('picker-more').disabled && requests.length === 2 &&
    requests[0].includes('offset=0') && requests[1].includes('offset=50');
  const group = document.getElementById('picker-group');
  group.value = '2'; group.dispatchEvent(new Event('change')); await wait();
  const failed = !!document.getElementById('picker-status').textContent && window.failedOnce;
  document.getElementById('picker-search').click(); await wait();
  const retried = failed && document.getElementById('picker-list').textContent.includes('Recovered');
  group.value = '1'; group.dispatchEvent(new Event('change')); await wait();
  document.querySelector('#picker-list .media-row').click();
  const duplicate = draft.source_bindings.length === 2 && name.value === 'Renamed';
  document.getElementById('add-binding').click(); await wait();
  source.value = 'iptv:p'; source.dispatchEvent(new Event('change')); await wait();
  group.value = '1'; group.dispatchEvent(new Event('change')); await wait();
  document.querySelectorAll('#picker-list .media-row')[1].click();
  const linked = draft.source_bindings.length === 3 && draft.sources.includes('iptv:p:other');
  document.getElementById('media-save').click(); await wait();
  const saved = window.saved && window.saved.jellyfin_edit === false &&
    window.saved.channel.name === 'Renamed' && window.saved.channel.custom_name === true &&
    window.saved.channel.category === 'news' && window.saved.channel.group === 'Old' &&
    window.saved.channel.channel_number === 8 && window.saved.channel.logo_name === 'News Logo' &&
    window.saved.channel.enigma === false && window.saved.channel.sources.includes('iptv:p:other') &&
    window.saved.channel.sources.includes('iptv:p:existing');
  document.body.dataset.uiResult = [initial,first,paged,retried,duplicate,linked,saved].join(',');
})().catch(error => document.body.dataset.uiError = String(error));
</script>
"""
    page = tmp_path / "favorites-expand.html"
    page.write_text(html.replace("</head>", stub + "</head>").replace("</body>", probe + "</body>"),
                    encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--window-size=375,800",
         "--virtual-time-budget=5000", "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-ui-result="true,true,true,true,true,true,true"' in result.stdout, result.stdout[-3000:]


def test_main_page_does_not_poll_iptv_capacity(monkeypatch):
    from e2proxy.webui import page_main

    monkeypatch.setattr(page_main, "get_favorites", lambda: [])
    html = page_main.build_web_ui([])
    assert 'id="iptv-slots"' not in html
    assert "refreshIptvSlots" not in html
    assert "/api/iptv/test" not in html
    assert 'href="/iptv"' in html


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_logo_server_settings_save_in_browser(tmp_path):
    from e2proxy.webui.page_settings import build_settings_ui

    stub = """
<script>
localStorage.setItem('e2proxy-lang', 'en');
window.savedLogoUrl = null;
window.fetch = async (url, options) => {
  if (url === '/api/logo-server/settings') window.savedLogoUrl = JSON.parse(options.body).url;
  return {ok:true,json:async () => ({ok:true,receivers:[],providers:[]})};
};
</script>
"""
    probe = """
<script>
(async () => {
  document.getElementById('logo-public-url').value = 'https://logos.example.com';
  document.querySelector('[onclick="saveLogoServer()"]').click();
  await new Promise(resolve => setTimeout(resolve, 200));
  document.body.dataset.logoResult = window.savedLogoUrl === 'https://logos.example.com';
})();
</script>
"""
    page = tmp_path / "settings-logo.html"
    page.write_text(build_settings_ui().replace("</head>", stub + "</head>")
                    .replace("</body>", probe + "</body>"), encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--window-size=1280,900",
         "--virtual-time-budget=3000", "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-logo-result="true"' in result.stdout, result.stdout[-3000:]


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_main_page_adds_iptv_favorite_without_starting_playback(monkeypatch, tmp_path):
    from e2proxy.webui import page_main

    monkeypatch.setattr(page_main, "get_favorites", lambda: [{
        "ref": "sat:1", "name": "News", "sources": ["iptv:p:existing"],
    }])
    html = page_main.build_web_ui([])
    stub = """
<script>
window.addCalls = [];
window.fetch = async (url, options) => {
  let data = {ok:true};
  if (url.includes('/api/channel-bouquets?source=iptv'))
    data = {ok:true, missing_names:[], bouquets:[
      {source:'iptv', provider:'p', provider_name:'Provider', id:'1', name:'News', count:3}]};
  else if (url.includes('/api/channel-bouquets?source=sat'))
    data = {ok:true, bouquets:[]};
  else if (url.startsWith('/api/channel-bouquet?'))
    data = {ok:true, items:[
      {ref:'iptv:p:existing', name:'Already'},
      {ref:'iptv:p:new', name:'New & News'},
      {ref:'iptv:p:failure', name:'Failure'}], more:false};
  else if (url === '/api/favorites/add') {
    const item = JSON.parse(options.body);
    window.addCalls.push(item);
    if (item.ref === 'iptv:p:failure') return {ok:false, json:async () => ({ok:false, message:'failed'})};
    data = {ok:true, added:true};
  }
  return {ok:true, json:async () => data};
};
</script>
"""
    probe = """
<script>
window.onerror = message => { document.body.dataset.uiError = message; };
(async () => {
  await new Promise(resolve => setTimeout(resolve, 100));
  document.querySelector('[data-bouquet] .group-label').click();
  await new Promise(resolve => setTimeout(resolve, 100));
  const rows = [...document.querySelectorAll('[data-bouquet] .channel-row')];
  const already = rows[0].querySelector('.btn-favorite').disabled;
  rows[1].querySelector('.btn-favorite').click();
  await new Promise(resolve => setTimeout(resolve, 100));
  const added = window.addCalls.length === 1 && window.addCalls[0].ref === 'iptv:p:new'
    && window.addCalls[0].name === 'New & News'
    && rows[1].querySelector('.btn-favorite').disabled
    && document.querySelector('#group-favorites .ch-name').textContent === 'New & News'
    && document.querySelector('#group-favorites .group-count').textContent === '1'
    && document.getElementById('favorite-count').textContent === '1';
  const notPlaying = activeRow === null && !document.getElementById('player').getAttribute('src');
  rows[2].querySelector('.btn-favorite').click();
  await new Promise(resolve => setTimeout(resolve, 100));
  const failed = !rows[2].querySelector('.btn-favorite').disabled
    && document.getElementById('toast').className.includes('error')
    && document.querySelector('#group-favorites .group-count').textContent === '1';
  rows[1].querySelector('.ch-name').click();
  const webProfile = _watch.transcodeUrl.includes('&web_player=1')
    && (!_watch.direct || _watch.url.includes('web_direct=1') || _watch.url.includes('web-direct'));
  document.body.dataset.uiResult = [already, added, notPlaying, failed, webProfile].join(',');
})();
</script>
"""
    page = tmp_path / "main.html"
    page.write_text(html.replace("</head>", stub + "</head>").replace("</body>", probe + "</body>"),
                    encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=3000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-ui-result="true,true,true,true,true"' in result.stdout, result.stdout[-3000:]


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_main_page_lists_and_stops_iptv_streams_and_reconnects_player(monkeypatch, tmp_path):
    """IPTV viewers are visible and resettable from the main page; a dead player reconnects."""
    from e2proxy.webui import page_main

    monkeypatch.setattr(page_main, "get_favorites", lambda: [])
    html = page_main.build_web_ui([])
    stub = """
<script>
localStorage.setItem('e2proxy-lang', 'en');
window.stopCalls = []; window.toasts = []; window.streams = [
  {id:'lease:7', kind:'live', provider:'CandyCloud', name:'Das Erste <b>', item:'1', via:'',
   started:0, duration:75, bytes:3145728, stoppable:true,
   clients:[{node:'vienna', client:'192.168.88.72', app:'webui', since:0, transcode:true, profile:'Web-SD'}]}];
window.confirm = () => true;
window.fetch = async (url, options) => {
  let data = {ok:true};
  if (url === '/api/iptv/streams') data = {ok:true, streams:window.streams};
  else if (url === '/api/iptv/streams/stop') {
    window.stopCalls.push(JSON.parse(options.body).id); window.streams = [];
  } else if (url.startsWith('/api/channel-bouquets')) data = {ok:true, bouquets:[], missing_names:[]};
  else if (url === '/api/status') data = {receivers:[]};
  return {ok:true, json:async () => data};
};
</script>
"""
    probe = """
<script>
window.onerror = message => { document.body.dataset.uiError = message; };
const realToast = showToast;
showToast = (msg, type) => { window.toasts.push(type); realToast(msg, type); };
(async () => {
  await new Promise(resolve => setTimeout(resolve, 300));
  const bar = document.getElementById('iptv-bar');
  const entry = bar.querySelector('[data-iptv]');
  const listed = bar.classList.contains('show') && entry.textContent.includes('Das Erste <b>')
    && entry.textContent.includes('1 👁') && !entry.innerHTML.includes('<b>');
  entry.click();
  const body = document.getElementById('sm-body').textContent;
  const modal = document.getElementById('stream-modal').classList.contains('show')
    && body.includes('192.168.88.72') && body.includes('vienna →') && body.includes('CandyCloud') && body.includes('3.0 MB');
  document.querySelector('#sm-foot .btn-danger').click();
  await new Promise(resolve => setTimeout(resolve, 300));
  const stopped = window.stopCalls.join() === 'lease:7'
    && !bar.classList.contains('show')
    && !document.getElementById('stream-modal').classList.contains('show');
  const row = document.createElement('div');
  row.dataset.ref = 'iptv%3Ap%3A1'; row.dataset.chname = 'Das Erste';
  _directSupported = () => true;
  const realLoad = _loadPlayer, loads = [];
  _loadPlayer = url => { loads.push(url); realLoad(url); };
  startPlay(row);
  await new Promise(resolve => setTimeout(resolve, 60000));
  const src = document.getElementById('player').getAttribute('src');
  // direct play is tried first; its failure falls back to the transcode without
  // using a retry, then the transcode reconnects three times.
  const reconnected = loads[0].includes('profile=web-direct') && !loads[1].includes('web-direct')
    && !loads[1].includes('retry') && src.includes('&retry=3') && window.toasts.includes('error');
  stopStream();
  // A slow start is not a stall: direct gets 15 s, a transcode 45 s before a retry.
  loads.length = 0;
  _loadPlayer = url => { loads.push(url); _watch.started = false; _watch.loadedAt = Date.now(); };
  startPlay(row);
  await new Promise(resolve => setTimeout(resolve, 12000));
  const waitDirect = loads.length === 1;
  await new Promise(resolve => setTimeout(resolve, 18000));
  const fellBack = loads.length === 2 && !loads[1].includes('web-direct');
  await new Promise(resolve => setTimeout(resolve, 25000));
  const waitTranscode = loads.length === 2;
  await new Promise(resolve => setTimeout(resolve, 15000));
  const slowStart = waitDirect && fellBack && waitTranscode && loads.length === 3
    && loads[2].includes('&retry=1');
  document.body.dataset.uiResult = [listed, modal, stopped, reconnected, slowStart].join(',');
})().catch(error => { document.body.dataset.uiError = String(error); });
</script>
"""
    page = tmp_path / "main-iptv.html"
    page.write_text(html.replace("</head>", stub + "</head>").replace("</body>", probe + "</body>"),
                    encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=200000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-ui-result="true,true,true,true,true"' in result.stdout, result.stdout[-3000:]


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_log_component_filter_in_browser(monkeypatch, tmp_path):
    from e2proxy.webui import page_settings

    monkeypatch.setattr(page_settings, "get_config", lambda: {"receivers": []})
    html = page_settings.build_settings_ui()
    stub = "<script>window.fetch = async () => ({ok:true, json:async () => ({})});</script>"
    probe = """
<script>
setTimeout(() => {
  document.querySelectorAll('.log-component').forEach(el => {
    el.checked = ['iptv', 'recorder'].includes(el.value); });
  document.body.dataset.uiResult = String(
    logComponentQuery() === '&component=iptv&component=recorder' &&
    !document.getElementById('iptv-password') && typeof loadIptv === 'undefined');
}, 100);
</script>
"""
    page = tmp_path / "settings.html"
    page.write_text(html.replace("</head>", stub + "</head>").replace("</body>", probe + "</body>"),
                    encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=3000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert 'data-ui-result="true"' in result.stdout, result.stdout[-1500:]


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_iptv_settings_details_in_browser(monkeypatch, tmp_path):
    from e2proxy.webui import page_settings

    monkeypatch.setattr(page_settings, "get_config", lambda: {"receivers": []})
    html = page_settings.build_settings_ui(iptv_mode=True)
    stub = """
<script>
localStorage.setItem('e2proxy-lang', 'en');
window.detailCalls = 0;
window.catalogMode = '';
window.copiedUrl = '';
window.savedSchema = '';
Object.defineProperty(navigator, 'clipboard', {value:{writeText:async value => { window.copiedUrl = value; }}});
window.fetch = async (url, options) => {
  let data = {};
  if (url === '/api/iptv/providers') data = {providers: [{
    id:'demo', name:'Demo', url:'https://example.invalid', username:'demo',
    expires:'', stream:false, record:false, has_password:true, warning:'',
    catalog_limits_mb:{live:16,movies:32,series:48}
  }]};
  else if (url === '/api/xtream/settings') data = {
    enabled:false, username:'', has_password:false, provider_id:'', max_connections:1
  };
  else if (url === '/api/iptv/test') {
    window.detailCalls++;
    data = {ok:true, details:{status:'active', max_connections:2, active_connections:1}};
  } else if (url === '/api/iptv/catalog/url') {
    data = {ok:true, url:'https://example.invalid/player_api.php?password=top-secret'};
  } else if (url === '/api/iptv/providers/schema') {
    window.savedSchema = JSON.parse(options.body).schema_notes;
    data = {ok:true};
  } else if (url === '/api/iptv/catalog/inspect') {
    window.catalogMode = 'inspect';
    data = {ok:true};
  } else if (url === '/api/iptv/catalog/refresh') {
    window.catalogMode = 'import';
    data = {ok:true};
  } else if (url.startsWith('/api/iptv/catalog/status?')) {
    data = window.catalogMode === 'inspect'
      ? {ok:true, running:false, result:true, completed:[], mode:'inspect',
         sizes:{live:20*1024*1024, movies:72*1024*1024, series:71*1024*1024},
         total_bytes:163*1024*1024,
         provider_limit_bytes:{live:16*1024*1024,movies:32*1024*1024,series:48*1024*1024}}
      : {ok:true, running:false, result:true, completed:['live','movies','series','epg'],
         mode:'import', sizes:{live:1024, movies:2048, series:512}, total_bytes:3584};
  } else if (url.startsWith('/api/iptv/catalog?')) data = {ok:true, items:[], more:false};
  return {ok:true, json:async () => data};
};
</script>
"""
    probe = """
<script>
window.onerror = (message) => { document.body.dataset.uiError = message; };
(async () => {
  try {
  await loadIptv();
  const before = window.detailCalls;
  const provider = document.querySelector('#iptv-providers > details');
  provider.open = true;
  await new Promise(resolve => setTimeout(resolve, 30));
  const panel = provider.querySelector('details');
  panel.open = true;
  await new Promise(resolve => setTimeout(resolve, 30));
  const text = panel.textContent;
  const links = Array.from(panel.querySelectorAll('a'));
  const copy = Array.from(panel.querySelectorAll('button')).find(el => el.textContent === 'Copy URL');
  copy.click();
  await new Promise(resolve => setTimeout(resolve, 30));
  const schema = panel.querySelector('textarea');
  schema.value = 'channels: stream_id';
  Array.from(panel.querySelectorAll('button')).find(el => el.textContent === 'Save').click();
  await new Promise(resolve => setTimeout(resolve, 30));
  const limits = ['live','movies','series'].map(kind =>
    document.getElementById('iptv-catalog-limit-' + kind).value).join(',');
  addIptvUrl('https://second.invalid');
  const urls = Array.from(document.querySelectorAll('#iptv-urls input[type=url]')).map(el => el.value);
  const radios = document.querySelectorAll('#iptv-urls input[type=radio]');
  radios[1].click();
  await inspectIptvCatalog();
  await new Promise(resolve => setTimeout(resolve, 600));
  const measured = document.getElementById('iptv-catalog-status').textContent;
  await refreshIptvCatalog();
  await new Promise(resolve => setTimeout(resolve, 600));
  const imported = document.getElementById('iptv-catalog-status').textContent;
  document.body.dataset.uiResult = [
    before === 0, window.detailCalls === 1,
    text.includes('Maximum connections: 2'), text.includes('Active connections: 1'),
    text.includes('Not reported'), typeof logComponentQuery === 'undefined',
    limits === '16,32,48', measured.includes('Channels: 20.0 MB'),
    measured.includes('Total: 163.0 MB'),
    measured.split("These lists exceed").length === 2,
    measured.includes('Channels, Movies, Series'), imported.includes('Catalogue imported.'),
    links.length === 4 && links.every(link => link.href.includes('/api/iptv/catalog/download?')),
    window.copiedUrl.includes('top-secret') && !panel.textContent.includes('top-secret'),
    window.savedSchema === 'channels: stream_id',
    urls.join(',') === 'https://example.invalid,https://second.invalid',
    radios[1].checked && !radios[0].checked,
    provider.contains(document.getElementById('iptv-editor')),
    document.getElementById('xtream-provider').value === 'demo',
    document.getElementById('iptv-jellyfin-url').closest('details') !== null,
    document.querySelector('[data-i18n="xtream.warning"]').textContent.includes('HTTP')
  ].join(',');
  } catch (e) {
    document.body.dataset.uiError = e.stack || String(e);
  }
})();
</script>
"""
    page = tmp_path / "settings.html"
    page.write_text(html.replace("</head>", stub + "</head>").replace("</body>", probe + "</body>"),
                    encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=8000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert f'data-ui-result="{",".join(["true"] * 21)}"' in result.stdout, result.stdout[-2000:]


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_iptv_selected_series_edit_and_remove_in_browser(tmp_path):
    from e2proxy.webui.page_iptv import build_iptv_ui

    stub = """
<script>
localStorage.setItem('lang', 'en'); localStorage.setItem('e2proxy-lang', 'en');
window.confirmRemoval = true;
window.confirm = () => window.confirmRemoval;
window.failRemoval = false;
window.failEdit = false;
window.changes = [];
window.selection = {
  ok:true, providers:[{id:'p1',name:'First'}, {id:'p2',name:'Second'}],
  folders:[{id:'movies',kind:'movie',name:'Movies',items:[]},
    {id:'series',kind:'series',name:'Series',items:[]}],
  movies:[{id:'42',provider_id:'p1',provider_name:'First',name:'Movie'}],
  series:[{id:'7',provider_id:'p2',provider_name:'Second',name:'Show',
    mode:'all',seasons:[],episodes:[]}],
  base_url:'http://example.test',section_id:'',output_path:'/data/iptv_plex',
  refresh:{running:false}
};
window.seriesDetails = () => {
  const rule = window.selection.series[0];
  return {ok:true, mode:rule?.mode || 'none', selected_seasons:rule?.seasons || [],
    seasons:[{number:1,episodes:[{id:'101',season:1,episode:1,name:'Pilot',extension:'mp4'},
      {id:'102',season:1,episode:2,name:'Next',extension:'mp4'}]},
      {number:2,episodes:[{id:'201',season:2,episode:1,name:'Return',extension:'mp4'}]}]
      .map(season => ({...season,episodes:season.episodes.map(episode => ({...episode,
        selected:!!rule && (rule.mode === 'all' || rule.seasons.includes(season.number) ||
          rule.episodes.includes(episode.id)),
        selected_by_episode:!!rule?.episodes.includes(episode.id)}))}))};
};
window.fetch = async (url, options) => {
  let data;
  if (url === '/api/iptv/plex') data = structuredClone(window.selection);
  else if (url.startsWith('/api/iptv/catalog?'))
    data = {ok:true,items:[{id:'42',name:'Movie'}],more:false};
  else if (url.startsWith('/iptv/preview?')) {
    window.previewFetch = url;
    return {ok:false,status:406,text:async () => 'IPTV stream unavailable'};
  } else if (url.startsWith('/api/iptv/plex/series?')) {
    if (!url.includes('provider=p2')) throw new Error('Wrong detail provider');
    data = window.seriesDetails();
  } else {
    const change = JSON.parse(options.body);
    if (url === '/api/iptv/plex/name') {
      window.renamed = change;
      Object.assign(window.selection.series[0], {name:change.name || 'Show',
        original_name:'Show', display_name:change.name});
      return {ok:true,json:async () => ({ok:true,display_name:change.name})};
    }
    if (change.selected === false && window.failRemoval)
      return {ok:false,json:async () => ({error:'Removal failed'})};
    if (change.mode && window.failEdit)
      return {ok:false,json:async () => ({error:'Update failed'})};
    window.changes.push(change);
    if (url.endsWith('/movie')) window.selection.movies = [];
    else if (change.selected === false) window.selection.series = [];
    else Object.assign(window.selection.series[0], {
      mode:change.mode,seasons:change.seasons || [],episodes:change.episodes || []});
    data = {ok:true,selected_episodes:1,series:window.seriesDetails()};
  }
  return {ok:true,json:async () => data};
};
</script>
"""
    probe = """
<script>
window.onerror = message => { document.body.dataset.uiError = message; };
(async () => {
  const tick = () => new Promise(resolve => setTimeout(resolve, 30));
  const results = [];
  try {
    await tick();
    const seriesRow = () => [...document.querySelectorAll('#vod-selected .selected-row')]
      .find(row => row.textContent.includes('Show'));
    const nameInput = seriesRow().querySelector('.display-name-input');
    nameInput.value = 'Proper Show';
    nameInput.dispatchEvent(new Event('input'));
    [...seriesRow().querySelectorAll('button')].find(b => b.textContent === 'Save name').click();
    await tick();
    results.push(window.renamed.kind === 'series' && window.renamed.id === '7' &&
      window.renamed.provider_id === 'p2' && window.renamed.name === 'Proper Show' &&
      seriesRow().textContent.includes('Provider title: Show') &&
      seriesRow().querySelector('.display-name-status').textContent.startsWith('✓ Display name saved'));
    const edit = [...seriesRow().querySelectorAll('button')].find(b => b.textContent === 'Edit');
    edit.click();
    await tick();
    const editor = document.getElementById('vod-editor-details');
    results.push(!document.getElementById('vod-editor').hidden &&
      editor.querySelectorAll('.episode input:checked').length === 3);
    const firstBox = editor.querySelector('input');
    await loadState();
    results.push(editor.querySelector('input') === firstBox);
    window.failEdit = true;
    editor.querySelector('[data-season="2"]').click();
    await tick();
    results.push(editor.querySelector('[data-season="2"]').checked &&
      !editor.querySelector('[data-season="2"]').disabled &&
      document.getElementById('vod-status').textContent === 'Update failed');
    window.failEdit = false;
    editor.querySelector('[data-season="2"]').click();
    await tick();
    results.push(JSON.stringify(window.changes.at(-1).seasons) === '[1]' &&
      window.changes.at(-1).provider_id === 'p2');
    editor.querySelector('[data-id="102"]').click();
    await tick();
    results.push(JSON.stringify(window.changes.at(-1).episodes) === '["101"]' &&
      window.changes.at(-1).seasons.length === 0);
    editor.querySelector(':scope > label input').click();
    await tick();
    results.push(window.changes.at(-1).mode === 'all' &&
      editor.querySelectorAll('.episode input:checked').length === 3);
    const count = window.changes.length;
    window.confirmRemoval = false;
    [...seriesRow().querySelectorAll('button')].at(-1).click();
    await tick();
    results.push(window.changes.length === count && window.selection.series.length === 1);
    window.confirmRemoval = true;
    window.failRemoval = true;
    [...seriesRow().querySelectorAll('button')].at(-1).click();
    await tick();
    results.push(!!seriesRow() && document.getElementById('vod-selection-status')
      .textContent === 'Removal failed');
    window.failRemoval = false;
    [...seriesRow().querySelectorAll('button')].at(-1).click();
    await tick();
    results.push(!seriesRow() && document.getElementById('vod-editor').hidden &&
      window.changes.at(-1).selected === false && window.changes.at(-1).provider_id === 'p2');
    [...document.querySelectorAll('#vod-selected .selected-row button')]
      .find(button => button.textContent.includes('Preview')).click();
    const video = document.getElementById('vod-preview-video');
    results.push(document.getElementById('vod-preview').open &&
      video.getAttribute('src').startsWith('/iptv/preview?') &&
      video.getAttribute('src').includes('provider=p1') && video.getAttribute('src').includes('id=42'));
    await new Promise(resolve => setTimeout(resolve, 300));
    results.push(document.getElementById('vod-preview-status').textContent ===
      'Not playable: HTTP 406 – IPTV stream unavailable' &&
      window.previewFetch.includes('kind=movie'));
    document.getElementById('vod-preview-close').click();
    await tick();
    results.push(!document.getElementById('vod-preview').open && !video.getAttribute('src'));
    [...document.querySelectorAll('#vod-selected button')].find(button =>
      button.textContent === 'Remove').click();
    await tick();
    results.push(window.selection.movies.length === 0 &&
      !document.querySelector('#vod-items input').checked &&
      document.querySelectorAll('#vod-selected button').length === 0);
    document.body.dataset.uiResult = results.join(',');
  } catch (error) { document.body.dataset.uiError = error.stack || String(error); }
})();
</script>
"""
    page = tmp_path / "iptv.html"
    page.write_text(build_iptv_ui().replace("</head>", stub + "</head>")
                    .replace("</body>", probe + "</body>"), encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=3000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert f'data-ui-result="{",".join(["true"] * 14)}"' in result.stdout, result.stdout[-3000:]


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_vod_folders_assignment_and_safe_rendering_in_browser(tmp_path):
    from e2proxy.webui.page_iptv import build_iptv_ui

    stub = """
<script>
localStorage.setItem('lang', 'en'); localStorage.setItem('e2proxy-lang', 'en');
window.selection = {ok:true, providers:[], movies:[{id:'42',provider_id:'p',
  provider_name:'Provider',name:'<img src=x onerror=alert(1)>'}], series:[],
  folders:[{id:'movies',kind:'movie',name:'<b>Default</b>',
    items:[{id:'42',provider_id:'p'}]},
    {id:'custom',kind:'movie',name:'Other',items:[]},
    {id:'series',kind:'series',name:'Series',items:[]}],
  plexfs_path:'/iptv/plexfs/',pending_sizes:0,active_streams:0,max_streams:1,
  section_id:'',refresh:{running:false}};
window.calls = [];
window.fetch = async (url, options) => {
  if (!options) return {ok:true,json:async () => structuredClone(window.selection)};
  const body = JSON.parse(options.body);
  window.calls.push(body);
  if (url.endsWith('folder-assignment')) {
    for (const folder of window.selection.folders) {
      folder.items = body.folder_ids.includes(folder.id) ? [{id:'42',provider_id:'p'}] : [];
    }
  }
  return {ok:true,json:async () => ({ok:true})};
};
</script>
"""
    probe = """
<script>
window.onerror = message => { document.body.dataset.uiError = message; };
(async () => {
  const tick = () => new Promise(resolve => setTimeout(resolve, 30));
  try {
    await tick();
    const root = document.getElementById('vod-selected');
    const results = [!document.querySelector('#vod-folders b') && !root.querySelector('img'),
      document.getElementById('vod-folders').textContent.includes('<b>Default</b>')];
    [...root.querySelectorAll('button')].find(b => b.textContent === 'Assign folders').click();
    let boxes = root.querySelectorAll('.folder-assignment input');
    boxes[0].click();
    root.querySelector('.folder-assignment button').click();
    await tick();
    results.push(window.calls.length === 0 &&
      document.getElementById('vod-selection-status').textContent.includes('at least one'));
    boxes[1].click();
    await loadState();
    results.push(root.querySelectorAll('.folder-assignment input')[1].checked);
    root.querySelector('.folder-assignment button').click();
    await tick();
    results.push(window.calls.length === 1 && window.calls[0].provider_id === 'p' &&
      JSON.stringify(window.calls[0].folder_ids) === '["custom"]');
    document.body.dataset.uiResult = results.join(',');
  } catch (error) { document.body.dataset.uiError = error.stack || String(error); }
})();
</script>
"""
    page = tmp_path / "vod-folders.html"
    page.write_text(build_iptv_ui().replace("</head>", stub + "</head>")
                    .replace("</body>", probe + "</body>"), encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=3000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-ui-result="true,true,true,true,true"' in result.stdout, result.stdout[-3000:]


def test_settings_maintenance_no_longer_hosts_favorite_logos():
    html = _pages()["settings"]()
    assert 'id="fav-logo-list"' not in html and "loadFavLogos" not in html
    assert 'href="/iptv?tab=logos"' in html


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_channel_media_logo_picker_and_epg_link_in_browser(tmp_path):
    from e2proxy.webui.page_channel_media import build_channel_media_ui
    stub = """
<script>
window.posts = [];
localStorage.setItem('e2proxy-lang', 'en');
window.fetch = async (url, options) => {
  let data = {ok:true};
  if (options && options.method === 'POST') window.posts.push([url, JSON.parse(options.body)]);
  else if (url === '/api/channel-media') data.channels = [
    {ref:'iptv:p:1', name:'DAS ERSTE <b>', channel_name:'PRIME: DAS ERSTE', iptv:true,
     provider_epg_id:'', logo_url:'', logo_origin:'none', logo_name:'PRIME: DAS ERSTE',
     custom:false, plex_ok:false, epg_ref:'', epg_ref_name:'', has_epg:false},
    {ref:'1:0:1:A', name:'Das Erste HD', channel_name:'Das Erste HD', iptv:false,
     provider_epg_id:'', logo_url:'/logos/x.png', logo_origin:'database', logo_name:'Das Erste HD',
     custom:false, plex_ok:true, epg_ref:'', epg_ref_name:'', has_epg:true}];
  else if (url === '/api/channel-media/logos') data.logos = [
    {name:'Das Erste HD', custom:false, url:'data:image/gif;base64,R0lGODlhAQABAAAAACw='}];
  else if (url.startsWith('/api/channel-media/epg-candidates')) data.channels = [
    {ref:'1:0:1:A', name:'Das Erste HD', has_epg:true, favorite:true, suggested:true}];
  return {ok:true, json:async () => data};
};
</script>
"""
    probe = """
<script>
(async () => {
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  await wait(100);
  const rows = document.querySelectorAll('.cm-row');
  const safe = rows.length === 2 && !document.querySelector('#cm-list b');
  rows[0].querySelector('.cm-logo').click();
  await wait(100);
  document.querySelector('#cm-logo-grid .tile').click();
  await wait(100);
  rows[0].querySelector('.cm-epg').click();
  await wait(100);
  const suggested = document.querySelector('#cm-epg-list .cm-candidate');
  suggested.click();
  await wait(100);
  document.getElementById('cm-missing-only').click();
  const filtered = document.querySelectorAll('.cm-row').length === 1;
  document.body.dataset.uiResult = [safe, JSON.stringify(window.posts), filtered].join('|');
})();
</script>
"""
    page = tmp_path / "channel-media.html"
    page.write_text(build_channel_media_ui().replace("</head>", stub + "</head>")
                    .replace("</body>", probe + "</body>"), encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=3000",
         "--dump-dom", page.as_uri()], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr[-1500:]
    expected = ('true|[[&quot;/api/channel-media/logo-alias&quot;,{&quot;name&quot;:&quot;PRIME: DAS ERSTE'
                '&quot;,&quot;target&quot;:&quot;Das Erste HD&quot;}],[&quot;/api/channel-media/epg-link'
                '&quot;,{&quot;ref&quot;:&quot;iptv:p:1&quot;,&quot;epg_ref&quot;:&quot;1:0:1:A&quot;}]]|true')
    assert f'data-ui-result="{expected}"' in result.stdout, result.stdout[-3000:]


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
@pytest.mark.parametrize("page", list(_pages()))
def test_inline_scripts_parse_with_node(page, recorder_mode, tmp_path):
    html = _pages()[page]()
    for i, js in enumerate(re.findall(r"<script>(.*?)</script>", html, re.S)):
        f = tmp_path / f"{page}{i}.js"
        f.write_text(js)
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, f"{page} script #{i}: {r.stderr[:500]}"


def test_settings_has_switchtab_and_recorder_tab():
    html = _pages()["settings"]()
    assert "function switchTab(" in html
    assert "switchTab('recorder'" in html and 'id="tab-recorder"' in html


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_backup_tab_lists_backups_with_download_and_delete(tmp_path):
    from e2proxy.webui import backup_ui
    html = _pages()["settings"]()
    assert "switchTab('backup'" in html and 'id="tab-backup"' in html and "bkpLoad();" in html
    js = re.search(r"<script>(.*?)</script>", backup_ui.SETTINGS_JS, re.S).group(1)
    harness = js + r"""
const els = {};
global.document = {getElementById: id => els[id] || (els[id] = {style: {}, textContent: '', innerHTML: ''})};
bkpRender({backups: [
  {name: 'e2proxy-manual-20261211T190000Z-7.4.tar.gz', kind: 'manual', created: 1, version: '7.4', size: 2048, encrypted: false},
  {name: 'e2proxy-auto-20261211T180000Z-x.tar.gz.enc', kind: 'auto', created: 0, version: '<b>', size: 5, encrypted: true}],
  encrypted: true, openssl: true, decrypt_hint: 'openssl enc -d'});
console.log(JSON.stringify({table: els['bkp-table'].innerHTML, clear: els['bkp-clear'].style.display,
                            hint: els['bkp-hint'].textContent}));
"""
    script = tmp_path / "bkp.js"
    script.write_text(harness)
    r = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    import json
    out = json.loads(r.stdout)
    assert out["table"].count("/api/backups/download?name=e2proxy-") == 2
    assert out["table"].count("bkpDelete(") == 2 and "🔒" in out["table"]
    assert "<b>" not in out["table"] and "&lt;b&gt;" in out["table"]
    assert out["clear"] == "" and out["hint"] == "openssl enc -d"


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_node_tab_roundtrips_peers_and_sites(tmp_path):
    from e2proxy.webui import node_ui
    html = _pages()["settings"]()
    assert "switchTab('node'" in html and 'id="tab-node"' in html and "nodeLoad();" in html
    js = re.search(r"<script>(.*?)</script>", node_ui.SETTINGS_JS, re.S).group(1)
    harness = js + r"""
const els = {};
global.document = {getElementById: id => els[id] || (els[id] = {style: {}, value: '', textContent: '', innerHTML: ''}),
                   querySelectorAll: () => []};
global.fetch = () => new Promise(() => {});
nodeRender({id: 'wien', site: 'wien', role: 'sat', has_token: true, token_from_env: false, client_site: 'pc',
  peers: [{id: 'vm', site: 'azure', url: 'http://10.203.20.1:8888'}, {id: 'pc', site: '', url: 'http://h'}, {id: 'vm2', site: 'azure', url: 'http://h2'}],
  sites: {pc: ['192.168.188.0/24', '10.203.10.2/32']}, sync: true, sync_mode: 'seed', local_profiles: ['Pi', 'TV']});
syncRender({configured: true, enabled: true, initialized: true, last_tick: 1, last_error: '', items: {favorites: 3},
  peers: [{id: 'vm', status: 'error', error: 'timeout'}],
  conflicts: [{time: 1, domain: 'favorites', item: 'fav/<x>', winner: 'vm', loser: 'wien', value: '<b>'},
              {time: 2, domain: 'iptv', item: 'provider/p', winner: 'vm', loser: 'wien', value: null}]});
const listsBefore = els['node-site-list'].innerHTML;
nodePeerStatus = {vm: {status: 'timeout'}, vm2: {status: 'ok', role: 'iptv'}}; const checked = nodeSiteSummary(1);
const parsed = nodeParse();
nodeAddSite(); nodeSetSite(3, 'name', ' Porto '); nodeSetSite(3, 'nets', '10.1.0.0/24\n 10.2.0.0/24,10.3.0.0/24');
nodeAddPeer(3); nodeSetPeer(3, 'id', 'PC2'); nodeSetPeer(3, 'url', 'http://x');
nodeAddPeer(3); nodeRemoveSite(1);
const sum = nodeSiteSummary(2);
const routes = () => els['node-iptv-routes'].innerHTML;
const noProviders = routes();
nodeProviders = [{id: 'p1', name: '<Try>'}, {id: 'p2', name: 'Two'}]; nodeRoutes = {p1: 'vm'}; nodeRenderRoutes();
const missing = routes();
nodeSetRoute(0, 'pc'); nodeSetRoute(1, ''); nodeRenderRoutes();
global.centralError = data => data.reason + ' ' + data.node;
const catHidden = els['cat-card'].style.display;
const cat = {ok: true, mode: 'auto', self: 'wien', owner: 'vm', candidates: ['vm'], surplus: 4, providers: [
  {id: 'p1', name: '<P>', known: true, counts: {live: 2}}, {id: 'p2', name: 'Zwei', known: true, counts: {}}]};
catRender(cat);
const catAuto = els['cat-mode'].innerHTML, catStatus = els['cat-status'].innerHTML, catButton = els['cat-prune'].style.display;
catRender({...cat, providers: [], surplus: 0, reason: 'central_unreachable'});
const catError = els['cat-status'].innerHTML;
catRender({...cat, candidates: []});
const catGone = els['cat-card'].style.display;
console.log(JSON.stringify({catHidden, catAuto, catStatus, catPrune: catButton, catError, catGone, parsed: parsed, noProviders, missing, routed: routes(), edited: nodeParse(), lists: listsBefore, sum, checked,
                            clear: els['node-clear'].style.display,
                            site: els['node-client-site'].textContent, mode: els['sync-mode-row'].style.display,
                            peers: els['sync-peer-table'].innerHTML, conflicts: els['sync-conflict-table'].innerHTML}));
"""
    script = tmp_path / "node.js"
    script.write_text(harness)
    r = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    import json
    out = json.loads(r.stdout)
    assert out["parsed"] == {"id": "wien", "site": "wien", "role": "sat", "peers": [
        {"id": "vm", "site": "azure", "url": "http://10.203.20.1:8888"}, {"id": "pc", "site": "", "url": "http://h"},
        {"id": "vm2", "site": "azure", "url": "http://h2"}],  # configured order survives the grouping
        "sites": {"pc": ["192.168.188.0/24", "10.203.10.2/32"]},
        "sync": True, "sync_mode": "seed", "local_profiles": ["Pi", "TV"],
        "iptv_relay": "auto", "iptv_relay_fallback": "local", "iptv_catalog": "auto"}
    assert out["catHidden"] == "none" and out["catGone"] == "none"
    assert "currently: vm" in out["catAuto"] and '<option value="peer:vm">vm' in out["catAuto"]
    assert "&lt;P&gt;: 2 channels" in out["catStatus"] and "Zwei: –" in out["catStatus"]
    assert "4 old entries" in out["catStatus"] and out["catPrune"] == ""
    assert out["catError"] == "<div>⚠️ central_unreachable vm</div>"
    assert out["lists"].count('class="provider-row"') == 3 and "<details" in out["lists"] and " open" not in out["lists"]
    assert out["checked"].startswith("⚠️ azure") and "timeout" in out["checked"] and "iptv" in out["checked"]
    assert "10.203.20.1:8888" in out["lists"] and "2 networks" in out["lists"]
    assert out["noProviders"] == "" and "iptv_routes" not in out["parsed"]
    assert "via vm (missing)" in out["missing"] and "&lt;Try&gt;" in out["missing"]
    assert '<option value="pc" selected>via pc' in out["routed"] and "missing" not in out["routed"]
    assert out["edited"]["iptv_routes"] == {"p1": "pc"}
    assert out["edited"]["peers"] == [{"id": "pc", "site": "", "url": "http://h"}, {"id": "pc2", "site": "porto", "url": "http://x"}]
    assert out["edited"]["sites"] == {"pc": ["192.168.188.0/24", "10.203.10.2/32"],
                                      "porto": ["10.1.0.0/24", "10.2.0.0/24", "10.3.0.0/24"]}
    assert "porto" in out["sum"] and "pc2 http://x" in out["sum"] and "3 networks" in out["sum"]
    assert out["clear"] == "" and out["site"] == "pc"
    assert out["mode"] == "none" and "timeout" in out["peers"]
    assert "&lt;b&gt;" in out["conflicts"] and "<b>" not in out["conflicts"] and "•••" in out["conflicts"]


def test_epg_recorder_controls_hidden_when_disabled(recorder_mode):
    html = _pages()["epg"]()
    assert f"const RCD_ENABLED = {'true' if recorder_mode else 'false'};" in html
    assert ('id="rcd-detail" style="margin-top:12px;padding-top:10px;border-top:1px solid var(--border);display:none"'
            in html) is (not recorder_mode)


# ── Receiver roles Stream / Record (v5.2) ─────────────────────────────────
_RX_CFG = {"receivers": [
    {"id": "rx1", "name": "Box 1", "ip": "10.0.0.1", "enabled": True, "default": True, "stream": True},
    {"id": "rx2", "name": "Box 2", "ip": "10.0.0.2", "enabled": True, "record": True},
]}


def _settings_with(monkeypatch, cfg):
    import e2proxy.webui.page_settings as ps
    monkeypatch.setattr(ps, "get_config", lambda: cfg)
    return ps.build_settings_ui()


def test_settings_receiver_table_shows_stream_and_record(monkeypatch):
    html = _settings_with(monkeypatch, _RX_CFG)
    # v5.3: exactly two role settings – no "Default" column/checkbox any more
    assert "<th>Default</th>" not in html and ">default</span>" not in html
    assert "key:'default'" not in html and "getVal('default'" not in html
    assert html.count("key:'stream'") == 2 and html.count("key:'record'") == 2
    assert "<th title=\"Bevorzugter Receiver für Live-Streams\">Stream</th>" in html
    assert "<th title=\"Bevorzugter Receiver für Aufnahmen\">Record</th>" in html
    rows = re.findall(r"<tr>\s*<td><span class=\"tag\">(rx\d)</span></td>(.*?)</tr>", html, re.S)
    roles = {rid: (">stream<" in body, ">record<" in body) for rid, body in rows}
    assert roles == {"rx1": (True, False), "rx2": (False, True)}


# Click test: runs the real modal/CRUD functions of the settings page in node
# against a tiny DOM stub, ticks checkboxes and clicks "Save".
_CLICK_HARNESS = r"""
const els = {};
let modalEl = null;
function mkEl(id) { return {id, value: '', checked: false, style: {}, remove() { if (this === modalEl) { modalEl = null; for (const k in els) delete els[k]; } }}; }
const document = {
  getElementById: id => id === 'crud-modal' ? modalEl : (els[id] || null),
  createElement: () => mkEl(''),
  body: { appendChild(m) {
    modalEl = m;
    for (const t of m.innerHTML.match(/<input[^>]*>/g) || []) {
      const id = (t.match(/id="([^"]+)"/) || [])[1];
      const e = mkEl(id);
      e.type = /type="checkbox"/.test(t) ? 'checkbox' : 'text';
      e.checked = /\schecked[\s>]/.test(t);
      e.value = ((t.match(/value="([^"]*)"/) || [])[1]) || (e.type === 'checkbox' ? 'on' : '');
      els[id] = e;
    }
    m.saveOnclick = (m.innerHTML.match(/<button class="btn btn-primary" onclick="([^"]+)"/) || [])[1];
  }},
};
const window = globalThis;
let SERVER_CFG = JSON.parse(process.argv[2]);
let POSTED = null;
const fetch = async () => ({ json: async () => JSON.parse(JSON.stringify(SERVER_CFG)) });
const apiPost = async (url, body) => { POSTED = {url, body}; return {ok: true}; };
const showToast = () => {};
const setTimeout = () => {};
const location = { reload() {} };
__FUNCS__
async function click(fnCall, ticks) {
  eval(fnCall);
  for (const [k, v] of Object.entries(ticks)) { const e = document.getElementById('f-' + k); if (!e) throw new Error('no field ' + k); e.checked = v; }
  await eval(modalEl.saveOnclick.replace(/^\(async\(\)=>/, 'async function _s()').replace(/\)\(\)$/, '') + '; _s()');
  await new Promise(r => globalThis.setImmediate(r));
}
(async () => {
  const steps = JSON.parse(process.argv[3]);
  const out = [];
  for (const s of steps) {
    POSTED = null;
    await click(s.call, s.ticks);
    out.push(POSTED && POSTED.body.receivers.map(r => [r.id, !!r.stream, !!r.record, r.locked]));
    if (POSTED) SERVER_CFG = POSTED.body;
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


def _extract_js_funcs(html, names):
    js = "\n".join(re.findall(r"<script>(.*?)</script>", html, re.S))
    out = []
    for n in names:
        m = re.search(r"^(async )?function " + n + r"\(.*?^\}", js, re.S | re.M)
        assert m, f"function {n} missing"
        out.append(m.group(0))
    return "\n".join(out)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_click_receiver_roles_saved_exclusively(monkeypatch, tmp_path):
    import json
    html = _settings_with(monkeypatch, _RX_CFG)
    funcs = _extract_js_funcs(html, ["showModal", "getVal", "patchConfig", "addReceiver",
                                     "editReceiver", "applyReceiverRoles"])
    script = tmp_path / "click.js"
    script.write_text(_CLICK_HARNESS.replace("__FUNCS__", funcs))
    rx2 = json.dumps(_RX_CFG["receivers"][1])
    steps = [
        # rx2 becomes stream receiver → rx1 loses the stream role, record stays on rx2
        {"call": f"editReceiver({rx2})", "ticks": {"stream": True}},
        # rx2 drops record; nobody records by preference afterwards
        {"call": f"editReceiver({rx2})", "ticks": {"stream": True, "record": False}},
        # new receiver rx3 claims record and stream
        {"call": "addReceiver()", "ticks": {"stream": True, "record": True}},
    ]
    r = subprocess.run(["node", str(script), json.dumps(_RX_CFG), json.dumps(steps)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    s1, s2, s3 = json.loads(r.stdout)
    # rx1 untouched (no "locked" key); edited/added receivers stay unlocked
    # (v5.2 fix: the checkbox value "on" was saved as locked)
    assert s1 == [["rx1", False, False, None], ["rx2", True, True, False]]
    assert s2 == [["rx1", False, False, None], ["rx2", True, False, False]]
    assert [x[1:] for x in s3] == [[False, False, None], [False, False, False], [True, True, False]]


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_click_receiver_dialog_has_only_stream_and_record(monkeypatch, tmp_path):
    """v5.3: the add/edit dialog offers Stream and Record – no third Default box."""
    import json
    html = _settings_with(monkeypatch, _RX_CFG)
    funcs = _extract_js_funcs(html, ["showModal", "getVal", "patchConfig", "addReceiver",
                                     "editReceiver", "applyReceiverRoles"])
    script = tmp_path / "click.js"
    script.write_text(_CLICK_HARNESS.replace("__FUNCS__", funcs)
                      .replace("await click(s.call, s.ticks);",
                               "await click(s.call, s.ticks); out.push(LAST_FIELDS);")
                      .replace("const document = {", "let LAST_FIELDS = [];\nconst document = {")
                      .replace("m.saveOnclick =", "LAST_FIELDS = Object.keys(els).sort(); m.saveOnclick ="))
    rx1 = json.dumps(_RX_CFG["receivers"][0])
    steps = [{"call": f"editReceiver({rx1})", "ticks": {}}, {"call": "addReceiver()", "ticks": {}}]
    r = subprocess.run(["node", str(script), json.dumps(_RX_CFG), json.dumps(steps)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    edit_fields, edit_post, add_fields, _ = json.loads(r.stdout)
    checks = lambda f: [x for x in f if x in ("f-default", "f-stream", "f-record")]  # noqa: E731
    assert checks(edit_fields) == ["f-record", "f-stream"]
    assert checks(add_fields) == ["f-record", "f-stream"]
    assert edit_post[0] == ["rx1", True, False, False]


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_usage_tab_shows_iptv_distribution_and_titles_in_browser(tmp_path):
    from e2proxy.webui.page_settings import build_settings_ui
    row = {"sessions": 2, "bytes": 2048, "last": "2026-12-22T20:15:00", "duration_human": "1h 0m"}
    report = {
        "since": "2026-12-01T00:00:00", "totals": {"sessions": 3, "duration_human": "4h 0m"},
        "sat": {"duration_human": "1h 0m"},
        "channels": [], "devices": [], "suggestions": [], "interfaces": [], "endpoints": [], "hours": {},
        "iptv": {"sessions": 6, "duration_human": "3h 0m", "gateway_redirect": True,
                 "distribution": [{"kind": k, "share": s, **row}
                                  for k, s in (("live", 50.0), ("movie", 20.0), ("series", 30.0))],
                 "channels": [{"name": "News <b>", "share": 100.0, **row}],
                 "series": [{"name": "Demo Show", "share": 100.0, "last_episode": "S01E02 – Two", **row}],
                 "movies": [{"name": "", "share": 100.0, **row}]}}
    stub = """
<script>
localStorage.setItem('e2proxy-lang', 'en');
window.fetch = async url => ({ok:true, json:async () => url === '/api/usage/stats' ? REPORT : {}});
</script>
""".replace("REPORT", json.dumps(report).replace("<", "\\u003c"))
    probe = """
<script>
(async () => {
  await new Promise(resolve => setTimeout(resolve, 300));
  loadUsage();
  await new Promise(resolve => setTimeout(resolve, 300));
  const el = id => document.getElementById(id);
  const shown = [el('usage-totals').textContent.includes('IPTV3h 0m'),
    ['Live TV', 'Movies', 'Series', '30%'].every(s => el('usage-iptv').textContent.includes(s)),
    el('usage-iptv-channels').textContent.includes('News <b>') && !el('usage-iptv-channels').querySelector('b'),
    el('usage-series').textContent.includes('Latest: S01E02 – Two'),
    el('usage-movies').textContent.includes('Unknown title'),
    el('usage-iptv-redirect').style.display === ''];
  document.body.dataset.role = 'sat';  // relayed IPTV stays visible on a SAT node
  shown.push([el('usage-card-iptv'), ...el('usage-totals').children]
    .every(node => getComputedStyle(node).display !== 'none'));
  document.body.dataset.uiResult = shown.join(',');
})().catch(error => { document.body.dataset.uiError = String(error); });
</script>
"""
    page = tmp_path / "usage.html"
    page.write_text(build_settings_ui().replace("</head>", stub + "</head>")
                    .replace("</body>", probe + "</body>"), encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND",
         f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=5000",
         "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert 'data-ui-result="true,true,true,true,true,true,true"' in result.stdout, result.stdout[-3000:]
