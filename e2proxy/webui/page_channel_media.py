"""IPTV workspace tab: channel logos and EPG sources of the favorites."""
from e2proxy.webui.base import html_page
from e2proxy.webui.iptv_nav import IPTV_WORKSPACE_CSS, iptv_nav


def build_channel_media_ui():
    body = """
<div class="header">
  <a class="logo" href="/">e2<span>proxy</span></a>
  <div class="header-right">
    <a class="btn" href="/" data-i18n="nav.mainpage">← Main page</a>
    <a class="btn" href="/settings" data-i18n="nav.settings">Settings</a>
    <button class="theme-toggle" id="theme-toggle-btn" onclick="toggleTheme()">☀</button>
  </div>
</div>
<main>
  <h1 data-i18n="cm.title">Channel logos & EPG</h1>
  <p class="hint" data-i18n="cm.intro">Reuse existing SAT logos and EPG for IPTV channels. Click a logo to pick an existing one; it is stored only once. EPG priority for IPTV: Xtream provider → linked SAT channel → online source.</p>
  <section class="card">
    <div class="toolbar">
      <input id="cm-filter" type="search" data-i18n-ph="common.search" placeholder="Search…">
      <label class="check"><input type="checkbox" id="cm-iptv-only"> <span data-i18n="cm.iptv_only">IPTV only</span></label>
      <label class="check"><input type="checkbox" id="cm-missing-only"> <span data-i18n="cm.missing_only">Missing logo or EPG</span></label>
      <button class="btn" id="cm-reload" data-i18n="common.refresh">Refresh</button>
    </div>
    <p class="hint" id="cm-status" role="status"></p>
    <div id="cm-list"></div>
  </section>
  <section class="card">
    <h2 data-i18n="cm.maintenance">Maintenance</h2>
    <div class="toolbar">
      <button class="btn" id="cm-epg-run" data-i18n="cm.epg_run">Run EPG update now</button>
      <button class="btn" id="cm-logo-refresh" data-i18n="set.update_logos_card">Update logos</button>
      <button class="btn" id="cm-logo-check" data-i18n="set.logo_check_card">Logo Check</button>
    </div>
    <p class="hint" data-i18n="cm.epg_run_hint">EPG links take effect with the next EPG update (daily or started here).</p>
    <p class="hint" id="cm-maint-status" role="status"></p>
    <div id="cm-broken"></div>
  </section>
</main>
<dialog id="cm-logo-dialog" aria-labelledby="cm-logo-title">
  <h2 id="cm-logo-title"></h2>
  <p class="hint" data-i18n="cm.pick_hint">Pick an existing logo for this channel, or set an own image below.</p>
  <div class="toolbar">
    <input id="cm-logo-search" type="search" data-i18n-ph="common.search" placeholder="Search…">
    <button class="btn" id="cm-logo-auto" data-i18n="cm.logo_auto">Automatic</button>
  </div>
  <div id="cm-logo-grid" class="logo-grid"></div>
  <div class="toolbar">
    <input id="cm-logo-url" type="url" data-i18n-ph="set.fav_logos_url_ph" placeholder="Image URL (https://…)">
    <button class="btn" id="cm-logo-url-save" data-i18n="set.fav_logos_save_url">Use URL</button>
    <label class="btn"><span data-i18n="set.fav_logos_upload">Upload</span><input type="file" id="cm-logo-file" accept="image/*" hidden></label>
    <button class="btn" id="cm-logo-reset" data-i18n="set.reset">Reset</button>
  </div>
  <p class="hint" id="cm-logo-status" role="status"></p>
  <button class="btn" id="cm-logo-close" data-i18n="common.close">Close</button>
</dialog>
<dialog id="cm-epg-dialog" aria-labelledby="cm-epg-title">
  <h2 id="cm-epg-title"></h2>
  <p class="hint" data-i18n="cm.epg_hint">Use the EPG of a SAT channel for this favorite when the provider has none.</p>
  <div class="toolbar">
    <input id="cm-epg-search" type="search" data-i18n-ph="common.search" placeholder="Search…">
    <button class="btn" id="cm-epg-clear" data-i18n="cm.epg_clear">Remove link</button>
  </div>
  <div id="cm-epg-list"></div>
  <p class="hint" id="cm-epg-status" role="status"></p>
  <button class="btn" id="cm-epg-close" data-i18n="common.close">Close</button>
</dialog>
<script>
const $ = id => document.getElementById(id);
let rows = [], logos = null, current = null, epgTimer = null;
async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok || data.ok === false) throw new Error(data.error || data.message || 'Request failed');
  return data;
}
function post(url, data) {
  return request(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
}
function el(tag, cls, label) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (label !== undefined) node.textContent = label;
  return node;
}
function logoBox(url, title) {
  const box = el('button', 'logo-box');
  box.type = 'button';
  box.title = title;
  if (url) {
    const img = el('img');
    img.src = url; img.alt = '';
    img.onerror = () => { img.remove(); box.classList.add('empty'); };
    box.appendChild(img);
  } else box.classList.add('empty');
  return box;
}
function badge(label, cls) { return el('span', 'badge' + (cls ? ' ' + cls : ''), label); }
function render() {
  const needle = $('cm-filter').value.trim().toLowerCase();
  const list = $('cm-list');
  list.replaceChildren();
  let shown = 0;
  for (const row of rows) {
    if ($('cm-iptv-only').checked && !row.iptv) continue;
    if ($('cm-missing-only').checked && row.logo_url && row.has_epg) continue;
    if (needle && !(row.name + ' ' + row.channel_name).toLowerCase().includes(needle)) continue;
    shown++;
    const line = el('div', 'cm-row');
    line.dataset.ref = row.ref;
    const logo = logoBox(row.logo_url, t('cm.pick_logo'));
    logo.classList.add('cm-logo');
    logo.onclick = () => openLogo(row);
    line.appendChild(logo);
    const info = el('div', 'cm-info');
    const title = el('div', 'cm-name', row.name);
    title.appendChild(badge(row.iptv ? 'IPTV' : 'SAT', row.iptv ? 'iptv' : ''));
    info.appendChild(title);
    if (row.channel_name && row.channel_name !== row.name) info.appendChild(el('div', 'cm-sub', row.channel_name));
    const meta = el('div', 'cm-sub');
    const origin = {alias:t('cm.origin_alias') + ': ' + row.logo_name, custom:t('set.fav_logos_custom'),
      database:t('cm.origin_db'), match:t('cm.origin_match') + ': ' + row.logo_name, none:t('cm.origin_none')}[row.logo_origin] || '';
    meta.appendChild(badge('🖼 ' + origin, row.logo_origin === 'none' ? 'warn' : ''));
    if (row.logo_url && !row.plex_ok) meta.appendChild(badge(t('set.fav_logos_no_plex'), 'warn'));
    let epgLabel = row.has_epg ? t('cm.epg_ok') : t('cm.epg_none');
    if (row.epg_ref) epgLabel += ' · ' + t('cm.epg_linked') + ': ' + row.epg_ref_name;
    else if (row.iptv && row.provider_epg_id) epgLabel += ' · Xtream: ' + row.provider_epg_id;
    meta.appendChild(badge('📅 ' + epgLabel, row.has_epg ? '' : 'warn'));
    info.appendChild(meta);
    line.appendChild(info);
    const epg = el('button', 'btn cm-epg', t('cm.epg_source'));
    epg.type = 'button';
    epg.onclick = () => openEpg(row);
    line.appendChild(epg);
    list.appendChild(line);
  }
  $('cm-status').textContent = shown + ' / ' + rows.length + ' ' + t('cm.channels');
}
async function load() {
  $('cm-status').textContent = t('common.loading');
  try {
    rows = (await request('/api/channel-media')).channels;
    render();
  } catch (error) { $('cm-status').textContent = error.message; }
}
async function loadLogos(force) {
  if (!logos || force) logos = (await request('/api/channel-media/logos')).logos;
  return logos;
}
function renderLogoGrid() {
  const grid = $('cm-logo-grid');
  const needle = $('cm-logo-search').value.trim().toLowerCase();
  grid.replaceChildren();
  const matches = (logos || []).filter(item => !needle || item.name.toLowerCase().includes(needle));
  for (const item of matches.slice(0, 120)) {
    const tile = logoBox(item.url, item.name);
    tile.classList.add('tile');
    if (current && current.logo_name === item.name) tile.classList.add('selected');
    tile.appendChild(el('span', 'tile-name', item.name));
    tile.onclick = () => setAlias(item.name);
    grid.appendChild(tile);
  }
  if (matches.length > 120) grid.appendChild(el('p', 'hint', t('cm.more_logos').replace('{n}', matches.length - 120)));
  if (!matches.length) grid.appendChild(el('p', 'hint', t('cm.no_logos')));
}
async function openLogo(row) {
  current = row;
  $('cm-logo-title').textContent = row.name;
  $('cm-logo-status').textContent = '';
  $('cm-logo-url').value = '';
  $('cm-logo-search').value = row.logo_origin === 'none' ? row.name.replace(/^[^:]{1,12}:/, '').trim() : '';
  $('cm-logo-reset').hidden = !row.custom;
  $('cm-logo-auto').hidden = row.logo_origin !== 'alias';
  $('cm-logo-dialog').showModal();
  try { await loadLogos(); renderLogoGrid(); if (!$('cm-logo-grid').querySelector('.tile') && $('cm-logo-search').value) { $('cm-logo-search').value = ''; renderLogoGrid(); } }
  catch (error) { $('cm-logo-status').textContent = error.message; }
}
async function logoDone(promise) {
  $('cm-logo-status').textContent = t('set.fav_logos_working');
  try {
    await promise;
    $('cm-logo-dialog').close();
    showToast(t('set.fav_logos_done'), 'success');
    logos = null;
    await load();
  } catch (error) { $('cm-logo-status').textContent = '✗ ' + error.message; }
}
function setAlias(target) {
  return logoDone(post('/api/channel-media/logo-alias', {name: current.channel_name, target: target}));
}
async function openEpg(row) {
  current = row;
  $('cm-epg-title').textContent = row.name;
  $('cm-epg-status').textContent = '';
  $('cm-epg-search').value = '';
  $('cm-epg-clear').hidden = !row.epg_ref;
  $('cm-epg-dialog').showModal();
  await searchEpg();
}
async function searchEpg() {
  const list = $('cm-epg-list');
  try {
    const params = new URLSearchParams({q: $('cm-epg-search').value, for: current.channel_name || current.name});
    const data = await request('/api/channel-media/epg-candidates?' + params);
    list.replaceChildren();
    for (const item of data.channels) {
      const option = el('button', 'btn cm-candidate' + (item.ref === current.epg_ref ? ' selected' : ''), item.name);
      option.type = 'button';
      if (item.suggested) option.appendChild(badge(t('cm.suggested')));
      if (item.favorite) option.appendChild(badge('★'));
      option.appendChild(badge(item.has_epg ? t('cm.epg_ok') : t('cm.epg_none'), item.has_epg ? '' : 'warn'));
      option.onclick = () => linkEpg(item.ref);
      list.appendChild(option);
    }
    if (!data.channels.length) list.appendChild(el('p', 'hint', t('cm.epg_search_hint')));
  } catch (error) { $('cm-epg-status').textContent = error.message; }
}
async function linkEpg(ref) {
  $('cm-epg-status').textContent = t('set.fav_logos_working');
  try {
    await post('/api/channel-media/epg-link', {ref: current.ref, epg_ref: ref});
    $('cm-epg-dialog').close();
    showToast(t('cm.epg_saved'), 'success');
    await load();
  } catch (error) { $('cm-epg-status').textContent = '✗ ' + error.message; }
}
$('cm-filter').oninput = render;
$('cm-iptv-only').onchange = render;
$('cm-missing-only').onchange = render;
$('cm-reload').onclick = load;
$('cm-logo-search').oninput = renderLogoGrid;
$('cm-logo-auto').onclick = () => setAlias('');
$('cm-logo-close').onclick = () => $('cm-logo-dialog').close();
$('cm-logo-url-save').onclick = () => {
  const url = $('cm-logo-url').value.trim();
  if (!url) { $('cm-logo-status').textContent = t('set.fav_logos_need_url'); return; }
  logoDone(post('/api/favorites/logo', {name: current.channel_name, url: url}));
};
$('cm-logo-file').onchange = event => {
  const file = event.target.files && event.target.files[0];
  event.target.value = '';
  if (!file) return;
  if (file.size > 8 * 1024 * 1024) { $('cm-logo-status').textContent = t('set.fav_logos_too_big'); return; }
  const reader = new FileReader();
  reader.onload = () => logoDone(post('/api/favorites/logo', {name: current.channel_name, data: reader.result}));
  reader.readAsDataURL(file);
};
$('cm-logo-reset').onclick = () => logoDone(post('/api/favorites/logo/reset', {name: current.channel_name}));
$('cm-epg-search').oninput = () => { clearTimeout(epgTimer); epgTimer = setTimeout(searchEpg, 250); };
$('cm-epg-clear').onclick = () => linkEpg('');
$('cm-epg-close').onclick = () => $('cm-epg-dialog').close();
$('cm-epg-run').onclick = async () => {
  try { const data = await request('/api/epg/run'); $('cm-maint-status').textContent = data.message || t('cm.epg_started'); }
  catch (error) { $('cm-maint-status').textContent = '✗ ' + error.message; }
};
$('cm-logo-refresh').onclick = async () => {
  $('cm-maint-status').textContent = t('set.fav_logos_working');
  try { await fetch('/logos/refresh'); $('cm-maint-status').textContent = '✓'; logos = null; load(); }
  catch (error) { $('cm-maint-status').textContent = '✗ ' + error.message; }
};
$('cm-logo-check').onclick = async () => {
  $('cm-maint-status').textContent = t('set.fav_logos_working');
  try {
    const data = await (await fetch('/api/logos/check')).json();
    $('cm-maint-status').textContent = data.count ? data.count + ' ⚠' : '✓';
    $('cm-broken').replaceChildren(...(data.broken || []).map(item => el('div', 'hint', '⚠ ' + item.name + ' — ' + item.reason)));
  } catch (error) { $('cm-maint-status').textContent = '✗ ' + error.message; }
};
load();
</script>
"""
    style = """
main{max-width:1000px;margin:26px auto;padding:0 18px 40px;}
h1{font-family:'JetBrains Mono',monospace;font-size:20px;margin-bottom:8px;}
h2{font-size:15px;margin-bottom:12px;}
.hint{color:var(--muted);font-size:12px;line-height:1.55;margin:9px 0;}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:17px;margin:14px 0;}
input{background:var(--surface2);border:1px solid var(--border);color:var(--text);border-radius:6px;padding:8px;font:inherit;}
.toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:12px 0;}
.toolbar input[type=search],.toolbar input[type=url]{flex:1;min-width:180px;}
.check{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);}
.cm-row{display:flex;align-items:center;gap:12px;border-top:1px solid var(--border);padding:9px 0;}
.cm-info{flex:1;min-width:0;overflow-wrap:anywhere;}
.cm-name{font-size:13px;display:flex;align-items:center;gap:6px;flex-wrap:wrap;}
.cm-sub{color:var(--muted);font-size:11px;margin-top:3px;display:flex;gap:6px;flex-wrap:wrap;}
.badge{font-size:10px;border:1px solid var(--border);border-radius:4px;padding:1px 5px;color:var(--muted);}
.badge.iptv{color:var(--accent);border-color:var(--accent);}
.badge.warn{color:var(--amber);border-color:var(--amber);}
.logo-box{width:72px;height:44px;flex:0 0 auto;display:flex;align-items:center;justify-content:center;background:var(--surface2);border:1px solid var(--border);border-radius:6px;cursor:pointer;padding:3px;}
.logo-box img{max-width:100%;max-height:100%;object-fit:contain;}
.logo-box.empty{border-style:dashed;}
.logo-box.empty::before{content:'+';color:var(--muted);font-size:20px;}
.logo-box.tile.empty::before{content:'';}
.logo-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(110px,1fr));gap:8px;max-height:45vh;overflow:auto;padding:2px;}
.logo-box.tile{width:auto;height:84px;flex-direction:column;gap:4px;}
.logo-box.tile img{max-height:48px;}
.logo-box.selected,.cm-candidate.selected{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent);}
.tile-name{font-size:10px;color:var(--muted);max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
#cm-epg-list{display:flex;flex-direction:column;gap:6px;max-height:45vh;overflow:auto;}
.cm-candidate{display:flex;align-items:center;gap:6px;text-align:left;justify-content:flex-start;}
dialog{margin:auto;background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:17px;width:min(92vw,820px);}
dialog::backdrop{background:rgba(0,0,0,.6);}
"""
    body = body.replace("<main>", iptv_nav("logos") + '<main class="media-workspace-content">', 1)
    return html_page("Media Management · Logos & EPG", body, style + IPTV_WORKSPACE_CSS)
