"""WebUI: favorites management page."""
import json

from e2proxy.logs import log
from e2proxy.favorites import get_channel_folders, get_favorites, normalize_ref, save_favorites
from e2proxy.webui.base import html_page
from e2proxy.webui.bouquet_browser import BOUQUET_JS
from e2proxy.webui.iptv_nav import IPTV_WORKSPACE_CSS, iptv_nav

def build_favorites_ui(channels):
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
        # Selbst vergebene Sendernamen (custom_name) bleiben unangetastet.
        if correct_name and stored_name != correct_name and not fav.get("custom_name"):
            fav["name"] = correct_name
            repaired += 1
    if repaired:
        save_favorites(raw_favs)
        log.info(f"Favorites names repaired: {repaired} entries corrected")
    favs_json = script_json(raw_favs)
    folders_json = script_json(get_channel_folders())

    css = """
.main{max-width:1000px;margin:0 auto;padding:12px;}
.panel-hdr{padding:10px 14px;background:var(--surface);border-bottom:1px solid var(--border);display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
.panel-title{font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:700;color:var(--accent);letter-spacing:1px;text-transform:uppercase;}
.panel-count{font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);}
.search-input{flex:1;min-width:120px;background:var(--surface2);border:1px solid var(--border);color:var(--text);padding:5px 8px;border-radius:4px;font-size:12px;outline:none;}
.search-input:focus{border-color:var(--accent);}
.bouquet,.fav-panel,.source-tools{margin:5px 0;border:1px solid var(--border);border-radius:5px;background:var(--surface);}
summary{cursor:pointer;padding:10px 12px;color:var(--text);font-size:12px;}
.bouquet summary{display:flex;align-items:center;gap:8px;list-style:none;}
.bouquet summary::-webkit-details-marker{display:none;}
.bouquet summary::before{content:'▸';color:var(--accent);}
.bouquet[open] summary::before{content:'▾';}
.bouquet-name{flex:1;}
.bouquet-count{color:var(--muted);font-family:'JetBrains Mono',monospace;font-size:10px;}
.ch-list{padding:3px 6px;}
.ch-item{display:flex;align-items:center;justify-content:space-between;padding:6px 6px;border-radius:4px;transition:background 0.1s;}
.ch-item:hover{background:var(--surface2);}
.ch-item.is-fav{opacity:0.35;}
.ch-item.hidden{display:none;}
.ch-name{font-size:12px;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.ch-bouquet{font-size:9px;color:var(--muted);font-family:'JetBrains Mono',monospace;margin-left:6px;max-width:35%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex-shrink:1;}
.btn-add{background:none;border:1px solid var(--border);color:var(--green);width:22px;height:22px;border-radius:3px;cursor:pointer;font-size:13px;display:flex;align-items:center;justify-content:center;flex-shrink:0;margin-left:6px;transition:all 0.1s;}
.btn-add:hover{background:var(--green);color:white;border-color:var(--green);}
.btn-add:disabled{opacity:0.25;cursor:default;}
.fav-list{padding:3px 6px;}
.fav-list::-webkit-scrollbar{width:3px;}
.fav-list::-webkit-scrollbar-thumb{background:var(--border);border-radius:2px;}
.fav-group-head{padding:9px 7px 4px;color:var(--accent);font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.7px;}
.fav-item{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:6px 6px;border-radius:4px;background:var(--surface2);margin-bottom:2px;border:1px solid transparent;transition:all 0.1s;user-select:none;}
.fav-item:hover{border-color:var(--border);}
.fav-item.dragging{opacity:0.45;border-color:var(--accent);}
.fav-item.drag-over{border-color:var(--accent);background:var(--surface);}
.fav-item input{user-select:text;}
.drag-handle{color:var(--muted);font-size:13px;cursor:grab;flex-shrink:0;}
.fav-name{font-size:12px;flex:1 1 160px;min-width:0;background:var(--surface);border:1px solid var(--border);color:var(--text);padding:3px 6px;border-radius:3px;}
.fav-name.custom{border-color:var(--accent);}
.fav-folder{background:var(--surface);border:1px solid var(--border);color:var(--text);padding:2px 4px;border-radius:3px;font-size:11px;flex:0 1 150px;min-width:0;}
.fav-jellyfin:disabled{opacity:.4;cursor:default;}
.unsaved{color:var(--yellow,#e0a800);font-size:11px;font-family:'JetBrains Mono',monospace;}
.folder-hint{padding:4px 8px;font-size:11px;color:var(--muted);}
.folder-row .folder-count{font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--muted);min-width:60px;}
.bouquet-exports{display:flex;gap:4px;flex-wrap:wrap;}
.folder-new{display:flex;gap:5px;padding:4px;}
.folder-new input{flex:1;min-width:100px;}
.fav-jellyfin{flex-shrink:0;font-size:10px;padding:2px 6px;border:1px solid var(--border);border-radius:4px;background:transparent;color:var(--muted);cursor:pointer;}
.fav-jellyfin[aria-pressed="true"]{border-color:var(--accent);color:var(--accent);}
.fav-num{font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);width:18px;flex-shrink:0;text-align:right;}
.btn-remove{background:none;border:1px solid transparent;color:var(--red);width:20px;height:20px;border-radius:3px;cursor:pointer;font-size:11px;display:flex;align-items:center;justify-content:center;flex-shrink:0;transition:all 0.1s;}
.fav-group-sel{background:var(--surface);border:1px solid var(--border);color:var(--muted);padding:2px 4px;border-radius:3px;font-size:9px;font-family:'JetBrains Mono',monospace;cursor:pointer;outline:none;flex-shrink:0;width:80px;}
.source-tools select{width:min(100%,300px);}
.folder-editor{padding:6px;display:flex;flex-direction:column;gap:4px;}
.folder-row{display:flex;align-items:center;gap:5px;flex-wrap:wrap;padding:4px;background:var(--surface2);border-radius:4px;}
.folder-row input{flex:1 1 140px;min-width:100px;}
.folder-row input,.folder-new input{background:var(--surface);border:1px solid var(--border);color:var(--text);padding:4px 6px;border-radius:3px;font-size:12px;}
.btn-remove:hover{background:var(--red);color:white;border-color:var(--red);}
.empty-fav{padding:30px 16px;text-align:center;color:var(--muted);font-size:12px;font-family:'JetBrains Mono',monospace;}
@media(max-width:700px){.main{padding:8px;}}
"""

    body = f"""
<div class="header">
  <a class="logo" href="/" style="text-decoration:none">e2<span>proxy</span></a>
  <div class="header-right">
    <a class="btn" href="/" data-i18n="nav.mainpage">← Main page</a>
    <button class="btn btn-primary" onclick="saveFavorites()">💾 <span data-i18n="common.save">Save</span></button>
    <span class="unsaved" id="unsaved" hidden data-i18n="fav.unsaved">● Unsaved changes</span>
    <a class="btn" href="/playlist.m3u?profile=Web-SD&list=favorites" data-i18n="fav.export_m3u">↓ M3U Favorites</a>
  </div>
</div>
{iptv_nav("channels")}
<div class="main media-workspace-content">
  <details class="fav-panel" id="folder-manager" open>
    <summary>📁 <span data-i18n="folders.title">Bouquets</span> (<span id="folder-count">0</span>)</summary>
    <div class="folder-hint" data-i18n="folders.hint">Custom bouquets are separate favorite lists. Choose their names and exports independently.</div>
    <div class="folder-editor" id="folder-editor"></div>
    <div class="folder-new">
      <input class="input" id="new-folder" maxlength="100" data-i18n-ph="folders.new_ph" placeholder="New bouquet name" aria-label="New bouquet name" data-i18n-aria="folders.new_ph">
      <button class="btn" onclick="addFolder()" data-i18n="jellyfin.add_folder">Add bouquet</button>
    </div>
  </details>
  <details class="fav-panel" id="favorites-editor" open>
    <summary>⭐ <span data-i18n="browse.manage_favorites">Favoriten verwalten</span> (<span id="fav-count">0</span>)</summary>
    <div class="folder-hint" data-i18n="fav.list_hint">Choose a bouquet and separate Jellyfin, Plex and Enigma exports. Save at the top.</div>
    <div class="fav-list" id="fav-list">
      <div class="empty-fav" id="fav-empty">Noch keine Favoriten.<br>+ drücken zum Hinzufügen.</div>
    </div>
  </details>
  <details class="source-tools" id="source-tools">
    <summary data-i18n="browse.target">Favorit für alternative Quelle</summary>
    <div class="panel-hdr"><select id="source-target" class="fav-group-sel" title="Favorit für alternative Quelle" data-i18n-title="browse.target"></select></div>
  </details>
  <div class="panel-hdr">
    <span class="panel-title" data-i18n="browse.bouquets">Bouquets</span>
    <input class="search-input" id="search" type="text" data-i18n-ph="common.search" placeholder="Search…" oninput="filterCh(this.value)" autocomplete="off">
    <button class="btn" onclick="loadBouquets(renderBouquets, true)" data-i18n-title="browse.refresh_names" title="Bouquetnamen aktualisieren">↻</button>
  </div>
  <div id="search-results" hidden></div>
  <div id="bouquets"></div>
</div>
<script>
{BOUQUET_JS}
let ALL = {all_json};
let favs = {favs_json};
let channelFolders = {folders_json};
let dragSrcIdx = null;
let dirty = false;
const escapeHtml = s => String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
const knownChannels = new Map(ALL.map(ch => [ch.ref, ch.name]));
let searchTimer = null;

function renderBouquets(groups) {{
  const list = document.getElementById('bouquets');
  const existing = new Map(Array.from(list.children).map(section => [section.dataset.key, section]));
  groups.forEach(group => {{
    const key = JSON.stringify([group.source, group.provider || '', group.id]);
    let section = existing.get(key);
    if (!section) {{
      section = document.createElement('details');
      section.className = 'bouquet'; section.dataset.key = key;
      const summary = document.createElement('summary');
      const name = document.createElement('span'); name.className = 'bouquet-name';
      const count = document.createElement('span'); count.className = 'bouquet-count';
      summary.append(name, count);
      const rows = document.createElement('div'); rows.className = 'ch-list';
      section.append(summary, rows);
      section.addEventListener('toggle', () => {{
        if (section.open && !section._loaded) loadSectionPage(section);
      }});
    }}
    section._group = group;
    section.querySelector('.bouquet-name').textContent =
      (group.provider_name ? group.provider_name + ' · ' : 'SAT · ') + group.name;
    section.querySelector('.bouquet-count').textContent = group.count;
    list.appendChild(section);
    existing.delete(key);
  }});
  existing.forEach(section => section.remove());
}}

async function loadSectionPage(section) {{
  if (section._loading) return;
  section._loading = true;
  const rows = section.querySelector('.ch-list');
  let more = rows.querySelector('.more-channels');
  if (more) more.disabled = true;
  const loading = document.createElement('span');
  loading.className = 'load-status'; loading.textContent = t('browse.loading');
  rows.appendChild(loading);
  section.setAttribute('aria-busy', 'true');
  try {{
    const data = await loadChannelPage(section._group, section._offset || 0, section._query || '');
    if (more) more.remove();
    const used = getUsedRefs();
    data.items.forEach(ch => {{
      if (used.has(ch.ref)) knownChannels.set(ch.ref, ch.name);
      appendChannel(rows, ch, used);
    }});
    section._offset = (section._offset || 0) + data.items.length;
    section._loaded = true;
    if (data.more) {{
      more = document.createElement('button');
      more.className = 'btn more-channels'; more.textContent = t('browse.more');
      more.addEventListener('click', () => loadSectionPage(section));
      rows.appendChild(more);
    }}
  }} catch (e) {{
    if (!more) {{
      more = document.createElement('button');
      more.className = 'btn more-channels'; more.textContent = t('browse.retry');
      more.addEventListener('click', () => loadSectionPage(section));
      rows.appendChild(more);
    }}
    if (section.isConnected) showToast(e.message, 'error');
  }} finally {{
    if (more) more.disabled = false;
    loading.remove();
    section._loading = false;
    section.removeAttribute('aria-busy');
  }}
}}

function getUsedRefs() {{
  return new Set(favs.flatMap(f => [f.ref, ...(f.sources || [])]));
}}
function addSource(ref, idx) {{
  const fav = favs[idx];
  if (!fav.sources) fav.sources = [];
  if (ref !== fav.ref && !fav.sources.includes(ref)) fav.sources.push(ref);
  markDirty(); renderFavs(); refreshChannels();
}}

function refreshChannels() {{
  const used = getUsedRefs();
  document.querySelectorAll('.ch-item').forEach(row => {{
    const isFav = used.has(row.dataset.ref);
    row.classList.toggle('is-fav', isFav);
    const add = row.querySelector('.channel-add');
    add.disabled = isFav;
    add.title = isFav ? t('fav.already') : t('fav.add_hint');
    add.setAttribute('aria-label', add.title);
    row.querySelector('.channel-link').disabled = isFav || !favs.length;
  }});
}}

function appendChannel(rows, ch, used) {{
  const div = document.createElement('div');
  div.className = 'ch-item'; div.dataset.ref = ch.ref;
  const name = document.createElement('span');
  name.className = 'ch-name'; name.textContent = ch.name;
  const source = document.createElement('span');
  source.className = 'ch-bouquet'; source.textContent = (ch.bouquet || '').replace(/_/g, ' ');
  const button = document.createElement('button');
  button.className = 'btn-add channel-add'; button.textContent = '+';
  button.title = t('fav.add_hint'); button.setAttribute('aria-label', button.title);
  button.addEventListener('click', () => addFav(ch.ref, ch.name));
  const link = document.createElement('button');
  link.className = 'btn-add channel-link'; link.textContent = '↔';
  link.title = t('browse.link'); link.setAttribute('aria-label', link.title);
  link.addEventListener('click', () => {{
    const tools = document.getElementById('source-tools');
    if (!tools.open) {{ tools.open = true; renderSourceTargets(); }}
    const selected = document.getElementById('source-target').value;
    if (selected === '') {{ showToast(t('browse.select_target'), 'error'); return; }}
    const index = favs.findIndex(f => f.ref === selected);
    if (index >= 0) {{ knownChannels.set(ch.ref, ch.name); addSource(ch.ref, index); }}
  }});
  div.append(name, source, button, link); rows.appendChild(div);
  const isFav = used.has(ch.ref);
  div.classList.toggle('is-fav', isFav);
  button.disabled = isFav; button.title = isFav ? t('fav.already') : t('fav.add_hint');
  button.setAttribute('aria-label', button.title);
  link.disabled = isFav || !favs.length;
}}

function renderSourceTargets() {{
  const target = document.getElementById('source-target');
  const selectedTarget = target.value;
  target.replaceChildren();
  addOption(target, t('browse.target_placeholder'), '');
  favs.forEach(fav => addOption(target, fav.name, fav.ref));
  target.value = selectedTarget;
}}

function markDirty() {{ dirty = true; document.getElementById('unsaved').hidden = false; }}
window.addEventListener('beforeunload', e => {{ if (dirty) {{ e.preventDefault(); e.returnValue = ''; }} }});
const favoritesFolder = () => channelFolders.find(folder => folder.id === 'favorites') || {{}};
const customFolder = fav => (fav.folders || []).find(id => id !== 'favorites') || '';
const originalName = fav => knownChannels.get(fav.ref) || fav.name;

function renderFavs() {{
  document.getElementById('fav-count').textContent = favs.length;
  if (document.getElementById('source-tools').open) renderSourceTargets();
  renderFolderEditor();
  if (!document.getElementById('favorites-editor').open) return;
  const list = document.getElementById('fav-list');
  Array.from(list.children).forEach(el => {{ if (el.id !== 'fav-empty') el.remove(); }});
  const empty = document.getElementById('fav-empty');
  if (favs.length === 0) {{ empty.style.display = 'block'; return; }}
  empty.style.display = 'none';
  channelFolders.forEach(bouquet => {{
  const members = favs.map((fav, idx) => ({{fav, idx}})).filter(({{fav}}) =>
    bouquet.id === 'favorites' ? !customFolder(fav) : (fav.folders || []).includes(bouquet.id));
  if (!members.length) return;
  const heading = document.createElement('div'); heading.className = 'fav-group-head';
  heading.textContent = bouquet.name + ' (' + members.length + ')'; list.appendChild(heading);
  const perChannel = bouquet.jellyfin !== false;
  members.forEach(({{fav, idx}}) => {{
    const div = document.createElement('div');
    div.className = 'fav-item';
    const sourceCount = (fav.sources || []).length;
    const sourceOptions = (fav.sources || []).map(ref => {{
      return `<option value="${{escapeHtml(ref)}}">${{escapeHtml(knownChannels.get(ref) || ref)}}</option>`;
    }}).join('');
    div.innerHTML = `<span class="drag-handle">\u2837</span><span class="fav-num">${{idx+1}}</span><input class="fav-name" maxlength="100"><select class="fav-folder"></select><button type="button" class="fav-jellyfin"></button><button type="button" class="fav-jellyfin fav-plex"></button><button type="button" class="fav-jellyfin fav-enigma"></button>${{sourceCount ? `<select class="fav-group-sel fav-source-sel" id="fav-source-${{idx}}" title="Alternative Quelle">${{sourceOptions}}</select><button class="btn" data-unlink>−</button>` : ''}}<button class="btn-remove">\u2715</button>`;
    const nameInput = div.querySelector('.fav-name');
    nameInput.value = fav.name;
    nameInput.classList.toggle('custom', !!fav.custom_name);
    nameInput.placeholder = originalName(fav);
    nameInput.title = t('fav.rename_hint') + ' ' + originalName(fav);
    nameInput.setAttribute('aria-label', t('fav.rename') + ': ' + fav.name);
    nameInput.addEventListener('change', () => {{
      const value = nameInput.value.trim();
      fav.custom_name = !!value && value !== originalName(fav);
      fav.name = value || originalName(fav);
      nameInput.value = fav.name;
      nameInput.classList.toggle('custom', fav.custom_name);
      markDirty();
    }});
    const folderSelect = div.querySelector('.fav-folder');
    addOption(folderSelect, favoritesFolder().name || t('folders.none'), '');
    channelFolders.filter(folder => folder.id !== 'favorites')
      .forEach(folder => addOption(folderSelect, '📁 ' + folder.name, folder.id));
    folderSelect.value = customFolder(fav);
    folderSelect.setAttribute('aria-label', t('folders.assign') + ': ' + fav.name);
    folderSelect.title = t('folders.assign');
    folderSelect.addEventListener('change', () => {{
      fav.folders = [folderSelect.value || 'favorites'];
      if (fav.folder_sources) Object.keys(fav.folder_sources).forEach(id => {{
        if (!fav.folders.includes(id)) delete fav.folder_sources[id];
      }});
      markDirty(); renderFavs();
    }});
    const jellyfinToggle = div.querySelector('.fav-jellyfin:not(.fav-plex):not(.fav-enigma)');
    const paintJellyfin = () => {{
      const on = bouquet.jellyfin_scope === 'all' || fav.jellyfin !== false;
      jellyfinToggle.setAttribute('aria-pressed', on ? 'true' : 'false');
      jellyfinToggle.textContent = (on ? '✓ ' : '+ ') + 'Jellyfin';
      jellyfinToggle.title = perChannel ? t(on ? 'jellyfin.channel_on' : 'jellyfin.channel_off')
        : t('jellyfin.channel_inactive');
      jellyfinToggle.setAttribute('aria-label', t('jellyfin.channel_toggle') + ': ' + fav.name);
    }};
    jellyfinToggle.disabled = !perChannel;
    paintJellyfin();
    jellyfinToggle.addEventListener('click', () => {{
      if (bouquet.jellyfin_scope === 'all') {{
        // Preserve the other channels when editing a legacy all-channels bouquet.
        members.forEach(({{fav:member}}) => {{ member.jellyfin = true; }});
        bouquet.jellyfin_scope = 'selected';
      }}
      fav.jellyfin = fav.jellyfin === false;
      markDirty(); renderFavs();
    }});
    ['plex', 'enigma'].forEach(target => {{
      const button = div.querySelector('.fav-' + target);
      exportButton(button, fav, target, () => {{ markDirty(); renderFolderEditor(); }});
      button.disabled = bouquet[target] === false;
      if (button.disabled) button.title = t('folders.export_disabled');
    }});
    const unlink = div.querySelector('[data-unlink]');
    if (unlink) unlink.addEventListener('click', () => removeSource(idx));
    div.querySelector('.btn-remove').addEventListener('click', () => removeFav(idx));
    const handle = div.querySelector('.drag-handle');
    handle.addEventListener('mousedown', () => {{ div.draggable = true; }});
    handle.addEventListener('mouseup', () => {{ div.draggable = false; }});
    div.addEventListener('dragstart', e => {{
      dragSrcIdx=idx; div.classList.add('dragging'); e.dataTransfer.effectAllowed='move';
    }});
    div.addEventListener('dragend', () => {{ div.classList.remove('dragging'); div.draggable = false; }});
    div.addEventListener('dragover', e => {{ e.preventDefault(); div.classList.add('drag-over'); }});
    div.addEventListener('dragleave', () => div.classList.remove('drag-over'));
    div.addEventListener('drop', e => {{
      e.preventDefault(); div.classList.remove('drag-over');
      if (dragSrcIdx !== null && dragSrcIdx !== idx) {{
        const moved = favs.splice(dragSrcIdx, 1)[0];
        favs.splice(idx, 0, moved);
        dragSrcIdx = null;
        markDirty(); renderFavs(); refreshChannels();
      }}
    }});
    list.appendChild(div);
  }});
  }});
}}

function folderChannelCount(folder) {{
  return favs.filter(fav => folder.id === 'favorites' ? !customFolder(fav)
    : (fav.folders || []).includes(folder.id)).length;
}}

function exportButton(button, item, target, changed) {{
  const label = {{jellyfin:'Jellyfin', plex:'Plex', enigma:'Enigma'}}[target];
  const paint = () => {{
    const on = item[target] !== false;
    button.textContent = (on ? '✓ ' : '+ ') + label;
    button.setAttribute('aria-pressed', String(on));
    button.setAttribute('aria-label', label + ': ' + item.name);
    button.title = label + ' – ' + t(on ? 'folders.export_on' : 'folders.export_off');
  }};
  paint();
  button.addEventListener('click', () => {{ item[target] = item[target] === false; paint(); changed(); }});
}}

function renderFolderEditor() {{
  const editor = document.getElementById('folder-editor');
  document.getElementById('folder-count').textContent = channelFolders.length;
  editor.replaceChildren();
  channelFolders.forEach((folder, index) => {{
    const row = document.createElement('div'); row.className = 'folder-row';
    const position = document.createElement('span'); position.textContent = String(index + 1);
    const input = document.createElement('input'); input.className = 'input';
    input.value = folder.name; input.maxLength = 100;
    input.setAttribute('aria-label', t('jellyfin.folder_name') + ': ' + folder.name);
    input.title = t('folders.rename');
    input.addEventListener('change', () => {{
      const name = input.value.trim();
      if (!name || channelFolders.some(f => f !== folder && f.name.toLowerCase() === name.toLowerCase())) {{
        input.value = folder.name; showToast(t('folders.name_invalid'), 'error'); return;
      }}
      folder.name = name; markDirty(); renderFavs();
    }});
    const buttons = document.createElement('span'); buttons.className = 'bouquet-exports';
    ['jellyfin', 'plex', 'enigma'].forEach(target => {{
      const button = document.createElement('button'); button.className = 'fav-jellyfin bouquet-' + target;
      button.type = 'button'; exportButton(button, folder, target, () => {{ markDirty(); renderFavs(); }});
      buttons.appendChild(button);
    }});
    const count = document.createElement('span'); count.className = 'folder-count';
    count.textContent = folderChannelCount(folder) + ' ' + t('folders.channels');
    const up = document.createElement('button'); up.className = 'btn'; up.textContent = '↑'; up.disabled = !index;
    up.setAttribute('aria-label', t('jellyfin.move_up') + ': ' + folder.name);
    up.addEventListener('click', () => moveFolder(index, -1));
    const down = document.createElement('button'); down.className = 'btn'; down.textContent = '↓';
    down.disabled = index === channelFolders.length - 1;
    down.setAttribute('aria-label', t('jellyfin.move_down') + ': ' + folder.name);
    down.addEventListener('click', () => moveFolder(index, 1));
    const remove = document.createElement('button'); remove.className = 'btn btn-danger'; remove.textContent = '×';
    remove.disabled = folder.id === 'favorites';
    remove.title = folder.id === 'favorites' ? t('folders.default_fixed') : t('jellyfin.delete_folder');
    remove.setAttribute('aria-label', t('jellyfin.delete_folder') + ': ' + folder.name);
    remove.addEventListener('click', () => {{
      if (!confirm(t('folders.delete_confirm').replace('{{name}}', folder.name))) return;
      channelFolders.splice(index, 1);
      channelFolders.forEach((item, position) => {{ item.position = position; }});
      favs.forEach(fav => {{
        fav.folders = (fav.folders || []).filter(id => id !== folder.id);
        if (fav.folder_sources) delete fav.folder_sources[folder.id];
      }});
      markDirty(); renderFavs();
    }});
    row.append(position, input, buttons, count, up, down, remove); editor.appendChild(row);
  }});
}}

function moveFolder(index, delta) {{
  [channelFolders[index], channelFolders[index + delta]] =
    [channelFolders[index + delta], channelFolders[index]];
  channelFolders.forEach((folder, position) => {{ folder.position = position; }});
  markDirty(); renderFavs();
}}

function addFolder() {{
  const input = document.getElementById('new-folder');
  const name = input.value.trim();
  if (!name || channelFolders.some(f => f.name.toLowerCase() === name.toLowerCase())) {{
    showToast(t('folders.name_invalid'), 'error'); return;
  }}
  const id = 'folder-' + Date.now().toString(36);
  channelFolders.push({{id, name, position:channelFolders.length, jellyfin:false, plex:false,
    enigma:false, jellyfin_scope:'selected'}});
  input.value = '';
  markDirty(); renderFavs();
}}

function addOption(select, label, value) {{
  const option = document.createElement('option');
  option.textContent = label;
  option.value = value;
  select.appendChild(option);
}}

function addFav(ref, name) {{
  if (getUsedRefs().has(ref)) return;
  const number = Math.max(0, ...favs.map(f => Number(f.channel_number) || 0)) + 1;
  favs.push({{ref, name, folders:['favorites'], folder_sources:{{}}, channel_number:number,
    jellyfin:false, plex:true, enigma:true}});
  markDirty(); renderFavs(); refreshChannels();
}}
function removeFav(idx) {{
  favs.splice(idx, 1);
  markDirty(); renderFavs(); refreshChannels();
}}
function removeSource(idx) {{
  const select = document.getElementById('fav-source-' + idx);
  if (!select || !select.value) return;
  favs[idx].sources = (favs[idx].sources || []).filter(ref => ref !== select.value);
  markDirty(); renderFavs(); refreshChannels();
}}
function filterCh(q) {{
  clearTimeout(searchTimer);
  const query = q.trim();
  const results = document.getElementById('search-results');
  document.getElementById('bouquets').hidden = !!query;
  results.replaceChildren();
  results.hidden = !query;
  if (!query) return;
  searchTimer = setTimeout(() => {{
    const section = document.createElement('div');
    section.className = 'bouquet';
    section._group = {{source:'search'}}; section._query = query;
    const heading = document.createElement('div');
    heading.className = 'panel-hdr'; heading.textContent = t('browse.search_results');
    const rows = document.createElement('div'); rows.className = 'ch-list';
    section.append(heading, rows); results.appendChild(section);
    loadSectionPage(section);
  }}, 250);
}}
async function saveFavorites() {{
  try {{
    const folderResult = await apiPost('/api/folders', channelFolders.map((folder, position) => {{
      const item = {{id:folder.id, name:folder.name, position, jellyfin:folder.jellyfin !== false,
        plex:folder.plex !== false, enigma:folder.enigma !== false,
        jellyfin_scope:folder.jellyfin_scope || (folder.id === 'favorites' ? 'selected' : 'all')}};
      return item;
    }}));
    if (!folderResult.ok) throw new Error(folderResult.error || 'folder error');
    const validFolders = new Set(channelFolders.map(folder => folder.id));
    favs.forEach(fav => {{
      fav.folders = (fav.folders || []).filter(id => validFolders.has(id) && id !== 'favorites');
      if (!fav.folders.length) fav.folders = ['favorites'];
    }});
    const d = await apiPost('/api/favorites', favs);
    if (d.ok) {{ dirty = false; document.getElementById('unsaved').hidden = true; }}
    showToast(d.ok ? t('fav.saved_jellyfin') : 'Fehler: '+(d.message||'?'), d.ok ? 'success' : 'error');
  }} catch (e) {{ showToast(t('fav.save_error'), 'error'); }}
}}
document.getElementById('favorites-editor').addEventListener('toggle', renderFavs);
document.getElementById('source-tools').addEventListener('toggle', () => {{
  if (document.getElementById('source-tools').open) renderSourceTargets();
}});
renderFavs(); loadBouquets(renderBouquets);
</script>
"""
    return html_page("Media Management", body, css + IPTV_WORKSPACE_CSS)


