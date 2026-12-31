"""Duplicate search between two providers and moving the found selections."""
import json
import re
import shutil
import subprocess

import pytest

from e2proxy import (extensions, favorites, iptv, iptv_adopt, iptv_backup, iptv_catalog, iptv_duplicates, iptv_undo, iptv_vod,
                     sync_domains, unified_channels, xtream_gateway)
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
    vod("INSERT INTO vod_memberships VALUES ('movies','old','12')")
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
    assert set(vod("SELECT * FROM vod_memberships")) == {
        ("movies", "new", "90"), ("movies", "old", "12"), ("series", "new", "80")}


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


def exported(preferred="old"):
    """What gateway clients see: (kind, name) -> stream id."""
    _, movies, series, episodes = xtream_gateway._vod_snapshot({"id": preferred})
    return {**{("movie", item["name"]): item["stream_id"] for item in movies},
            **{("series", item["season"], item["episode_num"]): item["id"] for item in episodes}}, [
                item["series_id"] for item in series]


def move(*items, source="old", target="new", **options):
    result, status = call("POST", "/api/iptv/duplicates/apply", {
        "provider": target, "source": source, "items": chosen(*items), **options})
    assert status == 200, result
    return result


def test_gateway_ids_survive_moves_and_the_way_back(vendors, monkeypatch):
    """Jellyfin stores these IDs; without them every moved title fails until its next full sync."""
    before, shows = exported()
    move(("movies", "10", "90"), ("series", "20", "80"))
    for preferred in ("old", "new"):  # the gateway setting still names the old provider
        after, moved_shows = exported(preferred)
        assert moved_shows == shows
        assert {key: after[key] for key in before if key in after} == {
            key: value for key, value in before.items() if key != ("series", 1, 9)}
    # The other node gets the same identities through the synced selection.
    selection = sync_domains.vod_export()
    assert selection["movie/new/90"]["gateway"] == {"provider": "old", "id": "10", "episodes": {}}
    vod("DELETE FROM gateway_ids")
    assert exported()[0] != after
    assert sync_domains.vod_apply(selection) == [] and exported()[0] == after
    assert sync_domains.vod_export() == selection
    # Moving back ends at the natural IDs again.
    monkeypatch.setattr(iptv_vod, "_load_series", lambda source, ident: {"name": "Show", "episodes": [
        {"id": ident, "name": "E", "season": s, "episode": e, "extension": "mkv"}
        for ident, s, e in (("e1", 1, 1), ("e9", 1, 9), ("e21", 2, 1))]})
    move(("movies", "90", "10"), ("series", "80", "20"), source="new", target="old")
    again, _ = exported()
    assert again["movie", "Mein Film"] == before["movie", "Mein Film"]
    assert again["series", 2, 1] == before["series", 2, 1]
    assert vod("SELECT item_id FROM gateway_ids WHERE kind='movie'") == []


def test_gateway_ids_survive_a_renewal_takeover(vendors):
    before = exported()
    with iptv_vod._db() as db, db:
        iptv_adopt._move_vod(db, "old", "new")
    assert exported("new") == before


def test_series_exclusions_refuse_unsafe_moves_and_takeover(vendors):
    before = exported()
    with iptv_vod._db() as db, db:
        iptv_vod.store_series_exclusions(db, "old", "20", set(), {"e9"})
    result, status = call("POST", "/api/iptv/duplicates/apply", {
        **PAIR, "items": chosen(("movies", "10", "90"), ("series", "20", "80"))})
    assert status == 400 and "partial-removal exclusions" in result["error"]
    assert vod("SELECT item_id FROM movies WHERE provider='old' ORDER BY item_id") == [("10",), ("12",)]
    with iptv_vod._db() as db, db, pytest.raises(iptv_adopt.AdoptError, match="partial-removal"):
        iptv_adopt._move_vod(db, "old", "new")
    assert exported()[1] == before[1]
    assert vod("SELECT episodes FROM series_exclusions") == [('["e9"]',)]


def test_undo_keeps_series_given_exclusions_after_the_move(vendors):
    move(("series", "20", "80"))
    with iptv_vod._db() as db, db:
        iptv_vod.store_series_exclusions(db, "new", "80", set(), {"n11"})
    result, status = undo()
    assert status == 200 and result["restored"]["series"] == 0 and result["skipped"] == ["Show"]
    assert vod("SELECT provider,series_id FROM series_rules") == [("new", "80")]
    assert vod("SELECT episodes FROM series_exclusions") == [('["n11"]',)]


def test_reselected_original_does_not_break_the_gateway(vendors):
    move(("movies", "10", "90"))
    vod("INSERT INTO movies VALUES ('old','10','Original','mkv')")
    vod("INSERT INTO vod_memberships VALUES ('movies','old','10')")
    movies = {key: value for key, value in exported()[0].items() if key[0] == "movie"}
    assert len(movies) == len(set(movies.values())) == 3


def test_gateway_survives_deletion_of_its_provider(vendors):
    move(("movies", "10", "90"))
    iptv._write([provider("new", username="n")])
    assert xtream_gateway._provider({"provider_id": "old"})["id"] == "new"
    assert ("movie", "Mein Film") in exported("new")[0]


def test_invalid_synced_identity_is_refused(vendors):
    key, value = next(item for item in sync_domains.vod_export().items() if item[0].startswith("movie/"))
    for origin in ("x", {"provider": "old", "id": "../1", "episodes": {}}, {"provider": "old", "id": "1"}):
        assert sync_domains.vod_apply({key: {**value, "gateway": origin}}) == [key]


TABLES = ("movies", "series_rules", "episodes", "display_names", "vod_memberships", "gateway_ids",
          "backups")


def state(folder):
    return {table: sorted(vod(f"SELECT * FROM {table}")) for table in TABLES}, json.loads(
        (folder / "favorites.json").read_text())


def last_move():
    return iptv_undo.last_api(extensions.Request("GET", "", {}, {}, "127.0.0.1", {}))["last"]


def undo():
    return call("POST", "/api/iptv/duplicates/undo", {"id": last_move()["id"]})


@pytest.mark.parametrize("action", ["replace", "reserve", "add"])
def test_undo_restores_the_exact_state_without_the_provider(vendors, monkeypatch, action):
    favorites.save_favorites(favorites.load_favorites())
    first = state(vendors)
    move(("live", "2", "72"), live_action=action)
    second = state(vendors)
    move(("live", "1", "71"), ("movies", "10", "90"), ("movies", "12", "91"), ("series", "20", "80"),
         live_action=action)

    def expired(*_):
        raise OSError("expired")
    monkeypatch.setattr(iptv_vod, "_load_series", expired)
    assert last_move()["moved"] == {"live": 1, "movies": 2, "series": 1}
    result, status = undo()
    assert status == 200 and result["restored"] == {"live": 1, "movies": 2, "series": 1}
    assert result["skipped"] == [] and result["backup"] and state(vendors) == second
    assert undo()[1] == 200 and state(vendors) == first
    assert last_move() is None
    assert call("POST", "/api/iptv/duplicates/undo", {"id": "x"})[1] == 409


def test_undo_splits_merged_channels(vendors):
    (vendors / "favorites.json").write_text(json.dumps([
        {"ref": "iptv:old:1", "name": "News"}, {"ref": SAT, "name": "Sport"},
        {"ref": "iptv:new:71", "name": "Other"}]))
    favorites.save_favorites(favorites.load_favorites())
    first = state(vendors)
    move(("live", "1", "71"), live_action="replace")
    assert len(favorites.load_favorites()) == 2
    assert undo()[0]["restored"]["live"] == 2 and state(vendors) == first


def test_undo_keeps_later_edits(vendors):
    move(("live", "1", "71"), ("live", "2", "72"), ("movies", "10", "90"), ("movies", "12", "91"),
         ("series", "20", "80"), live_action="reserve")
    channels = favorites.load_favorites()
    channels[0]["name"] = "Renamed"
    channels[1]["sources"] = []
    favorites.save_favorites(channels)
    vod("UPDATE display_names SET name='Neuer Titel' WHERE item_id='90'")
    vod("DELETE FROM movies WHERE item_id='91'")  # unselected on purpose
    vod("UPDATE series_rules SET mode='all' WHERE series_id='80'")
    result, _ = undo()
    assert result["restored"] == {"live": 1, "movies": 1, "series": 0}
    assert result["skipped"] == ["Sport", "Weg", "Show"]
    channels = favorites.load_favorites()
    assert channels[0]["name"] == "Renamed" and favorites.source_refs(channels[0]) == ["iptv:old:1"]
    assert favorites.source_refs(channels[1]) == [SAT]
    assert vod("SELECT provider,item_id FROM movies") == [("old", "10")]
    assert vod("SELECT provider,item_id,name FROM display_names") == [("old", "10", "Neuer Titel")]
    assert vod("SELECT provider,series_id FROM series_rules") == [("new", "80")]


def links():
    return {key: value["id"] for key, value in iptv_backup.all_links(iptv_vod._db()).items()}


def test_backup_connection_moves_nothing(vendors):
    before = {table: vod(f"SELECT * FROM {table}") for table in TABLES[:-1]}
    result = move(("movies", "10", "90"), ("series", "20", "80"), live_action="add")
    assert result["moved"] == {"live": 0, "movies": 1, "series": 1}
    assert result["episodes_missing"] == 1
    assert {table: vod(f"SELECT * FROM {table}") for table in TABLES[:-1]} == before
    assert links() == {("movie", "old", "10"): "90", ("series", "old", "20"): "80"}
    rows = {row["id"]: row for row in call("POST", "/api/iptv/duplicates", PAIR)[0]["items"]}
    assert rows["10"]["linked"] == ["90"] and rows["12"]["linked"] == []
    vod("DELETE FROM backups WHERE kind='movie'")  # removed by hand: undo leaves it
    result = undo()[0]
    assert result["restored"]["series"] == 1 and result["skipped"] == ["Mein Film"] and links() == {}


def test_move_can_keep_the_old_provider_as_backup(vendors):
    move(("movies", "10", "90"), ("series", "20", "80"), live_action="reserve")
    assert links() == {("movie", "new", "90"): "10", ("series", "new", "80"): "20"}
    assert ("old", "20", 1, 1, "e1", "mkv") in vod(
        "SELECT provider,series_id,season,episode,episode_id,extension FROM backup_episodes")
    move(("movies", "90", "10"), source="new", target="old", live_action="replace")
    assert ("movie", "old", "10") not in links()  # an account is never its own backup


def test_failed_undo_changes_nothing_and_can_be_repeated(vendors, monkeypatch):
    move(("live", "1", "71"), ("movies", "10", "90"))
    before = state(vendors)
    with monkeypatch.context() as patch:
        patch.setattr(favorites, "save_favorites", lambda channels: False)
        assert undo()[1] == 500
    assert state(vendors) == before and undo()[1] == 200


def test_damaged_undo_list_does_not_block_moves(vendors):
    path = vendors / "iptv_undo.json"
    path.write_text('[{"id": 1}]')
    assert last_move() is None
    move(("movies", "10", "90"))
    assert last_move() and path.stat().st_mode & 0o777 == 0o600
    iptv._write([provider("new", username="n")])
    assert last_move() is None  # the old provider is gone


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
  if (url.startsWith('/stream?') || url.startsWith('/iptv/preview?')) {
    window.probed = [...(window.probed || []), url];
    return {ok:!url.includes('two'), status:503};
  }
  if (url.startsWith('/api/iptv/plex/series?')) {
    const other = url.includes('two') ? 'n' : 'o';
    return {ok:true, json:async () => ({ok:true, seasons:[{number:1, episodes:[
      ...(other === 'o' ? [{id:'o1', season:1, episode:1, extension:'mkv'}] : []),
      {id:other + '2', season:1, episode:2, extension:'mkv'}]}]})};
  }
  const body = options && options.body ? JSON.parse(options.body) : null;
  if (body) window.posts.push([url, body]);
  let data = {ok:true, items:[], more:false};
  if (url.startsWith('/api/iptv/catalog?')) {
    const q = new URLSearchParams(url.split('?')[1]);
    window.queries = [...(window.queries || []), q.get('kind') + ':' + q.get('q')];
    if (q.get('q') === 'Film') data = {ok:true, more:false, items:[
      {id:'8', name:'Film HD', category:''}, {id:'9', name:'<i>Film</i>', category:'Kino'}]};
  }
  else if (url === '/api/iptv/duplicates/undo') {
    if (body) { window.undone = true; data = {ok:true, backup:'u.tar.gz',
      restored:{live:1, movies:0, series:0}, skipped:['Film']}; }
    else data = {ok:true, last: window.moved && !window.undone ? {id:'m1', time:1893456000, action:'reserve',
      source:{name:'ONE'}, target:{name:'TWO'}, moved:{live:1, movies:1, series:0}} : null};
  }
  else if (url === '/api/iptv/providers') data = {providers:[base, entry('two', [row('base', 'active', '')])]};
  else if (url.startsWith('/api/iptv/duplicates/hint'))
    data = {ok:true, others:[{id:'one', name:'ONE', total:4, same:4}]};
  else if (url === '/api/iptv/duplicates') data = {ok:true, truncated:false, items:[
    {kind:'live', id:'1', name:'<b>News</b>', match:'name', count:1, candidates:[{id:'7', name:'News', category:'DE'}],
     preselect:'7', linked:[]},
    {kind:'movies', id:'2', name:'DE - Film (2020)', match:'similar', count:1, candidates:[{id:'8', name:'Film HD', category:''}],
     preselect:''}]};
  else if (url === '/api/iptv/duplicates/apply') { window.moved = true; data = {ok:true, backup:'b.tar.gz',
    moved:{live:1, movies:1, series:0}, skipped_channels:[], series_failed:0, episodes_missing:0}; }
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
  const line = dialog().querySelectorAll('.acc-match')[1];
  await press(line, 'Search by hand');
  checks.push(window.queries.filter(q => q !== 'live:').join() === 'movies:Film', line.textContent.includes('2 found, choose one:'));
  const field = line.querySelector('input[type=search]');
  field.value = 'nothing'; field.dispatchEvent(new Event('input'));
  await new Promise(resolve => setTimeout(resolve, 400));
  checks.push(line.textContent.includes('Nothing found in the catalogue'));
  field.value = 'Film'; field.dispatchEvent(new Event('input'));
  await new Promise(resolve => setTimeout(resolve, 400));
  await press(line, '<i>Film</i> · Kino (9)');
  checks.push(film.value === '9');
  const compare = async label => { await press(line, 'Compare'); await new Promise(r => setTimeout(r, 300));
    const box = Array.from(document.querySelectorAll('dialog[open]')).pop(), said = box.textContent;
    await press(box, label); return said; };
  const said = await compare('Correct match');
  checks.push(said.includes('cannot play the format') && said.includes('(HTTP 503)') && said.includes('<i>Film</i>'),
    ['one&kind=movie&id=2', 'two&kind=movie&id=9'].every(p => window.probed.some(u => u.endsWith(p))),
    film.value === '9');
  await compare('Wrong match');
  checks.push(film.value === '' && !!Array.from(dialog().querySelectorAll('button')).find(b => b.textContent === 'Apply 1 selected'));
  film.value = '9'; film.dispatchEvent(new Event('change'));
  const sides = [{provider:'one', id:'5'}, {provider:'two', id:'6'}];
  const episodes = await accComparePair({kind:'series'}, sides), live = await accComparePair({kind:'live'}, sides);
  checks.push(episodes[0].includes('id=o2') && episodes[1].includes('id=n2') && episodes.note === 'Season 1, episode 2',
    live[1].includes('ref=iptv%3Atwo%3A6') && live[1].includes('exact=1'));
  await press(dialog(), 'Apply 2 selected'); await tick();
  const applied = last('/api/iptv/duplicates/apply');
  checks.push(applied.items.map(i => i.kind + i.id + i.new_id).join() === 'live17,movies29',
    applied.live_action === 'reserve', dialog().textContent.includes('Moved: 1 stations, 1 films'));
  checks.push(dialog().textContent.includes('ONE → TWO. 1 stations, 1 films'));
  await press(dialog(), 'Undo'); await tick();
  checks.push(last('/api/iptv/duplicates/undo').id === 'm1',
    dialog().textContent.includes('Undone: 1 stations, 0 films') && dialog().textContent.includes('as they are: Film'),
    !Array.from(dialog().querySelectorAll('.acc-row')).some(r => !r.hidden));
  await press(dialog(), 'Close');
  for (const [label, action] of [['Move to a new provider …', 'replace'], ['Set up a backup connection …', 'add']]) {
    await press(document.querySelectorAll('#iptv-providers > details')[0], label);
    await press(dialog(), 'Apply 1 selected'); await tick();
    const sent = last('/api/iptv/duplicates/apply');
    checks.push(sent.live_action === action && sent.source === 'one' && sent.provider === 'two',
      dialog().textContent.includes(action === 'add' ? 'Backup connection added: 1 stations' : 'Moved: 1 stations'));
    await press(dialog(), 'Close');
  }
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
         "--virtual-time-budget=15000", "--dump-dom", page.as_uri()],
        capture_output=True, text=True, timeout=60)
    assert f'data-ui-result="{",".join(["true"] * 35)}"' in result.stdout, str(re.findall(r"data-ui-(?:result|error)=.{0,300}", result.stdout)[:2])
