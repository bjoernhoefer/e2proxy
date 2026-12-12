"""Settings → Backup tab: create, list, download and delete configuration backups."""
import json

_I18N = {
    "en": {
        "bkp.tab": "Backup", "bkp.title": "Configuration backups", "bkp.create": "Create backup now",
        "bkp.desc": "Backs up all configuration (settings, favourites, IPTV/Xtream incl. passwords in plain text, "
                    "custom logos, recorder rules, VOD selections). Caches, logs, statistics and recordings are not included.",
        "bkp.retention": "An automatic backup is created before every new version starts (newest 10 kept). "
                         "Manual backups are checked daily: older than 6 months or beyond the newest 10 are deleted.",
        "bkp.date": "Created", "bkp.kind": "Type", "bkp.version": "Version", "bkp.size": "Size",
        "bkp.auto": "automatic", "bkp.manual": "manual", "bkp.none": "No backups yet.",
        "bkp.download": "Download", "bkp.delete": "Delete", "bkp.delete_confirm": "Delete this backup?",
        "bkp.enc_title": "Encryption (optional)", "bkp.enc_on": "New backups are encrypted (AES-256).",
        "bkp.enc_off": "New backups are not encrypted (default).",
        "bkp.enc_hint": "Same format as pfSense/OPNsense. Without the password the backup cannot be restored. Decrypt with:",
        "bkp.password": "Backup password", "bkp.set_pw": "Save password", "bkp.clear_pw": "Remove password",
        "bkp.no_openssl": "openssl is not installed – encryption unavailable.",
        "bkp.password2": "Repeat password", "bkp.mismatch": "Passwords do not match",
        "bkp.location": "Backups are stored in the data directory on this device – download important ones to keep them safe from a storage failure.",
        "bkp.free": "free",
    },
    "de": {
        "bkp.tab": "Backup", "bkp.title": "Konfigurations-Sicherungen", "bkp.create": "Jetzt sichern",
        "bkp.desc": "Sichert die gesamte Konfiguration (Einstellungen, Favoriten, IPTV/Xtream inkl. Passwörter im Klartext, "
                    "eigene Logos, Recorder-Regeln, VOD-Auswahl). Caches, Logs, Statistiken und Aufnahmen sind nicht enthalten.",
        "bkp.retention": "Vor dem Start jeder neuen Version wird automatisch gesichert (die neuesten 10 bleiben). "
                         "Manuelle Sicherungen werden täglich geprüft: älter als 6 Monate oder mehr als 10 werden gelöscht.",
        "bkp.date": "Erstellt", "bkp.kind": "Art", "bkp.version": "Version", "bkp.size": "Größe",
        "bkp.auto": "automatisch", "bkp.manual": "manuell", "bkp.none": "Noch keine Sicherungen.",
        "bkp.download": "Herunterladen", "bkp.delete": "Löschen", "bkp.delete_confirm": "Diese Sicherung löschen?",
        "bkp.enc_title": "Verschlüsselung (optional)", "bkp.enc_on": "Neue Sicherungen werden verschlüsselt (AES-256).",
        "bkp.enc_off": "Neue Sicherungen werden nicht verschlüsselt (Standard).",
        "bkp.enc_hint": "Gleiches Format wie pfSense/OPNsense. Ohne Passwort ist keine Wiederherstellung möglich. Entschlüsseln mit:",
        "bkp.password": "Backup-Passwort", "bkp.set_pw": "Passwort speichern", "bkp.clear_pw": "Passwort entfernen",
        "bkp.no_openssl": "openssl ist nicht installiert – keine Verschlüsselung möglich.",
        "bkp.password2": "Passwort wiederholen", "bkp.mismatch": "Passwörter stimmen nicht überein",
        "bkp.location": "Sicherungen liegen im Datenverzeichnis dieses Geräts – wichtige herunterladen, damit sie einen Speicherausfall überstehen.",
        "bkp.free": "frei",
    },
}

I18N_PATCH = ("<script>(function(){if(typeof I18N==='undefined')return;var p="
              + json.dumps(_I18N, ensure_ascii=False)
              + ";Object.assign(I18N.en,p.en);Object.assign(I18N.de,p.de);})();</script>")

SETTINGS_TAB_BUTTON = ('<button class="tab-btn" onclick="switchTab(\'backup\', this)">💾 '
                       '<span data-i18n="bkp.tab">Backup</span></button>')

SETTINGS_PANEL = I18N_PATCH + r"""
  <div class="tab-panel" id="tab-backup">
    <div class="card">
      <div class="card-title">💾 <span data-i18n="bkp.title">Configuration backups</span>
        <button class="btn btn-primary" style="margin-left:auto;font-size:10px" id="bkp-create" onclick="bkpCreate()" data-i18n="bkp.create">Create backup now</button>
      </div>
      <p class="card-desc" data-i18n="bkp.desc">Backs up all configuration.</p>
      <p class="card-desc" data-i18n="bkp.retention">Automatic backups before every new version.</p>
      <p class="card-desc"><span data-i18n="bkp.location">Backups are stored on this device.</span> <span id="bkp-free"></span></p>
      <div id="bkp-warning" class="card-desc" style="color:var(--red)" role="alert"></div>
      <div style="overflow-x:auto"><table class="table" id="bkp-table"><tbody><tr><td style="color:var(--muted)" data-i18n="common.loading">Loading…</td></tr></tbody></table></div>
    </div>
    <div class="card">
      <div class="card-title">🔒 <span data-i18n="bkp.enc_title">Encryption (optional)</span></div>
      <div id="bkp-enc-state" class="card-desc" role="status"></div>
      <div class="field"><label class="label" for="bkp-password" data-i18n="bkp.password">Backup password</label>
        <input class="input" id="bkp-password" type="password" maxlength="1000" autocomplete="new-password" style="max-width:320px"></div>
      <div class="field"><label class="label" for="bkp-password2" data-i18n="bkp.password2">Repeat password</label>
        <input class="input" id="bkp-password2" type="password" maxlength="1000" autocomplete="new-password" style="max-width:320px"></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn" onclick="bkpSetPassword()" data-i18n="bkp.set_pw">Save password</button>
        <button class="btn btn-danger" id="bkp-clear" onclick="bkpClearPassword()" data-i18n="bkp.clear_pw">Remove password</button>
      </div>
      <p class="card-desc" style="margin-top:10px"><span data-i18n="bkp.enc_hint">Decrypt with:</span><br>
        <code id="bkp-hint" style="font-size:10px;word-break:break-all"></code></p>
    </div>
  </div>
"""

SETTINGS_JS = r"""<script>
function bkpTr(k,f){return (typeof t==='function'&&t(k)!==k)?t(k):f;}
function bkpEsc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}
function bkpSize(n){return n>=1048576?(n/1048576).toFixed(1)+' MB':Math.max(1,Math.round(n/1024))+' KB';}
function bkpRender(d){
  var tb=document.getElementById('bkp-table');
  if(!d.backups.length){tb.innerHTML='<tbody><tr><td style="color:var(--muted)">'+bkpTr('bkp.none','No backups yet.')+'</td></tr></tbody>';}
  else tb.innerHTML='<thead><tr><th>'+bkpTr('bkp.date','Created')+'</th><th>'+bkpTr('bkp.kind','Type')+'</th><th>'
    +bkpTr('bkp.version','Version')+'</th><th>'+bkpTr('bkp.size','Size')+'</th><th></th></tr></thead><tbody>'
    +d.backups.map(function(b){
      var n=encodeURIComponent(b.name);
      return '<tr data-name="'+bkpEsc(b.name)+'"><td style="font-family:monospace;font-size:11px;white-space:nowrap">'+bkpEsc(new Date(b.created*1000).toLocaleString())+'</td>'
        +'<td>'+(b.kind==='auto'?bkpTr('bkp.auto','automatic'):bkpTr('bkp.manual','manual'))+(b.encrypted?' 🔒':'')+'</td>'
        +'<td style="font-family:monospace;font-size:10px">'+bkpEsc(b.version)+'</td><td style="font-size:11px">'+bkpSize(b.size)+'</td>'
        +'<td style="white-space:nowrap"><a class="btn" style="font-size:10px" href="/api/backups/download?name='+n+'" download>'+bkpTr('bkp.download','Download')+'</a> '
        +'<button class="btn btn-danger" style="font-size:10px" onclick="bkpDelete(this.closest(\'tr\').dataset.name)">'+bkpTr('bkp.delete','Delete')+'</button></td></tr>';
    }).join('')+'</tbody>';
  document.getElementById('bkp-enc-state').textContent=!d.openssl?bkpTr('bkp.no_openssl','openssl missing'):
    (d.encrypted?bkpTr('bkp.enc_on','Encrypted'):bkpTr('bkp.enc_off','Not encrypted'));
  document.getElementById('bkp-clear').style.display=d.encrypted?'':'none';
  document.getElementById('bkp-hint').textContent=d.decrypt_hint||'';
  document.getElementById('bkp-warning').textContent=d.warning||'';
  document.getElementById('bkp-free').textContent=d.disk_free!=null?'('+bkpSize(d.disk_free)+' '+bkpTr('bkp.free','free')+')':'';
}
function bkpLoad(){
  return fetch('/api/backups').then(function(r){return r.json();}).then(bkpRender)
    .catch(function(){showToast('Fehler','error');});
}
function bkpCreate(){
  var btn=document.getElementById('bkp-create');btn.disabled=true;
  apiPost('/api/backups',{}).then(function(d){
    showToast(d.ok?'✓ '+d.backup.name:'Fehler: '+(d.error||'?'),d.ok?'success':'error');
  }).catch(function(){showToast('Fehler','error');}).then(function(){btn.disabled=false;bkpLoad();});
}
function bkpResult(d){showToast(d.ok?'✓':'Fehler: '+(d.error||'?'),d.ok?'success':'error');bkpLoad();}
function bkpFail(){showToast('Fehler','error');}
function bkpDelete(name){
  if(!confirm(bkpTr('bkp.delete_confirm','Delete this backup?')+'\n'+name))return;
  apiPost('/api/backups/delete',{name:name}).then(bkpResult).catch(bkpFail);
}
function bkpSetPassword(){
  var el=document.getElementById('bkp-password'), el2=document.getElementById('bkp-password2');
  if(!el.value)return;
  if(el.value!==el2.value){showToast(bkpTr('bkp.mismatch','Passwords do not match'),'error');return;}
  apiPost('/api/backups/settings',{password:el.value}).then(function(d){
    if(d.ok){el.value='';el2.value='';}bkpResult(d);
  }).catch(bkpFail);
}
function bkpClearPassword(){
  apiPost('/api/backups/settings',{clear:true}).then(bkpResult).catch(bkpFail);
}
</script>"""
