"""Admin cards for the Wurlitzer users (settings tab and IPTV sources page)."""
import json

_I18N = {
    "en": {
        "wzu.title": "Users", "wzu.access": "Jellyfin libraries and access",
        "wzu.intro": "Users sign in on the Wurlitzer with their name only and get their own movie and series "
                     "lists. Without users the Wurlitzer keeps the shared selection.",
        "wzu.warning": "A name is not a password: anyone who can reach the Wurlitzer can use another name.",
        "wzu.name": "User name", "wzu.provider": "IPTV provider", "wzu.default": "Default",
        "wzu.movies": "Movie library name", "wzu.series": "Series library name",
        "wzu.optional": "empty = default name", "wzu.add": "Add user", "wzu.none": "No users yet.",
        "wzu.active": "Sign-in enabled", "wzu.save": "Save", "wzu.setup": "Create Jellyfin libraries",
        "wzu.running": "Setting up …", "wzu.ok": "Libraries set up", "wzu.error": "Setup failed",
        "wzu.nosetup": "Libraries not set up yet", "wzu.account": "Jellyfin user",
        "wzu.unassigned": "not assigned", "wzu.pick": "Assign existing …", "wzu.assign": "Assign",
        "wzu.create_account": "Create Jellyfin user", "wzu.password": "Password (shown only once):",
        "wzu.delete": "Delete", "wzu.confirm_delete": "Delete this user and their lists? The Jellyfin user "
                                                    "and libraries stay.",
        "wzu.confirm_livetv": "Jellyfin will stop grouping live TV channels by favorite bouquet once a "
                              "second list account exists (plugin limitation). Channel numbers and "
                              "streams stay. Continue?",
        "wzu.saved": "Saved", "wzu.failure": "Could not save", "wzu.admin": "administrator",
        "wzu.need_jf": "Enable the Jellyfin sync (Settings → IPTV) to create libraries and users.",
        "wzu.need_gw": "Enable the Xtream gateway to create libraries.",
        "wzu.root": "Library folder on the Jellyfin server", "wzu.root_hint": "empty = next to the current "
                    "plugin library. Only used for new users.",
        "wzu.restrict_hint": "Jellyfin users with access to all libraries also see personal ones. The preview "
                             "shows the change; applying removes the personal libraries of others only. "
                             "Administrators always see everything, and new libraries are no longer added "
                             "automatically for changed users.",
        "wzu.preview": "Preview", "wzu.apply": "Apply", "wzu.nochange": "No change needed.",
        "wzu.applied": "Applied.", "wzu.admins": "Administrators (see everything):",
        "wzu.visible": "Visible to",
        "wzu.sources": "Wurlitzer users and providers",
        "wzu.sources_hint": "Each user searches the assigned provider; Default follows the gateway provider.",
    },
    "de": {
        "wzu.title": "Benutzer", "wzu.access": "Jellyfin-Bibliotheken und Zugriff",
        "wzu.intro": "Benutzer melden sich in der Wurlitzer nur mit ihrem Namen an und bekommen eigene Film- "
                     "und Serienlisten. Ohne Benutzer bleibt die gemeinsame Auswahl.",
        "wzu.warning": "Ein Name ist kein Passwort: Wer die Wurlitzer erreicht, kann einen anderen Namen "
                       "verwenden.",
        "wzu.name": "Benutzername", "wzu.provider": "IPTV-Anbieter", "wzu.default": "Standard",
        "wzu.movies": "Name der Filmbibliothek", "wzu.series": "Name der Serienbibliothek",
        "wzu.optional": "leer = Standardname", "wzu.add": "Benutzer anlegen",
        "wzu.none": "Noch keine Benutzer.", "wzu.active": "Anmeldung aktiviert", "wzu.save": "Speichern",
        "wzu.setup": "Jellyfin-Bibliotheken anlegen", "wzu.running": "Wird eingerichtet …",
        "wzu.ok": "Bibliotheken eingerichtet", "wzu.error": "Einrichtung fehlgeschlagen",
        "wzu.nosetup": "Bibliotheken noch nicht eingerichtet", "wzu.account": "Jellyfin-Benutzer",
        "wzu.unassigned": "nicht zugeordnet", "wzu.pick": "Vorhandenen zuordnen …", "wzu.assign": "Zuordnen",
        "wzu.create_account": "Jellyfin-Benutzer anlegen", "wzu.password": "Passwort (wird nur einmal "
                                                                          "angezeigt):",
        "wzu.delete": "Löschen", "wzu.confirm_delete": "Benutzer und seine Listen löschen? Der "
                                                     "Jellyfin-Benutzer und die Bibliotheken bleiben.",
        "wzu.confirm_livetv": "Sobald ein zweites Listen-Konto existiert, gruppiert Jellyfin die "
                              "Live-TV-Sender nicht mehr nach Favoriten-Bouquets (Einschränkung des Plugins). "
                              "Sendernummern und Streams bleiben. Fortfahren?",
        "wzu.saved": "Gespeichert", "wzu.failure": "Speichern fehlgeschlagen",
        "wzu.admin": "Administrator",
        "wzu.need_jf": "Für Bibliotheken und Benutzer den Jellyfin-Sync aktivieren (Einstellungen → IPTV).",
        "wzu.need_gw": "Für Bibliotheken das Xtream-Gateway aktivieren.",
        "wzu.root": "Bibliotheksordner auf dem Jellyfin-Server", "wzu.root_hint": "leer = neben der "
                    "bisherigen Plugin-Bibliothek. Gilt nur für neue Benutzer.",
        "wzu.restrict_hint": "Jellyfin-Benutzer mit Zugriff auf alle Bibliotheken sehen auch persönliche. "
                             "Die Vorschau zeigt die Änderung; Anwenden entfernt nur die persönlichen "
                             "Bibliotheken der anderen. Administratoren sehen immer alles, und geänderten "
                             "Benutzern werden neue Bibliotheken nicht mehr automatisch freigegeben.",
        "wzu.preview": "Vorschau", "wzu.apply": "Anwenden", "wzu.nochange": "Keine Änderung nötig.",
        "wzu.applied": "Angewendet.", "wzu.admins": "Administratoren (sehen alles):",
        "wzu.visible": "Sichtbar für",
        "wzu.sources": "Wurlitzer-Benutzer und Anbieter",
        "wzu.sources_hint": "Jeder Benutzer sucht beim zugeordneten Anbieter; Standard folgt dem "
                            "Gateway-Anbieter.",
    },
}

I18N_PATCH = ("<script>(function(){if(typeof I18N==='undefined')return;var p="
              + json.dumps(_I18N, ensure_ascii=False)
              + ";Object.assign(I18N.en,p.en);Object.assign(I18N.de,p.de);})();</script>")

CARDS = r"""
  <div class="card" id="wz-users">
    <div class="card-title">👤 <span data-i18n="wzu.title">Users</span></div>
    <p class="card-desc" data-i18n="wzu.intro">Users sign in with their name only.</p>
    <p class="card-desc" style="color:var(--amber)" data-i18n="wzu.warning">A name is not a password.</p>
    <p class="card-desc" id="wzu-needs"></p>
    <div id="wzu-list"></div>
    <form id="wzu-add" style="margin-top:14px;padding-top:14px;border-top:1px solid var(--border)">
      <div class="field"><label class="label" for="wzu-name" data-i18n="wzu.name">User name</label>
        <input class="input" id="wzu-name" maxlength="40" required autocapitalize="none"></div>
      <div class="field"><label class="label" for="wzu-provider" data-i18n="wzu.provider">IPTV provider</label>
        <select class="input" id="wzu-provider"></select></div>
      <div class="field"><label class="label" for="wzu-movies" data-i18n="wzu.movies">Movie library name</label>
        <input class="input" id="wzu-movies" maxlength="80" data-i18n-placeholder="wzu.optional"></div>
      <div class="field"><label class="label" for="wzu-series" data-i18n="wzu.series">Series library name</label>
        <input class="input" id="wzu-series" maxlength="80" data-i18n-placeholder="wzu.optional"></div>
      <button class="btn btn-primary" type="submit" data-i18n="wzu.add">Add user</button>
    </form>
    <p class="card-desc" id="wzu-result" role="status"></p>
  </div>
  <div class="card" id="wz-access">
    <div class="card-title">🔐 <span data-i18n="wzu.access">Jellyfin libraries and access</span></div>
    <div class="field"><label class="label" for="wzu-root" data-i18n="wzu.root">Library folder</label>
      <input class="input" id="wzu-root" placeholder="/config/e2proxy-users">
      <p class="card-desc" data-i18n="wzu.root_hint">empty = next to the current plugin library.</p></div>
    <button class="btn" type="button" id="wzu-root-save" data-i18n="wzu.save">Save</button>
    <p class="card-desc" style="margin-top:14px" data-i18n="wzu.restrict_hint">Restrict access.</p>
    <button class="btn" type="button" id="wzu-preview" data-i18n="wzu.preview">Preview</button>
    <button class="btn btn-primary" type="button" id="wzu-apply" data-i18n="wzu.apply" disabled>Apply</button>
    <div class="card-desc" id="wzu-access-result" role="status"></div>
  </div>
"""

SOURCES_CARD = r"""
<div class="card" id="wz-sources" hidden>
  <div class="card-title">🎵 <span data-i18n="wzu.sources">Wurlitzer users and providers</span></div>
  <p class="card-desc" data-i18n="wzu.sources_hint">Each user searches the assigned provider.</p>
  <div id="wzs-list"></div>
  <p class="card-desc" id="wzs-result" role="status"></p>
</div>
"""

JS = r"""<script>
const wzu = {data:null, accounts:[], passwords:{}, timer:null};
function wzuText(key) { return typeof t==='function'?t(key):key; }
function wzuEl(tag, text, cls) {
  const el=document.createElement(tag);if(cls)el.className=cls;if(text!==undefined)el.textContent=text;return el;
}
async function wzuRequest(url, body) {
  const options=body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:undefined;
  const response=await fetch(url,options), data=await response.json();
  if(!response.ok||!data.ok)throw new Error(data.error||wzuText('wzu.failure'));
  return data;
}
function wzuOption(text, value) { const option=wzuEl('option',text);option.value=value;return option; }
function wzuProviderSelect(select, value) {
  const fallback=wzu.data.providers.find(p=>p.id===wzu.data.default_provider);
  select.replaceChildren(wzuOption(wzuText('wzu.default')+(fallback?' ('+fallback.name+')':''),''));
  wzu.data.providers.forEach(p=>select.add(wzuOption(p.name,p.id)));
  select.value=value||'';
}
async function wzuDo(body, out) {
  out.textContent='';
  try {
    const result=await wzuRequest('/api/wurlitzer/users',body);
    if(result.password)wzu.passwords[body.id]=result.password;
    await wzuLoad();out.textContent=result.warning||wzuText('wzu.saved');
    return result;
  } catch(error) {out.textContent=error.message;return null;}
}
function wzuRow(user) {
  const out=document.getElementById('wzu-result'), row=wzuEl('details',undefined,'wzu-user');
  row.dataset.id=user.id;
  const summary=wzuEl('summary',user.name+(user.active?'':' ⏸'));row.append(summary);
  const state=user.provision==='running'?'wzu.running':user.provision==='ok'?'wzu.ok':
    user.provision==='error'?'wzu.error':'wzu.nosetup';
  row.append(wzuEl('p',wzuText(state)+(user.provision_message?': '+user.provision_message:''),'card-desc'));
  const field=(label,control)=>{
    const wrap=wzuEl('div',undefined,'field'), caption=wzuEl('label',wzuText(label),'label');
    control.classList.add('input');caption.append(control);wrap.append(caption);row.append(wrap);return control;
  };
  const active=wzuEl('input');active.type='checkbox';active.checked=user.active;
  const check=wzuEl('label');check.style.display='block';
  check.append(active,document.createTextNode(' '+wzuText('wzu.active')));row.append(check);
  const provider=field('wzu.provider',wzuEl('select'));wzuProviderSelect(provider,user.provider_id);
  const movies=field('wzu.movies',wzuEl('input'));movies.value=user.movies_library;movies.maxLength=80;
  const series=field('wzu.series',wzuEl('input'));series.value=user.series_library;series.maxLength=80;
  const actions=wzuEl('div',undefined,'flex');actions.style.flexWrap='wrap';
  const button=(label,action,primary)=>{
    const el=wzuEl('button',wzuText(label),primary?'btn btn-primary':'btn');el.type='button';
    el.addEventListener('click',action);actions.append(el);return el;
  };
  button('wzu.save',()=>wzuDo({action:'update',id:user.id,changes:{active:active.checked,
    provider_id:provider.value,movies_library:movies.value,series_library:series.value}},out),true);
  button('wzu.setup',async()=>{
    const result=await wzuDo({action:'provision',id:user.id},out);
    if(result&&result.confirm==='livetv') {
      out.textContent='';
      if(confirm(wzuText('wzu.confirm_livetv')))
        await wzuDo({action:'provision',id:user.id,accept_ungrouped_livetv:true},out);
    }
  }).disabled=!wzu.data.jellyfin||!wzu.data.gateway||user.provision==='running';
  button('wzu.delete',()=>{
    if(confirm(wzuText('wzu.confirm_delete')))wzuDo({action:'delete',id:user.id},out);
  });
  row.append(actions);
  row.append(wzuEl('p',wzuText('wzu.account')+': '+(user.jellyfin_user||wzuText('wzu.unassigned')),'card-desc'));
  if(wzu.data.jellyfin) {
    const account=wzuEl('div',undefined,'flex');account.style.flexWrap='wrap';
    const pick=wzuEl('select',undefined,'input');pick.style.maxWidth='260px';
    pick.setAttribute('aria-label',wzuText('wzu.pick'));
    pick.add(wzuOption(wzuText('wzu.pick'),''));
    wzu.accounts.forEach(a=>pick.add(wzuOption(a.name+(a.admin?' ('+wzuText('wzu.admin')+')':''),a.id)));
    const assign=wzuEl('button',wzuText('wzu.assign'),'btn');assign.type='button';
    assign.addEventListener('click',()=>{if(pick.value)wzuDo({action:'jellyfin_user',id:user.id,
      mode:'existing',jellyfin_user_id:pick.value},out);});
    const create=wzuEl('button',wzuText('wzu.create_account'),'btn');create.type='button';
    create.disabled=!user.library_path;
    create.addEventListener('click',()=>{create.disabled=true;
      wzuDo({action:'jellyfin_user',id:user.id,mode:'new'},out);});
    account.append(pick,assign,create);row.append(account);
  }
  if(wzu.passwords[user.id]) {
    const secret=wzuEl('p',wzuText('wzu.password')+' ','card-desc');
    const code=wzuEl('code',wzu.passwords[user.id]);code.style.whiteSpace='pre-wrap';
    secret.append(code);row.append(secret);
  }
  return row;
}
async function wzuLoad() {
  const out=document.getElementById('wzu-result');
  try {
    wzu.data=await wzuRequest('/api/wurlitzer/users');
    if(wzu.data.jellyfin) {
      try {wzu.accounts=(await wzuRequest('/api/wurlitzer/users?jellyfin=1')).jellyfin_users;}
      catch(error) {wzu.accounts=[];out.textContent=error.message;}
    }
    document.getElementById('wzu-needs').textContent=!wzu.data.jellyfin?wzuText('wzu.need_jf'):
      !wzu.data.gateway?wzuText('wzu.need_gw'):'';
    const list=document.getElementById('wzu-list');
    const open=new Set([...list.querySelectorAll('details[open]')].map(el=>el.dataset.id));
    list.replaceChildren();
    if(!wzu.data.users.length)list.append(wzuEl('p',wzuText('wzu.none'),'card-desc'));
    wzu.data.users.forEach(user=>{
      const row=wzuRow(user);row.open=open.has(user.id)||!!wzu.passwords[user.id];list.append(row);
    });
    const provider=document.getElementById('wzu-provider');wzuProviderSelect(provider,provider.value);
    const root=document.getElementById('wzu-root');
    if(document.activeElement!==root)root.value=wzu.data.library_root;
    clearTimeout(wzu.timer);
    if(wzu.data.users.some(u=>u.provision==='running'))wzu.timer=setTimeout(wzuLoad,2000);
  } catch(error) {out.textContent=error.message;}
}
async function wzuRestrict(apply) {
  const out=document.getElementById('wzu-access-result'), button=document.getElementById('wzu-apply');
  button.disabled=true;out.textContent='';
  try {
    const result=await wzuRequest('/api/wurlitzer/users',{action:'restrict',apply});
    if(apply)out.append(wzuEl('p',wzuText('wzu.applied')));
    if(!result.changes.length)out.append(wzuEl('p',wzuText('wzu.nochange')));
    result.changes.forEach(change=>out.append(wzuEl('p',change.user+': '+
      [...change.removed.map(n=>'− '+n),...change.added.map(n=>'+ '+n)].join(', '))));
    Object.entries(result.visibility).forEach(([library,names])=>out.append(
      wzuEl('p',library+' — '+wzuText('wzu.visible')+': '+(names.join(', ')||'–'))));
    if(result.admins.length)out.append(wzuEl('p',wzuText('wzu.admins')+' '+result.admins.join(', ')));
    button.disabled=apply||!result.changes.length;
  } catch(error) {out.textContent=error.message;}
}
function wzuInit() {
  document.getElementById('wzu-add').addEventListener('submit',async event=>{
    event.preventDefault();
    const value=id=>document.getElementById(id).value;
    const result=await wzuDo({action:'create',name:value('wzu-name'),provider_id:value('wzu-provider'),
      movies_library:value('wzu-movies'),series_library:value('wzu-series')},document.getElementById('wzu-result'));
    if(result)event.target.reset();
  });
  document.getElementById('wzu-root-save').addEventListener('click',()=>wzuDo(
    {action:'library_root',value:document.getElementById('wzu-root').value.trim()},
    document.getElementById('wzu-access-result')));
  document.getElementById('wzu-preview').addEventListener('click',()=>wzuRestrict(false));
  document.getElementById('wzu-apply').addEventListener('click',()=>wzuRestrict(true));
}
if(document.getElementById('wzu-add'))wzuInit();
async function wzuSources() {
  const card=document.getElementById('wz-sources');
  if(!card)return;
  const out=document.getElementById('wzs-result');
  try {
    wzu.data=await wzuRequest('/api/wurlitzer/users');
    card.hidden=!wzu.data.users.length;
    const list=document.getElementById('wzs-list');list.replaceChildren();
    wzu.data.users.forEach(user=>{
      const wrap=wzuEl('div',undefined,'field'), label=wzuEl('label',user.name,'label');
      const select=wzuEl('select',undefined,'input');wzuProviderSelect(select,user.provider_id);
      select.addEventListener('change',async()=>{
        try {
          await wzuRequest('/api/wurlitzer/users',{action:'update',id:user.id,changes:{provider_id:select.value}});
          out.textContent=wzuText('wzu.saved');
        } catch(error) {out.textContent=error.message;}
      });
      label.append(select);wrap.append(label);list.append(wrap);
    });
  } catch(error) {card.hidden=true;}
}
wzuSources();
</script>"""
