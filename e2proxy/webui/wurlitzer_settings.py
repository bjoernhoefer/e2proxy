"""Wurlitzer administration in the existing settings page."""
import json

from e2proxy.webui import wurlitzer_users_ui

_I18N = {
    "en": {
        "wz.service": "Wurlitzer service", "wz.enabled": "Enable on IPTV-capable nodes",
        "wz.warning": "Without external access, only direct clients in the local network are served.",
        "wz.external": "Allow access from outside (internet, reverse proxy, tunnel)",
        "wz.externalwarning": "From outside, a user name is the only protection: anyone who knows or guesses it "
                              "can search, preview with your IPTV account and change that user's lists. Use HTTPS "
                              "and publish only the Wurlitzer port, never the administration port 8888. "
                              "Without Wurlitzer users, outside access stays blocked.",
        "wz.port": "Port", "wz.providers": "Search providers", "wz.all": "All configured providers",
        "wz.prefixes": "Preferred prefixes, one per line", "wz.excluded": "Excluded text, one per line",
        "wz.order": "Prefixes are ranked in the listed order. Exclusions ignore case.",
        "wz.save": "Save", "wz.activity": "Recent activity", "wz.none": "No activity yet.",
        "wz.running": "Running", "wz.stopped": "Stopped", "wz.error": "Error",
        "wz.saved": "Saved", "wz.failure": "Could not save settings",
    },
    "de": {
        "wz.service": "Wurlitzer-Dienst", "wz.enabled": "Auf IPTV-fähigen Knoten aktivieren",
        "wz.warning": "Ohne Zugriff von außen werden nur direkte Geräte im lokalen Netz bedient.",
        "wz.external": "Zugriff von außen erlauben (Internet, Reverse-Proxy, Tunnel)",
        "wz.externalwarning": "Von außen schützt nur der Benutzername: Wer ihn kennt oder errät, kann suchen, "
                              "mit deinem IPTV-Konto Vorschauen abspielen und die Listen dieses Benutzers ändern. "
                              "HTTPS verwenden und nur den Wurlitzer-Port veröffentlichen, nie den "
                              "Verwaltungs-Port 8888. Ohne Wurlitzer-Benutzer bleibt der Zugriff von außen gesperrt.",
        "wz.port": "Port", "wz.providers": "Durchsuchte Anbieter", "wz.all": "Alle konfigurierten Anbieter",
        "wz.prefixes": "Bevorzugte Präfixe, eines pro Zeile", "wz.excluded": "Ausgeschlossene Texte, einer pro Zeile",
        "wz.order": "Präfixe werden in dieser Reihenfolge vorgereiht. Ausschlüsse ignorieren Groß-/Kleinschreibung.",
        "wz.save": "Speichern", "wz.activity": "Letzte Aktivitäten", "wz.none": "Noch keine Aktivitäten.",
        "wz.running": "Aktiv", "wz.stopped": "Gestoppt", "wz.error": "Fehler",
        "wz.saved": "Gespeichert", "wz.failure": "Einstellungen konnten nicht gespeichert werden",
    },
}

TAB = '<button class="tab-btn role-iptv" onclick="switchTab(\'wurlitzer\', this)">🎵 Wurlitzer</button>'
PANEL = ("<script>(function(){if(typeof I18N==='undefined')return;var p="
         + json.dumps(_I18N, ensure_ascii=False)
         + ";Object.assign(I18N.en,p.en);Object.assign(I18N.de,p.de);})();</script>") + wurlitzer_users_ui.I18N_PATCH + r"""
<div class="tab-panel" id="tab-wurlitzer">
  <div class="card" id="wz-service">
    <div class="card-title" data-i18n="wz.service">Wurlitzer service</div>
    <p class="card-desc" data-i18n="wz.warning">Without external access, only direct clients in the local network are served.</p>
    <p class="card-desc" id="wz-status" role="status"></p>
    <div class="field"><label><input id="wz-enabled" type="checkbox"> <span data-i18n="wz.enabled">Enable on IPTV-capable nodes</span></label></div>
    <div class="field"><label><input id="wz-external" type="checkbox"> <span data-i18n="wz.external">Allow access from outside (internet, reverse proxy, tunnel)</span></label>
      <p class="card-desc" data-i18n="wz.externalwarning">From outside, a user name is the only protection: anyone who knows or guesses it can search, preview with your IPTV account and change that user's lists. Use HTTPS and publish only the Wurlitzer port, never the administration port 8888. Without Wurlitzer users, outside access stays blocked.</p></div>
    <div class="field"><label class="label" for="wz-port" data-i18n="wz.port">Port</label>
      <input class="input" type="number" id="wz-port" min="1" max="65535"></div>
  </div>
  <div class="card" id="wz-search">
    <div class="card-title" data-i18n="wz.providers">Search providers</div>
    <label><input type="checkbox" id="wz-all"> <span data-i18n="wz.all">All configured providers</span></label>
    <div id="wz-providers"></div>
    <p class="card-desc" data-i18n="wz.order">Prefixes are ranked in the listed order. Exclusions ignore case.</p>
    <div class="field"><label class="label" for="wz-prefixes" data-i18n="wz.prefixes">Preferred prefixes, one per line</label>
      <textarea class="input" id="wz-prefixes" rows="3" style="min-height:0;height:120px"></textarea></div>
    <div class="field"><label class="label" for="wz-excluded" data-i18n="wz.excluded">Excluded text, one per line</label>
      <textarea class="input" id="wz-excluded" rows="3" style="min-height:0;height:120px"></textarea></div>
    <button class="btn btn-primary" type="button" onclick="wzSave()" data-i18n="wz.save">Save</button>
    <p class="card-desc" id="wz-result" role="status"></p>
  </div>
  <div class="card" id="wz-log">
    <div class="card-title" data-i18n="wz.activity">Recent activity</div>
    <div id="wz-activity" class="card-desc"></div>
  </div>
""" + wurlitzer_users_ui.CARDS + """</div>
"""

JS = wurlitzer_users_ui.JS + r"""<script>
function wzText(key) { return typeof t==='function'?t(key):key; }
async function wzLoad() {
  wzuLoad();
  const out=document.getElementById('wz-result');
  try {
    const response=await fetch('/api/wurlitzer/settings'), data=await response.json();
    if(!response.ok||!data.ok)throw new Error(data.error||wzText('wz.failure'));
    const cfg=data.settings, state=data.status;
    document.getElementById('wz-enabled').checked=cfg.enabled;
    document.getElementById('wz-external').checked=cfg.external;
    document.getElementById('wz-port').value=cfg.port;
    document.getElementById('wz-prefixes').value=cfg.prefixes.join('\n');
    document.getElementById('wz-excluded').value=cfg.excluded.join('\n');
    document.getElementById('wz-all').checked=cfg.providers===null;
    document.getElementById('wz-status').textContent=(state.running?wzText('wz.running')+' · '+state.port:
      wzText('wz.stopped'))+(state.error?' · '+wzText('wz.error')+': '+state.error:'');
    const providers=document.getElementById('wz-providers');providers.replaceChildren();
    data.providers.forEach(provider=>{
      const label=document.createElement('label'), check=document.createElement('input');
      label.style.display='block';check.type='checkbox';check.value=provider.id;
      check.checked=cfg.providers===null||cfg.providers.includes(provider.id);
      check.disabled=cfg.providers===null;
      label.append(check,document.createTextNode(' '+provider.name));providers.append(label);
    });
    const activity=document.getElementById('wz-activity');activity.replaceChildren();
    if(!data.activity.length)activity.textContent=wzText('wz.none');
    data.activity.slice().reverse().forEach(entry=>{
      const line=document.createElement('div');line.textContent=entry.ts+' · '+entry.msg;activity.append(line);
    });
    out.textContent='';
  } catch(error) {out.textContent=error.message;}
}
document.getElementById('wz-all').addEventListener('change',function(){
  document.querySelectorAll('#wz-providers input').forEach(input=>{input.disabled=this.checked;});
});
async function wzSave() {
  const lines=id=>document.getElementById(id).value.split('\n').map(s=>s.trim()).filter(Boolean);
  const all=document.getElementById('wz-all').checked;
  const data={enabled:document.getElementById('wz-enabled').checked,
    external:document.getElementById('wz-external').checked,
    port:Number(document.getElementById('wz-port').value),
    providers:all?null:[...document.querySelectorAll('#wz-providers input:checked')].map(e=>e.value),
    prefixes:lines('wz-prefixes'),excluded:lines('wz-excluded')};
  const out=document.getElementById('wz-result');
  try {
    const response=await fetch('/api/wurlitzer/settings',{method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
    const result=await response.json();
    if(!response.ok||!result.ok)throw new Error(result.error||wzText('wz.failure'));
    await wzLoad();out.textContent=wzText('wz.saved');
  } catch(error) {out.textContent=error.message;}
}
</script>"""
