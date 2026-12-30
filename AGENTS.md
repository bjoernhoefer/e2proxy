# AGENTS.md – e2proxy

Binding rules for humans and coding agents. Read `.specify/memory/constitution.md` first
(reliable · slim · fast · durable · modular), then this file.

## Design principles
- **Standalone first.** e2proxy must stay usable by anyone as a single node with role `sat`, `iptv`
  or `both`. A fresh install (no peers, no token, no sync) behaves like a classic single instance.
- **Multi-node is opt-in.** Peers, config sync, cross-site routing and relaying are inert until
  configured; their UI appears only when they are in use.
- **No environment in code.** Sites, IP ranges, hosts, VPN/WireGuard, cloud (Azure) and relay
  choices live in configuration or the deployment repo, never as hard-coded defaults.
- **Role decides behaviour.** A node shows and runs only what its role needs (`sat`: no IPTV/VOD/
  gateway; `iptv`: no receivers required).
- **Test the single node.** Every feature is tested standalone for each role, not only in the
  owner's multi-site setup.

## Layout
| Path | Concern |
|------|---------|
| `e2proxy/app.py` | start-up wiring (`run`), `--selfcheck`, `main` |
| `e2proxy/http_proxy.py` | `ProxyHandler` – legacy routes; dispatches to `extensions` first |
| `e2proxy/extensions.py` | **open interface**: `@route(method, path, extension)`, `Extension(name, start, enabled)` |
| `e2proxy/receivers.py`, `switching.py`, `streaming.py` | tuner allocation (refcount/epoch), zap tuning, ffmpeg/passthrough |
| `e2proxy/epg.py`, `recordings.py`, `openwebif.py`, `hdhr.py`, … | EPG, recordings, OpenWebif / Plex emulation |
| `e2proxy/sync.py`, `sync_domains.py` | opt-in leaderless config sync: engine (versions, merge, conflicts, peer endpoint, thread) and shared-domain adapters (favorites, bouquets, profiles, logos, IPTV providers, Xtream) |
| `e2proxy/iptv_access.py`, `iptv_adopt.py`, `iptv_duplicates.py`, `iptv_undo.py`, `iptv_backup.py`, `webui/iptv_accesses_ui.py` | dated provider accesses, takeover of a second entry, move to another provider and its undo, backup connection of movies/series |
| `e2proxy/central_catalog.py` | one IPTV catalogue for several nodes: owner choice, peer queries, rows of selected entries |
| `e2proxy/backup.py`, `webui/backup_ui.py` | configuration backups (pre-rollout + manual, retention, optional encryption) and Settings → Backup tab |
| `e2proxy/recorder/` | optional integrated recorder (ex e2recorder): `engine` (logic, injectable I/O), `matching` (pure), `store`, `routes`, `ui` |
| `e2proxy/webui/` | server-rendered pages + JS self-check |
| `tests/` | pytest suite (unit, regression, HTTP, WebUI JS parse) |
| `selftest.py` | container selftest (CI + pi-deploy) |
| `deploy/` | `targets.json` (rollout hosts), `resolve_targets.py`, emergency `manual-deploy.sh`, Grafana |

## Adding a feature as an extension
```python
from e2proxy import extensions
extensions.register(extensions.Extension(name="foo", start=_start, enabled=lambda: cfg_on()))

@extensions.route("GET", "/api/foo/items", "foo")      # trailing "/" = prefix route
def items(req):                                         # req.method/path/query/data/client_ip, req.arg()
    return {"items": []}                                # dict/list → JSON, str → HTML, (payload, status)
```
Routes of a disabled extension 404; `start` runs once in `app.run` (and again on enable).

## Personas (reviewers) – `.github/agents/`
DVB & streaming specialist · Raspberry Pi enthusiast · Python developer · UI developer ·
Documentation & QA. Every PR states which personas reviewed it. Documentation & QA decides
minor/major, bumps `VERSION` (`e2proxy/version.py`) and adds the changelog entry on the Help page
(`e2proxy/webui/page_help.py` – the project's existing changelog; deliberately no separate
`CHANGELOG.md`).

## Commands
```bash
pip install pytest ruff
ruff check e2proxy tests selftest.py deploy
pytest -q
E2PROXY_DATA_DIR=$(mktemp -d) python -m e2proxy --selfcheck
E2PROXY_DATA_DIR=$(mktemp -d) python -m e2proxy            # dev server on :8888
docker build -t e2proxy:dev . && docker run -d --name e2 e2proxy:dev && docker exec e2 python3 /app/selftest.py
```

The real configuration is host-local persistent data, not a test fixture: on
`wien-streamer`, `/home/pi/e2proxy/data/config.json` was confirmed present and
valid JSON on 2026-12-05; `config_default.json` was absent. Tests and CI must not
depend on either host file or real credentials. Use an isolated temporary data
directory and synthetic configuration when a test needs one. A missing default
config is logged on a fresh data directory, but is not itself a selfcheck failure.

<!-- pi-ops-template: agents-deploy v1 · Source: bjoernhoefer/raspberrypi_management templates/app/AGENTS.deploy.md -->
## Deployment (pi-ops standard)

This app is deployed to a Raspberry Pi following the central standard
[`bjoernhoefer/raspberrypi_management` → `docs/standards/app-cicd.md`](https://github.com/bjoernhoefer/raspberrypi_management/blob/main/docs/standards/app-cicd.md).
Read it via `gh api repos/bjoernhoefer/raspberrypi_management/contents/docs/standards/app-cicd.md --jq .content | base64 -d`.

- **App ID / host:** `e2proxy` on `wien-streamer` (entry in `inventory/apps.yml` of raspberrypi_management)
- **Flow:** push to `main` → `test.yml` → arm64 image `ghcr.io/bjoernhoefer/e2proxy` → runner
  `wien-streamer-deploy-e2proxy` → `sudo -n -u pi /usr/local/bin/pi-deploy e2proxy <image@digest> <sha>`
- **Multiple Pis:** the deploy job is a matrix over `deploy/targets.json` (`host`, `runner_label`,
  `deploy_user`, `enabled`). New host = add the app to that host in the inventory, install its deploy
  runner (label `deploy-e2proxy-<host>`), add the entry. Manual runs: `workflow_dispatch` input
  `hosts` = `all` | `none` | `host1,host2`. One failing host does not stop the others.
- **Never** change the per-host steps of the `deploy` job in `build-deploy.yml`, add self-hosted jobs elsewhere,
  SSH into the Pi, or bypass `pi-deploy`. Changes to guardrails, memory budget or selftest command go through a PR to
  `inventory/apps.yml` in raspberrypi_management. Emergency only: `deploy/manual-deploy.sh` on the Pi.
- **Shared guardrails (enforced on the Pi):** RAM (MemAvailable), CPU load, temperature, disk, undervoltage,
  memory budget 512 MB RSS, restarts during observation → otherwise automatic rollback.

### App-specific quality gates ("intelligence" of this app)
Media Management tabs share the same navigation geometry, typography and content alignment;
switching tabs must not visibly shift the shared header or navigation.

| Area | Must hold | Tested by |
|------|-----------|-----------|
| Health | `/api/health` answers < 1.5 s without touching receivers | `tests/test_http.py`, selftest `health`, image HEALTHCHECK |
| Selftest isolation | synthetic selftest checks never alter the installation's persistent data | `tests/test_http.py`, container selftest |
| WebUI | every page renders; all inline JS parses; no undefined handlers | `tests/test_webui.py` (node), `--selfcheck`, selftest `ui`/`webui-selfcheck` |
| Card layout | home, media management, settings tabs and Help allow browser-local reordering and reset without changing application configuration; moving the home player never reconnects it | `tests/test_webui.py`, selftest `ui` |
| Transcoding | ffmpeg with libx264 + aac works in the image | selftest `transcode` |
| Tuner sharing | a tuner is freed only by its last user; stale epochs ignored | `tests/test_core.py` |
| Receiver roles | Stream/Record receiver preferred for its task, one per role, fallback → rest; legacy `default` flag migrated + removed; locked receiver never streams live, only records as last resort | `tests/test_core.py`, `tests/test_http.py`, `tests/test_webui.py` (node click test) |
| Bouquet browser | SAT/IPTV bouquets are listed without loading their IPTV channels; the favorites page expands bouquets inline; channel pages are bounded; provider memberships and favorites remain distinct | `tests/test_iptv.py`, `tests/test_webui.py`, selftest `ui`/`iptv-catalog` |
| OpenWebif | `e2length` is `MIN:SS`; XML/JSON channel/bouquet lists prohibit HTTP caching, reflect changes independently for each client and log client IP + response revision; one favorite snapshot per response; full XML sync preserves nested favorites with empty receiver bouquets | `tests/test_core.py`, `tests/test_openwebif.py`, selftest `openwebif-favorites` |
| Plex lineup | service identifiers, stream URLs and XMLTV associations remain stable across favorite changes | `tests/test_core.py`, `tests/test_plex_contract.py`, selftest `plex-lineup` |
| Plex logos | XMLTV uses public URLs; optional loopback-only port 8889 serves cached/custom images under stable opaque names for a public HTTPS tunnel, with no config/API access | `tests/test_core.py`, `tests/test_logo_server.py`, selftest `plex-logos` |
| IPTV account | multiple separate provider credentials; legacy account preserved; up to 16 saved URLs with one manually selected active server; new URLs require password confirmation; expiry warns without blocking; optional provider details exclude secrets | `tests/test_iptv.py`, `tests/test_webui.py`, selftest `iptv-settings` |
| IPTV renewals | provider ID stable, top-level fields stay access 1 for older nodes; switch on the local date, earlier only on clear credential rejection and a working successor, never on timeout/429/5xx/busy; no password in any answer; takeover writes a backup and restores everything on error | `tests/test_iptv_access.py`, selftest `iptv-accesses` |
| IPTV duplicates | only one exact title is preselected, nothing moves without a click; series without matching episodes stay; backup first; manual search shows a visible result list; the last 5 moves can be undone in order without contacting the old provider, later edits win and are named, local list only; gateway IDs of moved movies/series/episodes never change | `tests/test_iptv_duplicates.py`, selftest `iptv-duplicates`/`iptv-undo` |
| IPTV backup connection | move, move + backup and backup only are separate choices for channels, movies and series; the backup opens only when the main provider is full, refuses or is unreachable, limits count per provider; mid-file only with the same file size, a viewer stays on the file it started; sizes and usage stay with the main title, the main refusal is reported; titles with a backup are never redirected by the gateway; preview, compare (`exact=1`) and peer exits never fail over; synced, episode table local; compare players stop on close | `tests/test_iptv_backup.py`, `tests/test_iptv_duplicates.py` (browser), `tests/test_xtream_gateway.py`, `tests/test_iptv.py`, selftest `iptv-backup` |
| Central catalogue | inert without peers and token; auto only with exactly one pure IPTV peer; an outage is reported, never replaced by a local search or a moved owner; no URLs/credentials on the link; selected entries play without the owner; local catalogue deleted only after confirmation | `tests/test_central_catalog.py`, `tests/test_webui.py` (node), selftest `central-catalog` |
| IPTV slots | main page does not display or poll provider capacity | `tests/test_webui.py`, selftest `ui` |
| IPTV favorites | add from main page without overwriting existing favorites or duplicating alternative sources | `tests/test_iptv.py`, `tests/test_webui.py` (browser), selftest `iptv-favorite` |
| IPTV catalogue | bounded size check; per-provider 1–256 MiB limits per category; sequential incremental JSON parsing; 256 MiB total download / 512 MiB scratch-db caps; one-hour private staging; failed refresh preserves the affected part | `tests/test_iptv.py`, `tests/test_webui.py`, selftest `iptv-catalog` |
| IPTV catalogue refresh | one-click refresh on the provider card and VOD page, nightly 03:00–06:00 system-time attempts on IPTV nodes; defer for active or unknown provider status and local activity; automatic refresh pauses for unavailable configured peers and IPTV-capable peers with their own catalogue, and never runs on a node using another node's catalogue; local schedule state only; an EPG failure after all three catalogue parts shows a partial-success warning and preserves the previous EPG | `tests/test_iptv.py`, `tests/test_webui.py`, selftest `iptv-catalog`/`ui` |
| IPTV diagnostics | explicit credential-bearing URL copy and bounded raw downloads; private temporary files cleaned; per-provider schema notes are documentation only | `tests/test_iptv.py`, `tests/test_webui.py`, selftest `iptv-catalog` |
| IPTV VOD for Plex | only selected movies/episodes appear in the read-only `/iptv/plexfs/` tree (stable names, real container extension, rclone-parseable autoindex); selections editable/removable directly, bound to their provider, removal works after provider deletion; future items follow whole-series/season rules; HEAD answered from the size cache without a provider connection; sizeless files hidden until probed, failed probes back off (10 min → ≤ 1/day); single Range passthrough; configurable connection limit per provider (default 1) answers 503 within 3 s, same-file requests pre-empt; legacy `.strm` export removed on start; real Plex compatibility explicitly unverified | `tests/test_iptv_vod.py`, `tests/test_webui.py` (browser edit/remove), selftest `iptv-vod` |
| IPTV workspace & delivery | `/iptv` is the only IPTV page (VOD, hybrid TV favorites, provider/settings controls); `/settings` has no IPTV controls, `/favorites` + `/settings/senders` redirect; every logo links to `/`; preview streams catalogue movies/episodes under the shared connection limit without recording sizes/probes; new VOD selections read one byte and require positive size; per-title HTTP/empty/connection failures visible; cached size is not proof of delivery; playback slots and probe backoff preserved | `tests/test_iptv_vod.py`, `tests/test_http.py`, `tests/test_webui.py` (browser), selftest `ui`/`iptv-vod` |
| Log filtering | live and file history can be filtered by component; legacy untagged lines remain visible; selftest reads a bounded recent slice, and rotation preserves legacy archives | `tests/test_http.py`, selftest `log-filter` |
| IPTV playback/recording | bounded public redirects; one IPTV WebUI transcode at a time without a SAT tuner; WebUI tries the `web-direct` fMP4 remux first (no slot), falls back to the selected transcode, and the player watchdog waits 15 s/45 s for a start before treating 10 s without progress as a stall; other clients retain passthrough; stream/record roles win among confirmed alternatives, SAT is fallback; provider 403/429/503/errors and a busy transcoder fall through to the next source, the last refusal is reported only after all sources (HTTP and OpenWebif); each node fails over across the active, saved and alternative server of a provider (429 stops) and remembers the working one locally in `iptv_servers.json` (never synced); WebUI/playlist/Xtream host follows a private non-forwarded request Host on the proxy port; Dream Player and Plex keep stable favorite IDs | `tests/test_iptv.py`, `tests/test_webui.py`, `tests/test_core.py`, `tests/test_plex_contract.py`, selftest `iptv-playback`/`iptv-servers`/`transcode`, `tests/test_iptv_servers.py` |
| Favorite bouquets / live TV | named CRUD-sortable bouquets replace TV folders; custom members are not duplicated in Favoriten; independent bouquet/channel Jellyfin, Plex and Enigma buttons, no duplicate Jellyfin mode dropdown (new bouquets all off; legacy Plex/Enigma on); legacy Jellyfin all-channel export becomes explicit selection on first channel edit, retaining other members; Plex identities and named OpenWebif bouquet refs survive rename/order; deleting the last custom membership restores Favoriten; gateway live `num` follows bouquet/channel order; editable custom names survive repair; legacy playlists answer 410; raw SAT/IPTV shares one upstream without ffmpeg (≤ 8 MiB per client / 32 MiB total, exact accounting; a full client queue pauses the upstream so a provider start burst arrives without a gap – ≤ 30 s for a lone client, ≤ 3 s per 60 s when it holds up others – and only then skips its backlog with TS resync, dropped after > 8 skips in 60 s; the last viewer leaving shuts the upstream socket down) | `tests/test_jellyfin.py`, `tests/test_iptv.py`, `tests/test_plex_contract.py`, `tests/test_webui.py`, selftest `jellyfin`/`plex-lineup` |
| Unified TV / source policies | one stable logical channel with multiple explicit SAT/IPTV sources; existing bouquets/exports preserved, no automatic merge; hard profile permissions precede longest-prefix site ordering, no unlisted fallback; synchronized policies, local receiver/secret/availability state; exact authenticated relay cannot reroute, requires advertised capability and a dedicated endpoint even after peer rollback; manual EPG independent of video; actual logos only; compact paginated TV list and focused phone details | `tests/test_unified_channels.py`, `tests/test_source_policy.py`, `tests/test_live_sources.py`, `tests/test_peer_relay.py`, `tests/test_node.py`, `tests/test_online_epg.py`, `tests/test_media_ui.py`, selftest `unified-channels`/`node` |
| Media source picker | favorite SAT/IPTV sources first, then SAT bouquets and IPTV provider before bouquet; search all SAT and configured IPTV catalogues across selections (SAT-only searches SAT); paginated results, labeled identities, explicit node/receiver selection | `tests/test_media_ui.py`, selftest `unified-channels`/`ui` |
| Xtream gateway | private authenticated client, private unauthenticated settings; shared or exclusive provider; active URL or explicit legacy override; selected folders and Jellyfin-enabled favorites only; selections of every configured provider are exported (preferred one first, each with its own account), and a title keeps its first exported ID when it moves to another provider (synchronized `gateway` origin); SAT raw passthrough, direct redirects for selected IPTV/VOD; HTTP exposure and advisory connection limits disclosed; filtered XMLTV, bounded snapshots | `tests/test_xtream_gateway.py` (ffprobe), `tests/test_xtream_config.py`, `tests/test_iptv_vod.py`, `tests/test_webui.py`, selftest `xtream`/`iptv-favorite` |
| VOD display names | optional per selected movie/series (empty = provider title); used by Xtream gateway, plexfs and list; survives provider refresh/re-selection, dropped on removal; rename changes the gateway fingerprint and series `last_modified` so Jellyfin re-syncs; no `/`, `\\`, control chars, ≤ 200 chars | `tests/test_iptv_vod.py`, `tests/test_xtream_gateway.py`, `tests/test_webui.py` (browser), selftest `iptv-vod` |
| Jellyfin auto-sync | optional; debounced (~30 s) trigger of Jellyfin task `XtreamLibrarySync` only when the gateway VOD selection fingerprint changes; favorite/folder/gateway saves start `RefreshGuide` only when the exported live channel fingerprint changes, plus one follow-up after 16 min (plugin channel cache), postponed until Jellyfin's 1-h XMLTV cache of a pre-change gateway guide fetch has expired, superseded by newer changes; each guide refresh first clears the plugin's live-TV/Epg.xml cache (`RefreshCache`, failure ignored); after the task completes, deletes only items with this gateway account's stream URLs: folders whose streams all exist in a newer sibling folder (rename duplicates) and folders/episodes no longer exported (orphans; none while the export is empty), ≤ 20 folders / 200 episodes per pass, otherwise none; one further sync after a removal because the plugin skips titles whose outdated folder still existed; API key write-only (never returned/logged), file 0600, redirects not followed; failures only logged | `tests/test_jellyfin_sync.py`, selftest `jellyfin-sync` |
| EPG | provider XMLTV merges by provider channel ID, works without SAT, and a run without data keeps the previous EPG; simple DOCTYPE allowed without fetching external DTDs or permitting internal entities; provider XMLTV streamed (≤ 256 MiB), filtered to favorites (by ID or display name) and unfinished programmes (≤ 64 MiB), refreshed ≤ every 20 h, never at start-up; duplicate programmes (same channel/title, start ≤ 5 min apart) dropped; gateway guide falls back to the linked SAT EPG for favorites without own programmes | `tests/test_core.py`, `tests/test_iptv.py`, `tests/test_channel_media.py`, selftest `iptv-xmltv`/`jellyfin` |
| Logos & EPG | `/iptv?tab=logos` (not Settings) manages favorite logos; logo alias stored once and reused, automatic name match (also via display name); Xtream `stream_icon` filled; IPTV EPG priority Xtream → linked SAT (`epg_ref`) → online; invalid `epg_ref` rejected/dropped | `tests/test_channel_media.py`, `tests/test_webui.py` (browser), selftest `channel-media`/`ui` |
| Backups | automatic backup of the previous build's data before config load/migration when the build id changes (newest 10 auto kept); manual backups pruned daily (> 6 months or > 10); config files only, no caches; optional pfSense/OPNsense-compatible `openssl enc` encryption (streamed, no plain-text temp file; damaged password file never downgrades to plain text), password never returned; damaged SQLite skipped; ≥ 64 MB free required; download/delete only for validated, non-symlink names | `tests/test_backup.py`, `tests/test_webui.py` (node), selftest `backup`/`ui` |
| Node roles | `both` default changes nothing; `sat` skips IPTV sources/VOD jobs/provider EPG, `iptv` never tunes a receiver; `node.json` 0600, local, in backups; peer token write-only (env override), `/api/node/info` 401 without it; settings API private direct clients only; peer check ≤ 3 s, no redirects | `tests/test_node.py`, `tests/test_iptv.py`, `tests/test_webui.py` (node), selftest `node` |
| Config sync | inert (no file, no thread, peer endpoint 404) unless `sync` + token + peer; leaderless pull-only anti-entropy, per-item version vector + HLC, newer concurrent edit wins and the loser is logged (≤ 50, clearable, no secret values); normalisation never ping-pongs; IPTV providers (password exact) and Xtream only to `iptv`/`both` peers; local profiles neither sent nor overwritten; receivers/recorder/keys/node.json never shared; peer data strictly validated (≤ 8 MiB doc, ≤ 256 KiB item, logo blobs ≤ 1 MiB PNG + SHA-256); backup before the first join apply; tombstones 90 days; ETag/304 | `tests/test_sync.py`, `tests/test_webui.py` (node), selftest `sync` |
| SAT relay & peer EPG | inert without token + peers (v9.5 behaviour); SAT source on an `iptv` node or with no free local receiver relays `/stream` from a `sat`/`both` peer (same client site first, role cached 60 s, probed lazily); 429/503/connect failure → next peer, all failed → 503; `X-E2proxy-Relay` requests are never relayed again; plain byte copy (64 KiB chunks), upstream closed on client disconnect; EPG run without usable receivers merges SAT events from a peer's token-protected `POST /api/node/epg` (≤ 16 MiB, cached events only); last known SAT events persisted (`epg_sat_events.json`, atomic, 0600) and kept when no peer delivers; `iptv` nodes never query/zap receivers for EPG | `tests/test_peer_relay.py`, selftest `peer-relay` |
| IPTV orchestration | with a peer of role `iptv` and `iptv_relay` auto, IPTV live is relayed (token + loop guard, shared per channel); refusal → next source, never local; unreachable → configurable local/none; no `iptv` peer → local as before; optional per-account `max_connections` shares the same channel and answers 503 with reason for another; gateway `delivery` redirect (default) or proxy; `/api/iptv/connections` JSON/Prometheus without credentials, private or token only; main page IPTV bar lists only this node's provider connections (no relay hubs) with viewers and stops it (frees the slot) via `/api/iptv/streams[/stop]`, private or token only; WebUI player reconnects ≤ 3× after a 10 s stall and its new request replaces the same client's own IPTV transcode (never another client's); HTTP-library User-Agents are replaced upstream | `tests/test_peer_relay.py`, `tests/test_iptv_pool.py`, `tests/test_xtream_gateway.py`, `tests/test_node.py`, `tests/test_jellyfin.py`, `tests/test_webui.py` (browser), selftest `iptv-pool`/`peer-relay`/`jellyfin` |
| IPTV traffic route | opt-in per provider (`iptv_routes` in local `node.json`), default direct; live, VOD and size probes leave through one peer that connects directly with its own account; no URL/password crosses the link; never a silent direct fallback; exit needs token + relay header, IPTV role and capability `iptv_exit_v1`, refuses providers it routes itself (no loops); original provider status preserved; routed probe problems cause no backoff; gateway proxies routed providers; usage booked only at the viewer's site | `tests/test_iptv_route.py`, `tests/test_node.py`, `tests/test_xtream_gateway.py`, `tests/test_webui.py` (node), selftest `iptv-route` |
| Usage report | SAT and IPTV are separate; live TV books on stream end, e2proxy's own recordings never; VOD Range requests of one client and title merge into one session (gaps ≤ 2 min count, pauses capped at 2 min, ≥ 60 s and ≥ 8 MiB, probes/scans excluded); episodes grouped by series; SAT = totals − IPTV on load (pre-v9.11 data, rollback); damaged file kept aside; redirect delivery is disclosed as not measurable; no URLs/credentials stored | `tests/test_usage.py`, `tests/test_webui.py`, selftest `usage` |
| Package | every module imports standalone (no import-order cycles) | `tests/test_package.py` |
| Recorder | optional; API 404 when off; dedupe, skip, keep-last, recovery | `tests/test_recorder.py`, `tests/test_http.py` |
| Rollout targets | `deploy/targets.json` valid, input sanitised | `tests/test_deploy.py` |
| Coordinated release | optional immutable multi-architecture image goes to Azure before Pi; exact dispatch run, successful Azure vm deploy step and SHA checked; actual Pi deploy step must succeed, health/version checked by selftest; failures/partial release reported, no cross-host atomicity | `tests/test_coordinated_release.py`, selftest `health`/`version` |
| Manual promotion | push pause is build-only, explicit dispatch overrides it; prebuilt OCI index and both configs match full main SHA and branch before Pi deploy, no layers; operator verifies Azure without token-backed coordination | `tests/test_deploy.py`, `tests/test_release_image.py` |

### Resource profile
- Card customization runs only in the browser and stores short per-page order lists in localStorage; it adds no server worker or persistent server data.
- Unified TV: bounded in-memory policy resolution, paginated channel/source views and existing stream pools; no permanent availability polling or new transcoder. Proxy delivery adds network traffic on the traversed gateway/peer links; direct IPTV delivery cannot be measured or stopped locally. Online XMLTV uses bounded streamed refreshes and a cache, not network work when opening the editor.
- Idle: ~110 MB RSS · Peak: + ~80–150 MB per transcoding ffmpeg (estimate – ⚠️ OFFEN: measure on the Pi) (passthrough: ~5 MB + ≤ 24 MB jitter buffer per stream)
- OpenWebif list diagnostics hash the already-buffered response once and add one log line per client list request; no per-client cache, persistent state or background thread (health probes log at DEBUG).
- WebUI direct play (`web-direct`) copies video and encodes only audio: one light ffmpeg (~20–40 MB, low CPU) per browser viewer, not limited by the transcode slot; the browser keeps ≤ ~45 s of MSE buffer (trimmed to 30 s behind playback).
- Heavy operations: transcoding (one IPTV WebUI transcode, independent of SAT tuners), EPG refresh, compression of recordings, IPTV catalogue staging (SAT bounded by tuner count; compression by scheduled window; 256 MiB total temporary catalogue data; JSON parsing is incremental), provider EPG download during the EPG run (streamed, filtered on the fly, ≤ 64 MiB on disk per provider)
- Backups: one small `.tar.gz` (config, custom logos, VOD-selection SQLite snapshot) per new build at start-up and per manual click, ≤ 10 auto + ≤ 10 manual on disk; encryption runs `openssl enc` (PBKDF2 500 000 iterations, ~1 s CPU on a Pi).
- The first bouquet browse creates a persistent SQLite index; provider bouquet-name refresh is bounded to 4 MiB per provider.
- Catalogue refresh uses one sleeping scheduler thread on IPTV nodes, one import at a time and the existing staging limits; during 03:00–06:00 it checks provider activity and configured peers at most every 10 minutes.
- The provider view reads one in-memory catalogue status per provider on load and polls once per second only while its operation runs; it does not contact the provider for status display.
- IPTV Plex VOD is a virtual HTTP tree (`/iptv/plexfs/`, consumed via rclone), not media downloads; provider connections (playback + background `bytes=0-0` size probes) are capped by the configurable limit (default 1). Tree is cached in memory (≤ 50 000 files). Plex seeks depend on provider Range support and remain unverified against a real Plex server.
- Delivery checks reuse the sequential VOD probe and read one byte per attempt; small status records share the existing SQLite file. The IPTV workspace adds no background thread or transcoder; a browser preview is a plain passthrough occupying one provider connection while it plays.
- Jellyfin live TV uses raw transport-stream passthrough and one bounded fan-out connection per SAT/IPTV channel (≤ 8 MiB buffer per client, ≤ 32 MiB total); it adds no ffmpeg process. HD channels require roughly 5–8 Mbit/s uplink to the Jellyfin VM.
- Favorite-bouquet export flags add no worker, receiver probe or transcoder. OpenWebif resolves all selected sources once per bouquet-list/full-sync request; Plex keeps one lineup entry per favorite even with multiple bouquet memberships.
- Jellyfin auto-sync: one short-lived thread per burst of VOD changes (debounced ~30 s), one snapshot fingerprint and two small HTTP calls (5 s timeout); then one follow-up thread polls the task every 5 s (≤ 10 min) and reads the library (movies/series/episodes, paged) four times within ~2 min for duplicate cleanup; a live channel change adds one live snapshot fingerprint, three small HTTP calls (plugin cache clear + guide task) and one timer thread (16–61 min) for the follow-up guide refresh; no work when disabled.
- Renewals: no thread; a planned renewal adds at most one `player_api` probe pair per provider per hour, or per 5 minutes after refused streams.
- Central catalogue: no thread or polling of its own; one bounded HTTP request per search page, one short-lived debounced thread fetches rows of new selections. Saves import memory/IO on the asking node. ⚠️ OFFEN: latency over WireGuard not measured.
- Config sync (only when enabled): one daemon thread, every 30 s one hash pass over the shared configuration (logo hashes cached by mtime) and ≤ 4 parallel peer pulls (5 s timeout); idle rounds are `304` without body. A changed peer document is ≤ 8 MiB and parsed in memory once; `sync_state.json` holds one small version record per shared item. ⚠️ OFFEN: measure on the Pi.
- SAT relay (only with token + peers): plain byte copy, one upstream connection per relayed client, ≤ 64 KiB in flight, no ffmpeg and no extra thread; the peer role probe (≤ 3 s) runs at most once per peer per 60 s. Peer EPG: one POST per EPG run (≤ 16 MiB answer, parsed once); the SAT node keeps the SAT events of its last EPG run in memory (a few MB for ~40 channels).
- Node roles: `node.json` is read on demand (mtime-cached); no background thread. "Check peers" runs ≤ 8 parallel short HTTP requests (3 s timeout) only on click.
- IPTV orchestration: the pool is an in-memory lease table (no thread); the metrics API starts one short-lived `player_api` thread per provider ≤ every 5 min only when queried. Relaying a channel costs one passthrough upstream over WireGuard (≈ 5–8 Mbit/s HD) shared by all local viewers; gateway `proxy` mode moves Jellyfin's IPTV/VOD bytes through the node (bandwidth/egress on the IPTV node). The WebUI polls `/api/iptv/streams` every 5 s (in-memory snapshot, no provider call).
- IPTV traffic route: plain byte copy at both sites, no ffmpeg, thread or polling; the exit carries ≈ 5–8 Mbit/s down and up per HD channel and one hub (≤ 8 MiB buffer per client) or VOD copy. ⚠️ OFFEN: measure on the Pi.
- Undo of duplicate moves: one local JSON with the touched entries of ≤ 5 moves; no thread or provider call. Gateway origins are one small SQLite row per moved title.
- IPTV backup connection: one SQLite row per title plus one per backup episode, no thread or polling; a full main provider delays the start by ≤ 0.5 s. Gateway titles with a backup are proxied (plain byte copy, node bandwidth) instead of redirected. The compare dialog opens one connection per provider while it is open.
- Usage statistics: one small JSON (≤ 400 programmes, movies and series each); VOD requests only update memory, the existing 60 s flush writes; no extra thread, provider call or transcoder.
- The logo listener is loopback-only, caps concurrent requests at 16, and serves images up to 8 MiB from existing caches; it does not fetch remote URLs.
- Coordinated releases use GitHub-hosted polling only; no extra Pi worker, deployment step or resource budget.
- Xtream metadata builds one selected snapshot at a time (≤ 50,000 rows, ≤ 32 MiB XMLTV); authentication runs at most twice concurrently. Selected series refresh hourly for the chosen provider. No IPTV/VOD bytes traverse the gateway; peak memory and catalogue sync time remain ⚠️ OFFEN pending Pi measurements.
