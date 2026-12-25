"""Shared navigation for the IPTV workspace."""

IPTV_WORKSPACE_CSS = """
html{scrollbar-gutter:stable;}
.header-right{min-width:0;flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;}
.header-right::-webkit-scrollbar{display:none;}
.header-right .btn{line-height:16px;min-height:44px;display:inline-flex;align-items:center;}
.header-right .theme-toggle{min-width:44px;min-height:44px;}
.media-workspace-nav{max-width:1000px;margin:20px auto 0;padding:0 18px;}
.media-workspace-nav .media-workspace-title{font-family:'JetBrains Mono',monospace;font-size:20px;
  line-height:1.3;font-weight:700;margin:0 0 8px;}
.media-workspace-tabs{display:flex;flex-wrap:wrap;gap:8px;}
.media-workspace-tabs .btn{min-height:44px;display:inline-flex;align-items:center;}
@media(max-width:500px){.media-workspace-tabs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));}
  .media-workspace-tabs .btn{justify-content:center;white-space:normal;text-align:center;}}
.media-workspace-content{max-width:1000px;margin:26px auto 0;padding:0 18px 40px;}
.media-workspace-content h1{font-family:'JetBrains Mono',monospace;font-size:20px;
  line-height:1.3;font-weight:700;margin:0 0 8px;}
.media-workspace-content h2,.media-workspace-content .card-title,
.media-workspace-content>.fav-panel>summary,.media-workspace-content>.source-tools>summary{
  font-family:'Inter',sans-serif;font-size:15px;line-height:1.4;font-weight:600;
  color:var(--text);text-transform:none;letter-spacing:normal;}
.media-workspace-content h2,.media-workspace-content .card-title{margin-bottom:12px;}
.media-workspace-content .card{background:var(--surface);border:1px solid var(--border);
  border-radius:10px;padding:17px;margin:14px 0;}
.media-workspace-content>.fav-panel,.media-workspace-content>.source-tools{
  background:var(--surface);border:1px solid var(--border);border-radius:10px;margin:14px 0;}
.media-workspace-content .hint,.media-workspace-content .card-desc,
.media-workspace-content .folder-hint{font-family:'Inter',sans-serif;font-size:12px;line-height:1.55;}
.media-workspace-content .label,.media-workspace-content .card>label{
  font-family:'Inter',sans-serif;font-size:12px;}
.media-workspace-content input,.media-workspace-content select,.media-workspace-content textarea{
  font-family:'Inter',sans-serif;font-size:12px;}
"""


def iptv_nav(active):
    tabs = (
        ("channels", "media.tv", "TV", "", "/iptv?tab=channels"),
        ("vod", "hub.vod", "Movies & series", "role-iptv", "/iptv?tab=vod"),
        ("sources", "media.sources", "Sources", "", "/iptv?tab=settings"),
        ("rules", "media.rules", "Rules", "", "/iptv?tab=rules"),
    )
    links = "".join(
        f'<a class="btn {css}" href="{url}" data-media-tab="{tab}"'
        + (' aria-current="page" style="border-color:var(--accent)"' if tab == active
           or (tab == "sources" and active == "settings") else "")
        + f' data-i18n="{key}">{label}</a>'
        for tab, key, label, css, url in tabs
    )
    return (
        '<section class="media-workspace-nav">'
        '<h1 class="media-workspace-title" data-i18n="hub.title">Media Management</h1>'
        '<nav class="media-workspace-tabs" aria-label="Media Management" data-i18n-aria="hub.title">'
        + links + """</nav></section>
<script>document.addEventListener('DOMContentLoaded',function(){
 if(document.body.dataset.role==='sat'){
  const link=document.querySelector('[data-media-tab="sources"]');
  if(link)link.href='/iptv?tab=channels#sources';
 }
});</script>"""
    )
