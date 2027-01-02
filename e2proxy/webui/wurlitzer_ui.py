"""Self-contained Wurlitzer page; no external resources or administration UI."""

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Wurlitzer</title>
<style>
:root{color-scheme:dark;--bg:#0a0a0f;--surface:#181824;--border:#36364c;--text:#eeeeff;--muted:#b3b3c5;--accent:#818cf8}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px system-ui,sans-serif}
main{max-width:760px;margin:auto;padding:12vh 20px 60px}h1{text-align:center;font-size:clamp(36px,8vw,60px);margin:0 0 28px;color:var(--accent)}
form{display:flex;gap:8px}input[type=search]{flex:1;min-width:0}input,button,select{font:inherit;color:inherit;background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:12px}
button,select{cursor:pointer}button:hover{border-color:var(--accent)}button:disabled{opacity:.5;cursor:default}
button,summary,select{min-height:44px}button:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
summary{cursor:pointer;padding:12px 0}.disclosure{font-weight:600;min-width:44px}.season{border-top:1px solid var(--border);margin-top:12px}
.episodes{list-style:none;padding:0;margin:0}.episode{padding:12px 0;border-top:1px solid var(--border)}.episode p{overflow-wrap:anywhere;margin:0 0 8px}
.details input[type=checkbox]{width:24px;height:24px;vertical-align:middle}.details label{min-height:44px;padding:8px 0}
.result{border:1px solid var(--border);background:var(--surface);border-radius:12px;padding:16px;margin:12px 0}
.result h2{font-size:17px;margin:0 0 12px;overflow-wrap:anywhere}.actions{display:flex;gap:8px;flex-wrap:wrap}
.details{margin-top:12px}.details label{display:block;margin:10px 0}.details select{width:100%}
.message{color:var(--muted);line-height:1.5;margin:18px 0}.message:empty{display:none}
video{width:100%;max-height:65vh;background:#000}dialog{background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:12px;width:min(760px,95vw)}
#app[hidden],#account[hidden],#login[hidden]{display:none}#account{align-items:center;justify-content:space-between;margin-bottom:16px}
#search+.actions{margin-top:8px}
#who{overflow-wrap:anywhere;color:var(--muted)}input[type=text]{flex:1;min-width:0}
dialog::backdrop{background:#000b}dialog h2{font-size:18px;overflow-wrap:anywhere}dialog button{margin-top:10px}
@media(max-width:500px){main{padding-top:7vh}form{flex-direction:column}button,select,input{min-height:44px}}
</style></head><body><main>
<h1>Wurlitzer</h1>
<form id="login" hidden><input id="name" type="text" maxlength="40" required autocomplete="username" autocapitalize="none">
<button id="login-submit" type="submit"></button></form>
<p id="login-note" class="message" hidden></p>
<div id="app" hidden>
<div id="account" class="actions" hidden><span id="who"></span><button id="logout" type="button"></button></div>
<form id="search"><input id="query" type="search" maxlength="100" required aria-label="Search">
<button id="submit" type="submit"></button></form>
<div class="actions"><button id="selected" type="button"></button></div>
</div>
<p id="status" class="message" role="status" aria-live="polite"></p>
<div id="results"></div><button id="more" hidden></button>
</main><dialog id="player"><h2 id="player-title"></h2><video id="video" controls playsinline preload="metadata"></video>
<p id="video-status" class="message" role="status"></p><button id="close" type="button"></button></dialog>
<script>
(() => {
  const de = (navigator.language || '').toLowerCase().startsWith('de');
  document.documentElement.lang = de ? 'de' : 'en';
  const tr = (a,b) => de ? a : b;
  const compatibility=tr(
    'Ausschlüsse benötigen auf allen Knoten Version 11.5 oder neuer. Ältere Versionen und Rollbacks wenden sie nicht an.',
    'Exclusions require version 11.5 or newer on every node. Older versions and rollbacks do not enforce them.');
  const $ = id => document.getElementById(id);
  const form=$('search'), input=$('query'), status=$('status'), results=$('results'), more=$('more');
  const dialog=$('player'), video=$('video'), videoStatus=$('video-status');
  const seen=new Set(); let query='', offset=0, generation=0, playing=null, syncGeneration=0, showingSelected=false, disclosureId=0;
  let account=null;
  input.placeholder=tr('Filme und Serien suchen','Search movies and series');
  input.setAttribute('aria-label',input.placeholder);
  $('submit').textContent=tr('Suchen','Search');
  $('more').textContent=tr('Weitere Ergebnisse','More results');
  $('close').textContent=tr('Schließen','Close');
  $('name').placeholder=tr('Benutzername','User name');
  $('name').setAttribute('aria-label',$('name').placeholder);
  $('login-submit').textContent=tr('Anmelden','Sign in');
  $('logout').textContent=tr('Abmelden','Sign out');
  $('login-note').textContent=tr(
    'Anmeldung nur mit Namen, ohne Passwort. Sie trennt die Listen, schützt aber nicht davor, dass jemand im Netz einen anderen Namen verwendet.',
    'Sign-in by name only, without a password. It keeps lists apart but does not stop anyone on the network from using another name.');
  function showLogin(message) {
    account=null;generation++;syncGeneration++;seen.clear();offset=0;query='';input.value='';
    if(dialog.open)dialog.close();
    results.replaceChildren();more.hidden=true;status.textContent=message||'';
    $('app').hidden=true;$('login').hidden=false;$('login-note').hidden=false;$('name').focus();
  }
  function showApp(user) {
    account=user;
    $('login').hidden=true;$('login-note').hidden=true;$('app').hidden=false;$('account').hidden=!user;
    if(user)$('who').textContent=tr('Angemeldet: ','Signed in: ')+user.name+
      (user.provider_name ? ' · '+user.provider_name : '');
    $('selected').textContent=user ? tr('Meine Filme und Serien verwalten','Manage my movies and series') :
      tr('Gemeinsame Auswahl verwalten','Manage shared selection');
    status.textContent='';input.focus();
  }
  async function start() {
    try {
      const data=await request('/api/session');
      if(data.login_required && !data.user)showLogin();else showApp(data.user);
    } catch(error) { status.textContent=error.message; }
  }
  function button(text, fn) { const b=document.createElement('button'); b.type='button'; b.textContent=text; b.addEventListener('click',fn); return b; }
  function disclosure(root, load) {
    const details=document.createElement('div');details.className='details';details.hidden=true;
    details.id='series-details-'+(++disclosureId);
    const label=tr('Seriendetails','Series details');
    const toggle=button('▶ '+label,async()=>{
      const opening=details.hidden;
      details.hidden=!opening;toggle.textContent=(opening?'▼ ':'▶ ')+label;
      toggle.setAttribute('aria-expanded',String(opening));
      details.replaceChildren();
      if(!opening)return;
      toggle.disabled=true;
      try {await load(details);}
      catch(error){status.textContent=error.message;}
      finally{toggle.disabled=false;}
    });
    toggle.className='disclosure';toggle.setAttribute('aria-expanded','false');
    toggle.setAttribute('aria-controls',details.id);root.append(toggle,details);
  }
  function episodeList(root, episodes, actions) {
    const list=document.createElement('ul');list.className='episodes';
    list.setAttribute('aria-label',tr('Folgen','Episodes'));
    let offset=0;
    const more=button(tr('Weitere Folgen','More episodes'),append);
    function append(){
      for(const ep of episodes.slice(offset,offset+50)){
        const row=document.createElement('li');row.className='episode';
        const title=document.createElement('p');title.textContent='S'+ep.season+' E'+ep.episode+' · '+ep.name;
        const controls=document.createElement('div');controls.className='actions';
        controls.append(...actions(ep));row.append(title,controls);list.append(row);
      }
      offset+=50;more.hidden=offset>=episodes.length;
    }
    root.append(list,more);append();
  }
  function watchedEpisode(item, episodes) {
    return episodes.find(ep=>seen.has(item.provider_id+':'+item.kind+':'+item.id+':'+ep.id));
  }
  async function request(url, options) {
    const response=await fetch(url,options), data=await response.json();
    if (response.status===401 && data.login) {
      showLogin(account ? tr('Bitte erneut anmelden.','Please sign in again.') : '');
      throw new Error(tr('Bitte anmelden.','Please sign in.'));
    }
    if (!response.ok || !data.ok) throw new Error(data.error || tr('Anfrage fehlgeschlagen','Request failed'));
    return data;
  }
  function stopVideo() { video.pause(); video.removeAttribute('src'); video.load(); playing=null; }
  $('close').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',stopVideo);
  video.addEventListener('playing',()=>{videoStatus.textContent=tr('Vorschau wird abgespielt','Preview is playing');});
  video.addEventListener('timeupdate',()=>{if(playing && video.currentTime>=1)seen.add(playing);});
  video.addEventListener('error',()=>{videoStatus.textContent=tr('Vorschau nicht abspielbar. Du kannst trotzdem nach Bestätigung hinzufügen.','Preview cannot be played. You can still add after confirmation.');});
  function play(item, episode) {
    stopVideo();
    const params=new URLSearchParams({provider:item.provider_id,id:episode ? episode.id : item.id,
      kind:episode ? 'episode' : 'movie'});
    if(episode) params.set('series',item.id);
    playing=item.provider_id+':'+item.kind+':'+item.id+(episode?':'+episode.id:'');
    $('player-title').textContent=item.name+(episode?' · '+episode.name:'');
    videoStatus.textContent=tr('Vorschau wird geladen …','Loading preview …');
    video.src='/preview?'+params;
    if(!dialog.open) dialog.showModal();
    video.play().catch(()=>{});
  }
  async function watchSync(since, run) {
    for(let tries=0; tries<30 && run===syncGeneration; tries++) {
      await new Promise(resolve=>setTimeout(resolve,3000));
      if(run!==syncGeneration)return;
      try {
        const data=await request('/api/sync?'+new URLSearchParams({since:String(since)}));
        if(run!==syncGeneration)return;
        if(data.sync!=='pending') {
          status.textContent=tr('Gespeichert. Jellyfin-Abgleich ist nicht verfügbar.',
                                'Saved. Jellyfin sync is unavailable.');
          return;
        }
        if(typeof data.last_operation_ok==='boolean') {
          status.textContent=data.last_operation_ok ?
            tr('Gespeichert. Letzter Jellyfin-Abgleich angestoßen oder abgeschlossen; Sichtbarkeit nicht bestätigt.',
               'Saved. Latest Jellyfin sync started or completed; visibility is not confirmed.') :
            tr('Gespeichert. Letzter Jellyfin-Abgleich fehlgeschlagen; bitte Einstellungen prüfen.',
               'Saved. Latest Jellyfin sync failed; check the settings.');
          return;
        }
      } catch(error) {
        if(run!==syncGeneration)return;
        status.textContent=tr('Gespeichert. Status des Jellyfin-Abgleichs nicht abrufbar.',
                              'Saved. Jellyfin sync status is unavailable.');
        return;
      }
    }
    if(run===syncGeneration)status.textContent=tr('Gespeichert. Noch kein Ergebnis des Jellyfin-Abgleichs bestätigt.',
                                                'Saved. No Jellyfin sync result has been confirmed yet.');
  }
  async function add(item, mode, seasons, episode, episodeIds) {
    const key=item.provider_id+':'+item.kind+':'+item.id+(episode?':'+episode.id:'');
    if(!seen.has(key) && !window.confirm(tr('Du hast die Vorschau nicht angesehen. Trotzdem hinzufügen?',
      'You have not watched the preview. Add anyway?'))) return;
    const payload={provider_id:item.provider_id,id:item.id,kind:item.kind};
    if(item.kind==='series'){payload.mode=mode;payload.seasons=seasons;payload.episodes=episodeIds||[];}
    syncGeneration++;status.textContent=tr('Wird gespeichert …','Saving …');
    try {
      const data=await request('/api/add',{method:'POST',headers:{'Content-Type':'application/json','X-Wurlitzer':'1'},body:JSON.stringify(payload)});
      syncFeedback(data);
    } catch(error) { status.textContent=error.message; }
  }
  function syncFeedback(data) {
      const run=++syncGeneration;
      status.textContent=data.sync==='pending' ?
        tr('Gespeichert. Jellyfin-Abgleich vorgemerkt; Sichtbarkeit noch nicht bestätigt.',
           'Saved. Jellyfin sync is pending; visibility is not yet confirmed.') :
        data.sync==='library_missing' ?
        tr('Gespeichert. Deine Jellyfin-Bibliotheken sind noch nicht eingerichtet; bitte den Administrator fragen.',
           'Saved. Your Jellyfin libraries are not set up yet; please ask the administrator.') :
        data.sync==='gateway_disabled' ?
        tr('Gespeichert. Xtream-Gateway ist nicht aktiviert; Jellyfin kann den Titel nicht importieren.',
           'Saved. The Xtream gateway is disabled; Jellyfin cannot import the item.') :
        tr('Gespeichert. Jellyfin-Abgleich nicht eingerichtet oder nicht verfügbar.',
           'Saved. Jellyfin sync is not configured or unavailable.');
      if(data.sync==='pending')watchSync(data.since,run);
  }
  async function remove(item, scope, target, revision, label) {
    if(!window.confirm(item.name+' ('+item.provider_name+')\n\n'+
      (label ? label+'\n\n' : '')+
      (item.kind==='series' && scope!=='series' ? compatibility+'\n\n' : '')+
      (account ? tr('Aus deiner Liste entfernen? Andere Benutzer sind nicht betroffen.',
        'Remove from your list? Other users are not affected.') :
      tr('Aus der gemeinsamen Auswahl entfernen? Das betrifft alle Benutzer sowie Jellyfin und Plex.',
      'Remove from the shared selection? This affects all users, Jellyfin and Plex.'))))return;
    syncGeneration++;status.textContent=tr('Wird gespeichert …','Saving …');
    try {
      const data=await request('/api/remove',{method:'POST',headers:{'Content-Type':'application/json','X-Wurlitzer':'1'},
        body:JSON.stringify({provider_id:item.provider_id,id:item.id,kind:item.kind,scope,target,revision})});
      generation++;offset=0;await selected(false);syncFeedback(data);
    } catch(error) { status.textContent=error.message; }
  }
  function selectedRow(item) {
    const root=document.createElement('article');root.className='result';
    const title=document.createElement('h2');title.textContent=item.name;
    const detail=document.createElement('p');detail.className='message';
    detail.textContent=item.kind==='movies' ? tr('Film','Movie') :
      item.mode==='all' ? tr('Ganze Serie','Whole series') :
      tr('Ausgewählte Staffeln/Folgen','Selected seasons/episodes')+
        (item.seasons.length ? ': '+item.seasons.join(', ') : '');
    detail.textContent+=' · '+item.provider_name;
    root.append(title,detail);
    if(item.kind==='movies')root.append(button(tr('Entfernen','Remove'),()=>remove(item)));
    else disclosure(root,async details=>{
      const d=await request('/api/series?'+new URLSearchParams({provider:item.provider_id,id:item.id,managed:'1'}));
      const hint=document.createElement('p');hint.className='message';
      hint.textContent=tr(
        'Eine entfernte Folge bleibt ausgeschlossen; andere Auswahlen und Abonnements bleiben erhalten. Eine entfernte Staffel enthält auch künftig keine neuen Folgen. Erneutes Hinzufügen hebt die entsprechende Ausnahme auf. ',
        'A removed episode stays excluded; other selections and subscriptions are kept. A removed season also excludes its future episodes. Adding again clears the corresponding exclusion. ')+compatibility;
      details.append(hint,button(tr('Ganze Serie entfernen','Remove whole series'),()=>remove(
        item,'series',null,d.revision,tr('Ganze Serie und alle zukünftigen Folgen.','Whole series and all future episodes.'))));
      for(const season of d.seasons){
        const selected=season.episodes.filter(ep=>ep.selected);
        if(!selected.length && !d.selected_seasons.includes(season.number))continue;
        const section=document.createElement('details');section.className='season';
        const summary=document.createElement('summary');summary.textContent=tr('Staffel','Season')+' '+season.number;
        section.append(summary,button(tr('Staffel entfernen','Remove season'),()=>remove(
          item,'season',season.number,d.revision,
          tr('Staffel','Season')+' '+season.number+tr(' inklusive zukünftiger Folgen.',' including future episodes.'))));
        if(selected.length){
          episodeList(section,selected,ep=>[button(tr('Folge entfernen','Remove episode'),()=>{
            remove(item,'episode',ep.id,d.revision,'S'+ep.season+' E'+ep.episode+' · '+ep.name+
              tr('\nAndere Auswahlen und Abonnements bleiben erhalten.',
                 '\nOther selections and future-episode subscriptions are kept.'));
          })]);
        }
        details.append(section);
      }
    });
    results.append(root);
  }
  async function selected(append) {
    const current=generation;
    status.textContent=account ? tr('Deine Liste wird geladen …','Loading your list …') :
      tr('Gemeinsame Auswahl wird geladen …','Loading shared selection …');more.disabled=true;
    try {
      const data=await request('/api/selected?'+new URLSearchParams({offset:String(offset)}));
      if(current!==generation)return;
      if(!append)results.replaceChildren();
      data.items.forEach(selectedRow);offset+=data.items.length;more.hidden=!data.more;
      status.textContent=data.truncated ? tr('Weitere Titel sind in der IPTV-Verwaltung verfügbar.',
        'More titles are available in IPTV management.') :
        account ? (offset ? tr('Nur deine Filme und Serien.','Only your movies and series.') :
          tr('Deine Liste ist leer.','Your list is empty.')) :
        offset ? tr('Gemeinsame Auswahl: Änderungen betreffen alle Benutzer.','Shared selection: changes affect all users.') :
          tr('Die gemeinsame Auswahl ist leer.','The shared selection is empty.');
    } catch(error) { if(current===generation)status.textContent=error.message; }
    finally {if(current===generation)more.disabled=false;}
  }
  function row(item) {
    const root=document.createElement('article');root.className='result';
    const title=document.createElement('h2');title.textContent=item.name;
    const actions=document.createElement('div');actions.className='actions';
    root.append(title,actions);
    if(item.kind==='movies') {
      actions.append(button(tr('Vorschau','Preview'),()=>play(item,null)),
        button(tr('Hinzufügen','Add'),()=>add(item)));
    } else {
      disclosure(root,async details=>{
          const d=await request('/api/series?'+new URLSearchParams({provider:item.provider_id,id:item.id}));
          const options=d.seasons.flatMap(season=>season.episodes.filter(ep=>ep.extension));
          const hint=document.createElement('p');hint.className='message';
          hint.textContent=tr(
            'Ganze Serien und gewählte Staffeln enthalten auch zukünftige Folgen. Erneutes Hinzufügen hebt die Ausnahmen dieser Folge, Staffel bzw. ganzen Serie auf; andere Auswahlen bleiben erhalten.',
            'Whole series and selected seasons include future episodes. Adding again clears exceptions for that episode, season or whole series; other selections are kept.');
          details.append(hint);
          const seasonBoxes=[];
          for(const season of d.seasons){
            const section=document.createElement('details');section.className='season';
            const summary=document.createElement('summary');summary.textContent=tr('Staffel','Season')+' '+season.number;
            section.append(summary);
            const l=document.createElement('label'), check=document.createElement('input');check.type='checkbox';
            l.append(check,document.createTextNode(' '+tr('Staffel','Season')+' '+season.number));
            section.append(l);seasonBoxes.push([check,season.number]);
            episodeList(section,season.episodes.filter(ep=>ep.extension),ep=>[
              button(tr('Vorschau','Preview'),()=>play(item,ep)),
              button(tr('Folge hinzufügen','Add episode'),()=>add(item,'custom',[],ep,[ep.id]))
            ]);
            details.append(section);
          }
          details.append(button(tr('Gewählte Staffeln hinzufügen','Add selected seasons'),()=>{
            const selected=seasonBoxes.filter(([check])=>check.checked).map(([,number])=>number);
            if(!selected.length){status.textContent=tr('Bitte mindestens eine Staffel auswählen.','Select at least one season.');return;}
            add(item,'custom',selected,watchedEpisode(item,options.filter(ep=>selected.includes(ep.season))));
          }),button(tr('Ganze Serie hinzufügen','Add whole series'),()=>add(item,'all',[],watchedEpisode(item,options))));
      });
    }
    results.append(root);
  }
  async function search(append) {
    const current=generation;
    status.textContent=tr('Suche läuft …','Searching …');more.disabled=true;
    try {
      const data=await request('/api/search?'+new URLSearchParams({q:query,offset:String(offset)}));
      if(current!==generation)return;
      if(!append)results.replaceChildren();
      data.items.forEach(row);offset+=data.items.length;more.hidden=!data.more;
      status.textContent=data.truncated ? tr('Weitere Treffer vorhanden; bitte die Suche eingrenzen.',
        'More results exist; please narrow your search.') :
        offset ? '' : tr('Keine Ergebnisse.','No results.');
    } catch(error){if(current===generation)status.textContent=error.message;}
    finally {if(current===generation)more.disabled=false;}
  }
  form.addEventListener('submit',event=>{event.preventDefault();query=input.value.trim();if(!query)return;
    showingSelected=false;generation++;offset=0;results.replaceChildren();more.hidden=true;search(false);});
  $('selected').addEventListener('click',()=>{showingSelected=true;generation++;offset=0;
    results.replaceChildren();more.hidden=true;selected(false);});
  more.addEventListener('click',()=>showingSelected ? selected(true) : search(true));
  async function post(url, body) {
    return request(url,{method:'POST',headers:{'Content-Type':'application/json','X-Wurlitzer':'1'},body:JSON.stringify(body)});
  }
  $('login').addEventListener('submit',async event=>{
    event.preventDefault();
    const name=$('name').value.trim();if(!name)return;
    try {
      await post('/api/login',{name});$('name').value='';await start();
    } catch(error) { status.textContent=error.message; }
  });
  $('logout').addEventListener('click',async()=>{
    try { await post('/api/logout',{});showLogin(tr('Abgemeldet.','Signed out.')); }
    catch(error) { status.textContent=error.message; }
  });
  start();
})();
</script></body></html>"""
