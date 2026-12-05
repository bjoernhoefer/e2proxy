"""WebUI: favorites management page."""
import json

from e2proxy.logs import log
from e2proxy.favorites import get_favorites, normalize_ref, save_favorites
from e2proxy.webui.base import html_page
from e2proxy.webui.bouquet_browser import BOUQUET_JS

def build_favorites_ui(channels, settings_mode=False):
    def script_json(value):
        return (json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")
                .replace(">", "\\u003e").replace("&", "\\u0026"))

    all_json = script_json([{"ref": c["ref"], "name": c["name"], "bouquet": c.get("bouquet","")} for c in channels])
    # Auto-Repair: Favoriten-Namen aus Channel-Cache korrigieren
    # Refs normalisieren: Favoriten nutzen _ (Underscores), Channels nutzen : (Doppelpunkte)
    def _norm_ref(r):
        return r.replace(":", "_").rstrip("_").rstrip("/")
    all_by_ref = {_norm_ref(c["ref"]): c["name"] for c in channels}
    raw_favs = get_favorites()
    repaired = 0
    for fav in raw_favs:
        fav["ref"] = normalize_ref(fav.get("ref", ""))
        fav["sources"] = [normalize_ref(ref) for ref in fav.get("sources", [])
                          if isinstance(ref, str)]
        ref_norm = _norm_ref(fav.get("ref", ""))
        stored_name = fav.get("name", "")
        correct_name = all_by_ref.get(ref_norm)
        # Repariere wenn: Name fehlt, zu kurz, ODER nicht mit Channel-Cache übereinstimmt
        if correct_name and stored_name != correct_name and (len(stored_name) <= 3 or stored_name != correct_name):
            if correct_name != stored_name:
                fav["name"] = correct_name
                repaired += 1
    if repaired:
        save_favorites(raw_favs)
        log.info(f"Favorites names repaired: {repaired} entries corrected")
    favs_json = script_json(raw_favs)

    css = """
.main{display:flex;height:calc(100vh - 48px);overflow:hidden;}
.panel{flex:1;display:flex;flex-direction:column;border-right:1px solid var(--border);overflow:hidden;}
.panel-hdr{padding:10px 14px;background:var(--surface);border-bottom:1px solid var(--border);display:flex;align-items:center;gap:8px;}
.panel-title{font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:700;color:var(--accent);letter-spacing:1px;text-transform:uppercase;}
.panel-count{font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);}
.search-input{flex:1;background:var(--surface2);border:1px solid var(--border);color:var(--text);padding:5px 8px;border-radius:4px;font-size:12px;outline:none;}
.search-input:focus{border-color:var(--accent);}
.ch-list{flex:1;overflow-y:auto;padding:3px 6px;}
.ch-list::-webkit-scrollbar{width:3px;}
.ch-list::-webkit-scrollbar-thumb{background:var(--border);border-radius:2px;}
.ch-item{display:flex;align-items:center;justify-content:space-between;padding:6px 6px;border-radius:4px;transition:background 0.1s;}
.ch-item:hover{background:var(--surface2);}
.ch-item.is-fav{opacity:0.35;}
.ch-item.hidden{display:none;}
.ch-name{font-size:12px;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.ch-bouquet{font-size:9px;color:var(--muted);font-family:'JetBrains Mono',monospace;margin-left:6px;flex-shrink:0;}
.btn-add{background:none;border:1px solid var(--border);color:var(--green);width:22px;height:22px;border-radius:3px;cursor:pointer;font-size:13px;display:flex;align-items:center;justify-content:center;flex-shrink:0;margin-left:6px;transition:all 0.1s;}
.btn-add:hover{background:var(--green);color:white;border-color:var(--green);}
.btn-add:disabled{opacity:0.25;cursor:default;}
.fav-panel{width:340px;flex-shrink:0;display:flex;flex-direction:column;overflow:hidden;}
.fav-list{flex:1;overflow-y:auto;padding:3px 6px;}
.fav-list::-webkit-scrollbar{width:3px;}
.fav-list::-webkit-scrollbar-thumb{background:var(--border);border-radius:2px;}
.fav-group-head{padding:9px 7px 4px;color:var(--accent);font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.7px;}
.fav-item{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:6px 6px;border-radius:4px;background:var(--surface2);margin-bottom:2px;cursor:grab;border:1px solid transparent;transition:all 0.1s;user-select:none;}
.fav-item:hover{border-color:var(--border);}
.fav-item.dragging{opacity:0.45;border-color:var(--accent);}
.fav-item.drag-over{border-color:var(--accent);background:var(--surface);}
.drag-handle{color:var(--muted);font-size:13px;cursor:grab;flex-shrink:0;}
.fav-name{font-size:12px;flex:1 1 calc(100% - 50px);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.fav-num{font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);width:18px;flex-shrink:0;text-align:right;}
.btn-remove{background:none;border:1px solid transparent;color:var(--red);width:20px;height:20px;border-radius:3px;cursor:pointer;font-size:11px;display:flex;align-items:center;justify-content:center;flex-shrink:0;transition:all 0.1s;}
.fav-group-sel{background:var(--surface);border:1px solid var(--border);color:var(--muted);padding:2px 4px;border-radius:3px;font-size:9px;font-family:'JetBrains Mono',monospace;cursor:pointer;outline:none;flex-shrink:0;width:80px;}
.btn-remove:hover{background:var(--red);color:white;border-color:var(--red);}
.empty-fav{padding:30px 16px;text-align:center;color:var(--muted);font-size:12px;font-family:'JetBrains Mono',monospace;}
@media(max-width:700px){.main{flex-direction:column;height:auto;}.fav-panel{width:100%;border-top:1px solid var(--border);height:50vh;}.panel{height:50vh;}}
"""

    body = f"""
<div class="header">
  <a class="logo" href="/" style="text-decoration:none">e2<span>proxy</span></a>
  <div class="header-right">
    <a class="btn" href="{'/settings' if settings_mode else '/'}">{'← Settings' if settings_mode else '← Main page'}</a>
    {'<span style="font-size:11px;color:var(--muted)">Settings → Channels &amp; Sources</span>' if settings_mode else ''}
    <a class="btn" href="/playlist.m3u?profile=Web-SD&list=favorites" data-i18n="fav.export_m3u">↓ M3U Favorites</a>
    <button class="btn btn-primary" onclick="saveFavorites()">💾 <span data-i18n="common.save">Save</span></button>
  </div>
</div>
<div class="main">
  <div class="panel">
    <div class="panel-hdr">
      <span class="panel-title" data-i18n="fav.all_channels">ALL CHANNELS</span>
      <span class="panel-count" id="all-count"></span>
      <input class="search-input" id="search" type="text" data-i18n-ph="common.search" placeholder="Search…" oninput="filterCh(this.value)" autocomplete="off">
      <button class="btn" onclick="loadBouquets(renderBouquets, true)" data-i18n-title="browse.refresh_names" title="Bouquetnamen aktualisieren">↻</button>
    </div>
    <div id="bouquets" class="ch-list" style="flex:none;max-height:35%"></div>
    <div class="panel-hdr"><span id="selected-bouquet" data-i18n="browse.select">Bouquet auswählen</span>
      <select id="source-target" class="fav-group-sel" title="Favorit für alternative Quelle" data-i18n-title="browse.target"></select>
    </div>
    <div class="ch-list" id="all-channels"></div>
    <button class="btn" id="more-channels" style="display:none" onclick="moreChannels()" data-i18n="browse.more">Weitere laden</button>
  </div>
  <div class="fav-panel">
    <div class="panel-hdr">
      <span class="panel-title">⭐ <span data-i18n="fav.title">Favorites</span></span>
      <span class="panel-count" id="fav-count">0</span>
    </div>
    <div class="panel-hdr">
      <select id="group-manager" class="fav-group-sel" title="Favoriten-Ordner" data-i18n-title="browse.group"></select>
      <button class="btn" onclick="renameGroup()" data-i18n="browse.rename">Umbenennen</button>
      <button class="btn" onclick="clearGroup()" data-i18n="browse.ungroup">Auflösen</button>
    </div>
    <div class="fav-list" id="fav-list">
      <div class="empty-fav" id="fav-empty">Noch keine Favoriten.<br>+ drücken zum Hinzufügen.</div>
    </div>
  </div>
</div>
<script>
{BOUQUET_JS}
let ALL = {all_json};
let favs = {favs_json};
let dragSrcIdx = null;
const escapeHtml = s => String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
const knownChannels = new Map(ALL.map(ch => [ch.ref, ch.name]));
let activeBouquet = null, channelOffset = 0, browseSerial = 0, searchTimer = null;

function renderBouquets(groups) {{
  const list = document.getElementById('bouquets');
  list.replaceChildren();
  groups.forEach(group => {{
    const button = document.createElement('button');
    button.className = 'btn';
    button.style.cssText = 'display:block;width:100%;text-align:left;margin:3px 0';
    button.textContent = (group.provider_name ? group.provider_name + ' · ' : 'SAT · ') + group.name + ' (' + group.count + ')';
    button.addEventListener('click', () => {{
      activeBouquet = group;
      document.getElementById('search').value = '';
      document.getElementById('selected-bouquet').textContent = button.textContent;
      fetchChannels(true);
    }});
    list.appendChild(button);
  }});
}}

async function fetchChannels(reset) {{
  const query = document.getElementById('search').value.trim();
  const group = query ? {{source:'search'}} : activeBouquet;
  const serial = ++browseSerial;
  if (reset) {{ channelOffset = 0; ALL = []; renderAll(); }}
  if (!group) return;
  try {{
    const data = await loadChannelPage(group, channelOffset, query);
    if (serial !== browseSerial) return;
    data.items.forEach(ch => knownChannels.set(ch.ref, ch.name));
    ALL.push(...data.items);
    channelOffset += data.items.length;
    document.getElementById('more-channels').style.display = data.more ? '' : 'none';
    renderAll();
  }} catch (e) {{ if (serial === browseSerial) showToast(e.message, 'error'); }}
}}
function moreChannels() {{ fetchChannels(false); }}

function getFavRefs() {{ return new Set(favs.map(f=>f.ref)); }}
function addSource(ref, idx) {{
  const fav = favs[idx];
  if (!fav.sources) fav.sources = [];
  if (ref !== fav.ref && !fav.sources.includes(ref)) fav.sources.push(ref);
  renderFavs(); renderAll(document.getElementById('search').value);
}}

function renderAll(filter) {{
  const favRefs = getFavRefs();
  const cont = document.getElementById('all-channels');
  cont.innerHTML = '';
  let visible = 0;
  ALL.forEach(ch => {{
    visible++;
    const isFav = favRefs.has(ch.ref) || favs.some(f => (f.sources || []).includes(ch.ref));
    const div = document.createElement('div');
    div.className = 'ch-item' + (isFav ? ' is-fav' : '');
    div.dataset.ref = ch.ref;
    const name = document.createElement('span');
    name.className = 'ch-name'; name.textContent = ch.name;
    const source = document.createElement('span');
    source.className = 'ch-bouquet'; source.textContent = (ch.bouquet || '').replace(/_/g,' ');
    const button = document.createElement('button');
    button.className = 'btn-add';
    button.disabled = isFav;
    button.textContent = '+';
    button.title = isFav ? 'Bereits Favorit' : 'Hinzufügen';
    button.addEventListener('click', () => addFav(ch.ref, ch.name));
    div.append(name, source, button);
    const link = document.createElement('button');
    link.className = 'btn-add';
    link.textContent = '↔';
    link.title = t('browse.link');
    link.disabled = isFav || !favs.length;
    link.addEventListener('click', () => {{
      const selected = document.getElementById('source-target').value;
      if (selected === '') {{ showToast(t('browse.select_target'), 'error'); return; }}
      const index = favs.findIndex(f => f.ref === selected);
      if (index >= 0) addSource(ch.ref, index);
    }});
    div.appendChild(link);
    cont.appendChild(div);
  }});
  document.getElementById('all-count').textContent = visible + ' Sender';
}}

function renderFavs() {{
  const target = document.getElementById('source-target');
  const selectedTarget = target.value;
  target.replaceChildren();
  addOption(target, t('browse.target_placeholder'), '');
  favs.forEach(fav => addOption(target, fav.name, fav.ref));
  target.value = selectedTarget;
  const manager = document.getElementById('group-manager');
  const selectedGroup = manager.value;
  manager.replaceChildren();
  addOption(manager, t('browse.group_placeholder'), '');
  [...new Set(favs.map(f => f.group).filter(Boolean))].sort().forEach(group => addOption(manager, group, group));
  manager.value = selectedGroup;
  const list = document.getElementById('fav-list');
  Array.from(list.children).forEach(el => {{ if (el.id !== 'fav-empty') el.remove(); }});
  const empty = document.getElementById('fav-empty');
  if (favs.length === 0) {{ empty.style.display = 'block'; document.getElementById('fav-count').textContent = '0'; return; }}
  empty.style.display = 'none';
  let lastGroup = null;
  favs.forEach((fav, idx) => {{
    const group = fav.group || '';
    if (group !== lastGroup) {{
      const heading = document.createElement('div');
      heading.className = 'fav-group-head';
      heading.textContent = group || 'Unsorted';
      list.appendChild(heading);
      lastGroup = group;
    }}
    const div = document.createElement('div');
    div.className = 'fav-item';
    div.draggable = true;
    const sourceCount = (fav.sources || []).length;
    const sourceOptions = (fav.sources || []).map(ref => {{
      return `<option value="${{escapeHtml(ref)}}">${{escapeHtml(knownChannels.get(ref) || ref)}}</option>`;
    }}).join('');
    div.innerHTML = `<span class="drag-handle">\u2837</span><span class="fav-num">${{idx+1}}</span><span class="fav-name">${{escapeHtml(fav.name)}}</span><input class="fav-group-sel" value="${{escapeHtml(group)}}" placeholder="${{escapeHtml(t('browse.group_placeholder'))}}" title="Frei benennbarer Favoriten-Ordner" data-i18n-title="browse.group_title">${{sourceCount ? `<select class="fav-group-sel fav-source-sel" id="fav-source-${{idx}}" title="Alternative Quelle">${{sourceOptions}}</select><button class="btn" data-unlink>−</button>` : ''}}<button class="btn-remove">\u2715</button>`;
    const groupInput = div.querySelector('input');
    groupInput.addEventListener('change', () => setGroup(idx, groupInput.value.trim()));
    const unlink = div.querySelector('[data-unlink]');
    if (unlink) unlink.addEventListener('click', () => removeSource(idx));
    div.querySelector('.btn-remove').addEventListener('click', () => removeFav(idx));
    div.addEventListener('dragstart', e => {{ dragSrcIdx=idx; div.classList.add('dragging'); e.dataTransfer.effectAllowed='move'; }});
    div.addEventListener('dragend', () => div.classList.remove('dragging'));
    div.addEventListener('dragover', e => {{ e.preventDefault(); div.classList.add('drag-over'); }});
    div.addEventListener('dragleave', () => div.classList.remove('drag-over'));
    div.addEventListener('drop', e => {{
      e.preventDefault(); div.classList.remove('drag-over');
      if (dragSrcIdx !== null && dragSrcIdx !== idx) {{
        const moved = favs.splice(dragSrcIdx, 1)[0];
        favs.splice(idx, 0, moved);
        dragSrcIdx = null;
        renderFavs(); renderAll(document.getElementById('search').value);
      }}
    }});
    list.appendChild(div);
  }});
  document.getElementById('fav-count').textContent = favs.length;
}}

function addOption(select, label, value) {{
  const option = document.createElement('option');
  option.textContent = label;
  option.value = value;
  select.appendChild(option);
}}

function setGroup(idx, group) {{
  favs[idx].group = group;
  renderFavs();
}}
function renameGroup() {{
  const old = document.getElementById('group-manager').value;
  if (!old) return;
  const name = prompt(t('browse.rename_prompt'), old);
  if (name === null || !name.trim()) return;
  favs.forEach(f => {{ if (f.group === old) f.group = name.trim(); }});
  renderFavs();
}}
function clearGroup() {{
  const group = document.getElementById('group-manager').value;
  if (!group || !confirm(t('browse.ungroup_confirm'))) return;
  favs.forEach(f => {{ if (f.group === group) f.group = ''; }});
  renderFavs();
}}

function addFav(ref, name) {{
  if (getFavRefs().has(ref)) return;
  favs.push({{ref, name}});
  renderFavs(); renderAll(document.getElementById('search').value);
}}
function removeFav(idx) {{
  favs.splice(idx, 1);
  renderFavs(); renderAll(document.getElementById('search').value);
}}
function removeSource(idx) {{
  const select = document.getElementById('fav-source-' + idx);
  if (!select || !select.value) return;
  favs[idx].sources = (favs[idx].sources || []).filter(ref => ref !== select.value);
  renderFavs(); renderAll(document.getElementById('search').value);
}}
function filterCh(q) {{
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => fetchChannels(true), 250);
}}
function saveFavorites() {{
  document.querySelectorAll('.fav-item').forEach((row, idx) => {{
    const group = row.querySelector('input');
    if (favs[idx]) {{
      favs[idx].group = group.value.trim();
    }}
  }});
  renderFavs();
  apiPost('/api/favorites', favs).then(d => {{
    showToast(d.ok ? '✓ Gespeichert!' : 'Fehler: '+(d.message||'?'), d.ok ? 'success' : 'error');
  }});
}}
renderAll(); renderFavs(); loadBouquets(renderBouquets);
</script>
"""
    return html_page("Sender & Quellen" if settings_mode else "Favoriten", body, css)


