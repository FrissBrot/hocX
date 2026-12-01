# Wiederherstellung

Drei Wege, alle lesen ausschliesslich aus dem Borg-Repository – der S3-Anbieter zum Zeitpunkt
des Backups muss nicht mehr erreichbar sein:

| Situation | Weg |
|---|---|
| Ein Mandant hat Daten verloren/verändert, die Installation läuft | [Mandant als Kopie](#mandant-als-kopie) (Admin-Portal) |
| Installation läuft, Gesamtzustand muss zurück (Fehlbedienung, Ransomware im Datenbestand) | [Voll-Restore im Admin-Portal](#voll-restore-im-admin-portal) |
| Server weg, Datenbank weg, Backend startet nicht | [Recovery-CLI](#recovery-cli-neuer-server-oder-ohne-backend) |

Ein Mandant wird **nie** in-place überschrieben – dafür gibt es bewusst keine Funktion.

## Mandant als Kopie

System → Backups → Wiederherstellung → «Mandant als Kopie»:

1. Sicherungspunkt wählen (Liste aus der Historie, inkl. Prüfstatus).
2. Mandant aus diesem Punkt wählen (Name, Benutzerzahl und Datenmenge zum Zeitpunkt des Backups).
3. Namen des neuen Mandanten eingeben.
4. «Vorschau erstellen»: Schema-Kompatibilität, Datenmenge, Ablauf, Risiken.
5. Bestätigungsphrase (`KOPIE <id>`) eingeben, starten und mit dem eigenen Passkey bestätigen.
6. Fortschritt und Ergebnis (inkl. Import-Hinweisen) bleiben auch nach einem Reload sichtbar.

Technisch: der Dump des Punkts wird in eine isolierte Temp-Datenbank `hocx_tsrc_<id>`
eingespielt (ggf. per Alembic auf den aktuellen Stand gebracht), die bestehende Export-Logik
sammelt den Mandanten **aus dieser historischen Datenbank**, die Dateien kommen direkt aus Borg
in einen Restore-Bereich des aktiven Speichers und werden beim Import serverseitig an ihren
endgültigen Ort kopiert. Kein ZIP, keine 2-GiB-Grenze – der normale ZIP-Import bleibt begrenzt.

Regeln für Identitäten und Berechtigungen:

| Daten | Verhalten |
|---|---|
| Mandant | neue interne ID, neuer Name; öffentliche IDs werden übernommen, wenn frei, sonst neu vergeben und alle Verweise umgeschrieben |
| Benutzer | E-Mail existiert bereits (z. B. im Original) → **nicht** übernommen, Hinweis; sonst neues Konto inkl. Rolle und Passwort-Hash |
| MFA | TOTP-Faktoren werden mit dem Schlüssel dieser Installation neu verschlüsselt (gleicher `DATA_ENCRYPTION_KEY` nötig, bis 1.9.0 `ADMIN_AUTH_SECRET`) |
| Freigabe-/Abgabelinks, Kalender-Feeds | Token bleibt, wenn frei; sonst neues Token (der alte Link bleibt beim Original) |
| Vertrauensbeziehungen, Album-Freigaben an andere Mandanten, Domains | **nie** übernommen – eine Kopie bekäme sonst Rechte, die Partner nur dem Original gegeben haben |
| Dateien | neu unter `tenant_imports/tenant-<neue id>/…`, jede Datei läuft durch die Virenprüfung |

Fehlerfall: Ein abgebrochener Import entfernt den halb angelegten Mandanten samt Dateien. Stürzt
der Worker mitten im Import ab, merkt sich der Auftrag die neue Mandanten-ID und räumt beim
nächsten Versuch auf. Temp-Datenbank und Restore-Bereich werden immer gelöscht.

## Voll-Restore im Admin-Portal

System → Backups → Wiederherstellung → «Vollständige Wiederherstellung». Ablauf, den der Worker
ausführt:

1. **Rettungspunkt**: geschütztes Backup des aktuellen Zustands (nur mit Begründung abwählbar;
   der Schutz läuft nach 90 Tagen ab).
2. **Vorbereitung**: Repository, Metadaten, Schema-Kompatibilität (neuer als der Code → Abbruch),
   keine laufende Storage-Migration, neue Generation `g<n>` im Zielprofil reservieren und prüfen,
   dass sie leer ist.
3. **Datenbank** in eine neue Datenbank `hocx_restore_<id>` (die Live-Datenbank wird nicht berührt).
4. **Objekte** aus Borg in die neue Generation – SHA-256 beim Lesen und beim Schreiben geprüft,
   ohne lokale Zwischenkopie.
5. **Prüfung**: ggf. Alembic-Upgrade (erst jetzt), Speicher der wiederhergestellten DB auf die neue
   Generation setzen (das alte Profil wird nicht blind aktiviert), Referenzprüfung
   (Register ↔ wiederhergestellte Objekte, DB-Verweise), **Löschjournal**: was nach dem
   Sicherungspunkt gelöscht wurde, wird in der wiederhergestellten Datenbank erneut gelöscht
   ([Löschjournal](loeschjournal.md); schlägt ein Eintrag fehl, bricht der Restore mit
   `erasure_replay_failed` ab und nennt ihn einzeln), Anwendungstest (alle ORM-Tabellen).
6. **Umschaltung**: volle Wartung, Schreib-Fence, Audit-Log-Einträge seit dem Sicherungspunkt und
   die Backup-Historie in die neue DB übernehmen, Verbindungen beenden, `hocx` →
   `hocx_pre_restore_<zeit>`, `hocx_restore_<id>` → `hocx`. Vom Audit-Log werden nur Einträge mit
   einer höheren ID als im wiederhergestellten Stand angehängt (nichts geändert); Verweise auf
   Mandanten oder Konten, die es im wiederhergestellten Stand nicht gibt, werden leer (wie beim
   Löschen). Ereignis «Audit-Log übernommen» mit der Anzahl.
7. **Smoke-Test** gegen die neue Live-DB und den Speicher; bei Fehlern automatischer Rücktausch
   (Status «Zurückgerollt»), sonst Freigabe der Wartung.

Ergebnis und Ende jeder Wiederherstellung (auch Mandant als Kopie, Rücktausch, Abbruch) schreibt
der Worker als `backup.restore.finished` ins Audit-Log der danach aktiven Datenbank.

Danach: Anmeldung prüfen, Stichproben in Mandanten, System → Backups → «Backup jetzt starten».
Die bisherige Datenbank bleibt als `hocx_pre_restore_<zeit>` erhalten (gesperrt für Verbindungen,
damit niemand versehentlich in den alten Stand schreibt; zum Einsehen
`ALTER DATABASE "…" WITH ALLOW_CONNECTIONS true`), die bisherige Storage-Generation bleibt
unberührt; beide erst nach einer bewussten Entscheidung entfernen:

```bash
docker compose -p hocx exec db psql -U hocx -d postgres -c 'DROP DATABASE "hocx_pre_restore_20261015120000"'
```

Rückweg nach einem erfolgreichen Restore (z. B. falscher Punkt gewählt): Wartung starten,
`swap-database --live hocx --restored hocx_pre_restore_<zeit>` (siehe CLI), Wartung freigeben.

Ein Absturz während des Tauschs ist abgesichert: jeder Schritt (auch der automatische
Rücktausch) steht *vor* der Umbenennung im Journal `backups/borg-work/restore-journal/<auftrag>.json`.
Beim Start des Workers und bei der Fortsetzung des Auftrags wird es gegen die tatsächlich
vorhandenen Datenbanken abgeglichen:

- Fehlt die Live-Datenbank, wird `hocx_pre_restore_<zeit>` (der bisherige Stand) zurückbenannt;
  der Tausch beginnt danach neu.
- Existieren Live- und `hocx_pre_restore_<zeit>`, die Restore-Datenbank aber nicht mehr, war der
  Tausch vollzogen; der Auftrag setzt mit Smoke-Test und Freigabe fort, ohne erneut zu tauschen.
- Lässt sich der Zustand nicht eindeutig zuordnen, wird nichts umbenannt oder gelöscht: das
  Journal erhält den Schritt `inconsistent`, der Auftrag endet mit `cutover_inconsistent`. Dann
  die Datenbanken (`\l` in psql) manuell prüfen, die richtige als `hocx` setzen
  (`swap-database`) und erst danach die Journal-Datei entfernen. Solange sie existiert, löscht
  auch die automatische Bereinigung keine Restore-Datenbank und keine Generation.

## Recovery-CLI (neuer Server oder ohne Backend)

Braucht weder laufendes Backend noch Redis noch eine hocX-Datenbank – nur Docker, den
Repository-Zugang und die Notfallmappe (Passphrase, Borg-Schlüssel-Export, `.env` mit
`STORAGE_CREDENTIALS_KEY`, `ADMIN_AUTH_SECRET`, `DATA_ENCRYPTION_KEY`, `CAMERA_SERIAL_KEY`, `AUTH_SECRET`).

### Notfallmappe (ab hocX 1.9.1)

Die Notfallmappe ist **eine** Datei mit allem, was ein Restore auf einem neuen Server braucht:
`.env` mit allen Schlüsseln, Secret-Dateien, die nicht aus der `.env` kommen (Backup-SSH-Schlüssel,
`known_hosts`), Borg-Passphrase, Repository-ID, Host-Key-Fingerabdruck und Borg-Schlüssel-Export,
Domains, `docker-compose.local.yml`. Erstellt wird sie über Admin-Konsole › System › Backups ›
«Notfallmappe» (nur Owner, Skript erst nach Passkey-Bestätigung): die Konsole erzeugt ein Skript mit
der Erwartungsliste dieser Version (keine Werte), das auf dem Server als Deploy-Benutzer läuft, die
Werte dort liest und die Datei verschlüsselt (gpg AES256 oder age, Passwort interaktiv) mit Rechten
0600 schreibt. Danach in der Konsole «Mappe erstellt und abgelegt» bestätigen.

```yaml
# hocX Notfallmappe - prod, hocX v1.9.1, erstellt … (Kopf mit Kurzanleitung Restore)
meta:
  schema_version: 1
  kind: "hocx-recovery-kit"
  environment: "prod"
env:
  # verschlüsselt die Zugangsdaten der S3-Speicherprofile [storage, geheim, Pflicht] | ohne: …
  STORAGE_CREDENTIALS_KEY: "…"
secret_files: …
backup: …        # Repository, ID, Passphrase, Host-Key-Fingerabdruck, Borg-Schlüssel-Export
domains: …
missing: []      # fehlende Pflichtwerte (Skript endet dann mit Exit 3)
checksum:
  algorithm: "sha256"
  value: "…"     # über alle Zeilen vor «checksum:»
```

Alle Werte stehen einzeilig in doppelten Anführungszeichen (Escapes `\n`, `\"`, `\\`, `\xNN`) - jeder
YAML-Parser liest die Datei, `scripts/lib/recovery_kit.sh` ohne Python. Nicht enthalten (getrennt
aufbewahren): privater Dump-Schlüssel `dump-private.asc`, Hetzner-Robot-/DNS-Zugang,
OpenZiti-Identitäten. Nach jedem Schlüsselwechsel neu erstellen; die Konsole meldet eine veraltete
Mappe, sobald sich die Liste der erwarteten Schlüssel geändert hat. Ablauf im Detail: RUNBOOK
Abschnitt 15, «Notfallmappe».

### Server verloren: geführt mit `deploy.sh --restore-from-backup`

Auf einem neuen, leeren Server (nach RUNBOOK Abschnitt 8 bis und mit
`provision_deploy_user.sh`, als `hocx-deploy` im Repo):

```bash
./scripts/deploy.sh prod --restore-from-backup --recovery-kit ~/hocx-notfallmappe-prod-….yaml.gpg
# ohne Notfallmappe: ./scripts/deploy.sh prod --restore-from-backup
```

Das Skript führt durch alles und macht danach den normalen Deploy:

1. **Konfiguration:** am besten die Notfallmappe (siehe oben) - mit
   `--recovery-kit <datei>` oder als Pfad bei der Abfrage. Das Skript prüft Prüfsumme und
   Schema-Version, fragt das Passwort der Mappe und übernimmt `.env`, Host-Key der Storage Box und
   öffentlichen Dump-Schlüssel (immer nach `$HOME/.hocx-backup/`); `docker-compose.local.yml` legt
   es nur als `docker-compose.local.yml.from-kit` zur Prüfung ab. Alternativ eine gesicherte `.env`
   (sie enthält `ADMIN_AUTH_SECRET`, `STORAGE_CREDENTIALS_KEY` und `EXPORT_ENCRYPTION_KEY`). Ohne
   beides legt es eine neue an und fragt diese drei Schlüssel einzeln ab - leer gelassen müssen
   Zwei-Faktor-Apps neu eingerichtet und gespeicherte Zugangsdaten neu eingegeben werden. Danach
   fragt es `DATA_ENCRYPTION_KEY` und `CAMERA_SERIAL_KEY` (ab 1.9.1); leer gelassen leitet es beide
   wie bis 1.9.0 aus dem eingegebenen `ADMIN_AUTH_SECRET` ab (richtig, solange der Datenschlüssel
   nie rotiert wurde).
2. **Storage Box:** fehlende Werte (Host, Benutzer, Passphrase, Repository-ID) werden abgefragt.
   Enthält die Notfallmappe den Backup-Schlüssel des alten Servers, fragt das Skript, ob er
   weiterverwendet werden soll (nur, wenn der alte Server sicher ausser Betrieb ist). Sonst entsteht
   für diesen Server ein neuer SSH-Schlüssel; das Skript zeigt die fertige Zeile für
   `authorized_keys` (append-only, nur dieses Repository) und wartet, bis sie eingetragen ist. Der
   Host-Key der Box wird angezeigt und nur nach Bestätigung des Fingerabdrucks übernommen.
3. **Images** ziehen und Signaturen prüfen, wie bei jedem Deploy.
4. **Wiederherstellungspunkt** wählen (neueste zuerst, ungültige ausgeblendet). Ist der Punkt
   neuer als `HOCX_VERSION`, bricht das Skript mit einem Hinweis ab (Version anheben, neu starten);
   ein älterer wird nach Rückfrage kontrolliert migriert.
5. Nach Eingabe von `WIEDERHERSTELLEN`: `restore-full --local-s3` in die neue Datenbank
   `hocx_restored` und das lokale S3 (das eingebaute Profil «Lokales S3» wird weiterverwendet),
   danach `swap-database`. hocX startet in Wartung.
   `restore-full` wendet dabei das [Löschjournal](loeschjournal.md) aus dem Repository an. Gibt es
   dort keines (Sicherungen vor hocX 1.7), fragt das Skript nach Zustimmung und einer Begründung
   (steht danach im Audit-Log); von Hand: `--skip-erasure-replay --skip-erasure-reason "<Begründung>"`,
   siehe [Sicherung vor hocX 1.7](loeschjournal.md#sicherung-vor-hocx-17-wiederherstellen). Meldet der Bericht Löschungen, die nicht erneut angewendet werden
   konnten, fragt es vor dem Datenbanktausch nach.
6. Migrationen, Start, Smoke-Checks wie gewohnt; am Ende die Checkliste (DNS, Anmeldung prüfen,
   Wartung freigeben, «Backup jetzt starten», alten Schlüssel aus `authorized_keys` entfernen,
   `verify_release.sh`).

Bricht der Lauf ab (Netz, Speicher, falscher Fingerabdruck), denselben Befehl erneut starten: der
gewählte Punkt steht in `.releases/restore-in-progress`, eine vollständig wiederhergestellte
Datenbank wird übernommen und nur fehlende Objekte werden noch übertragen. Auf einem Server mit
laufendem Release oder vorhandener Datenbank verweigert das Skript den Start - dafür gibt es die
[Voll-Restore im Admin-Portal](#voll-restore-im-admin-portal).

Ziel ist immer das lokale S3 des Servers. Für ein externes S3 die Schritte unten von Hand.

### Server verloren: von Hand

1. Server nach RUNBOOK Abschnitt 8 aufsetzen, Repo-Checkout, `.env` aus der Notfallmappe,
   `BACKUP_SSH_KEY_PATH`/`BACKUP_KNOWN_HOSTS_PATH` neu anlegen (neuer Schlüssel auf der Box
   hinterlegen), `HOCX_VERSION` = Version des Backups (siehe `show`).
2. Nur Datenbank starten: `docker compose -p hocx up -d db`.
3. Repository prüfen und Punkte auflisten:

   ```bash
   CLI="docker compose -p hocx run --rm --no-deps --entrypoint python backup-worker -m app.backup.cli"
   $CLI info
   $CLI list --details
   $CLI show hocx-rp-20261015T061500Z-<id>
   ```

   Ist der Borg-Schlüssel im Repository beschädigt, zuerst `borg key import` mit dem
   Papier-Export (siehe Borg-Doku).
4. Wiederherstellen in eine **neue** Datenbank und ein S3-Ziel nach Wahl (ein Dateisystem-Ziel
   gibt es nicht mehr; Backups von vor der S3-Migration lehnt die Wiederherstellung mit
   `backup_pre_s3` ab - sie lassen sich nur mit 1.2.2 wiederherstellen, siehe
   [Upgrade auf S3-only](../storage/migration.md#kein-weg-zuruck)):

   ```bash
   # Ziel: neues S3 (z. B. anderer Anbieter) - Zugangsdaten als Dateien, nie als Argument
   $CLI restore-full --archive hocx-rp-… --target-db hocx_restored --storage s3 \
     --s3-provider hetzner --s3-endpoint https://fsn1.your-objectstorage.com --s3-region fsn1 \
     --s3-bucket hocx-prod --s3-prefix hocx --s3-addressing virtual \
     --s3-access-key-file /run/s3-ak --s3-secret-key-file /run/s3-sk
   ```

   Die CLI legt Profil, Generation und Speicherzustand in der wiederhergestellten DB neu an,
   aktiviert dort eine Wartung (`--no-maintenance` zum Abschalten) und prüft alle Verweise.
   `--resume` setzt einen abgebrochenen Objekt-Restore fort: eine vorhandene Zieldatenbank wird
   übernommen, wenn sie als vollständig aus genau diesem Punkt wiederhergestellt markiert ist
   (Datenbank-Kommentar, gesetzt nach erfolgreichem `pg_restore`); sonst bricht die CLI ab, ohne
   etwas zu verändern – dann die unvollständige Datenbank löschen und ohne `--resume` neu
   starten. `--allow-schema-upgrade` migriert
   ein älteres Schema kontrolliert. Auf einem fremden PostgreSQL ohne hocX-Rollen: `--no-owner`.
   Die eingeschränkten Rollen (`hocx_app`, `hocx_abgabebox`, `hocx_photo_worker`, `hocx_geo`) sind
   clusterweit und nicht im Dump: `restore-full` legt fehlende an und setzt ihre Passwörter, wenn
   sie dem Aufruf mitgegeben werden (Variablen ohne Wert = aus der Shell, nicht im Argument):

   ```bash
   set -a; . ./.env; set +a
   CLI="docker compose -p hocx run --rm --no-deps -e APP_DB_PASSWORD -e ABGABEBOX_DB_PASSWORD \
        -e PHOTO_WORKER_DB_PASSWORD -e GEO_DB_PASSWORD --entrypoint python backup-worker -m app.backup.cli"
   ```
5. Datenbank an ihren Platz: `$CLI swap-database --live hocx --restored hocx_restored`
   (existiert `hocx` noch nicht, wird nur umbenannt).

   Der Datenbankzugang kommt aus `DATABASE_URL`/`DATABASE_URL_FILE` des Containers. Für einen
   anderen Server die URL als Datei übergeben (`--database-url-file /run/db-url`), nicht als
   `--database-url postgresql://user:passwort@…` – ein Passwort im Argument steht in der
   Prozessliste und der Shell-History (die CLI warnt dann).
6. `./scripts/deploy.sh prod`, im Admin-Portal prüfen, Wartung unter System → Wartung freigeben.

### Datenbankzustand verloren, Dateispeicher intakt

Ein Restore schreibt Objekte immer in eine neue Generation; ein intakter Speicher wird dadurch
nicht überschrieben. Vorgehen wie oben mit `--storage s3` auf denselben Bucket – die CLI wählt
eine neue Generation. Den Platz der alten Generation gibt danach die Generationen-Bereinigung
unter System → Storage frei (bewusst, mit Bestätigung).

### Wechsel des S3-Anbieters

Backups sind anbieterunabhängig: das Manifest kennt nur `(namespace, key)` und SHA-256. Ein
Restore nach einem Anbieterwechsel schreibt in das gewählte Zielprofil (Admin-Portal:
Zielprofil-Auswahl, Standard = aktives Profil; CLI: `--storage s3 …`). Der alte Anbieter muss nicht
erreichbar sein. Nach einer normalen Storage-Migration arbeitet der Backup-Worker automatisch
mit der neuen Generation weiter.

## Nach der Wiederherstellung

- **Löschungen:** Der Bericht von `restore-full` (`erasures`) bzw. das Ereignis «Löschungen erneut
  angewendet» nennt, wie viele Löschungen seit dem Sicherungspunkt nachgespielt wurden und welche
  nicht. Wurde ohne Replay wiederhergestellt (`restore_db.sh`, übersprungen): vor der Freigabe den
  [Handgriff](loeschjournal.md#handgriff-journal-nachtraglich-anwenden) ausführen. Was das Journal
  nicht kennt (Pendenzen, Listen, widerrufene Links …), von Hand nacharbeiten.
- Sammel-/ZIP-Uploads, die zum Backup-Zeitpunkt noch verarbeitet wurden, sind nicht enthalten
  (nur ihr Auftrag). Sie schlagen beim nächsten Lauf von `gallery_upload_ingest` mit fehlender
  Datei fehl und müssen neu hochgeladen werden.
- Thumbnails und materialisierte Vorlagen entstehen beim ersten Zugriff neu.

## Beschädigte Backups

| Befund | Vorgehen |
|---|---|
| Integritätsprüfung meldet fehlende/beschädigte Inhalte | `cli verify <archiv>` für den betroffenen und den nächstälteren Punkt; sofort ein neues Backup («Backup jetzt starten») – fehlende Inhalte werden dabei neu übertragen, weil der Index gegen das Repository abgeglichen wird |
| `borg check` meldet Repository-Fehler | keine Retention/compact mehr ausführen; mit dem Wartungsschlüssel `borg check --repair` nur nach Rücksprache/Kopie; Storage-Box-Snapshot als Rückfall |
| Punkt als `*.invalid` markiert | entsteht, wenn die Nachprüfung direkt nach dem Schreiben scheitert; nicht verwenden, die Retention entfernt ihn nach 7 Tagen |
| Teilweises Backup (`partial`) | Liste der fehlenden Dateien im Detaildialog; die Dateien fehlten bereits im Speicher – Ursache im Objektspeicher suchen |

## Versionskompatibilität

Jeder Punkt speichert hocX-Version und Alembic-Revision. Restore-Pfade vergleichen sie mit dem
laufenden Code: gleiche Revision → direkt; ältere → nach der Wiederherstellung kontrolliertes
`alembic upgrade head` in der isolierten Datenbank; neuere/unbekannte → Abbruch, zuerst die
passende hocX-Version einspielen. Automatische Migrationen laufen nie vor dieser Prüfung.
