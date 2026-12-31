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
.result{border:1px solid var(--border);background:var(--surface);border-radius:12px;padding:16px;margin:12px 0}
.result h2{font-size:17px;margin:0 0 12px;overflow-wrap:anywhere}.actions{display:flex;gap:8px;flex-wrap:wrap}
.details{margin-top:12px}.details label{display:block;margin:10px 0}.details select{width:100%}
.message{color:var(--muted);line-height:1.5;margin:18px 0}.message:empty{display:none}
video{width:100%;max-height:65vh;background:#000}dialog{background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:12px;width:min(760px,95vw)}
dialog::backdrop{background:#000b}dialog h2{font-size:18px;overflow-wrap:anywhere}dialog button{margin-top:10px}
@media(max-width:500px){main{padding-top:7vh}form{flex-direction:column}button,select,input{min-height:44px}}
</style></head><body><main>
<h1>Wurlitzer</h1>
<form id="search"><input id="query" type="search" maxlength="100" required autofocus aria-label="Search">
<button id="submit" type="submit"></button></form>
<div class="actions"><button id="selected" type="button"></button></div>
<p id="status" class="message" role="status" aria-live="polite"></p>
<div id="results"></div><button id="more" hidden></button>
</main><dialog id="player"><h2 id="player-title"></h2><video id="video" controls playsinline preload="metadata"></video>
<p id="video-status" class="message" role="status"></p><button id="close" type="button"></button></dialog>
<script>
(() => {
  const de = (navigator.language || '').toLowerCase().startsWith('de');
  document.documentElement.lang = de ? 'de' : 'en';
  const tr = (a,b) => de ? a : b;
  const $ = id => document.getElementById(id);
  const form=$('search'), input=$('query'), status=$('status'), results=$('results'), more=$('more');
  const dialog=$('player'), video=$('video'), videoStatus=$('video-status');
  const seen=new Set(); let query='', offset=0, generation=0, playing=null, syncGeneration=0, showingSelected=false;
  input.placeholder=tr('Filme und Serien suchen','Search movies and series');
  input.setAttribute('aria-label',input.placeholder);
  $('submit').textContent=tr('Suchen','Search');
  $('more').textContent=tr('Weitere Ergebnisse','More results');
  $('selected').textContent=tr('Gemeinsame Auswahl verwalten','Manage shared selection');
  $('close').textContent=tr('Schließen','Close');
  function button(text, fn) { const b=document.createElement('button'); b.type='button'; b.textContent=text; b.addEventListener('click',fn); return b; }
  async function request(url, options) {
    const response=await fetch(url,options), data=await response.json();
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
        data.sync==='gateway_disabled' ?
        tr('Gespeichert. Xtream-Gateway ist nicht aktiviert; Jellyfin kann den Titel nicht importieren.',
           'Saved. The Xtream gateway is disabled; Jellyfin cannot import the item.') :
        tr('Gespeichert. Jellyfin-Abgleich nicht eingerichtet oder nicht verfügbar.',
           'Saved. Jellyfin sync is not configured or unavailable.');
      if(data.sync==='pending')watchSync(data.since,run);
  }
  async function remove(item) {
    if(!window.confirm(item.name+' ('+item.provider_name+')\n\n'+
      tr('Aus der gemeinsamen Auswahl entfernen? Das betrifft alle Benutzer sowie Jellyfin und Plex.',
      'Remove from the shared selection? This affects all users, Jellyfin and Plex.')))return;
    try {
      const data=await request('/api/remove',{method:'POST',headers:{'Content-Type':'application/json','X-Wurlitzer':'1'},
        body:JSON.stringify({provider_id:item.provider_id,id:item.id,kind:item.kind})});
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
    root.append(title,detail,button(tr('Entfernen','Remove'),()=>remove(item)));
    results.append(root);
  }
  async function selected(append) {
    const current=generation;
    status.textContent=tr('Gemeinsame Auswahl wird geladen …','Loading shared selection …');more.disabled=true;
    try {
      const data=await request('/api/selected?'+new URLSearchParams({offset:String(offset)}));
      if(current!==generation)return;
      if(!append)results.replaceChildren();
      data.items.forEach(selectedRow);offset+=data.items.length;more.hidden=!data.more;
      status.textContent=data.truncated ? tr('Weitere Titel sind in der IPTV-Verwaltung verfügbar.',
        'More titles are available in IPTV management.') :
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
      const details=document.createElement('div');details.className='details';root.append(details);
      actions.append(button(tr('Auswählen','Choose'),async()=>{
        if(details.childElementCount){details.replaceChildren();return;}
        try {
          const d=await request('/api/series?'+new URLSearchParams({provider:item.provider_id,id:item.id}));
          const label=document.createElement('label');label.textContent=tr('Folge für Vorschau oder Auswahl','Episode to preview or select');
          const episodes=document.createElement('select'), options=[];
          for(const season of d.seasons) for(const ep of season.episodes) if(ep.extension){
            const option=document.createElement('option');option.value=String(options.length);
            option.textContent='S'+ep.season+' E'+ep.episode+' · '+ep.name;episodes.append(option);options.push(ep);
          }
          label.append(episodes);details.append(label);
          const preview=button(tr('Vorschau','Preview'),()=>{if(options.length)play(item,options[Number(episodes.value)]);});
          preview.disabled=!options.length;details.append(preview);
          const addEpisode=button(tr('Gewählte Folge hinzufügen','Add selected episode'),()=>{
            const episode=options[Number(episodes.value)];
            if(episode)add(item,'custom',[],episode,[episode.id]);
          });
          addEpisode.disabled=!options.length;details.append(addEpisode);
          const hint=document.createElement('p');hint.className='message';
          hint.textContent=tr('Ganze Serien und gewählte Staffeln enthalten auch zukünftige Folgen. Bereits ausgewählte Titel bleiben erhalten.',
            'Whole series and selected seasons include future episodes. Existing selections are kept.');
          details.append(hint);
          const seasonBoxes=[];
          for(const season of d.seasons){
            const l=document.createElement('label'), check=document.createElement('input');check.type='checkbox';
            l.append(check,document.createTextNode(' '+tr('Staffel','Season')+' '+season.number));
            details.append(l);seasonBoxes.push([check,season.number]);
          }
          details.append(button(tr('Gewählte Staffeln hinzufügen','Add selected seasons'),()=>{
            const selected=seasonBoxes.filter(([check])=>check.checked).map(([,number])=>number);
            if(!selected.length){status.textContent=tr('Bitte mindestens eine Staffel auswählen.','Select at least one season.');return;}
            add(item,'custom',selected,options[Number(episodes.value)]);
          }),button(tr('Ganze Serie hinzufügen','Add whole series'),()=>add(item,'all',[],options[Number(episodes.value)])));
        } catch(error){status.textContent=error.message;}
      }));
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
})();
</script></body></html>"""
