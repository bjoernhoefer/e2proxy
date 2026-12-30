"""Provider row extension on Media Management → Settings: renewals and duplicate search.

``iptvAccessPanel(provider)`` returns one element for the provider row; the
dialogs are created on demand. The page itself only appends that element.
"""
import json

_I18N = {
    "en": {
        "iptv.gap": "No access covers the days between two accesses",
        "acc.title": "Accesses and renewal",
        "acc.hint": "A renewal keeps this provider entry: all films, series, stations and folders stay. Only server and credentials change on the date (system date of each node), or earlier if the provider clearly rejects the current access.",
        "acc.active": "active", "acc.planned": "takes over on {0}", "acc.past": "replaced",
        "acc.early": "switched early",
        "acc.base": "This access is edited in the form below.",
        "acc.until": "until {0}", "acc.no_expiry": "no expiry date",
        "acc.test": "Test", "acc.edit": "Edit", "acc.now": "Switch now", "acc.remove": "Remove",
        "acc.now_confirm": "Use this access from today on?",
        "acc.remove_confirm": "Remove this access? Films, series and stations stay.",
        "acc.add": "+ Add renewal", "acc.adopt": "Use an existing provider as renewal …",
        "acc.dup_move": "Move to a new provider …", "acc.dup_backup": "Set up a backup connection …",
        "acc.add_title": "Renewal for {0}", "acc.edit_title": "Edit access",
        "acc.user": "Username", "acc.password": "Password", "acc.keep": "Leave empty to keep the password.",
        "acc.from": "Takes over from", "acc.expires": "Expires (optional)",
        "acc.server": "Server URL", "acc.max": "Connection limit (empty = as before)",
        "acc.save_test": "Save and test", "acc.cancel": "Cancel", "acc.close": "Close",
        "acc.saved_ok": "Saved. The provider accepts this access.",
        "acc.saved_fail": "Saved, but the test failed: {0}",
        "acc.ids": "Films and stations of the new access can only be compared after its catalogue was imported. If it comes from another vendor, add it as its own provider and use the duplicate search.",
        "acc.adopt_title": "Existing provider as renewal of {0}",
        "acc.adopt_hint": "The entry chosen here becomes the next access of “{0}” and then disappears from the list. Its own selections move along. Only for the same vendor.",
        "acc.source": "Existing entry", "acc.comparing": "Comparing …",
        "acc.kind_live": "Stations", "acc.kind_movies": "Films", "acc.kind_series": "Series",
        "acc.same": "{0} of {1} identical", "acc.renamed": "{0} renamed", "acc.missing": "{0} missing",
        "acc.moves": "Own selections that move along: {0} stations, {1} films/series.",
        "acc.no_catalog": "The catalogue of the chosen entry has not been imported completely. Import it first for a reliable comparison.",
        "acc.route_dropped": "The traffic route of the chosen entry is dropped; the route of “{0}” stays.",
        "acc.episodes": "Episodes checked: {0}, missing: {1}.",
        "acc.confirm": "I have checked the differences and want to continue.",
        "acc.identity": "Stations stored under the old entry get a new identity; Plex and Jellyfin may list them again.",
        "acc.adopt_do": "Use as renewal", "acc.adopted": "Done. Backup: {0}",
        "acc.failed": "Failed",
        "dup.title": "Find duplicates",
        "dup.hint": "Searches the selected stations, films and series of the current provider in the imported catalogue of the other one. Only unique, identical titles are preselected.",
        "dup.from": "Current provider", "dup.to": "New or backup provider", "dup.search": "Search",
        "dup.none": "No selected entries at the current provider.",
        "dup.id": "same ID", "dup.name": "same title", "dup.similar": "similar title", "dup.no": "not found",
        "dup.linked": "already attached", "dup.leave": "– leave as it is –", "dup.manual": "Search by hand",
        "dup.live_action": "What should happen",
        "dup.replace": "Move to the new provider", "dup.reserve": "Move to the new provider, keep the old one as backup",
        "dup.add": "Stay with the current provider, add the other one as backup",
        "dup.replace_info": "The selected entries use only the new provider from now on.",
        "dup.reserve_info": "The new provider becomes the main one. The current provider steps in when the new one refuses or its connection limit is reached.",
        "dup.add_info": "Nothing moves. The other provider steps in when the current one refuses or its connection limit is reached.",
        "dup.scope": "Applies to stations, films and series.",
        "dup.found": "{0} found, choose one:", "dup.found_more": "More than {0} found, refine the search:",
        "dup.no_result": "Nothing found in the catalogue of the other provider.",
        "dup.last": "Last change ({0}): {1} → {2}. {3} stations, {4} films, {5} series.",
        "dup.undo": "Undo", "dup.undo_confirm": "Undo this change? Entries you changed since then stay as they are.",
        "dup.undone": "Undone: {0} stations, {1} films, {2} series.",
        "dup.undo_skipped": "Changed since then and left as they are: {0}",
        "dup.identity": "With a new first source, Plex and Jellyfin may list the station again.",
        "dup.all": "Select all unique", "dup.nothing": "Select none", "dup.more": "Show more",
        "dup.apply": "Apply {0} selected",
        "dup.done": "Moved: {0} stations, {1} films, {2} series.",
        "dup.done_add": "Backup connection added: {0} stations, {1} films, {2} series.",
        "dup.series_failed": "{0} series could not be matched and stay as they are.",
        "dup.episodes_missing": "{0} previously selected episodes do not exist at the other provider.",
        "dup.skipped": "Source already belongs to another station: {0}",
        "dup.truncated": "Only the first 5000 entries are shown.", "dup.max": "At most 1000 entries at once.",
        "hint.title": "How does “{0}” relate to “{1}”?",
        "hint.same": "{0} of {1} selected entries have the same ID and title here.",
        "hint.renewal": "Renewal of the same vendor", "hint.change": "Other vendor, find duplicates",
        "hint.keep": "Keep separate",
        "cmp.open": "Compare", "cmp.title": "Same content?",
        "cmp.hint": "Both players start muted. Each one uses a connection of its provider while it plays; close the comparison when you are done.",
        "cmp.start": "Connecting …", "cmp.ok": "Playing", "cmp.position": "Position in both players",
        "cmp.busy": "The connection of this provider is in use or it refuses right now. Try again later. ({0})",
        "cmp.format": "The provider delivers data, but this browser cannot play the format.",
        "cmp.down": "Not reachable ({0})", "cmp.no_episode": "Both providers have no episode in common.",
        "cmp.episode": "Season {0}, episode {1}",
        "cmp.yes": "Correct match", "cmp.no": "Wrong match",
    },
    "de": {
        "iptv.gap": "Zwischen zwei Zugängen bleiben Tage ohne Zugang",
        "acc.title": "Zugänge und Verlängerung",
        "acc.hint": "Eine Verlängerung behält diesen Provider-Eintrag: Alle Filme, Serien, Sender und Ordner bleiben. Nur Server und Zugangsdaten wechseln am Datum (Systemdatum des jeweiligen Nodes) oder früher, wenn der Anbieter den bisherigen Zugang eindeutig ablehnt.",
        "acc.active": "aktiv", "acc.planned": "übernimmt am {0}", "acc.past": "abgelöst",
        "acc.early": "vorzeitig gewechselt",
        "acc.base": "Dieser Zugang wird im Formular unten bearbeitet.",
        "acc.until": "bis {0}", "acc.no_expiry": "ohne Ablaufdatum",
        "acc.test": "Testen", "acc.edit": "Bearbeiten", "acc.now": "Jetzt wechseln", "acc.remove": "Entfernen",
        "acc.now_confirm": "Diesen Zugang ab heute verwenden?",
        "acc.remove_confirm": "Diesen Zugang entfernen? Filme, Serien und Sender bleiben erhalten.",
        "acc.add": "+ Verlängerung hinzufügen", "acc.adopt": "Vorhandenen Provider als Verlängerung übernehmen …",
        "acc.dup_move": "Zu neuem Provider umziehen …", "acc.dup_backup": "Reserve-Verbindung einrichten …",
        "acc.add_title": "Verlängerung für {0}", "acc.edit_title": "Zugang bearbeiten",
        "acc.user": "Benutzername", "acc.password": "Passwort", "acc.keep": "Leer lassen, um das Passwort zu behalten.",
        "acc.from": "Übernimmt ab", "acc.expires": "Läuft ab (optional)",
        "acc.server": "Server-URL", "acc.max": "Verbindungslimit (leer = wie bisher)",
        "acc.save_test": "Speichern und testen", "acc.cancel": "Abbrechen", "acc.close": "Schließen",
        "acc.saved_ok": "Gespeichert. Der Anbieter akzeptiert diesen Zugang.",
        "acc.saved_fail": "Gespeichert, aber der Test ist fehlgeschlagen: {0}",
        "acc.ids": "Filme und Sender des neuen Zugangs lassen sich erst nach einem Katalogimport vergleichen. Stammt er von einem anderen Anbieter, lege ihn als eigenen Provider an und nutze die Duplikatsuche.",
        "acc.adopt_title": "Vorhandener Provider als Verlängerung von {0}",
        "acc.adopt_hint": "Der hier gewählte Eintrag wird zum nächsten Zugang von „{0}“ und verschwindet danach aus der Liste. Seine eigene Auswahl zieht mit um. Nur für denselben Anbieter.",
        "acc.source": "Vorhandener Eintrag", "acc.comparing": "Vergleiche …",
        "acc.kind_live": "Sender", "acc.kind_movies": "Filme", "acc.kind_series": "Serien",
        "acc.same": "{0} von {1} identisch", "acc.renamed": "{0} umbenannt", "acc.missing": "{0} fehlen",
        "acc.moves": "Eigene Auswahl, die mit umzieht: {0} Sender, {1} Filme/Serien.",
        "acc.no_catalog": "Der Katalog des gewählten Eintrags ist nicht vollständig importiert. Importiere ihn zuerst für einen verlässlichen Vergleich.",
        "acc.route_dropped": "Der Verkehrsweg des gewählten Eintrags entfällt; der von „{0}“ bleibt.",
        "acc.episodes": "Geprüfte Folgen: {0}, davon fehlen: {1}.",
        "acc.confirm": "Ich habe die Unterschiede geprüft und möchte fortfahren.",
        "acc.identity": "Sender, die unter dem alten Eintrag gespeichert sind, bekommen eine neue Kennung; Plex und Jellyfin führen sie eventuell neu auf.",
        "acc.adopt_do": "Als Verlängerung übernehmen", "acc.adopted": "Erledigt. Sicherung: {0}",
        "acc.failed": "Fehlgeschlagen",
        "dup.title": "Duplikate suchen",
        "dup.hint": "Sucht die ausgewählten Sender, Filme und Serien des bisherigen Providers im importierten Katalog des anderen. Vorausgewählt werden nur eindeutige, identische Titel.",
        "dup.from": "Bisheriger Provider", "dup.to": "Neuer oder Reserve-Provider", "dup.search": "Suchen",
        "dup.none": "Beim bisherigen Provider ist nichts ausgewählt.",
        "dup.id": "gleiche ID", "dup.name": "gleicher Titel", "dup.similar": "ähnlicher Titel", "dup.no": "nicht gefunden",
        "dup.linked": "bereits hinterlegt", "dup.leave": "– unverändert lassen –", "dup.manual": "Von Hand suchen",
        "dup.live_action": "Was soll passieren",
        "dup.replace": "Zum neuen Provider umziehen", "dup.reserve": "Zum neuen Provider umziehen, alten als Reserve behalten",
        "dup.add": "Beim bisherigen Provider bleiben, anderen als Reserve hinterlegen",
        "dup.replace_info": "Die gewählten Einträge nutzen ab jetzt nur noch den neuen Provider.",
        "dup.reserve_info": "Der neue Provider wird der Hauptprovider. Der bisherige springt ein, wenn der neue ablehnt oder sein Verbindungslimit erreicht ist.",
        "dup.add_info": "Es zieht nichts um. Der andere Provider springt ein, wenn der bisherige ablehnt oder sein Verbindungslimit erreicht ist.",
        "dup.scope": "Gilt für Sender, Filme und Serien.",
        "dup.found": "{0} gefunden, bitte wählen:", "dup.found_more": "Mehr als {0} gefunden, Suche verfeinern:",
        "dup.no_result": "Im Katalog des anderen Providers nichts gefunden.",
        "dup.last": "Letzte Übernahme ({0}): {1} → {2}. {3} Sender, {4} Filme, {5} Serien.",
        "dup.undo": "Rückgängig machen", "dup.undo_confirm": "Diese Übernahme rückgängig machen? Seitdem geänderte Einträge bleiben, wie sie sind.",
        "dup.undone": "Rückgängig gemacht: {0} Sender, {1} Filme, {2} Serien.",
        "dup.undo_skipped": "Seit der Übernahme geändert und daher belassen: {0}",
        "dup.identity": "Mit einer neuen ersten Quelle führen Plex und Jellyfin den Sender eventuell neu auf.",
        "dup.all": "Alle eindeutigen wählen", "dup.nothing": "Keine wählen", "dup.more": "Mehr anzeigen",
        "dup.apply": "{0} ausgewählte übernehmen",
        "dup.done": "Umgezogen: {0} Sender, {1} Filme, {2} Serien.",
        "dup.done_add": "Reserve-Verbindung hinterlegt: {0} Sender, {1} Filme, {2} Serien.",
        "dup.series_failed": "{0} Serien ließen sich nicht zuordnen und bleiben unverändert.",
        "dup.episodes_missing": "{0} bisher ausgewählte Folgen gibt es beim anderen Provider nicht.",
        "dup.skipped": "Quelle gehört bereits zu einem anderen Sender: {0}",
        "dup.truncated": "Es werden nur die ersten 5000 Einträge gezeigt.", "dup.max": "Höchstens 1000 Einträge auf einmal.",
        "hint.title": "In welchem Verhältnis steht „{0}“ zu „{1}“?",
        "hint.same": "{0} von {1} ausgewählten Einträgen haben hier dieselbe ID und denselben Titel.",
        "hint.renewal": "Verlängerung beim selben Anbieter", "hint.change": "Anderer Anbieter, Duplikate suchen",
        "hint.keep": "Getrennt lassen",
        "cmp.open": "Vergleichen", "cmp.title": "Derselbe Inhalt?",
        "cmp.hint": "Beide Player starten stumm. Jeder belegt beim Abspielen eine Verbindung seines Providers; schließe den Vergleich, wenn du fertig bist.",
        "cmp.start": "Verbinde …", "cmp.ok": "Läuft", "cmp.position": "Position in beiden Playern",
        "cmp.busy": "Die Verbindung dieses Providers ist belegt oder er lehnt gerade ab. Versuche es später erneut. ({0})",
        "cmp.format": "Der Provider liefert Daten, aber dieser Browser kann das Format nicht abspielen.",
        "cmp.down": "Nicht erreichbar ({0})", "cmp.no_episode": "Beide Provider haben keine gemeinsame Folge.",
        "cmp.episode": "Staffel {0}, Folge {1}",
        "cmp.yes": "Passt", "cmp.no": "Passt nicht",
    },
}

I18N_PATCH = ("<script>(function(){if(typeof I18N==='undefined')return;var p="
              + json.dumps(_I18N, ensure_ascii=False)
              + ";Object.assign(I18N.en,p.en);Object.assign(I18N.de,p.de);})();</script>")

CSS = """
.acc-panel{margin:14px 0;padding-top:12px;border-top:1px solid var(--border)}
.acc-panel h3,.acc-dialog h3{font-size:14px;margin:0 0 6px}
.acc-bar{display:flex;height:26px;border-radius:6px;overflow:hidden;margin:10px 0}
.acc-bar div{flex:1;min-width:0;padding:0 8px;line-height:26px;font-size:11px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;background:var(--surface2);border-right:2px solid var(--surface)}
.acc-bar .active{background:var(--accent);color:#fff}
.acc-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:10px 0;border-bottom:1px solid var(--border)}
.acc-row>.acc-text{flex:1;min-width:200px;overflow-wrap:anywhere}
.acc-pill{font-size:11px;padding:2px 8px;border-radius:9px;border:1px solid currentColor;white-space:nowrap;color:var(--muted)}
.acc-pill.active,.acc-pill.id,.acc-pill.name{color:var(--green)}.acc-pill.planned,.acc-pill.similar{color:var(--amber)}
.acc-hint{border-left:3px solid var(--accent);padding:10px 14px;margin:12px 0;background:var(--surface2)}
.acc-dialog{margin:auto;outline:none;width:min(760px,calc(100vw - 24px));max-height:calc(100vh - 24px);overflow:auto;padding:20px;color:var(--text);background:var(--surface);border:1px solid var(--border);border-radius:8px}
.acc-dialog [hidden]{display:none}.acc-dialog .acc-match .input{margin:0}.acc-panel .btn,.acc-dialog .btn{white-space:normal;max-width:100%}
.acc-dialog::backdrop{background:rgba(0,0,0,.55)}
.acc-dialog .flex{margin-top:12px;flex-wrap:wrap}
.acc-two{display:grid;grid-template-columns:1fr 1fr;gap:0 14px}
.acc-sum{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:12px 0}
.acc-sum div{background:var(--surface2);border-radius:6px;padding:10px;font-size:12px}.acc-sum b{display:block}
.acc-match{display:grid;grid-template-columns:1fr 1fr auto;gap:10px;align-items:center;padding:10px 0;border-bottom:1px solid var(--border)}
.acc-match>*{min-width:0;overflow-wrap:anywhere}.acc-match small{color:var(--muted)}
.acc-match .acc-manual{grid-column:1/-1}
.acc-compare video{display:block;width:100%;aspect-ratio:16/9;background:#000;border-radius:6px;margin:8px 0}
.acc-compare .acc-two>div{min-width:0;overflow-wrap:anywhere;margin-bottom:12px}.acc-compare input[type=range]{width:100%}
.acc-results{max-height:240px;overflow:auto;margin-top:6px}
.acc-result{display:block;width:100%;text-align:left;font:inherit;font-size:13px;color:var(--text);background:none;border:0;border-bottom:1px solid var(--border);padding:8px;cursor:pointer}
.acc-result:hover,.acc-result:focus-visible{background:var(--surface2)}.acc-result[aria-pressed=true]{color:var(--green)}
@media(max-width:700px){.acc-two,.acc-sum,.acc-match{grid-template-columns:1fr}.acc-match .acc-pill{justify-self:start}}
"""

JS = r"""
function accText(key, ...values) {
  return values.reduce((text, value, i) => text.replaceAll('{' + i + '}', value), t(key));
}
function accEl(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text != null) el.textContent = text;
  return el;
}
function accButton(label, action, cls) {
  const button = accEl('button', 'btn' + (cls ? ' ' + cls : ''), label);
  button.type = 'button';
  button.addEventListener('click', async () => {
    button.disabled = true;
    try { await action(button); }
    catch (e) { showToast(t('toast.error'), 'error'); }
    finally { button.disabled = false; }
  });
  return button;
}
function accField(label, type, value) {
  const wrap = accEl('label', 'field');
  const input = accEl('input', 'input');
  input.type = type;
  input.value = value || '';
  input.autocomplete = type === 'password' ? 'new-password' : 'off';
  wrap.append(accEl('span', 'label', label), input);
  return {wrap, input};
}
function accSelect(label, options, value) {
  const wrap = accEl('label', 'field');
  const input = accEl('select', 'input');
  options.forEach(([id, name]) => { const o = accEl('option', '', name); o.value = id; input.append(o); });
  if (value) input.value = value;
  wrap.append(accEl('span', 'label', label), input);
  return {wrap, input};
}
function accDialog(title) {
  const dialog = accEl('dialog', 'acc-dialog');
  dialog.setAttribute('aria-label', title);
  dialog.append(accEl('h3', '', title));
  dialog.addEventListener('close', () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}
function accNextDay(date) {
  const next = date ? new Date(date + 'T12:00:00Z') : new Date();
  if (date) next.setUTCDate(next.getUTCDate() + 1);
  return next.toISOString().slice(0, 10);
}
function accNextStart(p) {
  const last = (p.accesses || []).slice(-1)[0];
  const today = accNextDay('');
  const date = accNextDay(last ? last.expires : p.expires);
  return date > today ? date : accNextDay(today);
}

function iptvAccessPanel(p) {
  const panel = accEl('div', 'acc-panel');
  const accesses = p.accesses || [];
  const others = iptvProviders.filter(other => other.id !== p.id);
  panel.append(accEl('h3', '', t('acc.title')), accEl('p', 'card-desc', t('acc.hint')));
  if (accesses.length > 1) {
    const bar = accEl('div', 'acc-bar');
    accesses.forEach(a => bar.append(accEl('div', a.state,
      (a.from || '…') + ' – ' + (a.expires || '…'))));
    panel.append(bar);
    accesses.forEach(a => panel.append(accRow(p, a)));
  }
  const actions = accEl('div', 'flex');
  actions.append(accButton(t('acc.add'), () => accEdit(p, null)));
  if (others.length) actions.append(accButton(t('acc.adopt'), () => accAdopt(p, '')),
                                    accButton(t('acc.dup_move'), () => accDuplicates(p.id, '', 'replace')),
                                    accButton(t('acc.dup_backup'), () => accDuplicates(p.id, '', 'add')));
  panel.append(actions);
  if (others.length && accesses.length < 2) accHint(p, panel);
  return panel;
}

function accRow(p, a) {
  const row = accEl('div', 'acc-row');
  const text = accEl('div', 'acc-text', a.username + ' · ' + a.url);
  text.append(accEl('div', 'card-desc', (a.expires ? accText('acc.until', a.expires) : t('acc.no_expiry')) +
    (a.id === 'base' ? ' · ' + t('acc.base') : '')));
  row.append(accEl('span', 'acc-pill ' + a.state,
    a.state === 'planned' ? accText('acc.planned', a.from) : t('acc.' + a.state)), text);
  if (a.early) row.append(accEl('span', 'acc-pill planned', t('acc.early')));
  row.append(accButton(t('acc.test'), async () => {
    const d = await apiPost('/api/iptv/test', {id:p.id, access:a.id});
    showToast(d.ok ? t('iptv.test_ok') : (centralError(d) || d.error || t('toast.error')), d.ok ? 'success' : 'error');
  }));
  if (a.id !== 'base') {
    row.append(accButton(t('acc.edit'), () => accEdit(p, a)));
    if (a.state === 'planned') row.append(accButton(t('acc.now'), async () => {
      if (!confirm(t('acc.now_confirm'))) return;
      await accSave({...accBody(p, a), from:'now'});
    }));
  }
  row.append(accButton(t('acc.remove'), async () => {
    if (!confirm(t('acc.remove_confirm'))) return;
    const r = await fetch('/api/iptv/providers/access', {method:'DELETE',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify({provider:p.id, id:a.id})});
    const d = await r.json();
    showToast(d.ok ? t('toast.saved') : (centralError(d) || d.error || t('toast.error')), d.ok ? 'success' : 'error');
    if (d.ok) await loadIptv();
  }, 'btn-danger'));
  return row;
}

function accBody(p, a) {
  return {provider:p.id, id:a.id, from:a.from, url:a.url, urls:a.urls, username:a.username, password:'',
    expires:a.expires, jellyfin_url:a.jellyfin_url, max_connections:a.max_connections};
}
async function accSave(body) {
  const d = await apiPost('/api/iptv/providers/access', body);
  showToast(d.ok ? t('toast.saved') : (centralError(d) || d.error || t('toast.error')), d.ok ? 'success' : 'error');
  if (d.ok) await loadIptv();
  return d;
}

function accEdit(p, a) {
  const dialog = accDialog(a ? t('acc.edit_title') : accText('acc.add_title', p.name));
  const user = accField(t('acc.user'), 'text', a ? a.username : '');
  const password = accField(t('acc.password'), 'password', '');
  if (a) password.wrap.append(accEl('span', 'card-desc', t('acc.keep')));
  const from = accField(t('acc.from'), 'date', a ? a.from : accNextStart(p));
  const expires = accField(t('acc.expires'), 'date', a ? a.expires : '');
  const last = (p.accesses || []).slice(-1)[0] || p;
  const server = accField(t('acc.server'), 'url', a ? a.url : last.url);
  const max = accField(t('acc.max'), 'number', a ? a.max_connections : '');
  max.input.min = 1; max.input.max = 100;
  const status = accEl('p', 'card-desc');
  status.setAttribute('role', 'status');
  const grid = accEl('div', 'acc-two');
  grid.append(user.wrap, password.wrap, from.wrap, expires.wrap, server.wrap, max.wrap);
  const actions = accEl('div', 'flex');
  actions.append(accButton(t('acc.save_test'), async () => {
    const url = server.input.value.trim();
    const known = a || last;
    const same = url === known.url;
    const body = {provider:p.id, from:from.input.value, url, urls:same && known.urls ? known.urls : [url],
      username:user.input.value, password:password.input.value, expires:expires.input.value,
      jellyfin_url:a ? a.jellyfin_url : '', max_connections:Number(max.input.value) || null};
    if (a) body.id = a.id;
    const d = await apiPost('/api/iptv/providers/access', body);
    if (!d.ok) { status.textContent = centralError(d) || d.error || t('toast.error'); return; }
    status.textContent = t('acc.comparing');
    const test = await apiPost('/api/iptv/test', {id:p.id, access:d.id});
    dialog.close();
    showToast(test.ok ? t('acc.saved_ok') : accText('acc.saved_fail', test.error || ''), test.ok ? 'success' : 'error');
    await loadIptv();
  }, 'btn-primary'), accButton(t('acc.cancel'), () => dialog.close()));
  dialog.append(grid, accEl('p', 'card-desc', t('acc.ids')), status, actions);
}

function accAdopt(p, sourceId) {
  const dialog = accDialog(accText('acc.adopt_title', p.name));
  const source = accSelect(t('acc.source'), iptvProviders.filter(o => o.id !== p.id).map(o => [o.id, o.name]), sourceId);
  const from = accField(t('acc.from'), 'date', accNextStart(p));
  const result = accEl('div');
  result.setAttribute('role', 'status');
  const confirmBox = accEl('input');
  confirmBox.type = 'checkbox';
  const confirmLabel = accEl('label', 'field');
  confirmLabel.append(confirmBox, ' ' + t('acc.confirm'));
  confirmLabel.hidden = true;
  let serial = 0;
  const show = d => {
    result.replaceChildren();
    if (!d.ok && !d.counts) { result.textContent = centralError(d) || d.error || t('acc.failed'); return; }
    if (d.catalog_missing && (d.catalog_missing === true || d.catalog_missing.length))
      result.append(accEl('p', 'acc-hint', t('acc.no_catalog')));
    const sum = accEl('div', 'acc-sum');
    ['live', 'movies', 'series'].forEach(kind => {
      const c = d.counts[kind];
      const box = accEl('div');
      box.append(accEl('b', '', t('acc.kind_' + kind)), accEl('span', '', [accText('acc.same', c.same, c.total),
        c.renamed ? accText('acc.renamed', c.renamed) : '', c.missing ? accText('acc.missing', c.missing) : '']
        .filter(Boolean).join(', ')));
      sum.append(box);
    });
    result.append(sum);
    (d.differences || []).forEach(x => result.append(accEl('div', 'card-desc', '≠ ' + (x.name || x.id) +
      (x.state === 'missing' ? ' · ' + t('dup.no') : ' → ' + x.new_name))));
    if (d.episodes && d.episodes.episodes) result.append(accEl('p', 'card-desc',
      accText('acc.episodes', d.episodes.episodes, d.episodes.missing)));
    if (d.moves) result.append(accEl('p', 'card-desc', accText('acc.moves', d.moves.live,
      (d.moves.movies || 0) + (d.moves.series || 0))));
    if (d.moves && d.moves.live) result.append(accEl('p', 'card-desc', t('acc.identity')));
    if (d.route_dropped) result.append(accEl('p', 'card-desc', accText('acc.route_dropped', p.name)));
    confirmLabel.hidden = !d.needs_confirmation;
  };
  const preview = async () => {
    const mine = ++serial;
    result.textContent = t('acc.comparing');
    confirmLabel.hidden = true;
    confirmBox.checked = false;
    apply.disabled = true;
    try {
      const d = await apiPost('/api/iptv/providers/adopt/preview', {provider:p.id, source:source.input.value});
      if (mine !== serial) return;
      show(d);
      apply.disabled = !d.ok;
    } catch (e) { if (mine === serial) result.textContent = t('acc.failed'); }
  };
  const apply = accButton(t('acc.adopt_do'), async () => {
    const d = await apiPost('/api/iptv/providers/adopt', {provider:p.id, source:source.input.value,
      from:from.input.value, confirm:confirmBox.checked});
    if (!d.ok) {
      if (d.comparison) show({...d.comparison, needs_confirmation:true});
      showToast(d.comparison ? t('acc.confirm') : (centralError(d) || d.error || t('toast.error')), 'error');
      return;
    }
    dialog.close();
    showToast(accText('acc.adopted', d.backup), 'success');
    await loadIptv();
  }, 'btn-primary');
  source.input.addEventListener('change', preview);
  const actions = accEl('div', 'flex');
  actions.append(apply, accButton(t('acc.cancel'), () => dialog.close()));
  const grid = accEl('div', 'acc-two');
  grid.append(source.wrap, from.wrap);
  dialog.append(accEl('p', 'card-desc', accText('acc.adopt_hint', p.name)), grid, result, confirmLabel, actions);
  return preview();
}

function dupQuery(name) {
  // Country and quality prefixes or the year differ between vendors.
  const short = name.replace(/^(?:\|[^|]*\|\s*|[A-Z0-9+]{2,6}(?:\s+-\s+|\s*[:|]\s*))+/, '')
    .replace(/\s*\(\d{4}\)\s*$/, '').trim();
  return short || name;
}

async function accComparePair(row, sides) {
  if (row.kind !== 'series') return sides.map(side => row.kind === 'live'
    ? '/stream?' + new URLSearchParams({ref:'iptv:' + side.provider + ':' + side.id, profile:'web-direct',
      web_player:'1', exact:'1'})
    : '/iptv/preview?' + new URLSearchParams({provider:side.provider, kind:'movie', id:side.id}));
  const lists = await Promise.all(sides.map(async side => {
    const d = await (await fetch('/api/iptv/plex/series?' +
      new URLSearchParams({provider:side.provider, id:side.id}))).json();
    if (!d.ok) throw new Error(centralError(d) || d.error);
    return d.seasons.flatMap(s => s.episodes);
  }));
  for (const left of lists[0]) {
    const right = lists[1].find(e => e.season === left.season && e.episode === left.episode);
    if (right) return Object.assign([left, right].map((e, i) => '/iptv/preview?' + new URLSearchParams(
      {provider:sides[i].provider, kind:'episode', id:e.id, ext:e.extension || '', series:sides[i].id})),
    {note:accText('cmp.episode', left.season, left.episode)});
  }
  throw new Error(t('cmp.no_episode'));
}
async function accFailure(url) {
  // A live answer never ends: read only the status, then hang up.
  const control = new AbortController();
  try {
    const r = await fetch(url, {headers:{Range:'bytes=0-0'}, cache:'no-store', signal:control.signal});
    return r.ok ? t('cmp.format') : accText(r.status === 404 ? 'cmp.down' : 'cmp.busy', 'HTTP ' + r.status);
  } catch (e) { return accText('cmp.down', t('toast.error')); }
  finally { control.abort(); }
}
async function accCompare(row, sides, decide) {
  const dialog = accDialog(t('cmp.title'));
  dialog.classList.add('acc-compare');
  const note = accEl('p', 'card-desc', t('cmp.start'));
  note.setAttribute('role', 'status');
  const grid = accEl('div', 'acc-two');
  const videos = [];
  dialog.addEventListener('close', () => videos.forEach(video => {
    video.pause(); video.removeAttribute('src'); video.load();
  }));
  const position = accEl('input');
  position.type = 'range'; position.min = 0; position.max = 1000; position.value = 0;
  position.setAttribute('aria-label', t('cmp.position'));
  position.addEventListener('change', () => {
    const length = Math.min(...videos.map(v => v.duration).filter(isFinite));
    if (isFinite(length)) videos.forEach(v => { if (isFinite(v.duration)) v.currentTime = length * position.value / 1000; });
  });
  const seek = accEl('label', 'card-desc', t('cmp.position'));
  seek.append(position);
  seek.hidden = true;
  const actions = accEl('div', 'flex');
  const close = value => async () => { dialog.close(); decide(value); };
  actions.append(accButton(t('cmp.yes'), close(true), 'btn-primary'), accButton(t('cmp.no'), close(false)),
    accButton(t('acc.close'), async () => dialog.close()));
  dialog.append(accEl('p', 'card-desc', t('cmp.hint')), note, grid, seek, actions);
  let urls;
  try { urls = await accComparePair(row, sides); }
  catch (e) { note.textContent = e.message || t('acc.failed'); return; }
  if (!dialog.open) return;
  note.textContent = urls.note || '';
  sides.forEach((side, i) => {
    const box = accEl('div');
    const video = accEl('video'), status = accEl('small', '', t('cmp.start'));
    video.controls = video.muted = video.playsInline = true;
    video.setAttribute('aria-label', side.owner);
    status.setAttribute('role', 'status');
    video.addEventListener('loadedmetadata', () => {
      const length = isFinite(video.duration) ? Math.round(video.duration) : 0;
      status.textContent = [t('cmp.ok'), video.videoWidth ? video.videoWidth + '×' + video.videoHeight : '',
        length ? Math.floor(length / 60) + ':' + String(length % 60).padStart(2, '0') + ' min' : '']
        .filter(Boolean).join(' · ');
      if (length) seek.hidden = false;
    });
    video.addEventListener('error', async () => {
      if (!video.getAttribute('src')) return;
      video.removeAttribute('src');
      video.load();
      status.textContent = await accFailure(urls[i]);
    });
    video.src = urls[i];
    box.append(accEl('b', '', side.owner), accEl('br'), accEl('span', '', side.name), video, status);
    grid.append(box);
    videos.push(video);
    video.play().catch(() => {});
  });
}

function accDuplicates(sourceId, targetId, preset) {
  const dialog = accDialog(t('dup.title'));
  const names = iptvProviders.map(o => [o.id, o.name]);
  const source = accSelect(t('dup.from'), names, sourceId);
  const target = accSelect(t('dup.to'), names, targetId || iptvProviders.find(o => o.id !== sourceId).id);
  const action = accSelect(t('dup.live_action'), ['replace', 'reserve', 'add'].map(k => [k, t('dup.' + k)]), preset || 'reserve');
  const effect = accEl('span', 'card-desc');
  const explain = () => { effect.textContent = [t('dup.' + action.input.value + '_info'), t('dup.scope'),
    action.input.value === 'add' ? '' : t('dup.identity')].filter(Boolean).join(' '); };
  action.input.addEventListener('change', explain);
  action.wrap.append(effect);
  explain();
  const status = accEl('p', 'card-desc');
  status.setAttribute('role', 'status');
  const list = accEl('div');
  let rows = [], choice = new Map(), shown = 0;
  const count = () => {
    apply.textContent = accText('dup.apply', choice.size);
    apply.disabled = !choice.size || choice.size > 1000;
    if (choice.size > 1000) status.textContent = t('dup.max');
  };
  const draw = reset => {
    if (reset) { list.replaceChildren(); shown = 0; }
    rows.slice(shown, shown + 50).forEach(row => list.append(line(row)));
    shown = Math.min(rows.length, shown + 50);
    more.hidden = shown >= rows.length;
    count();
  };
  const line = row => {
    const el = accEl('div', 'acc-match');
    const left = accEl('div', '', row.name);
    left.append(accEl('br'), accEl('small', '', t('acc.kind_' + row.kind) +
      ((row.linked || []).length ? ' · ' + t('dup.linked') : '')));
    const select = accEl('select', 'input');
    select.setAttribute('aria-label', row.name);
    const fill = items => {
      const known = new Set(Array.from(select.options, o => o.value));
      items.filter(c => !known.has(c.id)).forEach(c => {
        const o = accEl('option', '', c.name + (c.category ? ' · ' + c.category : '') + ' (' + c.id + ')');
        o.value = c.id;
        select.append(o);
      });
    };
    const none = accEl('option', '', t('dup.leave'));
    none.value = '';
    select.append(none);
    fill(row.candidates);
    select.value = choice.get(row) || '';
    const label = list => list.options[list.selectedIndex].textContent;
    const compare = accButton(t('cmp.open'), () => accCompare(row, [
      {provider:source.input.value, id:row.id, name:row.name, owner:label(source.input)},
      {provider:target.input.value, id:select.value, name:label(select), owner:label(target.input)}], correct => {
      select.value = correct ? select.value : '';
      select.dispatchEvent(new Event('change'));
    }));
    compare.hidden = !select.value;
    select.addEventListener('change', () => {
      if (select.value) choice.set(row, select.value); else choice.delete(row);
      compare.hidden = !select.value;
      count();
    });
    const right = accEl('div', 'flex');
    right.append(accEl('span', 'acc-pill ' + row.match, t('dup.' + (row.match || 'no')) +
      (row.count > 1 ? ' ×' + row.count : '')), accButton(t('dup.manual'), () => {
      const open = el.querySelector('.acc-manual');
      if (open) { open.remove(); return; }
      const box = accEl('div', 'acc-manual');
      const search = accEl('input', 'input');
      search.type = 'search';
      search.value = dupQuery(row.name);
      search.placeholder = t('common.search');
      search.setAttribute('aria-label', t('dup.manual') + ': ' + row.name);
      const info = accEl('small');
      info.setAttribute('role', 'status');
      const results = accEl('div', 'acc-results');
      let timer = null, serial = 0;
      const lookup = async () => {
        const mine = ++serial;
        results.replaceChildren();
        if (!search.value.trim()) { info.textContent = ''; return; }
        info.textContent = t('acc.comparing');
        let d;
        try {
          const r = await fetch('/api/iptv/catalog?' + new URLSearchParams(
            {id:target.input.value, kind:row.kind, q:search.value.trim(), offset:'0'}));
          d = await r.json();
        } catch (e) { d = {ok:false}; }
        if (mine !== serial) return;
        if (!d.ok) { info.textContent = centralError(d) || d.error || t('iptv.catalog_error'); return; }
        info.textContent = !d.items.length ? t('dup.no_result')
          : accText(d.more ? 'dup.found_more' : 'dup.found', d.items.length);
        d.items.forEach(item => {
          const id = String(item.id);
          const pick = accEl('button', 'acc-result',
            item.name + (item.category ? ' · ' + item.category : '') + ' (' + id + ')');
          pick.type = 'button';
          pick.setAttribute('aria-pressed', String(select.value === id));
          pick.addEventListener('click', () => {
            fill([{id, name:item.name, category:item.category}]);
            select.value = id;
            select.dispatchEvent(new Event('change'));
            results.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b === pick)));
          });
          results.append(pick);
        });
      };
      search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(lookup, 250); });
      box.append(search, info, results);
      el.append(box);
      search.focus();
      return lookup();
    }), compare);
    el.append(left, select, right);
    return el;
  };
  const preselect = () => { choice = new Map(rows.filter(r => r.preselect).map(r => [r, r.preselect])); };
  const search = async () => {
    rows = []; choice = new Map();
    draw(true);
    if (source.input.value === target.input.value) { status.textContent = ''; return; }
    status.textContent = t('acc.comparing');
    const pair = source.input.value + target.input.value;
    let d;
    try {
      d = await apiPost('/api/iptv/duplicates', {source:source.input.value, provider:target.input.value});
    } catch (e) { d = {ok:false}; }
    if (pair !== source.input.value + target.input.value) return;
    if (!d.ok) { status.textContent = centralError(d) || d.error || t('acc.failed'); return; }
    rows = d.items;
    preselect();
    status.textContent = !rows.length ? t('dup.none') : d.truncated ? t('dup.truncated') : '';
    draw(true);
  };
  const more = accButton(t('dup.more'), () => draw(false));
  const apply = accButton('', async () => {
    const items = Array.from(choice, ([row, id]) => ({kind:row.kind, id:row.id, new_id:id}));
    status.textContent = t('acc.comparing');
    let d;
    try {
      d = await apiPost('/api/iptv/duplicates/apply', {source:source.input.value, provider:target.input.value,
        items, live_action:action.input.value});
    } catch (e) { d = {ok:false}; }
    if (!d.ok) { status.textContent = centralError(d) || d.error || t('acc.failed'); return; }
    await search();
    await loadUndo();
    status.textContent = [accText(action.input.value === 'add' ? 'dup.done_add' : 'dup.done', d.moved.live, d.moved.movies, d.moved.series),
      d.series_failed ? accText('dup.series_failed', d.series_failed) : '',
      d.episodes_missing ? accText('dup.episodes_missing', d.episodes_missing) : '',
      d.skipped_channels.length ? accText('dup.skipped', d.skipped_channels.join(', ')) : '',
      accText('acc.adopted', d.backup)].filter(Boolean).join(' ');
  }, 'btn-primary');
  const undo = accEl('div', 'acc-row');
  const loadUndo = async () => {
    let last = null;
    try { last = (await (await fetch('/api/iptv/duplicates/undo')).json()).last; } catch (e) {}
    undo.hidden = !last;
    undo.replaceChildren();
    if (!last) return;
    undo.append(accEl('span', 'acc-text', accText('dup.last', new Date(last.time * 1000).toLocaleString(),
      last.source.name, last.target.name, last.moved.live, last.moved.movies, last.moved.series)),
    accButton(t('dup.undo'), async () => {
      if (!confirm(t('dup.undo_confirm'))) return;
      status.textContent = t('acc.comparing');
      let d;
      try { d = await apiPost('/api/iptv/duplicates/undo', {id:last.id}); } catch (e) { d = {ok:false}; }
      if (d.ok) await search();
      await loadUndo();
      status.textContent = !d.ok ? d.error || t('acc.failed') : [
        accText('dup.undone', d.restored.live, d.restored.movies, d.restored.series),
        d.skipped.length ? accText('dup.undo_skipped', d.skipped.join(', ')) : '',
        accText('acc.adopted', d.backup)].filter(Boolean).join(' ');
    }));
  };
  undo.hidden = true;
  // The generic button helper re-enables the button; an empty choice must stay disabled.
  apply.addEventListener('click', () => setTimeout(count, 0));
  source.input.addEventListener('change', search);
  target.input.addEventListener('change', search);
  const grid = accEl('div', 'acc-two');
  grid.append(source.wrap, target.wrap);
  const tools = accEl('div', 'flex');
  tools.append(accButton(t('dup.all'), () => { preselect(); draw(true); }),
    accButton(t('dup.nothing'), () => { choice = new Map(); draw(true); }));
  const actions = accEl('div', 'flex');
  actions.append(apply, accButton(t('acc.close'), async () => { dialog.close(); await loadIptv(); }));
  dialog.append(accEl('p', 'card-desc', t('dup.hint')), undo, grid, action.wrap, tools, list, more, status, actions);
  return Promise.all([search(), loadUndo()]);
}

async function accHint(p, panel) {
  const key = 'e2proxy-iptv-separate-' + p.id;
  try {
    if (localStorage.getItem(key)) return;
    const r = await fetch('/api/iptv/duplicates/hint?provider=' + encodeURIComponent(p.id));
    const d = await r.json();
    const other = (d.others || [])[0];
    const kept = other && iptvProviders.find(o => o.id === other.id);
    if (!kept || !panel.isConnected) return;
    const box = accEl('div', 'acc-hint');
    box.append(accEl('b', '', accText('hint.title', p.name, other.name)),
      accEl('p', 'card-desc', accText('hint.same', other.same, other.total)));
    const actions = accEl('div', 'flex');
    const likely = other.same * 2 > other.total;
    actions.append(
      accButton(t('hint.renewal'), () => accAdopt(kept, p.id), likely ? 'btn-primary' : ''),
      accButton(t('hint.change'), () => accDuplicates(other.id, p.id), likely ? '' : 'btn-primary'),
      accButton(t('hint.keep'), () => { localStorage.setItem(key, '1'); box.remove(); }));
    box.append(actions);
    panel.prepend(box);
  } catch (e) { /* optional hint */ }
}
"""
