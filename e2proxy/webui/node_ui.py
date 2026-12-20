"""Settings → Node tab: identity, role, peers and sites of this e2proxy instance."""
import json

_I18N = {
    "en": {
        "node.tab": "Node", "node.title": "Node & role",
        "node.desc": "Multi-node groundwork: this instance can serve SAT (local receivers), IPTV (provider accounts) "
                     "or both. Settings are local to this device and are not replicated.",
        "node.id": "Node ID", "node.site": "Site", "node.role": "Role",
        "node.role_both": "SAT + IPTV", "node.role_sat": "SAT only", "node.role_iptv": "IPTV only",
        "node.role_hint": "A role change takes effect after restarting e2proxy. Without SAT no receiver is tuned; "
                          "without IPTV no provider stream, VOD job or provider EPG runs.",
        "node.peers": "Peers (one per line: id site url)", "node.sites": "Sites (one per line: site network …)",
        "node.token": "Peer token (32–256 characters, identical on all nodes)",
        "node.token_set": "A peer token is set.", "node.token_unset": "No peer token set.",
        "node.token_env": "Token is provided by E2PROXY_NODE_TOKEN.",
        "node.clear_token": "Remove token", "node.save": "Save", "node.check": "Check peers",
        "node.restart": "Saved – restart e2proxy to apply the new role.",
        "node.client_site": "Your site", "node.none": "No peers configured.",
        "node.status": "Status", "node.latency": "Latency",
    },
    "de": {
        "node.tab": "Knoten", "node.title": "Knoten & Rolle",
        "node.desc": "Grundlage für mehrere Instanzen: diese Instanz kann SAT (lokale Receiver), IPTV (Anbieter-Konten) "
                     "oder beides bedienen. Die Einstellungen gelten nur für dieses Gerät und werden nicht synchronisiert.",
        "node.id": "Knoten-ID", "node.site": "Standort", "node.role": "Rolle",
        "node.role_both": "SAT + IPTV", "node.role_sat": "Nur SAT", "node.role_iptv": "Nur IPTV",
        "node.role_hint": "Ein Rollenwechsel wirkt nach einem Neustart von e2proxy. Ohne SAT wird kein Receiver "
                          "umgeschaltet; ohne IPTV laufen keine Anbieter-Streams, VOD-Jobs oder Anbieter-EPG.",
        "node.peers": "Partner (eine Zeile je: id standort url)", "node.sites": "Standorte (eine Zeile je: standort netz …)",
        "node.token": "Partner-Token (32–256 Zeichen, auf allen Knoten gleich)",
        "node.token_set": "Ein Partner-Token ist gesetzt.", "node.token_unset": "Kein Partner-Token gesetzt.",
        "node.token_env": "Token kommt aus E2PROXY_NODE_TOKEN.",
        "node.clear_token": "Token entfernen", "node.save": "Speichern", "node.check": "Partner prüfen",
        "node.restart": "Gespeichert – e2proxy neu starten, damit die neue Rolle gilt.",
        "node.client_site": "Dein Standort", "node.none": "Keine Partner eingetragen.",
        "node.status": "Status", "node.latency": "Latenz",
    },
}

I18N_PATCH = ("<script>(function(){if(typeof I18N==='undefined')return;var p="
              + json.dumps(_I18N, ensure_ascii=False)
              + ";Object.assign(I18N.en,p.en);Object.assign(I18N.de,p.de);})();</script>")

SETTINGS_TAB_BUTTON = ('<button class="tab-btn" onclick="switchTab(\'node\', this)">🛰️ '
                       '<span data-i18n="node.tab">Node</span></button>')

SETTINGS_PANEL = I18N_PATCH + r"""
  <div class="tab-panel" id="tab-node">
    <div class="card">
      <div class="card-title">🛰️ <span data-i18n="node.title">Node &amp; role</span></div>
      <p class="card-desc" data-i18n="node.desc">Multi-node groundwork.</p>
      <div class="field"><label class="label" for="node-id" data-i18n="node.id">Node ID</label>
        <input class="input" id="node-id" maxlength="32" style="max-width:240px"></div>
      <div class="field"><label class="label" for="node-site" data-i18n="node.site">Site</label>
        <input class="input" id="node-site" maxlength="32" style="max-width:240px"></div>
      <div class="field"><label class="label" for="node-role" data-i18n="node.role">Role</label>
        <select class="input" id="node-role" style="max-width:240px">
          <option value="both" data-i18n="node.role_both">SAT + IPTV</option>
          <option value="sat" data-i18n="node.role_sat">SAT only</option>
          <option value="iptv" data-i18n="node.role_iptv">IPTV only</option>
        </select></div>
      <p class="card-desc" data-i18n="node.role_hint">A role change takes effect after a restart.</p>
      <div class="field"><label class="label" for="node-peers" data-i18n="node.peers">Peers</label>
        <textarea class="input" id="node-peers" rows="3" spellcheck="false" style="font-family:monospace;font-size:11px"></textarea></div>
      <div class="field"><label class="label" for="node-sites" data-i18n="node.sites">Sites</label>
        <textarea class="input" id="node-sites" rows="3" spellcheck="false" style="font-family:monospace;font-size:11px"></textarea></div>
      <div class="field"><label class="label" for="node-token" data-i18n="node.token">Peer token</label>
        <input class="input" id="node-token" type="password" maxlength="256" autocomplete="new-password" style="max-width:320px">
        <div id="node-token-state" class="card-desc" role="status"></div></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn btn-primary" onclick="nodeSave()" data-i18n="node.save">Save</button>
        <button class="btn btn-danger" id="node-clear" onclick="nodeClearToken()" data-i18n="node.clear_token">Remove token</button>
        <button class="btn" onclick="nodeCheck()" data-i18n="node.check">Check peers</button>
      </div>
      <p class="card-desc" style="margin-top:10px"><span data-i18n="node.client_site">Your site</span>: <code id="node-client-site">–</code></p>
      <div style="overflow-x:auto"><table class="table" id="node-peer-table"><tbody></tbody></table></div>
    </div>
  </div>
"""

SETTINGS_JS = r"""<script>
function nodeTr(k,f){return (typeof t==='function'&&t(k)!==k)?t(k):f;}
function nodeEsc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}
function nodeRender(s){
  document.getElementById('node-id').value=s.id;
  document.getElementById('node-site').value=s.site;
  document.getElementById('node-role').value=s.role;
  document.getElementById('node-peers').value=s.peers.map(function(p){return p.id+' '+(p.site||'-')+' '+p.url;}).join('\n');
  document.getElementById('node-sites').value=Object.keys(s.sites).map(function(k){return k+' '+s.sites[k].join(' ');}).join('\n');
  document.getElementById('node-token-state').textContent=s.token_from_env?nodeTr('node.token_env','Token from environment'):
    (s.has_token?nodeTr('node.token_set','Token set'):nodeTr('node.token_unset','No token'));
  document.getElementById('node-clear').style.display=(s.has_token&&!s.token_from_env)?'':'none';
  document.getElementById('node-client-site').textContent=s.client_site||'–';
}
function nodeLoad(){
  return fetch('/api/node/settings').then(function(r){return r.json();}).then(function(d){if(d.ok)nodeRender(d.settings);else showToast(d.error||'Fehler','error');})
    .catch(function(){showToast('Fehler','error');});
}
function nodeParse(){
  var peers=[],sites={};
  document.getElementById('node-peers').value.split('\n').forEach(function(line){
    var f=line.trim().split(/\s+/);if(!f[0])return;
    if(f.length<3)f=[f[0],'',f[1]||''];
    peers.push({id:f[0],site:f[1]==='-'?'':f[1],url:f[2]});
  });
  document.getElementById('node-sites').value.split('\n').forEach(function(line){
    var f=line.trim().split(/\s+/);if(f[0])sites[f[0]]=f.slice(1);
  });
  return {id:document.getElementById('node-id').value.trim(),site:document.getElementById('node-site').value.trim(),
    role:document.getElementById('node-role').value,peers:peers,sites:sites};
}
function nodePost(body){
  return apiPost('/api/node/settings',body).then(function(d){
    if(!d.ok){showToast('Fehler: '+(d.error||'?'),'error');return;}
    document.getElementById('node-token').value='';
    nodeRender(d.settings);
    showToast(d.restart_required?nodeTr('node.restart','Saved – restart required'):'✓','success');
  }).catch(function(){showToast('Fehler','error');});
}
function nodeSave(){
  var body=nodeParse(), tok=document.getElementById('node-token').value;
  if(tok)body.token=tok;
  nodePost(body);
}
function nodeClearToken(){var body=nodeParse();body.clear_token=true;nodePost(body);}
function nodeCheck(){
  var tb=document.getElementById('node-peer-table');
  tb.innerHTML='<tbody><tr><td style="color:var(--muted)">…</td></tr></tbody>';
  fetch('/api/node/peers').then(function(r){return r.json();}).then(function(d){
    if(!d.ok){showToast(d.error||'Fehler','error');return;}
    if(!d.peers.length){tb.innerHTML='<tbody><tr><td style="color:var(--muted)">'+nodeTr('node.none','No peers configured.')+'</td></tr></tbody>';return;}
    tb.innerHTML='<thead><tr><th>ID</th><th>'+nodeTr('node.site','Site')+'</th><th>'+nodeTr('node.role','Role')+'</th><th>'
      +nodeTr('node.status','Status')+'</th><th>'+nodeTr('node.latency','Latency')+'</th></tr></thead><tbody>'
      +d.peers.map(function(p){
        return '<tr><td>'+nodeEsc(p.id)+'</td><td>'+nodeEsc(p.remote_site||p.site)+'</td><td>'+nodeEsc(p.role||'–')+'</td>'
          +'<td>'+(p.status==='ok'?'✅':'⚠️')+' '+nodeEsc(p.status)+(p.version?' · v'+nodeEsc(p.version):'')+'</td>'
          +'<td>'+(p.latency_ms!=null?nodeEsc(p.latency_ms)+' ms':'–')+'</td></tr>';
      }).join('')+'</tbody>';
  }).catch(function(){showToast('Fehler','error');});
}
</script>"""
