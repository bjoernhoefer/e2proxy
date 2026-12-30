"""WebUI for selecting IPTV movies and series for Plex and Xtream."""
from e2proxy.webui.base import html_page
from e2proxy.webui.iptv_nav import IPTV_CATALOG_STATUS_JS, IPTV_WORKSPACE_CSS, iptv_nav


def build_iptv_ui():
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
  <h1 data-i18n="vod.title">IPTV movies and series</h1>
  <p class="hint" data-i18n="vod.intro">Choose IPTV movies and series to publish in Plex and the Xtream gateway.</p>
  <div class="warning" data-i18n="vod.warning">
    Plex reads these titles through an rclone HTTP mount of /iptv/plexfs/. Real Plex playback and seeking depend on the provider and remain to be verified.
  </div>
  <section class="card">
    <h2 data-i18n="vod.connection">Plex file access</h2>
    <p class="hint"><span data-i18n="vod.tree">Virtual Plex directory</span>: <code id="vod-tree">/iptv/plexfs/</code></p>
    <p class="hint" data-i18n="vod.mount_hint">Mount this URL with rclone (http backend) read-only and add its Movies and TV folders to Plex libraries. Files appear once their size is known.</p>
    <p class="hint"><span data-i18n="vod.pending">Files waiting for size check</span>: <b id="vod-pending">0</b> · <span data-i18n="vod.active">Active provider streams</span>: <b id="vod-active">0</b></p>
    <label for="vod-streams" data-i18n="vod.max_streams">Concurrent connections per provider (VOD)</label>
    <input id="vod-streams" type="number" min="1" max="8" step="1" value="1">
    <label for="vod-section" data-i18n="vod.section">Plex library section ID (optional)</label>
    <input id="vod-section" type="text" inputmode="numeric" maxlength="20">
    <button class="btn primary" id="vod-save" data-i18n="common.save">Save</button>
  </section>
  <section class="card">
    <h2 data-i18n="vod.selection">Media selection</h2>
    <label for="vod-provider" data-i18n="vod.provider">Provider</label>
    <select id="vod-provider"></select>
    <button class="btn role-iptv" id="vod-catalog-refresh" data-i18n="vod.catalog_refresh">Update catalogue now</button>
    <p class="hint role-iptv" data-i18n="vod.catalog_refresh_hint">Updates channels, movies and series. Automatic retries run from 03:00 to 06:00 system time when the provider reports no active connections.</p>
    <p class="hint role-iptv" id="vod-catalog-refresh-status" role="status"></p>
    <div class="toolbar">
      <button class="tab active" id="vod-movies-tab" data-kind="movies" data-i18n="iptv.movies">Movies</button>
      <button class="tab" id="vod-series-tab" data-kind="series" data-i18n="iptv.series">Series</button>
      <input id="vod-search" type="search" data-i18n-ph="common.search" placeholder="Search…">
      <button class="btn" id="vod-more" hidden data-i18n="iptv.more">Load more</button>
    </div>
    <p class="hint" id="vod-status" role="status"></p>
    <div id="vod-items"></div>
  </section>
  <section class="card">
    <h2 data-i18n="vod.folders">VOD folders</h2>
    <p class="hint" data-i18n="vod.folders_hint">Folders organize selected titles for Xtream; Plex paths stay unchanged.</p>
    <div id="vod-folders"></div>
    <button class="btn" id="vod-add-movie-folder" data-i18n="vod.add_movie_folder">Add movie folder</button>
    <button class="btn" id="vod-add-series-folder" data-i18n="vod.add_series_folder">Add series folder</button>
    <p class="hint" id="vod-folder-status" role="status"></p>
  </section>
  <section class="card">
    <h2 data-i18n="vod.current">Currently selected</h2>
    <div id="vod-selected"></div>
    <p class="hint" id="vod-selection-status" role="status"></p>
    <section id="vod-editor" hidden>
      <h3 id="vod-editor-title"></h3>
      <button class="btn" id="vod-editor-close" data-i18n="common.close">Close</button>
      <div id="vod-editor-details" class="episodes"></div>
    </section>
    <button class="btn" id="vod-refresh" data-i18n="vod.refresh">Load new episodes now</button>
    <p class="hint" data-i18n="vod.refresh_hint">Only loads new episodes of the selected series from the provider. Not needed after renaming – "Save name" is enough.</p>
    <p class="hint" id="vod-refresh-status" role="status"></p>
  </section>
</main>
<dialog id="vod-preview" aria-labelledby="vod-preview-title">
  <h2 id="vod-preview-title"></h2>
  <video id="vod-preview-video" controls preload="metadata" playsinline></video>
  <p class="hint" id="vod-preview-status" role="status"></p>
  <p class="hint" data-i18n="vod.preview_hint">The preview uses one provider connection; Plex may have to wait while it plays.</p>
  <button class="btn" id="vod-preview-close" data-i18n="common.close">Close</button>
</dialog>
<script>
const $ = id => document.getElementById(id);
let state = null, kind = 'movies', offset = 0, query = '', more = false, timer = null;
const details = new Map();
let editing = null;
let assigning = null;
let renaming = false;
async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok || data.ok === false) throw new Error(centralError(data) || data.error || 'Request failed');
  return data;
}
function post(url, data) {
  return request(url, {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(data)});
}
function text(value) { return document.createTextNode(value || ''); }
function selectedMovie(id) {
  return state.movies.some(item => item.provider_id === $('vod-provider').value && item.id === id);
}
function selectedSeries(id) {
  return state.series.find(item => item.provider_id === $('vod-provider').value && item.id === id);
}
function previewUrl(item) {
  return '/iptv/preview?' + new URLSearchParams({provider:item.provider_id, kind:item.kind,
    id:item.id, ext:item.extension || '', series:item.series_id || ''});
}
function stopPreview() {
  const video = $('vod-preview-video');
  video.pause();
  video.removeAttribute('src');
  video.load();
}
async function previewFailure(url) {
  try {
    const response = await fetch(url, {headers:{Range:'bytes=0-0'}, cache:'no-store'});
    if (!response.ok) {
      const detail = (await response.text()).trim().slice(0, 120);
      return 'HTTP ' + response.status + (detail ? ' – ' + detail : '');
    }
    const data = await response.arrayBuffer();
    return data.byteLength ? t('vod.preview_format') : t('hub.error_empty');
  } catch (error) { return t('hub.error_connection'); }
}
function previewStatus(message, color) {
  $('vod-preview-status').textContent = message;
  $('vod-preview-status').style.color = color || '';
}
function openPreview(item, title) {
  const video = $('vod-preview-video');
  const url = previewUrl(item);
  stopPreview();
  $('vod-preview-title').textContent = title;
  previewStatus(t('vod.preview_loading'));
  video.onloadeddata = () => previewStatus(t('vod.preview_ok'), 'var(--green)');
  video.onerror = async () => {
    if (video.getAttribute('src') !== url) return;
    stopPreview();
    previewStatus(t('vod.preview_checking'));
    const reason = await previewFailure(url);
    if ($('vod-preview').open && !video.getAttribute('src'))
      previewStatus(t('vod.preview_failed') + ': ' + reason, 'var(--amber)');
  };
  video.src = url;
  if (!$('vod-preview').open) $('vod-preview').showModal();
  video.play().catch(() => {});
}
function previewButton(item, title) {
  const button = document.createElement('button');
  button.className = 'btn preview';
  button.textContent = '▶ ' + t('vod.preview');
  button.addEventListener('click', event => {
    event.preventDefault();
    openPreview(item, title);
  });
  return button;
}
function closeEditor() {
  editing = null;
  $('vod-editor').hidden = true;
  $('vod-editor-details').replaceChildren();
}
async function editSelected(item, button) {
  button.disabled = true;
  $('vod-selection-status').textContent = t('common.loading');
  try {
    const detail = await request('/api/iptv/plex/series?provider=' +
      encodeURIComponent(item.provider_id) + '&id=' + encodeURIComponent(item.id));
    editing = item;
    $('vod-editor-title').textContent = item.name + ' · ' + item.provider_name;
    $('vod-editor').hidden = false;
    renderDetails($('vod-editor-details'), item, detail);
    $('vod-selection-status').textContent = '';
  } catch (error) { $('vod-selection-status').textContent = error.message; }
  finally { button.disabled = false; }
}
function backupLine(row, item, mediaKind) {
  if (!item.backup) return;
  const line = document.createElement('div');
  line.className = 'delivery-status';
  line.append(text(t('vod.backup') + ': ' + item.backup + ' '));
  const remove = document.createElement('button');
  remove.className = 'btn';
  remove.textContent = t('vod.backup_remove');
  remove.addEventListener('click', async () => {
    remove.disabled = true;
    try {
      await post('/api/iptv/plex/backup', {provider_id:item.provider_id, id:item.id, kind:mediaKind});
      item.backup = '';
      line.remove();
    } catch (error) { $('vod-selection-status').textContent = error.message; }
    finally { remove.disabled = false; }
  });
  line.append(remove);
  row.append(line);
}
async function removeSelected(item, mediaKind, button) {
  if (!confirm(t('vod.remove_confirm') + ' ' + item.name)) return;
  button.disabled = true;
  try {
    await post('/api/iptv/plex/' + mediaKind, {
      provider_id:item.provider_id, id:item.id, selected:false});
    details.delete(item.provider_id + ':' + item.id);
    if (mediaKind === 'series' && editing?.provider_id === item.provider_id &&
        editing.id === item.id) closeEditor();
    await loadState();
    $('vod-selection-status').textContent = t('vod.removed');
  } catch (error) { $('vod-selection-status').textContent = error.message; }
  finally { button.disabled = false; }
}
const nameStatus = new Map();
function displayNameEditor(row, item, mediaKind) {
  const key = item.provider_id + ':' + mediaKind + ':' + item.id;
  const editor = document.createElement('div');
  editor.className = 'display-name';
  const label = document.createElement('label');
  label.textContent = t('vod.display_name') + ' ';
  const input = document.createElement('input');
  input.className = 'display-name-input';
  input.maxLength = 200;
  input.value = item.display_name || '';
  input.placeholder = item.original_name || item.name;
  input.title = t('vod.display_name_hint');
  const status = document.createElement('small');
  status.className = 'display-name-status';
  status.setAttribute('role', 'status');
  status.textContent = nameStatus.get(key) || '';
  input.addEventListener('input', () => {
    renaming = true;
    status.textContent = input.value === (item.display_name || '') ? '' : t('vod.display_name_unsaved');
  });
  input.addEventListener('blur', () => {
    if (input.value === (item.display_name || '')) renaming = false;
  });
  label.append(input);
  const save = document.createElement('button');
  save.className = 'btn';
  save.textContent = t('vod.display_name_save');
  const submit = async () => {
    save.disabled = true;
    try {
      const result = await post('/api/iptv/plex/name', {provider_id:item.provider_id,
        id:item.id, kind:mediaKind, name:input.value});
      renaming = false;
      nameStatus.set(key, '✓ ' + (result.display_name ?
        t('vod.display_name_saved') : t('vod.display_name_reset')));
      status.textContent = nameStatus.get(key);
      await loadState();
    } catch (error) { status.textContent = '✕ ' + error.message; }
    finally { save.disabled = false; }
  };
  save.addEventListener('click', submit);
  input.addEventListener('keydown', event => { if (event.key === 'Enter') submit(); });
  editor.append(label, save, status);
  if (item.display_name) {
    const original = document.createElement('small');
    original.className = 'display-name-original';
    original.textContent = ' ' + t('vod.provider_title') + ': ' + item.original_name;
    editor.append(original);
  }
  row.append(editor);
}
function selectionActions(row, item, mediaKind) {
  const actions = document.createElement('div');
  actions.className = 'selection-actions';
  const assign = document.createElement('button');
  assign.className = 'btn';
  assign.textContent = t('vod.assign_folders');
  assign.addEventListener('click', () => {
    document.querySelectorAll('.folder-assignment').forEach(panel => panel.remove());
    assigning = {item, mediaKind};
    renderAssignment(row, item, mediaKind);
  });
  if (mediaKind === 'series') {
    const edit = document.createElement('button');
    edit.className = 'btn';
    edit.textContent = t('vod.edit');
    edit.addEventListener('click', () => editSelected(item, edit));
    actions.append(edit);
    actions.append(assign);
  }
  const remove = document.createElement('button');
  remove.className = 'btn';
  remove.textContent = t('vod.remove');
  remove.addEventListener('click', () => removeSelected(item, mediaKind, remove));
  if (mediaKind === 'movie')
    actions.append(previewButton({...item, kind:'movie'}, item.name));
  actions.append(remove);
  if (mediaKind !== 'series') actions.append(assign);
  row.append(actions);
}
function renderAssignment(row, item, mediaKind) {
  const old = row.querySelector('.folder-assignment');
  if (old) old.remove();
  const panel = document.createElement('div');
  panel.className = 'folder-assignment';
  const boxes = [];
  for (const folder of state.folders.filter(folder => folder.kind === mediaKind)) {
    const label = document.createElement('label');
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.value = folder.id;
    box.checked = folder.items.some(member => member.provider_id === item.provider_id && member.id === item.id);
    label.append(box, text(' ' + folder.name));
    panel.append(label);
    boxes.push(box);
  }
  const save = document.createElement('button');
  save.className = 'btn';
  save.textContent = t('common.save');
  const cancel = document.createElement('button');
  cancel.className = 'btn';
  cancel.textContent = t('common.close');
  cancel.addEventListener('click', () => { assigning = null; panel.remove(); });
  save.addEventListener('click', async () => {
    const folder_ids = boxes.filter(box => box.checked).map(box => box.value);
    if (!folder_ids.length) {
      $('vod-selection-status').textContent = t('vod.folder_required');
      return;
    }
    save.disabled = true;
    try {
      await post('/api/iptv/plex/folder-assignment', {
        kind:mediaKind, provider_id:item.provider_id, id:item.id, folder_ids});
      assigning = null;
      await loadState();
      $('vod-selection-status').textContent = t('vod.saved');
    } catch (error) { $('vod-selection-status').textContent = error.message; }
    finally { save.disabled = false; }
  });
  panel.append(save, cancel);
  row.append(panel);
}
async function folderAction(payload) {
  try {
    await post('/api/iptv/plex/folders', payload);
    await loadState();
    $('vod-folder-status').textContent = t('vod.saved');
  } catch (error) { $('vod-folder-status').textContent = error.message; }
}
function renderFolders() {
  const root = $('vod-folders');
  root.replaceChildren();
  for (const mediaKind of ['movie', 'series']) {
    const folders = state.folders.filter(folder => folder.kind === mediaKind);
    const title = document.createElement('h3');
    title.textContent = t(mediaKind === 'movie' ? 'iptv.movies' : 'iptv.series');
    root.append(title);
    folders.forEach((folder, index) => {
      const row = document.createElement('div');
      row.className = 'folder-row';
      const name = document.createElement('span');
      name.textContent = folder.name + ' (' + folder.items.length + ')';
      row.append(name);
      function button(label, handler, disabled) {
        const element = document.createElement('button');
        element.className = 'btn';
        element.textContent = label;
        element.disabled = !!disabled;
        element.addEventListener('click', handler);
        row.append(element);
      }
      button('↑', () => {
        const ids = folders.map(f => f.id);
        [ids[index - 1], ids[index]] = [ids[index], ids[index - 1]];
        folderAction({action:'reorder', kind:mediaKind, ids});
      }, index === 0);
      button('↓', () => {
        const ids = folders.map(f => f.id);
        [ids[index + 1], ids[index]] = [ids[index], ids[index + 1]];
        folderAction({action:'reorder', kind:mediaKind, ids});
      }, index === folders.length - 1);
      button(t('vod.edit'), () => {
        const value = prompt(t('vod.folder_name'), folder.name);
        if (value !== null) folderAction({action:'rename', kind:mediaKind, id:folder.id, name:value});
      });
      if (folder.id !== (mediaKind === 'movie' ? 'movies' : 'series'))
        button(t('vod.remove'), () => {
          if (confirm(t('vod.delete_folder_confirm') + ' ' + folder.name))
            folderAction({action:'delete', kind:mediaKind, id:folder.id});
        });
      root.append(row);
    });
  }
}
function deliveryStatus(row, item) {
  const delivery = item.delivery;
  if (!delivery) return;
  const status = document.createElement('p');
  status.className = 'hint';
  if (delivery.failures.length) status.style.color = 'var(--amber)';
  else if (delivery.total && delivery.ready === delivery.total) status.style.color = 'var(--green)';
  status.textContent = t('hub.delivery') + ': ' + delivery.ready + '/' + delivery.total +
    ' ' + t('hub.delivering') + ' · ' + delivery.pending + ' ' + t('hub.pending');
  if (!delivery.total) status.append(text(' · ' + t('vod.no_streamable')));
  if (delivery.unverified)
    status.append(text(' · ' + delivery.unverified + ' ' + t('hub.unverified')));
  for (const failure of delivery.failures) {
    const reason = failure.error.startsWith('HTTP ') ? failure.error :
      t('hub.error_' + failure.error);
    status.append(text(' · ' + failure.count + ' × ' + reason));
  }
  if (delivery.checked)
    status.append(text(' · ' + t('hub.checked') + ' ' +
      new Date(delivery.checked * 1000).toLocaleString()));
  row.append(status);
}
function refreshSelected() {
  const root = $('vod-selected');
  root.replaceChildren();
  for (const item of state.movies) {
    const row = document.createElement('div');
    row.className = 'selected-row';
    row.textContent = '🎬 ' + item.name + ' · ' + item.provider_name;
    deliveryStatus(row, item);
    backupLine(row, item, 'movie');
    displayNameEditor(row, item, 'movie');
    selectionActions(row, item, 'movie');
    root.append(row);
  }
  for (const item of state.series) {
    const row = document.createElement('div');
    row.className = 'selected-row';
    const rule = item.mode === 'all' ? t('vod.all_series') :
      item.seasons.length + ' ' + t('vod.seasons') + ' · ' +
      item.episodes.length + ' ' + t('vod.episodes');
    row.textContent = '📺 ' + item.name + ' · ' + item.provider_name + ' · ' + rule;
    deliveryStatus(row, item);
    backupLine(row, item, 'series');
    displayNameEditor(row, item, 'series');
    selectionActions(row, item, 'series');
    root.append(row);
  }
  if (!root.childElementCount) {
    root.textContent = t('vod.none');
  }
  for (const check of document.querySelectorAll('#vod-items > .media-row > label input')) {
    const selected = check.dataset.kind === 'movies' ? selectedMovie(check.dataset.id) :
      selectedSeries(check.dataset.id);
    check.checked = check.dataset.kind === 'movies' ? selected : selected?.mode === 'all';
    check.indeterminate = check.dataset.kind === 'series' && selected?.mode === 'custom';
  }
  $('vod-tree').textContent = location.origin + state.plexfs_path;
  $('vod-pending').textContent = state.pending_sizes;
  $('vod-active').textContent = state.active_streams;
  $('vod-refresh-status').textContent = state.refresh.running ?
    t('vod.refreshing') + ' ' + state.refresh.done + '/' + state.refresh.total +
      ' · ' + t('vod.errors') + ': ' + state.refresh.errors :
    (state.refresh.last_run ? t('vod.last_refresh') + ': ' +
      new Date(state.refresh.last_run * 1000).toLocaleString() : '');
  if (document.activeElement !== $('vod-streams')) $('vod-streams').value = state.max_streams;
  if (document.activeElement !== $('vod-section')) $('vod-section').value = state.section_id;
}
function makeCard(item) {
  item = {...item, provider_id:$('vod-provider').value};
  const row = document.createElement('div');
  row.className = 'media-row';
  const label = document.createElement('label');
  const check = document.createElement('input');
  check.type = 'checkbox';
  check.dataset.id = item.id;
  check.dataset.kind = kind;
  check.checked = kind === 'movies' ? selectedMovie(item.id) :
    selectedSeries(item.id)?.mode === 'all';
  check.indeterminate = kind === 'series' && selectedSeries(item.id)?.mode === 'custom';
  label.append(check, text(' ' + item.name));
  row.append(label);
  if (kind === 'movies') {
    const preview = previewButton({...item, kind:'movie'}, item.name);
    preview.classList.add('details');
    preview.disabled = !item.extension;
    row.append(preview);
    check.addEventListener('change', async () => {
      try {
        await post('/api/iptv/plex/movie', {provider_id:item.provider_id,
          id:item.id, selected:check.checked});
        await loadState();
      } catch (error) { check.checked = !check.checked; $('vod-status').textContent = error.message; }
    });
  } else {
    const button = document.createElement('button');
    button.className = 'btn details';
    button.textContent = t('vod.details');
    const content = document.createElement('div');
    content.className = 'episodes';
    button.addEventListener('click', async () => {
      if (content.childElementCount) {
        content.replaceChildren();
        return;
      }
      button.disabled = true;
      try {
        const key = item.provider_id + ':' + item.id;
        const detail = details.get(key) || await request('/api/iptv/plex/series?provider=' +
          encodeURIComponent(item.provider_id) + '&id=' + encodeURIComponent(item.id));
        details.set(key, detail);
        renderDetails(content, item, detail);
      } catch (error) { $('vod-status').textContent = error.message; }
      finally { button.disabled = false; }
    });
    check.addEventListener('change', async () => {
      try {
        const result = await post('/api/iptv/plex/series', {provider_id:item.provider_id,
          id:item.id, selected:check.checked, mode:'all'});
        if (result.selected_episodes === 0)
          $('vod-status').textContent = t('vod.no_streamable');
        await loadState();
        const key = item.provider_id + ':' + item.id;
        if (check.checked && content.childElementCount) {
          details.set(key, result.series);
          renderDetails(content, item, result.series);
        } else {
          details.delete(key);
          content.replaceChildren();
        }
      } catch (error) { check.checked = !check.checked; $('vod-status').textContent = error.message; }
    });
    row.append(button, content);
  }
  return row;
}
function renderDetails(root, item, detail) {
  root.replaceChildren();
  const show = document.createElement('label');
  const all = document.createElement('input');
  all.type = 'checkbox';
  all.checked = detail.mode === 'all';
  show.append(all, text(' ' + t('vod.all_series')));
  root.append(show);
  all.addEventListener('change', async () => {
    root.querySelectorAll('input').forEach(input => { input.disabled = true; });
    try {
      const result = await post('/api/iptv/plex/series', {provider_id:item.provider_id,
        id:item.id, selected:all.checked, mode:'all'});
      if (result.selected_episodes === 0 && all.checked)
        $('vod-status').textContent = t('vod.no_streamable');
      await loadState();
      const key = item.provider_id + ':' + item.id;
      const cardCheck = root.parentElement.querySelector(':scope > label input');
      if (cardCheck) cardCheck.checked = all.checked;
      if (all.checked) {
        details.set(key, result.series);
        renderDetails(root, item, result.series);
      } else {
        details.delete(key);
        root.replaceChildren();
        if (root.id === 'vod-editor-details') closeEditor();
      }
    } catch (error) {
      renderDetails(root, item, detail);
      $('vod-status').textContent = error.message;
    }
  });
  for (const season of detail.seasons) {
    const section = document.createElement('section');
    section.className = 'season';
    const title = document.createElement('label');
    const seasonCheck = document.createElement('input');
    seasonCheck.type = 'checkbox';
    seasonCheck.checked = detail.mode === 'all' ||
      detail.selected_seasons.includes(season.number);
    seasonCheck.dataset.season = season.number;
    title.append(seasonCheck, text(' ' + t('vod.season') + ' ' + season.number));
    section.append(title);
    const episodeBoxes = [];
    for (const episode of season.episodes) {
      const label = document.createElement('label');
      label.className = 'episode';
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.checked = episode.selected;
      check.dataset.id = episode.id;
      check.dataset.explicit = episode.selected_by_episode ? '1' : '0';
      check.disabled = !episode.extension;
      const code = 'S' + String(episode.season).padStart(2,'0') +
        'E' + String(episode.episode).padStart(2,'0');
      label.append(check, text(' ' + code + ' · ' + episode.name +
        (episode.extension ? '' : ' · ' + t('vod.no_extension'))));
      const line = document.createElement('div');
      line.className = 'episode-line';
      line.append(label);
      if (episode.extension)
        line.append(previewButton({provider_id:item.provider_id, id:episode.id, kind:'episode', series_id:item.id,
          extension:episode.extension}, item.name + ' · ' + code + ' · ' + episode.name));
      section.append(line);
      episodeBoxes.push(check);
      check.addEventListener('change', async () => {
        if (detail.mode === 'all') {
          for (const box of root.querySelectorAll('.season input[type=checkbox][data-season]'))
            if (box !== seasonCheck) box.checked = true;
        }
        if (detail.mode === 'all' || seasonCheck.checked) {
          seasonCheck.checked = false;
        }
        await saveCustom(item, detail, root);
      });
    }
    seasonCheck.addEventListener('change', async () => {
      if (detail.mode === 'all') {
        for (const box of root.querySelectorAll('.season input[type=checkbox][data-season]'))
          if (box !== seasonCheck) box.checked = true;
        for (const box of episodeBoxes) box.checked = seasonCheck.checked;
      } else if (!seasonCheck.checked) {
        for (const box of episodeBoxes) box.checked = box.dataset.explicit === '1';
      } else {
        for (const box of episodeBoxes) box.checked = true;
      }
      await saveCustom(item, detail, root);
    });
    root.append(section);
  }
}
async function saveCustom(item, detail, root) {
  const seasons = [...root.querySelectorAll('.season input[data-season]:checked')]
    .map(box => Number(box.dataset.season));
  const selectedSeasons = new Set(seasons);
  const episodes = [...root.querySelectorAll('.episode input[type=checkbox]:checked')]
    .filter(box => {
      const season = Number(box.closest('.season').querySelector('[data-season]').dataset.season);
      return !selectedSeasons.has(season);
    }).map(box => box.dataset.id);
  try {
    root.querySelectorAll('input').forEach(input => { input.disabled = true; });
    let result = null;
    if (!seasons.length && !episodes.length) {
      await post('/api/iptv/plex/series', {provider_id:item.provider_id,
        id:item.id, selected:false});
    } else {
      result = await post('/api/iptv/plex/series', {provider_id:item.provider_id,
        id:item.id, selected:true, mode:'custom', seasons, episodes});
      if (result.selected_episodes === 0)
        $('vod-status').textContent = t('vod.no_streamable');
    }
    await loadState();
    const key = item.provider_id + ':' + item.id;
    const cardCheck = root.parentElement.querySelector(':scope > label input');
    if (cardCheck) cardCheck.checked = false;
    if (result && result.series) {
      details.set(key, result.series);
      renderDetails(root, item, result.series);
    } else {
      details.delete(key);
      root.replaceChildren();
      if (root.id === 'vod-editor-details') closeEditor();
    }
  } catch (error) {
    renderDetails(root, item, detail);
    $('vod-status').textContent = error.message;
  }
}
async function loadItems(reset) {
  const provider = $('vod-provider').value;
  if (!provider) { $('vod-items').replaceChildren(); return; }
  if (reset) { offset = 0; $('vod-items').replaceChildren(); }
  const data = await request('/api/iptv/catalog?id=' + encodeURIComponent(provider) +
    '&kind=' + kind + '&q=' + encodeURIComponent(query) + '&offset=' + offset);
  for (const item of data.items) $('vod-items').append(makeCard(item));
  offset += data.items.length;
  more = data.more;
  $('vod-more').hidden = !more;
  $('vod-status').textContent = data.items.length ? '' : t('vod.no_results');
}
async function loadState() {
  const updated = await request('/api/iptv/plex');
  if (assigning || renaming) return;
  state = updated;
  const provider = $('vod-provider').value;
  $('vod-provider').replaceChildren();
  for (const item of state.providers) {
    const option = document.createElement('option');
    option.value = item.id; option.textContent = item.name;
    $('vod-provider').append(option);
  }
  if (state.providers.some(item => item.id === provider)) $('vod-provider').value = provider;
  renderFolders();
  refreshSelected();
}
function search() {
  query = $('vod-search').value.trim();
  loadItems(true).catch(error => {$('vod-status').textContent = error.message;});
}
async function pollCatalogRefresh(provider) {
  try {
    const result = await request('/api/iptv/catalog/status?id=' + encodeURIComponent(provider));
    if ($('vod-provider').value !== provider) return;
    $('vod-catalog-refresh-status').style.color = result.result === false ? 'var(--amber)' : '';
    if (result.running) {
      $('vod-catalog-refresh-status').textContent = iptvCatalogMessage(result);
      setTimeout(() => pollCatalogRefresh(provider), 1000);
    } else if (result.result) {
      $('vod-catalog-refresh-status').textContent = iptvCatalogMessage(result);
      await loadItems(true);
    } else {
      $('vod-catalog-refresh-status').textContent = iptvCatalogMessage(result);
      if (result.stage === 'epg' && ['live', 'movies', 'series'].every(
          kind => (result.completed || []).includes(kind))) await loadItems(true);
    }
  } catch (error) { $('vod-catalog-refresh-status').textContent = error.message; }
}
$('vod-catalog-refresh').addEventListener('click', async () => {
  const provider = $('vod-provider').value;
  if (!provider) { $('vod-catalog-refresh-status').textContent = t('iptv.save_first'); return; }
  try {
    await post('/api/iptv/catalog/update', {id:provider});
    $('vod-catalog-refresh-status').style.color = '';
    $('vod-catalog-refresh-status').textContent = t('vod.catalog_refreshing');
    await pollCatalogRefresh(provider);
  } catch (error) { $('vod-catalog-refresh-status').textContent = t('vod.catalog_start_error'); }
});
$('vod-save').addEventListener('click', async () => {
  try {
    await post('/api/iptv/plex/settings', {max_streams:Number($('vod-streams').value),
      section_id:$('vod-section').value.trim()});
    await loadState();
    $('vod-status').textContent = t('vod.saved');
  } catch (error) { $('vod-status').textContent = error.message; }
});
$('vod-provider').addEventListener('change', () => {
  $('vod-catalog-refresh-status').textContent = '';
  $('vod-catalog-refresh-status').style.color = '';
  search();
  if ($('vod-provider').value) pollCatalogRefresh($('vod-provider').value);
});
$('vod-editor-close').addEventListener('click', closeEditor);
$('vod-preview-close').addEventListener('click', () => $('vod-preview').close());
$('vod-preview').addEventListener('close', stopPreview);
for (const mediaKind of ['movie', 'series']) {
  $('vod-add-' + mediaKind + '-folder').addEventListener('click', () => {
    const name = prompt(t('vod.folder_name'));
    if (name !== null) folderAction({action:'create', kind:mediaKind, name});
  });
}
$('vod-search').addEventListener('input', () => {
  clearTimeout(timer); timer = setTimeout(search, 250);
});
for (const tab of document.querySelectorAll('[data-kind]')) tab.addEventListener('click', () => {
  kind = tab.dataset.kind;
  document.querySelectorAll('[data-kind]').forEach(button => button.classList.toggle('active', button === tab));
  search();
});
$('vod-more').addEventListener('click', () => loadItems(false).catch(error =>
  $('vod-status').textContent = error.message));
$('vod-refresh').addEventListener('click', async () => {
  try {
    await post('/api/iptv/plex/refresh', {});
    await loadState();
  } catch (error) { $('vod-refresh-status').textContent = error.message; }
});
setInterval(() => !assigning && !renaming && loadState().catch(error => {
  $('vod-refresh-status').textContent = error.message;
}), 5000);
loadState().then(() => {
  search();
  if ($('vod-provider').value) pollCatalogRefresh($('vod-provider').value);
}).catch(error => {$('vod-status').textContent = error.message;});
</script>
"""
    style = """
main{max-width:1000px;margin:26px auto;padding:0 18px 40px;}
h1{font-family:'JetBrains Mono',monospace;font-size:20px;margin-bottom:8px;}
h2{font-size:15px;margin-bottom:12px;}
.hint{color:var(--muted);font-size:12px;line-height:1.55;margin:9px 0;}
.warning{padding:12px;border:1px solid var(--amber);border-radius:8px;color:var(--amber);font-size:12px;margin:14px 0;}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:17px;margin:14px 0;}
input,select{background:var(--surface2);border:1px solid var(--border);color:var(--text);border-radius:6px;padding:8px;font:inherit;}
.card>label{display:block;color:var(--muted);font-size:11px;margin:10px 0 4px;}
.card>input{display:block;width:min(100%,520px);}
.primary{margin-top:10px;}
.toolbar{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0;}
.toolbar input{flex:1;min-width:180px;}
.tab{border:1px solid var(--border);background:var(--surface2);color:var(--text);border-radius:6px;padding:8px 12px;cursor:pointer;}
.tab.active{background:var(--accent);border-color:var(--accent);color:white;}
.media-row,.selected-row{border-top:1px solid var(--border);padding:10px 0;font-size:13px;}
.selected-row{overflow-wrap:anywhere;}
.selection-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;}
.display-name{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px;}
.display-name-input{min-width:220px;}
.display-name-original{color:var(--muted);}
.display-name-status{color:var(--accent);}
.folder-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:5px 0;}
.folder-row span{overflow-wrap:anywhere;flex:1;min-width:120px;}
.folder-assignment{padding:10px 0;}
.folder-assignment label{display:block;overflow-wrap:anywhere;padding:4px;}
.media-row>label{display:inline-flex;align-items:center;gap:7px;max-width:calc(100% - 115px);overflow-wrap:anywhere;}
.details{float:right;padding:4px 8px;}
.episodes{clear:both;padding:8px 8px 0 20px;}
.season{border-left:2px solid var(--border);padding:5px 10px;margin:8px 0;}
.episode{display:block;font-size:12px;padding:5px 4px;color:var(--muted);flex:1;}
.episode-line{display:flex;align-items:center;gap:8px;}
.preview{padding:3px 8px;font-size:11px;}
dialog{margin:auto;background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:17px;width:min(92vw,900px);}
dialog::backdrop{background:rgba(0,0,0,.6);}
dialog video{width:100%;max-height:60vh;background:#000;border-radius:6px;}
code{overflow-wrap:anywhere;}
"""
    body = body.replace("<script>", "<script>" + IPTV_CATALOG_STATUS_JS, 1)
    body = body.replace("<main>", iptv_nav("vod") + '<main class="media-workspace-content">', 1)
    return html_page("Media Management", body, style + IPTV_WORKSPACE_CSS)
