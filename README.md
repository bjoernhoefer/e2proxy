# e2proxy

**Enigma2 Streaming Proxy** — Stream satellite TV from Enigma2 receivers to any browser, Plex, Jellyfin, or Kodi.

Pure-stdlib Python package, runs in Docker on a Raspberry Pi, manages SAT receivers with automatic tuner allocation, EPG, recordings, an optional series recorder, and Plex DVR integration.

## Features

- **Live TV Streaming** — Watch any channel in the browser (WebM VP8/VP9) or via M3U playlist
- **OpenWebif Emulation** — Impersonates an Enigma2 box on standard ports (OpenWebif `:80`, streaming `:8001`, recordings `:81`) so native Enigma2 apps like **Dream Player** (Android/Google TV) or Kodi can point straight at e2proxy. Metadata/EPG are served authentically from the receiver, live streaming is orchestrated onto a free tuner and passed through as raw TS by default (no ffmpeg), and your recordings show up in the app's Recordings tab with full seeking
- **Plex DVR Integration** — HDHomeRun emulation with SSDP auto-discovery, no Threadfin needed
- **EPG Browser** — 28-hour program guide as interactive timeline grid with TMDB artwork
- **Recording System** — ffmpeg-based with Plex-compliant directory structure (`TV/Show/Season XX/`)
- **Series Recorder (optional)** — integrated e2recorder: series rules (name/regex, keep-last), one-click *record once / record series / skip* in the EPG overview, managed in Settings → Recorder
- **TVDB + TMDB** — Automatic series/episode detection, daily-show fallback numbering
- **Shared Tuner** — Parallel recordings on the same channel without tuner conflicts; recordings and live viewers share one reference-counted tuner, so a recording ending never cuts off someone still watching (and vice versa)
- **Fast Switching** — Per-channel switch tuning (NoLatency probing, configurable zap wait) with self-learning probesize and zap/start statistics
- **Switch Analysis** — An *Analyze* button turns the collected zap/start statistics into concrete per-channel tuning suggestions (tighten flaky channels, loosen reliable ones), shown as a preview before you apply them
- **Usage Report** — Aggregated statistics on which device streams most, which channel is watched most, which programmes are worth recording, and which interfaces are used (only real streaming clients count – pure recordings are not booked)
- **Tuner Lock** — Temporarily lock a tuner in Settings so e2proxy won't use it (handy in exceptional situations)
- **Favorites** — Drag & drop channel ordering with group/category assignments
- **Editable Logos** — Set a custom logo per favorite (upload or URL), auto-converted to PNG via ffmpeg. An optional image-only Cloudflare tunnel makes cached and uploaded channel logos publicly reachable for Plex.
- **Bilingual UI** — English/German with browser language auto-detection
- **IPTV account setup** — store an Xtream Codes server URL, username, password and optional expiry; dated renewals and duplicate search keep selections; test authentication without starting a stream
- **IPTV VOD for Plex** — choose movies, full series, seasons or individual episodes; Plex sees them as real `.mkv`/`.mp4` files via an rclone HTTP mount of `/iptv/plexfs/`, streamed on demand through e2proxy (no local copies)
- **Wurlitzer** — a separate search and preview page (LAN-only unless external access is enabled) for adding IPTV movies and series to the shared selection, or per named user to personal Jellyfin libraries
- **Dark/Light Theme** — Switchable in settings

## Quick Start

### Docker (recommended)

The compose file lives in the repo as
[`docker-compose.e2proxy.yml`](docker-compose.e2proxy.yml) — use it directly so
it never drifts from the deployed configuration:

```bash
docker compose -f docker-compose.e2proxy.yml up -d     # pulls ghcr.io/bjoernhoefer/e2proxy:latest (arm64 + amd64)
```

The image contains ffmpeg and the `e2proxy` package; it is built and rolled out by CI
(see [Deployment](#deployment)). For development without Docker:

```bash
E2PROXY_DATA_DIR=$(mktemp -d) python3 -m e2proxy        # http://localhost:8888
```

The healthcheck deliberately targets `/api/health`, not `/api/status`: the status
endpoint probes every receiver and runs into a timeout when a box hangs, which
marked the container `unhealthy` even though the proxy itself was fine.

Open http://your-server:8888 and configure your receivers in Settings.

### Requirements

- Python 3.11+
- ffmpeg
- Enigma2 receiver(s) on the local network
- `network_mode: host` (required for SSDP UDP multicast on port 1900)

## Architecture

Code layout (one concern per module, see [`AGENTS.md`](AGENTS.md) for the full table):

```
e2proxy/
  app.py            start-up wiring, --selfcheck
  http_proxy.py     HTTP handler (legacy routes; extensions are dispatched first)
  extensions.py     open interface: @route + Extension(name, start, enabled)
  receivers.py …    tuner allocation, switching, streaming, EPG, recordings, OpenWebif, HDHomeRun
  recorder/         optional series recorder (engine, matching, store, routes, ui)
  webui/            server-rendered pages + JS self-check
```

### Extending e2proxy

Optional features register routes instead of editing the handler; their routes return 404
while the feature is disabled:

```python
from e2proxy import extensions
extensions.register(extensions.Extension(name="foo", start=start_loops, enabled=lambda: is_on()))

@extensions.route("GET", "/api/foo/items", "foo")   # path ending in "/" = prefix route
def items(req):                                      # req.path / .query / .data / .arg("x")
    return {"items": []}                             # dict→JSON, str→HTML, (payload, status)
```

Runtime picture:

```
┌──────────────┐     ┌──────────────┐
│  Browser     │     │  Plex/Kodi   │
│  EPG Browser │     │  Jellyfin    │
└──────┬───────┘     └──────┬───────┘
       │                    │
       │  HTTP :8888        │  HDHomeRun / XMLTV
       │                    │
┌──────┴────────────────────┴───────┐
│           e2proxy                  │
│  ┌─────────┐  ┌─────────┐        │
│  │ Tuner 1 │  │ Tuner 2 │        │
│  │ (alloc) │  │ (alloc) │        │
│  └────┬────┘  └────┬────┘        │
│       │             │             │
│  ┌────┴─────────────┴────┐       │
│  │   ffmpeg (transcode)  │       │
│  └───────────────────────┘       │
└──────┬────────────────────┬───────┘
       │                    │
┌──────┴───────┐    ┌───────┴──────┐
│  Receiver 1  │    │  Receiver 2  │
│  (Enigma2)   │    │  (Enigma2)   │
│  :8001 SAT   │    │  :8001 SAT   │
└──────────────┘    └──────────────┘
```

## Configuration

First-time setup via the web UI at `http://your-server:8888/settings`:

1. **Receivers** — Add your Enigma2 receiver IPs (port 80 for web, 8001 for streaming). Each receiver can be locked: a locked receiver is never used for live streams, but serves as a last-resort backup for recordings when all unlocked tuners are busy (disable it to exclude it completely). Mark one receiver as **Stream** (preferred tuner for live streams) and one as **Record** (preferred tuner for recordings, incl. the series recorder); each role belongs to at most one receiver. If that receiver is busy, locked or down, any other free receiver is used (config order). OpenWebif metadata comes from the Stream receiver unless a metadata receiver is set. The pre-5.3 **Default** flag is migrated automatically (it takes over Stream/Record if unassigned) and removed.
2. **Favorites** — Select channels for EPG and Plex DVR lineup
3. **EPG Schedule** — Set the daily EPG update time (default: 3:00 AM)
4. **TMDB API Key** — Optional, for poster artwork in EPG
5. **TVDB API Key** — Optional, for series/episode detection in recordings
6. **Plex Integration** — URL + token for automatic library refresh after recordings, and optional DVR guide reload after each EPG run
7. **Proxy host** — the address written into playlists, logo URLs, the WebUI and Xtream `server_info`. Since v9.7 a request addressed to a private IP literal on the proxy port (e.g. `192.168.201.2:8888`) uses that address instead, so a node reachable under several tunnel addresses answers each site with its own; requests via a reverse proxy (`X-Forwarded-*`/`Forwarded`), loopback, host names and background jobs (SSDP, EPG, Plex DVR) keep the configured value.

### Public channel logos for Plex

Plex 1.43.5 and newer rejects private image addresses. The image-only listener
binds `127.0.0.1:8889` in the host-networked container. Configure a Cloudflare
Tunnel running in the same network namespace to proxy a public HTTPS hostname
to `http://127.0.0.1:8889`, then enter its HTTPS origin (for example
`https://logos.example.com`) under **Settings → Configuration → Public Plex
logos**. Refresh the guide in Plex after changing it. The tunnel must permit
unauthenticated image requests from Plex; anyone with a logo URL can view that
image. Do not expose the main e2proxy port through this tunnel.

The listener serves only existing cached and custom channel images (PNG, JPEG,
GIF or WebP), under stable opaque names; it does not proxy arbitrary URLs or
expose configuration. Missing/failed cache downloads remain unavailable until
the image is cached or a custom logo is uploaded. The opaque-name key is backed
up with configuration: protect backups, as changing or losing the key changes
all logo URLs. Leaving the setting empty retains the previous public-source
fallback. Actual Cloudflare and Plex reachability depends on their configuration.

### Backups

**Settings → Backup** lists all configuration backups (automatic and manual) with
download and delete actions; **Create backup now** writes a manual one.

- **Contents:** everything configuration-relevant in the data directory –
  `config.json` (+ `config_default.json`), `favorites.json`, `iptv.json`, `xtream.json`, `jellyfin_sync.json`,
  custom logos (`custom_logos/`, `custom_logos.json`, `custom_logo_sources.json`) and the logo URL key (`logo_server.key`),
  recorder rules/history (`recorder/*.json`) and the VOD selections (`iptv_plex.sqlite3`,
  consistent snapshot via the SQLite backup API), plus a manifest `e2proxy-backup.json`.
  Caches, logs, statistics, the IPTV catalogue and recordings are not included.
  IPTV/Xtream passwords are stored **in plain text** (accepted risk: they are easy to rotate).
- **Automatic before every rollout:** when a new build starts, e2proxy first archives the
  data of the previous build – *before* the configuration is loaded or migrated – labelled
  with that previous build id. The newest **10** automatic backups are kept. A failed backup
  is logged and retried on the next start; it never blocks the service. If encryption is
  configured but fails (e.g. `openssl` missing), the rollout backup is written unencrypted
  rather than not at all.
- **Robustness:** a damaged/locked `iptv_plex.sqlite3` is skipped (listed under `skipped` in the
  manifest) instead of failing the backup; no backup is written with less than 64 MB free;
  leftovers of an interrupted backup (power loss) are removed at start and by the daily check.
- **Location:** `/data/backups/` lives on the same storage (SD card) as the configuration –
  download important backups to survive a storage failure.
- **Manual retention:** checked once a day (and at start): manual backups older than
  **6 months** (183 days) or beyond the newest **10** are deleted.
- **Optional encryption:** set a backup password in the Backup tab (default: none, not
  encrypted). New backups are then written as `….tar.gz.enc` in the same format pfSense and
  OPNsense use for their encrypted configuration backups (`openssl enc`, AES-256-CBC, PBKDF2
  with SHA-256, 500 000 iterations, salted). The archive is streamed straight into `openssl`, so
  no plain-text copy is written. The password (max. 1000 bytes, entered twice) is kept in
  `/data/backups/settings.json` (mode 600), never returned by the API and not part of any backup;
  if that file is damaged, backups fail loudly instead of silently becoming unencrypted.
  Decrypt anywhere with:

  ```bash
  openssl enc -d -aes-256-cbc -md sha256 -pbkdf2 -iter 500000 -in e2proxy-….tar.gz.enc -out backup.tar.gz
  ```
- **Restore** (manual): stop the container, extract the archive into the data directory
  (`tar -xzf backup.tar.gz -C ~/e2proxy/data --exclude e2proxy-backup.json`), start it again.

### Node role (multi-node groundwork, v9.2)

**Settings → Node** defines this instance within a group of e2proxy nodes:

- **Node ID / site** – short slugs (`a-z`, `0-9`, `-`), e.g. `wien`, `vm`, `porto-cristo`.
- **Role** – `both` (default, unchanged behaviour), `sat` (local receivers only: IPTV sources of a
  favorite are skipped, no VOD background jobs and no provider EPG download) or `iptv` (provider
  streams only: no receiver is ever tuned, no receiver watchdog; a favorite without a working IPTV
  source is relayed from a SAT peer (v9.6, see below) or answers with the last provider refusal or
  503). A role change takes effect after restarting the container.
- **Sites** – one collapsible list for everything that belongs to a site (v10.5): client networks
  (one CIDR per line; ≤ 16 sites × 32 networks) and, if the site runs its own e2proxy, that peer's
  node ID and address (≤ 16 peers in total, several per site possible). The collapsed row is an
  overview; **+ Add site** and **+ Add e2proxy** append entries, removing a site also removes its
  peers. To move a peer to another site, remove it and add it there. The most specific network determines a client's site. **Check peers** calls each peer's
  `/api/node/info` with the shared token (3 s timeout, no redirects) and shows reachability, role,
  version and latency in the row. `node.json` still stores `peers` and `sites` separately, in the
  configured peer order.
- **Peer token** – 32–256 printable characters, identical on all nodes, write-only (never returned
  or logged). `E2PROXY_NODE_TOKEN` overrides the stored token (e.g. from Azure Key Vault on the VM).

Settings live in `/data/node.json` (mode 0600), are local to the device and are included in backups.
The settings API answers only direct private-network clients (no proxy headers).

**Role-aware WebUI (v9.3):** every page carries `<body data-role="…">`; sections marked `.role-sat`
(receivers, tuners, SAT tools) are hidden on `iptv` nodes and `.role-iptv` sections (VOD, providers,
Xtream gateway) on `sat` nodes. On a SAT-only node **/iptv** opens the favorites/logos tabs instead of VOD.

### Config sync between nodes (v9.3, opt-in)

Leaderless: there is no master, every node can edit at any time (also while peers are offline) and
the nodes converge later. Sync stays completely inert – no file, no thread, the peer endpoint answers
404 – until **Settings → Node → Config sync** is ticked **and** a peer token **and** at least one peer
are configured. Switching it on or off takes effect immediately (no restart).

| Shared | Local (never synced) |
|--------|----------------------|
| favorites (incl. order), favorite bouquets, transcode/device profiles + default device profile, custom logos (images + source URL) and logo aliases | receivers, default receiver, zap wait, `node.json`, proxy host/port, public logo URL, logging, recorder/recordings/compression incl. timers, Plex DVR token, TMDB/TVDB keys, Jellyfin auto-sync settings/key, caches, stats, backups |
| **only to `iptv`/`both` peers:** IPTV providers (incl. passwords, copied exactly), Xtream gateway settings (password hash), VOD selections, folders, display names and series exceptions, and since 12.0 Wurlitzer users with their own lists (see [Personal lists per user](#personal-lists-per-user-120)) | — |

- **Local profiles:** profile names listed under *Local profiles* are neither sent nor overwritten.
- **How it works:** every 30 s a node hashes its shared items; a changed item gets a new version
  (version vector + hybrid logical clock `[ms, node]`, tolerant to clock skew). It then pulls
  `GET /api/node/sync` from every peer (Bearer token, 5 s timeout, no redirects, ≤ 8 MiB, ETag →
  `304` when nothing changed) and applies newer items through the normal save functions (Jellyfin
  notifications still fire). Changes travel transitively (A → B → C). Logo images are fetched
  separately (`/api/node/sync/blob`, ≤ 1 MiB, PNG + SHA-256 verified).
- **Conflicts:** if two nodes change the same item independently, the newer edit wins on all
  nodes; the overwritten value is listed in the conflict log on the Node tab (last 50, clearable;
  values of IPTV/Xtream items are never shown or stored).
- **First enable:** *Join* (default) – the data of the existing peers wins; before the first remote
  change is applied a manual backup labelled `pre-sync-join` is created (the merge waits if it
  fails). *Seed* – this node's current data wins. Enable *Seed* on exactly one node, *Join* on the others.
- **Deletions** are kept as tombstones for 90 days. A node offline for longer than that can
  re-introduce items deleted elsewhere in the meantime – re-join it (delete
  `/data/sync_state.json` while sync is off, then enable with *Join*).
- **Security:** peer data is validated strictly (sizes, types, ids, logo file names) before it is
  written; a SAT node never receives provider credentials; secrets are never logged. The state file
  `/data/sync_state.json` (0600) is derivable and therefore not part of backups. Status and conflict
  log (`/api/node/sync/status`) answer only direct private-network clients.
- ⚠️ OFFEN: memory/CPU of sync on the Pi is not yet measured.

### SAT relay and SAT EPG from peers (v9.6, opt-in)

Lets an IPTV-only node (e.g. the Azure VM that Jellyfin uses) serve SAT favorites from a SAT node
(e.g. the Raspberry Pi in Wien) over WireGuard. Inert – identical to v9.5 – until a peer token
**and** at least one peer are configured.

- **When:** `/stream` selects a SAT source and this node has no SAT role, **or** it has SAT but no
  local receiver is free/usable (where it used to answer 503 "All receivers busy" / 429).
- **Which peer:** peers whose site equals the requesting client's site (Settings → Node → Sites)
  first, then the others in configured order. Only peers that report role `sat`/`both` on
  `/api/node/info` are used; the role is probed lazily on the first relay (never at start-up) and
  cached for 60 s (unreachable peers for 15 s).
- **How:** `GET {peer}/stream?ref=…&profile=…&name=…` with `Authorization: Bearer <token>` and
  `X-E2proxy-Relay: <node id>` (5 s connect timeout, no redirects). 429/503/other status or a
  connect failure → next peer; all failed → the usual 503. On 200 the bytes are copied to the client
  in 64 KiB chunks (chunked transfer is kept for Plex) – no ffmpeg, no extra buffer; the upstream is
  closed when the client disconnects. One INFO log line per relay (`component=sat`).
- **Loop guard:** a request carrying `X-E2proxy-Relay` is never relayed again (served locally or 503).
- **SAT EPG:** during the EPG run, a node without usable local receivers (role `iptv` or no receiver)
  asks the first SAT peer that has data via `POST /api/node/epg` (`{"refs": [...]}`, Bearer token,
  ≤ 2048 refs, ≤ 16 MiB answer, 30 s timeout). The peer answers from the SAT events of its last own
  EPG run (unfinished programmes only; no receiver access). The last known SAT events are kept in
  `/data/epg_sat_events.json` (atomic, 0600, ignored when unreadable or > 16 MiB), so a restart keeps
  them; if no peer delivers data, the node keeps the previous, still unfinished SAT programmes. The events are merged as if they came
  from a receiver, so SAT-only favorites get a guide in `/epg.xml` and the Xtream gateway XMLTV.
  Failures are only logged. An `iptv` node no longer queries or zaps local receivers for EPG.
- ⚠️ OFFEN: relayed SAT streams are not counted in the usage statistics of the relaying node; the
  peer counts them. Bandwidth: one SAT stream (≈ 5–8 Mbit/s HD) per relayed client over WireGuard.

### Central IPTV orchestration (v9.8)

Lets one node with role `iptv` (e.g. the Azure VM) be the only node that talks to an IPTV provider,
so every provider connection is counted and limited in one place. Without a peer with role `iptv`,
or with `iptv_relay` = `off`, a node behaves exactly like v9.7 (standalone-safe).

- **IPTV relay** (Settings → Node, `iptv_relay`: `auto` default / `off`): a node that is not itself
  the IPTV node fetches IPTV live sources (WebUI, playlist, Plex/HDHR, OpenWebif) from the first peer
  reporting role `iptv` – `GET {peer}/stream?ref=iptv:…&profile=jellyfin` with the peer token and
  `X-E2proxy-Relay`, always passthrough; this node transcodes locally if the client needs it. One
  upstream per channel is shared by all local viewers (`stream_share` key `relay:<ref>`).
  - Refused by the IPTV node (e.g. account limit) → next source of the favorite (e.g. SAT); the local
    provider is **not** tried, so the central limit cannot be bypassed.
  - IPTV node unreachable (a peer seen with role `iptv` before) → `iptv_relay_fallback`: `local`
    (default; only if this node has role `iptv`/`both`) uses the local provider as before, `none`
    answers 503 "IPTV node unreachable" (or continues with SAT).
- **Account limit** (IPTV provider → "Account connection limit", `max_connections` 1–100, empty
  = unlimited): every provider connection of the node – live hubs, IPTV transcodes, VOD playback, size
  probes, Xtream gateway in proxy mode – holds one lease. Viewers of the same channel share one lease;
  a different channel waits ≤ 3 s for a free slot, then gets **503** with the reason
  ("IPTV account connection limit reached (1/1)", `Retry-After: 3`) or the next source of the
  favorite. No pre-emption across channels; a newer reader of the same VOD file still ends the older
  one (seek). The limit comes only from this field; the provider's `max_connections` from
  `player_api` is shown as metric but not enforced automatically.
- **Xtream gateway delivery** (Settings → Xtream gateway, `delivery`): `redirect` (default, as
  before – Jellyfin connects directly to the provider) or `proxy` – live IPTV redirects to this
  node's `/stream?ref=iptv:…&profile=jellyfin` (shared hub, limit), selected movies/episodes are
  streamed through this node (single Range passthrough, no credentials in responses). Use `proxy` on
  the central IPTV node so Jellyfin's connections are counted, too.
- **Movies and series direct** (`delivery` = `vod_redirect`, 12.1, opt-in): for setups where every
  account has enough connections of its own, e.g. one provider per user. Starting a movie or episode
  answers with the address and credentials of its provider; Jellyfin then plays from there and no
  video passes e2proxy. Live TV stays on this node (shared hubs, limits, failover).
  - **No broker:** the title's own provider is used, never the next free one. A backup connection
    is ignored, also for titles on a traffic route. A [personal user](#personal-lists-per-user-120)
    with an assigned provider plays from there when a backup connection links the title to it
    (in either direction), otherwise from the title's provider.
  - **Still through e2proxy:** titles of a provider with a traffic route, because a redirect would
    bypass the exit site.
  - **Not available for direct titles:** connection limit, stream list/stop and usage statistics.
    e2proxy does not see these connections, so live TV, previews and size checks on the same account
    can still collide with them. Jellyfin sees the provider credentials.
  - e2proxy must be reachable when playback starts or seeks; selection, stable IDs and access
    renewals keep working. All synchronized IPTV nodes need 12.1: older ones reject the setting.
    Before going back to an older version choose another delivery, otherwise its gateway stays off.
- **Metrics:** `GET /api/iptv/connections` (private client or peer token) – per provider: limit,
  active connections with kind/channel/name/start/duration and consumers (node, client, app),
  counters `opened` / `rejected_limit` / `provider_errors` (in memory, reset on restart) and the
  account's `active_connections` / `max_connections` from `player_api` (refreshed in the background
  ≤ every 5 min; `?account=0` skips it). `?format=prometheus` returns the same as Prometheus text
  (`e2proxy_iptv_connections`, `…_connection_limit`, `…_clients`, `…_requests_total{result}`,
  `…_account_connections`, `…_account_max_connections`).
- **Active IPTV streams / reset (WebUI):** like the SAT receiver bar, the main page shows an IPTV
  bar with the provider connections this node holds itself (local resources only) – with viewers
  (node, client, app, transcode), data and runtime. A node that relays IPTV from the IPTV node
  (e.g. a SAT site) shows no IPTV bar; the IPTV node lists the stream with the relaying node as
  viewer and stops it there. Click an entry for details and **Stop stream**: it ends the upstream
  connection and all its viewers and frees the account slot, no container restart needed. API
  (private client or peer token): `GET /api/iptv/streams`, `POST /api/iptv/streams/stop {"id": "lease:N"}`.
- **WebUI IPTV transcode:** one browser transcode at a time per node. A reconnect or channel change
  of the same browser replaces its own previous transcode immediately (before 9.9 the retry got
  "transcoder busy" for up to 45 s); another client's transcode is never interrupted.
- **Shared streams:** when the last viewer leaves, the upstream socket is shut down and reading stops
  immediately (before 9.9 a relayed channel could keep reading forever and block the account). A
  viewer more than 8 MiB behind (WireGuard, Pi transcoder) first pauses the upstream (since 9.12, see
  "Raw SAT/IPTV channels"), then skips its backlog; more than 8 skips within 60 s disconnect it. The WebUI player reconnects up to 3×
  when running playback stalls for 10 s; a start gets 15 s (direct) or 45 s (transcode) first.
- **WebUI direct play (9.10):** browsers that play H.264/AAC MP4 first request the built-in profile
  `web-direct`: video is copied into fragmented MP4, only audio becomes AAC 128k. It starts in
  ~1–3 s, uses little CPU and does not occupy the WebUI transcode slot. If it fails to start
  (e.g. MPEG-2 SAT SD), the player falls back to the selected transcoding profile. A SAT channel
  relayed from a peer needs the peer on ≥ 9.10 for direct play. Chrome/Edge/Firefox/Safari ≥ 17
  play it via Media Source Extensions with a jitter buffer (starts with ≥ 4 s buffered, pauses
  and refills 4 s when it runs dry, drifts back to live at 1.05× when > 45 s behind, never
  seeks); without MSE the browser plays the MP4 progressively (stutters in Chrome).
- **Provider User-Agent:** client agents are forwarded, except HTTP-library agents
  (`Python-urllib`, `python-requests`, `Go-http-client`, …) or none, which become `e2proxy` – some
  providers (CandyCloud) answer them with 403.
- ⚠️ OFFEN: catalogue downloads do not use server failover or the pool; on the IPTV node the
  `X-E2proxy-Client` of a shared relayed channel names only the first remote client, also in
  the usage statistics.

### Central IPTV catalogue (v11.0)

With several IPTV-capable nodes, one of them can hold the provider catalogues; the others search it live
instead of importing their own. Settings → Node → **IPTV catalogue** (`iptv_catalog` in the local
`node.json`; the card appears only with an IPTV-capable peer):

| Value | Behaviour |
|-------|-----------|
| `auto` (default) | a `both` node uses the peer if exactly one peer has role `iptv`; otherwise its own catalogue |
| `own` | always the own catalogue |
| `peer:<id>` | that peer |

- **Port:** `POST /api/node/catalog` on the existing port 8888 with the peer token. A separate port would add
  a listener and firewall rule without additional protection. Queries are paged and bounded; provider URLs
  and credentials never cross the link.
- **Outage:** search, import and duplicate search report that the catalogue node is missing; there is no
  silent fallback. Playback, Plex and the gateway continue, because the rows of selected entries are kept
  locally. In `auto`, an unreachable peer does not move the catalogue.
- **Refresh:** only the catalogue node imports (button from any node, or nightly). The provider must exist
  there with the same ID, which config sync ensures, and must have been imported once.
- **Old local catalogue:** kept until **Delete old catalogue** is confirmed; refused while the catalogue
  node lacks a list this node has.
- **Selection sync:** config sync also shares selected movies/series, their folders and display names
  between IPTV nodes; the first join merges
  both sides (custom names win over the default, folders and series rules are combined; a name customised
  differently on both sides is listed as a conflict) after a backup. Sizes, delivery checks and settings stay local.
- Provider XMLTV and series details are still fetched by each node.
- ⚠️ OFFEN: search latency over WireGuard between Pi and VM is not measured.

### IPTV traffic through another site (v10.4)

Some providers refuse data-centre addresses (seen as HTTP 511 on a cloud VM). Settings → Node →
**IPTV traffic** selects per provider whether this node connects directly (default) or through a peer
("exit site"), so the provider sees the peer's address. Stored locally in `node.json` as
`iptv_routes` (`{"<provider id>": "<peer id>"}`), not synchronised: each site chooses for itself.

- **Requirements:** peer configured with the shared token, role `iptv` or `both`, e2proxy ≥ 10.4, and the
  same provider account there (config sync does this). The asking node sends only provider id, kind and
  item id to `GET {peer}/api/node/iptv/exit`; URLs and passwords never cross the link.
- **Scope:** live TV, movies/episodes (single Range passthrough) and size probes. The Xtream gateway
  proxies a routed provider even with `delivery` = `redirect`. Catalogue and EPG downloads stay direct.
- **No silent fallback:** if the exit site is down, too old or refuses, the stream fails with the reason
  or continues with the next source of the favorite; the provider is never contacted directly.
  A provider refusal at the exit keeps its original status in the log.
- **No loops:** an exit always connects directly and refuses providers it routes elsewhere itself.
  This is independent of `iptv_relay`: a site may fetch IPTV from the central node while that node leaves
  through the site (the video then crosses the link twice; set `iptv_relay` = `off` there to avoid it).
- **Limits and load:** the exit counts the provider connection; both nodes apply `max_connections`. An HD
  channel needs about 5–8 Mbit/s download **and upload** at the exit site.
- ⚠️ OFFEN: the exit site's upload bandwidth and Pi load with several routed streams are not measured; a
  VPN as exit is not implemented.

### Media Management

The main page, media management, card-based settings and Help offer **Customize
page** to move independent boxes and restore the default order. The main player's
position changes without reconnecting the video. The EPG timeline stays together
as one box with its controls. The order is stored separately
for each page or settings tab in the current browser's local storage; it is not
shared with other browsers or nodes. Clearing browser data resets it.

The main page's **Media Management** button opens **/iptv**:
**TV**, **Movies & series**, **Sources**, and **Rules**. Existing bookmarks
`/iptv?tab=channels|vod|settings` remain valid; `/iptv?tab=logos` remains the
compatibility entry for logo/EPG tools. Sources contains provider accounts,
catalogue imports/diagnostics, the Xtream gateway and Jellyfin auto-sync.
Settings retains node role, peer trust, backup, maintenance and receiver
operational settings. The old URLs `/favorites` and `/settings/senders`
redirect (302) to `/iptv?tab=channels`. Every e2proxy logo links home.

#### Unified TV channels (v10.0)

A favorite is one logical TV channel with a stable `channel_id`, display name,
channel number, logo and EPG selection. Its sources can include several IPTV
providers and explicitly assigned SAT nodes/receivers. Bouquets remain groups of
those channels, with independent Jellyfin/Plex/Enigma exports. Renaming or
changing a source does not change the logical identity. Existing references and
export identities are retained for compatibility.

The TV workspace shows a searchable, paginated channel list and bouquet filter.
Open a channel to edit its sources, metadata and exports; on phones, use the
focused detail view and Back action. Only actual channel logos are displayed;
an absent logo leaves an equally sized empty slot, never an initials avatar.
Adding sources and merging existing favorites require an explicit selection.
Similar names never cause an automatic merge; conflicting export choices need
confirmation, and the chosen target keeps its identity and metadata.

The source picker starts with separate SAT and IPTV favorite-source lists,
followed by SAT bouquets and individual IPTV providers. Choose a provider before
its bouquet; a nonempty search instead covers SAT and all configured IPTV
catalogues regardless of the selection (SAT-only nodes search SAT only). Search
and bouquet results load in pages. Selecting a favorite source copies its
reference only; choose the desired node and receiver in the dialog.

Rules separates **allowed source types** from **priority order**. A profile's
hard restrictions apply before the most specific matching IP/site rule. For
example, a Vienna rule can order SAT Vienna → SAT Porto Cristo → IPTV, while
a Jellyfin profile permitting only IPTV removes both SAT groups before trying
providers. Other allowed IPTV providers may take over, but SAT never becomes
a hidden last resort. Unlisted sources are not automatically appended to a
configured strategy. The simulator explains the candidate plan without tuning
a receiver or contacting a provider.

Routing strategies are synchronized when config sync is enabled; receiver
bindings, tokens, live capacity and availability remain local. Missing policy
references fail explicitly rather than relaxing restrictions. A targeted relay
asks the chosen node for one concrete source; authenticated relay requests
cannot start another cross-node routing loop.

Policy-controlled relays require the peer to advertise `media_source_v1` in its
authenticated node information. Older peers are rejected before opening a
stream: their legacy favorite fallback could violate a hard source restriction.
Exact requests use the separate `/stream/source` endpoint, so a peer rolled
back after a cached capability probe cannot silently use its legacy `/stream`
fallback. Upgrade all nodes used by a source policy; existing unconfigured
legacy relays continue to work. Capability and role share the existing 60 s
probe cache.

The controlled live path is shared by HTTP/WebUI, OpenWebif, Plex/HDHR and
Xtream. Recordings with a preacquired tuner retain their existing path.
Start failures release their reservations before the next allowed source.
There is no promise of seamless switching after playback has started:
the client must reconnect after a delivery interruption.

**IPTV delivery:** `redirect` keeps video off the gateway, but exposes the
provider URL to the client; e2proxy cannot observe subsequent provider errors,
measure stream duration, stop that direct connection or reliably enforce its
own stream lease. `proxy` carries bytes through e2proxy (possibly an IPTV peer),
can share an upstream and try another allowed provider before answering.
It uses bounded existing buffers, not an additional transcoder. Proxy is
recommended for controlled Jellyfin failover; existing delivery defaults are
not silently changed. SAT always uses e2proxy/a SAT peer in either mode.
`vod_redirect` combines both: movies and series direct, live TV as with `proxy`.

Explicit logo and EPG choices belong to the logical channel, independent of
the currently playing source. EPG can keep the existing automatic priority or
use a selected SAT reference, provider reference or channel in a configured
online XMLTV feed. Manual selections are never silently replaced by provider
EPG. Failed refreshes retain previous data and report missing/stale status.
Online feed search reads a bounded cache; refresh is explicit or scheduled,
not a tuner/provider lookup on opening the channel editor.

New JSON configuration and migrations are covered by configuration backups.
Before upgrading, retain the automatic pre-build backup; an older image must
not be assumed to understand new routing data. Rollback may require restoring
that matching backup. Deployment remains exclusively through pi-ops and
`pi-deploy`, with no SSH file copying or manual container restart.

### Logos & EPG for IPTV channels (v8.7)

**/iptv?tab=logos** lists every favorite with its logo and EPG status (the
logo tools formerly under Settings → Maintenance live here now).

- **Logos:** click a logo to pick one of the existing logos (cache, database or
  uploads). The choice is stored as an alias in `/data/logo_aliases.json`, so an
  image exists only once. Without an alias, e2proxy matches names
  automatically (provider prefixes, `HD`/`RAW` suffixes and punctuation are
  ignored, e.g. `PRIME: DAS ERSTE ᴿᴬᵂ` → `Das Erste HD`), falling back to the
  favorite's display name. Upload/URL/reset still work per channel. The Xtream
  gateway now sends these logos as `stream_icon` to Jellyfin.
- **EPG:** **EPG source…** links an IPTV favorite to the guide of a SAT channel
  (stored as `epg_ref` on the favorite). Priority for IPTV channels:
  provider XMLTV (Xtream) → linked SAT guide → online EPG. The provider XMLTV is
  downloaded during the EPG run (streamed, ≤ 256 MiB, at most every 20 h, never at
  start-up) and filtered to the favorites' channels and to programmes not yet
  ended (stored in `/data/iptv_epg/`). The online EPG is only used if an online
  XMLTV URL is configured.

**▶ Preview** (catalogue movies, selected movies and individual episodes) plays a
title in the browser through `/iptv/preview?provider=…&kind=movie|episode&id=…&ext=…`.
It uses one provider connection under the same limit as Plex (busy → HTTP 503 within
3 s) and passes single byte ranges through; it never records sizes or probe results.
If playback fails, the page requests one byte and shows the provider status
(e.g. HTTP 406, empty) or that the browser cannot decode the format – MKV/HEVC
often is not playable in browsers even when Plex can play it.

**Display name**: every selected movie and series has a *Display name* field (empty =
provider title). A custom name is used for the Xtream gateway (`get_vod_streams`,
`get_series`, `get_vod_info`, `get_series_info`), the `/iptv/plexfs/` folder names
and the list; it survives the hourly series refresh and re-selection and is deleted
when the item is removed. Names are whitespace-normalised, ≤ 200 characters, without
`/`, `\` or control characters. A rename changes the gateway snapshot (series also get a
new `last_modified`), so Jellyfin auto-sync runs after ~30 s; the Jellyfin Xtream
Library plugin writes the title under its new folder name, Jellyfin looks up metadata
and cover art again. The plugin keeps the old folder (its `.strm` still points at a
current stream), so after the sync completes e2proxy removes it (see Jellyfin auto-sync
below; its watched state is lost). Plex sees the renamed path as a new file as well.

### IPTV / VOD account

In **IPTV → Providers & settings**, add one or more providers, each with a name and the
Xtream server's base URL (without username,
password or query parameters), username and password; optionally add an expiry date.
The date is informational: the settings tab warns from seven days before expiry and
afterwards, but does not block access. Save before using **Test connection**, which
checks authentication only. An empty password keeps the existing one; changing
the server or username requires entering it again. Delete account removes only the
selected provider. Open **Provider details** on a provider card to query its
reported account status, expiry (UTC), connection limit, active connections
and trial status. The provider may omit these values; they are informational,
not enforced, and do not overwrite the manually entered expiry. The details
are requested on demand and are not saved.

Providers appear as expandable rows in the IPTV workspace. Each provider can retain up to
16 server URLs, with one active URL selected manually; saving a new URL requires
re-entering the password, while switching between previously saved URLs does not.
Live streams through e2proxy (`/stream`, WebUI, playlist, Plex, OpenWebif) fail
over per node (v9.7): the remembered working server first, then the active
server, the saved URLs and the alternative direct URL. A refusal (403/511/5xx)
or connection error tries the next server; 429 (account throttled) stops at once.
The working server is stored only on this node in `/data/iptv_servers.json`
(never synced), so e.g. a cloud VM and a home Pi can each use the server their
network is allowed on. Gateway redirects for Jellyfin, VOD and the catalogue
still use the active server or the alternative direct URL; existing alternatives
remain in effect until cleared. Existing single-URL accounts retain their active URL
and provider ID.

#### Renewals: several accesses per provider (v11.0)

A renewal keeps the provider entry and its ID, so selected channels, movies, series, folders and
Plex/Jellyfin identities stay. **Accesses and renewal** in the provider row adds an access (server,
credentials, optional expiry and connection limit; at most 12 per provider) with a start date.

- **Switch:** the last access whose date has been reached is used, by the *local system date of each
  node* (the image normally runs in UTC). Clients keep running streams; new requests use the new access.
- **Early switch:** only if no saved server accepts the current access and one clearly rejects it (HTTP 401, `auth` ≠ 1 or
  status expired/banned/disabled) **and** the next one works. Timeouts, 429, 5xx and busy accounts never
  switch. Checked after a refused stream (at most every 5 minutes) and hourly. Remembered per node in
  `/data/iptv_access.json` (hashes only, never synced). There is no way back to an old access after its
  successor's date.
- **Series details** (12.2) try all saved servers of the active access (at most 25 s together) without
  changing the server remembered for playback, and use the same early switch. If the account stays
  rejected, the message names the reason (expired, banned, disabled, wrong credentials); the log
  records the HTTP status, never URLs or credentials. Routed providers are not checked from here.
- **Existing second entry:** **Use an existing provider as renewal** compares both catalogues by ID and
  name, then moves its credentials and own selection into the kept entry and removes the second one. A
  manual backup is written first; differing catalogues need an explicit confirmation. Channels whose first
  source was the removed entry may appear as new channels in Plex/Jellyfin.
- **Mixed versions:** older nodes keep using the first access and ignore the others; saving a provider
  *there* drops its renewals. Update all nodes before the first switch.

#### Move to a new provider / backup connection (v11.2)

Both start on the row of the provider that has the entries today and look up every selected channel, movie
and series in the imported catalogue of another provider. Only a single, identical title is preselected;
several hits, similar titles (ignoring country prefix, quality tag and accents) and manual search are left to
the user. After the import of a provider without own selection, its row offers renewal or this search.

| Choice | Effect |
|--------|--------|
| **Move to the new provider** | The entries use only the new provider. |
| **Move …, keep the old one as backup** | The new provider becomes the main one, the old one steps in. |
| **Stay …, add the other one as backup** | Nothing moves; the other provider steps in. |

The choice applies to channels, movies and series alike. Moves include folders and display names; series are
matched by season and episode number and stay unchanged if the new provider has none of the selected episodes.
Changing the first source of a channel can make Plex/Jellyfin list it anew. At most 1000 entries per run, with
a backup before the change. *New source already attached* means the channel already has the found station as
one of its sources.

**When the backup steps in:** the main provider's connection limit is reached (e2proxy's limit per provider or
the account limit), it answers with an error, or it cannot be reached. Each provider has its own connections, so
two titles can play at once over two one-connection accounts. The next start tries the main provider again. A
running or paused film stays with the provider it started on; in mid-film e2proxy only changes if both files
have the same size, otherwise the player has to start again. If both refuse, the main provider's answer is
reported. Limits:

- Movies and series with a backup always flow through this node, even if the Xtream gateway is set to direct
  redirects, because a redirected player could not change over. This costs the node's bandwidth. Exception: delivery
  `vod_redirect` never
  changes over: it plays from the title's provider, or for a personal user from the assigned one.
- Plex (`/iptv/plexfs/`) uses the backup only when its file has the known size of the main file.
- A connection used by another device outside e2proxy is noticed only when the provider refuses.
- Movies and series show their backup in the selection list and can drop it there. Backups are synchronized;
  update all nodes to v11.2 before setting any, older nodes would discard them.

**Compare** (next to each match) plays both files side by side: movies with a common position, series with
the first episode both have, channels live. **Wrong match** clears the choice. It needs one connection per
provider; if a side is refused, the dialog names the reason. Browsers cannot play every format (e.g. some
MKV/HEVC files), which says nothing about the match.

**Search by hand** searches the new provider's catalogue and lists the results below the row; click one to choose it.

**Undo (v11.1):** the dialog names the latest move and takes it back, one move at a time, for the last five. Undo is
only offered on the node where the move was made and as long as both providers exist; nothing is loaded from the
old provider, so it also works after its account has expired. Entries edited since the move stay as they are and
are listed. A backup is written first. Moves made before v11.1 and *Renewal of the same vendor* are not
covered; restore their automatic backup instead. The list is kept in `iptv_undo.json` (0600, not synchronized).

Movies, series and episodes keep the IDs the Xtream gateway gave them before the move, so existing Jellyfin
entries keep playing. Update all synchronizing nodes to v11.1 before the next move; older ones do not know these IDs.

#### Channels and favorites

The previously configured single account is retained automatically. Use
**IPTV → TV channels & favorites** to maintain SAT and IPTV
channels in named hybrid favorite folders. Enter a folder name on a favorite;
the folder selector can rename or dissolve that folder for all its favorites.
Changes take effect when saved. Select a favorite in **Alternative for** and
use `↔` on a channel to link it explicitly as another source. No channels are
merged automatically. Existing EPG genre values are retained for compatibility
but are no longer edited on this page. Existing `/favorites` URLs
remain available. When a favorite has several sources, a provider marked
**Preferred for streaming** is tried first, then other IPTV sources, then SAT.
A provider that refuses (HTTP 403), throttles (429) or has no free connection
(503), is unreachable or returns another error does not end the request: the
next source is tried. Only when no source is left does the client receive the
last refusal (503 with `Retry-After: 3`, otherwise 403/429 or 502). OpenWebif
stream requests (Dream Player) follow the same order. The source is chosen at
stream start only; an interrupted stream does not switch sources.

The main page and **Channels & Sources** load bouquet summaries first; opening
a bouquet loads up to 50 channels at a time. Search is server-side and also
loads 50 results at a time. SAT and IPTV bouquet requests are independent.
In **Channels & Sources**, bouquets occupy a single list: expand a bouquet to
load its channels, and use **Load more** for the next page. **Manage favorites**
opens the existing folder and ordering editor; use **Save** to persist its changes.
The optional alternative-source selector is also collapsed until needed.
Use the star beside an IPTV channel on the main page to save it immediately as
an ungrouped favorite. A filled/disabled star means it is already a favorite
or an alternative source. Assign a folder later under **Channels & Sources**
and save there.

### Jellyfin live TV

The existing SAT/IPTV favorites are also the source for Jellyfin. **IPTV → TV
channels** has two areas:

- **Favorite bouquets** (top): create, rename, reorder and delete named
  favorite lists. A channel assigned to a custom bouquet is **not also listed
  under Favoriten**, including on the main page and in client exports.
  Separate **Jellyfin**, **Plex** and **Enigma** buttons enable each bouquet
  for the Xtream gateway, Plex DVR lineup or DreamPlayer/OpenWebif respectively.
  DreamPlayer sees each exported bouquet under its chosen name. New bouquets
  start with all three exports off. Existing Jellyfin settings are retained;
  existing bouquets and channels default to Plex/Enigma on to retain visibility.
  Deleting a bouquet moves channels without another membership back to Favoriten.
- **Manage favorites** (below): the channel name is editable (empty = original
  name; custom names are no longer overwritten by the automatic name repair),
  the dropdown on the right assigns one bouquet. Channel-level **Jellyfin**,
  **Plex** and **Enigma** buttons filter within enabled bouquets. There is no
  additional Jellyfin mode dropdown. Legacy all-channel exports stay visible;
  the first channel edit converts that bouquet to explicit selection while
  retaining the other channels.
  Changes are stored with 💾; an "unsaved changes"
  marker shows pending edits.

EPG identities and Jellyfin channel IDs stay stable. Since v8.6 the gateway
numbers live channels 1, 2, 3, … in e2proxy order (folder order, then the
favorite order within each folder); Jellyfin sorts its channel list and guide
by that number, so drag-and-drop order in e2proxy becomes Jellyfin's order after
the next guide refresh. Plex and M3U keep the stable per-favorite channel
numbers. Disable the Xtream Library option "number by category" so the numbers
are used unchanged. Favorites that existed before
v8.0 start selected, so nothing disappears on update; newly added favorites
start unselected for Jellyfin (Plex/Enigma retain their previous on default).
Jellyfin, Plex and Enigma flags are independent and do not restrict WebUI
playback, recordings or generic M3U/XMLTV access; they are publication controls,
not stream authorization. Jellyfin picks up changes on its next live-TV/guide refresh; with
Jellyfin auto-sync enabled (see below) e2proxy starts that refresh itself. Before
each guide refresh e2proxy also clears the Xtream Library plugin's live-TV cache
(`POST /XtreamLibrary/LiveTv/RefreshCache`): the plugin keeps its `Epg.xml` for up to
30 min, and Jellyfin would otherwise match a renumbered channel to the old channel
with the same number (wrong logo and guide). Jellyfin itself also keeps the downloaded
guide for one hour, so the follow-up refresh runs 16 min after the change or, if Jellyfin
fetched the guide shortly before the change, once that copy is an hour old. A new or
renumbered channel can therefore take up to about an hour to show its correct guide. Provider guides that list the same
programme twice (same title, start a few seconds apart) are deduplicated, and an
IPTV favorite with a linked SAT EPG gets that guide from the gateway right away,
before the next EPG run. The
API still stores multiple memberships and per-folder sources
(`folders`, `folder_sources`); the UI manages one bouquet per channel. These
API/storage keys remain unchanged. Legacy `["favorites", "<custom-id>"]`
memberships migrate to the custom bouquet only. Channel refs, Plex guide/stream
identities and custom-bouquet IDs remain stable across renames and reordering;
the former duplicate Jellyfin entry in Favoriten disappears intentionally.
Refresh the Plex channel lineup or DreamPlayer bouquet list after changing
their exports. Movies/series and their VOD folders are unchanged.

The older folder playlists (`/playlist.m3u?folder=…`, `/epg.xml?folder=…`, the
per-provider "Jellyfin playlist mode" with its "e2proxy (shared proxy)" option
and the `jellyfin_token`) were removed in v8.0. `/playlist.m3u?folder=…` now
answers **410 Gone**; `/epg.xml` ignores the `folder` parameter. Stored
`jellyfin_mode`/`jellyfin_token` values are dropped automatically. Use the
Xtream gateway below instead.

Raw SAT/IPTV channels share one upstream connection per channel. Each client
buffers at most 8 MiB (about 5–10 s of HD), all clients together 32 MiB.

IPTV providers often send their timeshift buffer at once when a stream starts
(measured: 19 MiB in 0.5 s). When a client's buffer is full, e2proxy pauses
reading, so the provider slows down and nothing is lost (v9.12):

- One viewer: up to 30 s per pause.
- Several viewers of the same channel: a slow one may hold up the others for at
  most 3 s per minute.

Only after that does the client skip its backlog and continue at the next
transport-stream packet; more than 8 skips within 60 s disconnect it. The log
line `slow client skipped … KiB of backlog` reports this. Before v9.12 the
start burst was skipped immediately. Jellyfin remuxed the hole into its HLS
stream and the browser stopped after a few seconds with "A fatal error was
encountered in the HLS stream" (`FATAL_HLS_ERROR`).

Providers that report `max_connections=1` cannot serve one direct connection
for Jellyfin while another device already uses the account; they commonly return
HTTP 460/403 with zero bytes. Coordinate use of the shared account or
optionally use a separate account.

The main page no longer displays or periodically polls IPTV connection counts.
Provider account details remain available in the IPTV workspace.

The migrated `jellyfin` device profile references a raw `pass` transport-stream
profile. SAT playback starts at a PAT packet where one is immediately available,
has no ffmpeg process, no audio remux, and no artificial real-time prebuffer.
Concurrent requests for the same channel attach to the same receiver/upstream
connection. A 429 with an explicit message is returned when a different
transponder needs another tuner and none is free.
The Vienna-to-Azure path still needs roughly **5–8
Mbit/s upload for each HD channel**, despite the lower CPU use and latency.

### Wurlitzer: IPTV search for Jellyfin

On `iptv` and `both` nodes Wurlitzer starts by default on port **8890**. Open
`http://<private-IP>:8890/` from a trusted IPv4 LAN, and use **Settings →
Wurlitzer** to disable it, change the port, choose providers, set ordered
preferred title prefixes and exclude text. A port conflict is shown in the
service status; e2proxy itself continues running. Changes to the port or
enabled state restart only this listener. SAT-only nodes do not start it.
The listener accepts direct private IPv4 or loopback connections with a
private IP/localhost in the Host header; cross-site browser requests are
rejected, and so is everything else unless **external access** is enabled.

**There is no password.** Anyone who can reach the port and types a user name
can search, preview and change that user's list (without users: the shared
selection, LAN only). The listener does not expose e2proxy's administration API.

#### Access from outside (12.0)

**Settings → Wurlitzer → Allow access from outside** (off by default) also
serves public clients, reverse proxies and tunnels (forwarded headers, any host
name, `https` origins). From outside:

- sign-in is required, so without Wurlitzer users everything stays blocked;
- after 20 failed sign-ins in 5 minutes outside sign-ins answer 429 (local
  sign-in keeps working);
- behind HTTPS (`X-Forwarded-Proto: https`) the cookie is marked `Secure`.

The user name is then the **only** protection: anyone who knows or guesses it
can use your IPTV account for previews and change that list. Use names that are
hard to guess and HTTPS. The proxy must pass the original `Host` header
through. Publish **only** port 8890, never 8888 (administration without any
authentication). The tunnel, DNS and firewall/NSG rules are set up outside
e2proxy. The setting is local to the node (`wurlitzer_access.json`, not
synced); an older version ignores it after a rollback and stays LAN-only. For
stronger protection put an identity check (e.g. Cloudflare Access) in front and
prevent origin bypass.

#### Personal lists per user (12.0)

Under **Settings → Wurlitzer → Users** add users. As long as no user exists the
Wurlitzer behaves as before (shared selection, no sign-in). With at least one
user the page asks for the **user name only** (no password). The name is kept in
an `HttpOnly`, `SameSite=Strict` cookie for 7 days; every visit extends it by
another 7 days, **Sign out** ends it, and deactivating a user ends all of that
user's sessions. **A name is not a password:** this separates lists for comfort,
not for security.

Each user has an own movie and series list (including own exceptions and future
episodes); the shared selection, its exports and Live TV stay unchanged. Lists
start empty. Users search their own IPTV provider — choose it per user in the
user settings or under IPTV sources; without a choice the gateway's default
provider is used. Users remove their titles themselves on the Wurlitzer page
(**Manage my movies and series**). Deleting a user removes the personal lists
and disables its plugin entry; the Jellyfin account and libraries are kept.

**Jellyfin** needs the configured auto-sync (URL + API key), an enabled Xtream
gateway and the Xtream Library plugin. **Create Jellyfin libraries** adds, for
this user, an own plugin provider (own gateway account, folder
`<root>/<name>-<id>` next to the current plugin library) and the two libraries
(default `<name>s Filme` / `<name>s Serien`, renamable). The step is safe to
repeat. Then assign an existing Jellyfin user or create one — the generated
password is shown **once** and never stored or logged. New users only see their
own libraries. **Jellyfin users with access to all libraries (and
administrators) also see personal libraries**: use **Preview** and **Apply**
under *Jellyfin libraries and access* to switch non-admin users to an explicit
library list without the libraries of others. Administrators always see
everything. Changed users no longer get new libraries automatically.
Adding or removing a title triggers the Jellyfin sync immediately; the page
reports the call, while import and scan can take a few minutes. A change made
while a sync is already running starts **one further sync right after it**
(Jellyfin ignores a start request for a running task), so it is not lost.

The per-user plugin entries use a full, not incremental, sync: otherwise the
plugin would not write a title again that was removed and re-added. After the
plugin task e2proxy asks Jellyfin to scan the personal folders. Jellyfin skips a
completely empty library folder, so when a user removes the last title e2proxy
deletes the leftover entries itself.

**Two nodes:** with **Config sync** enabled, users, their settings (name,
library names, provider, active, Jellyfin account, "set up" state), their lists
and their exceptions are shared with `iptv`/`both` peers. Names are unique
across nodes (the same name on both nodes becomes one user); lists created
separately before the first sync are merged. Concurrent edits: newer wins,
except that a **deactivation always wins** and **delete wins** over an edit.
Movies, and each chosen or excluded season/episode of a series, are merged one
by one: changes to different entries are both kept, and for the same entry the
later change wins (as noticed by the sync, about 30 s; a removal and re-add
within one round counts as unchanged). Switching a series to "all episodes"
survives a concurrent episode change; removing a whole series wins over it.
Deleting on one node deletes the lists
on the other. The Jellyfin plugin entry, its folder and the cookie secret stay
local: run **Create Jellyfin libraries** only on the node whose gateway the
plugin uses and enable auto-sync there. Changes from the other node arrive
within the sync interval (about 30 s) and then trigger Jellyfin. A peer older
than 12.0 ignores users and lists (it keeps working as before); after a
rollback the data stays and is used again after the next update, but the older
version's gateway does not serve personal accounts meanwhile.

**Live TV:** the Xtream Library plugin groups live channels into categories
(your favorite bouquets) only while exactly one provider is configured. The
first personal list account therefore removes that grouping (channel numbers
and streams stay). e2proxy asks for confirmation first, and **refuses** when
the plugin uses categories as tags while a Jellyfin user is restricted by tags
(that user would see no channels at all).

Limits: included in backups. The plugin stores the gateway password of each
personal account in its own configuration. Up to 20 users.

Search starts only when a query is submitted. Results combine movies and
series from the imported catalogues; the default preferred prefixes are
`4K-DE -` then `DE -`. Exclusions match text case-insensitively. A series can
be added in full, by season or by individual episode without removing existing
selections. Whole-series and season selections also include future episodes;
an individual episode selection does not. Preview
uses the existing provider connection limit and browser-supported formats;
after at least one second of playback the current preview counts as viewed
for this browser session. Adding without it asks for confirmation. A preview
of one episode does not verify every episode.

Series results and **Manage shared selection** have an arrow disclosure with
44-pixel minimum touch targets, keyboard access and expanded-state announcements.
Episodes appear as lists inside expandable seasons, not dropdowns: each search
episode has **Preview** and **Add episode**, each managed episode has **Remove
episode**. Long seasons reveal 50 more episodes per click.
CI explicitly runs the desktop/touch removal and phone-list pagination browser
regressions after installing Playwright, so they cannot be skipped merely because
the earlier general pytest step runs before that installation.
Management lists selected movies and series from the enabled providers. Expand
a series and then a season to remove one episode, that season, or the whole
series. Each confirmation names the scope and warns that the change affects
**all users, Plex and Jellyfin**, not just the current browser.

An episode removal is a durable exception: the series/season subscription and
its other future episodes remain. Removing a season excludes that season's
future episodes too, without cancelling other seasons or future seasons of a
whole-series subscription. Removing the last current episode does not cancel
the subscription. Adding an episode back restores only that episode; adding
a season back restores that season; adding the whole series clears all its
exceptions. A whole-series removal cancels the subscription and all its exports.
Management uses saved episode rows, so removal works without contacting a
failing provider. A stale management view is rejected rather than overwriting
another change; collapse and expand the series to reload it. The list is
paginated and shows the first 10,020 titles.

**Upgrade/rollback:** partial removals require **11.5 or newer on every node**.
Exceptions live in an additional table in `iptv_plex.sqlite3` (covered by existing
manual/pre-rollout SQLite backups) and an independent `vod_exclusions` sync
domain. Missing fields/documents from 11.3/11.4 cannot erase them; old code
leaves the table intact. However, **older nodes and rollback versions cannot
enforce exceptions** and may re-export removed episodes. Keep VOD delivery and
sync stopped on old nodes until all nodes are upgraded. Before rollback, stop
VOD delivery/sync, retain a current backup (including the database and sync
state), and do not restore an older backup over it expecting new exceptions to
survive. After re-upgrade refresh selected series before resuming delivery:
this prunes episode rows that old code may have restored. Exceptions remain
dormant after whole-series deletion; an explicit whole-series add clears them.
Cross-node concurrent edits retain the existing newer-wins/conflict-log policy;
there is no atomic two-node transaction.
Moving a series with active exceptions to another provider (including renewal
takeover) is explicitly refused rather than guessing excluded episode identities;
keep that series on its provider or deliberately re-add the whole series first.
Undo also reports and skips a series given exceptions after its move.

The selection is stored even if Jellyfin is unavailable. Actual import requires
an enabled Xtream gateway, the relevant VOD category selected in the Jellyfin
plugin and configured Jellyfin auto-sync (see below). The existing sync
coalesces changes for approximately 30 seconds; the page reports the latest
operation without claiming that the particular title is already visible.
If the plugin task fails, check Jellyfin and retry the selection or use **Sync
now** in IPTV settings. Recent Wurlitzer activity appears in its settings and
the normal rotated application logs without search terms or credentials.
For central catalogues the owner must also support Wurlitzer searches; an older
or unavailable owner is not silently replaced by the local partial catalogue.

### Xtream gateway for Jellyfin

The optional gateway exposes selected live TV, movies and series using the
Xtream `player_api.php` and `xmltv.php` conventions. It is disabled by default.
SAT is streamed through e2proxy as raw transport stream using the existing
shared-tuner Jellyfin profile; Jellyfin may transcode for its clients. IPTV
and VOD respond with HTTP redirects: video travels from the provider to the
player, not through the Pi or WireGuard. Provider credentials appear in those
redirects and may be retained by the player or provider. **HTTP exposes those
credentials and traffic between the player and provider; WireGuard does not
protect that connection. Use an HTTPS provider URL where available.**

1. In **IPTV → Providers & settings**, select an existing provider in the Xtream gateway
   card. Its sources are preferred; selected titles and channels of the other configured providers are
   exported too and use their own accounts (v11.1). If the chosen provider is deleted, the first remaining
   one takes its place. The account may also serve Stream, Record and other consumers; its
   active server is used unless an optional alternative direct URL is set.
   Set gateway credentials,
   the advertised tuner limit; enable and save. The gateway password is stored
   salted and hashed. No separate admin token is required.
2. Use the **Folders** of **IPTV → TV channels** for live TV: every folder
   whose Jellyfin selector is on becomes a category. Favorites with no usable
   source, and favorites not selected for a Favoriten folder
   exporting *selected channels only*, are omitted.
   In **IPTV**, select movies or series from an imported
   catalogue and use **VOD folders** and **Assign folders** to organize them.
   Existing selected VOD is migrated to default folders; Plex's filesystem
   layout is unchanged. Selections are never silently reassigned to
   another provider because its item IDs may differ.
3. Configure an Xtream-compatible Jellyfin client/plugin with the private
   e2proxy base address and the gateway credentials, select the desired
   categories, and enable its hourly sync and library scan or file monitoring.
   An isolated test with Jellyfin 12.4 and Xtream Library 2.0.39 imported and
   streamed synthetic live TV, a movie and an episode; compatibility with the
   deployed Jellyfin version, real provider playback, seeking and guide refresh
   still require deployment verification. Select transport-stream live output
   and limit sync parallelism to 1. Selected series are refreshed hourly
   while the gateway is enabled; **Load new episodes now** triggers an
   immediate e2proxy refresh. Episode changes update the gateway's
   content-derived `last_modified` revision so the plugin's incremental sync
   can discover them.
4. Optional **Jellyfin auto-sync** (IPTV → Providers & settings, below the gateway card):
   enter the Jellyfin base URL reachable from the Pi (e.g. the WireGuard
   address `http://10.203.20.1:8096`) and a Jellyfin API key (Dashboard → API
   keys). About 30 s after selected movies, series or VOD folders change,
   e2proxy starts Jellyfin's **Sync Xtream Library** task (task key
   `XtreamLibrarySync`), which also triggers the plugin's library scan.
   Repeated changes are coalesced, and only a real change of the gateway's VOD
   selection triggers a sync, so hourly refreshes without new episodes do not.
   **Live TV:** about 30 s after favorites, channel folders or the gateway
   settings are saved, e2proxy compares a fingerprint of the exported live
   channel list and, only if it changed, starts Jellyfin's **Refresh Guide**
   task (key `RefreshGuide`), which rebuilds Jellyfin's channel list (removed
   SAT/IPTV channels disappear). Because the Xtream Library plugin caches the
   channel list (`M3UCacheMinutes`, default 15), one follow-up refresh runs
   16 min later; a newer change supersedes it. Without auto-sync, run
   Dashboard → Scheduled tasks → *Refresh Guide* manually.
   **Sync now** starts the task immediately. After each triggered run e2proxy
   waits until the task reports *Completed* (polled every 5 s, ≤ 10 min), then
   checks the library 10, 30, 60 and 120 s later and deletes (`DELETE /Items/{id}`)
   what the plugin leaves behind. Only items whose `.strm` URL carries this
   gateway's account (`/movie|series/<gateway user>/…/<id>`) are considered:
   - *superseded duplicates* of a renamed title: a movie/series folder all of whose
     gateway streams also exist in a strictly newer folder with the same parent;
   - *orphans*: folders none of whose streams the gateway still exports, and single
     episodes no longer exported in a series that still is (the plugin's own orphan
     cleanup refuses these when they exceed its 20 % safety threshold, which a small
     curated library hits quickly). Skipped entirely while the export is empty.

   If something was removed, the task runs once more: the plugin skips a title whose outdated
   folder still exists, so only this second run recreates it with current addresses.

   More than 20 folders or 200 episodes in one pass are treated as a fault and
   nothing is deleted. The result (e.g. "sync completed, 3 old entries removed") is
   shown as the last sync status. The key is stored write-only in
   `jellyfin_sync.json` (0600, included in backups), never returned or logged;
   redirects are not followed so the key cannot leak to another host. Failures
   are only logged (component `jellyfin`) and never block e2proxy. The
   plugin's own hourly sync remains as a fallback.

Only direct LAN/WireGuard peers are accepted, and requests carrying forwarding
headers are rejected. **Do not expose these endpoints through a public reverse
proxy**, including one that strips forwarding headers: the application cannot
identify the original client in that case. Gateway settings, like other e2proxy
management APIs, are not authenticated; any private client with access can
change them. Keep the entire management interface on a trusted network.
Protect Jellyfin plugin files and any plugin-generated playlists: gateway
credentials can be present in URLs. Gateway access logs redact credentials,
but e2proxy cannot control other applications' logs.

The tuner limit is an advertised hint, **not an enforced provider limit**.
Once redirected, e2proxy cannot observe completion, prevent clients reusing a
URL, identify direct consumers, or atomically reserve a provider slot. Provider
counts may include other devices and change between checks; coordinate all
consumers and configure Jellyfin limits accordingly. A dedicated account is
optional. A strict limit requires a
media proxy or reliable provider session control.

The gateway bounds a VOD snapshot to 50,000 rows, filtered XMLTV to 32 MiB,
parallel authentication to two requests, and selection-building to one request;
busy or oversized operations fail explicitly instead of returning partial
catalogues. The gateway does not transcode or buffer IPTV/VOD media. ⚠️ OFFEN:
measure peak memory and actual sync time with the production catalogue on the Pi.

Missing IPTV bouquet names are fetched from the provider on demand and cached;
the refresh button reloads them without reimporting the full catalogue. Failed
name refreshes retain the previous names. A first browse builds a local SQLite
index. Old catalogues contain their original single `category_id`; if a provider
only supplied additional `category_ids`, reimport is needed to recover those
additional memberships. Sender IDs and existing favorites do not change.

For live IPTV transport streams, provider HTTP redirects are followed up to three
times. A different destination must resolve to a public address; HTTPS-to-HTTP
downgrades and redirect URL userinfo are rejected. The configured provider may
use plain HTTP, which does not protect credentials or stream traffic on the network.
The WebUI applies its selected transcoding profile to IPTV without occupying a
SAT tuner; choose Web-SD or Web-HD rather than passthrough for browser playback
(used only when direct play – the built-in `web-direct` remux – is not possible).
Plex, OpenWebif and recording requests retain their existing IPTV passthrough.
Provider URLs are not passed to ffmpeg or logged. HLS playlists are not supported
by this transport-stream path. Transcoding uses additional CPU and memory.
Only one IPTV WebUI transcode can run at a time; a second waits up to five
seconds for it to stop; then the next source of the favorite (for example SAT)
is tried, or HTTP 503 is returned if there is none.
This limit does not include SAT transcodes, which also consume memory.

Under **IPTV → Movies & series**, select a provider and click **Update catalogue
now**, or use the button directly on its card under **IPTV → Sources**, to
download and import its channels, movies and series in one operation. Manual
updates also require no local activity and a provider-reported zero active
connections; an unavailable connection count defers the update.
The existing selections remain separate: new movies and series must still be
selected for Plex or the Xtream gateway. **Load new episodes now** updates
episodes of already selected series separately.

If channels, movies and series were imported but the EPG update fails, the UI
reports the completed catalogue and an EPG warning, rather than suggesting that
the whole import failed. The previous EPG cache is retained. The status API
continues to report the failed EPG step and its reason.

On IPTV-capable nodes, the catalogue also refreshes once per provider between
03:00 and 06:00 in the container's system timezone. The supplied Compose file
does not set `TZ`, so the image normally uses UTC. Every ten minutes during
that window it retries a provider whose connection status is unavailable or
reports active connections. It also checks local streams and VOD activity.
It refuses the automatic run when a configured peer is unreachable or is
IPTV-capable and keeps its own catalogue: there is no cross-node provider lease.
Peers that use this node's catalogue do not pause it; nodes that use another
node's catalogue never import themselves. All relevant nodes must be configured as peers
for this safeguard to see them. The provider's connection count is a snapshot,
not a lock: a stream can start after the check or be omitted by the provider.
An import error is logged and retried the following night; completed catalogue
parts may already have changed.

For a provider, click **Check catalogue size** first. It downloads the channels,
movies and series lists to a private temporary directory, measures them, and
keeps those files for **Import measured catalogue** (one provider at a time,
for up to one hour).
Each provider has separate limits for channels, movies and series, each adjustable
from 1 to 256 MiB. Existing providers inherit their old total limit for each list;
new providers default to 48 MiB per list. The measurement and import process the
lists sequentially, not in parallel. A separate hard cap of 256 MiB total bounds
all staged download data regardless of the category limits;
the temporary SQLite validation database is capped at 512 MiB per list. XMLTV
is fetched during import and has its own 64 MiB uncompressed limit.
XMLTV may contain a simple `<!DOCTYPE tv SYSTEM "xmltv.dtd">` declaration.
External DTDs are never fetched; internal DTD subsets and entity declarations
are rejected, and an unresolved entity fails the import. The previous XMLTV
cache remains available after a failure.

Under **Provider details**, channels, movies, series and XMLTV each have a
download button and an explicit **Copy URL** button. Downloads use a private
temporary file, one operation at a time; each JSON download is limited to
256 MiB and XMLTV to 64 MiB uncompressed. Downloaded files are raw provider
data, not automatically anonymized. Check and remove credentials, tokens,
personal data and provider-specific URLs before sharing them.

**Security:** A copied provider URL includes the stored username and password.
The WebUI has no login: anyone who can reach it can request those URLs. Clipboard
contents and browser history may retain credentials; use the feature only on a
trusted network. Per-provider schema notes are visible to WebUI users, are
documentation only and must not contain credentials or sensitive data.
They do not change the importer.

**Import measured catalogue** reuses the staged lists and parses JSON one entry
at a time through a temporary SQLite database, so response size does not become
a similarly large in-memory JSON object. Individual entries are capped at 1 MiB.
The Pi's separately enforced e2proxy RSS/memory limit is 512 MiB; the provider
size setting is a network/data-volume limit, not a way to increase container RAM.
An exact size check itself transfers the full catalogue lists and temporarily
uses disk space; lists above the hard cap stop before import. Search is local,
accent-insensitive and paginated; a failed refresh retains the previous data
for the failed part.
The limits bound data volume, not peak memory or disk use; existing channel caches,
concurrent streams and SQLite processing also consume resources.
During import, the UI and log show the current step, completed steps and a
safe error category (plus relevant numeric details such as an HTTP status or
limit and measured sizes). Logs also show item counts and duration. Provider responses, URLs,
usernames and passwords are not included in these import diagnostics. The
previously imported data for a failed part is retained; completed parts may
already have been updated.
After a successful import, live channels can be passed through e2proxy to web,
Plex's HDHomeRun lineup, and Dream Player via the e2proxy OpenWebif favorite list
or M3U. e2proxy does not transcode these streams; clients may still request
transcoding at their own playback server. The provider XMLTV is merged into
e2proxy's XMLTV output on the next EPG run, including when no SAT receiver is
available. Catalogue import is manual.
Catalogue downloads can briefly return HTTP 409 while a previous download is
still being cleaned up, even after its response body has been received.
The container UI selftest checks that the current Plex compatibility warning
is present; real Plex playback and seeking remain unverified.

Scheduled and manual recordings use the provider marked **Preferred for
recording** when selecting among linked alternate sources. IPTV recordings use
the existing e2proxy ffmpeg recorder and do not allocate a SAT tuner. Plex VOD
is managed in **IPTV → Movies & series**; see [IPTV VOD for Plex](#iptv-vod-for-plex).

### IPTV VOD for Plex

Plex does not play `.strm` files, so e2proxy publishes the selected Xtream
movies and episodes as a **read-only virtual HTTP directory** at
`http://<e2proxy>:8888/iptv/plexfs/`. An rclone `http` mount turns it into a
normal file system for Plex. Nothing is downloaded: every read is proxied to the
provider on demand.

1. Import the provider catalogue, then open **IPTV → Movies & series** and select movies, whole
   series, seasons or individual episodes. Whole-series selections include
   future episodes; selected seasons receive new episodes automatically.
   Selected series are refreshed daily and can be refreshed manually.
   Under **Currently selected**, use **Edit** to change an existing series'
   whole-series, season or episode selection without searching the catalogue
   again. The editor stays open during automatic status updates and always
   uses that series' provider, independently of the catalogue provider filter.
   **Remove** (with confirmation) removes a movie or series from the selection
   and from `/iptv/plexfs/`, not provider media. Removal also works when its
   provider has already been deleted.
2. Set **Concurrent provider connections (VOD)** to what the provider allows
   (default and minimum **1**, maximum 8). This limit covers playback and size
   probes; live IPTV streams are counted separately by the provider.
3. Mount the tree with rclone (the stack lives in
   `bjoernhoefer/raspberrypi_management`): rclone mounts
   `http://127.0.0.1:8888/iptv/plexfs/` at `/mnt/iptv_vod/plexfs`, and the
   Plex container gets `/mnt/iptv_vod:/media/iptv_vod:ro,rslave`. Create a
   Movies library on `/media/iptv_vod/plexfs/Movies` and a TV library on
   `/media/iptv_vod/plexfs/TV`. rclone sends one HEAD per file while listing;
   e2proxy answers it from the size cache without a provider connection.
4. Optionally enter the Plex library section ID. If the Plex URL and token are
   configured under **Settings → Recordings**, selection changes, catalogue
   refreshes and newly sized files trigger a scan of that one library.

**Tree contract** (stable; directories end with `/`, links are relative and
percent-encoded, Apache/nginx autoindex-style HTML):

```
/iptv/plexfs/Movies/<Title> [<p>-<i>]/<Title> [<p>-<i>].<ext>
/iptv/plexfs/TV/<Series> [<p>]/Season NN/<Series> - SNNEMM - <Episode> [<p>-<i>].<ext>
```

`<p>`/`<i>` are short hashes of the provider and item IDs (unique, stable,
ignored by Plex's name matching); `<ext>` is the provider's real
`container_extension` (for example `mkv`, `mp4`). No credentials appear in the
tree.

**File sizes.** rclone sends one `HEAD` per file while listing. e2proxy answers
every `HEAD` from a persisted size cache (`/data/iptv_plex.sqlite3`) and never
opens a provider connection for it. Sizes are learned in the background with a
`Range: bytes=0-0` probe (respecting the connection limit; while all slots are
busy the check is deferred to the next wake) and from every proxied response (`Content-Range` total or
`Content-Length`). **A selected file whose size is still unknown is not listed**
(the WebUI shows how many are pending); it appears after its probe succeeds and
the Plex library is scanned again. Failed probes back off: a file is retried
after as long as it has been failing (at least 10 minutes, at most once a day),
because on a one-connection account every probe blocks live TV for minutes
(the provider keeps counting the connection; clients then get `460`).
Xtream providers answer `400` while all account connections are in use (for
example another app is watching); the first refusal ends the probe round for
that provider, so a full account costs one request per round, not one per file.

**Delivery checks.** Activating a movie or newly selecting episodes wakes the
existing sequential background probe. It reads **one actual byte**, not just
headers, and requires a positive file size. **Currently selected** shows checked,
pending and failed counts per movie/series, the last check time and concrete
errors such as **HTTP 406**, **HTTP 429**, **0 bytes**, or connection failures.
HTTP 406 is shown verbatim (its standard meaning is “Not Acceptable”; providers
may use nonstandard codes for connection limits). Failed items remain selected
for later retries but unknown-size files stay out of the Plex tree. Existing
size-only cache entries are explicitly unverified, not claimed playable.
Newly activated items are checked again even when an old size is cached;
unchanged selected episodes are not repeatedly probed. Busy playback slots take
priority, and the existing 10-minute-to-one-day retry backoff remains in force.
Reading one byte does **not** verify decoding, full-file integrity or real Plex
playback, and it does not inspect a provider's direct consumers.

**Playback.** `GET` forwards a single byte range to the provider and returns its
`206`/`Content-Range`; multiple ranges get `416`. If the provider ignores a range
with an offset, e2proxy answers `502` rather than sending wrong bytes. When all
connection slots are busy, e2proxy waits at most 3 s and then returns `503` with
`Retry-After: 5` – requests never queue indefinitely. A new request for the
*same* file replaces the older reader (that is how rclone/Plex seek), so seeking
works with a single provider connection; a second title cannot play while
another one is streaming at limit 1.

**Recommended Plex library settings** for these libraries (each avoids reading
whole files through the single provider connection): disable *Generate video
preview thumbnails*, *Generate chapter thumbnails*, *Generate intro video
markers*, *Generate credits video markers*, *Analyze audio tracks for loudness*,
and *Enable … deep media analysis*; keep *Scan my library automatically* off
(rclone mounts do not emit change events – e2proxy triggers scans).

The Web UI/API has no built-in authentication: keep e2proxy, the rclone mount
and Plex on a trusted network. Real Plex playback/seeking depends on provider
Range support and is a deployment-time verification item.

**Upgrade from 6.10:** the old `.strm` export is gone. On start e2proxy deletes
the `.strm` files it wrote under `/data/iptv_plex` (recognised by name pattern
and content) and the folders that become empty; other files are left alone.
Remove the old `/home/pi/e2proxy/data/iptv_plex` volume from the Plex container
and the old library paths. The former "e2proxy URL reachable from Plex" setting
is no longer needed and is dropped.

The passwords are stored **unencrypted** in `/data/iptv.json` with owner-only file
permissions, separately from `/api/config`, and are not returned by the settings
API. The Web UI/API has no built-in authentication or TLS: restrict access to a
trusted network and use HTTPS to the provider when available. HTTP provider URLs
send credentials unencrypted. No provider connection limit is enforced yet;
multiple clients may consume multiple provider connections.

Other configuration is stored in `/data/config.json`.

## Web UI

| Page | URL | Description |
|------|-----|-------------|
| Main | `/` | Channel list, player, tuner status |
| IPTV | `/iptv` | Select IPTV movies, series, seasons and episodes for Plex |
| EPG Browser | `/epg-browser` | Interactive timeline with recording buttons |
| Sender & Sources | `/settings/senders` | Hybrid SAT/IPTV favorite folders and source matching; `/favorites` remains compatible |
| Settings | `/settings` | Configuration, maintenance, EPG, recordings, usage report |
| Help | `/help` | Feature overview, API reference, changelog |

### Switch analysis & usage report

The Settings page has a **📊 Auswertung / Usage** tab combining two things.

**Switch tuning analysis.** Every zap and stream start is recorded as ok/fail per channel.
The *Analyze* button turns that history into concrete suggestions — tighten channels that
fail too often (more zap wait, larger probesize, or NoLatency off), loosen channels that are
provably reliable. Suggestions are shown as a preview table and only written when you apply
them.

Rather than a fixed failure-rate threshold, the heuristic uses a **Wilson score interval**,
so the sample size decides how much a rate is trusted: 1 failure out of 20 (lower bound 0.9 %)
does *not* trigger, 2 out of 20 (lower bound 2.8 %) does. A channel needs at least 10 starts
resp. 10 zaps before any rule fires, and zap rules and start rules are gated separately —
otherwise a channel with many zaps but few starts triggers a start rule on a 3-sample basis.
Because a channel you watch often will accumulate more failures in absolute terms, exposure
(watch sessions, watch time, failures per hour) is reported alongside the rate.

Note that a perfectly reliable channel produces *no* suggestion when the global config is
already at its most aggressive — there is simply nothing left to loosen.

**Usage report.** Stream sessions are aggregated into a persistent store (`usage_stats.json`)
answering: which device streams most, which channel is watched most, which programmes are
watched repeatedly (i.e. worth a recording timer), and which interfaces (proxy, OpenWebif,
Plex DVR, EPG, API) are actually used, plus a distribution over hours and weekdays. Programme
titles are resolved from the EPG cache at the time of viewing.

IPTV is reported separately (since v9.11): watch time, the split between live TV, series and
movies, and the most watched IPTV channels, series and movies (episodes are grouped under their
series). Values recorded before v9.11 are kept and count as SAT. How it is measured:
- **Live TV** counts from the first delivered byte until the stream ends (from 5 s). Recordings
  by e2proxy itself do not count; an external DVR (Plex, Jellyfin) looks like a viewer and does.
  Channels with the same display name are merged.
- **Movies/series** (Xtream gateway in `proxy` mode, plexfs, WebUI preview): all requests of one
  client for the same title form one session. The time data flows plus gaps of up to
  2 min counts, from 60 s and 8 MiB; size probes and short library scans do not, and a paused
  player adds at most 2 min. This is delivery time: a
  player that buffers a whole file quickly is undercounted, a longer media analysis by Plex or
  Jellyfin counts as watching.
- With gateway delivery `redirect` (default) players fetch directly from the provider; e2proxy
  sees none of it (`vod_redirect`: none of the movies and series). The report shows a hint, `proxy` makes this usage measurable.
- Statistics are local to each node. IPTV relayed through an `iptv` node counts on both nodes – do
  not add them up. The `iptv` node counts a relayed channel once, however many viewers share it
  (the client that opened it decides whether it counts as a recording), and does not see live
  streams, movies or series that another node fetches directly from the provider.
- Live streams still open when e2proxy stops are not counted. A damaged `usage_stats.json` is kept
  as `usage_stats.json.corrupt-<timestamp>`.

### WebUI internals (self-check + extraction boundary)

All browser-facing code lives in the `e2proxy/webui/` package: the i18n engine (`I18N_JS`), base
stylesheet (`CSS_BASE`), the shared page shell (`html_page`), and one module per page
(`page_main`, `page_help`, `page_favorites`, `page_epg`, `page_settings`). Extension UI
(e.g. `e2proxy/recorder/ui.py`) is injected into these pages and covered by the same checks.

Because the UI markup/JS is embedded in Python f-strings, a stray escape (e.g. a literal
`\n` inside a `'...'` JS string) can silently corrupt a whole `<script>` block and break
every tab/button on a page. A built-in **self-check** guards against this:

```bash
# Validate all pages' embedded JavaScript without starting the server
python3 -m e2proxy --selfcheck   # exit 0 = OK, exit 1 = broken (use as a pre-deploy gate)
```

It renders every page and reports four classes of defect that have each caused a dead UI
before:

| Check | Catches |
|-------|---------|
| unterminated string literals | a `'…`/`"…` that runs into a newline |
| nested/escaped quotes | `onclick="f('a', 'b\'c')"` — string followed by a bare identifier |
| unbalanced `()`, `[]`, `{}` | a `function x() {` declaration line lost while editing |
| unresolved references | `escHtml(…)` called on a page that never defines it, and inline `onclick="foo()"` handlers with no `foo` |

The last class is the important one: such code is *syntactically perfect* and only fails at
runtime, so a parser alone never sees it. String, template, regex and comment content is
masked out first (`${…}` inside template literals stays visible, since it is real code), then
all declarations — `function`, `class`, `const/let/var`, parameter lists, arrow parameters,
`catch (e)`, destructuring and `window.X =` — are collected and compared against every call
site. Browser globals are allow-listed. Note that helper availability differs per page
(`escHtml` exists on the main page but not on Settings), which is exactly what this catches.

The same check runs automatically at startup and logs `WebUI self-check: OK` (or a loud
`ERROR` listing the offending page/script/line). It is part of the CI gate and of the container
selftest, so a broken build can never replace a running one. In addition `pytest`
(`tests/test_webui.py`) feeds every inline script of every page through `node --check`,
with the recorder both enabled and disabled.

Static analysis has limits — it finds missing functions and broken syntax, not logic errors
(e.g. a wrong API field name). A browser click-through remains the final stage.

## Versioning

- **Official version** (`VERSION`) follows major/minor and is only bumped when a Pull
  Request is opened.
- **Internal build id** (`INTERNAL_VERSION = <VERSION>+<branch>.<sha7>`) uniquely identifies
  the deployed build. It is injected at image build time (`GIT_SHA`/`GIT_BRANCH` build args →
  `E2PROXY_BUILD_SEQ`/`E2PROXY_BUILD_BRANCH`), local runs show `+local.dev`. It is
  reported by `/api/version`, printed in the startup log **and shown in the UI** (Settings →
  About, and the Help page header) so you always know exactly which build is running on a host.

## API

### Channels & EPG

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/channels` | GET | All channels (247+) |
| `/api/favorites` | GET/POST | Favorite channels with bouquet memberships and independent `jellyfin`/`plex`/`enigma` booleans |
| `/api/folders` | GET/POST/DELETE | List, replace or delete ordered favorite bouquets (`POST` body is the full list or one bouquet; `jellyfin`/`plex`/`enigma` booleans; `jellyfin_scope` `all`/`selected` retained for compatibility, not a UI control) |
| `/api/favorites/add` | POST | Add one IPTV favorite without replacing the existing list |
| `/api/favorites/logos` | GET | Favorite logos overview (name, ref, current + auto URL, custom flag, `plex_ok`) |
| `/api/favorites/logo` | POST | Set a custom favorite logo (`{name, url}` or `{name, data}` base64) — converted to PNG |
| `/api/favorites/logo/reset` | POST | Remove custom logo, fall back to automatic (`{name}`) |
| `/api/channel-media` | GET | Favorites with logo origin (alias/db/match/none) and EPG status |
| `/api/channel-media/logos` | GET | All available logos for the picker |
| `/api/channel-media/logo-alias` | POST | Assign an existing logo (`{name, target}`; empty target = automatic) |
| `/api/channel-media/epg-candidates` | GET | SAT channels with EPG (`?q=&for=`), suggestions first |
| `/api/channel-media/epg-link` | POST | Link an IPTV favorite to a SAT guide (`{ref, epg_ref}`; empty = remove) |
| `/api/epg/data` | GET | EPG data (28h window, JSON) |
| `/api/epg/status` | GET | EPG update status |
| `/epg.xml` | GET | XMLTV for Plex/Kodi |
| `/playlist.m3u` | GET | M3U (`?profile=…&list=favorites`); `?folder=…` returns 410 since v8.0 (use the Xtream gateway) |

### Recordings

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/record/start` | POST | Start recording (`{ref, title, duration, kind}`) |
| `/api/record/stop` | POST | Stop recording (`{recording_id}`) |
| `/api/record/status` | GET | Active recordings |
| `/api/recordings` | GET | Recorded files |
| `/api/recordings/delete` | DELETE | Delete recording |

### IPTV providers

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/iptv/providers/access` | POST/DELETE | Add/change or remove a dated access of a provider |
| `/api/iptv/providers/adopt/preview`, `/api/iptv/providers/adopt` | POST | Compare with / take over an existing provider as renewal |
| `/api/iptv/duplicates`, `/api/iptv/duplicates/apply` | POST | Find selected entries at another provider; `live_action` `replace` moves, `reserve` moves and keeps the old one as backup, `add` only sets the backup |
| `/api/iptv/duplicates/undo` | GET, POST | Latest move / take it back (`{"id": …}`) |
| `/api/iptv/duplicates/hint?provider=…` | GET | Providers that may match a newly imported one |

### IPTV VOD for Plex

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/iptv/plex` | GET | Providers, selected media with per-title delivery counts/errors/check time, stream limit, pending size probes and refresh status |
| `/api/iptv/plex/backup` | POST | Remove the backup connection of a title `{"provider_id", "kind": "movie"&#124;"series", "id"}` |
| `/api/iptv/plex/settings` | POST | `{"max_streams": 1–8, "section_id": "…"}` – connection limit per provider and optional Plex library ID |
| `/api/iptv/plex/movie` | POST | Select or remove an imported movie |
| `/api/iptv/plex/series?provider=…&id=…` | GET | Load bounded provider season/episode details |
| `/api/iptv/plex/name` | POST | Set a display name `{"provider_id", "kind": "movie"&#124;"series", "id", "name"}`; empty name restores the provider title |
| `/api/iptv/plex/series` | POST | Select all series, seasons or individual episodes |
| `/api/iptv/plex/refresh` | POST | Start a bounded refresh of selected series |
| `/api/jellyfin/sync/settings` | GET/POST | Jellyfin auto-sync: `{"enabled", "url", "api_key"}`; GET returns `has_api_key` and the last trigger result, never the key |
| `/api/jellyfin/sync/run` | POST | Start Jellyfin's "Sync Xtream Library" task now |
| `/iptv/plexfs/…` | GET/HEAD | Read-only virtual directory tree of selected VOD (autoindex HTML; files proxied with single byte-range support; HEAD from size cache) |

### System

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/version` | GET | Version + build ID |
| `/api/health` | GET | Health check for monitoring |
| `/api/status` | GET | Proxy status |
| `/api/tuners` | GET | Tuner allocation |
| `/api/config` | GET/POST | Configuration |
| `/api/switch/stats` | GET | Switch-tuning stats (global + per-channel) |
| `/api/switch/settings` | POST | Global defaults and/or per-channel override (`{global, ref, no_latency, zap_wait, probesize}`) |
| `/api/switch/reset` | POST | Reset learned values/stats (`{ref}` or all) |
| `/api/switch/analyze` | POST | Derive tuning suggestions from the collected statistics. `{"apply": false}` returns a preview, `{"apply": true}` writes the per-channel overrides |
| `/api/usage/stats` | GET | Aggregated usage report (devices, SAT channels, `iptv` with distribution/channels/series/movies, programmes, interfaces, hours/weekdays) |
| `/api/usage/reset` | POST | Clear the usage store |
| `/api/logs` | GET | Live logs (`?level=INFO&since=<unix>&n=100`) |
| `/api/logs/history` | GET | Historical logs from disk (`?hours=6`) |
| `/api/diag` | GET | Stream diagnostics: status + live per-stream counters; `?on=1`/`?on=0` toggles verbose mode |
| `/api/backups` | GET | List backups (name, type, created, version, size, encrypted) and encryption state |
| `/api/backups` | POST | Create a manual backup |
| `/api/backups/download?name=…` | GET | Download a backup file |
| `/api/backups/delete` | POST | Delete a backup (`{name}`) |
| `/api/backups/settings` | POST | Set (`{password}`) or remove (`{clear: true}`) the backup encryption password |
| `/api/node/settings` | GET/POST | Node ID, site, role, peers, sites; token write-only (`{token}` / `{clear_token: true}`); private direct clients only |
| `/api/node/catalog` | POST | Catalogue query of a peer (`{op, args}`; peer token, otherwise 401) |
| `/api/node/catalog/state` | GET | Which node holds the IPTV catalogue, imported lists and unused local rows; private clients only |
| `/api/node/catalog/prune` | POST | Delete the unused local catalogue (`{confirm: true}`); private clients only |
| `/api/node/info` | GET | Identity of this node for peers (`Authorization: Bearer <token>`, otherwise 401) |
| `/api/node/peers` | GET | Check all configured peers (status, role, version, latency) |
| `/api/node/epg` | POST | Cached SAT EPG events for `{"refs": [...]}` (peer token, otherwise 401; ≤ 2048 refs) |

### Plex DVR (HDHomeRun Emulation)

| Endpoint | Description |
|----------|-------------|
| `/discover.json` | Device discovery |
| `/lineup.json` | Channel lineup |
| `/device.xml` | SSDP device descriptor |

Plex lineup entries use the stable Enigma2 service reference as `GuideNumber`
(the same ID used by XMLTV), rather than a number derived from the current
favorite position. Adding or reordering favorites therefore cannot redirect an
existing Plex channel to a different stream. After upgrading, refresh Plex's
channel lineup and check its XMLTV channel mappings; a guide refresh alone
updates programme data and may not rescan the tuner. Existing Plex mappings
were created with the old numbers and may need to be remapped or the DVR
recreated once. Plex compatibility with the new IDs and the exact migration
procedure still need verification on a real Plex server. Plex may sort by
channel number rather than the order in the lineup.

Every PR runs HTTP-level HDHomeRun/XMLTV contract tests, including favorite
reordering, removal and re-addition. These tests do not run Plex and cannot
verify Plex's parsing, DVR migration or playback; those require a separate,
isolated Plex test environment.

## Recording Structure

```
/mnt/nvme/recordings/
├── Movies/
│   └── Casablanca (2026)/
│       ├── Casablanca (2026).ts
│       └── Casablanca (2026).nfo
└── TV/
    ├── Star Trek TNG/
    │   ├── Season 07/
    │   │   ├── Star Trek TNG - S07E04 - Gambit.ts
    │   │   └── Star Trek TNG - S07E04 - Gambit.nfo
    │   └── tvshow.nfo
    └── Das perfekte Dinner/
        └── Season 2026/
            ├── Das perfekte Dinner - S2026E163.ts
            └── Das perfekte Dinner - S2026E163.nfo
```

- **Series with TVDB match** → Real S/E numbers
- **Daily shows** → Day-of-year numbering (S2026E163 = June 12)
- **Movies** → `Movies/<Title> (<Year>)/`
- **NFO files** → Plex/Kodi-compatible metadata

## OpenWebif Emulation (Dream Player, Kodi & other Enigma2 apps)

e2proxy can impersonate an Enigma2 receiver on its **standard ports** so any native Enigma2 client — most notably **[Dream Player](https://dreamepg.de) for Android/Google TV** — can talk to e2proxy as if it were a real box, including full EPG.

**How it works:**

- **Metadata & EPG** (`/api/*`, `/web/*`, `/picon/*`, …) are reverse-proxied to a real receiver, so the app sees authentic OpenWebif responses (device info, bouquets, EPG now/next/multi, picons). Every request is access-logged (with status + User-Agent) for easy diagnostics.
- **Bouquet list matches the web UI**: the top-level `getservices` **and** `getallservices` (full-sync) responses are curated and reordered to the same selection/order as the e2proxy web UI, so apps like Dream Player/dreamEPG don't show the receiver's full raw bouquet list. Channels within a bouquet keep the receiver's native order.
- **"Favoriten" bouquet with your arranged favorites**: a synthetic bouquet named *Favoriten* is injected as the **first** bouquet the apps see. It contains exactly the channels from your e2proxy favorites (`favorites.json`), in your drag-and-drop order — not the receiver's `favourites.tv`. Its channel list and EPG now/next are synthesized by e2proxy (per-service EPG merged from the receiver), so the apps show your curated favorites with correct programme info.
- **Streaming** (`/<serviceRef>`) is intercepted: e2proxy picks a **free tuner** (orchestration across receivers) and passes the **raw TS through unchanged** (passthrough, no ffmpeg) — fast and light, ideal for Dream Player/Kodi. Plex keeps using its own HDHomeRun path and is unaffected.
- **Recordings** (`/web/movielist`, `/api/movielist`, `/web/getlocations`, `/web/moviedelete`, `/web/moviedetails`) are served on the Enigma alt-web port `81` (Dream Player's Recordings tab). e2proxy builds an OpenWebif movie list from its own recordings directory (with title/plot/date/duration pulled from the `.nfo` files, and `e2length` formatted in the authentic OpenWebif `minutes:seconds` form) and streams the recording files back with HTTP Range support (seeking), again as raw TS. `getlocations`/`getcurrlocation` advertise the e2proxy recordings directory, and `moviedelete` removes the local e2recorder file (incl. `.nfo` and empty folders). The recordings live on the e2proxy/e2recorder storage, not on the box — so this exposes *your* recordings, not the (empty) box movie list.
- **Per-player profiles**: by default everything is passthrough. If a player can't handle raw TS, add a **User-Agent override** in Settings to force a remux/transcode profile for that player only.

**Enable** (Settings → OpenWebif Emulation, or `config.json`):

```json
"openwebif_emulation": {
  "enabled": true,
  "bind": "0.0.0.0",
  "webif_port": 80,
  "stream_port": 8001,
  "recordings_port": 81,
  "recordings_enabled": true,
  "default_profile": "pass",
  "metadata_receiver": "auto",
  "ua_overrides": [
    { "match": "ExoPlayer", "profile": "remux-ac3" }
  ]
}
```

> Standard ports `80` + `8001` (+ `81` for recordings) must be free on the host (e.g. disable any web server occupying port 80). Ports are configurable; a change requires a service restart. Set `recordings_port` to `0` to disable the recordings movie list.

**Dream Player setup:** add a device pointing at the e2proxy host IP, OpenWebif port `80`, streaming port `8001`, recordings/second web port `81`, no username/password. EPG, channels and recordings are pulled automatically.

**Favorites out of date on one player:** each Dream Player keeps its own channel
database. Run a channel/bouquet data refresh on the affected player (not just an EPG
refresh), select the synthetic **Favoriten** bouquet and check that its receiver
profile points at e2proxy, not directly at a SAT receiver. Configure automatic
channel/bouquet updates in that player where supported; e2proxy cannot push changes
into an app that does not request the list.

Channel and bouquet responses (`/web/` XML and `/api/` JSON, including full sync and
receiver passthrough) prohibit HTTP caching. Each `OpenWebif LIST` log line includes
the requesting IP, listener port, path, User-Agent and a `revision` matching the
`X-E2proxy-List-Revision` response header (SHA-256 prefix of that response body).
Use Settings → Maintenance logs to check whether **each** player actually fetches
the list after a change. EPG requests alone do not refresh its channel database.
Revisions compare identical endpoints/formats, not XML against JSON; they identify
the server response, not confirmation that the app applied it. Probes log at DEBUG.
One favorite snapshot is used per response; full XML sync keeps the nested
favorite channels even when the receiver's own bouquet list is empty.
The isolated `openwebif-favorites` selftest checks fresh responses for two clients
without contacting a receiver or changing persistent configuration.

## Series Recorder (integrated e2recorder)

The former standalone [e2recorder](https://github.com/bjoernhoefer/e2recorder) is built in as an
**optional** extension. It is off by default; enable it under **Settings → Recorder** (or
`"recorder": {"enabled": true}` in `/data/config.json`). When disabled its API answers 404 and
no background thread runs.

- **EPG overview** – broadcasts are marked (planned ⏺, recording, done, skipped, matches a series
  rule); the detail popup offers *record once*, *record series* and *skip/unskip*.
- **Settings → Recorder** – pre/post buffer, late-start tolerance, scan interval and look-ahead,
  stream profile, remote e2proxy instances (extra tuners); series table
  (regex, keep-last, on/off) and planned/recent recordings.
- **Behaviour** – EPG scan every `epg_scan_interval` s over `epg_lookahead_hours`; duplicates
  (same series/channel, overlapping ≥ 60 s, also after EPG time shifts) are planned once; a
  skipped airing stays skipped; back-to-back recordings start 2 min early; if no tuner is free it
  waits up to `max_late_sec`, then fails/skips; `keep_last` deletes the oldest unprotected
  recordings (`.ts` + `.nfo`); a recording that ends well before the broadcast is marked
  *failed* (partial file kept, never counted for keep-last); after a restart running recordings are re-attached or closed.
- **API** – `/api/recorder/settings|status` (always), `/api/recorder/series[/<id>]`,
  `/recordings[/<id>]`, `/event`, `/skip`, `/unskip`, `/protect`, `/scan`, `/epg-marks`, `/tmdb?q=`.

**Migrating from the standalone e2recorder:** stop the old container, copy its `series.json` and
`recordings.json` into `/data/recorder/` of e2proxy, enable the recorder. The `recorder_url`
setting (announce to an external e2recorder) still works for setups that keep the old service.

## Stream Diagnostics (Grafana Loki)

Live streams occasionally freeze for a minute or two. To make that analysable
after the fact, e2proxy writes structured `DIAG` lines (logfmt) that are shipped
to Grafana Cloud Loki by [Grafana Alloy](https://grafana.com/docs/alloy/).

### What is measured

Every streaming loop measures separately how long it waited for **upstream**
data (receiver / ffmpeg) and how long it waited for the **client** to accept
data. That distinguishes the two very different causes of a freeze:

| Field | Meaning |
|-------|---------|
| `read_wait_s` | time spent waiting for the receiver / ffmpeg |
| `write_wait_s` | time spent waiting for the player to read (backpressure) |
| `kind=upstream_no_data` | the tuner/transponder or ffmpeg stopped delivering |
| `kind=client_backpressure` | the player or the network stopped consuming |

A watchdog thread reports freezes **while they happen**, so a stream that never
recovers still shows up.

### Events

| Event | Level | When |
|-------|-------|------|
| `stream_start` / `stream_end` | INFO / WARN | stream opened / closed (summary: duration, MB, kbps, waits, stalls) |
| `stall_start` / `stall_ongoing` / `stall_end` | WARNING | no data for >3 s, still stalled (every 15 s), recovered |
| `ffmpeg_issue` | WARNING | classified ffmpeg message (`dts`, `ts_corrupt`, `cc_error`, `timeout`, `scrambled`, …) |
| `sample` | INFO | throughput sample every 15 s — **diagnostic mode only** |

Stall detection is always on (very low volume). The extra detail — ffmpeg at
`-loglevel verbose` plus throughput samples — is switched on demand:

```bash
curl "http://e2proxy:8888/api/diag?on=1"   # enable
curl "http://e2proxy:8888/api/diag?on=0"   # disable
curl "http://e2proxy:8888/api/diag"        # status + live stream counters
```

The same switch sits in *Settings → Stream-Diagnose*, together with a live view
of throughput, waits and stalls per active stream.

### Shipping to Grafana Cloud

`deploy/grafana/` contains the ready-made setup:

| File | Purpose |
|------|---------|
| `config.alloy` | Alloy config: metrics + Docker logs → Loki (drops SSDP noise, parses timestamp/level, strips the log prefix so `\| logfmt` works) |
| `docker-compose.alloy.yml` | Alloy container (Docker socket, persistent `--storage.path`) |
| `e2proxy-stream-diagnose.json` | Grafana dashboard — import via *Dashboards → New → Import* |

Required environment variables (e.g. in `alloy/.env`):

```
BJOERN01_USER=…            # Prometheus user id
BJOERN01_TOKEN=…           # token with metrics:write
BJOERN01_LOKI_USER=…       # Loki user id
BJOERN01_LOKI_TOKEN=…      # token with logs:write (and logs:read for querying)
BJOERN01_LOKI_URL=https://logs-prod-XXX.grafana.net/loki/api/v1/push
```

> Grafana Cloud access tokens keep the scopes they had when created — after
> changing an access policy you have to issue a **new** token.

`--storage.path=/var/lib/alloy` matters: without it Alloy forgets its read
positions on every restart and replays the whole container log, which Loki
rejects as "timestamp too old".

### Useful LogQL queries

```logql
# all freezes with cause
{container="e2proxy"} |= `DIAG event=stall_start` | logfmt

# longest freeze per channel
max by (channel) (max_over_time({container="e2proxy"} |= `DIAG event=stall_end` | logfmt | unwrap gap_s [5m]))

# throughput per stream (diagnostic mode)
avg by (channel, sid) (avg_over_time({container="e2proxy"} |= `DIAG event=sample` | logfmt | unwrap kbps [1m]))

# ffmpeg problems by type
sum by (kind) (count_over_time({container="e2proxy"} |= `DIAG event=ffmpeg_issue` | logfmt [5m]))
```

## Data Paths

| Path | Content |
|------|---------|
| `/data/config.json` | Configuration |
| `/data/favorites.json` | Favorite channels |
| `/data/epg_sat_events.json` | Last known SAT EPG events (own receivers or peer), served to peers; 0600 |
| `/data/iptv_access.json` | Early switches to a renewal on this node (0600, hashes only, never synced) |
| `/data/iptv_servers.json` | Last working IPTV server per provider on this node (0600, local only, never synced) |
| `/data/node.json` | Node ID, site, role, peers, sites, peer token (0600, local only) |
| `/data/e2proxy.log` | System log (daily rotation) |
| `/data/api_access.log` | API access log |
| `/data/epg_cache.xml` | EPG disk cache |
| `/data/switch_stats.json` | Per-channel switch tuning + zap/start statistics |
| `/data/usage_stats.json` | Aggregated usage report (devices, channels, movies, series, programmes, interfaces) |
| `/data/tmdb_cache.json` | TMDB poster cache |
| `/data/tvdb_cache.json` | TVDB series cache |
| `/data/logos/` | Channel logo cache |
| `/data/custom_logos/` | Manually set favorite logos (uploaded/URL, PNG-converted) |
| `/data/logo_aliases.json` | Logo assignments chosen in IPTV → Logos & EPG (channel → existing logo) |
| `/data/iptv_epg/` | Filtered provider XMLTV per IPTV provider plus `.json` metadata |
| `/data/custom_logo_sources.json` | Public source URL per custom logo (used in XMLTV for Plex) |
| `/data/logo_server.key` | Private key for stable opaque logo URLs; included in configuration backups |
| `/data/recorder/` | Recorder series rules + recordings (`series.json`, `recordings.json`) |
| `/data/backups/` | Configuration backups (`e2proxy-{auto,manual}-<UTC>-<build>.tar.gz[.enc]`), `last_build` marker, optional `settings.json` (backup password) |

In **Settings → Maintenance → Live Logs**, select one or more components to
filter both live and reloaded file logs. New entries include their source module;
older entries without component metadata appear under **Unassigned**. Component
selection filters the display only and does not change logging verbosity. SAT
receiver/streaming, IPTV, recorder/recordings, EPG and other system modules are
grouped separately; messages from shared modules are assigned to their emitting
module unless explicitly tagged.

New rotated logs use `e2proxy.log.YYYY-MM-DD.managed`, so the configured
`log_retention_days` (default 5) applies at rotation. Existing
`e2proxy.log.YYYY-MM-DD` and `e2proxy.log.YYYY-MM-DD.log` archives are preserved
and remain searchable; they are not automatically deleted. Full history still
scans those archives. The container selftest requests `scope=recent`, which
reads the last 1 MiB of the current log plus one byte to detect a partial line,
instead of loading the entire retained history.

`config.json` is host-local persistent configuration and is not included in the
repository or image. At startup, e2proxy loads it first; only if it is missing or
unreadable does it try `/data/config_default.json`. If neither can be loaded,
e2proxy logs an error and starts with empty receivers and profiles. The offline
WebUI self-check can still pass in that state; it does not validate receiver
configuration. On `wien-streamer`, the host's `~/e2proxy/data/config.json` was
confirmed to be valid JSON on 2026-12-05; `config_default.json` was absent.
Tests and CI use isolated data, not the Pi's configuration or credentials.

## Deployment

The container selftest uses a temporary data directory for its synthetic checks;
it must not modify the running installation's configuration or other persistent data.
CI exercises the complete selftest against synthetic sentinel files to guard this.

Before a new build touches the data directory, it writes an automatic configuration
backup of the previous build's data (see [Backups](#backups)); the newest 10 are kept.

Rollouts are fully automated following the pi-ops standard
([`bjoernhoefer/raspberrypi_management`](https://github.com/bjoernhoefer/raspberrypi_management)):

```
PR ──▶ test.yml (ruff · pytest · --selfcheck · docker build + selftest.py)
main ─▶ build-deploy.yml: test ─▶ build arm64 + amd64 image → ghcr.io/bjoernhoefer/e2proxy@sha256:…
                          optional Azure deploy + verification ─▶ deploy matrix, one job per Pi
                              └─ self-hosted runner on the Pi: pi-deploy (guardrails, selftest, rollback)
```

**Several Raspberry Pis:** every entry in [`deploy/targets.json`](deploy/targets.json) is one
rollout target (`host`, `runner_label`, `deploy_user`, `enabled`). To add a Pi: register the app
for that host in the pi-ops inventory, install a deploy runner with label
`deploy-e2proxy-<host>`, add the entry. A failing Pi does not block the others. *Run workflow*
(`workflow_dispatch`) accepts `hosts` = `all`, `none` or `host1,host2`.

**Manual same-image promotion:** set repository variable `E2PROXY_AUTO_ROLLOUT_PAUSED=true`
to make `main` pushes build-only; explicit dispatches still honor `hosts`. After the
build publishes its OCI index, an operator may deploy that exact digest to Azure using
the compatible receiver, wait for its selftest, health and version verification, then
dispatch `build-deploy.yml` on `main` with `hosts=all` and
`image_digest=sha256:<64 lowercase hex>`. The producer verifies the anonymous index,
both linux/arm64 and linux/amd64 image configs, full OCI revision, full build SHA and
`main` branch against the dispatch's source commit; invalid inputs fail without rebuilding.
No image layers are downloaded for this verification. Pi deployment still uses unchanged
pi-deploy. Without the coordination token, the producer **cannot verify Azure**: the
operator must verify the Azure workflow succeeded for this digest before promoting it.
The Pi-only result is not a coordinated cross-host success. Remove the pause variable to
restore automatic push rollout. `hosts=none` remains build-only.

**Optional coordinated Azure release:** once the compatible Azure `e2proxy.yml` receiver is
installed, set the repository variable `E2PROXY_AZURE_REPOSITORY` to its `owner/repo` and
the repository secret `AZURE_E2PROXY_WORKFLOW_TOKEN` to a fine-grained token with Actions
read/write only on that target repository. Neither is needed for Pi-only operation. With
coordination enabled, a missing token fails the release before deploying. A dispatch passes
`action=deploy`, the immutable multi-architecture `image`, full source `expected_sha` and
unique `release_id` (`run_id-run_attempt`); the receiver run must be named
`e2proxy-release-<release_id>`. Azure must deploy and verify that exact image and SHA,
its selftest, health and version before any Pi job starts. Pi's existing pi-deploy runs
the same image and selftest, including health and the running API's build identity. The
producer checks the successful Azure `vm` job and `e2proxy deploy` step for the actual
run attempt; run discovery is bounded by the current producer build job's start time
(read through the source repository's Actions API). The final job also rejects skipped
or unsuccessful Pi deploy steps. Current pi-deploy accepts only
40-character Git SHAs. `hosts=none` is build-only and never dispatches Azure.

This is **not an atomic cross-host transaction**. Each platform handles its own rollback on
failure; Azure can already be updated when a Pi fails or is superseded. Timeouts or
cancellation can leave an Azure run still executing: inspect both workflow runs and the
actual target versions before retrying. Re-run all jobs rather than only failed jobs: the
result check requires Azure confirmation for the current attempt. ⚠️ OFFEN: set up the target credential and validate
the receiver and real rollout before enabling coordination.

Verify a rollout: `curl -s http://<pi>:8888/api/version` (build id = git sha), also shown under
Settings → About and in the Help page header.

**Emergency path** (CI unavailable): on the Pi, in a checkout, `deploy/manual-deploy.sh` builds
the image locally, runs the selftest in a throw-away container and only then swaps the service
(prints the rollback command).

**Migration from the file-mount setup (≤ v4.9):** replace `~/e2proxy/docker-compose.e2proxy.yml`
with the one from this repo (image instead of mounted `e2proxy.py`), keep `./data`, then
`docker compose -f ~/e2proxy/docker-compose.e2proxy.yml up -d`. The old `e2proxy.py`,
`e2probe.py` and `reload_e2proxy.sh` are no longer used. Do this **before** the first `pi-deploy`
run: pi-deploy never touches the compose file, and its rollback re-tags the *previous* image, which
for the old setup is the bare `python:3.11-slim`.

**Registry access:** the Pis pull without credentials, so the GHCR package must be public (one-time
switch in the package settings; GitHub has no API for it). The build job checks this right after
pushing and fails with the settings link before any Pi is touched.

**One-time onboarding of a Pi** (backup, image test, compose switch, deploy runner, first rollout,
optional e2recorder migration): copy [`docs/prompts/onboard-pi-deploy.md`](docs/prompts/onboard-pi-deploy.md)
into a local Copilot with SSH access to the Pi. It asks before every change and keeps a rollback ready.

## License

MIT

## Credits

Built with [Claude](https://claude.ai) by Anthropic.
