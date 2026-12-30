"""Shared, bounded bouquet browser requests for the channel pages."""

BOUQUET_JS = """
let bouquetSources = {sat: [], iptv: []};
let bouquetGeneration = 0;
async function loadBouquets(render, refreshNames=false) {
  const generation = ++bouquetGeneration;
  const load = async (source) => {
    const response = await fetch('/api/channel-bouquets?source=' + source);
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(centralError(data) || t('browse.groups_error'));
    if (generation === bouquetGeneration) {
      bouquetSources[source] = data.bouquets;
      render([...bouquetSources.sat, ...bouquetSources.iptv]);
    }
    return data;
  };
  load('sat').catch(e => { if (generation === bouquetGeneration) showToast(e.message, 'error'); });
  try {
    const data = await load('iptv');
    if (generation !== bouquetGeneration) return;
    let updated = false;
    const ids = refreshNames
      ? [...new Set(data.bouquets.filter(group => group.provider).map(group => group.provider))]
      : data.missing_names;
    for (const id of ids) {
      if (generation !== bouquetGeneration) return;
      try {
        const response = await fetch('/api/iptv/bouquets/refresh', {
          method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id})
        });
        const result = await response.json();
        if (!response.ok || !result.ok) throw new Error(centralError(result) || t('browse.names_error'));
        updated = true;
      } catch (e) { if (generation === bouquetGeneration) showToast(e.message, 'error'); }
    }
    if (updated && generation === bouquetGeneration) await load('iptv');
  } catch (e) { if (generation === bouquetGeneration) showToast(e.message, 'error'); }
}

async function loadChannelPage(group, offset, query='') {
  const params = new URLSearchParams({offset:String(offset), q:query});
  let url;
  if (group.source === 'search') {
    url = '/api/channel-search?';
  } else {
    url = '/api/channel-bouquet?';
    params.set('source', group.source);
    params.set('category', group.id);
    if (group.provider) params.set('id', group.provider);
  }
  const response = await fetch(url + params);
  const data = await response.json();
  if (!response.ok || !data.ok) throw new Error(centralError(data) || t('browse.channels_error'));
  return data;
}
"""
