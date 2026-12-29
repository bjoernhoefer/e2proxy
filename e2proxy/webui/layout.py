"""Browser-local ordering of independent WebUI cards."""

HEADER_CSS = """
.header{min-height:60px;padding:12px 24px}
.header-right .btn,.header-right .select,.header-right .theme-toggle{
  display:inline-flex;align-items:center;justify-content:center;gap:6px;
  flex-shrink:0;min-height:32px;line-height:16px}
.header-right .theme-toggle{min-width:32px}
@media(max-width:700px),(pointer:coarse){
  .header-right .btn,.header-right .select,.header-right .theme-toggle,
  .media-workspace-content button,.media-workspace-content a.btn,.media-workspace-content select,
  .media-workspace-content input:not([type=checkbox]),
  .media-dialog button,.media-dialog input:not([type=checkbox]),.media-dialog select{min-height:44px}
  .media-workspace-content a.btn{display:inline-flex;align-items:center}
  .header-right .theme-toggle{min-width:44px}
  .layout-toolbar .btn,.layout-controls .btn{min-width:44px;min-height:44px}
}
@media(max-width:700px){
  .header{padding:12px 16px;flex-wrap:wrap;gap:8px}
  .header-right{min-width:0;flex-wrap:wrap;gap:6px}
  .header-right .btn,.header-right .select{padding-left:8px;padding-right:8px}
  .tab-panel>.card{overflow-x:auto}
  .help-card{min-width:0;overflow-x:auto;overflow-wrap:anywhere}
}
"""

LAYOUT_CSS = HEADER_CSS + """
.layout-toolbar{display:flex;justify-content:flex-end;align-items:center;gap:8px;
  flex-wrap:wrap;margin:0 0 12px}
.layout-toolbar [hidden]{display:none!important}
.layout-status{color:var(--red);font-size:11px}
.layout-status:empty{margin-left:-8px}
.layout-controls{float:right;display:flex;gap:6px;margin:-4px 0 8px 8px}
.layout-controls .btn:disabled{opacity:.4;cursor:default}
.help-grid>.layout-toolbar{grid-column:1/-1}
.header-right>.layout-toolbar{margin:0}
#home-layout>.layout-card>.layout-controls{align-self:flex-end;float:none;flex-shrink:0;margin:6px 6px 0}
.media-workspace-content .card,.help-card,.media-box{
  background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:20px}
.media-workspace-content .card-title,.media-workspace-content .card h2,.help-card-title{
  font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:700;color:var(--accent);
  letter-spacing:1px;text-transform:uppercase;line-height:1.4;margin-bottom:14px}
.media-workspace-tabs{gap:2px;border-bottom:1px solid var(--border)}
.media-workspace-tabs .btn{font-family:'JetBrains Mono',monospace;font-size:11px;
  padding:8px 16px;background:none;border:0;border-bottom:2px solid transparent;
  border-radius:0;color:var(--muted)}
.media-workspace-tabs .btn:hover{color:var(--text)}
.media-workspace-tabs .btn[aria-current="page"]{color:var(--accent2)}
"""

LAYOUT_JS = r"""
<script>
document.addEventListener('DOMContentLoaded', function() {
  const scopes = [...document.querySelectorAll('.tab-panel, main.media-workspace-content, .help-grid, .layout-region, #workspace-sources, #workspace-rules')];
  for (const scope of scopes) {
    const cards = [...scope.children].filter(el =>
      el.classList.contains('card') || el.classList.contains('help-card') || el.classList.contains('layout-card'));
    if (cards.length < 2) continue;
    const tab = location.pathname === '/iptv' ? ':' + (new URLSearchParams(location.search).get('tab') || 'vod') : '';
    const page = location.pathname + tab + ':' + (scope.id || (scope.classList.contains('help-grid') ? 'help' : 'main'));
    const key = 'e2proxy-layout-v1:' + page;
    const ids = cards.map(card => {
      const heading = card.querySelector('.card-title, .help-card-title, h2');
      const translated = heading && (heading.matches('[data-i18n]') ? heading : heading.querySelector('[data-i18n]'));
      const fallback = card.querySelector('[id], [data-i18n]');
      return card.id ? 'id:' + card.id : translated ? 'title:' + translated.dataset.i18n :
        heading ? 'text:' + heading.textContent.trim() :
        fallback ? 'content:' + (fallback.id || fallback.dataset.i18n) : '';
    });
    if (ids.some(id => !id) || new Set(ids).size !== ids.length) continue;
    const byId = new Map(ids.map((id, i) => [id, cards[i]]));
    const defaults = cards.slice();
    const toolbar = document.createElement('div');
    toolbar.className = 'layout-toolbar';
    const edit = document.createElement('button');
    edit.type = 'button'; edit.className = 'btn';
    const reset = document.createElement('button');
    reset.type = 'button'; reset.className = 'btn'; reset.hidden = true;
    const status = document.createElement('span');
    status.className = 'layout-status'; status.setAttribute('role', 'status');
    toolbar.append(edit, reset, status);
    const toolbarTarget = scope.dataset.layoutToolbar && document.querySelector(scope.dataset.layoutToolbar);
    if (toolbarTarget) toolbarTarget.appendChild(toolbar);
    else if (scope.classList.contains('layout-region')) scope.parentNode.insertBefore(toolbar, scope);
    else scope.insertBefore(toolbar, cards[0]);
    let editing = false;
    let storageError = false;
    function current() {
      const found = [...scope.children].filter(el => byIdHas(el));
      return scope.classList.contains('layout-region') ?
        found.sort((a, b) => Number(a.style.order || 0) - Number(b.style.order || 0)) : found;
    }
    function byIdHas(el) { return cards.includes(el); }
    function visible(card) {
      return !card.hidden && !(document.body.dataset.role === 'sat' && card.classList.contains('role-iptv')) &&
        !(document.body.dataset.role === 'iptv' && card.classList.contains('role-sat'));
    }
    function label(key, fallback) {
      let value = key;
      try { if (typeof t === 'function') value = t(key); } catch (error) { /* localStorage blocked */ }
      return value === key ? fallback : value;
    }
    function arrange(order) {
      if (scope.classList.contains('layout-region')) {
        order.forEach((card, i) => { card.style.order = String(i); });
        return;
      }
      const slots = current().map(card => {
        const slot = document.createComment('card');
        scope.insertBefore(slot, card);
        return slot;
      });
      order.forEach((card, i) => { scope.insertBefore(card, slots[i]); slots[i].remove(); });
    }
    function save() {
      try {
        localStorage.setItem(key, JSON.stringify(current().map(card => ids[cards.indexOf(card)])));
        storageError = false;
      } catch (error) { storageError = true; }
      render();
    }
    function render() {
      edit.textContent = editing ? label('layout.done', 'Done') : label('layout.edit', 'Customize page');
      edit.dataset.i18n = editing ? 'layout.done' : 'layout.edit';
      edit.setAttribute('aria-pressed', String(editing));
      reset.textContent = label('layout.reset', 'Reset order');
      reset.dataset.i18n = 'layout.reset';
      reset.hidden = !editing;
      status.textContent = storageError ? label('layout.storage_error', 'Order could not be saved in this browser.') : '';
      const ordered = current().filter(visible);
      cards.filter(card => !visible(card)).forEach(card => {
        const old = card.querySelector(':scope > .layout-controls');
        if (old) old.remove();
      });
      const sideBySide = ordered.length > 1 &&
        ordered[0].getBoundingClientRect().top === ordered[1].getBoundingClientRect().top;
      const directions = sideBySide ? [['up', 'left', -1, '←'], ['down', 'right', 1, '→']] :
        [['up', 'up', -1, '↑'], ['down', 'down', 1, '↓']];
      ordered.forEach((card, index) => {
        const old = card.querySelector(':scope > .layout-controls');
        if (old) old.remove();
        if (!editing) return;
        const controls = document.createElement('div');
        controls.className = 'layout-controls';
        const heading = card.querySelector('.card-title, .help-card-title, h2');
        const name = card.dataset.layoutLabel ? label(card.dataset.layoutLabel, 'Box') :
          heading ? heading.textContent.trim() : label('layout.box', 'Box');
        for (const [direction, text, offset, symbol] of directions) {
          const button = document.createElement('button');
          button.type = 'button'; button.className = 'btn'; button.textContent = symbol;
          button.disabled = index + offset < 0 || index + offset >= ordered.length;
          button.setAttribute('aria-label', label('layout.' + text, text) + ': ' + name);
          button.addEventListener('click', () => {
            const next = current(), active = next.filter(visible), at = active.indexOf(card), other = at + offset;
            if (other < 0 || other >= active.length) return;
            const first = next.indexOf(card), second = next.indexOf(active[other]);
            [next[first], next[second]] = [next[second], next[first]];
            arrange(next); save();
            const buttons = card.querySelectorAll(':scope > .layout-controls button');
            const preferred = buttons[direction === 'up' ? 0 : 1];
            (preferred && !preferred.disabled ? preferred : buttons[direction === 'up' ? 1 : 0] || edit).focus();
          });
          controls.appendChild(button);
        }
        card.insertBefore(controls, card.firstChild);
      });
    }
    try {
      const saved = JSON.parse(localStorage.getItem(key) || '[]');
      if (Array.isArray(saved)) {
        const unique = [...new Set(saved.filter(id => typeof id === 'string' && byId.has(id)))];
        arrange([...unique.map(id => byId.get(id)), ...cards.filter(card => !unique.includes(ids[cards.indexOf(card)]))]);
      }
    } catch (error) { storageError = true; }
    edit.addEventListener('click', () => { editing = !editing; render(); });
    reset.addEventListener('click', () => { arrange(defaults); save(); });
    render();
    const observer = new MutationObserver(() => { if (editing) render(); });
    cards.forEach(card => observer.observe(card, {attributes: true, attributeFilter: ['hidden']}));
  }
});
</script>
"""
