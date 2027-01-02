"""WebUI: help page (feature overview, API reference, changelog)."""
from e2proxy.version import INTERNAL_VERSION, VERSION
from e2proxy.webui.base import html_page

def build_help_ui():
    css = """
.help-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:24px;}
@media(max-width:768px){.help-grid{grid-template-columns:1fr;}}
.help-card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;}
.help-card-title{font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:700;color:var(--accent2);text-transform:uppercase;letter-spacing:1px;margin:0 0 12px;}
.help-card p{font-size:13px;line-height:1.7;margin:0 0 8px;color:var(--text);}
.help-card p:last-child{margin-bottom:0;}
.help-api{font-family:'JetBrains Mono',monospace;font-size:10px;background:var(--surface2);border-radius:6px;padding:12px;line-height:2;grid-column:1/-1;}
"""
    body = f"""
<div class="header">
  <a class="logo" href="/">e2<span>proxy</span></a>
  <div class="header-right">
    <a class="btn" href="/" data-i18n="nav.mainpage">← Main page</a>
    <a class="btn" href="/settings" data-i18n="nav.settings">Settings</a>
  </div>
</div>
<div style="max-width:1100px;margin:0 auto">
  <div style="padding:24px 24px 0">
    <div>
      <h1 style="font-family:'JetBrains Mono',monospace;font-size:16px;color:var(--accent);margin:0" data-i18n="nav.help">Help</h1>
      <div style="font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--muted);margin-top:4px">
        Version <span style="color:var(--accent2)">{VERSION}</span>
        <span style="color:var(--muted)" title="Interne Build-Kennung — wechselt bei jedem Test-Rollout">&nbsp;·&nbsp;Build {INTERNAL_VERSION}</span>
      </div>
    </div>
  </div>

  <div class="help-grid">

    <div class="help-card">
      <div class="help-card-title">📡 <span data-i18n="help.live_tv">Live TV Streaming</span></div>
      <p data-i18n-html="1" data-i18n="help.live_tv_desc">Select a channel on the left → stream starts in the browser. Profile (Web-SD / Web-HD) top right. Fullscreen button maximizes. Each stream uses one receiver — the header status shows who is currently streaming. Kill button (✕) ends a session.</p>
    </div>

    <div class="help-card">
      <div class="help-card-title">📺 EPG Browser</div>
      <p data-i18n-html="1" data-i18n="help.epg_desc">28-hour program guide as a timeline grid. Channel labels stay visible when scrolling horizontally (sticky). Click on a show → details + TMDB link. Automatically updated daily at 3:00 AM. Manual: <b>Settings → EPG → Update now</b>. Startup run without TMDB (fast) — nightly run with TMDB posters.</p>
    </div>

    <div class="help-card">
      <div class="help-card-title">⭐ <span data-i18n="nav.favorites">Favorites</span></div>
      <p data-i18n-html="1" data-i18n="help.fav_desc">Channel list for Plex DVR, EPG and M3U. Reorder via drag & drop. Per channel: group + EPG category (series/movie/news/sports…) for Kodi color coding in the EPG grid. Changes saved immediately.</p>
    </div>

    <div class="help-card">
      <div class="help-card-title">🔴 <span data-i18n="help.recordings">Recordings</span></div>
      <p data-i18n-html="1" data-i18n="help.rec_desc">Via API (e2recorder) or <b>Settings → Recordings → Quick Record</b>. Select channel → current show displayed → set duration → start. Structured storage: <code>Show/Season_XX/Name_SXXEXX_Date.ts</code>. Each recording gets a <code>.nfo</code> with channel logo + TMDB poster for Plex. Watchdog auto-terminates after max duration. After: automatic Plex library refresh.</p>
    </div>

    <div class="help-card">
      <div class="help-card-title">🎬 TMDB Artwork</div>
      <p data-i18n-html="1" data-i18n="help.tmdb_desc">During nightly EPG run: automatic poster search for shows ≥20 min. Similarity check (45%) prevents false matches. Fallback: channel logo. Cache: 30 days (found) / 7 days (not found). Cleared on service restart. API key: <b>Settings → Configuration → API Keys</b>.</p>
    </div>

    <div class="help-card">
      <div class="help-card-title">⚙ <span data-i18n="nav.settings">Settings</span></div>
      <p data-i18n-html="1" data-i18n="help.settings_desc"><b>Configuration:</b> Receivers (roles Stream / Record), transcode profiles, device profiles, TMDB API key, e2recorder URL.<br>
      <b>Maintenance:</b> Live logs, level control (DEBUG/INFO/WARNING/ERROR) without restart, 500-entry RAM buffer.<br>
      <b>EPG:</b> Manual run, schedule, run history as bar chart, outlier detection.<br>
      <b>Recordings:</b> Path, profile, watchdog, Plex token (via plex.tv login), Plex section multi-select.</p>
    </div>

    <div class="help-card">
      <div class="help-card-title">🔌 Plex DVR Integration</div>
      <p data-i18n-html="1" data-i18n="help.plex_desc">e2proxy emulates an HDHomeRun device — Plex discovers it automatically via SSDP. In Plex: <b>Live TV & DVR → Add device</b>. EPG via <code>/epg.xml</code> (XMLTV with TMDB posters and DVB genre IDs). No Threadfin needed.</p>
    </div>

    <div class="help-card">
      <div class="help-card-title">🐳 Docker</div>
      <p data-i18n-html="1" data-i18n="help.docker_desc">Runs as a container with <code>network_mode: host</code> (required for SSDP). Data path via <code>E2PROXY_DATA_DIR=/data</code>. Script swappable live without image rebuild.<br>
      Update script: <code>scp e2proxy.py pi@server:~/e2proxy/ &amp;&amp; docker compose restart</code></p>
    </div>

    <div class="help-card help-api">
      <div class="help-card-title">🔗 <span data-i18n="help.api_overview">API Overview</span></div>
      <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:0 24px">
        <div>
          <b style="color:var(--accent2)" data-i18n="help.api_channels">Channels &amp; EPG</b><br>
          GET /api/channels<br>GET /api/favorites<br>GET /api/epg/data<br>GET /api/epg/status<br>GET /api/epg/run<br>GET /api/epg/history<br>GET /api/plex/dvr-refresh<br>GET /api/health
        </div>
        <div>
          <b style="color:var(--accent2)">Aufnahmen</b><br>
          GET  /api/tuners<br>POST /api/record/start<br>POST /api/record/stop<br>GET  /api/record/status<br>GET  /api/recordings<br>DEL  /api/recordings/delete<br>GET  /recording/stream?file=…
        </div>
        <div>
          <b style="color:var(--accent2)">System &amp; Plex</b><br>
          GET  /api/status<br>GET  /api/config<br>POST /api/config<br>GET  /api/switch/stats<br>POST /api/switch/settings<br>GET  /api/logs?level=INFO<br>POST /api/log/level<br>GET  /api/plex/token<br>GET  /api/backups<br>POST /api/backups<br>GET  /api/plex/sections<br>GET  /epg.xml<br>GET  /playlist.m3u
        </div>
      </div>
    </div>

    <div class="help-card" style="grid-column:1/-1">
      <div class="help-card-title">📋 Changelog</div>
      <div style="display:flex;flex-direction:column;gap:12px">

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v12.2</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2027-01-02</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Seriendetails: Server-Ausweichen und klare Kontofehler.</b> Das Aufklappen einer Serie (und das Speichern der Auswahl) fragt jetzt alle gespeicherten Server eines Anbieters ab, statt nur den aktiven (zusammen höchstens 25 s); der für die Wiedergabe gemerkte Server bleibt unverändert. Lehnt der Anbieter den Zugang nachweislich ab (z. B. Abo abgelaufen), wechselt e2proxy wie bei der Wiedergabe früh auf eine funktionierende geplante Verlängerung; sonst nennt die Meldung den Grund statt nur „Series details could not be loaded“. Im Log steht zusätzlich der HTTP-Status (ohne URLs oder Zugangsdaten). Grund: Ein abgelaufenes Abo war nicht erkennbar.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v12.1</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2027-01-02</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Filme und Serien direkt vom Anbieter.</b> Neue Auslieferung im Xtream-Gateway: „Filme und Serien direkt, Live-TV über e2proxy“. Jellyfin bekommt beim Start Adresse und Zugangsdaten des passenden Anbieters und spielt von dort; e2proxy weicht nicht mehr auf den nächsten freien Anbieter oder die Backup-Verbindung aus. Persönliche Benutzer nutzen ihren zugeordneten Anbieter, wenn eine Backup-Verbindung den Titel mit ihm verknüpft. Live-TV bleibt geteilt über e2proxy; Anbieter mit eigenem Verkehrsweg laufen weiter über den dortigen Knoten. Für direkte Titel gibt es kein Verbindungslimit, keine Streamanzeige und keine Nutzungsstatistik. Standard unverändert. Wichtig: Alle synchronisierten IPTV-Knoten brauchen 12.1; vor einem Rückschritt auf eine ältere Version eine andere Auslieferung wählen. Grund: Gehört jeder Anbieter fest zu einem Benutzer, ist kein Vermittler nötig. Behoben: Mit Quellen-Regeln blockierte ein laufender Live-Zuschauer am Gateway alle Film- und Serienstarts.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v12.0</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2027-01-01</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Wurlitzer-Benutzer mit eigenen Listen.</b> Unter Einstellungen → Wurlitzer lassen sich Benutzer anlegen; dann meldet man sich nur mit dem Namen an (7-Tage-Cookie, verlängert bei jedem Besuch, Abmelden möglich). Jeder Benutzer hat eigene Film- und Serienlisten, optional einen eigenen IPTV-Anbieter und eigene Jellyfin-Bibliotheken (eigener Plugin-Zugang und Ordner), die sich auf Knopfdruck anlegen lassen, inklusive Jellyfin-Benutzer mit einmalig angezeigtem Passwort und Vorschau/Anwenden der Bibliotheksrechte. Ohne Benutzer bleibt alles wie bisher; die gemeinsame Auswahl bleibt unverändert. <b>Zwei Knoten:</b> Mit „Konfigurations-Sync“ werden Benutzer, Zuordnungen, Listen und Ausnahmen auf beide Knoten übertragen (Deaktivieren und Löschen setzen sich durch, Filme sowie einzelne Staffeln/Folgen werden Eintrag für Eintrag zusammengeführt, beim selben Eintrag gewinnt die spätere Änderung); Jellyfin-Bibliotheken nur am Gateway-Knoten anlegen. Änderungen während eines laufenden Jellyfin-Syncs starten danach einen weiteren Sync. <b>Live-TV:</b> Ab dem ersten persönlichen Listen-Konto gruppiert das Jellyfin-Plugin Sender nicht mehr nach Favoriten-Bouquets (Sender und Nummern bleiben); vorher wird gefragt, und bei tag-beschränkten Jellyfin-Benutzern wird abgelehnt. Wichtig: Nur der Name ist keine Anmeldung mit Sicherheit. Neu außerdem: Einstellungen → Wurlitzer → „Zugriff von außen erlauben“ (Standard aus) bedient auch Internet, Reverse-Proxy und Tunnel — nur mit Benutzer-Anmeldung, mit Sperre nach 20 Fehlversuchen in 5 Minuten und Secure-Cookie hinter HTTPS. Von außen schützt allein der Benutzername; nur den Wurlitzer-Port veröffentlichen, nie 8888. Jellyfin-Administratoren sehen immer alles. Außerdem hat der Wurlitzer-Reiter jetzt ein Icon. Grund: Jeder Benutzer soll eigene Listen pflegen können.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v11.5</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-31</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Wurlitzer-Serienverwaltung.</b> Touch-freundliche Pfeile klappen Serien und Staffeln auf; Folgen erscheinen als Liste mit Vorschau/Hinzufügen bzw. Entfernen statt als Dropdown. Folgen, Staffeln und ganze Serien lassen sich mit ausdrücklicher Bestätigung für alle Benutzer entfernen; einzelne Ausnahmen erhalten andere und zukünftige Auswahlen. Veraltete Ansichten werden abgewiesen, Entfernen benötigt keinen Anbieterzugriff. Ausschlüsse bleiben in SQLite-Backups und einer eigenen Sync-Domäne erhalten. Anbieterwechsel mit aktiven Ausnahmen werden abgewiesen, Undo bewahrt nachträgliche Ausnahmen. Wichtig: Alle ausliefernden Knoten benötigen 11.5 oder neuer; ältere Versionen und Rollbacks wenden Ausschlüsse nicht an. Grund: Teilentfernung darf keine unbeteiligten Abonnements verlieren oder entfernte Folgen beim Refresh zurückholen.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v11.4</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-31</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Wurlitzer-Serienauswahl.</b> Ganze Serien, Staffeln und einzelne Folgen lassen sich ergänzend auswählen; Serien und Staffeln enthalten auch zukünftige Folgen. Die Felder für Präfixe und Ausschlüsse sind kompakter. Grund: Die gewünschte Auswahl soll direkt auf der Suchseite möglich und die Einstellung übersichtlicher sein.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v11.3</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-31</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Wurlitzer.</b> Eine eigene Seite auf Port 8890 durchsucht Filme und Serien, bietet eine Vorschau und übernimmt ausgewählte Titel für Jellyfin. Filme und Serien lassen sich nach Bestätigung aus der gemeinsamen Auswahl entfernen; dies betrifft alle Benutzer, Plex und Jellyfin. Präfixe, Ausschlüsse und Anbieter sind in den Einstellungen anpassbar; nicht angesehene Vorschauen erfordern eine Bestätigung. Der Zugriff ist ohne Anmeldung und ausschließlich für ein vertrauenswürdiges lokales Netz gedacht, nicht für das Internet. Grund: IPTV-Titel einfach finden, prüfen und verwalten.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v11.2</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-30</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Umziehen und Reserve-Verbindung getrennt.</b> Am Provider gibt es jetzt „Zu einem neuen Provider umziehen“ und „Reserve-Verbindung einrichten“, beides für Sender, Filme und Serien. Die Reserve springt ein, wenn beim Hauptprovider alle Verbindungen belegt sind oder er ablehnt; der nächste Start versucht wieder den Hauptprovider. Mitten im Film wechselt e2proxy nur bei gleich großer Datei. Filme und Serien mit Reserve laufen immer über diesen Knoten. Das Verbindungslimit gilt je Provider. <b>Vergleichen:</b> spielt beide Treffer nebeneinander ab, bevor sie übernommen werden. Alle verbundenen Knoten sollten v11.2 haben, bevor Reserven eingerichtet werden. Grund: „Alten als Reserve behalten“ galt nur für Sender; Filme und Serien zogen immer ganz um, und ein falscher Treffer war vorher nicht zu erkennen.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v11.1</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-30</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>„Duplikate suchen“ rückgängig machen.</b> Der Dialog nennt die letzte Übertragung und macht sie auf Knopfdruck rückgängig (bis zu fünf, eine nach der anderen); seither geänderte Einträge bleiben, wie sie sind, und werden genannt. Übertragungen vor v11.1 und „Verlängerung desselben Anbieters“ sind nicht enthalten, dort hilft die automatische Sicherung. <b>Jellyfin:</b> Übertragene Filme und Serien behalten ihre Adresse; das Xtream-Gateway gibt jetzt die Auswahl aller Provider aus, der eingestellte ist nur noch der bevorzugte. <b>Suche von Hand:</b> Treffer erscheinen als sichtbare Liste. Grund: Nach einer Übertragung fand Jellyfin keinen Film und keine Serie mehr, die Suche von Hand zeigte ihre Treffer nicht, und ein Zurück fehlte.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v11.0</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-29</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>IPTV-Provider verlängern ohne Verlust der Auswahl.</b> Ein Provider kann mehrere Zugänge mit Startdatum haben; am Datum (oder früher, wenn der Anbieter den alten Zugang eindeutig ablehnt) wechseln nur Server und Zugangsdaten. Ein bereits angelegter zweiter Eintrag lässt sich als Verlängerung übernehmen. <b>Duplikate suchen:</b> überträgt ausgewählte Sender, Filme und Serien nach gleichem Namen auf einen anderen Provider, auch von Hand. <b>Zentraler Katalog:</b> Bei mehreren verbundenen Knoten führt genau ein Knoten den IPTV-Katalog, die anderen suchen live darin (Einstellungen → Knoten; automatisch, wenn es genau einen reinen IPTV-Knoten gibt); die Film- und Serienauswahl wird mit synchronisiert. Alle Knoten sollten v11.0 haben, bevor ein Zugang wechselt oder bearbeitet wird. Grund: Mit jedem neuen Provider-Eintrag gingen bisher Filme, Serien und Sender verloren.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v10.6</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-29</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Boxen individuell anordnen.</b> Startseite, Medien Management, Einstellungen und Hilfe bieten „Seite anpassen“ und eine Rücksetzung. Die Reihenfolge bleibt lokal im Browser. Der EPG bleibt als zusammenhängende Übersicht erhalten; der Player wird beim Verschieben nicht neu verbunden. Kopfzeilen und Bedienelemente sind auf allen Seiten gleich hoch; auf Touch-Geräten bleiben sie groß genug zum Tippen. Grund: zusammengehörende Bereiche leichter finden und die Darstellung vereinheitlichen.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v10.5</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-29</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Partner und Standorte in einer Liste.</b> Unter Einstellungen → Knoten steht der e2proxy eines Standorts (ID und Adresse) jetzt direkt bei dessen Netzen; die getrennte Partnerliste entfällt. Gespeicherte Einstellungen gelten unverändert weiter. Grund: spart Platz, und alles zu einem Standort steht zusammen.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v10.4</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-29</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>IPTV-Traffic über einen anderen Standort.</b> Unter Einstellungen → Knoten lässt sich je IPTV-Anbieter ein anderer e2proxy-Standort als Ausgang wählen; Live-TV, Filme und Serien laufen dann über dessen Internetanschluss. Fällt dieser aus, wird nie heimlich direkt verbunden. Standard bleibt „Direkt“; beide Standorte brauchen mindestens v10.4. Grund: Manche Anbieter weisen Rechenzentren ab (HTTP 511 auf der Azure-VM).</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v10.3</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-26</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Quellenauswahl im Medien Management.</b> Favoritenquellen stehen zuerst, IPTV-Bouquets folgen auf die Providerauswahl; die Suche findet SAT und alle IPTV-Provider listenübergreifend. Quellen, Knoten und Receiver sind beschriftet. Grund: Quellen lassen sich bei mehreren Anbietern schneller und eindeutiger finden.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v10.2</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-26</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>IPTV-Anbieterkatalog.</b> Die Aktualisierung ist auch direkt am Anbieter verfügbar. Wenn Sender, Filme und Serien geladen wurden, aber das EPG fehlschlägt, zeigt die Oberfläche den Teilerfolg und den EPG-Grund; das alte EPG bleibt erhalten. Grund: Ein leeres Anbieter-EPG soll nicht wie ein vollständig fehlgeschlagener Katalogimport aussehen.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v10.1</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-25</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Optional abgestimmter Rollout.</b> Nach Einrichtung prüft zuerst Azure dasselbe unveränderliche Image, danach folgen die Pi-Rollouts mit den bestehenden Schutzregeln. Der Selftest vergleicht die laufende API-Version mit dem Image-Build. Fehler und unvollständige Rollouts werden gemeldet; ein plattformübergreifender atomarer Rollback ist nicht möglich. Grund: beide Standorte sollen denselben überprüften Stand erhalten.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Manuelle Image-Promotion.</b> Automatische Rollouts lassen sich pausieren; ein vorhandenes Image kann nach Prüfung beider Plattformen und des vollständigen Build-SHA ausdrücklich ausgerollt werden. Ohne Token muss der Azure-Erfolg zuvor manuell geprüft werden. Grund: beide Standorte können denselben Build erhalten, auch wenn die automatische Koordination noch nicht eingerichtet ist.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v10.0</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-25</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Medien Management vereinheitlicht Fernsehsender.</b> Ein Sender bündelt SAT- und IPTV-Quellen; Bouquets und separate Jellyfin/Plex/Enigma-Freigaben bleiben erhalten. Eine kompakte Senderliste mit Detailansicht, bewusster Zusammenführung und Quellenregeln ersetzt die lange Favoritenverwaltung. Profilverbote gelten vor Standortprioritäten: „nur IPTV“ fällt niemals auf SAT zurück. Senderlogos und ausdrücklich gewähltes SAT-/XMLTV-EPG bleiben unabhängig von der Videoquelle; Routingstrategien werden bei aktiviertem Sync geteilt. Direktzustellung bleibt möglich, kontrolliertes Start-Failover benötigt Proxy. Grund: dieselben Programme mehrerer Anbieter und Standorte sollen einmal gepflegt und nachvollziehbar zugestellt werden. Bestehende Referenzen bleiben kompatibel; VOD und vorreservierte Aufnahmen bleiben unverändert.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Quellenregeln schützen auch bei gemischten Peer-Versionen.</b> Regelgesteuerte Relays benötigen ausdrücklich bestätigte Unterstützung und einen eigenen Exact-Source-Endpunkt. Alte oder zurückgerollte Peers können deshalb nicht unbemerkt ihren früheren SAT/IPTV-Fallback anwenden. Grund: ein SAT-only-Profil darf niemals einen bevorzugten IPTV-Eintrag des alten Peers erhalten; nicht regelgesteuerte Relays bleiben kompatibel.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.12</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-23</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Jellyfin-Live-TV bricht nicht mehr nach wenigen Sekunden ab.</b> Ist der Puffer eines Zuschauers voll, liest e2proxy den Sender langsamer weiter, statt Daten zu verwerfen: bei einem einzelnen Zuschauer bis zu 30 s am Stück, bei mehreren Zuschauern desselben Senders höchstens 3 s pro Minute, damit ein hängendes Gerät die anderen nicht aufhält. Erst danach wird der Rückstand übersprungen. Grund: IPTV-Anbieter schicken beim Start viele MiB auf einmal; seit v9.8 wurden davon 8–16 MiB verworfen, und der Browser meldete an dieser Lücke „Im HLS-Stream ist ein schwerwiegender Fehler aufgetreten“.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.11</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-22</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Nutzungs-Auswertung für IPTV.</b> Einstellungen → Auswertung zeigt jetzt auch IPTV: Sehdauer, Verteilung auf Live-TV/Serien/Filme sowie die meistgeschauten IPTV-Sender, Serien (mit zuletzt gesehener Folge) und Filme. Bisherige Werte bleiben als SAT erhalten. Eigene Aufnahmen, Größenprüfungen und Zugriffe unter einer Minute (Filme/Serien, z.B. Bibliotheks-Scans) zählen nicht. Leitet das Xtream-Gateway direkt zum Anbieter um, ist diese Nutzung nicht messbar – die Seite weist darauf hin. Grund: bisher wurde nur der SAT-Konsum erfasst.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.10</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-21</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Direkt-Stream in der WebUI.</b> Der Browser-Player spielt H.264-Sender jetzt zuerst direkt: das Video wird ohne Neucodierung in fragmentiertes MP4 umverpackt, nur der Ton wird zu AAC (eingebautes Profil <code>web-direct</code>). Start in ~1–3 s statt ~13 s, kaum CPU, kein Transcoder-Slot. Kann der Browser das nicht oder startet der Direkt-Stream nicht, fällt der Player automatisch auf das gewählte Transcodier-Profil zurück („Direkt nicht abspielbar – transcodiere…“). Abgespielt wird über Media Source Extensions mit Puffer: Start ab 4 s Vorrat, bei Leerlauf kurz pausieren und 4 s nachladen, bei mehr als 45 s Rückstand mit 1,05-facher Geschwindigkeit zum Live-Punkt aufholen. Grund: auf dem Pi brauchte die VP8-Transcodierung ~13 s bis zum ersten Bild, auf der VM erreichte sie nur ~1,4 statt der nötigen 2,9 Mbit/s – der Stream ruckelte und brach ab; ein einfaches MP4 im Video-Element blieb in Chrome alle paar Sekunden stehen, obwohl genug Daten (≈ 8 statt 5,4 Mbit/s) ankamen.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Watchdog wartet den Start ab.</b> Die 10-s-Hängererkennung gilt erst ab laufender Wiedergabe; für den Start bekommt der Direkt-Stream 15 s, eine Transcodierung 45 s. Grund: in 9.9 wurde die ~13 s lange Transcodierung in Wien nach 10 s jedes Mal abgebrochen und neu gestartet – der Stream startete nie.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.9</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-21</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>IPTV-Streams sehen und beenden.</b> Die Startseite zeigt – wie bei den SAT-Receivern – eine IPTV-Leiste mit den Anbieter-Verbindungen, die dieser Knoten selbst hält (Sender, Zuschauer, Laufzeit) – nur lokale Ressourcen; ein Knoten, der IPTV nur vom IPTV-Knoten weiterreicht, zeigt keine Leiste (dort erscheint er als Zuschauer). Ein Klick öffnet Details (Anbieter, Zuschauer mit Knoten/Gerät/App, Datenmenge, Transcodierung) mit „Stream beenden“; das gibt auch den Anbieter-Slot frei. API: <code>GET /api/iptv/streams</code>, <code>POST /api/iptv/streams/stop</code> (nur privates Netz oder Partner-Token). Grund: ein hängender Stream blockierte das Konto (Limit 1) und ließ sich nur durch einen Container-Neustart lösen.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Geister-Verbindung behoben.</b> Verlässt der letzte Client einen geteilten Stream, wird die Upstream-Verbindung jetzt per Socket-Shutdown wirklich getrennt und das Lesen beendet. Grund: Wien las nach dem Abbruch der WebUI weiter mit ~1 MB/s vom IPTV-Knoten (330 MB ohne Zuschauer) und hielt den einzigen Konto-Slot der VM – dadurch funktionierten weder weitere Sender in Wien noch die WebUI der VM. Betroffen waren alle Clients (auch Dream Player, Plex, Jellyfin).</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Langsame Clients springen statt abzubrechen.</b> Fällt ein Client eines geteilten Streams über 8 MiB zurück (WireGuard, Transcoder auf dem Pi), wird sein Rückstand jederzeit verworfen und am nächsten TS-Paket live fortgesetzt; getrennt wird er erst nach mehr als 8 Sprüngen in 60 s (bisher: Trennung nach den ersten 20 s). Grund: der WebUI-Stream in Wien brach nach ~15–25 s ab.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>WebUI-Player verbindet neu.</b> Macht die Wiedergabe 10 s keinen Fortschritt oder bricht ab, verbindet der Player bis zu 3-mal selbst neu (Zähler wird nach 60 s stabiler Wiedergabe zurückgesetzt); die neue Anfrage ersetzt dabei sofort die eigene vorherige Transcodierung desselben Browsers, statt bis zu 45 s „Transcoder belegt“ zu melden (fremde Transcodierungen bleiben unberührt). Grund: zuverlässigeres Fernsehen im Browser; im Test um 18:01 scheiterte der Neuversuch genau daran.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Sicherer User-Agent zum Anbieter.</b> Bibliotheks-Kennungen wie <code>Python-urllib</code>, <code>python-requests</code> oder <code>Go-http-client</code> (oder keine) werden beim Abruf vom Anbieter durch <code>e2proxy</code> ersetzt; Player-Kennungen (Lavf, VLC, Jellyfin …) bleiben. Grund: CandyCloud antwortet <code>Python-urllib</code> mit 403. Log-Kategorie geteilter IPTV-Streams ist jetzt „iptv“ statt „sat“.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.8</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-21</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Zentrale IPTV-Steuerung.</b> Gibt es einen Partner mit Rolle IPTV, holen die anderen Knoten IPTV-Live (WebUI, Playlist, Plex, OpenWebif) dort ab (Token, ein geteilter Stream je Sender, immer Passthrough). Lehnt der IPTV-Knoten ab, folgt die nächste Quelle (z. B. SAT), nie der eigene Anbieter; ist er nicht erreichbar, entscheidet die Einstellung „Wenn der IPTV-Knoten nicht erreichbar ist“ (lokaler Anbieter oder kein IPTV). Ohne IPTV-Partner bleibt alles wie bisher. Grund: nur die VM spricht mit dem Anbieter, damit gleichzeitige Streams zentral gesteuert werden.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Verbindungslimit je Konto.</b> Optionales Feld „Verbindungsgrenze des Kontos“ beim IPTV-Anbieter: alle Anbieterverbindungen des Knotens (Live, Transcode, VOD, Größenprüfung, Gateway) zählen; derselbe Sender wird geteilt, ein anderer bekommt nach ≤ 3 s 503 mit Begründung oder die nächste Quelle. Grund: das Konto erlaubt nur eine Verbindung.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Gateway-Auslieferung und Messwerte.</b> Das Xtream-Gateway kann IPTV/VOD statt per Weiterleitung über den Knoten liefern („Über e2proxy durchleiten“), damit auch Jellyfin unter das Limit fällt. <code>/api/iptv/connections</code> (auch <code>?format=prometheus</code>) zeigt aktive Verbindungen je Konto, Verbraucher, Sender, Dauer, abgelehnte Anfragen und die Kontowerte des Anbieters. Grund: Statistik und Abschätzung, wie viele Konten nötig sind.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Start-Burst über WireGuard.</b> Ein geteilter Stream trennt einen langsamen Client in den ersten 20 s nicht mehr, wenn er über 8 MiB zurückfällt: der Rückstand wird verworfen und der Stream am nächsten TS-Paket fortgesetzt (höchstens 8-mal); später gilt weiterhin die Trennung. Grund: der Anbieter schickt beim Start seinen Zeitversatzpuffer (gemessen ~26 MiB in 2,5 s); über WireGuard wurde jeder Client von der VM nach ~1 s getrennt.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.7</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-21</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>IPTV-Serverwechsel je Knoten.</b> Live-Streams über e2proxy (WebUI, Playlist, Plex, OpenWebif) probieren bei Ablehnung (403/511/5xx) oder Verbindungsfehler nacheinander den zuletzt funktionierenden Server, den aktiven Server, die gespeicherten URLs und die alternative Direkt-URL; bei 429 (Konto gedrosselt) wird sofort abgebrochen. Der funktionierende Server wird nur lokal in <code>iptv_servers.json</code> gemerkt und nie synchronisiert. Grund: CandyCloud liefert auf der Azure-VM nur über einen anderen Server als in Wien; die gemeinsamen Anbieterdaten bleiben unverändert.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Adresse aus der Anfrage.</b> WebUI, Playlist, Logo-URLs und Xtream-<code>server_info</code> verwenden die private IP, unter der der Knoten angesprochen wurde (nur IP-Literal mit Proxy-Port, ohne Reverse-Proxy-Header); sonst wie bisher den eingestellten Proxy-Host. Grund: die VM ist aus Wien, Porto Cristo und per WireGuard unter verschiedenen Adressen erreichbar.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.6</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-21</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>SAT-Weiterleitung und SAT-EPG von Partnern.</b> Ein reiner IPTV-Knoten (oder ein SAT-Knoten ohne freien Receiver) holt einen SAT-Sender jetzt von einem SAT-fähigen Partner statt mit 503 abzulehnen: Partner am Standort des Clients zuerst, dann die übrigen in konfigurierter Reihenfolge; nur Partner mit Rolle SAT oder SAT + IPTV (60 s zwischengespeichert). Lehnt ein Partner ab (429/503) oder ist er nicht erreichbar, folgt der nächste. Der Stream wird unverändert durchgereicht (kein ffmpeg); weitergeleitete Anfragen (<code>X-E2proxy-Relay</code>) werden nie erneut weitergeleitet. Ohne eigene Receiver übernimmt der EPG-Lauf die SAT-Sendungsdaten eines Partners (<code>POST /api/node/epg</code>, Token), sodass SAT-Favoriten auch im Gateway-Guide erscheinen. Ohne Token und Partner ändert sich nichts. Außerdem wird das Docker-Image jetzt für arm64 und amd64 gebaut. Grund: Jellyfin auf der Azure-VM nutzt das Gateway der VM; 28 von 36 Favoriten sind reine SAT-Sender aus Wien und sollen dort trotzdem laufen und einen Guide haben.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.5</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-21</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Partner und Standorte als aufklappbare Liste.</b> Einstellungen → Knoten zeigt Partner und Standorte wie die IPTV-Anbieter: zugeklappt nur eine Übersicht (Partner: ID · Standort · URL, nach „Partner prüfen“ mit Status, Rolle, Version und Latenz; Standorte: Name · Anzahl Netze), aufgeklappt einzelne Felder und „Entfernen“; „+ Partner/Standort hinzufügen“ legt neue Einträge an. Es ist immer nur ein Eintrag je Liste offen. Die bisherigen Textfelder (eine Zeile je Eintrag) und die separate Prüftabelle entfallen. Grund: übersichtlichere Seite, auch auf dem Handy gut bedienbar.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.4</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-21</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>IPTV-Katalog aktualisieren.</b> Ein Knopf unter Filme &amp; Serien importiert Sender, Filme und Serien erneut; neue Titel können danach ausgewählt werden. Automatisch wird zwischen 03:00 und 06:00 Systemzeit bei belegtem oder unbekanntem Anbieterstatus erneut geprüft. Bei nicht erreichbaren oder weiteren IPTV-Partnern wird der Nachtlauf ausgesetzt, da eine gemeinsame Anbietersperre noch fehlt. Der Anbieterstatus ist nur eine Momentaufnahme. Grund: neue Titel finden, ohne laufende Streams bewusst zu stören.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Medien Management.</b> Der Einstieg und die gemeinsame Überschrift heißen nun Medien Management; alle Reiter verwenden dieselbe Ausrichtung und Typografie. Grund: SAT und IPTV werden gemeinsam verwaltet und die Navigation soll beim Wechsel nicht springen.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.3</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-20</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Konfigurations-Sync zwischen Knoten (optional) und rollenabhängige Oberfläche.</b> Einstellungen → Knoten → „Konfiguration mit Partnern synchronisieren“ gleicht Favoriten (inkl. Reihenfolge), Favoriten-Bouquets, Transcode-/Geräteprofile, eigene Logos und Logo-Aliase sowie – nur zu IPTV-Knoten – IPTV-Anbieter (Passwörter unverändert) und Xtream-Gateway-Einstellungen ab. Ohne Master: jeder Knoten darf jederzeit ändern, auch offline; alle 30 s holt jeder Knoten die Änderungen seiner Partner (Token, ETag/304). Ändern zwei Knoten denselben Eintrag gleichzeitig, gewinnt die neuere Änderung, der überschriebene Wert steht in der Konfliktliste (letzte 50, leerbar). Receiver, Recorder, Schlüssel und Knoten-Einstellungen bleiben lokal; einzelne Profile lassen sich als lokal markieren. Beim ersten Einschalten „Beitreten“ (Daten der Partner gewinnen, vorher automatisches Backup) oder „Vorgeben“ (eigene Daten gewinnen). Gelöschte Einträge werden 90 Tage gemerkt. Ohne Häkchen, Token und Partner ändert sich nichts. VOD-Auswahl wird noch nicht abgeglichen. Außerdem blendet die Oberfläche je nach Knoten-Rolle SAT- bzw. IPTV-Bereiche aus (<code>data-role</code> am <code>&lt;body&gt;</code>); auf reinen SAT-Knoten öffnet <code>/iptv</code> die Favoriten. Grund: Wien, Porto Cristo und die Azure-VM sollen dieselben Favoriten und Profile zeigen, ohne von einem zentralen Knoten abzuhängen, und jeder Knoten zeigt nur, was seine Rolle kann.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.2</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-20</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Knoten-Rolle: SAT, IPTV oder beides.</b> Einstellungen → Knoten legt Knoten-ID, Standort und Rolle dieser Instanz fest, dazu Partner-Instanzen (ID, Standort, URL), Standort-Netze und ein gemeinsames Partner-Token (nur schreibbar, alternativ per <code>E2PROXY_NODE_TOKEN</code>). „Nur SAT“ überspringt IPTV-Quellen und startet keine VOD-Jobs oder Anbieter-EPG; „Nur IPTV“ schaltet nie einen Receiver um. „Partner prüfen“ zeigt Erreichbarkeit, Rolle, Version und Latenz der anderen Instanzen; <code>/api/health</code> meldet die Rolle. Standard bleibt „SAT + IPTV“ – ohne Einstellung ändert sich nichts. Ein Rollenwechsel wirkt nach einem Neustart. Grund: Grundlage für die zentrale IPTV-Instanz auf der Azure-VM und SAT-Knoten in Wien und Porto Cristo.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.1</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-20</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>IPTV-Ablehnung führt zur nächsten Quelle statt zum Abbruch.</b> Lehnt ein Anbieter einen Stream ab (HTTP 403), drosselt ihn (429) oder hat keine freie Verbindung (503), probiert e2proxy jetzt die weiteren IPTV-Quellen des Favoriten und danach SAT – auch für Dream Player (OpenWebif) und wenn der Web-Transcoder belegt ist. Erst wenn keine Quelle übrig ist, erhält der Client die letzte Ablehnung (503 mit Retry-After). Grund: Ein ausgeschöpftes Verbindungslimit beim Anbieter beendete das Fernsehen, obwohl SAT frei war; Vorbereitung für die zentrale IPTV-Instanz auf der Azure-VM.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v9.0</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-15</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Eigene Favoriten-Bouquets mit getrennten Client-Freigaben.</b> IPTV → TV-Sender nennt die bisherigen Ordner jetzt Favoriten-Bouquets. Zugeordnete Sender stehen nur im eigenen, frei benennbaren Bouquet statt zusätzlich in Favoriten; die Hauptseite zeigt dieselben Listen. Jellyfin, Plex und Enigma lassen sich pro Bouquet und pro Sender getrennt schalten – nur über die Buttons, ohne zusätzliches Jellyfin-Dropdown. Bisherige „alle Sender“-Freigaben bleiben sichtbar; beim ersten Sender-Klick bleiben die anderen Sender ausgewählt. DreamPlayer erhält eigene benannte Bouquets samt Senderliste und EPG, Plex filtert seine DVR-Senderliste ohne Änderung der Senderkennungen. Bestehende Jellyfin-Freigaben bleiben erhalten, bisherige Sender/Bouquets starten für Plex/Enigma eingeschaltet, neue Bouquets für alle Clients ausgeschaltet. Beim Löschen kehren Sender ohne weiteres Bouquet zu Favoriten zurück. Filme/Serien bleiben unverändert. Grund: eigene Favoritenlisten und unabhängige Freigaben statt einer gemeinsamen Sammelliste. Major-Version wegen der geänderten Zuordnung.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.9</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-15</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Favoriten-Aktualisierung nachvollziehbar:</b> XML-/JSON-Sender- und Bouquetlisten dürfen nicht mehr per HTTP zwischengespeichert werden. „OpenWebif LIST“ protokolliert Geräte-IP, Port und Listenkennung, damit fehlende Abrufe eines zweiten Players sichtbar werden. Jede Antwort verwendet einen Favoriten-Snapshot; der XML-Vollabgleich enthält die Favoriten auch bei leerer Receiver-Bouquetliste im richtigen verschachtelten Format. Regressionstests und der isolierte Container-Selftest prüfen die Aktualisierung für zwei Clients. Hintergrund: Der zweite Player zeigte direkt auf den SAT-Receiver statt auf e2proxy. Nach der IP-Korrektur kam ein neuer Abruf der 35 Favoriten an. Dream Player verwaltet seine Senderdaten lokal: Dort Sender/Bouquets aktualisieren (nicht nur EPG) und automatische Senderaktualisierung aktivieren, soweit unterstützt. Ein Server kann eine App ohne neuen Listenabruf nicht aktualisieren.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.8</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-15</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Jellyfin: kein doppelter Sender und kein doppeltes EPG mehr.</b> Vor jedem „Refresh Guide“ leert e2proxy jetzt den Live-TV-Cache des Xtream-Library-Plugins, und der zweite Lauf wartet, bis Jellyfins eigene Kopie des EPGs (1 Stunde zwischengespeichert) abgelaufen ist – nach einer Senderänderung also bis zu ~1 Stunde. Grund: Plugin (30 min) und Jellyfin (60 min) lieferten beim Refresh noch das alte EPG; nach dem Einfügen von HGTV ordnete Jellyfin den neuen Sender Nr. 4 über die alte Nummer Kabel 1 zu (Logo und EPG von Kabel 1 doppelt). Doppelt gelistete Sendungen des Anbieter-EPGs (gleicher Titel, Start wenige Sekunden versetzt) werden verworfen. Ein neu hinzugefügter IPTV-Sender mit verknüpftem SAT-EPG bekommt dessen Programm im Gateway sofort, nicht erst nach dem nächsten EPG-Lauf.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.7</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-15</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>SAT-Logos und SAT-EPG für IPTV-Sender.</b> Neuer Reiter <b>IPTV → Logos &amp; EPG</b> (ersetzt die Logo-Verwaltung unter Einstellungen → Wartung): Ein Klick auf ein (leeres) Logo öffnet eine Auswahl aller vorhandenen Logos – die Zuordnung wird als Alias gespeichert, das Bild also nur einmal abgelegt. Ohne Zuordnung sucht e2proxy automatisch nach einem Logo mit ähnlichem Namen (z. B. „PRIME: DAS ERSTE ᴿᴬᵂ“ → „Das Erste HD“), auch über den Anzeigenamen. „EPG-Quelle…“ verknüpft einen IPTV-Sender mit dem EPG eines SAT-Senders. Das Xtream-Gateway liefert jetzt Senderlogos an Jellyfin (bisher leer). Das EPG des IPTV-Anbieters wird beim EPG-Lauf (höchstens alle 20 h) gestreamt geladen und auf die Favoriten gefiltert; Priorität für IPTV-Sender: Xtream → SAT → Online. Grund: IPTV spiegelt die SAT-Sender, Logos und EPG fehlten aber, und die Anbieter-XMLTV (~80 MB) überschritt das alte 64-MiB-Limit.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.6</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-15</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Jellyfin übernimmt die Senderreihenfolge von e2proxy.</b> Das Xtream-Gateway nummeriert die Live-Sender jetzt fortlaufend (1, 2, 3, …) in der Reihenfolge von e2proxy: Ordnerreihenfolge, darin die Favoritenreihenfolge. Grund: Jellyfin sortiert Sender und Guide nach der Sendernummer; bisher wurde die feste Favoriten-Nummer exportiert, sodass die Sortierung in e2proxy ignoriert wurde. Die Nummern sind jetzt auch eindeutig, wenn ein Sender in mehreren Ordnern liegt. Sender-IDs und EPG-Zuordnung in Jellyfin sowie die Nummern für Plex/M3U bleiben unverändert.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.5</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-15</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Jellyfin-Live-TV aktualisiert sich nach dem Speichern.</b> Ist der Jellyfin-Auto-Sync aktiv, startet e2proxy ca. 30 s nach einer Änderung an TV-Sendern, Ordnern oder den Xtream-Gateway-Einstellungen die Jellyfin-Aufgabe „Refresh Guide“ – aber nur, wenn sich die an Jellyfin exportierte Senderliste wirklich geändert hat. Ein zweiter Lauf folgt nach 16 Minuten, weil das Xtream-Library-Plugin die Senderliste bis zu 15 Minuten zwischenspeichert. Grund: Jellyfin zeigte nach dem Umstellen weiter die alten SAT- und IPTV-Sender, bis der tägliche Guide-Refresh lief.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.4</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-14</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Fix: SAT-Sender in Jellyfin/Xtream brachen nach ~1 s ab.</b> Die gemeinsame Rohdaten-Verteilung (ein Upstream pro Sender) puffert jetzt bis zu 8 MiB je Client (insgesamt 32 MiB) statt nur 32 Socket-Lesevorgänge (oft nur ~40 KB). Zusätzlich wurde ein Zählfehler behoben, durch den bei jedem Überlauf Pufferbytes dauerhaft „belegt“ blieben, bis irgendwann gar keine Daten mehr verteilt wurden. Grund: Schon eine kurze Netzwerkpause (Jellyfin über WireGuard) beendete den Stream mit <code>client_too_slow</code>; nur direkt zum Anbieter weitergeleitete IPTV-Sender (z. B. HGTV) liefen noch.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.3</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-14</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Plex-Senderlogos können über einen separaten lokalen Bildserver und einen konfigurierbaren Cloudflare-Tunnel veröffentlicht werden, damit auch hochgeladene Logos für Plex erreichbar sind. Die IPTV-Platzanzeige und ihre regelmäßigen Anbieterabfragen entfallen auf der Hauptseite.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.2</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-14</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Gesperrter Receiver = Aufnahme-Reserve:</b> Ein unter <b>Einstellungen → Receivers</b> als „Gesperrt“ markierter Receiver wird für Live-Streams (Web, Plex/HDHomeRun, OpenWebif, Jellyfin, Xtream) nicht mehr verwendet – auch nicht durch Anhängen an eine laufende Aufnahme –, steht aber Aufnahmen (inkl. Serien-Recorder) als letzte Reserve zur Verfügung, wenn alle ungesperrten Tuner belegt sind. Ganz ausschließen lässt sich ein Receiver weiterhin über „Aktiviert“. <code>/api/health</code> meldet dafür zusätzlich <code>tuners_free_record</code>; der Recorder wertet es aus. Eine Aufnahme auf dem gesperrten Receiver wird in der Statusanzeige wie jede andere Aufnahme angezeigt. Grund: Der Schlafzimmer-Receiver soll als Backup aufnehmen, wenn der Haupt-Receiver streamt, ohne selbst für Live-TV belegt zu werden.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.1</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-13</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Jellyfin räumt automatisch auf: Nach jedem vom Auto-Sync oder „Jetzt synchronisieren“ gestarteten Lauf wartet e2proxy, bis die Aufgabe „Sync Xtream Library“ als erfolgreich gemeldet ist, und löscht danach (mehrmals innerhalb von ca. 2 Minuten, damit der Bibliotheksscan fertig ist) alte Einträge: Film-/Serienordner, deren Gateway-Streams alle auch in einem neueren Ordner daneben liegen (umbenannte Titel), sowie Ordner und einzelne Folgen, die das Gateway gar nicht mehr anbietet (abgewählte Titel). Berücksichtigt werden nur Einträge mit Stream-Adressen dieses Gateway-Kontos; ist die Auswahl leer, wird nichts als verwaist gelöscht, und mehr als 20 Ordner bzw. 200 Folgen auf einmal gelten als Fehler (dann wird nichts gelöscht). Das Ergebnis steht als letzter Sync-Status beim Jellyfin-Auto-Sync. Grund: Das Plugin behält beim Umbenennen den alten Ordner, und seine eigene Verwaisungsbereinigung bricht bei kleinen Bibliotheken ab, sobald mehr als 20 % wegfallen würden – Titel erschienen doppelt oder blieben nach dem Abwählen sichtbar (z. B. MobLand).</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v8.0</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-13</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Neue Ordner- und Senderverwaltung unter IPTV → TV-Sender: Oben „Ordner“ – anlegen, umbenennen, sortieren, löschen und pro Ordner wählen, ob er als Sendergruppe nach Jellyfin (Xtream-Gateway: Sender, EPG, Wiedergabe) geht. Der Ordner „Favoriten“ enthält alle Favoriten und exportiert wahlweise alle Sender oder nur die mit dem Jellyfin-Knopf ausgewählten; eigene Ordner exportieren alle ihnen zugeordneten Sender. In der Liste darunter wählt ein Dropdown rechts den Ordner je Sender, Sendernamen sind direkt editierbar (leer = Originalname, eigene Namen werden nicht mehr automatisch überschrieben), „● Ungespeicherte Änderungen“ erinnert an 💾. Bestehende Ordner bleiben exportiert, neue Ordner und neue Favoriten starten ausgeschaltet. Bei Filmen/Serien bestätigt „Name speichern“ direkt neben dem Feld; der Knopf „Neue Folgen jetzt laden“ (vorher „Ausgewählte Serien jetzt aktualisieren“) ist für Umbenennungen nicht nötig. Entfernt: die freien Favoriten-Gruppen-Felder und die Quellenwahl pro Ordner in der Oberfläche, die alten Jellyfin-Ordner-Playlists (/playlist.m3u?folder=… antwortet 410, /epg.xml ignoriert folder), der Jellyfin-Playlist-Modus „e2proxy (geteilte Proxy-Verbindung)“/„Direkte Provider-URL“ und jellyfin_token; gespeicherte Werte werden automatisch gelöscht. Grund: Jellyfin nutzt nur noch das Xtream-Gateway, es sollen nur gezielt freigegebene Sender erscheinen, und die bisherige Ordner-/Gruppenlogik war verwirrend. Major-Version, weil ein Endpunkt und eine Einstellung wegfallen; Jellyfin übernimmt Änderungen beim nächsten Sender-/EPG-Abgleich.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.10</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-13</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Neu: ausgewählte Filme und Serien haben unter IPTV → Ausgewählt ein Feld „Anzeigename“. Standard ist der Titel des Anbieters; ein eigener Name wird im Xtream-Gateway (Jellyfin), im Plex-Ordnerbaum und in der Liste verwendet, leeres Feld stellt den Anbietertitel wieder her. Der Name bleibt bei der stündlichen Serien-Aktualisierung erhalten und wird beim Entfernen der Auswahl gelöscht. Grund: Anbietertitel wie „DE - Mobland (4K)“ verhindern, dass Jellyfin den richtigen Titel und das Cover findet. Nach einer Änderung startet der Jellyfin-Auto-Sync nach ca. 30 s; das Jellyfin-Xtream-Library-Plugin legt den Titel unter dem neuen Namen an, Jellyfin lädt Metadaten und Cover neu und die Verwaisungsbereinigung entfernt den alten Eintrag (Gesehen-Status des alten Eintrags geht dabei verloren).</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.9</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-13</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV nur noch an einer Stelle: Anbieter, Katalog, Xtream-Gateway und Jellyfin-Auto-Sync sind aus den Einstellungen entfernt und nur noch unter IPTV → Anbieter &amp; Einstellungen erreichbar; der separate Favoriten-Button entfällt, /favorites und /settings/senders leiten auf IPTV → TV-Sender um. Das e2proxy-Logo führt auf jeder Seite zur Hauptseite. Neu: ▶ Vorschau für Filme (Katalog und Auswahl) und einzelne Folgen spielt den Titel direkt im Browser ab; schlägt sie fehl, zeigt e2proxy den Anbieter-Status (z. B. HTTP 406/503, leer) oder „Format im Browser nicht abspielbar“. Grund: Doppelte Einstiege verwirrten, und Titel sollen vor dem Freigeben geprüft werden können. Die Vorschau belegt einen Anbieter-Verbindungsplatz (Limit wie Plex) und speichert keine Prüfergebnisse; MKV/HEVC spielt nicht jeder Browser ab.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.8</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-13</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV-Zentrale: Filme/Serien, TV-Sender/Favoriten und Anbieter/Einstellungen haben gemeinsame Reiter unter /iptv. Grund: Die Verwaltung war bisher auf Hauptseite, Favoriten und Einstellungen verteilt. Aktivierte Filme und neu ausgewählte Folgen werden im Hintergrund mit einem echten Byte und positiver Dateigröße geprüft. Die Auswahl zeigt Lieferzahlen, Prüfzeit und konkrete Fehler (HTTP 406/429, 0 Bytes, Verbindung); belegte Plätze und die bestehende Wiederholungsbremse bleiben berücksichtigt. Ein Byte bestätigt Datenlieferung, nicht vollständige Wiedergabe oder Plex-Kompatibilität.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.7</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-12</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Jellyfin-Auto-Sync (Einstellungen → IPTV): Nach dem Hinzufügen oder Entfernen von Filmen, Serien oder VOD-Ordnern startet e2proxy nach ca. 30 Sekunden die Jellyfin-Aufgabe „Sync Xtream Library“ über die Jellyfin-API. Mehrere Änderungen werden zusammengefasst, und nur echte Änderungen der Gateway-Auswahl lösen einen Sync aus. Grund: Neue Serien erschienen bisher erst nach dem stündlichen Plugin-Sync in Jellyfin. Der API-Schlüssel wird nur gespeichert, nie angezeigt oder protokolliert; „Jetzt synchronisieren“ startet den Sync sofort.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.6</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-12</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV-VOD für Plex: Fehlgeschlagene Größenprüfungen werden nicht mehr starr alle 10 Minuten wiederholt, sondern mit wachsendem Abstand (so lange, wie die Datei schon fehlschlägt; mindestens 10 Minuten, höchstens einmal täglich). Grund: Der Anbieter zählt jede Prüfung einige Minuten als belegte Verbindung – bei einem Konto mit nur einer Verbindung scheiterten Live-Sender (z. B. in Jellyfin) dadurch regelmäßig mit HTTP 460.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.5</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-12</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Konfigurations-Sicherungen (Einstellungen → Backup): Vor dem Start jeder neuen Version wird die Konfiguration der vorherigen Version automatisch gesichert (die neuesten 10 bleiben), damit ein Rollout keine Einstellungen mehr unwiederbringlich überschreiben kann. Sicherungen lassen sich zusätzlich manuell anlegen, herunterladen und löschen; manuelle Sicherungen werden täglich auf mehr als 10 Stück bzw. ein Alter über 6 Monate geprüft. Optional verschlüsselt ein Backup-Passwort die Dateien im pfSense/OPNsense-Format (AES-256-CBC, PBKDF2), entschlüsselbar mit openssl.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.4</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-11</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Das Xtream-Gateway und direkte Jellyfin-Playlists können vorhandene IPTV-Anbieter gemeinsam mit Streams und Aufnahmen nutzen. Standardmäßig gilt der aktive Anbieter-Server; eine bestehende alternative Direkt-URL bleibt optional erhalten. Direkte Verbindungen teilen das Anbieter-Limit; bei HTTP sind Zugangsdaten außerhalb von WireGuard unverschlüsselt.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.3</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-11</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Der Container-Selbsttest verwendet ein isoliertes temporäres Datenverzeichnis. So können Favoriten- und Konfigurationsmigrationen beim Rollout keine produktiven Einstellungen überschreiben.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.2</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-11</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV-Anbieter stehen in aufklappbaren Zeilen. Mehrere Server-URLs je Anbieter lassen sich speichern und der aktive Server manuell wechseln; bestehende IDs und die separate Jellyfin-URL bleiben erhalten. Die Gateway-Einstellungen benötigen im vertrauenswürdigen Netzwerk kein separates Admin-Token mehr; Clients authentifizieren sich weiterhin mit dem Gateway-Passwort.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.1</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-11</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Jellyfin-Playlist und XMLTV können auf SAT oder einen dedizierten IPTV-Anbieter gefiltert werden. Das optionale Xtream-Gateway bietet ausgewählte TV-, Film- und Serienordner; IPTV/VOD werden direkt zum Anbieter weitergeleitet, SAT bleibt Rohstream über e2proxy. Für die Einstellungen ist ein Admin-Token nötig; direkte Anbieter-Slots sind nicht erzwingbar und Zugangsdaten stehen in Weiterleitungen. Die Hauptseite zeigt die vom Anbieter gemeldeten Verbindungen, aber keine identifizierten Nutzer.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v7.0</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-11</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Jellyfin kann die verwalteten SAT/IPTV-Sender aus frei sortierbaren Mehrfach-Ordnern als stabile M3U und gefiltertes XMLTV laden. Vorhandene Favoriten werden in „Favoriten“ migriert; Kanalnummern und EPG-IDs bleiben erhalten. IPTV-Anbieter wählen standardmäßig den verbindungsgeteilten e2proxy-Proxy; ein zusätzlicher, optionaler Direkt-Modus nutzt die konfigurierte Jellyfin-Provider-URL und beschränkt die Zugangsdaten-Playlist auf LAN/WireGuard. Das Jellyfin-Profil reicht den originalen Transport-Stream ohne ffmpeg, Audioumbau oder künstlichen Vorpuffer durch und teilt parallele Anfragen desselben Senders. Das spart Pi-CPU und Startlatenz, benötigt vom Pi nach Azure aber weiterhin etwa 5–8 Mbit/s Upload je HD-Sender.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.12</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-10</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV-VOD in Plex funktioniert jetzt wirklich: Plex spielt keine `.strm`-Dateien ab. Ausgewählte Filme und Folgen erscheinen stattdessen als echte `.mkv`/`.mp4`-Dateien in einem schreibgeschützten virtuellen Verzeichnis <code>/iptv/plexfs/</code>, das per rclone-HTTP-Mount in Plex eingebunden wird (Plex-Bibliotheken <code>/media/iptv_vod/plexfs/Movies</code> und <code>/media/iptv_vod/plexfs/TV</code>); jeder Lesezugriff wird ohne lokale Kopie mit Byte-Range an den Anbieter weitergereicht. Dateigrößen kommen aus einem lokalen Cache (HEAD ohne Anbieterverbindung, Größenprüfung im Hintergrund); Dateien ohne bekannte Größe bleiben bis zur Prüfung unsichtbar; ist der Anbieterzugang belegt, wird alle 10 Minuten mit nur einer Anfrage erneut geprüft. Gleichzeitige Anbieterverbindungen sind einstellbar (Standard 1); ist alles belegt, antwortet e2proxy nach max. 3 s mit 503, ein Spulen in derselben Datei ersetzt den alten Lesezugriff. Der `.strm`-Export und die Einstellung „von Plex erreichbare e2proxy-URL“ entfallen; alte `.strm`-Dateien werden beim Start entfernt.</div>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">CI-Test für Katalogdownloads wartet auf die Bereinigung, damit eine kurzzeitige 409-Antwort nach dem Empfang nicht als Fehler gilt. Der Container-Selbsttest prüft den aktuellen Hinweis zur noch nicht verifizierten Plex-Wiedergabe.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.11</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-10</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV-Auswahl direkt verwalten: Serien bearbeiten und Filme oder Serien nach Bestätigung entfernen. Der Editor bleibt bei Statusaktualisierungen geöffnet und verwendet den Anbieter der Serie unabhängig vom Katalogfilter. Beim Abwählen einer Staffel bleiben andere Staffeln ausgewählt. Entfernen funktioniert auch nach dem Löschen des Anbieters; exportierte Verweise werden bereinigt.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.10</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-10</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Neue IPTV-Seite: Filme sowie ganze Serien, Staffeln oder einzelne Folgen für Plex auswählen. Plex erhält `.strm`-Dateien im gemeinsam einzubindenden Exportordner; e2proxy leitet Stream- und Byte-Range-Anfragen an den Anbieter weiter. Serienauswahl wird täglich und manuell aktualisiert. Plex-Erkennung, Wiedergabe und Seeking wurden ausdrücklich nicht getestet; Offline-Downloads sind nicht implementiert.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.9</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-06</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Plex-Senderlogos wieder sichtbar: Plex ab 1.43.5 lädt XMLTV-Bilder nicht mehr von privaten Adressen (SSRF-Schutz, „not a permitted destination for a caller-supplied URL“). Das XMLTV verweist deshalb auf die öffentlichen Logo-URLs der Logo-Datenbank bzw. auf die öffentliche Quell-URL eigener Logos (PNG/JPEG/GIF/WebP); ältere lokale Logo-URLs im EPG-Cache werden beim Start umgeschrieben. Hochgeladene oder von LAN-Adressen/SVG gesetzte eigene Logos werden in den Einstellungen als „nicht in Plex“ markiert – für Plex per öffentlicher Bild-URL neu setzen. Danach in Plex den Guide aktualisieren.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.8</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-06</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV-Livestreams folgen begrenzten, geprüften Anbieter-Weiterleitungen und verwenden im Webplayer das gewählte Transcoding-Profil. Eine IPTV-Transcodierung ist gleichzeitig möglich; andere Clients bleiben bei Passthrough.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.7</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-05</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV-Sender lassen sich direkt im Hauptfenster zu Favoriten hinzufügen. Die Favoritenverwaltung zeigt Bouquets einspaltig und lädt deren Sender erst beim Aufklappen, damit große Kataloge übersichtlich und schnell bleiben.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.6</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-05</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Bouquets laden ihre Sender erst beim Öffnen und portionsweise, damit große IPTV-Kataloge die Oberfläche nicht überladen. Favoritenordner lassen sich umbenennen und auflösen; EPG-Genre wird nicht mehr in der Senderverwaltung angezeigt.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.5</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-05</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Der Log-Selbsttest liest nur einen begrenzten aktuellen Ausschnitt, damit große Archive den Rollout nicht ausbremsen. Neue Logrotationen beachten die Aufbewahrungsdauer; alte Archive bleiben erhalten.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.4</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-05</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">XMLTV-Import erlaubt einfache DOCTYPE-Deklarationen; externe DTDs und interne Entities bleiben gesperrt. Provider-Details bieten begrenzte Rohdaten-Downloads, ausdrückliches URL-Kopieren und Schema-Notizen für die Analyse.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.3</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-05</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Getrennte IPTV-Limits je Anbieter für Sender, Filme und Serien erleichtern den Import unterschiedlich großer Listen; die feste Gesamtgrenze für temporäre Downloads bleibt bestehen.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.2</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-05</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV-Kataloggrößen vor dem Import prüfen; temporäre Downloads wiederverwenden, das Providerlimit pro Anbieter anpassen und große Listen speicherschonend verarbeiten. Feste Grenzen schützen RAM und temporären Speicher.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.1</b>
          <span style="font-size:10px;color:var(--muted);margin-left:8px">2026-12-05</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">IPTV-Import meldet Schritt, Fortschritt und sichere Fehlerursache, damit Probleme ohne Zugangsdaten im Log eingegrenzt werden können. Provider-Details zeigen auf Anfrage gemeldeten Kontostatus, Ablauf und Verbindungen. Der Komponentenfilter begrenzt Live- und historische Logeinträge; ältere Einträge bleiben nicht zugeordnet.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v6.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-12-05</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Mehrere IPTV-Anbieter</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Mehrere Xtream-Zugänge, Senderlisten und Provider-XMLTV können manuell importiert werden. Live-Sender laufen als Passthrough über e2proxy; bestätigte alternative Quellen in Favoriten bevorzugen IPTV, SAT bleibt Fallback. Der EPG-Lauf integriert Provider-XMLTV auch ohne SAT-Receiver. Aufnahmen wählen die bevorzugte Aufnahmequelle; Plex-VOD ist noch nicht angebunden. Im Favoriteneditor umbrechen Bedienelemente bei schmalen Bereichen, damit sie erreichbar bleiben.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v5.4</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-12-05</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Xtream-Zugang konfigurieren</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Xtream-Zugang unter Einstellungen → IPTV / VOD speichern und Anmeldung testen; optionales Ablaufdatum warnt sieben Tage vorher und nach Ablauf, ohne zu sperren. Grundlage für spätere IPTV- und VOD-Funktionen; Streaming und Plex-VOD sind noch nicht implementiert.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v5.3.1</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-11-19</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Stabile Senderkennung für Plex</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Plex bekam bisher fortlaufende Sendernummern aus der aktuellen Favoriten-Reihenfolge. Beim Hinzufügen oder Umsortieren zeigte eine bestehende Nummer dadurch auf einen anderen Stream. Die Plex-Kennung basiert jetzt auf der stabilen Enigma2-Service-Referenz und stimmt mit der XMLTV-Sender-ID überein. Nach dem Upgrade Sendersuchlauf und Zuordnung in Plex prüfen; ein EPG-Refresh allein aktualisiert nicht unbedingt die Senderliste. Die Umstellung muss noch mit einem echten Plex-Server geprüft werden.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v5.3</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-11-16</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Nur noch Stream / Record – „Default“ entfällt</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Zwei statt drei Einstellungen:</b> v5.2 zeigte neben <b>Stream</b> und <b>Record</b> weiter das alte Häkchen <b>Default</b>, das ebenfalls in die Tuner-Auswahl einging – drei sich überlappende Einstellungen. Jetzt gibt es pro Receiver nur noch <b>Stream</b> und <b>Record</b>. Tuner-Auswahl: Device-Profil-Receiver → Rollen-Receiver → übrige Receiver in Config-Reihenfolge. Metadaten/EPG für OpenWebif-Apps kommen (ohne eigenen Metadaten-Receiver) vom Stream-Receiver.<br>
          <b>Migration:</b> Ein bisher als „Default“ markierter Receiver übernimmt beim Start automatisch Stream und Record, sofern diese Rollen noch nicht vergeben sind; das Flag <code>default</code> wird aus <code>config.json</code> entfernt.<br>
          <b>Hängende Aufnahme bei sofort endendem ffmpeg – behoben:</b> Der Aufnahme-Watchdog startete, bevor die Aufnahme registriert war. Brach ffmpeg sofort ab (z.&nbsp;B. Receiver verweigert den Stream), räumte er zu früh auf – die Aufnahme blieb dauerhaft „laufend“ und hielt den Tuner belegt. Jetzt wird erst registriert, dann überwacht. (Gefunden über einen sporadisch roten Test.)</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v5.2</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-11-16</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Default-Receiver für Streams und Aufnahmen</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Stream / Record je Receiver:</b> Unter <b>Einstellungen → Konfiguration → Receivers</b> lässt sich pro Receiver festlegen, ob er der Default für <b>Stream</b> (Live-Streams: Web, Plex/HDHomeRun, OpenWebif/Dream Player) und/oder für <b>Record</b> (Aufnahmen inkl. Recorder) ist – je Rolle höchstens ein Receiver; wird ein anderer markiert, verliert der bisherige die Rolle. Warum: So bleibt z.&nbsp;B. ein Tuner für Aufnahmen reserviert, während Live-TV auf dem anderen läuft. Ist der Rollen-Receiver belegt, gesperrt oder ausgefallen, gilt wie bisher Default-Receiver → übrige Receiver. Ein explizit gewählter Receiver im Device-Profil hat weiter Vorrang.<br>
          <b>Bearbeiten sperrte den Receiver – behoben:</b> Beim Speichern im Receiver-Dialog wurde „Gesperrt“ aus dem Checkbox-Wert (<code>"on"</code>) statt aus dem Häkchen gelesen; jeder bearbeitete Receiver war danach gesperrt.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v5.1</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-11-16</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Aufnahme-Ende beendet keine Live-Streams mehr</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Live-Stream bricht bei Aufnahme-Ende ab – behoben:</b> Endete die letzte Aufnahme auf einem geteilten Tuner, riss e2proxy den Receiver hart los (<code>kill_stream</code>) – auch wenn der Dream Player denselben Sender noch live schaute. Grund: Aufnahmen zählten nicht sauber im Referenzzähler des Receivers. Jetzt hält jede Aufnahme eine eigene Referenz (eigener Tuner: <code>acquire</code>, geteilter Tuner: <code>attach</code>) und gibt beim Ende nur diese frei; der Tuner wird erst frei, wenn auch der letzte Zuschauer geht. Nebeneffekt: Endet der Live-Stream vor der Aufnahme, kann der Tuner der laufenden Aufnahme nicht mehr weggezappt werden.<br>
          <b>Nutzungsstatistik ohne reine Aufnahmen:</b> Der ffmpeg-Prozess einer Aufnahme tauchte als Gerät „ffmpeg/Lavf“ mit Laufzeit in der Statistik auf. Gezählt wird jetzt nur noch, wenn ein Streaming-Client tatsächlich schaut.</div>
        </div>
        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v5.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-11-12</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Modulare Architektur · integrierter Serien-Recorder · automatische Pi-Rollouts</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Modular:</b> Die 14&nbsp;000-Zeilen-Datei <code>e2proxy.py</code> ist jetzt das Paket <code>e2proxy/</code> (ein Modul je Aufgabe, Start mit <code>python -m e2proxy</code>). Neue Funktionen docken über die Erweiterungs-Schnittstelle <code>e2proxy.extensions</code> an; Verhalten aller Seiten und APIs unverändert.<br>
          <b>Recorder (optional):</b> e2recorder ist integriert – <b>Einstellungen → Recorder</b> aktiviert ihn; im EPG werden geplante/laufende/fertige Aufnahmen markiert, mit „Einmal aufnehmen“, „Serie aufnehmen“ und „Überspringen“ im Detail-Popup. Ausgeschaltet kostet er nichts. Migration: <code>series.json</code>/<code>recordings.json</code> nach <code>/data/recorder/</code> kopieren.<br>
          <b>Rollout:</b> Fertiges arm64-Image mit ffmpeg (kein <code>apt-get</code> mehr bei jedem Start), Tests + Selbsttest in CI, automatische Verteilung auf einen oder mehrere Raspberry Pis über <code>pi-deploy</code> mit Rollback. Build-ID = Git-Commit.<br>
          <b>EPG bleibt erhalten:</b> Liefert ein EPG-Lauf gar keine Daten (z.&nbsp;B. Box beim Start aus), bleibt das vorhandene EPG stehen, statt durch ein leeres ersetzt zu werden.</div>
        </div>

        <div style="border-left:3px solid var(--accent);padding-left:14px">
          <b style="color:var(--accent);font-family:monospace;font-size:11px">v4.9</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-11-06</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Schnittstellen-Health-Probes · schnelleres Zap-Failover</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Schnittstellen-Status:</b> Neues Modul <code>e2probe.py</code> prüft alle 60&nbsp;s die Plex-Schnittstelle (<code>/discover.json</code>, <code>/lineup.json</code>, Tuner-Verfügbarkeit) und die DreamBox-App-Schnittstelle (OpenWebif <code>/web/about</code>, Bouquet-Liste, Stream-Port, Aufnahme-Port). Ergebnis unter <b>Einstellungen → Wartung</b> und <code>/api/interfaces</code>; Ausfälle werden nach 2 Fehlschlägen als <code>DIAG event=interface_state</code> geloggt und über den Receiver-Alarm-Webhook (<code>interface_down</code>/<code>interface_up</code>) gemeldet. Manueller Stream-Test für Plex und OpenWebif. Probe-Anfragen zählen nicht in Statistik und Access-Log.<br>
          <b>Schnelleres Failover beim Umschalten:</b> Ein bereits als ausgefallen bekannter Receiver wird bei der Tuner-Wahl übersprungen bzw. nur einmal (statt dreimal) versucht — Plex bekam vorher erst nach ~38&nbsp;s einen Stream und brach mit „Sender konnte nicht eingestellt werden“ ab.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v4.8</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-11-06</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Eingefrorene Receiver: OpenWebif-Ausweichen · Ausfall-Alarm</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>OpenWebif-Emulation weicht toten Boxen aus:</b> Metadaten-/EPG-Anfragen der Apps gingen immer an den Default-Receiver. War dieser eingefroren (Ping ok, HTTP hängt), lief jede Anfrage 20&nbsp;s in den Timeout — die Apps wirkten „hängend“. Ausgefallene Receiver (Circuit Breaker offen oder Fehlerserie) werden jetzt übersprungen; der Default bleibt unverändert und wird automatisch wieder genutzt, sobald er antwortet.<br>
          <b>Receiver-Ausfall-Alarm:</b> Ist ein Receiver länger als N Minuten (Default 10) nicht erreichbar, wird einmal pro Ausfall <code>DIAG event=receiver_alert</code> geloggt und optional ein Webhook (<b>Einstellungen → Wartung</b>) mit <code>receiver_down</code> bzw. <code>receiver_up</code> gesendet. Die Statusleiste zeigt „⚠ nicht erreichbar seit …“ statt „frei“.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v4.6</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-08-10</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Stream-Stabilität: Tuner-Refcount · Jitter-Puffer · Log-Flut</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)"><b>Abbrechende Streams behoben:</b> Ein Receiver wird jetzt per Referenzzähler verwaltet. Teilten sich mehrere Zuschauer einen Tuner (Shared Tuner, z.&nbsp;B. VLCs Probe- plus Play-Verbindung), gab der zuerst endende Stream den Tuner frei, obwohl der andere noch lief — der nächste Request nahm den vermeintlich freien Receiver und zappte ihn weg. Freigabe erfolgt erst, wenn der letzte Nutzer geht (<code>/kill</code> erzwingt weiterhin sofort). Receiver-Auswahl und -Belegung laufen unter einem Lock, damit zwei fast gleichzeitige Requests nicht denselben Tuner greifen. Die Upstream-Sockets werden pro Receiver als Menge geführt (vorher überschrieb der zweite Stream den Socket des ersten → Tuner-Leak beim Kill). Ein <code>/stream</code> mit <code>preacquired</code> hängt sich an, statt den Receiver der laufenden Aufnahme freizugeben.<br>
          <b>Jitter-Puffer für Passthrough:</b> Schwache Boxen liefern das TS schubweise mit 3–6&nbsp;s Pausen, was bisher 1:1 beim Client ankam. Ein Reader-Thread füllt nun einen gemessenen Vorpuffer (<code>passthrough_prebuffer_sec</code>, Default 2&nbsp;s, max. 24&nbsp;MB je Stream), aus dem der Client gleichmäßig bedient wird. 0 schaltet ihn ab.<br>
          <b>Zap-Robustheit:</b> Timeout auf 8&nbsp;s erhöht, bis zu 3 Versuche, und nach einem Fehlversuch wird per <code>statusinfo</code> geprüft, ob die Box längst richtig steht — ein langsamer Zap gilt nicht mehr als Fehler und löst keine Client-Retries mit parallelen Sessions mehr aus.<br>
          <b>Log-Flut beseitigt:</b> ffmpeg läuft mit <code>-nostats -hide_banner</code>, und stderr wird an <code>\r</code> <i>und</i> <code>\n</code> getrennt gelesen — bisher verklebte zeilenweises Lesen minutenlangen Fortschritt (<code>frame=… fps=…</code>) zu einer Riesenzeile, die samt echter Meldung als Warnung im Log landete. Wiederkehrende Transportstrom-Meldungen werden pro Receiver/Ref/Art in 60-s-Fenstern aggregiert: erste Meldung sofort, danach ein <code>ffmpeg_issue_summary</code> mit Zähler statt hunderter Einzelzeilen.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v4.3</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-07-29</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Aufnahmen für Dream Player</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">OpenWebif-Emulation der Aufnahmen (Dream Player Recordings-Tab) verbessert: die Dauer (<code>e2length</code>) wird jetzt im echten OpenWebif-Format <code>MINUTEN:SS</code> geliefert (90&nbsp;min → <code>90:00</code> statt roher Sekunden), damit Dream Player die Länge korrekt anzeigt. Neu abgefangen werden <code>getlocations</code>/<code>getcurrlocation</code> (melden das e2proxy-Aufnahmeverzeichnis statt das der Box), <code>moviedelete</code> (löscht die lokale e2recorder-Aufnahme inkl. <code>.nfo</code> und leerer Ordner) und <code>moviedetails</code> (Einzel-<code>&lt;e2movie&gt;</code> vor der Wiedergabe). <code>fullmovielist</code> wird als Alias unterstützt, die JSON-Movielist um authentische Felder (<code>filename_stripped</code>, <code>filesize_readable</code>, <code>begintime</code>, <code>lastseen</code>, Bookmarks) ergänzt. Wiedergabe läuft weiterhin als rohes TS über HTTP mit Range/Seeking.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v4.1</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-07-20</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Settings tab fix · WebUI self-check · WebUI consolidation</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Fixed the Settings page where the <b>Maintenance / EPG / Recordings / API</b> tabs could not be opened: a stray escape in the embedded JavaScript broke the whole script block so <code>switchTab()</code> was never defined (only the Configuration tab, which is active by default, still worked). Tab switching is now also independent of the deprecated global <code>event</code> object. To stop this class of bug from ever shipping silently again, a built-in <b>WebUI self-check</b> now validates every page's embedded JavaScript at startup (logged) and via <code>python3 e2proxy.py --selfcheck</code> as a pre-deploy gate. All browser-facing code has been consolidated into one delimited <code>WEBUI</code> block with a documented extraction contract, preparing it to be split into its own service later.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v3.8.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-07-13</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Editable favorite logos</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Favorite channel logos can now be edited under <b>Settings → Maintenance</b>. For each favorite you can upload an image or enter a URL; the image is converted with ffmpeg to the correct format (PNG, max 400px wide, aspect preserved) and stored locally. Custom logos take precedence over the built-in logo database and cache for both the M3U playlist and the XMLTV EPG, and can be reset to fall back to the automatic logo. New endpoints <code>/api/favorites/logos</code>, <code>/api/favorites/logo</code> and <code>/api/favorites/logo/reset</code>; custom logos are served at <code>/custom_logos/</code> and stored in <code>/data/custom_logos/</code>. Custom logos are now also injected into the cached XMLTV EPG immediately (on change and at startup), so they show up in Plex without waiting for the next full EPG run.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v3.7.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-07-12</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Switch Tuning · NoLatency · Self-Learning</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Faster channel switching (esp. Plex): per-channel <b>NoLatency</b> mode starts ffmpeg with minimal probing + low-delay input flags, and the post-zap wait is now configurable (was a hardcoded 1s). ffmpeg is monitored during the first seconds — if no data flows the stream is transparently restarted with a larger probesize. Self-learning: repeated NoLatency failures raise a channel's probesize in small steps automatically. New per-channel statistics (zap ok/fail + avg ms, stream start ok/fail + retries) in Settings, plus <code>/api/switch/stats</code>, <code>/api/switch/settings</code> and <code>/api/switch/reset</code>.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v3.4.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-06-16</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Compression · Progress/ETA · Pause · CPU Limit</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Live progress bar with ETA and encode speed for the running conversion (ffmpeg <code>-progress</code> + ffprobe duration). Pause/Resume (SIGSTOP/SIGCONT — frees CPU instantly for streaming or a restart) and Cancel. CPU limit (% of cores → encoder threads + <code>nice</code>) plus a "run anytime" background mode that ignores the time window. Conversions now write to a <code>.mkv.part</code> temp file and are atomically renamed on success; leftover temp files from an interrupted run are cleaned up on startup so no half-finished <code>.mkv</code> is ever left behind.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v3.3.2</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-06-16</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Compression · Selectable Convert List</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Fixed "Convert now" JSON error (empty POST body + endpoint was in the GET handler). Pending recordings are now shown as a checkbox list with a "Select all" option — pick individual recordings or all of them and convert on demand via <code>POST /api/compression/run</code> with a <code>paths</code> list. Selection is preserved across the 5s auto-refresh.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v3.1.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-06-14</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">i18n · First Stable Release</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Full English/German UI translation with client-side i18n engine (data-i18n attributes). Language selector in Settings. Browser language auto-detection (default: English). All log messages translated to English. Help page fully bilingual.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v2.2.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-06-12</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Plex Library · TVDB · NFO</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Plex-compliant directory structure: <code>Movies/&lt;Title&gt; (&lt;Year&gt;)/</code> and <code>TV/&lt;Series&gt;/Season XX/</code>. TVDB integration for real season/episode detection. Daily-show fallback with day-of-year numbering (S2026E163). NFO files for every recording + tvshow.nfo for series. Movie/series selection directly in EPG browser.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v2.1.3</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-06-12</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Parallel Recordings · Logging · UI Fixes</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Shared-tuner recordings bypass /stream and connect directly to receiver (port 8001) — no more 429 rejections for back-to-back shows on the same channel. Receiver only released when no other recording uses the stream. Logging system rewrite: live polling, history loading from file logs with time window selector, API access log with daily rotation + append writing, retention default 5 days.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v2.1.2</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-06-11</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">EPG Browser · Race Condition · Logging</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">EPG browser layout fix (flex:1 → min-width:max-content for events beyond viewport). Receiver race condition fix with pre-acquire + preacquired stream URL parameter. BrokenPipeError silently ignored. Log timestamps local time instead of UTC. File logging with TimedRotatingFileHandler. /api/version endpoint with build ID.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v2.1.1</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-06-06</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Docker ffmpeg Fix</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">ffmpeg added to Docker container (python:3.11-slim + apt-get install ffmpeg) — streams and recordings failed because python:3.11-slim has no ffmpeg.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v2.1.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-06-05</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Docker · Help Page · Plex Token/Sections · Health API</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Docker migration (E2PROXY_DATA_DIR), help as standalone page, /api/health + startup announce, shared tuner detection, Plex token/sections multi-select, /recording/stream with range support, EPG grid single-scroll container.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v2.0.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-05-30</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Recording · TMDB · EPG Fixes · Log Level</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Recording system (ffmpeg, series/season/episode), TMDB artwork + similarity check (45%), EPG race condition fix, log ring buffer + level control without restart, EPG run history chart, DVB genre IDs for Kodi.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v1.2.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-05-20</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Settings UI · EPG Browser · Favorites</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Settings UI with tabs (config/maintenance/EPG/recordings), EPG browser as timeline grid, favorites with drag & drop, light/dark theme, EPG disk persistence + scheduler, channel logo cache.</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v1.1.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-05-10</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Plex DVR · HDHomeRun · XMLTV</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Plex DVR without Threadfin, HDHomeRun emulation + SSDP UDP multicast, XMLTV multi-source (both receivers + zap reload), transcode profiles (remux-ac3, pass, webm).</div>
        </div>

        <div style="border-left:3px solid var(--border);padding-left:14px">
          <b style="font-family:monospace;font-size:11px">v1.0.0</b>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">2026-05-01</span>
          <span style="color:var(--muted);font-size:10px;margin-left:8px">Initial Release</span>
          <div style="font-size:11px;margin-top:4px;color:var(--muted)">Enigma2 streaming proxy for 2 receivers, web UI with channel list + player, Jellyfin + browser streaming (WebM VP8/VP9), M3U playlist export, tuner status in header.</div>
        </div>

      </div>
    </div>

  </div>
</div>
"""
    return html_page("Help", body, css)


