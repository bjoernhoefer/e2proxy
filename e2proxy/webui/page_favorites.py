"""WebUI: favorites management page."""
import json

from e2proxy.logs import log
from e2proxy.favorites import get_channel_folders, get_favorites, normalize_ref, save_favorites
from e2proxy.webui.base import html_page
from e2proxy.webui.bouquet_browser import BOUQUET_JS
from e2proxy.webui.iptv_nav import iptv_nav

def build_favorites_ui(channels, settings_mode=False, iptv_mode=False):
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
.fav-item{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:6px 6px;border-radius:4px;background:var(--surface2);margin-bottom:2px;cursor:grab;border:1px solid transparent;transition:all 0.1s;user-select:none;}
.fav-item:hover{border-color:var(--border);}
.fav-item.dragging{opacity:0.45;border-color:var(--accent);}
.fav-item.drag-over{border-color:var(--accent);background:var(--surface);}
.drag-handle{color:var(--muted);font-size:13px;cursor:grab;flex-shrink:0;}
.fav-name{font-size:12px;flex:1 1 180px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.fav-num{font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);width:18px;flex-shrink:0;text-align:right;}
.btn-remove{background:none;border:1px solid transparent;color:var(--red);width:20px;height:20px;border-radius:3px;cursor:pointer;font-size:11px;display:flex;align-items:center;justify-content:center;flex-shrink:0;transition:all 0.1s;}
.fav-group-sel{background:var(--surface);border:1px solid var(--border);color:var(--muted);padding:2px 4px;border-radius:3px;font-size:9px;font-family:'JetBrains Mono',monospace;cursor:pointer;outline:none;flex-shrink:0;width:80px;}
.source-tools select{width:min(100%,300px);}
.folder-editor{padding:6px;display:flex;flex-direction:column;gap:4px;}
.folder-row{display:flex;align-items:center;gap:5px;padding:4px;background:var(--surface2);border-radius:4px;}
.folder-row input{flex:1;min-width:100px;}
.fav-folders{flex-basis:100%;font-size:10px;color:var(--muted);}
.fav-folders summary{padding:2px 4px;font-size:10px;}
.folder-membership{display:flex;align-items:center;gap:5px;flex-wrap:wrap;padding:3px 5px;}
.folder-membership select{max-width:220px;}
.btn-remove:hover{background:var(--red);color:white;border-color:var(--red);}
.empty-fav{padding:30px 16px;text-align:center;color:var(--muted);font-size:12px;font-family:'JetBrains Mono',monospace;}
@media(max-width:700px){.main{padding:8px;}}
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
  {iptv_nav("channels") if iptv_mode else '<a class="btn" href="/iptv?tab=channels" data-i18n="hub.title">IPTV workspace</a>'}
  <div class="panel-hdr">
    <span class="panel-title" data-i18n="browse.bouquets">Bouquets</span>
    <input class="search-input" id="search" type="text" data-i18n-ph="common.search" placeholder="Search…" oninput="filterCh(this.value)" autocomplete="off">
    <button class="btn" onclick="loadBouquets(renderBouquets, true)" data-i18n-title="browse.refresh_names" title="Bouquetnamen aktualisieren">↻</button>
  </div>
  <details class="fav-panel" id="favorites-editor">
    <summary>⭐ <span data-i18n="browse.manage_favorites">Favoriten verwalten</span> (<span id="fav-count">0</span>)</summary>
    <div class="panel-hdr">
      <select id="group-manager" class="fav-group-sel" title="Favoriten-Ordner" data-i18n-title="browse.group"></select>
      <button class="btn" onclick="renameGroup()" data-i18n="browse.rename">Umbenennen</button>
      <button class="btn" onclick="clearGroup()" data-i18n="browse.ungroup">Auflösen</button>
    </div>
    <div class="panel-hdr">
      <span class="panel-title" data-i18n="jellyfin.folders">Jellyfin folders</span>
      <button class="btn" onclick="addFolder()" aria-label="Add folder" data-i18n-aria="jellyfin.add_folder">+</button>
    </div>
    <div class="folder-editor" id="folder-editor"></div>
    <div class="fav-list" id="fav-list">
      <div class="empty-fav" id="fav-empty">Noch keine Favoriten.<br>+ drücken zum Hinzufügen.</div>
    </div>
  </details>
  <details class="source-tools" id="source-tools">
    <summary data-i18n="browse.target">Favorit für alternative Quelle</summary>
    <div class="panel-hdr"><select id="source-target" class="fav-group-sel" title="Favorit für alternative Quelle" data-i18n-title="browse.target"></select></div>
  </details>
  <div id="search-results" hidden></div>
  <div id="bouquets"></div>
</div>
<script>
{BOUQUET_JS}
let ALL = {all_json};
let favs = {favs_json};
let channelFolders = {folders_json};
let dragSrcIdx = null;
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
  renderFavs(); refreshChannels();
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

function renderFavs() {{
  document.getElementById('fav-count').textContent = favs.length;
  if (document.getElementById('source-tools').open) renderSourceTargets();
  if (!document.getElementById('favorites-editor').open) return;
  const manager = document.getElementById('group-manager');
  const selectedGroup = manager.value;
  manager.replaceChildren();
  addOption(manager, t('browse.group_placeholder'), '');
  [...new Set(favs.map(f => f.group).filter(Boolean))].sort().forEach(group => addOption(manager, group, group));
  manager.value = selectedGroup;
  renderFolderEditor();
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
    const folderDetails = document.createElement('details');
    folderDetails.className = 'fav-folders';
    const folderSummary = document.createElement('summary');
    folderSummary.textContent = t('jellyfin.memberships');
    folderDetails.appendChild(folderSummary);
    channelFolders.forEach(folder => {{
      const row = document.createElement('div');
      row.className = 'folder-membership';
      const checked = (fav.folders || ['favorites']).includes(folder.id);
      const checkbox = document.createElement('button');
      checkbox.type = 'button'; checkbox.className = 'btn'; checkbox.textContent = checked ? '✓' : '+';
      checkbox.setAttribute('aria-pressed', checked ? 'true' : 'false');
      checkbox.setAttribute('aria-label', t('jellyfin.toggle_folder') + ': ' + folder.name);
      const label = document.createElement('span'); label.textContent = folder.name;
      const select = document.createElement('select');
      select.setAttribute('aria-label', folder.name + ' source');
      addOption(select, fav.name + ' · primary', fav.ref);
      (fav.sources || []).forEach(ref => addOption(select, knownChannels.get(ref) || ref, ref));
      select.value = (fav.folder_sources || {{}})[folder.id] || fav.ref;
      select.disabled = !checked;
      checkbox.addEventListener('click', () => {{
        const enabled = checkbox.getAttribute('aria-pressed') !== 'true';
        checkbox.setAttribute('aria-pressed', enabled ? 'true' : 'false');
        checkbox.textContent = enabled ? '✓' : '+';
        fav.folders = fav.folders || [];
        fav.folders = enabled
          ? [...new Set([...fav.folders, folder.id])]
          : fav.folders.filter(id => id !== folder.id);
        select.disabled = !enabled;
        if (!enabled && fav.folder_sources) delete fav.folder_sources[folder.id];
      }});
      select.addEventListener('change', () => {{
        fav.folder_sources = fav.folder_sources || {{}};
        fav.folder_sources[folder.id] = select.value;
      }});
      row.append(checkbox, label, select); folderDetails.appendChild(row);
    }});
    div.appendChild(folderDetails);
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
        renderFavs(); refreshChannels();
      }}
    }});
    list.appendChild(div);
  }});
  document.getElementById('fav-count').textContent = favs.length;
}}

function renderFolderEditor() {{
  const editor = document.getElementById('folder-editor');
  editor.replaceChildren();
  channelFolders.forEach((folder, index) => {{
    const row = document.createElement('div'); row.className = 'folder-row';
    const position = document.createElement('span'); position.textContent = String(index + 1);
    const input = document.createElement('input'); input.className = 'input';
    input.value = folder.name; input.maxLength = 100;
    input.setAttribute('aria-label', t('jellyfin.folder_name'));
    input.addEventListener('change', () => {{ folder.name = input.value.trim() || folder.name; }});
    const up = document.createElement('button'); up.className = 'btn'; up.textContent = '↑'; up.disabled = !index;
    up.setAttribute('aria-label', t('jellyfin.move_up') + ': ' + folder.name);
    up.addEventListener('click', () => moveFolder(index, -1));
    const down = document.createElement('button'); down.className = 'btn'; down.textContent = '↓';
    down.disabled = index === channelFolders.length - 1;
    down.setAttribute('aria-label', t('jellyfin.move_down') + ': ' + folder.name);
    down.addEventListener('click', () => moveFolder(index, 1));
    const remove = document.createElement('button'); remove.className = 'btn btn-danger'; remove.textContent = '×';
    remove.disabled = folder.id === 'favorites';
    remove.setAttribute('aria-label', t('jellyfin.delete_folder') + ': ' + folder.name);
    remove.addEventListener('click', () => {{
      channelFolders.splice(index, 1);
      favs.forEach(fav => {{
        fav.folders = (fav.folders || []).filter(id => id !== folder.id);
        if (fav.folder_sources) delete fav.folder_sources[folder.id];
      }});
      renderFavs();
    }});
    row.append(position, input, up, down, remove); editor.appendChild(row);
  }});
}}

function moveFolder(index, delta) {{
  [channelFolders[index], channelFolders[index + delta]] =
    [channelFolders[index + delta], channelFolders[index]];
  channelFolders.forEach((folder, position) => {{ folder.position = position; }});
  renderFavs();
}}

function addFolder() {{
  const name = prompt(t('jellyfin.folder_name'));
  if (!name || !name.trim()) return;
  const id = 'folder-' + Date.now().toString(36);
  channelFolders.push({{id, name:name.trim(), position:channelFolders.length, channel_count:0}});
  renderFavs();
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
  if (getUsedRefs().has(ref)) return;
  const number = Math.max(0, ...favs.map(f => Number(f.channel_number) || 0)) + 1;
  favs.push({{ref, name, folders:['favorites'], folder_sources:{{}}, channel_number:number}});
  renderFavs(); refreshChannels();
}}
function removeFav(idx) {{
  favs.splice(idx, 1);
  renderFavs(); refreshChannels();
}}
function removeSource(idx) {{
  const select = document.getElementById('fav-source-' + idx);
  if (!select || !select.value) return;
  favs[idx].sources = (favs[idx].sources || []).filter(ref => ref !== select.value);
  renderFavs(); refreshChannels();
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
  if (document.getElementById('favorites-editor').open) {{
    document.querySelectorAll('.fav-item').forEach((row, idx) => {{
      if (favs[idx]) favs[idx].group = row.querySelector('input').value.trim();
    }});
  }}
  renderFavs();
  try {{
    const folderResult = await apiPost('/api/folders', channelFolders.map((folder, position) => ({{
      id:folder.id, name:folder.name, position
    }})));
    if (!folderResult.ok) throw new Error(folderResult.error || 'folder error');
    const validFolders = new Set(channelFolders.map(folder => folder.id));
    favs.forEach(fav => {{
      fav.folders = (fav.folders || ['favorites']).filter(id => validFolders.has(id));
      if (!fav.folders.length) fav.folders = ['favorites'];
    }});
    const d = await apiPost('/api/favorites', favs);
    showToast(d.ok ? '✓ Gespeichert!' : 'Fehler: '+(d.message||'?'), d.ok ? 'success' : 'error');
  }} catch (e) {{ showToast(t('fav.save_error'), 'error'); }}
}}
document.getElementById('favorites-editor').addEventListener('toggle', renderFavs);
document.getElementById('source-tools').addEventListener('toggle', () => {{
  if (document.getElementById('source-tools').open) renderSourceTargets();
}});
renderFavs(); loadBouquets(renderBouquets);
</script>
"""
    return html_page("Sender & Quellen" if settings_mode else "Favoriten", body, css)


