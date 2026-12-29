"""Rules editor embedded in the media workspace."""

RULES_HTML = """
<div class="card">
<h2 data-i18n="media.rules">Rules</h2>
<p class="media-hint" data-i18n="media.rule_hint">Hard profile permissions are applied before site ordering.</p>
<div id="policy-list"></div>
<div class="media-actions"><button class="btn" id="policy-add" data-i18n="media.add_policy" disabled>Add policy</button></div>
</div>
<div class="card">
<h2 data-i18n="media.profile_mapping">Profile policies</h2><div id="profile-mappings"></div>
<div class="media-actions"><a class="btn" href="/settings#dp-table" data-i18n="media.profile_edit">Edit device profiles</a></div>
</div>
<div class="card">
<h2 data-i18n="media.site_mapping">Site policies</h2><div id="site-mappings"></div>
</div>
<div class="card">
<h2 data-i18n="media.simulate">Simulate</h2>
<label><span data-i18n="media.sim_channel">Channel ID</span><input id="sim-channel" list="sim-channels"></label>
<datalist id="sim-channels"></datalist>
<label><span data-i18n="media.sim_profile">Profile</span><select id="sim-profile"></select></label>
<label><span data-i18n="media.sim_ip">Client IP</span><input id="sim-ip"></label>
<button class="btn" id="sim-run" data-i18n="media.simulate">Simulate</button>
<div id="sim-result" role="status"></div>
</div>
<div class="media-actions"><button class="btn btn-primary" id="rules-save" data-i18n="common.save" disabled>Save</button></div>
<p id="rules-status" class="media-error" role="alert"></p>
"""

RULES_JS = r"""
let rules=null, rulesOriginal=null;
function entryId(x) { return typeof x==='string'?x:String(x.id||x.name||x.node_id||''); }
function entryName(x) { return typeof x==='string'?x:String(x.name||x.id||x.node_id||''); }
function fillOptions(select,items,current,emptyLabel) {
 select.replaceChildren();option(select,'',emptyLabel||t('media.default'));
 (items||[]).forEach(item=>{const id=entryId(item);if(id)option(select,id,entryName(item));});
 if(current && !Array.from(select.options).some(o=>o.value===current))option(select,current,current);
 select.value=current||'';
}
async function loadRules() {
 try {rules=await request('/api/media/rules');rulesOriginal=copy(rules);renderRules();$('policy-add').disabled=false;$('rules-save').disabled=false;}
 catch(e){$('rules-status').textContent=e.message;}
}
function ruleField(container,label,value,onChange) {
 const l=element('label','',t(label)), input=element('input');input.value=value||'';
 input.oninput=()=>{onChange(input.value);changed();};l.append(input);container.append(l);return input;
}
function renderRules() {
 $('policy-list').replaceChildren();
 (rules.policies||[]).forEach((policy,index)=>{
  const box=element('div','media-list-item');
  ruleField(box,'media.policy_id',policy.id,v=>policy.id=v);
  ruleField(box,'media.policy_name',policy.name,v=>policy.name=v);
  const label=element('div','media-hint',t('media.allowed'));box.append(label);
  ['sat','iptv'].forEach(type=>{const l=element('label','media-checkbox'),c=element('input');c.type='checkbox';c.checked=(policy.allowed_types||[]).includes(type);
   c.onchange=()=>{policy.allowed_types=c.checked?[...new Set([...(policy.allowed_types||[]),type])]:(policy.allowed_types||[]).filter(x=>x!==type);changed();};l.append(c,document.createTextNode(type.toUpperCase()));box.append(l);});
  box.append(element('strong','',t('media.order')));
  (policy.order||[]).forEach((group,i)=>{
   const row=element('div','media-list-item');
   [['type','media.type',['sat','iptv'],''],['site','media.site',rules.sites,'media.site_optional'],
    ['node_id','media.node',rules.nodes,'media.node_optional'],['provider_id','media.provider',rules.providers,'media.provider_optional']].forEach(([key,label,items,empty])=>{
    const l=element('label','',t(label)),select=element('select');
    fillOptions(select,items,group[key],empty?t(empty):t('media.filter_all'));
    if(key==='type')select.remove(0);
    select.value=group[key]||'';
    select.onchange=()=>{group[key]=select.value;if(key==='type'&&select.value==='sat')delete group.provider_id;changed();if(key==='type')renderRules();};l.append(select);row.append(l);
    if(key==='provider_id' && group.type==='sat')select.disabled=true;
   });
   const actions=element('div','media-actions');
   [-1,1].forEach(step=>{const b=element('button','btn',step<0?'↑':'↓');b.setAttribute('aria-label',t(step<0?'media.up':'media.down'));b.disabled=i+step<0||i+step>=policy.order.length;
    b.onclick=()=>{[policy.order[i],policy.order[i+step]]=[policy.order[i+step],policy.order[i]];changed();renderRules();};actions.append(b);});
   const del=element('button','btn',t('media.delete'));del.onclick=()=>{policy.order.splice(i,1);changed();renderRules();};actions.append(del);row.append(actions);box.append(row);
  });
  const add=element('button','btn',t('media.add_group'));add.onclick=()=>{(policy.order||(policy.order=[])).push({type:'sat',site:'',node_id:'',provider_id:''});changed();renderRules();};
  const del=element('button','btn btn-danger',t('media.delete'));del.onclick=()=>{if(confirm(t('media.remove_confirm'))){rules.policies.splice(index,1);changed();renderRules();}};
  const actions=element('div','media-actions');actions.append(add,del);box.append(actions);$('policy-list').append(box);
 });
 function mappings(container,items,key) {
  $(container).replaceChildren();(items||[]).forEach(item=>{const id=entryId(item);if(!id)return;const l=element('label','',entryName(item)), select=element('select');
   fillOptions(select,rules.policies,(rules[key]||{})[id],t('media.default'));select.onchange=()=>{rules[key]=rules[key]||{};if(select.value)rules[key][id]=select.value;else delete rules[key][id];changed();};l.append(select);$(container).append(l);});
 }
 mappings('profile-mappings',rules.profiles,'profile_policies');mappings('site-mappings',rules.sites,'site_policies');
 fillOptions($('sim-profile'),rules.profiles,$('sim-profile').value,t('media.default'));
 $('sim-channels').replaceChildren();channels.forEach(ch=>option($('sim-channels'),ch.channel_id,ch.name));
}
$('policy-add').onclick=()=>{(rules.policies||(rules.policies=[])).push({id:'',name:'',allowed_types:['sat','iptv'],order:[]});changed();renderRules();};
$('rules-save').onclick=async()=>{try {
 const ids=(rules.policies||[]).map(p=>p.id.trim());if(ids.some((id,i)=>!id||!rules.policies[i].name.trim())||new Set(ids).size!==ids.length)throw Error(t('media.invalid_rule'));
 const fresh=await request('/api/media/rules');
 for(const key of ['policies','profile_policies','site_policies'])if(JSON.stringify(fresh[key]||{})!==JSON.stringify(rulesOriginal[key]||{}))throw Error(t('media.stale'));
 await post('/api/media/rules',{policies:rules.policies,profile_policies:rules.profile_policies||{},site_policies:rules.site_policies||{}});
 dirty=false;await loadRules();showToast(t('media.saved'),'success');
 }catch(e){$('rules-status').textContent=e.message;}};
$('sim-run').onclick=async()=>{try {
 const p=new URLSearchParams({channel_id:$('sim-channel').value,profile:$('sim-profile').value,client_ip:$('sim-ip').value});
 const d=await request('/api/media/rules/simulate?'+p);$('sim-result').replaceChildren();
 $('sim-result').append(element('p','media-hint',t('media.policy')+': '+(d.policy_id||t('media.default'))));
 if(d.error)$('sim-result').append(element('p','media-error',d.error));
 (d.candidates||[]).forEach((c,i)=>$('sim-result').append(element('div','media-list-item',(i+1)+'. '+[c.ref,c.node_id,c.receiver,c.source_id].filter(Boolean).join(' · '))));
 if(!(d.candidates||[]).length)$('sim-result').append(element('p','media-hint',t('media.no_simulation')));
 }catch(e){$('sim-result').textContent=e.message;}};
"""
