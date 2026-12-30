"""Client-side controller for the media workspace."""

MEDIA_JS = r"""
Object.assign(I18N.en, {
 'media.theme':'Theme','media.all':'All channels','media.bouquet':'Bouquet','media.bouquets':'Bouquets',
 'media.add':'Add channel','media.edit_bouquets':'Edit bouquets','media.previous':'Previous','media.next':'Next',
 'media.back':'Back to channels','media.general':'General','media.metadata':'Logo & EPG','media.exports':'Exports',
 'media.name':'Name','media.number':'Channel number','media.add_source':'Add source','media.merge':'Merge channels',
 'media.logo':'Logo','media.epg_mode':'EPG source','media.auto':'Automatic','media.online':'Online',
 'media.feed':'Feed','media.epg_search':'Find EPG channel','media.epg_choice':'Selected EPG channel',
 'media.epg_fixed':'An explicit selection is not replaced automatically. Cached data may be stale or unavailable.',
 'media.exports_hint':'Bouquet permissions also apply to these channel permissions.',
 'media.remove':'Remove channel','media.source_hint':'Provider and delivery settings remain in the existing editor. Receiver configuration remains in Settings.',
 'media.provider_settings':'Provider & delivery settings','media.receiver_settings':'Receiver settings',
 'media.delivery_hint':'Direct delivery cannot observe provider failures or stream duration, or control failover after redirect. Proxy delivery retains control.',
 'media.feeds':'Online EPG feeds','media.add_feed':'Add feed','media.pick_source':'Choose a source',
 'media.picker_hint':'Browse favorites or choose a provider and bouquet. Search covers all sources.',
 'media.picker_source':'Source / provider','media.favorite_sat':'Favorites · SAT','media.favorite_iptv':'Favorites · IPTV',
 'media.sat_bouquets':'SAT bouquets','media.new_bouquet':'New bouquet',
 'media.merge_hint':'The open channel remains the target. Review the other channel before merging.',
 'media.unsaved':'Discard unsaved changes?','media.loading':'Loading…','media.error':'Request failed',
 'media.empty':'No channels','media.count':'sources','media.none':'None / automatic','media.saved':'Saved',
 'media.remove_confirm':'Remove this channel?','media.remove_source':'Remove source','media.last_source':'At least one source is required.',
 'media.conflict':'Export conflicts: {fields}. Keep the target channel’s export flags and merge?',
 'media.merge_confirm':'Merge this channel into the selected target? Check sources, bouquets, exports and metadata shown here.',
 'media.created':'Channel created','media.invalid':'Please complete the required fields.','media.no_results':'No results',
 'media.delete':'Delete','media.up':'Move up','media.down':'Move down','media.feed_name':'Feed name',
 'media.feed_url':'Feed URL','media.feed_id':'Feed ID','media.stale':'Data changed elsewhere. Reload before saving.',
 'media.refresh_feed':'Refresh feed cache','media.receiver':'Receiver','media.source_fixed':'The primary source preserves the channel identity and cannot be removed.',
 'media.missing_feed':'Selected online EPG feed is not configured on this node.',
 'media.target':'Target channel',
 'media.permission_conflict':'Cannot change this permission without changing exports in another bouquet:',
 'media.sim_profile':'Profile','media.sim_ip':'Client IP','media.sim_channel':'Channel ID',
 'media.policy':'Policy','media.allowed':'Allowed types','media.order':'Preferred source order',
 'media.add_policy':'Add policy','media.add_group':'Add source group','media.simulate':'Simulate',
 'media.profile_mapping':'Profile policies','media.site_mapping':'Site policies',
 'media.profile_edit':'Edit device profiles',
 'media.rule_hint':'Hard profile permissions are applied before site ordering.',
 'media.type':'Type','media.site':'Site','media.node':'Node','media.provider':'Provider',
 'media.policy_id':'Policy ID','media.policy_name':'Policy name','media.default':'Default',
 'media.source_summary':'Sources','media.bouquet_summary':'Bouquets','media.export_summary':'Exports',
 'media.metadata_summary':'Metadata','media.invalid_rule':'Policy IDs and names are required and must be unique.',
 'media.site_optional':'Any site','media.node_optional':'Any node','media.provider_optional':'Any provider',
 'media.no_simulation':'No candidates','media.filter_all':'All','media.legacy_all':'This legacy bouquet exports all channels to Jellyfin. Editing individual permissions requires a separate migration.',
});
Object.assign(I18N.de, {
 'media.theme':'Design','media.all':'Alle Sender','media.bouquet':'Bouquet','media.bouquets':'Bouquets',
 'media.add':'Sender hinzufügen','media.edit_bouquets':'Bouquets bearbeiten','media.previous':'Zurück','media.next':'Weiter',
 'media.back':'Zur Senderliste','media.general':'Allgemein','media.metadata':'Logo & EPG','media.exports':'Freigaben',
 'media.name':'Name','media.number':'Sendernummer','media.add_source':'Quelle hinzufügen','media.merge':'Sender zusammenführen',
 'media.logo':'Logo','media.epg_mode':'EPG-Quelle','media.auto':'Automatisch','media.online':'Online',
 'media.feed':'Feed','media.epg_search':'EPG-Sender suchen','media.epg_choice':'Gewählter EPG-Sender',
 'media.epg_fixed':'Eine explizite Auswahl wird nicht automatisch ersetzt. Cache-Daten können veraltet sein oder fehlen.',
 'media.exports_hint':'Zusätzlich gelten die Freigaben des Bouquets.',
 'media.remove':'Sender entfernen','media.source_hint':'Anbieter und Zustellung bleiben im bestehenden Editor. Receiver werden weiterhin unter Einstellungen verwaltet.',
 'media.provider_settings':'Anbieter & Zustellung','media.receiver_settings':'Receiver-Einstellungen',
 'media.delivery_hint':'Bei direkter Zustellung sind Providerfehler und Streamdauer nicht sichtbar; nach dem Redirect ist kein Failover steuerbar. Der Proxy behält die Kontrolle.',
 'media.feeds':'Online-EPG-Feeds','media.add_feed':'Feed hinzufügen','media.pick_source':'Quelle auswählen',
 'media.picker_hint':'Favoriten oder Provider und Bouquet wählen. Die Suche umfasst alle Quellen.',
 'media.picker_source':'Quelle / Anbieter','media.favorite_sat':'Favoriten · SAT','media.favorite_iptv':'Favoriten · IPTV',
 'media.sat_bouquets':'SAT-Bouquets','media.new_bouquet':'Neues Bouquet',
 'media.merge_hint':'Der geöffnete Sender bleibt das Ziel. Den anderen Sender vor dem Zusammenführen prüfen.',
 'media.unsaved':'Ungespeicherte Änderungen verwerfen?','media.loading':'Laden…','media.error':'Anfrage fehlgeschlagen',
 'media.empty':'Keine Sender','media.count':'Quellen','media.none':'Keine / automatisch','media.saved':'Gespeichert',
 'media.remove_confirm':'Diesen Sender entfernen?','media.remove_source':'Quelle entfernen','media.last_source':'Mindestens eine Quelle ist erforderlich.',
 'media.conflict':'Freigabekonflikte: {fields}. Freigaben des Ziels behalten und zusammenführen?',
 'media.merge_confirm':'Diesen Sender mit dem Ziel zusammenführen? Quellen, Bouquets, Freigaben und Metadaten hier prüfen.',
 'media.created':'Sender erstellt','media.invalid':'Bitte die erforderlichen Felder ausfüllen.','media.no_results':'Keine Ergebnisse',
 'media.delete':'Löschen','media.up':'Nach oben','media.down':'Nach unten','media.feed_name':'Feedname',
 'media.feed_url':'Feed-URL','media.feed_id':'Feed-ID','media.stale':'Daten wurden anderweitig geändert. Vor dem Speichern neu laden.',
 'media.refresh_feed':'Feed-Cache aktualisieren','media.receiver':'Receiver','media.source_fixed':'Die primäre Quelle erhält die Senderidentität und kann nicht entfernt werden.',
 'media.missing_feed':'Der gewählte Online-EPG-Feed ist auf diesem Knoten nicht eingerichtet.',
 'media.target':'Zielsender',
 'media.permission_conflict':'Diese Freigabe kann nicht geändert werden, ohne Exporte in einem anderen Bouquet zu ändern:',
 'media.sim_profile':'Profil','media.sim_ip':'Client-IP','media.sim_channel':'Sender-ID',
 'media.policy':'Regel','media.allowed':'Erlaubte Typen','media.order':'Bevorzugte Quellenreihenfolge',
 'media.add_policy':'Regel hinzufügen','media.add_group':'Quellengruppe hinzufügen','media.simulate':'Simulieren',
 'media.profile_mapping':'Profilregeln','media.site_mapping':'Standortregeln',
 'media.profile_edit':'Geräteprofile bearbeiten',
 'media.rule_hint':'Harte Profilbeschränkungen gelten vor der Standortreihenfolge.',
 'media.type':'Typ','media.site':'Standort','media.node':'Knoten','media.provider':'Anbieter',
 'media.policy_id':'Regel-ID','media.policy_name':'Regelname','media.default':'Standard',
 'media.source_summary':'Quellen','media.bouquet_summary':'Bouquets','media.export_summary':'Freigaben',
 'media.metadata_summary':'Metadaten','media.invalid_rule':'Regel-IDs und Namen müssen ausgefüllt und eindeutig sein.',
 'media.site_optional':'Jeder Standort','media.node_optional':'Jeder Knoten','media.provider_optional':'Jeder Anbieter',
 'media.no_simulation':'Keine Kandidaten','media.filter_all':'Alle','media.legacy_all':'Dieses alte Bouquet gibt alle Sender für Jellyfin frei. Einzelne Freigaben benötigen eine separate Migration.',
});
const $ = id => document.getElementById(id);
const copy = value => JSON.parse(JSON.stringify(value));
const element = (tag, cls, text) => { const e=document.createElement(tag); if(cls)e.className=cls; if(text!==undefined)e.textContent=text; return e; };
function option(select, value, label) { const o=element('option','',label); o.value=value; select.appendChild(o); }
async function request(url, options) {
 const r=await fetch(url,options); let data;
 try { data=await r.json(); } catch (_) { throw new Error(t('media.error')); }
 if(!r.ok || data.ok===false) { const e=new Error(centralError(data)||data.error||data.message||t('media.error')); e.status=r.status; e.data=data; throw e; }
 return data;
}
function post(url,data) { return request(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}); }
let channels=[], folders=[], logos=[], feeds=[], draft=null, original=null, dirty=false, jellyfinEdited=false, offset=0, more=false, listGeneration=0;
let pickerGroups=[], pickerProviders=[], pickerOffset=0, pickerMore=false, pickerMode='new', pickerGeneration=0, pickerOpenGeneration=0, mergeOffset=0, mergeMore=false;
function changed() { dirty=true; }
function canLeave() { return !dirty || confirm(t('media.unsaved')); }
window.addEventListener('beforeunload', e => { if(dirty){e.preventDefault();e.returnValue='';} });
document.querySelectorAll('a[href]').forEach(a=>a.addEventListener('click',e=>{if(dirty){if(!canLeave())e.preventDefault();else dirty=false;}}));
function switchWorkspace() {
 const hash=location.hash.slice(1);
 const page=['sources','rules'].includes(hash) ? hash : new URLSearchParams(location.search).get('tab')==='rules' ? 'rules' : 'tv';
 for(const name of ['tv','sources','rules']) $('workspace-'+name).hidden=name!==page;
 document.querySelectorAll('[data-media-tab]').forEach(a=>{
  const active=a.dataset.mediaTab===(page==='tv'?'channels':page);
  if(active)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');
  a.style.borderColor=active?'var(--accent)':'';
 });
 if(page==='sources') loadFeeds();
 if(page==='rules') loadRules();
}
let previousHash=location.hash;
window.addEventListener('hashchange',()=>{
 if(dirty && !canLeave()){history.replaceState(null,'',location.pathname+location.search+previousHash);return;}
 if(dirty){dirty=false;draft=null;$('media-detail').hidden=true;document.body.classList.remove('media-detail-open');}
 previousHash=location.hash;switchWorkspace();
});
function setDetailTab(name) {
 document.querySelectorAll('[data-detail-tab]').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.detailTab===name)));
 document.querySelectorAll('[data-detail-panel]').forEach(p=>p.hidden=p.dataset.detailPanel!==name);
}
document.querySelectorAll('[data-detail-tab]').forEach(b=>b.onclick=()=>setDetailTab(b.dataset.detailTab));
async function loadChannels() {
 const generation=++listGeneration;
 $('media-list-status').textContent=t('media.loading');
 try {
  const p=new URLSearchParams({q:$('media-query').value,bouquet:$('media-bouquet').value,offset:String(offset),limit:'25'});
  const d=await request('/api/media/channels?'+p);if(generation!==listGeneration)return; channels=d.channels||[]; more=!!d.more; folders=d.folders||[];
  const selected=$('media-bouquet').value; $('media-bouquet').replaceChildren(); option($('media-bouquet'),'',t('media.all'));
  folders.forEach(f=>option($('media-bouquet'),f.id,f.name)); $('media-bouquet').value=selected;
  $('media-list').replaceChildren();
  channels.forEach(ch=>{
   const row=element('button','btn media-row'); row.type='button';
   const box=element('span','media-logo'); const logo=logos.find(l=>l.name===(ch.logo_name||ch.name));
   if(logo && logo.url) {const img=element('img');img.alt='';img.src=logo.url;img.onerror=()=>img.remove();box.appendChild(img);}
   const info=element('span','info'); info.append(element('strong','',ch.name),element('small','',String((ch.source_bindings||[]).length||1)+' '+t('media.count')));
   if(ch.epg_status==='missing_feed')info.append(element('small','media-error',t('media.missing_feed')));
   row.append(box,info);row.onclick=()=>openDetail(ch);$('media-list').appendChild(row);
  });
  $('media-list-status').textContent=d.total ? `${offset+1}–${offset+channels.length} / ${d.total}` : t('media.empty');
  $('media-prev').disabled=offset===0; $('media-next').disabled=!more;
 } catch(e) { if(generation===listGeneration)$('media-list-status').textContent=e.message; }
}
let searchTimer;
$('media-query').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{offset=0;loadChannels();},250);};
$('media-bouquet').onchange=()=>{offset=0;loadChannels();};
$('media-prev').onclick=()=>{offset=Math.max(0,offset-25);loadChannels();};
$('media-next').onclick=()=>{if(more){offset+=25;loadChannels();}};
function openDetail(ch, tab='general') {
 if(!canLeave())return; draft=copy(ch); original=copy(ch); dirty=false;jellyfinEdited=false;
 if(!Array.isArray(draft.source_bindings)||!draft.source_bindings.length)
   draft.source_bindings=[draft.ref,...(draft.sources||[])].filter(Boolean).map(ref=>({ref}));
 $('media-detail').hidden=false;document.body.classList.add('media-detail-open');
 $('media-detail-title').textContent=draft.name; $('edit-name').value=draft.name||'';
 $('edit-number').value=draft.channel_number||'';
 $('edit-folders').replaceChildren();
 folders.forEach(f=>{ const l=element('label','media-checkbox'); const c=element('input');c.type='checkbox';c.checked=(draft.folders||['favorites']).includes(f.id);
  c.onchange=()=>{draft.folders=Array.from($('edit-folders').querySelectorAll('input:checked')).map(x=>x.value);changed();}; c.value=f.id;l.append(c,document.createTextNode(f.name));$('edit-folders').append(l); });
 $('edit-exports').replaceChildren();
 ['jellyfin','plex','enigma'].forEach(key=>{const l=element('label','media-checkbox');const c=element('input');c.type='checkbox';
  const allScope=key==='jellyfin' && folders.some(f=>(draft.folders||['favorites']).includes(f.id)&&f.jellyfin!==false&&f.jellyfin_scope==='all');
  c.checked=allScope||draft[key]!==false;
  c.onchange=()=>{draft[key]=c.checked;if(key==='jellyfin')jellyfinEdited=true;changed();}; l.append(c,document.createTextNode(key==='enigma'?'Enigma':key==='plex'?'Plex':'Jellyfin'));$('edit-exports').append(l);});
 $('edit-logo').replaceChildren();option($('edit-logo'),'',t('media.none'));
 logos.forEach(l=>option($('edit-logo'),l.name,l.name));
 if(draft.logo_name && !logos.some(l=>l.name===draft.logo_name))option($('edit-logo'),draft.logo_name,draft.logo_name);
 $('edit-logo').value=draft.logo_name||'';
 renderLogoPreview();
 const sel=draft.epg_selection||{mode:'auto'}; $('edit-epg-mode').value=sel.mode||'auto';
 populateFeedSelect(sel.feed_id); setEpgChoice(sel.ref||sel.channel_id||''); updateEpgMode(); renderBindings();
 $('media-detail-status').textContent=draft.epg_status==='missing_feed'?t('media.missing_feed'):'';setDetailTab(tab);
}
function setEpgChoice(value) { $('edit-epg-choice').replaceChildren();option($('edit-epg-choice'),value,value||t('media.none'));$('edit-epg-choice').value=value; }
function populateFeedSelect(selected) { $('edit-feed').replaceChildren();option($('edit-feed'),'',t('media.none'));feeds.forEach(f=>option($('edit-feed'),f.id,f.name));if(selected&&!feeds.some(f=>f.id===selected))option($('edit-feed'),selected,selected);$('edit-feed').value=selected||''; }
function updateEpgMode() {let mode=$('edit-epg-mode').value;$('epg-picker').hidden=mode==='auto';$('epg-feed-label').hidden=mode!=='online';$('epg-refresh').hidden=mode!=='online';}
function sourceLabel(ref) {
 if(!ref.startsWith('iptv:'))return 'SAT: '+ref;
 const id=ref.split(':')[1], provider=pickerProviders.find(p=>entryId(p)===id);
 return 'IPTV'+(provider?' · '+entryName(provider):'')+': '+ref;
}
function renderBindings() {
 $('edit-bindings').replaceChildren();
 draft.source_bindings.forEach((s,i)=>{const row=element('div','media-list-item');row.append(element('span','',sourceLabel(s.ref)+(s.node_id?' · '+t('media.node')+': '+s.node_id:'')+(s.receiver?' · '+t('media.receiver')+': '+s.receiver:'')));
  const b=element('button','btn',t('media.remove_source'));b.type='button';b.disabled=i===0;if(i===0)b.title=t('media.source_fixed');b.onclick=()=>{if(draft.source_bindings.length<=1){$('media-detail-status').textContent=t('media.last_source');return;}
   draft.source_bindings.splice(i,1);draft.sources=[...new Set(draft.source_bindings.slice(1).map(x=>x.ref).filter(ref=>ref!==draft.ref))];changed();renderBindings();};row.append(b);$('edit-bindings').append(row);});
}
$('edit-name').oninput=e=>{draft.name=e.target.value;draft.custom_name=true;changed();};
$('edit-number').oninput=e=>{draft.channel_number=e.target.value?Number(e.target.value):null;changed();};
function renderLogoPreview() {
 const box=$('edit-logo-preview');box.replaceChildren();const logo=logos.find(l=>l.name===($('edit-logo').value||draft.name));
 if(logo&&logo.url){const img=element('img');img.alt='';img.src=logo.url;img.onerror=()=>img.remove();box.append(img);}
}
$('edit-logo').onchange=e=>{draft.logo_name=e.target.value;renderLogoPreview();changed();};
$('edit-epg-mode').onchange=()=>{draft.epg_selection={mode:$('edit-epg-mode').value};setEpgChoice('');updateEpgMode();changed();};
$('edit-feed').onchange=()=>{draft.epg_selection={mode:'online',feed_id:$('edit-feed').value,channel_id:''};setEpgChoice('');changed();};
$('edit-epg-choice').onchange=()=>{const mode=$('edit-epg-mode').value;draft.epg_selection=mode==='online'?{mode,feed_id:$('edit-feed').value,channel_id:$('edit-epg-choice').value}:{mode,ref:$('edit-epg-choice').value};changed();};
$('epg-search').onclick=async()=>{try {
 const mode=$('edit-epg-mode').value; const p=new URLSearchParams({q:$('epg-query').value});
 if(mode==='iptv'){
  const value=$('edit-epg-choice').value;$('edit-epg-choice').replaceChildren();option($('edit-epg-choice'),value,value||t('media.none'));
  draft.source_bindings.filter(s=>s.ref.startsWith('iptv:') && s.ref!==value).forEach(s=>option($('edit-epg-choice'),s.ref,s.ref));return;
 }
 let url='/api/channel-media/epg-candidates?'; if(mode==='online'){p.set('feed_id',$('edit-feed').value);url='/api/channel-media/online-candidates?';} else p.set('for',draft.name||'');
 const d=await request(url+p); const value=$('edit-epg-choice').value; $('edit-epg-choice').replaceChildren();option($('edit-epg-choice'),value,value||t('media.none'));
 (d.channels||[]).forEach(ch=>{const id=mode==='online'?ch.id:ch.ref;if(id!==value)option($('edit-epg-choice'),id,ch.name);});$('edit-epg-choice').value=value;
 }catch(e){$('media-detail-status').textContent=e.message;}};
$('epg-refresh').onclick=async()=>{try{await post('/api/channel-media/online-refresh',{feed_id:$('edit-feed').value});$('epg-search').click();}catch(e){$('media-detail-status').textContent=e.message;}};
$('media-back').onclick=()=>{if(canLeave()){dirty=false;draft=null;$('media-detail').hidden=true;document.body.classList.remove('media-detail-open');}};
$('media-save').onclick=async()=>{try {
 if(!draft.name.trim()||!draft.source_bindings.length)throw Error(t('media.invalid'));
 const epg=draft.epg_selection||{mode:'auto'};
 if((['sat','iptv'].includes(epg.mode)&&!epg.ref)||(epg.mode==='online'&&(!epg.feed_id||!epg.channel_id)))throw Error(t('media.invalid'));
 const p=new URLSearchParams({q:original.name,offset:'0',limit:'100'});let d,fresh;
 do {d=await request('/api/media/channels?'+p);fresh=(d.channels||[]).find(ch=>ch.channel_id===original.channel_id);p.set('offset',String(Number(p.get('offset'))+100));}while(!fresh&&d.more);
 if(!fresh)throw Error(t('media.stale'));
 const updated=copy(fresh);
 for(const key of Object.keys(draft)) if(JSON.stringify(draft[key])!==JSON.stringify(original[key])) {
   if(JSON.stringify(fresh[key])!==JSON.stringify(original[key]) && JSON.stringify(fresh[key])!==JSON.stringify(draft[key]))throw Error(t('media.stale'));
   updated[key]=draft[key];
 }
 delete updated.epg_status;delete updated.epg_error;
 const activeTab=document.querySelector('[data-detail-tab][aria-selected="true"]').dataset.detailTab;
 const saved=await post('/api/media/channel',{channel:updated,jellyfin_edit:jellyfinEdited});dirty=false;await loadChannels();openDetail(saved.channel||updated,activeTab);showToast(t('media.saved'),'success');
 } catch(e){$('media-detail-status').textContent=e.status===409 && e.data.conflicts?
  t('media.permission_conflict')+' '+e.data.conflicts.map(c=>[c.channel_id,c.folder_id].filter(Boolean).join(' / ')).join(', '):e.message;}};
$('media-remove').onclick=async()=>{if(!confirm(t('media.remove_confirm')))return;try{await post('/api/media/channel/remove',{channel_id:draft.channel_id});dirty=false;draft=null;$('media-detail').hidden=true;document.body.classList.remove('media-detail-open');await loadChannels();}catch(e){$('media-detail-status').textContent=e.message;}};
$('media-add').onclick=()=>openPicker('new');
$('add-binding').onclick=()=>openPicker('binding');
async function openPicker(mode) {
 const generation=++pickerOpenGeneration;++pickerGeneration;
 pickerMode=mode;pickerOffset=0;pickerMore=false;pickerGroups=[];$('picker-list').replaceChildren();$('picker-status').textContent=t('media.loading');
 $('picker-query').value='';$('picker-source').replaceChildren();$('picker-group').replaceChildren();$('picker-more').disabled=true;$('picker-dialog').showModal();
 try {
  const sources=document.body.dataset.role==='sat'?['sat']:['sat','iptv'];
  const [catalog,...results]=await Promise.all([request('/api/media/rules'),...sources.map(source=>request('/api/channel-bouquets?source='+source))]);
  if(generation!==pickerOpenGeneration)return;
  pickerProviders=catalog.providers||[];fillOptions($('picker-node'),catalog.nodes,'',t('media.node_optional'));fillOptions($('picker-receiver'),catalog.receivers,'',t('media.none'));
  results.forEach(r=>pickerGroups.push(...(r.bouquets||[])));
  option($('picker-source'),'favorite:sat',t('media.favorite_sat'));
  if(sources.includes('iptv'))option($('picker-source'),'favorite:iptv',t('media.favorite_iptv'));
  option($('picker-source'),'sat',t('media.sat_bouquets'));
  if(sources.includes('iptv'))pickerProviders.forEach(p=>option($('picker-source'),'iptv:'+entryId(p),'IPTV: '+entryName(p)));
  if(draft)renderBindings();
  pickerSourceChanged();await pickerPage(true);
 }catch(e){if(generation===pickerOpenGeneration)$('picker-status').textContent=e.message;}
}
function pickerSourceChanged() {
 const source=$('picker-source').value;
 $('picker-group').replaceChildren();
 pickerGroups.forEach((g,i)=>{
  if((source==='sat' && g.source==='sat') || (source.startsWith('iptv:') && g.source==='iptv' && g.provider===source.slice(5)))
   option($('picker-group'),String(i),g.name);
 });
 $('picker-group').parentElement.hidden=source.startsWith('favorite:');
 pickerReceiverMode();
}
async function pickerPage(reset) {
 const generation=++pickerGeneration, query=$('picker-query').value.trim(), source=$('picker-source').value;
 if(reset){pickerOffset=0;pickerMore=false;$('picker-list').replaceChildren();}
 $('picker-more').disabled=true;$('picker-status').textContent=t('media.loading');
 try {
  let d;
  if(query){
   const params=new URLSearchParams({q:query,offset:String(pickerOffset)});
   if(document.body.dataset.role==='sat')params.set('source','sat');
   d=await request('/api/channel-search?'+params);
  }else if(source.startsWith('favorite:')){
   d=await request('/api/channel-favorite-sources?'+new URLSearchParams({source:source.slice(9),offset:String(pickerOffset)}));
  }else if($('picker-group').value!==''){
   d=await loadChannelPage(pickerGroups[Number($('picker-group').value)],pickerOffset);
  }else d={items:[],more:false};
  if(generation!==pickerGeneration)return;
  (d.items||[]).forEach(ch=>{const b=element('button','btn media-row'),info=element('span','info');info.append(element('strong','',ch.name),element('small','media-hint',sourceLabel(ch.ref)));b.append(info);b.type='button';b.onclick=async()=>{
   if(pickerMode==='binding') {
    const binding={ref:ch.ref,node_id:$('picker-node').value,receiver:ch.ref.startsWith('iptv:')?'':$('picker-receiver').value};
    if(!draft.source_bindings.some(s=>s.ref===binding.ref&&(s.node_id||'')===binding.node_id&&(s.receiver||'')===binding.receiver)){draft.source_bindings.push(binding);draft.sources=[...new Set(draft.source_bindings.slice(1).map(s=>s.ref).filter(ref=>ref!==draft.ref))];changed();renderBindings();}
    $('picker-dialog').close();
   }else try{
    const channel={ref:ch.ref,name:ch.name,folders:['favorites'],folder_sources:{},jellyfin:false,plex:true,enigma:true,source_bindings:[{ref:ch.ref,node_id:$('picker-node').value,receiver:ch.ref.startsWith('iptv:')?'':$('picker-receiver').value}]};
    await post('/api/media/channel',{channel});$('picker-dialog').close();offset=0;await loadChannels();showToast(t('media.created'),'success');
   }catch(e){$('picker-status').textContent=e.message;}
  };$('picker-list').append(b);});
  pickerOffset+=(d.items||[]).length;pickerMore=!!d.more;$('picker-more').disabled=!pickerMore;
  $('picker-status').textContent=pickerOffset?'':t('media.no_results');
 }catch(e){if(generation===pickerGeneration)$('picker-status').textContent=e.message;}
}
function pickerReceiverMode() {
 const source=$('picker-source').value;
 $('picker-receiver').disabled=!!$('picker-node').value || (!$('picker-query').value.trim() && (source==='favorite:iptv' || source.startsWith('iptv:')));
 if($('picker-receiver').disabled)$('picker-receiver').value='';
}
$('picker-node').onchange=pickerReceiverMode;
$('picker-source').onchange=()=>{pickerSourceChanged();pickerPage(true);};
$('picker-group').onchange=()=>{pickerReceiverMode();pickerPage(true);};
$('picker-search').onclick=()=>{pickerReceiverMode();pickerPage(true);};
$('picker-query').oninput=()=>{++pickerGeneration;pickerMore=false;$('picker-more').disabled=true;$('picker-list').replaceChildren();$('picker-status').textContent='';if(!$('picker-query').value.trim()){pickerReceiverMode();pickerPage(true);}};
$('picker-more').onclick=()=>{if(pickerMore)pickerPage(false);};$('picker-close').onclick=()=>{++pickerGeneration;++pickerOpenGeneration;$('picker-dialog').close();};
$('merge-open').onclick=()=>{if(dirty){$('media-detail-status').textContent=t('media.unsaved');return;}
 $('merge-target').replaceChildren(element('strong','',t('media.target')+': '+draft.name));
 channelSummary(draft).forEach(s=>$('merge-target').append(element('small','media-hint',s)));
 mergeOffset=0;$('merge-query').value='';$('merge-list').replaceChildren();$('merge-status').textContent='';$('merge-dialog').showModal();mergePage(true);};
function channelSummary(ch) {return [
 t('media.source_summary')+': '+(ch.source_bindings||[]).map(s=>s.ref).join(', '),
 t('media.bouquet_summary')+': '+(ch.folders||[]).join(', '),
 t('media.export_summary')+': '+['jellyfin','plex','enigma'].map(k=>k+'='+String(ch[k]!==false)).join(', '),
 t('media.metadata_summary')+': '+(ch.logo_name||'—')+' · '+JSON.stringify(ch.epg_selection||{mode:'auto'})
];}
async function mergePage(reset) {
 if(reset){mergeOffset=0;$('merge-list').replaceChildren();}
 try {
  const p=new URLSearchParams({q:$('merge-query').value,offset:String(mergeOffset),limit:'25'});
  const d=await request('/api/media/channels?'+p);
  (d.channels||[]).filter(ch=>ch.channel_id!==draft.channel_id).forEach(ch=>{
   const row=element('div','media-list-item');row.append(element('strong','',ch.name));
   channelSummary(ch).forEach(s=>row.append(element('small','media-hint',s)));
   const b=element('button','btn',t('media.merge'));b.type='button';b.onclick=()=>mergeChannel(ch.channel_id);row.append(b);$('merge-list').append(row);
  });
  mergeOffset+=(d.channels||[]).length;mergeMore=!!d.more;$('merge-more').disabled=!mergeMore;
 }catch(e){$('merge-status').textContent=e.message;}
}
async function mergeChannel(id) {
 if(!confirm(t('media.merge_confirm')))return;
 const body={target_id:draft.channel_id,source_ids:[id],confirm_conflicts:false};
 try {await post('/api/media/channel/merge',body);}
 catch(e){
  if(e.status!==409){$('merge-status').textContent=e.message;return;}
  const fields=(e.data.conflicts||[]).map(c=>(c.fields||[]).join(', ')).join('; ');
  if(!confirm(t('media.conflict').replace('{fields}',fields)))return;
  try {await post('/api/media/channel/merge',{...body,confirm_conflicts:true});}catch(err){$('merge-status').textContent=err.message;return;}
 }
 $('merge-dialog').close();draft=null;$('media-detail').hidden=true;document.body.classList.remove('media-detail-open');await loadChannels();showToast(t('media.saved'),'success');
}
$('merge-search').onclick=()=>mergePage(true);$('merge-more').onclick=()=>{if(mergeMore)mergePage(false);};$('merge-close').onclick=()=>$('merge-dialog').close();
let folderDraft=[],folderOriginal=[];
$('media-folders').onclick=async()=>{if(!canLeave())return;dirty=false;draft=null;$('media-detail').hidden=true;document.body.classList.remove('media-detail-open');
 try{folderOriginal=await request('/api/folders');folderDraft=copy(folderOriginal);$('folder-status').textContent='';renderFolders();$('folder-dialog').showModal();}catch(e){$('media-list-status').textContent=e.message;}};
function renderFolders() {
 $('folder-rows').replaceChildren();folderDraft.forEach((f,i)=>{
  const row=element('div','media-list-item');const name=element('input');name.value=f.name;name.maxLength=100;name.setAttribute('aria-label',t('media.name'));name.oninput=()=>{f.name=name.value;changed();};row.append(name);
  const actions=element('div','media-actions');
  ['jellyfin','plex','enigma'].forEach(k=>{const l=element('label','media-checkbox');const c=element('input');c.type='checkbox';c.checked=f[k]!==false;c.onchange=()=>{f[k]=c.checked;changed();};l.append(c,document.createTextNode(k));actions.append(l);});
  [-1,1].forEach(step=>{const b=element('button','btn',step<0?'↑':'↓');b.setAttribute('aria-label',t(step<0?'media.up':'media.down')+': '+f.name);b.disabled=i+step<0||i+step>=folderDraft.length;b.onclick=()=>{[folderDraft[i],folderDraft[i+step]]=[folderDraft[i+step],folderDraft[i]];changed();renderFolders();};actions.append(b);});
  const del=element('button','btn',t('media.delete'));del.disabled=f.id==='favorites';del.onclick=()=>{if(confirm(t('folders.delete_confirm').replace('{name}',f.name))){folderDraft.splice(i,1);changed();renderFolders();}};actions.append(del);row.append(actions);$('folder-rows').append(row);
 });
}
$('folder-add').onclick=()=>{const name=$('folder-name').value.trim();if(!name){$('folder-status').textContent=t('media.invalid');return;}
 folderDraft.push({id:'folder-'+Date.now().toString(36),name,jellyfin:false,plex:false,enigma:false,jellyfin_scope:'selected'});$('folder-name').value='';changed();renderFolders();};
$('folder-save').onclick=async()=>{try{const fresh=await request('/api/folders');if(JSON.stringify(fresh)!==JSON.stringify(folderOriginal))throw Error(t('media.stale'));
 await post('/api/folders',folderDraft.map((f,i)=>({...f,position:i})));dirty=false;$('folder-dialog').close();await loadChannels();}catch(e){$('folder-status').textContent=e.message;}};
$('folder-close').onclick=()=>{if(canLeave()){dirty=false;$('folder-dialog').close();}};
$('folder-dialog').addEventListener('cancel',e=>{if(!canLeave())e.preventDefault();else dirty=false;});
let feedOriginal=[];
async function loadFeeds() {try{const d=await request('/api/channel-media/online-feeds');feeds=d.feeds||[];feedOriginal=copy(feeds);renderFeeds();}catch(e){$('feed-status').textContent=e.message;}}
function renderFeeds(){ $('feed-rows').replaceChildren();feeds.forEach((f,i)=>{const row=element('div','media-list-item');
 [['id','media.feed_id'],['name','media.feed_name'],['url','media.feed_url']].forEach(([key,label])=>{const l=element('label','',t(label));const input=element('input');input.value=f[key]||'';input.oninput=()=>{f[key]=input.value;changed();};l.append(input);row.append(l);});
 const b=element('button','btn',t('media.delete'));b.onclick=()=>{feeds.splice(i,1);changed();renderFeeds();};row.append(b);$('feed-rows').append(row);});}
$('feed-add').onclick=()=>{feeds.push({id:'',name:'',url:''});changed();renderFeeds();};
$('feed-save').onclick=async()=>{try{const d=await request('/api/channel-media/online-feeds');if(JSON.stringify(d.feeds||[])!==JSON.stringify(feedOriginal))throw Error(t('media.stale'));await post('/api/channel-media/online-feeds',{feeds});dirty=false;await loadFeeds();showToast(t('media.saved'),'success');}catch(e){$('feed-status').textContent=e.message;}};
Promise.allSettled([request('/api/channel-media/logos'),request('/api/channel-media/online-feeds')]).then(([l,f])=>{
 if(l.status==='fulfilled')logos=l.value.logos||[];if(f.status==='fulfilled')feeds=f.value.feeds||[];loadChannels();
});
switchWorkspace();
"""
