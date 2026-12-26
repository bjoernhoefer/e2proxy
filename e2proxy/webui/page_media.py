"""Compact media workspace. Data is fetched on demand from the media APIs."""
from e2proxy.webui.base import html_page
from e2proxy.webui.bouquet_browser import BOUQUET_JS
from e2proxy.webui.iptv_nav import IPTV_WORKSPACE_CSS, iptv_nav
from e2proxy.webui.page_media_js import MEDIA_JS

CSS = """
.media-workspace-content{margin-top:16px}
.media-workspace-content button,.media-workspace-content select,.media-workspace-content input{min-height:44px}
.media-workspace-content a.btn{min-height:44px;display:inline-flex;align-items:center}
.media-workspace-content button:focus-visible,.media-workspace-content a:focus-visible,
.media-workspace-content input:focus-visible,.media-workspace-content select:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.media-workspace-content input:not([type=checkbox]),.media-workspace-content select{
 background:var(--surface2);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:8px;max-width:100%}
.media-workspace-content label{display:block;font-size:12px;margin:9px 0}
.media-workspace-content fieldset{border:1px solid var(--border);border-radius:6px;padding:8px;min-width:0}
.media-workspace-content legend{font-size:12px;color:var(--muted);padding:0 4px}
.media-workspace-content label input:not([type=checkbox]),.media-workspace-content label select{display:block;width:100%;margin-top:4px}
.media-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:14px}
.media-box{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:14px;min-width:0}
.media-toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.media-toolbar input,.media-toolbar select{flex:1;min-width:0}
.media-rows{display:grid;gap:4px}
.media-row{display:flex;width:100%;text-align:left;align-items:center;gap:10px;padding:6px 8px;white-space:normal}
.media-row .info{min-width:0;flex:1;overflow-wrap:anywhere}
.media-row small,.media-hint{display:block;color:var(--muted);font-size:12px;line-height:1.5}
.media-row small.media-error{color:var(--red)}
.media-logo{width:48px;height:40px;flex:0 0 48px;display:grid;place-items:center}
.media-logo img{max-width:100%;max-height:100%;object-fit:contain}
.media-detail-tabs{display:flex;gap:4px;flex-wrap:wrap;margin:10px 0}
.media-detail-tabs .btn[aria-selected=true]{border-color:var(--accent);color:var(--accent2)}
.media-actions{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0}
.media-error{color:var(--red);font-size:12px;overflow-wrap:anywhere}
.media-list-item{padding:8px 0;border-bottom:1px solid var(--border);overflow-wrap:anywhere}
.media-checkbox{display:flex!important;align-items:center;gap:8px}
.media-checkbox input{min-width:24px;min-height:24px}
.media-workspace-content [hidden]{display:none!important}
dialog.media-dialog{margin:auto;max-height:90vh;width:min(650px,calc(100% - 24px));overflow:auto;
 background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:16px}
dialog.media-dialog::backdrop{background:#0009}
.media-dialog button,.media-dialog input,.media-dialog select{min-height:44px;max-width:100%}
.media-dialog input,.media-dialog select{background:var(--surface2);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:8px}
.media-dialog label{display:block;font-size:12px;margin:9px 0}
.media-dialog label input:not([type=checkbox]),.media-dialog label select{display:block;width:100%;margin-top:4px}
.media-dialog [hidden]{display:none!important}
.media-dialog .media-checkbox{display:flex}
.media-dialog .media-checkbox input{min-width:24px}
@media(max-width:700px){.media-grid{display:block}.media-detail{margin-top:12px}
 body.media-detail-open #media-list-panel{display:none}body.media-detail-open .media-detail{margin-top:0}
 .media-back{display:inline-block!important}}
"""

BODY = """
<div class="header"><a class="logo" href="/">e2<span>proxy</span></a>
 <div class="header-right"><a class="btn" href="/" data-i18n="nav.mainpage">Main page</a>
 <button class="theme-toggle" id="theme-toggle-btn" onclick="toggleTheme()" aria-label="Theme" data-i18n-aria="media.theme">☀</button></div></div>
__NAV__
<main class="media-workspace-content">
 <section id="workspace-tv">
  <div class="media-grid">
   <div id="media-list-panel" class="media-box">
    <div class="media-toolbar"><input id="media-query" type="search" placeholder="Search" data-i18n-ph="common.search" aria-label="Search" data-i18n-aria="common.search">
      <select id="media-bouquet" aria-label="Bouquet" data-i18n-aria="media.bouquet"><option value="" data-i18n="media.all">All channels</option></select></div>
    <div class="media-actions"><button class="btn" id="media-add" data-i18n="media.add">Add channel</button>
      <button class="btn" id="media-folders" data-i18n="media.edit_bouquets">Edit bouquets</button></div>
    <p id="media-list-status" class="media-hint" role="status"></p><div id="media-list" class="media-rows"></div>
    <div class="media-actions"><button class="btn" id="media-prev" data-i18n="media.previous">Previous</button>
      <button class="btn" id="media-next" data-i18n="media.next">Next</button></div>
   </div>
   <div id="media-detail" class="media-box media-detail" hidden>
    <button class="btn media-back" id="media-back" style="display:none" data-i18n="media.back">Back to channels</button>
    <h2 id="media-detail-title"></h2>
    <div class="media-detail-tabs" role="tablist">
     <button class="btn" role="tab" data-detail-tab="general" data-i18n="media.general">General</button>
     <button class="btn" role="tab" data-detail-tab="bindings" data-i18n="media.sources">Sources</button>
     <button class="btn" role="tab" data-detail-tab="metadata" data-i18n="media.metadata">Logo &amp; EPG</button>
     <button class="btn" role="tab" data-detail-tab="exports" data-i18n="media.exports">Exports</button>
    </div>
    <div data-detail-panel="general">
     <label><span data-i18n="media.name">Name</span><input id="edit-name" maxlength="100"></label>
     <label><span data-i18n="media.number">Channel number</span><input id="edit-number" type="number" min="1" max="99999"></label>
     <fieldset><legend data-i18n="media.bouquets">Bouquets</legend><div id="edit-folders"></div></fieldset>
    </div>
    <div data-detail-panel="bindings" hidden><div id="edit-bindings"></div>
     <div class="media-actions"><button class="btn" id="add-binding" data-i18n="media.add_source">Add source</button>
      <button class="btn" id="merge-open" data-i18n="media.merge">Merge channels</button></div>
    </div>
    <div data-detail-panel="metadata" hidden>
     <div class="media-logo" id="edit-logo-preview" aria-hidden="true"></div>
     <label><span data-i18n="media.logo">Logo</span><select id="edit-logo"></select></label>
     <label><span data-i18n="media.epg_mode">EPG source</span><select id="edit-epg-mode">
      <option value="auto" data-i18n="media.auto">Automatic</option><option value="sat">SAT</option>
      <option value="online" data-i18n="media.online">Online</option><option value="iptv">IPTV</option></select></label>
     <div id="epg-picker" hidden><label id="epg-feed-label"><span data-i18n="media.feed">Feed</span><select id="edit-feed"></select></label>
      <label><span data-i18n="media.epg_search">Find EPG channel</span><input id="epg-query" type="search"></label>
      <button class="btn" id="epg-search" data-i18n="common.search">Search</button>
      <button class="btn" id="epg-refresh" data-i18n="media.refresh_feed">Refresh feed cache</button>
      <label><span data-i18n="media.epg_choice">Selected EPG channel</span><select id="edit-epg-choice"></select></label></div>
     <p class="media-hint" data-i18n="media.epg_fixed">An explicit selection is not replaced automatically. Cached data may be stale or unavailable.</p>
    </div>
    <div data-detail-panel="exports" hidden><p class="media-hint" data-i18n="media.exports_hint">Bouquet permissions also apply to these channel permissions.</p>
     <div id="edit-exports"></div></div>
    <div class="media-actions"><button class="btn btn-primary" id="media-save" data-i18n="common.save">Save</button>
     <button class="btn btn-danger" id="media-remove" data-i18n="media.remove">Remove channel</button></div>
    <p id="media-detail-status" class="media-error" role="alert"></p>
   </div>
  </div>
 </section>
 <section id="workspace-sources" class="media-box" hidden>
  <h2 data-i18n="media.sources">Sources</h2>
  <p class="media-hint" data-i18n="media.source_hint">Provider and delivery settings remain in the existing editor. Receiver configuration remains in Settings.</p>
  <div class="media-actions"><a class="btn role-iptv" href="/iptv?tab=settings" data-i18n="media.provider_settings">Provider &amp; delivery settings</a>
   <a class="btn role-sat" href="/settings" data-i18n="media.receiver_settings">Receiver settings</a></div>
  <p class="media-hint" data-i18n="media.delivery_hint">Direct delivery cannot observe provider failures or stream duration, or control failover after redirect. Proxy delivery retains control.</p>
  <h2 data-i18n="media.feeds">Online EPG feeds</h2><div id="feed-rows"></div>
  <div class="media-actions"><button class="btn" id="feed-add" data-i18n="media.add_feed">Add feed</button>
   <button class="btn btn-primary" id="feed-save" data-i18n="common.save">Save</button></div>
  <p id="feed-status" class="media-error" role="alert"></p>
 </section>
 <section id="workspace-rules" class="media-box" hidden>__RULES__</section>
</main>
<dialog id="picker-dialog" class="media-dialog"><h2 data-i18n="media.pick_source">Choose a source</h2>
 <p class="media-hint" data-i18n="media.picker_hint">Browse favorites or choose a provider and bouquet. Search covers all sources.</p>
 <label><span data-i18n="media.picker_source">Source / provider</span><select id="picker-source"></select></label>
 <label><span data-i18n="media.bouquet">Bouquet</span><select id="picker-group"></select></label>
 <label><span data-i18n="media.node">Node</span><select id="picker-node"></select></label>
 <label><span data-i18n="media.receiver">Receiver</span><select id="picker-receiver"></select></label>
 <div class="media-toolbar"><input id="picker-query" type="search" placeholder="Search" data-i18n-ph="common.search" aria-label="Search" data-i18n-aria="common.search">
 <button class="btn" id="picker-search" data-i18n="common.search">Search</button></div>
 <div id="picker-list" class="media-rows"></div><div class="media-actions">
 <button class="btn" id="picker-more" data-i18n="media.next">Next</button>
 <button class="btn" id="picker-close" data-i18n="common.close">Close</button></div>
 <p id="picker-status" class="media-error" role="alert"></p></dialog>
<dialog id="folder-dialog" class="media-dialog"><h2 data-i18n="media.edit_bouquets">Edit bouquets</h2>
 <div id="folder-rows"></div><div class="media-toolbar"><input id="folder-name" maxlength="100" placeholder="New bouquet" data-i18n-ph="media.new_bouquet" aria-label="New bouquet" data-i18n-aria="media.new_bouquet">
 <button class="btn" id="folder-add" data-i18n="media.add">Add</button></div>
 <div class="media-actions"><button class="btn btn-primary" id="folder-save" data-i18n="common.save">Save</button>
 <button class="btn" id="folder-close" data-i18n="common.close">Close</button></div>
 <p id="folder-status" class="media-error" role="alert"></p></dialog>
<dialog id="merge-dialog" class="media-dialog"><h2 data-i18n="media.merge">Merge channels</h2>
 <p class="media-hint" data-i18n="media.merge_hint">The open channel remains the target. Review the other channel before merging.</p>
 <div id="merge-target" class="media-list-item"></div>
 <div class="media-toolbar"><input id="merge-query" type="search" placeholder="Search" data-i18n-ph="common.search" aria-label="Search" data-i18n-aria="common.search">
 <button class="btn" id="merge-search" data-i18n="common.search">Search</button></div>
 <div id="merge-list"></div><div class="media-actions"><button class="btn" id="merge-more" data-i18n="media.next">Next</button>
 <button class="btn" id="merge-close" data-i18n="common.close">Close</button></div>
 <p id="merge-status" class="media-error" role="alert"></p></dialog>
<script>__BROWSER_JS__</script>
<script>__MEDIA_JS__</script>
"""


def build_media_ui(active="channels"):
    from e2proxy.webui.page_media_rules import RULES_HTML, RULES_JS

    body = (BODY.replace("__NAV__", iptv_nav(active))
            .replace("__RULES__", RULES_HTML)
            .replace("__BROWSER_JS__", BOUQUET_JS)
            .replace("__MEDIA_JS__", MEDIA_JS + RULES_JS))
    return html_page("Media Management", body, CSS + IPTV_WORKSPACE_CSS)


def build_media_rules_ui():
    return build_media_ui("rules")
