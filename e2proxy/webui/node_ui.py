"""Settings → Node tab: identity, role, peers and sites of this e2proxy instance."""
import json

_I18N = {
    "en": {
        "node.tab": "Node", "node.title": "Node & role",
        "node.desc": "Multi-node groundwork: this instance can serve SAT (local receivers), IPTV (provider accounts) "
                     "or both. These node settings are local to this device and are never synchronised.",
        "node.id": "Node ID", "node.site": "Site", "node.role": "Role",
        "node.role_both": "SAT + IPTV", "node.role_sat": "SAT only", "node.role_iptv": "IPTV only",
        "node.role_hint": "A role change takes effect after restarting e2proxy. Without SAT no receiver is tuned; "
                          "without IPTV no provider stream, VOD job or provider EPG runs.",
        "node.iptv_relay": "IPTV via IPTV node",
        "node.iptv_relay_auto": "Automatic – use a peer with role IPTV only", "node.iptv_relay_off": "Off – use local providers",
        "node.iptv_fallback": "If the IPTV node is unreachable",
        "node.iptv_fallback_local": "Use local provider access", "node.iptv_fallback_none": "No IPTV (skip to SAT)",
        "node.iptv_relay_hint": "With a peer of role 'IPTV only' and a peer token, this node fetches IPTV live streams from it, so only that node talks to the providers. A refusal (e.g. connection limit) moves on to the next source.",
        "node.routes": "IPTV traffic", "node.route_direct": "Direct – from this site",
        "node.route_via": "via", "node.route_missing": "missing",
        "node.routes_hint": "Live TV and films of a provider leave through the selected site, so the provider sees that site's address. The site needs the same provider, an IPTV role and e2proxy 10.4 or newer, and it carries the stream on its upload. If it is unreachable the stream fails instead of going direct. Catalogue and EPG downloads stay direct. Applies to streams served by this node.",
        "node.sites": "Sites", "node.sites_hint": "Clients from a site's networks count as being there. A site with its own e2proxy (peer) also gets its ID and address.",
        "node.add_peer": "+ Add e2proxy", "node.add_site": "+ Add site", "node.remove": "Remove site",
        "node.remove_peer": "Remove e2proxy", "node.peer_id": "Peer: node ID", "node.url": "Peer: address",
        "node.this": "this node", "node.no_site": "without site", "node.networks": "Networks (one per line)", "node.net": "network", "node.nets": "networks",
        "node.new": "new", "node.no_sites": "No sites configured.",
        "node.token": "Peer token (32–256 characters, identical on all nodes)",
        "node.token_set": "A peer token is set.", "node.token_unset": "No peer token set.",
        "node.token_env": "Token is provided by E2PROXY_NODE_TOKEN.",
        "node.clear_token": "Remove token", "node.save": "Save", "node.check": "Check peers",
        "node.restart": "Saved – restart e2proxy to apply the new role.",
        "node.client_site": "Your site",
        "node.status": "Status", "node.latency": "Latency",
        "sync.title": "Config sync",
        "sync.desc": "Optional: keep favorites, bouquets, profiles, custom logos and – only towards IPTV nodes – "
                     "IPTV providers and Xtream gateway settings identical on all peers. Every node may edit at any "
                     "time; the newest change of an item wins and the overwritten value is listed below. Receivers, "
                     "recorder, keys and these node settings stay local. Needs a peer token and at least one peer.",
        "sync.enable": "Synchronise configuration with peers",
        "sync.mode": "On first enable", "sync.mode_join": "Join – adopt the data of the existing peers",
        "sync.mode_seed": "Seed – this node's data wins",
        "sync.local_profiles": "Local profiles (one name per line; neither sent nor overwritten)",
        "sync.state": "Sync status", "sync.off": "Config sync is off.",
        "sync.inactive": "Enabled, but a peer token and at least one peer are required.",
        "sync.last_tick": "Last round", "sync.items": "Items", "sync.conflicts": "Conflicts",
        "sync.no_conflicts": "No conflicts.", "sync.clear": "Clear conflict log",
        "sync.winner": "Winner", "sync.loser": "Overwritten", "sync.value": "Overwritten value",
        "sync.item": "Item", "sync.time": "Time",
        "cat.title": "IPTV catalogue",
        "cat.desc": "One node loads the provider catalogues, the others search it live. Selected channels, movies and "
                    "series stay stored on every node and keep playing without this connection.",
        "cat.mode": "Catalogue is held by", "cat.auto": "Automatic", "cat.now": "currently",
        "cat.this": "this node", "cat.own": "This node (own catalogue)",
        "cat.auto_hint": "Automatic uses the only pure IPTV node. With none or several, every node keeps its own "
                         "catalogue.",
        "cat.holder": "holds the catalogue", "cat.empty": "not imported yet",
        "cat.unknown": "not present on this node", "cat.channels": "channels", "cat.movies": "movies",
        "cat.series": "series", "cat.surplus": "entries of the old own catalogue are still on this node.",
        "cat.prune": "Delete old catalogue", "cat.pruned": "Old catalogue deleted",
        "cat.prune_confirm": "Delete this node's own catalogue? Selected channels, movies and series stay. "
                             "Going back requires a new import.",
        "cat.failed": "The catalogue status could not be loaded.",
    },
    "de": {
        "node.tab": "Knoten", "node.title": "Knoten & Rolle",
        "node.desc": "Grundlage für mehrere Instanzen: diese Instanz kann SAT (lokale Receiver), IPTV (Anbieter-Konten) "
                     "oder beides bedienen. Diese Knoten-Einstellungen gelten nur für dieses Gerät und werden nie synchronisiert.",
        "node.id": "Knoten-ID", "node.site": "Standort", "node.role": "Rolle",
        "node.role_both": "SAT + IPTV", "node.role_sat": "Nur SAT", "node.role_iptv": "Nur IPTV",
        "node.role_hint": "Ein Rollenwechsel wirkt nach einem Neustart von e2proxy. Ohne SAT wird kein Receiver "
                          "umgeschaltet; ohne IPTV laufen keine Anbieter-Streams, VOD-Jobs oder Anbieter-EPG.",
        "node.iptv_relay": "IPTV über IPTV-Knoten",
        "node.iptv_relay_auto": "Automatisch – Partner mit Rolle „Nur IPTV“ nutzen", "node.iptv_relay_off": "Aus – lokale Anbieter nutzen",
        "node.iptv_fallback": "Wenn der IPTV-Knoten nicht erreichbar ist",
        "node.iptv_fallback_local": "Lokalen Anbieter-Zugang nutzen", "node.iptv_fallback_none": "Kein IPTV (weiter zu SAT)",
        "node.iptv_relay_hint": "Mit einem Partner der Rolle „Nur IPTV“ und Partner-Token holt dieser Knoten IPTV-Livestreams von dort, sodass nur dieser Knoten mit den Anbietern spricht. Eine Ablehnung (z. B. Verbindungsgrenze) geht zur nächsten Quelle weiter.",
        "node.routes": "IPTV-Traffic", "node.route_direct": "Direkt – von diesem Standort",
        "node.route_via": "über", "node.route_missing": "fehlt",
        "node.routes_hint": "Live-TV und Filme eines Anbieters laufen über den gewählten Standort; der Anbieter sieht dessen Adresse. Der Standort braucht denselben Anbieter, eine IPTV-Rolle und e2proxy ab 10.4, und der Stream belastet seinen Upload. Ist er nicht erreichbar, schlägt der Stream fehl, statt direkt zu laufen. Katalog und EPG werden weiter direkt geladen. Gilt für Streams, die dieser Knoten ausliefert.",
        "node.sites": "Standorte", "node.sites_hint": "Clients aus den Netzen eines Standorts gelten als dort. Hat ein Standort einen eigenen e2proxy (Partner), stehen hier auch dessen ID und Adresse.",
        "node.add_peer": "+ e2proxy hinzufügen", "node.add_site": "+ Standort hinzufügen", "node.remove": "Standort entfernen",
        "node.remove_peer": "e2proxy entfernen", "node.peer_id": "Partner: Knoten-ID", "node.url": "Partner: Adresse",
        "node.this": "dieser Knoten", "node.no_site": "ohne Standort", "node.networks": "Netze (eines je Zeile)", "node.net": "Netz", "node.nets": "Netze",
        "node.new": "neu", "node.no_sites": "Keine Standorte eingetragen.",
        "node.token": "Partner-Token (32–256 Zeichen, auf allen Knoten gleich)",
        "node.token_set": "Ein Partner-Token ist gesetzt.", "node.token_unset": "Kein Partner-Token gesetzt.",
        "node.token_env": "Token kommt aus E2PROXY_NODE_TOKEN.",
        "node.clear_token": "Token entfernen", "node.save": "Speichern", "node.check": "Partner prüfen",
        "node.restart": "Gespeichert – e2proxy neu starten, damit die neue Rolle gilt.",
        "node.client_site": "Dein Standort",
        "node.status": "Status", "node.latency": "Latenz",
        "sync.title": "Konfigurations-Sync",
        "sync.desc": "Optional: Favoriten, Bouquets, Profile, eigene Logos und – nur zu IPTV-Knoten – IPTV-Anbieter "
                     "und Xtream-Gateway-Einstellungen auf allen Partnern gleich halten. Jeder Knoten darf jederzeit "
                     "ändern; die neueste Änderung eines Eintrags gewinnt, der überschriebene Wert steht unten. "
                     "Receiver, Recorder, Schlüssel und diese Knoten-Einstellungen bleiben lokal. Benötigt ein "
                     "Partner-Token und mindestens einen Partner.",
        "sync.enable": "Konfiguration mit Partnern synchronisieren",
        "sync.mode": "Beim ersten Einschalten", "sync.mode_join": "Beitreten – Daten der bestehenden Partner übernehmen",
        "sync.mode_seed": "Vorgeben – Daten dieses Knotens gewinnen",
        "sync.local_profiles": "Lokale Profile (ein Name je Zeile; weder gesendet noch überschrieben)",
        "sync.state": "Sync-Status", "sync.off": "Konfigurations-Sync ist aus.",
        "sync.inactive": "Eingeschaltet, aber Partner-Token und mindestens ein Partner fehlen.",
        "sync.last_tick": "Letzte Runde", "sync.items": "Einträge", "sync.conflicts": "Konflikte",
        "sync.no_conflicts": "Keine Konflikte.", "sync.clear": "Konfliktliste leeren",
        "sync.winner": "Gewinner", "sync.loser": "Überschrieben", "sync.value": "Überschriebener Wert",
        "sync.item": "Eintrag", "sync.time": "Zeit",
        "cat.title": "IPTV-Katalog",
        "cat.desc": "Ein Node lädt die Kataloge der Provider, die anderen suchen live darin. Ausgewählte Sender, Filme "
                    "und Serien bleiben auf jedem Node gespeichert und laufen auch ohne diese Verbindung.",
        "cat.mode": "Katalog wird geführt von", "cat.auto": "Automatisch", "cat.now": "derzeit",
        "cat.this": "diesem Node", "cat.own": "Diesem Node (eigener Katalog)",
        "cat.auto_hint": "Automatisch nutzt den einzigen reinen IPTV-Node. Gibt es keinen oder mehrere, "
                         "führt jeder Node seinen eigenen Katalog.",
        "cat.holder": "führt den Katalog", "cat.empty": "noch nicht importiert",
        "cat.unknown": "auf diesem Node nicht vorhanden", "cat.channels": "Sender", "cat.movies": "Filme",
        "cat.series": "Serien", "cat.surplus": "Einträge des alten eigenen Katalogs liegen noch auf diesem Node.",
        "cat.prune": "Alten Katalog löschen", "cat.pruned": "Alter Katalog gelöscht",
        "cat.prune_confirm": "Den eigenen Katalog auf diesem Node löschen? Ausgewählte Sender, Filme und Serien "
                             "bleiben erhalten. Zurück geht es nur mit einem neuen Import.",
        "cat.failed": "Katalogstatus konnte nicht geladen werden.",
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
        <input class="input" id="node-site" oninput="nodeSites.forEach(function(s,i){nodeUpdateSummary(i);})" maxlength="32" style="max-width:240px"></div>
      <div class="field"><label class="label" for="node-role" data-i18n="node.role">Role</label>
        <select class="input" id="node-role" style="max-width:240px">
          <option value="both" data-i18n="node.role_both">SAT + IPTV</option>
          <option value="sat" data-i18n="node.role_sat">SAT only</option>
          <option value="iptv" data-i18n="node.role_iptv">IPTV only</option>
        </select></div>
      <p class="card-desc" data-i18n="node.role_hint">A role change takes effect after a restart.</p>
      <div class="field"><label class="label" for="node-iptv-relay" data-i18n="node.iptv_relay">IPTV via IPTV node</label>
        <select class="input" id="node-iptv-relay" style="max-width:420px">
          <option value="auto" data-i18n="node.iptv_relay_auto">Automatic</option>
          <option value="off" data-i18n="node.iptv_relay_off">Off</option>
        </select></div>
      <div class="field"><label class="label" for="node-iptv-fallback" data-i18n="node.iptv_fallback">If the IPTV node is unreachable</label>
        <select class="input" id="node-iptv-fallback" style="max-width:420px">
          <option value="local" data-i18n="node.iptv_fallback_local">Use local provider access</option>
          <option value="none" data-i18n="node.iptv_fallback_none">No IPTV</option>
        </select></div>
      <p class="card-desc" data-i18n="node.iptv_relay_hint">Relay IPTV through the IPTV node.</p>
      <div id="node-iptv-routes"></div>
      <div class="field"><div class="label" data-i18n="node.sites">Sites</div>
        <p class="card-desc" data-i18n="node.sites_hint">Clients from these networks count as being at the site.</p>
        <div id="node-site-list"></div>
        <button class="btn" style="margin-top:8px" onclick="nodeAddSite()" data-i18n="node.add_site">+ Add site</button></div>
      <div class="field"><label class="label" for="node-token" data-i18n="node.token">Peer token</label>
        <input class="input" id="node-token" type="password" maxlength="256" autocomplete="new-password" style="max-width:320px">
        <div id="node-token-state" class="card-desc" role="status"></div></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn btn-primary" onclick="nodeSave()" data-i18n="node.save">Save</button>
        <button class="btn btn-danger" id="node-clear" onclick="nodeClearToken()" data-i18n="node.clear_token">Remove token</button>
        <button class="btn" onclick="nodeCheck()" data-i18n="node.check">Check peers</button>
      </div>
      <p class="card-desc" style="margin-top:10px"><span data-i18n="node.client_site">Your site</span>: <code id="node-client-site">–</code></p>
    </div>
    <div class="card" id="cat-card" style="display:none">
      <div class="card-title">🗂️ <span data-i18n="cat.title">IPTV catalogue</span></div>
      <p class="card-desc" data-i18n="cat.desc">One node loads the provider catalogues.</p>
      <div class="field"><label class="label" for="cat-mode" data-i18n="cat.mode">Catalogue is held by</label>
        <select class="input" id="cat-mode" style="max-width:420px"></select></div>
      <p class="card-desc" data-i18n="cat.auto_hint">Automatic uses the only pure IPTV node.</p>
      <div id="cat-status" class="card-desc" role="status"></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
        <button class="btn btn-primary" onclick="nodeSave()" data-i18n="node.save">Save</button>
        <button class="btn btn-danger" id="cat-prune" style="display:none" onclick="catPrune()" data-i18n="cat.prune">Delete old catalogue</button>
      </div>
    </div>
    <div class="card">
      <div class="card-title">🔄 <span data-i18n="sync.title">Config sync</span></div>
      <p class="card-desc" data-i18n="sync.desc">Optional configuration sync between peers.</p>
      <label style="display:flex;gap:8px;align-items:center"><input type="checkbox" id="sync-enabled">
        <span data-i18n="sync.enable">Synchronise configuration with peers</span></label>
      <div class="field" id="sync-mode-row"><label class="label" for="sync-mode" data-i18n="sync.mode">On first enable</label>
        <select class="input" id="sync-mode" style="max-width:420px">
          <option value="join" data-i18n="sync.mode_join">Join</option>
          <option value="seed" data-i18n="sync.mode_seed">Seed</option>
        </select></div>
      <div class="field"><label class="label" for="sync-local-profiles" data-i18n="sync.local_profiles">Local profiles</label>
        <textarea class="input" id="sync-local-profiles" rows="2" spellcheck="false" style="font-family:monospace;font-size:11px;min-height:56px"></textarea></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn btn-primary" onclick="nodeSave()" data-i18n="node.save">Save</button>
      </div>
      <div id="sync-status" class="card-desc" role="status" style="margin-top:10px"></div>
      <div id="sync-details" style="display:none">
        <div style="overflow-x:auto"><table class="table" id="sync-peer-table"><tbody></tbody></table></div>
        <div class="card-title" style="margin-top:12px;font-size:13px" data-i18n="sync.conflicts">Conflicts</div>
        <div style="overflow-x:auto"><table class="table" id="sync-conflict-table"><tbody></tbody></table></div>
        <button class="btn btn-danger" style="margin-top:8px" onclick="syncClearConflicts()" data-i18n="sync.clear">Clear conflict log</button>
      </div>
    </div>
  </div>
"""

SETTINGS_JS = r"""<script>
function nodeTr(k,f){return (typeof t==='function'&&t(k)!==k)?t(k):f;}
function nodeEsc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}
// A derived site row exists only because a peer names it; it is not saved as a site of its own.
// nodePeers keeps the configured order (it decides which peer is asked first); p.at is the peer's site row.
var nodePeers=[],nodeSites=[],nodeOpen=-1,nodePeerStatus={},nodeProviders=[],nodeRoutes={};
function nodeSiteSummary(i){
  var s=nodeSites[i],n=s.nets.length,own=s.name&&s.name===document.getElementById('node-site').value.trim().toLowerCase(),icon='',extra=own?[nodeTr('node.this','this node')]:[];
  nodePeers.forEach(function(p){
    if(p.at!==s)return;
    var st=nodePeerStatus[p.id],info=[p.id,p.url].filter(Boolean).join(' ');
    if(st){
      icon=st.status==='ok'&&icon!=='⚠️ '?'✅ ':'⚠️ ';
      info+=' ('+[st.status,st.role,st.version&&'v'+st.version,st.latency_ms!=null&&st.latency_ms+' ms'].filter(Boolean).join(', ')+')';
    }
    if(info)extra.push(info);
  });
  if(n)extra.push(n+' '+(n===1?nodeTr('node.net','network'):nodeTr('node.nets','networks')));
  return icon+nodeEsc(s.name||'('+(s.fresh?nodeTr('node.new','new'):nodeTr('node.no_site','without site'))+')')
    +(extra.length?' <span class="card-desc" style="font-weight:400">· '+nodeEsc(extra.join(' · '))+'</span>':'');
}
function nodeField(id,label,val,extra,set){
  return '<div class="field"><label class="label" for="'+id+'">'+nodeEsc(label)+'</label>'
    +'<input class="input" id="'+id+'" value="'+nodeEsc(val)+'" spellcheck="false" autocapitalize="off" '+extra+' oninput="'+set+'"></div>';
}
function nodePeerFields(p,j){
  return nodeField('node-peer-id-'+j,nodeTr('node.peer_id','Peer: node ID'),p.id,'maxlength="32"','nodeSetPeer('+j+',\'id\',this.value)')
    +nodeField('node-peer-url-'+j,nodeTr('node.url','Peer: address'),p.url,'type="url" inputmode="url" placeholder="http://10.0.0.2:8888"','nodeSetPeer('+j+',\'url\',this.value)')
    +'<button class="btn" style="margin-bottom:12px" onclick="nodeRemovePeer('+j+')">'+nodeEsc(nodeTr('node.remove_peer','Remove e2proxy'))+'</button>';
}
function nodeRenderRoutes(){
  var ids=nodePeers.map(function(p){return p.id;}).filter(Boolean),used=nodeProviders.some(function(p){return nodeRoutes[p.id];});
  document.getElementById('node-iptv-routes').innerHTML=!nodeProviders.length||!(ids.length||used)?'':nodeProviders.map(function(p,i){
    var cur=nodeRoutes[p.id]||'',via=nodeTr('node.route_via','via')+' ',id='node-iptv-route-'+i;
    function opt(v,label){return '<option value="'+nodeEsc(v)+'"'+(v===cur?' selected':'')+'>'+nodeEsc(label)+'</option>';}
    return '<div class="field"><label class="label" for="'+id+'">'+nodeEsc(nodeTr('node.routes','IPTV traffic')+' · '+p.name)+'</label>'
      +'<select class="input" id="'+id+'" style="max-width:420px" onchange="nodeSetRoute('+i+',this.value)">'
      +opt('',nodeTr('node.route_direct','Direct'))+ids.map(function(x){return opt(x,via+x);}).join('')
      +(cur&&ids.indexOf(cur)<0?opt(cur,via+cur+' ('+nodeTr('node.route_missing','missing')+')'):'')+'</select></div>';
  }).join('')+'<p class="card-desc">'+nodeEsc(nodeTr('node.routes_hint','The provider sees the address of the selected site.'))+'</p>';
}
function nodeSetRoute(i,val){nodeRoutes[nodeProviders[i].id]=val;}
function nodeRenderSites(){
  nodeRenderRoutes();
  document.getElementById('node-site-list').innerHTML=nodeSites.map(function(s,i){
    var id='node-site-nets-'+i;
    return '<details class="provider-row"'+(nodeOpen===i?' open':'')+' ontoggle="nodeToggle('+i+',this.open)"><summary id="node-site-sum-'+i+'">'+nodeSiteSummary(i)+'</summary>'
      +nodeField('node-site-name-'+i,nodeTr('node.site','Site'),s.name,'maxlength="32"','nodeSetSite('+i+',\'name\',this.value)')
      +nodePeers.map(function(p,j){return p.at===s?nodePeerFields(p,j):'';}).join('')
      +'<div class="field"><label class="label" for="'+id+'">'+nodeEsc(nodeTr('node.networks','Networks'))+'</label>'
      +'<textarea class="input" id="'+id+'" rows="3" spellcheck="false" placeholder="192.168.1.0/24" style="font-family:monospace;font-size:12px;min-height:72px"'
      +' oninput="nodeSetSite('+i+',\'nets\',this.value)">'+nodeEsc(s.nets.join('\n'))+'</textarea></div>'
      +'<div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn" onclick="nodeAddPeer('+i+')">'+nodeEsc(nodeTr('node.add_peer','+ Add e2proxy'))+'</button>'
      +'<button class="btn btn-danger" onclick="nodeRemoveSite('+i+')">'+nodeEsc(nodeTr('node.remove','Remove site'))+'</button></div></details>';
  }).join('')||'<p class="card-desc">'+nodeEsc(nodeTr('node.no_sites','No sites configured.'))+'</p>';
}
function nodeUpdateSummary(i){
  var sum=document.getElementById('node-site-sum-'+i);
  if(sum)sum.innerHTML=nodeSiteSummary(i);
}
function nodeSetSite(i,key,val){
  nodeSites[i][key]=key==='nets'?val.split(/[\s,]+/).filter(Boolean):val.trim().toLowerCase();
  if(key==='name')nodeSites[i].derived=false;
  nodeUpdateSummary(i);
}
function nodeSetPeer(j,key,val){
  nodePeers[j][key]=key==='id'?val.trim().toLowerCase():val.trim();
  nodeUpdateSummary(nodeSites.indexOf(nodePeers[j].at));
  if(key==='id')nodeRenderRoutes();
}
function nodeToggle(i,open){
  if(open){nodeOpen=i;document.querySelectorAll('#node-site-list > details').forEach(function(d,j){if(j!==i)d.open=false;});}
  else if(nodeOpen===i)nodeOpen=-1;
}
function nodeFocus(id){nodeRenderSites();var f=document.getElementById(id);if(f&&f.focus)f.focus();}
function nodeAddSite(){
  nodeOpen=nodeSites.push({name:'',nets:[],fresh:true})-1;
  nodeFocus('node-site-name-'+nodeOpen);
}
function nodeAddPeer(i){nodeFocus('node-peer-id-'+(nodePeers.push({id:'',url:'',at:nodeSites[i]})-1));}
function nodeRemoveSite(i){
  var s=nodeSites.splice(i,1)[0];
  nodePeers=nodePeers.filter(function(p){return p.at!==s;});nodeOpen=-1;nodeRenderSites();
}
function nodeRemovePeer(j){nodePeers.splice(j,1);nodeRenderSites();}
function nodeRender(s){
  document.getElementById('node-id').value=s.id;
  document.getElementById('node-site').value=s.site;
  document.getElementById('node-role').value=s.role;
  document.getElementById('node-iptv-relay').value=s.iptv_relay||'auto';
  document.getElementById('node-iptv-fallback').value=s.iptv_relay_fallback||'local';
  nodeSites=Object.keys(s.sites).map(function(k){return {name:k,nets:s.sites[k].slice()};});
  nodePeers=s.peers.map(function(p){
    var at=nodeSites.find(function(x){return x.name===(p.site||'');});
    if(!at)nodeSites.push(at={name:p.site||'',nets:[],derived:true});
    return {id:p.id,url:p.url,at:at};
  });
  nodeProviders=s.iptv_providers||[];nodeRoutes=Object.assign({},s.iptv_routes);
  nodeOpen=-1;
  nodeRenderSites();
  document.getElementById('node-token-state').textContent=s.token_from_env?nodeTr('node.token_env','Token from environment'):
    (s.has_token?nodeTr('node.token_set','Token set'):nodeTr('node.token_unset','No token'));
  document.getElementById('node-clear').style.display=(s.has_token&&!s.token_from_env)?'':'none';
  document.getElementById('node-client-site').textContent=s.client_site||'–';
  document.getElementById('sync-enabled').checked=!!s.sync;
  document.getElementById('sync-mode').value=s.sync_mode||'join';
  document.getElementById('sync-local-profiles').value=(s.local_profiles||[]).join('\n');
  syncLoad();
  catLoad(s);
}
function catOptions(mode,ids,auto){
  if(mode.indexOf('peer:')===0&&ids.indexOf(mode.slice(5))<0)ids=ids.concat(mode.slice(5));
  document.getElementById('cat-mode').innerHTML=[['auto',nodeTr('cat.auto','Automatic')+(auto?' ('+nodeTr('cat.now','currently')+': '+auto+')':'')],
    ['own',nodeTr('cat.own','This node')]].concat(ids.map(function(x){return ['peer:'+x,x];})).map(function(o){
      return '<option value="'+nodeEsc(o[0])+'"'+(o[0]===mode?' selected':'')+'>'+nodeEsc(o[1])+'</option>';}).join('');
}
function catLoad(s){
  var show=s.role!=='sat'&&s.peers.length>0,mode=s.iptv_catalog||'auto';
  document.getElementById('cat-card').style.display=show?'':'none';
  document.getElementById('cat-prune').style.display='none';
  catOptions(mode,mode.indexOf('peer:')===0?[mode.slice(5)]:[],'');
  if(!show)return;
  return fetch('/api/node/catalog/state').then(function(r){return r.json();}).then(function(d){if(!d.ok)throw new Error();catRender(d);})
    .catch(function(){document.getElementById('cat-status').textContent=nodeTr('cat.failed','The catalogue status could not be loaded.');});
}
function catRender(d){
  var own=d.owner===d.self,html='';
  document.getElementById('cat-card').style.display=d.candidates.length||d.mode!=='auto'?'':'none';
  catOptions(d.mode,d.candidates,d.mode==='auto'?(own?nodeTr('cat.this','this node'):d.owner):'');
  if(d.reason)html='<div>⚠️ '+nodeEsc(centralError({reason:d.reason,node:d.owner})||d.error)+'</div>';
  else html='<div><b>'+nodeEsc(d.owner)+'</b> '+nodeEsc(nodeTr('cat.holder','holds the catalogue'))+'</div>'
    +d.providers.map(function(p){
      var c=[['live','channels'],['movies','movies'],['series','series']].filter(function(k){return p.counts[k[0]];}).map(function(k){
        return p.counts[k[0]].toLocaleString()+' '+nodeTr('cat.'+k[1],k[1]);}).join(' · ');
      return '<div>'+nodeEsc(p.name)+': '+nodeEsc(c||nodeTr(p.known?'cat.empty':'cat.unknown','–'))+'</div>';}).join('');
  if(d.surplus)html+='<div style="margin-top:8px">'+d.surplus.toLocaleString()+' '+nodeEsc(nodeTr('cat.surplus','old entries'))+'</div>';
  document.getElementById('cat-status').innerHTML=html;
  document.getElementById('cat-prune').style.display=d.surplus&&!d.reason?'':'none';
}
function catPrune(){
  if(!confirm(nodeTr('cat.prune_confirm','Delete the old catalogue?')))return;
  apiPost('/api/node/catalog/prune',{confirm:true}).then(function(d){
    showToast(d.ok?nodeTr('cat.pruned','Deleted'):(centralError(d)||d.error||'Fehler'),d.ok?'success':'error');
    if(d.ok)nodeLoad();
  }).catch(function(){showToast('Fehler','error');});
}
function syncTime(ts){return ts?new Date(ts*1000).toLocaleString():'–';}
function syncLoad(){
  return fetch('/api/node/sync/status').then(function(r){return r.json();}).then(function(d){if(d.ok)syncRender(d);}).catch(function(){});
}
function syncRender(d){
    var st=document.getElementById('sync-status'),det=document.getElementById('sync-details');
    document.getElementById('sync-mode-row').style.display=d.initialized?'none':'';
    if(!d.configured){st.textContent=nodeTr('sync.off','Config sync is off.');det.style.display='none';return;}
    if(!d.enabled){st.textContent=nodeTr('sync.inactive','Token and peer required.');det.style.display='none';return;}
    var counts=Object.keys(d.items||{}).map(function(k){return k+' '+d.items[k];}).join(' · ');
    st.textContent=nodeTr('sync.last_tick','Last round')+': '+syncTime(d.last_tick)+(counts?' — '+nodeTr('sync.items','Items')+': '+counts:'')
      +(d.last_error?' — ⚠️ '+d.last_error:'');
    det.style.display='';
    document.getElementById('sync-peer-table').innerHTML='<thead><tr><th>ID</th><th>'+nodeTr('node.status','Status')+'</th><th>'
      +nodeTr('sync.last_tick','Last round')+'</th></tr></thead><tbody>'+d.peers.map(function(p){
        return '<tr><td>'+nodeEsc(p.id)+'</td><td>'+(p.status==='error'?'⚠️ ':'')+nodeEsc(p.status)+(p.error?' · '+nodeEsc(p.error):'')
          +'</td><td>'+syncTime(p.last_ok)+'</td></tr>';}).join('')+'</tbody>';
    var ct=document.getElementById('sync-conflict-table');
    if(!d.conflicts.length){ct.innerHTML='<tbody><tr><td style="color:var(--muted)">'+nodeTr('sync.no_conflicts','No conflicts.')+'</td></tr></tbody>';return;}
    ct.innerHTML='<thead><tr><th>'+nodeTr('sync.time','Time')+'</th><th>'+nodeTr('sync.item','Item')+'</th><th>'+nodeTr('sync.winner','Winner')
      +'</th><th>'+nodeTr('sync.loser','Overwritten')+'</th><th>'+nodeTr('sync.value','Overwritten value')+'</th></tr></thead><tbody>'
      +d.conflicts.map(function(c){
        return '<tr><td>'+syncTime(c.time)+'</td><td>'+nodeEsc(c.domain)+' / '+nodeEsc(c.item)+'</td><td>'+nodeEsc(c.winner)+'</td><td>'
          +nodeEsc(c.loser)+'</td><td><code style="font-size:10px;word-break:break-all">'+nodeEsc(c.value==null?'•••':c.value)+'</code></td></tr>';
      }).join('')+'</tbody>';
}
function syncClearConflicts(){
  apiPost('/api/node/sync/conflicts/clear',{}).then(function(){syncLoad();}).catch(function(){showToast('Fehler','error');});
}
function nodeLoad(){
  return fetch('/api/node/settings').then(function(r){return r.json();}).then(function(d){if(d.ok)nodeRender(d.settings);else showToast(d.error||'Fehler','error');})
    .catch(function(){showToast('Fehler','error');});
}
function nodeParse(){
  var peers=nodePeers.filter(function(p){return p.id||p.url;}).map(function(p){return {id:p.id,site:p.at.name,url:p.url};}),sites=Object.create(null);
  nodeSites.forEach(function(x){if(x.nets.length||(x.name&&!x.derived))sites[x.name]=(sites[x.name]||[]).concat(x.nets);});
  var body={id:document.getElementById('node-id').value.trim(),site:document.getElementById('node-site').value.trim(),
    role:document.getElementById('node-role').value,peers:peers,sites:sites,
    iptv_relay:document.getElementById('node-iptv-relay').value,
    iptv_relay_fallback:document.getElementById('node-iptv-fallback').value,
    iptv_catalog:document.getElementById('cat-mode').value||'auto',
    sync:document.getElementById('sync-enabled').checked,sync_mode:document.getElementById('sync-mode').value,
    local_profiles:document.getElementById('sync-local-profiles').value.split('\n').map(function(x){return x.trim();}).filter(Boolean)};
  if(nodeProviders.length){
    body.iptv_routes={};
    nodeProviders.forEach(function(p){if(nodeRoutes[p.id])body.iptv_routes[p.id]=nodeRoutes[p.id];});
  }
  return body;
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
  fetch('/api/node/peers').then(function(r){return r.json();}).then(function(d){
    if(!d.ok){showToast(d.error||'Fehler','error');return;}
    nodePeerStatus={};
    d.peers.forEach(function(p){nodePeerStatus[p.id]=p;});
    nodeRenderSites();
  }).catch(function(){showToast('Fehler','error');});
}
</script>"""
