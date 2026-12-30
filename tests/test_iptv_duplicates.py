"""Duplicate search between two providers and moving the found selections."""
import json
import shutil
import subprocess

import pytest

from e2proxy import extensions, favorites, iptv_catalog, iptv_duplicates, iptv_vod, unified_channels
from test_iptv_access import call, catalogue, data, provider, store, vod  # noqa: F401

SAT = "1:0:1:1:2:3:4:0:0:0:"


@pytest.fixture
def vendors(data, monkeypatch):  # noqa: F811
    store(provider("old"), provider("new", username="n"))
    catalogue("old", ("live", "1", "DE: News HD"), ("live", "2", "Sport"), ("movies", "10", "Der Film (2020)"),
              ("movies", "12", "Weg"), ("series", "20", "Show"))
    catalogue("new", ("live", "71", "|DE| News FHD"), ("live", "72", "Sport"), ("live", "73", "sport"),
              ("movies", "90", "DE - Der  Film (2020)"), ("movies", "91", "Der Film (1999)"),
              ("series", "80", "SHOW"))
    vod("INSERT INTO movies VALUES ('old','10','Der Film (2020)','mkv')")
    vod("INSERT INTO movies VALUES ('old','12','Weg','mkv')")
    vod("INSERT INTO vod_memberships VALUES ('movies','old','10')")
    vod("INSERT INTO display_names VALUES ('old','movie','10','Mein Film')")
    vod("INSERT INTO series_rules VALUES ('old','20','Show','custom','[2]','[\"e1\",\"e9\"]')")
    vod("INSERT INTO vod_memberships VALUES ('series','old','20')")
    for ident, season, number in (("e1", 1, 1), ("e9", 1, 9), ("e21", 2, 1)):
        vod("INSERT INTO episodes VALUES ('old','20',?,'E',?,?,'mkv')", ident, season, number)
    (data / "favorites.json").write_text(json.dumps([
        {"ref": "iptv:old:1", "name": "News"},
        {"ref": SAT, "name": "Sport", "sources": ["iptv:old:2"]}]))
    monkeypatch.setattr(iptv_vod, "_load_series", lambda source, ident: {"name": "SHOW", "episodes": [
        {"id": f"n{s}{e}", "name": "E", "season": s, "episode": e, "extension": "mp4"}
        for s, e in ((1, 1), (1, 2), (2, 1), (2, 2))]})
    return data


PAIR = {"provider": "new", "source": "old"}


def chosen(*items):
    return [{"kind": kind, "id": old, "new_id": new} for kind, old, new in items]


def test_search_preselects_only_unique_exact_titles(vendors):
    result, status = call("POST", "/api/iptv/duplicates", PAIR)
    rows = {(row["kind"], row["id"]): row for row in result["items"]}
    assert status == 200 and len(rows) == 5
    summary = {key: (row["match"], [c["id"] for c in row["candidates"]], row["preselect"])
               for key, row in rows.items()}
    assert summary == {
        ("live", "1"): ("similar", ["71"], ""),
        ("live", "2"): ("name", ["72", "73"], ""),
        ("movies", "10"): ("similar", ["90"], ""),
        ("movies", "12"): ("", [], ""),
        ("series", "20"): ("name", ["80"], "80")}
    assert "secret" not in json.dumps(result)


@pytest.mark.parametrize("left,right,same", [
    ("DE: Das Erste ᴿᴬᵂ", "das erste uhd", True), ("[AT] ORF 1 HD", "ORF 1", True),
    ("Film (2020)", "Film", True), ("ORF 1", "ORF 2", False), ("1917", "1918", False), ("HD", "4K", False),
    ("Up - Oben", "Oben", False)])
def test_loose_titles(left, right, same):
    assert (iptv_catalog.loose_name(left)[0] == iptv_catalog.loose_name(right)[0]) is same


@pytest.mark.parametrize("action,ref,sources", [
    ("replace", "iptv:new:71", []), ("reserve", "iptv:new:71", ["iptv:old:1"]),
    ("add", "iptv:old:1", ["iptv:new:71"])])
def test_channel_actions(vendors, action, ref, sources):
    result, status = call("POST", "/api/iptv/duplicates/apply", {
        **PAIR, "items": chosen(("live", "1", "71")), "live_action": action})
    assert status == 200 and result["moved"] == {"live": 1, "movies": 0, "series": 0} and result["backup"]
    fav = next(f for f in favorites.get_favorites() if f["name"] == "News")
    assert fav["ref"] == ref and fav.get("sources", []) == sources
    assert favorites.source_refs(fav) == [ref, *sources]
    assert favorites.find_by_ref(favorites.get_favorites(), "iptv:old:1")["name"] == "News"
    unified_channels._validate_channel(fav)
    rows = call("POST", "/api/iptv/duplicates", PAIR)[0]["items"]
    row = next((r for r in rows if r["id"] == "1"), None)
    assert row is None if action == "replace" else row["linked"] == ["71"]


def test_added_source_never_belongs_to_two_channels(vendors):
    (vendors / "favorites.json").write_text(json.dumps([
        {"ref": "iptv:old:1", "name": "News"}, {"ref": "iptv:new:71", "name": "Other"}]))
    result, _ = call("POST", "/api/iptv/duplicates/apply", {
        **PAIR, "items": chosen(("live", "1", "71")), "live_action": "add"})
    assert result["moved"]["live"] == 0 and result["skipped_channels"] == ["News"]


def test_vod_moves_with_folder_title_and_episode_numbers(vendors):
    result, status = call("POST", "/api/iptv/duplicates/apply", {
        **PAIR, "items": chosen(("movies", "10", "90"), ("series", "20", "80"))})
    assert status == 200, result
    assert result["moved"] == {"live": 0, "movies": 1, "series": 1} and result["episodes_missing"] == 1
    assert vod("SELECT provider,item_id,name FROM movies ORDER BY item_id") == [
        ("old", "12", "Weg"), ("new", "90", "DE - Der  Film (2020)")]
    assert vod("SELECT provider,item_id,name FROM display_names") == [("new", "90", "Mein Film")]
    assert vod("SELECT provider,series_id,mode,seasons,episodes FROM series_rules") == [
        ("new", "80", "custom", "[2]", '["n11"]')]
    assert [row[0] for row in vod("SELECT episode_id FROM episodes ORDER BY 1")] == ["n11", "n21", "n22"]
    assert set(vod("SELECT * FROM vod_memberships")) == {("movies", "new", "90"), ("series", "new", "80")}


def test_unreachable_series_and_write_errors_lose_nothing(vendors, monkeypatch):
    def broken(*_):
        raise OSError("down")

    before = vod("SELECT * FROM series_rules"), vod("SELECT * FROM movies"), (vendors / "favorites.json").read_text()
    items = chosen(("movies", "10", "90"), ("live", "1", "71"))
    with monkeypatch.context() as patch:
        patch.setattr(favorites, "save_favorites", lambda channels: False)
        assert call("POST", "/api/iptv/duplicates/apply", {**PAIR, "items": items})[1] == 500
    monkeypatch.setattr(iptv_vod, "_load_series", broken)
    result, _ = call("POST", "/api/iptv/duplicates/apply", {**PAIR, "items": chosen(("series", "20", "80"))})
    assert result["series_failed"] == 1 and result["moved"]["series"] == 0
    assert before == (vod("SELECT * FROM series_rules"), vod("SELECT * FROM movies"),
                      (vendors / "favorites.json").read_text())


@pytest.mark.parametrize("body", [
    {}, {"items": []}, {"items": [{"kind": "x", "id": "1", "new_id": "71"}]},
    {"items": chosen(("live", "1", "absent"))}, {"items": chosen(("live", "1", "71"), ("live", "1", "72"))},
    {"items": chosen(("live", "1", "71")), "live_action": "delete"},
    {"items": chosen(("live", "1", "71")), "source": "new"}])
def test_invalid_requests_are_refused(vendors, body):
    before = (vendors / "favorites.json").read_text()
    assert call("POST", "/api/iptv/duplicates/apply", {**PAIR, **body})[1] == 400
    assert (vendors / "favorites.json").read_text() == before


def test_hint_only_for_an_imported_unused_provider(vendors):
    def hint(ident):
        request = extensions.Request("GET", "", {"provider": ident}, {}, "127.0.0.1", {})
        return iptv_duplicates.hint_api(request)["others"]

    assert [(o["id"], o["total"], o["same"]) for o in hint("new")] == [("old", 5, 0)]
    assert hint("old") == []


STUB = """<script>
localStorage.setItem('e2proxy-lang', 'en');
window.posts = [];
const row = (id, state, from) => ({id, state, from, url:'http://a.example', urls:['http://a.example'],
  username:'u-' + id, expires:'2030-01-31', jellyfin_url:'', max_connections:null, has_password:true});
const entry = (id, accesses) => ({id, name:id.toUpperCase(), url:'http://a.example', urls:['http://a.example'],
  username:'u', expires:'2030-01-31', has_password:true, warning:'gap', stream:false, record:false,
  catalog_limits_mb:{live:48, movies:48, series:48}, accesses});
const base = entry('one', [row('base', 'active', ''), row('next', 'planned', '2030-02-01')]);
const zero = {total:0, same:0, renamed:0, missing:0};
window.confirm = () => true;
window.fetch = async (url, options) => {
  const body = options && options.body ? JSON.parse(options.body) : null;
  if (body) window.posts.push([url, body]);
  let data = {ok:true, items:[], more:false};
  if (url === '/api/iptv/providers') data = {providers:[base, entry('two', [row('base', 'active', '')])]};
  else if (url.startsWith('/api/iptv/duplicates/hint'))
    data = {ok:true, others:[{id:'one', name:'ONE', total:4, same:4}]};
  else if (url === '/api/iptv/duplicates') data = {ok:true, truncated:false, items:[
    {kind:'live', id:'1', name:'<b>News</b>', match:'name', count:1, candidates:[{id:'7', name:'News', category:'DE'}],
     preselect:'7', linked:[]},
    {kind:'movies', id:'2', name:'Film', match:'similar', count:1, candidates:[{id:'8', name:'Film HD', category:''}],
     preselect:''}]};
  else if (url === '/api/iptv/duplicates/apply') data = {ok:true, backup:'b.tar.gz',
    moved:{live:1, movies:1, series:0}, skipped_channels:[], series_failed:0, episodes_missing:0};
  else if (url.endsWith('/adopt/preview')) data = {ok:true, counts:{live:{total:2, same:1, renamed:1, missing:0},
    movies:zero, series:zero}, differences:[{kind:'live', id:'1', name:'A', state:'renamed', new_name:'B'}],
    catalog_missing:[], moves:{live:1, movies:0, series:0}, route_dropped:false, needs_confirmation:true};
  else if (url === '/api/iptv/providers/adopt') data = {ok:true, backup:'b.tar.gz'};
  else if (url === '/api/iptv/providers/access') data = {ok:true, id:'next', provider:base};
  return {ok:true, json:async () => data};
};
</script>"""
PROBE = """<script>
const tick = () => new Promise(resolve => setTimeout(resolve, 60));
const press = (root, label) => { Array.from(root.querySelectorAll('button'))
  .find(b => b.textContent === label).click(); return tick(); };
const dialog = () => document.querySelector('dialog[open]');
const last = url => window.posts.filter(p => p[0] === url).slice(-1)[0][1];
(async () => { try {
  await tick(); await loadIptv(); await tick();
  const rows = document.querySelectorAll('#iptv-providers > details');
  const checks = [rows[0].textContent.includes('takes over on 2030-02-01'), rows[0].textContent.includes('No access covers'),
    rows[1].textContent.includes('How does “TWO” relate to “ONE”?')];
  await press(rows[0], 'Switch now');
  checks.push(last('/api/iptv/providers/access').from === 'now');
  await press(document.querySelectorAll('#iptv-providers > details')[0], '+ Add renewal');
  const inputs = dialog().querySelectorAll('input');
  checks.push(inputs[2].value === '2030-02-01', inputs[4].value === 'http://a.example');
  inputs[0].value = 'renewed'; inputs[1].value = 'pw';
  await press(dialog(), 'Save and test'); await tick();
  const saved = last('/api/iptv/providers/access');
  checks.push(saved.username === 'renewed' && saved.id === undefined, !dialog());
  await press(document.querySelectorAll('#iptv-providers > details')[1], 'Renewal of the same vendor');
  checks.push(dialog().textContent.includes('1 of 2 identical, 1 renamed'), dialog().textContent.includes('A → B'));
  dialog().querySelector('input[type=checkbox]').checked = true;
  await press(dialog(), 'Use as renewal');
  const adopted = last('/api/iptv/providers/adopt');
  checks.push(adopted.provider === 'one' && adopted.source === 'two' && adopted.confirm === true);
  await tick();
  await press(document.querySelectorAll('#iptv-providers > details')[1], 'Other vendor, find duplicates');
  checks.push(dialog().textContent.includes('<b>News</b>'), !!Array.from(dialog().querySelectorAll('button'))
    .find(b => b.textContent === 'Apply 1 selected'));
  const film = dialog().querySelectorAll('.acc-match select')[1];
  film.value = '8'; film.dispatchEvent(new Event('change'));
  await press(dialog(), 'Apply 2 selected'); await tick();
  const applied = last('/api/iptv/duplicates/apply');
  checks.push(applied.items.map(i => i.kind + i.id + i.new_id).join() === 'live17,movies28',
    applied.live_action === 'reserve', dialog().textContent.includes('Moved: 1 stations, 1 films'));
  await press(dialog(), 'Close');
  await press(document.querySelectorAll('#iptv-providers > details')[1], 'Keep separate');
  await loadIptv(); await tick();
  checks.push(!document.querySelector('.acc-hint'));
  document.body.dataset.uiResult = checks.join();
} catch (e) { document.body.dataset.uiError = e.stack || String(e); } })();
</script>"""


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("chromium")),
                    reason="headless Chrome/Chromium not installed")
def test_renewal_and_duplicate_dialogs_in_browser(monkeypatch, tmp_path):
    from e2proxy.webui import page_settings

    monkeypatch.setattr(page_settings, "get_config", lambda: {"receivers": []})
    page = tmp_path / "settings.html"
    page.write_text(page_settings.build_settings_ui(iptv_mode=True).replace("</head>", STUB + "</head>")
                    .replace("</body>", PROBE + "</body>"), encoding="utf-8")
    browser = shutil.which("google-chrome") or shutil.which("chromium")
    result = subprocess.run(
        [browser, "--headless", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
         "--host-resolver-rules=MAP * ~NOTFOUND", f"--user-data-dir={tmp_path / 'chrome'}",
         "--virtual-time-budget=8000", "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=60)
    assert f'data-ui-result="{",".join(["true"] * 17)}"' in result.stdout, result.stdout[-1500:]
