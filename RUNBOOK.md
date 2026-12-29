# RUNBOOK: Release, Test, Prod

Drei Umgebungen:

| | Dev | Test | Prod |
|---|---|---|---|
| Wo | dieser Server | eigener Test-Server | eigener Prod-Server |
| Domain | hocx.example.com | test.hocx.ch | hocx.ch |
| Woher kommt der Code | lokal, `build:` aus Source | Docker-Image von GHCR | Docker-Image von GHCR |
| Verzeichnis | `/docker/hocX` | Repo-Checkout auf dem Test-Server | Repo-Checkout auf dem Prod-Server |

**Lokale Entwicklung** (Laptop/Workspace, nicht `hocx.example.com`) läuft jetzt bewusst separat
über den Overlay `docker-compose.dev.yml`:

```bash
cp .env.example .env
docker compose -p hocx-dev -f docker-compose.yml -f docker-compose.dev.yml up --build
```

Der Overlay setzt das Projekt fest auf `hocx-dev` (auch ohne `-p`). **Nie** auf einem Server mit
Echtdaten starten: er seedet Demo-Konten (`@hocx.local`/`ChangeMe123!`) und schaltet
Secure-Cookies ab.

Optional dazu: `--profile scan` (ClamAV), `--profile docs` (Docs auf localhost:3002),
`--profile edge` (lokaler Traefik).

Bequemer Wrapper dafuer:

```bash
./scripts/dev.sh
./scripts/dev.sh stop
./scripts/dev.sh down
./scripts/dev.sh up --profile docs --profile scan
```

**Wichtig vor dem allerersten Start einer neuen Domain (Test wie Prod)**: DNS-Eintrag
zuerst setzen, dann erst den Stack starten. Traefik versucht bei jedem Container-Start
sofort ein Let's-Encrypt-Zertifikat zu beziehen; schlägt die HTTP-01-Challenge fehl
(weil DNS noch nicht auf den Server zeigt), zählt das als "failed authorization" gegen
Let's Encrypt's Rate-Limit (5 Fehlversuche/Domain/Stunde). Mehrfaches Neustarten des
Stacks vor gesetztem DNS kann dieses Limit auslösen - dann muss man bis zu 1h warten,
bevor ein neuer Zertifikatsversuch klappt. Betrifft nur die neue Domain, nicht die
bereits laufenden Zertifikate der anderen Umgebungen.

## 1. Candidate-Images manuell bauen

1. Alle Änderungen sind auf `main` gemerged und die PR-CI ist gruen.
2. In GitHub → Actions den Workflow `Build test candidate images` starten.
3. In der Actions-UI den gewuenschten Ref auswaehlen (normalerweise `main`). Der
   Workflow baut automatisch den neuesten Commit dieses Refs.
4. Der Candidate-Tag wird dabei automatisch erzeugt, Format:
   `test-<UTC-Datum>-<shortsha>-r<run_number>`, z.B. `test-20260825-abc1234-r42`.
5. Der Workflow baut+pusht alle Release-Images nach
   `ghcr.io/<namespace>/hocx-{backend,frontend,abgabebox-backend,abgabebox-frontend,docs}:<image_tag>`.
6. Diesen Candidate-Tag aus der Workflow-Summary notieren; genau derselbe Tag wird auf
   dem Test-Host deployed.
7. Jedes Image bekommt die Debian-/Alpine-Sicherheitsupdates des Bautags (Schicht mit
   `OS_UPGRADE_STAMP`, nie aus dem Cache), SBOM und Provenance als BuildKit-Attestierung sowie
   eine mit cosign signierte CycloneDX-SBOM (gleiche Identität wie die Image-Signatur). Nur ein
   von `main` gebauter Kandidat ist promotebar (Abschnitt 3).

## 2. Testumgebung aktualisieren

Einmalig nach der Umstellung auf den sicheren Env-Loader sicherstellen, dass nur der
Eigentuemer die vorhandene Secret-Datei lesen kann: `chmod 600 .env`. Symlinks und
gruppen- oder weltlesbare `.env`-Dateien werden vom Deploy bewusst abgelehnt.

```bash
# Auf dem Test-Host im Repo-Root .env pflegen. Fehlt sie beim ersten Deploy,
# fragt deploy.sh die externen Werte ab und erzeugt alle Secrets automatisch.
vim .env

# HOCX_VERSION auf den eben gebauten Candidate-Tag setzen, z.B.:
# HOCX_VERSION=test-20260825-abc1234-r42

./scripts/update_deploy_code.sh --deploy   # Skripte/Compose auf den Stand des Candidates, dann deploy.sh test
./scripts/verify_release.sh test
```

Immer zuerst den Deploy-Code aktualisieren: neue Images brauchen die dazugehörigen Skripte und
Compose-Dateien (neue Dienste, Secrets, `.env`-Migration). `deploy.sh` bricht deshalb ab, wenn
der Checkout den Commit eines `test-<datum>-<sha>-r<n>`-Candidates nicht enthält. Ebenso bricht
es vor jeder Änderung ab, wenn Dateien im Checkout nicht `hocx-deploy` gehören (z. B. nach einem
`git pull` als root), und gibt den passenden `chown`-Befehl für root aus.

**Host-spezifische Anpassungen** (eigene CA, Port-Bindungen, ...) gehören in
`docker-compose.local.yml` im Repo-Root (nicht versioniert, Vorlage
`docker-compose.local.example.yml`), nie in versionierte Dateien: `deploy.sh`,
`verify_release.sh` und die Hilfsskripte laden sie automatisch zuletzt, und
`update_deploy_code.sh` bleibt frei von lokalen Änderungen.

`deploy.sh test` macht automatisch: Preflight + exklusiver Deploy-Lock → DB-Backup
(`backups/`) → Images pullen → Cosign-Signaturen pruefen → Digest-Manifest schreiben →
Alembic explizit ausfuehren → Container neu starten → Smoke-Checks
(Backend, Frontend, Abgabebox, Docs, ClamAV) → Demo-Mandant neu befuellen
(`scripts/seed_test_tenant.py` loescht und baut den Mandanten "Jubla Sonnenberg" bei
jedem Test-Deploy komplett neu auf - Login siehe Skript-Output/-Docstring. Laeuft nur auf
`test`, nie auf `prod`).
Nach den Smoke-Checks prueft `deploy.sh` jeden Traefik-Router von aussen (`scripts/lib/traefik_checks.sh`:
Frontend und Backend-API der Hauptdomain, Abgabebox-Frontend und -API inklusive `POST /api/public/verify`,
Admin-Frontend und -API ueber Port `TRAEFIK_ADMIN_PORT`, Docs, Website). Erreicht ein Router seinen Dienst
nicht (z. B. 504 wegen falschem Docker-Netz), rollt `deploy.sh` automatisch auf das vorherige Release zurueck;
bei der allerersten Installation gibt es nur eine Warnung.
Docs- und Website-Domain sind davon ausgenommen (nur Warnung). Ein automatischer Rollback setzt nur
die App-Images zurück, die Datenbank bleibt migriert: über Migration `0198_submission_manual_elements`
hinweg (1.4.1 → 1.4.0) ist das alte Backend für Einzelabgaben nicht mehr schemakompatibel - in
diesem Fall den Fehler beheben und vorwärts deployen statt beim alten Release zu bleiben.

`verify_release.sh test` prueft danach zusaetzlich:
- Backend / Abgabebox-Backend lokal erreichbar
- Frontend / Docs lokal erreichbar
- Alembic `current == heads`
- `https://test...`-Domains antworten ueber Traefik (per `curl` vom Host mit dem echten
  Host-Namen; ohne DNS bzw. bei privater Bindung wird direkt Traefik angesprochen. Eine eigene
  Test-CA per `HOCX_VERIFY_CA_FILE` in `.env` angeben.)

**Verifizieren** (mit einem Wegwerf-Testaccount, danach wieder löschen):
- https://test.hocx.ch/login erreichbar, Branding lädt korrekt
- Login funktioniert, mindestens eine Tabellen-Seite lädt Daten
- Abgabebox: https://abgabe-test.hocx.ch lädt (sofern ein Test-Mandant mit
  Abgabebox-Konfiguration existiert)
- `docker compose -p hocx-test logs backend --tail=50` zeigt keine Fehler, insbesondere
  keine Alembic-Fehler beim Start

**Abnahme durch Claude Code** auf dem Test-Host: Skill `testhost-abnahme`
(`.claude/skills/testhost-abnahme/SKILL.md`) führt `scripts/testhost/abnahme.sh` aus und wertet
die Ergebnisse selbst aus: Traefik-Komprimierung, Migrationen, Bereichs-CSS inklusive Dialoge,
Übersetzungen, Ladezeiten. Zugangsdaten stehen in `~/.hocx-testhost.env`, nie im Repository.

## 3. Getesteten Candidate zum Release promoten

**Changelog vor dem Release (Fragmente):** Einträge liegen als `changelog.d/<slug>.md` (Format:
`changelog.d/README.md`), nie direkt in `CHANGELOG.md`. Im Release-Commit zuerst
`python3 scripts/changelog-assemble.py --preview` lesen, dann
`python3 scripts/changelog-assemble.py --release X.Y.Z [--date JJJJ-MM-TT]` (schreibt den Abschnitt
`## [X.Y.Z] - Datum` oben in `CHANGELOG.md` und löscht die Fragmente), danach
`./scripts/regen-all.sh`. Ein Stand mit Fragmenten in `changelog.d/` ist kein Release-Kandidat
(`scripts/release_notes.py --version` meldet es).

Wenn Test erfolgreich war:

1. In GitHub → Actions den Workflow `Promote tested release images` starten.
2. Eingaben:
   - `source_tag`: genau der getestete Candidate-Tag, z.B. `test-20260825-abc1234-r42`
   - **Keine Versionseingabe:** Der Release-Tag kommt aus `CHANGELOG.md` des getesteten Commits
     (oberster Versionsabschnitt, z.B. `## [1.3.0] - 2026-11-16`; `[Unveröffentlicht]` leer und `changelog.d/` ohne Fragmente).
     `Build test candidate images` schreibt dieselbe Version als Label
     `org.opencontainers.image.version` in jedes Image (Zusammenfassung des Builds: «release
     version»); die Promotion bricht ab, wenn ein Image eine andere oder keine Version trägt oder
     die Version unter der zuletzt veröffentlichten liegt. Ein Kandidat mit «unreleased» (Fragmente in `changelog.d/`) ist nur
     ein Testbuild: erst mit `changelog-assemble.py --release` den Versionsabschnitt anlegen, dann neu bauen.
   - `update_latest`: in der Regel `true`
   - `confirm_production`: zur Fehlklick-Sicherung exakt `DEPLOY`
   - `allow_vulnerabilities` / `vulnerability_override_reason`: nur im Notfall. Der Scan sperrt
     jedes HIGH/CRITICAL mit verfügbarem Fix (Trivy). Regulär: Kandidat neu bauen (holt die
     OS-Updates) oder eine begründete, befristete Ausnahme (höchstens 90 Tage) in
     `.github/trivy-allowlist.json` einchecken. Der Override verlangt eine Begründung, die in der
     Summary und in den Release-Notes steht.
3. Der Workflow verlangt einen erfolgreichen, von `verify_release.sh test` erzeugten
   GitHub-Testnachweis fuer genau den `source_tag`. Danach laeuft er in der GitHub-
   Umgebung `production`. Fuer deinen Solo-Workflow muss dort kein Required Reviewer
   konfiguriert werden.
4. Der Workflow baut **nicht** neu, sondern setzt die finalen GHCR-Tags auf dieselben
   bereits getesteten Images. Vorher prüft er je Image die cosign-Signatur (gebaut von
   `build-test-images.yml` auf `main`) und die signierte CycloneDX-SBOM - dieselbe Prüfung wie
   `deploy.sh` auf dem Host; die SBOMs hängen danach am GitHub-Release. Kandidaten, die vor 1.9.1
   gebaut wurden, haben keine SBOM-Attestierung und sind nicht mehr promotebar: neu bauen.
5. Nach erfolgreicher Promotion aller sechs Images erstellt der Workflow automatisch
   den GitHub-Release mit Git-Tag auf dem getesteten Commit. Die Release Notes enthalten
   den passenden Versionsabschnitt aus `CHANGELOG.md` dieses Commits sowie die Image-Tags.
   Der Abschnitt (z.B. `## [1.2.0]`) muss bereits im Testkandidaten vorhanden und gefuellt
   sein; sonst stoppt der Workflow vor der Promotion. `[Unreleased]` wird nicht verwendet; offene Einträge liegen in `changelog.d/`.
   `update_latest` steuert auch
   die GitHub-Markierung als neuester Release. Bereits veroeffentlichte Releases werden
   bei Wiederholungen beibehalten; ein Tag auf einem anderen Commit fuehrt zum Abbruch.

### Website-Inhalte einer Feature-Version (Pflicht vor jedem x.y.0)

Die öffentliche Website zeigt «Neu in hocX x.y», die Ankündigung im Kopf und die Seite «Neuigkeiten»
nicht aus dem rohen CHANGELOG (zu technisch, teils interne Betriebs- und Sicherheitsdetails), sondern
aus einer kundenverständlichen Zusammenfassung je Feature-Version: `website/content/<x.y.0>.json`.
Preise, Abos, Funktionsvergleich und Kundenliste kommen weiterhin live aus der Datenbank.

1. Während der Entwicklung: Entwurf anlegen, sobald `changelog.d/` Fragmente der Rubrik «Neu» hat
   (`"draft": true`; der Check gibt sonst einen Hinweis). Ein Entwurf erscheint nirgends.
2. Beim Release (Abschnitt `## [x.y.0] - JJJJ-MM-TT` per `changelog-assemble.py --release` anlegen): im selben Commit
   `"draft"` entfernen, Titel und 3–6 kurze Punkte in **allen** Sprachen aus `i18n/locales.json`
   prüfen (keine Migrationsnummern, Variablen, internen Begriffe oder Sicherheitsdetails), optional
   `"feature": "<code>"` aus `permissions/features.json`, dann `python3 scripts/sync-website-content.py`
   (schreibt `frontend/lib/website/releases.generated.json`, mit einchecken).
3. Patch-Versionen (x.y.z, z > 0) bringen keine Funktionen und brauchen nichts.
4. **Sicherheitsseite (`/security`)** bei jeder Feature-Version: alle Aussagen in
   `website/content/security-claims.json` gegen den neuen Stand prüfen (Code, Tests, Register,
   Betrieb), «geplant» mit erreichter Zielversion auf «vorhanden» mit Beleg umstellen oder den Plan
   nachführen, dann `version` und `reviewed_at` setzen und `python3 scripts/check-security-claims.py`
   (schreibt `frontend/lib/website/security-claims.generated.json`). Ohne neue `version` schlägt der
   Check fehl, sobald der CHANGELOG eine neuere x.y.0 enthält (CI und Release-Workflow). Aussagen
   der Art «betrieb» (Standorte, Sicherungsziele, Abläufe) bestätigt der Betreiber; nicht
   Belegbares kommt nicht auf die Seite.
   Die Belegzeilen schreibt der Image-Bau (`build-test-images.yml`, `--release-ref <commit>`); die
   Seite verlinkt damit das Release-Tag `v<x.y.z>` bzw. den Build-Commit mit Zeile, ohne Build-Stand
   die Datei im Hauptzweig ohne Zeile. Im Repo stehen keine Zeilennummern.
5. **Roadmap (`/roadmap`)** bei jeder Feature-Version: `python3 scripts/sync-roadmap.py` meldet
   Punkte aus «Jetzt», deren `target_version` jetzt erschienen ist (sie fallen automatisch aus der
   Seite und stehen über `<x.y.0>.json` unter «Kürzlich erschienen»); diese aus
   `website/content/roadmap.json` entfernen, «Jetzt» mit den Punkten der nächsten Version füllen und
   `updated` (JJJJ-MM) setzen. Sichtbar nie Versionen, Termine, Sicherheitsdetails oder Interna
   (Check in CI); neue oder geänderte Texte gibt der Nutzer vor der Veröffentlichung frei
   (`published`).

Beispiel `website/content/1.9.0.json`:

```json
{
  "version": "1.9.0",
  "title": { "de": "Kalender-Abo je Gruppe", "en": "…", "fr": "…", "it": "…" },
  "items": [
    { "feature": "task_packages",
      "title": { "de": "Aufgabenpakete pro Gruppe", "en": "…", "fr": "…", "it": "…" },
      "text": { "de": "Ein Satz, was Vereine davon haben.", "en": "…", "fr": "…", "it": "…" } }
  ]
}
```

`python3 scripts/sync-website-content.py --check` (CI, Pre-Commit, Release-Workflow für den
getesteten Commit) bricht ab, wenn eine veröffentlichte x.y.0 keine Datei hat, noch `draft` trägt,
eine Sprache fehlt, ein Feature-Code nicht mehr im Katalog steht oder die erzeugte Datei veraltet ist.
Fehlt die Zusammenfassung, wird der Kandidat nicht promotet: Datei ergänzen, neuen Kandidaten bauen.

Die Versionsnummer auf der Login-Seite oeffnet den passenden GitHub-Release samt
Changelog in einem neuen Tab. Entwicklungs-, Test- und moving tags oeffnen die
Release-Uebersicht. Fuer den direkten Versionslink `HOCX_VERSION` auf den exakten
Release-Tag setzen.

Die GitHub-Umgebung wird beim ersten Workflow-Lauf automatisch angelegt. In
**Settings → Environments → production** keine Reviewer-Regel aktivieren, solange du
allein arbeitest. Die technische Test-Gate- und `DEPLOY`-Pruefung bleiben aktiv.

## 4. Prod aktualisieren

Erst wenn Test erfolgreich verifiziert **und** der Promotion-Workflow erfolgreich war.
Auf dem Prod-Server:

```bash
vim .env   # HOCX_VERSION auf die neue Version setzen
./scripts/update_deploy_code.sh --deploy
./scripts/verify_release.sh prod
```

Auf Prod immer den finalen Release-Tag pinnen, nie einen Candidate-Tag.
`deploy.sh` prüft vor dem Start die cosign-Signatur jedes Images und ab v1.9.1 zusätzlich die
signierte CycloneDX-SBOM (`cosign verify-attestation --type cyclonedx`); fehlt sie, bricht das
Deploy ab. Ein Rollback auf ein älteres Release bzw. ein Testkandidat ohne SBOM läuft mit Hinweis
weiter (nur Signatur geprüft).

`deploy.sh` migriert eine bestehende `.env` bei jedem Lauf selbst auf das aktuelle Schema
(fehlende Variablen ergaenzen - Secrets werden neu erzeugt -, entfernte loeschen, Sicherung
als `.env.bak-<Zeitstempel>`, siehe `scripts/lib/env_migrate.sh`). Beim Update von 1.0.x auf
1.1.0 sind keine weiteren manuellen Schritte noetig; Details und der Umgang mit Konten in
mehreren Mandanten (`HOCX_SINGLE_TENANT_RESOLUTION=auto`) stehen im CHANGELOG unter
"Update von 1.0.x auf 1.1.0". Bricht die Migration `0078` ab, ist nichts veraendert: die
alte Version laeuft weiter, Ursache beheben und `deploy.sh` erneut starten.

### Migrationsdienst `migrate` (ab 1.9.1)

Datenbankmigrationen laufen in einem eigenen, kurzlebigen Dienst `migrate` (gleiches, signiertes
Backend-Image, `HOCX_PROCESS_KIND=migrate`, Compose-Profil `tools`). Nur er bekommt die Owner-URL
(`.secrets/database_url`) und die Passwörter der Laufzeitrollen (`app_db_password`,
`abgabebox_db_password`, `photo_worker_db_password`, `geo_db_password`), die die Migrationen
0001/0067/0260 beim Anlegen der Rollen setzen. `backend`, `job-worker`, `document-worker`,
`storage-worker` und alle anderen Dauerdienste arbeiten nur mit ihrer eingeschränkten Rolle
(`hocx_app` usw.). Einzige Ausnahme: der `backup-worker` behält die Owner-URL für `pg_dump` und
Restore, aber keine Rollenpasswörter (Security-Audit 2026-11-28, A-01/F-01/D-03, Massnahme M1;
`scripts/tests/test_release_config.sh` schlägt fehl, wenn ein Dauerdienst diese Secrets bekommt).

Ablauf in `deploy.sh`: Pre-Deploy-Backup → Images ziehen und prüfen → (PostgreSQL-Upgrade,
Restore) → `db`/`redis` starten → Wartungsmodus → `run --rm --no-deps migrate alembic upgrade head`
→ erst danach `up -d` der Dauerdienste. Scheitert die Migration, bricht `deploy.sh` ab: die alte
App läuft unverändert weiter, die Wartung wird beendet. `up -d` und der automatische Rollback
starten `migrate` nie (Profil). Der Dienst hängt nur im Netz `default` (Datenbank), ohne Ports,
Traefik, S3 oder Redis, `read_only`, ohne Capabilities.

Von Hand (z. B. Stand prüfen oder nach `restore_db.sh`):

```bash
DC="docker compose -p hocx --env-file .env -f docker-compose.release.yml -f docker-compose.clamav.yml -f docker-compose.traefik.yml"
$DC run --rm --no-deps migrate alembic current
$DC run --rm --no-deps migrate                 # = alembic upgrade head
```

`verify_release.sh` liest den Stand ohne Owner-URL direkt aus `alembic_version` (psql im
`db`-Container) und vergleicht mit `alembic heads` aus dem Backend-Image. Die CLIs im Backend
(`maintenance_cli`, `seed_test_tenant.py`) laufen wie bisher als `hocx_app`, `admin_cli` seit 1.20 als `hocx_platform_admin` (eigene Rolle der Plattform-Konsole).

Ein Backend-Image **vor 1.9.1** kennt die Prozessart `migrate` nicht und verlangt
`AUTH_SECRET`/`ADMIN_AUTH_SECRET`. `deploy.sh` reicht dafür je Lauf Wegwerfwerte durch (keine
Migration nutzt sie), damit ein bewusstes Zurückgehen per `HOCX_VERSION` (Abschnitt 5) weiter
funktioniert. Wer so ein altes Image von Hand migriert, hängt
`-e AUTH_SECRET="$(openssl rand -hex 32)" -e ADMIN_AUTH_SECRET="$(openssl rand -hex 32)"` an
`run --rm` an.

**Update bestehender Installationen (z. B. 1.9.0 → 1.9.1):** keine Handarbeit. `env_migrate.sh` ergänzt
`DATA_ENCRYPTION_KEY` und `CAMERA_SERIAL_KEY` (aus `ADMIN_AUTH_SECRET` abgeleitet, Abschnitt 31),
`deploy.sh` aktualisiert zuerst seinen Code, schreibt die Secret-Dateien, migriert über `migrate` und
gleicht danach im selben Dienst die Passwörter der Laufzeitrollen ab (`python -m app.db_role_passwords
sync`). `up -d` erstellt das Backend neu, ohne die Owner-URL und ohne Rollenpasswörter. Prüfen:
`$DC exec backend ls /run/secrets` zeigt weder `database_url` noch `*_db_password`.

**Harte Prüfung im Release-Stack (1.9.1):** `docker-compose.release.yml` setzt beim Backend
`HOCX_RELEASE_STACK=true`. Sieht das Backend dort trotzdem `DATABASE_URL`, ein `*_DB_PASSWORD` oder
`POSTGRES_PASSWORD` (Umgebung, `*_FILE` oder Datei in `/run/secrets`, z. B. über ein lokales
Compose-Override), bricht der Start mit `FATAL: The backend sees migration-only secrets (…)` ab - der
Deploy rollt dann zurück. Die Quellcode-Instanz (`docker-compose.yml`, lädt per `env_file` die ganze
`.env`), CI und Tests setzen die Kennung nicht und bekommen nur eine Warnung.

**Neue Migration braucht ein neues Secret** (z. B. Passwort einer weiteren Rolle): nur beim Dienst
`migrate` verdrahten (und bei dem Dauerdienst, der die neue Rolle nutzt, nur dessen URL), nie
beim Backend. Für den Restore zusätzlich `restore_core.APP_ROLE_PASSWORD_ENV` und die `-e`-Liste von
`restore_cli` in `scripts/lib/restore_from_backup.sh` ergänzen, sonst legt `restore-full` die Rolle
nicht an. Restores und Restore-Tests des `backup-worker` migrieren ihre Zieldatenbank weiterhin
selbst (Owner-URL des backup-workers, ohne Rollenpasswörter).

### Vor dem Update auf 1.1.10: Vorab-Check Migration 0108

`0108_unified_participants` fuehrt Teilnehmer und Login-Konten zusammen und legt dabei eine
Check-Constraint (Login-Konto braucht E-Mail und Passwort) sowie einen Unique-Index auf die
kleingeschriebene Login-E-Mail an. Bestehende Daten, die das verletzen, lassen die Migration
abbrechen. Vor dem Deploy auf Prod (alter Stand laeuft noch) pruefen:

```bash
docker compose -p hocx exec -T db psql -U hocx hocx < scripts/precheck_0108.sql
```

Jede der drei Abfragen muss `(0 rows)` liefern:

| Check | Bedeutung | Bereinigen |
|---|---|---|
| `login_ohne_credentials` | Login-Konto ohne E-Mail oder Passwort | E-Mail/Passwort setzen oder Login deaktivieren |
| `email_kollision` | Login-E-Mails, die sich nur in Gross-/Kleinschreibung oder Leerzeichen unterscheiden | Ein Konto umbenennen oder zusammenfuehren |
| `teilnehmer_doppelt_verknuepft` | Mehrere Teilnehmer haengen am selben Konto | Teilnehmer zusammenfuehren, bis je Konto hoechstens einer verknuepft ist |

Am sichersten zusaetzlich: das letzte Backup in eine Wegwerf-DB einspielen und dort
`alembic upgrade head` laufen lassen. Bricht die Migration trotzdem ab, ist nichts
veraendert (eine Transaktion); die alte Version laeuft weiter.

## 5. Rollback

Schlagen Containerstart oder Smoke-Checks fehl, startet `deploy.sh` automatisch das
letzte erfolgreiche Image-Set aus `.releases/current.env`. Das Manifest enthaelt
unveraenderliche Image-Digests, nicht nur Tags. Eine bereits erfolgreiche
Datenbankmigration wird dabei bewusst nicht automatisch zurueckgerollt.

**Alte Images:** Nach einem erfolgreichen Update entfernt `deploy.sh` alte App-Images
(`ghcr.io/<namespace>/hocx-*`, `scripts/lib/image_cleanup.sh`). Es bleiben alle Images, die ein
Container verwendet, das aktuelle Release und die Images der letzten `HOCX_IMAGE_KEEP_RELEASES`
Release-Manifeste in `.releases/` (Default 3, als Shell-Variable beim Aufruf von `deploy.sh`);
`HOCX_IMAGE_CLEANUP=0` schaltet das ab. Fremde Images (postgres, redis, traefik …) werden nicht
angefasst, auch kein globales `docker image prune`. Ein Zurückgehen auf ein älteres Release zieht dessen
Images einfach neu.

Falls ein Problem erst spaeter auffaellt:

```bash
vim .env   # HOCX_VERSION auf die vorherige, bekannt gute Version zuruecksetzen
./scripts/deploy.sh prod
./scripts/verify_release.sh prod
```

Das rollt den Code zurück. Falls die Migration der neuen Version das Schema
**destruktiv** verändert hat (Spalte gelöscht, Typ geändert), reicht ein Code-Rollback
nicht - dann muss zusätzlich das vor dem Update gezogene Backup eingespielt werden, und
zwar **vor** dem Deploy der alten Version:

```bash
./scripts/restore_db.sh backups/<timestamp>-pre-vX.Y.Z.sql.gz.gpg   # bzw. .sql.gz ohne Dump-Schlüssel
vim .env   # HOCX_VERSION auf die vorherige Version (…-pre-vX.Y.Z = Stand vor dem Update auf vX.Y.Z)
./scripts/deploy.sh prod
./scripts/verify_release.sh prod
```

**Rückweg hinter das PostgreSQL-18-Update (1.2.0 → 1.1.x):** Releases bis 1.1.x betreiben
PostgreSQL 16 auf dem Volume `<projekt>_postgres_data`, ab 1.2.0 läuft PostgreSQL 18 auf
`<projekt>_postgres18_data` (Umzug durch `deploy.sh`, `scripts/lib/pg_upgrade.sh`). Der alte
Deploy-Code startet wieder auf dem alten Volume - solange es noch existiert, also mit dem Stand
unmittelbar vor dem Update; ein `restore_db.sh` vorab wirkt dann nur auf die 18er-Datenbank und
ist überflüssig. Ist das alte Volume schon gelöscht, legt PostgreSQL 16 ein leeres an: dann
**zuerst** den alten Stand deployen und **danach** den Pre-Deploy-Dump mit `restore_db.sh`
einspielen. Ein Dump von PostgreSQL 18 lässt sich in 16 meist, aber nicht garantiert einspielen;
für den Rückweg deshalb den Dump *vor* dem Update (`…-pre-v1.2.0…`) nehmen.

**Rückweg hinter das Redis-8-Update (1.6 → 1.5.x):** Ab 1.6 läuft Redis 8 (`redis:8-alpine`). Redis 8
schreibt seinen Snapshot (`dump.rdb` im anonymen `/data`-Volume des Dienstes `redis`) im RDB-Format 15,
das Redis 7 nicht lesen kann: ein Redis-7-Container auf diesem Volume bricht beim Start mit «Can't handle
RDB format version 15» ab (geprüft 2026-11-23). Der automatische Rollback von `deploy.sh` ist davon nicht
betroffen - er tauscht nur die App-Images, Redis bleibt auf der Version aus dem Deploy-Code. Wer bewusst
auf den Deploy-Code von 1.5.x zurückgeht, muss **vorher** den Redis-Dienst samt Volume entfernen
(vom Betreiber akzeptiert). Dabei geht alles verloren, was nur in Redis liegt: Login-Tickets und MFA-Flows
(wer gerade mitten in einer Anmeldung ist, beginnt neu), Domain-Bridge-Tokens, Rate-Limit- und
Sperrzähler sowie temporäre Anmeldesperren (Stufe 4/5), Kollaborations-Sperren und Präsenz im
Protokoll-Editor, der Cache der Leak-Prüfung und Überlast-Markierungen. Angemeldete Sessions (signiertes
Cookie + Session-Register in PostgreSQL) und die Job-Warteschlange (PostgreSQL) bleiben erhalten:

```bash
docker compose --env-file .env -f docker-compose.release.yml rm -s -f -v redis   # -v: anonymes /data-Volume mit
./scripts/deploy.sh prod                                                          # Deploy-Code 1.5.x startet Redis 7 leer
```

Prüfen: `docker compose -f docker-compose.release.yml logs redis` zeigt «Ready to accept connections»
und keine RDB-Fehlermeldung. Ein Rollback nur der App-Images (gleicher Deploy-Code) braucht diesen Schritt nicht.

Hinweise zu Redis 8: Lizenz ist ab 8.0 wahlweise AGPLv3, RSALv2 oder SSPLv1 (Redis 7.4 war RSALv2/SSPLv1);
hocX betreibt das unveränderte offizielle Image nur intern und verteilt Redis nicht weiter. Das Image lädt
beim Start automatisch die mitgelieferten Module (Search, JSON, TimeSeries, Bloom, Vector Sets; ca. 20 MiB
RSS statt 4 MiB); hocX nutzt sie nicht. Konfiguration (`requirepass` aus dem Secret, `maxmemory` mit
`noeviction`), Standardbenutzer-ACL und RDB-Snapshots (`save 3600 1 300 100 60 10000`) verhalten sich wie
unter Redis 7.

Verschlüsselte Dumps (`.sql.gz.gpg`, siehe Abschnitt 10 «Verschlüsselung der Dumps») brauchen den
privaten Schlüssel aus der Notfallmappe: `BACKUP_DUMP_PRIVATE_KEY_PATH=/pfad/dump-private.asc` vor
den Aufruf setzen oder den Schlüssel im GPG-Schlüsselbund des Benutzers haben.

`restore_db.sh` fragt zur Bestätigung den Datenbanknamen ab, stoppt `backend`,
`abgabebox-backend` und `photo-analysis-worker`, sichert den aktuellen Stand als
`backups/<zeit>-pre-restore.sql.gz`, legt die Datenbank leer neu an und spielt den Dump mit
`ON_ERROR_STOP=1` in einer einzigen Transaktion ein. Schlägt das fehl, bleibt die Datenbank leer
und das Skript nennt den Befehl, mit dem sich die eben gezogene Sicherung zurückspielen lässt.
Die Dienste bleiben gestoppt, bis `deploy.sh` (bzw. auf der Quellcode-Instanz `docker compose up -d`)
die passende Code-Version startet; beide bringen das Schema über den Einmal-Dienst `migrate` auf den
Stand dieser Version (Abschnitt 4, «Migrationsdienst»), nie über das Backend.

**Nie** einen Dump direkt per `gunzip -c … | psql` in die laufende Datenbank pipen: Die Dumps
sind Plain-SQL ohne `--clean`; in einer bereits migrierten, gefüllten Datenbank scheitern
`CREATE`/`COPY` an vorhandenen Objekten, `psql` läuft ohne `ON_ERROR_STOP` weiter und meldet
Erfolg, obwohl ein Mischzustand entsteht.

Die Dateiablage (`storage/`) ist **nicht** Teil des Dumps (siehe Abschnitt 10; mit Borg-Backup
siehe unten). Ein Restore
setzt nur die Datenbank zurück; Dateien, die nach dem Dump hochgeladen wurden, bleiben als
verwaiste Dateien liegen, nach dem Dump gelöschte Dateien fehlen.

Mit aktivem Borg-Backup (Abschnitt 14) gibt es zusätzlich den geschützten Wiederherstellungspunkt
«Vor Update auf vX.Y.Z», der Datenbank **und** Dateien desselben Zeitpunkts enthält: System →
Backups → Wiederherstellung → «Vollständige Wiederherstellung» (zuerst die alte Version deployen,
damit das Schema passt).

**Deshalb**: bei riskanten Schema-Änderungen (Spalte umbenennen/löschen, Typ ändern)
über zwei Releases gehen statt in einem Schritt - z.B. neue Spalte hinzufügen und
befüllen in Release A, alte Spalte erst in Release B entfernen. Das hält jeden
einzelnen Schritt rückwärtskompatibel und Rollback ohne Backup-Restore möglich.

## 6. Testumgebung neu aufsetzen (falls die Test-DB mal komplett zurückgesetzt werden soll)

```bash
docker compose -p hocx-test -f docker-compose.release.yml -f docker-compose.clamav.yml \
  -f docker-compose.traefik.yml -f docker-compose.test.yml --env-file .env \
  --project-directory "$(pwd)" down -v
./scripts/deploy.sh test
./scripts/verify_release.sh test
```

`-v` löscht auch das Postgres-Volume - Test startet dann wieder mit leerer DB und
durchläuft beim nächsten Start die komplette Alembic-Historie von Anfang an.

## 7. Test-Host das erste Mal aufsetzen

1. Test-Server provisionieren, Docker + Docker Compose installieren.
2. DNS: `test.hocx.ch`, `abgabe-test.hocx.ch`, optional `docs-test.hocx.ch`
   auf die Test-Server-IP zeigen lassen.
3. Repo als root klonen: `git clone git@github.com:FrissBrot/hocX.git`.
4. Im Repo als root `./scripts/provision_deploy_user.sh test` ausfuehren. Das Skript erstellt
   `hocx-deploy`, installiert bei Debian/Ubuntu fehlende Werkzeuge (`gh`, `jq`, `curl`),
   richtet Docker-Zugriff und alle Besitz-/Runtime-Rechte ein und zeigt
   danach den erforderlichen Benutzerwechsel an. `/etc/hocx/environment` bindet den Host
   dauerhaft an `test`; Prod- und Dev-Starts werden auf diesem Host abgelehnt.
5. Mit `sudo -iu hocx-deploy` wechseln, ins Repository gehen und
   `./scripts/deploy.sh test` starten. Falls `.env` fehlt, fragt das Skript die nicht
   automatisch erzeugbaren Werte interaktiv ab, legt die Datei mit zufaelligen Secrets
   und Dateirechten 600 an und startet danach direkt die Umgebung.
6. Bei spaeteren Deploys in `.env` `HOCX_VERSION` auf den neuen Candidate-Tag setzen.
7. Nach dem ersten Deploy und nach Updates `./scripts/verify_release.sh test` ausfuehren.
   Bei erfolgreichen Checks schreibt das Skript automatisch einen maschinenlesbaren
   GitHub-Deployment-Status fuer exakt diesen Candidate-Tag. Dieser Nachweis ist die
   technische Voraussetzung fuer eine spaetere Prod-Promotion.
8. Test-Admin-Login mit `INITIAL_ADMIN_EMAIL`/`INITIAL_ADMIN_PASSWORD` pruefen, danach
   weitere Test-Admins anlegen und das Bootstrap-Passwort aendern.

Beim ersten Deploy fragt `deploy.sh` zwei getrennte Tokens verdeckt ab. Empfohlen sind:

- ein Fine-grained PAT, ausschliesslich fuer `FrissBrot/hocX`, mit `Contents: read`,
  `Actions: read` und `Deployments: read and write`;
- ein klassischer PAT mit ausschliesslich `read:packages` fuer GHCR.

Die Trennung verhindert, dass der Registry-Token auch Repository-Rechte erhaelt. Beide
werden mit Modus 600 unter `.tools/` statt in `.env` gespeichert. Das Skript prueft
Repository-, Actions-, Deployment- und GHCR-Anmeldung bei jedem Deploy erneut.

Der Status kann bei Bedarf manuell kontrolliert werden:

```bash
sudo -iu hocx-deploy
gh auth status
```

Der Fine-grained-Token liegt mit Dateirechten 600 in `.tools/github-api-token` im
Repo-Checkout des Benutzers `hocx-deploy` (siehe `scripts/lib/github.sh`) und gehoert nicht in
`.env`. Die Deployment-Schreibberechtigung kann ohne einen kuenstlichen
Testeintrag nicht vorab geprueft werden; sie wird spaetestens beim ersten erfolgreichen
`verify_release.sh test` real validiert. Scheitert dieser Eintrag, bleibt die
Prod-Promotion gesperrt.

## 8. Prod-Server das erste Mal aufsetzen (sobald der Server existiert)

1. Server provisionieren, Docker + Docker Compose installieren.
2. DNS: `hocx.ch` und `abgabe.hocx.ch` (oder analog) auf die Server-IP zeigen lassen.
3. Repo als root klonen (nur für die Compose-Dateien und `infra/traefik/` nötig, kein
   Source-Build): `git clone git@github.com:FrissBrot/hocX.git`.
4. Im Repo als root `./scripts/provision_deploy_user.sh prod` ausfuehren. Danach mit
   `sudo -iu hocx-deploy` zum dedizierten Deploy-Benutzer wechseln. Direkte
   `deploy.sh`-Aufrufe als root werden bewusst abgelehnt. Die Root-eigene Markierung
   `/etc/hocx/environment` blockiert auf diesem Host Test- und Dev-Starts.
5. Im Repo `./scripts/deploy.sh prod` starten. Falls `.env` fehlt, fragt das Skript Domains,
   Image-Version und externe Zugangsdaten interaktiv ab. Ableitbare Werte und sichere
   Zufalls-Secrets erzeugt es selbst; die neue `.env` erhaelt Dateirechte 600.
6. Das Skript zieht die in `.env` gepinnte Version und startet den
   kompletten Stack inkl. eigenem Traefik (Let's-Encrypt-Zertifikate werden beim ersten
   Start automatisch bezogen, dauert ein paar Minuten).
   Vor dem Start verifiziert es jedes Image gegen die Signatur des
   `build-test-images.yml`-Workflows. Eine fest gepinnte Cosign-Version wird bei Bedarf
   nach `.tools/` geladen und gegen die im Skript hinterlegte SHA-256-Pruefsumme geprueft;
   eine systemweite Installation ist nicht erforderlich.
7. Bootstrap-Admin-Login mit `INITIAL_ADMIN_EMAIL`/`INITIAL_ADMIN_PASSWORD` aus `.env`
   prüfen (beim ersten Login wird ein Passkey eingerichtet, Abschnitt 22), danach im
   Admin-Panel weitere Admins anlegen und das Bootstrap-Passwort ändern.

## 9. Deploy-Code kontrolliert aktualisieren

Ab 1.2.4 aktualisiert `deploy.sh` den Deploy-Code vor jedem Lauf selbst: es ruft
`update_deploy_code.sh` auf und startet sich danach mit dem neuen Stand neu (Schleifenschutz
über `HOCX_DEPLOY_CODE_UPDATED`). Beim Update auf 1.2.3 hatte sonst ein veraltetes `deploy.sh`
das neue Release ausgerollt. Scheitert das Update (kein Netz, keine GitHub-Anmeldung, lokale
Änderungen), bricht der Deploy ab und das bisherige Release läuft weiter. Bewusst mit dem
vorhandenen Code deployen:

```bash
HOCX_SKIP_DEPLOY_CODE_UPDATE=1 ./scripts/deploy.sh prod  # auf dem Testhost entsprechend: test
```

Nur den Code aktualisieren (ohne Deploy) bzw. aktualisieren und deployen geht weiterhin direkt:

```bash
cd /docker/hocX
./scripts/update_deploy_code.sh
./scripts/update_deploy_code.sh --deploy
```

Der Updater akzeptiert nur die fest hinterlegte hocX-GitHub-Remote, den Branch `main`,
einen sauberen tracked Worktree und einen reinen Fast-Forward auf den neuesten Commit von
`origin/main` mit erfolgreichem `build-test-images.yml`-Lauf. Hat der neueste Commit keinen
eigenen Build (z. B. ein reiner Changelog-Commit), nimmt er den neuesten signierten Vorgänger,
nie einen älteren Stand als den aktuellen. Vor dem
Fast-Forward lädt er den zum Commit gehoerenden CI-Nachweis, prueft dessen keyless
Cosign-Signatur gegen den festen `build-test-images.yml`-Workflow und verifiziert die
Hashes aller Deploy-Skripte, Compose-, Traefik- und Garage-Dateien. Damit reicht ein blosses
Manipulieren von Git oder `origin/main` nicht mehr aus. Hierfuer wird dieselbe einmalige
GitHub-Anmeldung wie fuer den Testnachweis benoetigt; fehlt sie, wird der Token auch hier
verdeckt abgefragt und geprueft. Der Updater nutzt denselben
exklusiven Lock wie `deploy.sh`. `.env`, Storage, Backups, `.tools` und `.releases` sind
ignoriert und werden nicht veraendert.

## 10. Backup- und Cleanup-Cronjobs

> **Ab dem Borg-Backup (Abschnitt 14) abgelöst:** Sobald `BACKUP_ENABLED=true` gesetzt ist,
> überspringen `backup_db.sh` und `backup_storage.sh` ihren Lauf, und die Jobs `backup_db`/
> `backup_storage` verschwinden aus der Job-Übersicht. Ihre Cron-Einträge dann entfernen;
> `cleanup_storage.sh` bleibt. Die Beschreibung unten gilt für Installationen ohne Borg-Backup.

Zwei eigenständige Skripte in `scripts/`, gedacht für periodische Ausführung per Cron
(zusätzlich zum automatischen Pre-Deploy-Backup, das `deploy.sh` bei jedem Update ohnehin
macht). Beide sind idempotent, loggen mit Zeitstempel nach stdout/stderr und brechen bei
Fehlern mit Exit-Code ≠ 0 ab (wichtig für Cron-Fehlerbenachrichtigung/Monitoring).

Beide Cron-Einträge laufen über `scripts/run_job.sh <jobname> <befehl>`: der Wrapper meldet
Start, Dauer und Ergebnis (inkl. der letzten Ausgabezeilen bei einem Fehler) an die Job-Übersicht
im Platform-Admin (`/admin/jobs`) und gibt den Exit-Code des Skripts unverändert zurück. Ein
fehlgeschlagener Lauf löst darüber eine ntfy-Benachrichtigung aus, ein ausbleibender Lauf (>26 h)
ebenfalls - siehe Abschnitt 12. Solange die Crons nicht eingerichtet sind, zeigt `/admin/jobs`
beide Jobs als „Nie gelaufen“ (ohne Alarm). Neue Cronjobs mit ihrem Namen in
`backend/app/core/job_registry.py` eintragen, sonst erscheinen sie nur als „Nicht registriert“
und werden bei Ausbleiben nicht gemeldet.

### `scripts/backup_db.sh`

- **Zweck**: nächtlicher Postgres-Dump, unabhängig vom Deploy-Zyklus. Nutzt denselben
  `pg_dump`-Mechanismus wie der Pre-Deploy-Backup in `deploy.sh` (`docker compose exec db
  pg_dump ... | gzip`) - ein Cron-Backup lässt sich also genauso mit
  `scripts/restore_db.sh` zurückspielen wie ein Pre-Deploy-Backup (siehe Abschnitt 5, Rollback).
- **Welche Instanz**: bestimmt `scripts/lib/stack.sh` mit explizitem Compose-Projekt und
  -Dateien (wie `deploy.sh`): Host-Markierung `prod` → Release-Stack, Projekt `hocx`;
  **keine** Markierung → Quellcode-Instanz aus `docker-compose.yml`, Projekt aus
  `HOCX_COMPOSE_PROJECT` (Default `hocx`; läuft die Instanz über `scripts/dev.sh`,
  `HOCX_COMPOSE_PROJECT=hocx-dev` in `.env` oder in der Cron-Zeile setzen, dann wird auch
  `docker-compose.dev.yml` geladen). Auf einem `test`-Host lehnt das Skript ab (nur Demo-Daten).
  `run_job.sh` und `restore_db.sh` verwenden dieselbe Zuordnung.
- **Braucht**: keine Argumente (`.env` im Repo-Root muss `POSTGRES_USER`/`POSTGRES_DB`
  enthalten; der `db`-Container muss laufen, sonst bricht das Skript kontrolliert ab).
- **Env-Var**: `RETENTION_DAYS` (Default 14) - Cron-Dumps, die älter sind, werden nach jedem
  Lauf automatisch gelöscht. Pre-Deploy-Dumps rotiert `deploy.sh` selbst: die neuesten
  `PRE_DEPLOY_BACKUP_KEEP` (Default 10, als Shell-Variable beim Aufruf von `deploy.sh`) bleiben.
- **Schreibt nach**: `backups/<timestamp>-cron.sql.gz.gpg` (verschlüsselt) bzw. ohne Schlüssel
  `…-cron.sql.gz` (derselbe Ordner wie die Pre-Deploy-Backups, gut unterscheidbar am
  `-cron`-Suffix).
- **Offsite**: Ist `OFFSITE_BACKUP_REMOTE` gesetzt, endet der Lauf mit Exit ≠ 0, wenn die
  rclone-Kopie fehlschlägt oder `rclone` fehlt (das lokale Backup ist dann trotzdem
  geschrieben). `run_job.sh` meldet den Lauf damit als Fehler statt als Erfolg. Ein
  **unverschlüsselter** Dump geht nur auf ein rclone-Remote vom Typ `crypt`, sonst bricht der Lauf
  ab. Nach jeder Kopie löscht das Skript Offsite-Dumps, die älter als `OFFSITE_RETENTION_DAYS`
  (Default = `RETENTION_DAYS`) sind - früher blieben sie unbegrenzt liegen.

#### Verschlüsselung der Dumps (Datenschutz-Audit PRIV-009)

`deploy.sh` (Pre-Deploy), `backup_db.sh` (Cron) und `restore_db.sh` (Sicherung vor dem Restore)
verschlüsseln Dumps mit einem **öffentlichen** GPG-Schlüssel. Auf dem Server liegt nur dieser; den
privaten Schlüssel gibt es nur in der Notfallmappe. Wer die Dumps kopiert (Fehlkonfiguration,
Offsite-Speicher, Hardware-Tausch), kann sie damit nicht lesen. Einmalig auf einem Admin-Rechner
**ausserhalb** des Servers:

```bash
export GNUPGHOME="$(mktemp -d)"
gpg --batch --passphrase '' --pinentry-mode loopback \
  --quick-gen-key "hocx dumps <ops@example.invalid>" future-default default never
gpg --armor --export > dump-public.asc                      # auf den Server
gpg --armor --export-secret-keys > dump-private.asc         # nur in die Notfallmappe
```

`future-default` erzeugt den nötigen Verschlüsselungs-Unterschlüssel (`ed25519` allein reicht
nicht). Auf dem Server `dump-public.asc` nach `~/.hocx-backup/dump-public.asc` legen (oder
`BACKUP_DUMP_PUBLIC_KEY_PATH` in `.env`). Fehlt der Schlüssel, schreiben die Skripte wie bisher
`.sql.gz` und warnen; `HOCX_REQUIRE_DUMP_ENCRYPTION=true` macht ihn zur Pflicht.

Pre-Deploy-Dumps bleiben höchstens `PRE_DEPLOY_BACKUP_MAX_DAYS` Tage (Default 30, Shell-Variable
beim Aufruf von `deploy.sh`), der neueste immer.
- **Empfohlener Cron-Zeitplan**: täglich 03:15 Uhr, mit Logdatei im selben `backups/`-Ordner
  (Pfade an den Checkout anpassen; auf einer über `dev.sh` betriebenen Instanz
  `HOCX_COMPOSE_PROJECT=hocx-dev` voranstellen):
  ```
  15 3 * * * /docker/hocX/scripts/run_job.sh backup_db /docker/hocX/scripts/backup_db.sh >> /docker/hocX/backups/backup_db.log 2>&1
  ```
- **Restore eines Dumps (`scripts/restore_db.sh`) und Datenschutz:** Der Dump kennt keine
  Löschungen nach seiner Erstellung. Vor der Freigabe das Löschjournal anwenden (Abschnitt 15,
  «Löschjournal»); das Skript weist am Ende darauf hin.
- **Dateiablage (Audit MAIN-OPS-006):** Der Dump enthält nur die Datenbank. Uploads,
  Abgabebox-Dateien, Vorlagen und Mandanten-Importe/-Klone sichert das Borg-Backup
  (Abschnitt 14) zusammen mit der Datenbank; ohne Borg das Objekt-Backup `backup_storage`
  (Abschnitt 13). Umfang und Ausnahmen: `docs-site/docs/technik/backup/architektur.md`,
  Abschnitt «Umfang der Sicherung».
- **Manuell testen**: `./scripts/backup_db.sh` direkt im Repo-Root ausführen und danach
  `ls -lh backups/` prüfen.
- **⚠️ Gilt nur für das alte Dump-Skript ohne Borg:** Externe Sicherungen sind über das
  Borg-Backup vorgesehen (Abschnitt 15; Nachweis des Produktionslaufs offen, Register H-05); der
  folgende Hinweis beschreibt den Stand ohne Borg.
  **Offenes Risiko: kein Offsite-Backup aktiv (Audit I5, 2026-08-16).** `backups/`
  liegt auf derselben Partition wie das Docker-Volume der Live-DB (`postgres18_data`) -
  bei Festplatten- oder Hostausfall sind Live-Daten und alle lokalen Backups gleichzeitig
  weg. Das Skript unterstützt seit diesem Fund einen optionalen rclone-Sync (siehe
  Kommentar am Ende von `backup_db.sh`): `OFFSITE_BACKUP_REMOTE` in `.env` setzen (z.B.
  `s3:mein-bucket/hocx-backups`) und `rclone` installieren + konfigurieren
  (`rclone config`, siehe [rclone.org/docs](https://rclone.org/docs/#configure)) - ohne
  das bleibt der Sync ein No-op und dieses Risiko besteht weiter. **Noch nicht
  eingerichtet** - eine bewusste Entscheidung dazu (welcher Anbieter, wer die Kosten
  trägt) steht noch aus.

### `scripts/cleanup_storage.sh`

- **Zweck**: räumt ausschließlich `storage/exports/` (generierte PDF-Exportdateien)
  nach Alter auf. Bewusst **nicht** angefasst werden `storage/tenant_imports`,
  `storage/tenant_clones` und `storage/abgabebox-uploads` - das sind laut Code- und
  Live-DB-Prüfung permanente Speicherorte für echte Mandantendaten, keine Temp-Dateien
  (Details dazu direkt im Skript-Kommentar).
- **Braucht**: keine Pflicht-Argumente. Optionales `--dry-run` zeigt nur an, was gelöscht
  würde, ohne etwas zu löschen.
- **Env-Var**: `RETENTION_DAYS` (Default 30).
- **Schreibt/löscht**: Dateien älter als `RETENTION_DAYS` Tage unter `storage/exports/`
  (außer `.gitkeep`) sowie danach leer gewordene Unterverzeichnisse; Ausgabe geht nach
  stdout/stderr (kein eigenes Logfile im Skript, daher beim Cron-Eintrag umleiten).
- **Empfohlener Cron-Zeitplan**: täglich 03:45 Uhr, also nach `backup_db.sh`, damit ein
  Backup immer vor einer Cleanup-Runde derselben Nacht liegt:
  ```
  45 3 * * * /docker/hocX/scripts/run_job.sh cleanup_storage /docker/hocX/scripts/cleanup_storage.sh >> /docker/hocX/backups/cleanup_storage.log 2>&1
  ```
- **Manuell testen**: erst `./scripts/cleanup_storage.sh --dry-run` (zeigt betroffene
  Dateien, löscht nichts), danach bei Bedarf ohne Flag fuer den echten Lauf.

## 11. hocx.example.com ist faktisches Prod, nicht lokales Dev

Die Tabelle in Abschnitt "Drei Umgebungen" oben führt `hocx.example.com` als "Dev" -
das beschreibt korrekt, *wie* die Umgebung technisch betrieben wird (lokaler Build aus
Source, kein GHCR-Image, kein `HOCX_VERSION`-Pinning), sagt aber nichts darüber aus, *wer*
davon abhängt. In Wirklichkeit laufen dort echte Mandanten mit echten Daten - die Instanz
wird faktisch wie Prod genutzt, auch wenn sie technisch wie Dev aufgesetzt ist. Ein
Update dort ohne Vorsicht (kein vorheriges Backup, kein Health-Check danach) ist damit
ein echtes Ausfallrisiko für echte Nutzer, nicht nur für einen Wegwerf-Testaccount.

Das echte **lokale** Entwickeln ist davon inzwischen bewusst getrennt: dafür ist der
Overlay `docker-compose.dev.yml` gedacht (siehe Abschnitt oben), nicht die Server-Instanz
`hocx.example.com`.

**Deshalb gilt für jedes Update von hocx.example.com** (der lokale Source-Build-Mechanismus
selbst bleibt unverändert - das ist eine bewusste, hier nicht revidierte Entscheidung,
keine Pipeline-Umstellung auf GHCR-Images ist im Rahmen dieses Punkts vorgesehen):

1. **Vor jedem Update**: Backup ziehen, unabhängig vom nächtlichen Cron-Lauf aus
   Abschnitt 10 - `./scripts/backup_db.sh` im Repo-Root ausführen und den Erfolg
   (neue Datei unter `backups/`) prüfen, bevor der Code aktualisiert wird. Der Host hat
   keine Markierung in `/etc/hocx/environment`; das Skript sichert deshalb das Compose-Projekt
   aus `HOCX_COMPOSE_PROJECT` (Default `hocx`). Läuft die Instanz über `scripts/dev.sh`
   (Projekt `hocx-dev`), `HOCX_COMPOSE_PROJECT=hocx-dev ./scripts/backup_db.sh` verwenden.
2. **Update durchführen**: `git pull` + `docker compose up -d --build` (Alembic migriert
   die DB dabei automatisch, wie bei den anderen Umgebungen auch).
3. **Nach dem Update verifizieren** (analog zur Test-Verifikation in Abschnitt 2, mit
   einem Wegwerf-Testaccount, danach wieder löschen):
   - https://hocx.example.com/login erreichbar, Branding lädt korrekt
   - Login funktioniert, mindestens eine Tabellen-Seite lädt Daten
   - `docker compose logs backend --tail=50` zeigt keine Fehler, insbesondere keine
     Alembic-Fehler beim Start
4. **Bei Problemen**: Rollback wie in Abschnitt 5 beschrieben (`scripts/restore_db.sh`), mit
   dem in Schritt 1 frisch gezogenen Backup statt eines älteren Cron-Backups.

## 12. Monitoring und Benachrichtigungen

Im Platform-Admin unter **System**:

- **Systemstatus** (`/admin/system`): Container (Status, Healthcheck, Neustarts, CPU/RAM,
  Version) und Dienste (Postgres, Redis, ClamAV inkl. Signaturalter, Speicherplatz,
  Fehlerrate, Rückstand der Virenprüfung, Bildanalyse-Warteschlange, öffentliche
  Prüfseite der Dokumente), offene Probleme und
  die letzten Ereignisse. Gesammelt alle 30 s vom Loop `system_monitor` im Backend
  (`app/services/system_health_service.py`, Schwellwerte dort oben).
- **Jobs** (`/admin/jobs`): alle Hintergrund-Loops, der Bildanalyse-Worker und die
  Host-Cronjobs aus Abschnitt 10.
- **Benachrichtigungen** (`/admin/notifications`): ntfy-Konfiguration und das Status-Token
  für Uptime Kuma.

### Container-Übersicht: docker-socket-proxy

Das Backend liest Container-Daten über den Dienst `docker-socket-proxy`
(`lscr.io/linuxserver/socket-proxy`, per Digest gepinnt) - nur GET auf `/containers`,
`/_ping`, `/version`; alles andere beantwortet der Proxy mit 403. Er hängt allein mit dem
Backend im internen Netz `docker-api`, damit die öffentlich erreichbaren Dienste die
Docker-API (und darüber die Umgebungsvariablen aller Container) nicht erreichen. Das Backend
hat deshalb mehrere Netze; das Label `traefik.docker.network=${COMPOSE_PROJECT_NAME}_edge`
sorgt dafür, dass Traefik die richtige Backend-IP nimmt. Nach dem ersten Deploy mit diesem
Stand ist `docker compose up -d` nötig (neuer Dienst + Netz), nicht nur ein Neustart.

Ohne `DOCKER_API_URL` zeigt die Seite „Container-Übersicht nicht eingerichtet“; alle übrigen
Prüfungen laufen trotzdem.

### ntfy einrichten

1. `/admin/notifications` öffnen, Server-URL (z. B. `https://ntfy.example.com`), Topic und
   - falls der Server Zugriffsschutz hat - ein Access Token (`tk_…`) oder `benutzer:passwort`
   eintragen. Optional die Adresse des Admin-Portals, dann öffnet ein Tipp auf die Nachricht
   direkt die passende Seite.
2. Speichern, dann **Testnachricht senden**. Fehler (falsche URL, 401/403) erscheinen direkt
   auf der Seite.

Gemeldet wird:

| Ereignis | Priorität |
|---|---|
| Neues Problem, erst nach 90 s Bestand (Deploys lösen so keinen Alarm aus) | 3 (Warnung) / 4 (kritisch) |
| Problem verschärft sich (Warnung → kritisch) | 4 |
| Problem weiterhin offen (Erinnerung, Standard alle 6 h, 0 = aus) | wie das Problem |
| Problem behoben | 2 |
| Container neu gestartet (gleicher Container, neuer Start; ein Deploy zählt nicht) | 3 |

Mehr als fünf Meldungen auf einmal gehen als eine Sammelnachricht raus. Der Token liegt
verschlüsselt in `platform_notification_settings` (Schlüssel `DATA_ENCRYPTION_KEY`, seit 1.9.1; bis
1.9.0 aus `ADMIN_AUTH_SECRET` abgeleitet). Eine Rotation folgt Abschnitt 31 («Secrets rotieren»);
die Token müssen dafür nicht neu gesetzt werden.

### Uptime Kuma (Überwachung von aussen)

Fällt das Backend oder der ganze Host aus, kann es selbst nichts mehr melden. Dafür:

1. In `/admin/notifications` unter „Überwachung von aussen“ ein Token erzeugen und die
   angezeigte URL kopieren (`https://<TRAEFIK_DOMAIN>/api/system-status/summary?token=…`).
2. In Uptime Kuma einen Monitor vom Typ **HTTP(s)** mit dieser URL anlegen, akzeptierte
   Statuscodes `200-299`, Intervall z. B. 60 s, Benachrichtigung über denselben ntfy-Server.
   Besser das Token nicht in der URL, sondern als Header mitgeben (Uptime Kuma: «Headers»
   `{"Authorization": "Bearer <token>"}`, URL dann ohne `?token=`) - Query-Parameter landen in
   Proxy-Logs und im Verlauf des Monitors (Security-Audit D-06). Beide Wege funktionieren.

Der Endpunkt antwortet `200` (`status` = `ok` oder `warning`) bzw. `503` bei einem offenen
kritischen Problem oder wenn der Systemstatus älter als 3 Minuten ist (`status` = `critical`
/ `stale`). Die Antwort enthält nur Zähler. Wer auch bei Warnungen alarmiert werden will:
Monitor-Typ **HTTP(s) - Keyword** mit dem Keyword `"warnings":0`.

Ist die Landing Page aktiv (`TRAEFIK_WEBSITE_DOMAIN` gesetzt), einen zweiten Monitor anlegen:
Typ **HTTP(s)** auf `https://<TRAEFIK_WEBSITE_DOMAIN>/`, akzeptierte Statuscodes `200-299`,
**Zertifikatsablauf-Benachrichtigung** aktivieren. Die Website läuft im `frontend`-Container
mit; der Systemstatus sieht deshalb nur den Container, nicht ein falsches Routing, fehlendes
DNS oder ein abgelaufenes Zertifikat der Website-Domain.

### Alarmkanal überwachen (Check `alert_channel`, 1.9.1)

Der Kanal selbst wird überwacht (Security-Audit D-02), sichtbar im Systemstatus und über den
Statusendpunkt - also auch, wenn ntfy ausfällt:

| Zustand | Status |
|---|---|
| ntfy nimmt Meldungen seit über 30 min nicht an (`system_health_event.notified_at` leer) | kritisch, Statusendpunkt `503` |
| letzter Versand an ntfy gescheitert (auch das Lebenszeichen) | Warnung |
| ntfy nicht eingerichtet bzw. ausgeschaltet (nur `HOCX_ENVIRONMENT=production`) | Warnung |
| Statusendpunkt wurde schon abgefragt, aber seit über `ALERT_STATUS_POLL_MAX_MINUTES` (15) min nicht mehr - Uptime Kuma aus oder mit altem Token | Warnung |

Ein Token, das nie abgefragt wurde, gilt als «keine Überwachung von aussen» (kein Problem).
**Lebenszeichen:** War der Kanal `ALERT_HEARTBEAT_DAYS` (Standard 7, `0` = aus) Tage still, sendet
hocX eine Nachricht mit Priorität 2 «Lebenszeichen der Überwachung». Bleibt sie am Handy aus,
ist der Kanal kaputt, obwohl ntfy den Versand angenommen hat (Topic/Abo prüfen). Das gilt nur für
einen Kanal, der schon einmal zugestellt hat (Testnachricht beim Einrichten).

### Speicher und OOM (1.10.2)

Jeder Container hat ein festes `mem_limit`; wird es überschritten, beendet der Kernel einen Prozess im
Container (cgroup-OOM, `dmesg`: «Memory cgroup out of memory: Killed process …»). Bei Postgres heisst
das «client backend terminated by signal 9», danach kurz «recovery mode» (Fehler in der App, z. B.
fehlende Galerie-Vorschaubilder).

- **Erkennen:** Systemstatus/ntfy warnt ab 85 % des Limits (ohne Page-Cache, Spalte «davon Cache»),
  kritisch ab 95 %, und meldet einen OOM-Kill. Schwellen per `CONTAINER_MEMORY_WARNING_RATIO` /
  `CONTAINER_MEMORY_CRITICAL_RATIO` in der `.env`. Auf dem Host: `dmesg -T | grep -i "out of memory"`,
  `docker stats --no-stream`.
- **Datenbank:** `DB_MEM_LIMIT` (Standard `3g`) und dazu passend `DB_SHARED_BUFFERS` (~25 %, Standard
  `768MB`), `DB_EFFECTIVE_CACHE_SIZE` (~70 %, Standard `2GB`), `DB_WORK_MEM` (Standard `16MB`) – immer
  gemeinsam ändern, danach `scripts/deploy.sh`. `work_mem` gilt je Sortier-/Hash-Knoten und Verbindung;
  das Verbindungsbudget aller Pools (≈95 bei `max_connections=150`) prüft `scripts/tests/test_release_config.sh`.
- **Claude-Connector:** 768m (1.14; bis 1.13 1280m) - Bilder dekodiert der parser-worker, im Connector liegen je
  Bildplatz nur Original und Ergebnis.
- **Parser-Dienst** (`parser-worker`): 1536m (1.15; 1.14: 768m, dort vom cgroup-OOM beendet). Im Leerlauf ~30-120 MB,
  Kindprozesse starten bei Bedarf und enden nach 2 Minuten ohne Auftrag. Gemessen (1.15, je Kindprozess über dem
  Grundbedarf von ~90 MB): 48-MP-JPEG pHash ~370 MB, 80-MP-PNG ~620 MB, 49-MP-PNG mit Alphakanal ~750 MB. Plätze,
  Speicherbudget und Adressraum je Kind leitet der Dienst aus dem Limit ab. Abschnitt 44.
- **media-worker:** 1536m. Spitze beim Umwandeln eines 4K-HDR-Videos (iPhone) ~1.0 GB in ffmpeg (1.14: ~1.3 GB,
  Warnung «almost out of memory»), dazu der Worker selbst ~150 MB.
- **Host-RAM:** Die Limits sind bewusst überbucht (Summe aller Dienste rund 25 GB); im Normalbetrieb
  belegt der Stack deutlich weniger (Prod 2.12.2026: rund 4–5 GB). Empfohlen sind 16 GB Host-RAM; die DB
  braucht seit 1.10.2 bis zu 3 GB. Ohne Swap darf die tatsächliche Belegung den freien Host-RAM nie
  erreichen – bei wenig freiem RAM zuerst die grössten Verbraucher prüfen (backend, db, clamav), nicht
  pauschal Limits erhöhen.

### Wenn etwas nicht stimmt

- „Systemstatus veraltet“: Backend-Logs auf `Background-Loop system_monitor` prüfen;
  `/admin/jobs` zeigt den letzten Lauf und Fehler des Loops `system_monitor`.
- „Container-Status nicht verfügbar“: `docker compose ps docker-socket-proxy`, Logs des
  Proxys; läuft das Backend im Netz `docker-api`?
- Virensignaturen veraltet: Logs des `clamav`-Containers (freshclam) prüfen.
- **ntfy fällt aus**: Alarme gehen nicht verloren. Ein Ereignis gilt erst als gemeldet, wenn ntfy
  es angenommen hat (`system_health_event.notified_at`); bis dahin sendet der Loop
  `system_monitor` es bei jedem Lauf erneut, höchstens 24 Stunden lang. Der letzte Sendefehler
  steht unter `/admin/notifications`, im Fehlerprotokoll nur beim ersten Auftreten. Solange ntfy
  weg ist, `/admin/system` direkt ansehen (oder Uptime Kuma). Ist ntfy ausgeschaltet, werden
  Ereignisse der letzten 24 Stunden nach dem Einschalten nachgeliefert.
- **„Prüfung … schlägt fehl“** (Grund `check_failed`): Eine reine DB-Prüfung des Systemstatus
  wirft seit mindestens 15 Minuten eine Exception, meist nach einer Migration. Details im
  Fehlerprotokoll (`/admin/error-logs`), dort steht der Traceback.

## 13. Öffentliche Prüfseite (Echtheit von PDFs)

hocX signiert keine PDFs. Jedes erzeugte PDF wird mit seinem SHA-256 im Dokumentenregister
erfasst; die öffentliche Prüfseite `https://<TRAEFIK_ABGABEBOX_DOMAIN>/verify` (Abgabebox)
vergleicht den im Browser berechneten Hash einer Datei mit dem Register. Es gibt keine
Zertifikate und keine Schlüssel zu verwalten.

### Konfiguration

- `DOCUMENT_VERIFY_BASE_URL` (optional): Prüf-URL, die in jedem PDF steht (Fusszeile, QR-Code,
  XMP). Leer = `ABGABEBOX_BASE_URL` + `/verify`. Bewusst die Plattform-Domain, nicht eine
  Mandanten-Domain - gedruckte Links müssen stabil bleiben. Nach einer Änderung tragen nur neue
  PDFs die neue Adresse; alte Links funktionieren nur, solange die alte Domain auf die Abgabebox
  zeigt.
- Traefik: Router `abgabebox-verify` (30 Anfragen/min, Burst 10, Body 4 KiB) ist Teil der
  Compose-Labels bzw. der generierten Mandanten-Domain-Router; nichts einzurichten.
- Die Abgabebox-Rolle `hocx_abgabebox` darf nur die Funktion `verify_document` ausführen
  (Migration 0117), nicht das Register lesen.

### Systemcheck

`/admin/system` → «Öffentliche Prüfseite»: das Backend fragt den Endpoint intern
(`ABGABEBOX_INTERNAL_URL`, Standard `http://abgabebox-backend:8000`) mit einem Hash ohne Treffer
ab und erwartet `{"found": false}`. Kritisch heisst: `abgabebox-backend` nicht erreichbar oder die
Funktion/Rechte fehlen (Migration 0117 gelaufen? `docker compose logs abgabebox-backend`).

### Organisationen verifizieren (Plattform-Admin)

1. Mandanten-Admins beantragen die Verifizierung unter Dokumente → Echtheitsprüfung.
2. Offene Anträge: Admin-Panel → **Verifizierungen** (oder Mandant öffnen → Tab «Verifizierung»).
3. Identität prüfen, z. B. Handelsregister/UID-Register, Statuten, Website mit Impressum, Rückruf
   an eine unabhängig gefundene Nummer. Erst dann **Bestätigen** und in der Notiz festhalten, wie
   geprüft wurde. Ablehnen nur mit Begründung (der Mandant sieht sie).
4. Bei Missbrauch: **Verifizierung entziehen** (sofort wirksam auf der Prüfseite).

Eine Namensänderung des Mandanten hebt die Verifizierung automatisch auf (auch durch einen
Plattform-Admin). Alle Schritte stehen im Audit-Log (`identity_verification.*`,
`admin.identity_verification_*`).

### hocX Nonprofit prüfen (Plattform-Admin, 1.13)

Einrichten (einmalig): Nonprofit-Pläne im Admin-Panel → **Preise** anlegen bzw. bestehende Pläne
mit **Nur für zugelassene Nonprofit-Organisationen** kennzeichnen (oder per Katalog-Import, Feld
`nonprofit_only: true`). Preise, Limits und Module stehen nur im Katalog; die Website zeigt
gekennzeichnete Pläne getrennt auf `/nonprofit` und nicht mehr bei den kommerziellen Preisen.
`is_bookable` steuert weiterhin Sichtbarkeit und «Neuer Mandant»; ein Nonprofit-Plan ist für
nicht zugelassene Mandanten auf keinem Weg buchbar (Einzelwechsel, Sammelaktion, Neuer Mandant,
Mandanten-Import setzt ihn auf «ohne Plan»).

Prüfen:

1. Mandanten-Admins beantragen unter Einstellungen → Abo & Nutzung → **Nonprofit**. Offene Anträge:
   Admin-Panel → Mandanten → **Nonprofit** (Zähler in Navigation, Glocke und Übersicht) oder Mandant
   öffnen → Tab «Verifizierung».
2. **Angaben** öffnen: Form, Zweck, Beitrag, Bereiche, Kontaktperson, Website, Nachweis sowie der
   aktuelle Verifizierungsstatus und das Abo. Kriterien wie auf der Website: ideeller Zweck, keine
   Gewinnausschüttung, Vorstand/Leitung überwiegend ehrenamtlich, gesellschaftlicher Nutzen; nicht
   berechtigt sind Unternehmen, Verbände der Wirtschaft, öffentlich-rechtliche Stellen, überwiegend
   bezahlte Geschäftsführung, Parteien. Website/Nachweis nur als Text – Links nicht blind öffnen;
   bei Unklarheit Rückruf an eine unabhängig gefundene Nummer. Eine J+S-Organisation (Lagersport/
   Trekking) gilt als Nachweis.
3. **Genehmigen** (nur owner): setzt Zulassung und – falls noch nicht vorhanden – die Verifizierung
   in einer Transaktion (geprüfter Name wird mitgeschickt; hat der Mandant inzwischen umbenannt,
   wird abgelehnt). Danach ist der Name nur über den Support änderbar (1.12). Es wird **kein** Abo
   gebucht und es gibt keinen Self-Service: der Betreiber meldet sich bei der Organisation und stellt
   das Nonprofit-Abo nach Absprache wie jeden Planwechsel im Tab «Abo» um. **Ablehnen** nur mit Begründung (der Mandant sieht sie), Verifizierung
   bleibt unverändert.
4. **Zulassung entziehen** (Tab «Verifizierung», Begründung Pflicht) bzw. Entzug der Verifizierung:
   kein neues Nonprofit-Abo mehr möglich. Ein laufendes Nonprofit-Abo läuft bis zum Ende der bereits
   abgerechneten Periode; danach erzeugt der Cashflow keine neue Forderung (keine Verlängerung). Der
   Mandant erscheint als «Nonprofit umbuchen» (Status, Preise → Umbuchen, Übersicht «umbuchen»,
   Hinweis auf der Nonprofit-Seite). Mit der Organisation ein reguläres Abo vereinbaren und im Tab
   «Abo» umbuchen – es wird nichts automatisch umgebucht oder gelöscht.

5. **Entzug der Verifizierung** (Tab «Verifizierung») entzieht eine Nonprofit-Zulassung automatisch
   mit (Grund «Verifizierung entzogen»). Eine spätere erneute Verifizierung stellt sie **nicht**
   wieder her – die Organisation stellt einen neuen Antrag.
6. **Nur lesen nach Entzug** (Job `nonprofit_lifecycle`, täglich, Lock 202600721, unter Jobs von
   Hand auslösbar): Mandant auf Nonprofit-Plan ohne Berechtigung, bezahlte Periode vorbei (Ende der
   letzten Forderung, frühestens der Entzugstag) → Features des Plans mit `downgrade: read_only`
   werden «nur lesen» (Domains/Claude-Zugriff bleiben, Daten bleiben). Meldung per Mail an alle
   aktiven Owner (Plattform-Mail, ersatzweise ntfy) und in der Glocke; die Organisations-Admins
   bekommen eine Pflichtmitteilung (App + Mail). Auflösen: im Tab «Abo» ein anderes Abo buchen
   (Pflege des bestehenden Nonprofit-Abos lässt «nur lesen» stehen). Nonprofit › Zur Kenntnis listet
   betroffene Mandanten.
7. **Bestätigung alle 2 Jahre**: Gültig bis Genehmigung bzw. letzte Bestätigung + 24 Monate. 30 Tage
   vorher Erinnerung an die Organisations-Admins; ihre Bestätigung verlängert sofort und erscheint
   unter Nonprofit › **Zur Kenntnis** (geänderte Angaben markiert) → lesen, bei Zweifeln entziehen,
   sonst **Zur Kenntnis genommen**. Abgelaufen ohne Bestätigung: Mail an die Owner, Eintrag unter
   Zur Kenntnis, **keine Sperre** – **Um 2 Jahre verlängern** (z. B. nach telefonischer Rückfrage)
   oder **Zulassung entziehen**. Bestätigt die Organisation erst **nach Ablauf**, verlängert das nicht
   mehr selbst (Migration 0722): die Zeile heisst **Antrag auf Verlängerung** (statt «abgelaufen»),
   Angaben prüfen, dann **Um 2 Jahre verlängern** oder **Zulassung entziehen** – beides erledigt den
   Antrag; «Zur Kenntnis genommen» gibt es dafür nicht.

Audit-Log: `nonprofit.requested`, `nonprofit.withdrawn`, `admin.nonprofit_approved` (mit
`verified_with_approval`), `admin.nonprofit_rejected`, `admin.nonprofit_revoked` (`reason`: `admin`
bzw. `verification_revoked`), `nonprofit.confirmed`, `nonprofit.renewal_requested` (nach Ablauf),
`admin.nonprofit_confirmation_acknowledged`,
`admin.nonprofit_extended`, `nonprofit.lapsed_read_only`, bei Genehmigung
ohne vorherige Verifizierung zusätzlich `admin.identity_verification_approved`. Mandanten-Export/
-Import und Kopien übernehmen Zulassung und Verifizierung nie.

### Nach dem Update auf die Dokument-Engine / das Document Studio

Migration `0115` übernimmt die alten Dokumentvorlagen, `0118_document_studio` macht daraus
Brand-Profile (Hausstile → Profile, Rezepte → Vorlagen, Hausstil-Wahl der Protokollvorlagen →
Zuweisungen) und entfernt die alten Tabellen. Beides läuft beim Deploy automatisch. Vorher ein
frisches Backup ziehen: `0115` ist nicht umkehrbar, der Downgrade von `0118` stellt nur die
Struktur wieder her.

Danach die nicht mehr benutzten Vorlagen-Dateien entfernen (erst mit `--dry-run` ansehen):

```bash
./scripts/cleanup-legacy-document-templates.sh --dry-run "${HOCX_STORAGE_PATH:-./storage}"
./scripts/cleanup-legacy-document-templates.sh "${HOCX_STORAGE_PATH:-./storage}"
```

Hochgeladene Logos, Fussbilder und Schriften bleiben erhalten. Bestehende Dateien bleiben unter
`document_style_assets/` liegen (der Pfad steht in der Datenbank), neue Uploads landen unter
`document_assets/`. Beide Verzeichnisse gehören ins Backup.

Kontrolle nach dem Deploy:

1. Backend-Log: `ensure_document_studio` gleicht beim Start die mitgelieferten Vorlagen ab
   (keine Fehler im Admin-Fehlerlog).
2. Als Mandanten-Admin **Dokumente → Vorlagen** öffnen: alle Dokumenttypen haben Vorlagen mit
   Vorschaubild. **Corporate Design** zeigt mindestens ein Standardprofil.
3. Ein Protokoll exportieren (Export-Dialog, PDF erstellen) und auf `/verify` prüfen: «Original».

Ändert sich nach einem Update die Gestaltung einer mitgelieferten Vorlage, entsteht beim Start
eine neue Revision. Bestehende Exporte behalten ihre Revision (`document_export.template_revision_id`).

## 14. Dateispeicher (S3) und Wartung

Ausführlich: `docs-site/docs/technik/storage/` (Architektur, Betrieb, lokales S3, Migrationen,
Wartungsmodus, Backup & Recovery).

hocX speichert Dateien nur noch in S3; eine Neuinstallation startet direkt auf dem lokalen S3
(Garage). `deploy.sh` ergänzt die nötigen Secrets in `.env` und startet `local-s3`,
`storage-init` und `storage-worker`.

**Update auf 1.2.3 (S3-only)**: Voraussetzung ist eine abgeschlossene Erstmigration auf S3 und
keine offene Storage-Migration, sonst bricht `deploy.sh` mit «Upgrade gesperrt» ab (das bisherige
Release läuft weiter). Liegt der alte Dateisystem-Bestand noch in der Rückfallfrist, fragt
`deploy.sh` «Rückfallfrist jetzt beenden und den Dateisystem-Bestand bereinigen? [j/N]»
(nicht interaktiv: `HOCX_SKIP_STORAGE_FALLBACK=1`) und wartet, bis der `storage-worker` des
bisherigen Releases bereinigt hat (`HOCX_STORAGE_PURGE_TIMEOUT`, Default 3600 s). Bereinigt werden
nur Dateien, deren Kopie die Erstmigration verifiziert hat. Danach gibt es keinen Weg zurück auf
das Dateisystem; Backups von vor der S3-Migration lassen sich nur mit 1.2.2 wiederherstellen.
Details: `docs-site/docs/technik/storage/migration.md`, Abschnitt «Upgrade auf S3-only».

**Cronjob `storage_controller`** richtet `deploy.sh` selbst ein (Marker
`# hocx-managed:<projekt>:storage_controller` in der crontab von `hocx-deploy`, abschaltbar mit
`HOCX_MANAGE_CRON=false`). Ein früher von Hand eingetragener `storage_controller`-Job bleibt
unverändert; ihn entfernen (`crontab -e`), damit der verwaltete Eintrag beim nächsten Deploy
übernimmt. Ohne Borg-Backup zusätzlich von Hand (`backup_storage` entfällt mit Abschnitt 15):

```cron
30 3 * * * /docker/hocX/scripts/run_job.sh backup_storage env HOCX_COMPOSE_PROJECT=hocx HOCX_COMPOSE_FILES="docker-compose.release.yml docker-compose.clamav.yml docker-compose.traefik.yml" /docker/hocX/scripts/backup_storage.sh >> /docker/hocX/backups/backup_storage.log 2>&1
```

**Notfall bei einer Migration**: Bei Fehlern vor dem Umschalten bleibt die Quelle aktiv. Ursache
im Migrationsverlauf/Fehlerprotokoll prüfen, Migration fortsetzen oder abbrechen; eine Wartung
lässt sich unter System → Wartung erst beenden, wenn alle Freigabebedingungen erfüllt sind.
Danach: `docker compose exec backend python -m app.workers.storage_verify --full`.

## 15. Offsite-Backup (BorgBackup, Hetzner Storage Box)

Ausführlich: `docs-site/docs/technik/backup/` (Architektur, Einrichtung & Betrieb,
Wiederherstellung, Sicherheit). Kurzfassung:

**Einrichten (einmalig)** – Details und Hetzner-Abnahme in `backup/betrieb.md`:

1. Backup-Schlüssel auf dem Server (`~/.hocx-backup/id_backup`), Wartungsschlüssel **nur** offline.
2. Host-Key der Box prüfen und als `~/.hocx-backup/known_hosts` ablegen (Fingerprint mit Hetzner
   vergleichen) – nie ungeprüft akzeptieren.
3. In `authorized_keys` der Box: Backup-Schlüssel mit `command="borg-1.4 serve --append-only
   --restrict-to-repository …",restrict`, Wartungsschlüssel ohne `--append-only`. Automatische
   Snapshots der Box aktivieren.
4. `.env`: `BACKUP_STORAGEBOX_HOST/USER`, `BACKUP_SSH_KEY_PATH`, `BACKUP_KNOWN_HOSTS_PATH`,
   `BACKUP_PASSPHRASE` (zufällig, lang), `BACKUP_STORAGEBOX_QUOTA_BYTES`; `BACKUP_ENABLED=false`;
   `./scripts/deploy.sh prod`.
5. `docker compose -p hocx exec backup-worker python -m app.backup.cli init --i-understand-this-creates-a-new-repository`,
   ausgegebene ID als `BACKUP_REPOSITORY_ID` eintragen.
6. `… python -m app.backup.cli export-key --paper` → mit Passphrase, `.env` und
   `STORAGE_CREDENTIALS_KEY` in die Notfallmappe (offline, getrennt).
7. `BACKUP_ENABLED=true`, `./scripts/deploy.sh prod`. Unter System → Backups: erstes Backup
   erfolgreich, «Restore-Test starten» erfolgreich, Integritätsprüfung erfolgreich.
8. Cron-Einträge `backup_db` und `backup_storage` entfernen (`crontab -e`). Alte lokale Backups
   (`backups/*.sql.gz`, `backups/storage/`) erst nach bewusster Entscheidung löschen.

**Betrieb**: Backups alle 6 h (System → Backups → Einstellungen), Integritätsprüfung wöchentlich,
Restore-Test monatlich; Probleme meldet ntfy (Abschnitt 12). Vor jedem Deploy legt `deploy.sh`
ein geschütztes Backup an und bricht bei Fehlschlag ab (bewusst überspringen:
`HOCX_PRE_DEPLOY_BACKUP=skip`). Der Schutz läuft nach 30 Tagen ab (Unterabschnitt «Löschjournal»). Quartalsweise mit dem Wartungsschlüssel `compact` ausführen
(gibt durch die Retention freigegebenen Platz frei, siehe `backup/betrieb.md`).

**Notfälle** (Details `backup/restore.md`):

| Situation | Vorgehen |
|---|---|
| Mandant versehentlich verändert/gelöscht | System → Backups → Wiederherstellung → «Mandant als Kopie» (neuer Mandant, Original bleibt) |
| Gesamtzustand muss zurück | «Vollständige Wiederherstellung» (Rettungspunkt, isolierte DB, neue Storage-Generation, Tausch mit automatischem Rücktausch bei Fehler; Audit-Log-Einträge seit dem Punkt werden mitgenommen, Ergebnis als `backup.restore.finished`) |
| Server verloren | neuer Server (Abschnitt 8 bis `provision_deploy_user.sh`), dann `./scripts/deploy.sh prod --restore-from-backup` - führt durch `.env`, Storage-Box-Zugang, Punktwahl und Restore ins lokale S3; danach Wartung freigeben (`backup/restore.md`) |
| Datenbank weg, Server läuft noch | nur `db` starten, `run --rm --no-deps --entrypoint python backup-worker -m app.backup.cli restore-full …`, dann `swap-database`, Deploy, Wartung freigeben |
| Restore ohne Löschjournal gemacht (`restore_db.sh`, Replay übersprungen, Image vor 1.7) | vor der Freigabe der Wartung `… -m app.backup.cli erasure-journal apply --since <Punkt oder Zeitpunkt>` (Unterabschnitt «Löschjournal») |
| Restore meldet `erasure_replay_failed` bzw. `restore-full` endet mit Exit 2 | die einzeln genannten Einträge (Art, ID) im Fehlerprotokoll nachschlagen und von Hand löschen oder Ursache beheben und wiederholen; **nicht** einfach das Replay abschalten - dann kommt alles Gelöschte zurück |
| Storage Box nicht erreichbar | Backups laufen nach Rückkehr automatisch weiter (Retry mit Backoff, Fortsetzung ohne Neuübertragung); Hetzner-Status prüfen |
| `repository_id_mismatch`, `host_key_mismatch`, `repository_replay` | **nicht** übergehen – möglicher Angriff oder falsches Ziel; Box und Fingerprint manuell prüfen |
| Worker hängt/abgestürzt | Container startet neu und setzt den Auftrag fort; verwaister Backup-Hold wird automatisch gelöst |
| Verwaister Borg-Lock nach Absturz | nur wenn sicher kein Worker läuft: `… python -m app.backup.cli break-lock --yes` |

### Wiederherstellungsziele (RPO/RTO) und Notfallmappe

Ausführlich: `docs-site/docs/technik/backup/betrieb.md`, Abschnitt «Wiederherstellungsziele und
Notfallmappe» (Security-Audit 2026-11-28, H-01/H-02). Kurzfassung, **festgelegt (vom Betreiber
bestätigt am 30.11./1.12.2026)**: RPO = Backup-Intervall (Standard 6 h), RTO = 8 h für Neuaufbau auf neuem Server inkl.
Restore.

**Wiederherstellungsdauer (1.20, H-01):** System › Backups zeigt die Karte «Wiederherstellungsdauer»: letzte
Notfallübung, letzter Restore-Test, letzte vollständige Wiederherstellung und letzte Wiederherstellung als
Kopie (je Dauer und Zeitpunkt), dazu eine Hochrechnung für den Neuaufbau aus dem letzten Restore-Test über
alle Dateien. Zustand «im Ziel», «nicht geübt», «Übung fällig» (älter als 365 Tage) oder «über dem Ziel»
(Übung bzw. Hochrechnung länger als das RTO). Kein Alarm - ein Betriebstermin. Gemessen wird:
`./scripts/deploy.sh <env> --restore-from-backup` hält die Dauer vom Start bis «Fertig» (auch über
Fortsetzungen) selbst fest (Szenario `new_server`). Andere Übungen von Hand:

    docker compose -p hocx run --rm --no-deps --entrypoint python backup-worker -m app.backup.cli record-drill \
      --scenario database --started 2027-03-02T09:00:00+01:00 --finished 2027-03-02T11:40:00+01:00 --by "<Kürzel>"

Szenarien: `new_server`, `database`, `full_restore`, `tenant_copy`; `--failed` für eine gescheiterte Übung,
`--archive` für den Sicherungspunkt, `--note` (ohne Secrets). Einträge sind Verlauf (die Laufzeitrolle darf
sie nicht ändern oder löschen). Die Übung selbst gehört auf einen **leeren Server** (Test-Host oder neue VM),
nie auf Prod. Die Warnung «überfällig» (Intervall + 90 min) und der kritische Alarm (2 × Intervall + 1 h)
leiten sich daraus ab. Die Notfallmappe (`.env` mit allen Secrets, `STORAGE_CREDENTIALS_KEY`,
Borg-Passphrase und Schlüssel-Export, Zugänge Storage Box/DNS/Registry/OpenZiti) wird nach jedem
Deploy aktualisiert, dessen Ausgabe «.env auf aktuelles Schema migriert … (neu erzeugt)» zeigt,
und halbjährlich mit Prüfdatum kontrolliert. Bei einem Sicherheitsvorfall: Abschnitt 33.

### Löschjournal und geschützte Sicherungspunkte

Ausführlich: `docs-site/docs/technik/backup/loeschjournal.md`.

**Zweck.** Ein Backup enthält auch, was danach gelöscht wurde. Das Löschjournal hält jede endgültige
Löschung fest (nur Art, ID, Mandanten-ID, Zeitpunkt - keine Inhalte) und jede Wiederherstellung
löscht diese Objekte erneut. Journaliert werden Mandanten, Personen/Konten, Protokolle, Termine,
Abgaben, Einreichungen und einzelne Dateien. **Nicht** journaliert (kommt mit einem Restore zurück,
von Hand nacharbeiten): Pendenzen, Listen und Listeneinträge, Finanzbuchungen, Anliegen, Fotoalben,
Document-Studio-Dokumente, widerrufene Freigabe-/Abgabe-/Kalenderlinks, entfernte MFA-Faktoren,
Papierkorb-Zustand, deaktivierte Konten.

**Wo.** Tabelle `erasure_journal` und - damit es einen Verlust der Datenbank übersteht - als eigenes
kleines Archiv `hocx-erasure-<Zeit>` im Borg-Repository (Job `erasure_journal_export`: nach jedem
Backup und Restore, sonst alle 15 Minuten bei Änderung; jedes Archiv ist vollständig). Borg statt
Objektspeicher, weil das Repository ausser Haus liegt und ein Katastrophen-Restore es ohnehin
braucht; das lokale S3 wäre mit dem Server weg. Löschungen der letzten Minuten vor einem Totalausfall
können in der Kopie fehlen.

**Fristen.** Einträge bleiben mindestens 400 Tage und immer so lange, wie der älteste vorhandene
Sicherungspunkt alt ist (plus 30 Tage). Geschützte Sicherungspunkte laufen ab: vor Update 30 Tage,
Rettungspunkt vor Restore 90 Tage, von Hand mit Pflichtdatum (System → Backups → Verlauf → Details:
«geschützt bis», Frist ändern, Schutz aufheben; Aufheben und Verkürzen nur mit Passkey-Bestätigung).
Danach gelten die normalen Aufbewahrungsregeln.
Beim Update auf 1.7.0 bekamen alle bis dahin unbefristet geschützten Punkte eine Frist ab dem
Update (vor Update 30 Tage, alle anderen 90 Tage) - wer einen davon länger braucht, verlängert ihn
vorher in den Details.

**Bei der Wiederherstellung.** Admin-Portal und `restore-full`/`deploy.sh --restore-from-backup`
wenden das Journal automatisch an (CLI: aus dem Repository; ohne Journal dort startet der Restore
nicht). Fehlgeschlagene Einträge stehen einzeln im Bericht. `scripts/restore_db.sh` wendet nichts an.

**Sicherung vor hocX 1.7.** Ein Repository ohne Löschjournal (Worker lief dort nie mit 1.7+):
`restore-full` verweigert den Start und nennt den Weg -
`--skip-erasure-replay --skip-erasure-reason "<Begründung, mind. 10 Zeichen>"` (auditiert); der
geführte Restore fragt danach. Was nach dem Punkt gelöscht wurde, ist dann wieder da: Löschaufträge
aus dieser Zeit von Hand erneut ausführen.

**Abschalten** nur bewusst und mit Begründung (wird auditiert): im Admin-Portal das Häkchen
«Löschungen … erneut anwenden» entfernen, auf der CLI
`--skip-erasure-replay --skip-erasure-reason "<Begründung>"`. Folge: alles seit dem Punkt Gelöschte
ist wieder da. Die Einträge der so zurückgeholten Objekte bleiben im Journal, gelten aber als
**verzichtet** und werden von keinem späteren Restore (auch nicht eines späteren Punkts) mehr
angewendet. Soll etwas davon doch weg: regulär in der Anwendung löschen.

**CLI-Schutz.** `restore-full`/`erasure-journal apply` löschen ganze Mandanten nur mit
`--allow-tenant-erasure` (ID und Name werden immer angezeigt; ohne Flag bleiben sie stehen, Exit 2).
Ist das jüngste Journal-Archiv unlesbar oder älter als der Punkt, bricht der Restore vor jeder
Änderung ab - bewusst weiter nur mit `--accept-journal-gap-reason "<Begründung>"` (auditiert).

**Handgriff nach einem Restore ohne Replay** (vor der Freigabe der Wartung):

```bash
docker compose -p hocx run --rm --no-deps --entrypoint python backup-worker -m app.backup.cli erasure-journal show
docker compose -p hocx run --rm --no-deps --entrypoint python backup-worker -m app.backup.cli \
  erasure-journal apply --since <hocx-rp-… des wiederhergestellten Punkts | Zeitpunkt mit Zeitzone>
```

Wiederholbar; Exit 2 heisst, einzelne Einträge (in der Ausgabe genannt) konnten nicht gelöscht
werden. «Neu verknüpft» in der Ausgabe: die Datei wurde nach dem Restore bereits wieder verwendet
und bleibt deshalb stehen - von Hand prüfen.


### Notfallmappe (ab 1.9.1)

Für einen Restore auf einem **neuen** Server braucht es mehr als das Borg-Repository: `.env` (alle
Schlüssel), Secret-Dateien, Borg-Passphrase und -Schlüssel, Repository-ID, Zugang und Host-Key der
Storage Box, Domains. Die Notfallmappe fasst das in **einer** Datei zusammen.

**Erstellen** (Owner, Admin-Konsole › System › Backups › Reiter «Notfallmappe»):

1. «Skript anzeigen» (Passkey-Bestätigung, Step-up `recovery-kit`, auditiert `backup.recovery_kit.script`)
   und kopieren. Das Skript erzeugt die Konsole aus dem aktuellen Stand: Version, Umgebung,
   Compose-Projekt, erwartete `.env`-Schlüssel und Secret-Dateien dieser Version (aus der Allowlist
   `scripts/lib/env.sh` und `deploy.sh`, `scripts/sync-recovery-kit-catalog.py`), aktive Funktionen,
   Mandanten-Domains, Repository-Adresse und -ID. **Es enthält keine Werte** - die Konsole sieht sie nie.
2. Auf dem Server als Deploy-Benutzer im Projektverzeichnis in eine Datei einfügen und starten:

   ```bash
   sudo -iu hocx-deploy
   cd /pfad/zum/repo
   nano /tmp/notfallmappe.sh          # Skript einfügen
   bash /tmp/notfallmappe.sh          # Ziel: $HOME; anderes Ziel als Argument
   rm /tmp/notfallmappe.sh
   ```

   Das Skript liest `.env` als Daten (nie `source`) und `.secrets/*`, prüft die Vollständigkeit gegen
   die Erwartungsliste, exportiert den Borg-Schlüssel (`export-key --paper` im laufenden
   `backup-worker`), fragt ein Passwort (mind. 12 Zeichen, nur interaktiv) und schreibt
   `hocx-notfallmappe-<umgebung>-<datum>.yaml.gpg` (gpg, AES256; ohne gpg: `age`) mit Rechten 0600.
   Klartext nur mit `--plaintext` (Warnung). Ausgaben nennen nur Namen und Anzahlen, nie Werte.
   Exit 0 = vollständig, 3 = Datei geschrieben, aber Pflichtwerte fehlen (Abschnitt `missing`), 1 = Fehler.
3. Datei vom Server holen (z. B. `scp`), im Passwortmanager/Tresor ablegen, Passwort getrennt;
   auf dem Server `shred -u` - die Mappe gehört nicht neben die Daten, die sie schützt.
4. In der Konsole «Mappe erstellt und abgelegt» bestätigen (Zeitpunkt und Person werden gespeichert,
   auditiert `backup.recovery_kit.confirm`; das Skript meldet selbst nichts an den Server).

**Format** (für Menschen und Maschinen): YAML mit Kopfkommentar (Kurzanleitung Restore), Abschnitte
`meta` (Schema-Version, erstellt, Host, hocX-Version, Umgebung, Compose-Projekt), `env` (jeder Schlüssel
mit Kommentar «wofür | ohne: was verloren geht»), `secret_files` (Dateien, deren Inhalt nicht aus der
`.env` kommt, vollständig: Backup-SSH-Schlüssel, `known_hosts`; die übrigen schreibt `deploy.sh` bei
jedem Deploy aus der `.env`), `extra_files` (`docker-compose.local.yml`, öffentlicher Dump-Schlüssel),
`backup` (Repository, ID, Passphrase, Host-Key-Fingerabdruck, Borg-Schlüssel-Export), `domains`,
`features`, `missing`, `checksum` (SHA-256 über alle Zeilen davor). Alle Werte stehen einzeilig in
doppelten Anführungszeichen.

**Nicht in der Mappe** (getrennt aufbewahren): privater Dump-Schlüssel `dump-private.asc` (liegt
absichtlich nie auf dem Server, Abschnitt 10), Zugang Hetzner Robot/Wartungsschlüssel der Storage Box,
DNS-/Registrar-Zugang, OpenZiti-Identitäten, Passkeys der Plattform-Admins. Achtung: Dateien in
`.secrets/`, die die Erwartungsliste nicht kennt, nimmt das Skript vollständig mit - einen dort
abgelegten Wartungsschlüssel oder `dump-private.asc` also vorher entfernen. Ziel muss ein eigenes,
für andere nicht beschreibbares Verzeichnis sein (Standard `$HOME`, nicht `/tmp`).

**Neu erstellen** nach jedem Schlüsselwechsel (Abschnitt 31 «Secrets rotieren», z. B.
`DATA_ENCRYPTION_KEY`, `CAMERA_SERIAL_KEY`, `*_PREVIOUS` während einer Rotation), nach Änderungen an
Storage Box/Repository und nach einem Update, das neue Schlüssel bringt. Die Konsole zeigt die Mappe
als veraltet, sobald sich die Liste der erwarteten Schlüssel seit der letzten Bestätigung geändert
hat (Wertewechsel ohne neue Namen erkennt sie nicht - darum nach jeder Rotation selbst neu erstellen).

**Restore damit:** `./scripts/deploy.sh <prod|test> --restore-from-backup --recovery-kit <datei>`
(oder beim Restore den Pfad eingeben). Prüfsumme und Schema-Version werden geprüft (verschlüsselt nur
`gpg --symmetric`/age), dann `.env`, Host-Key (mit Fingerabdruckvergleich) und öffentlicher
Dump-Schlüssel übernommen - Dateien immer unter `$HOME/.hocx-backup/`, nie unter Pfaden aus der Mappe;
`docker-compose.local.yml` landet nur als `docker-compose.local.yml.from-kit` (prüfen, von Hand
umbenennen). Wird ein abgebrochener Restore mit `--recovery-kit` fortgesetzt, liest er die Mappe erneut,
ohne die `.env` zu überschreiben; den Backup-SSH-Schlüssel des alten Servers übernimmt der Restore nur nach Rückfrage
(sonst neuer Schlüssel wie bisher). Fehlende Werte fragt er weiter ab. Details:
`docs-site/docs/technik/backup/restore.md`.

**Erweitern:** neuer Schlüssel in der Allowlist → `python3 scripts/sync-recovery-kit-catalog.py`
(CI/Pre-Commit prüfen mit `--check`); ein neues Geheimnis braucht eine Beschreibung in
`backend/app/services/recovery_kit/catalog.py` (sonst schlägt `tests/test_recovery_kit.py` fehl).
Neue Schema-Version der Mappe nur zusammen mit dem Leser in `scripts/lib/recovery_kit.sh`.

## 16. Dokumentverarbeitung (PDF-Ansicht, Textextraktion)

Ausführlich: `docs-site/docs/technik/dokumente.md`.

**Update**: Migration `0115_documents` (neue Tabellen, keine Datenänderung) läuft mit dem
normalen Deploy (`0116_protocol_export_formats` ist seit der Dokument-Engine ein No-op). Das Backend-Image enthält jetzt LibreOffice, Tesseract und Poppler (grösseres
Image). `deploy.sh` startet den neuen Dienst `document-worker` automatisch (`up -d`). Keine neuen
Secrets oder Umgebungsvariablen nötig; Grenzwerte sind optional (`DOCUMENT_*`, siehe Doku).

**Nach dem Deploy**: Der Loop `document_sync` legt Dokumente für bestehende Dateien und Exporte
in Batches an (alle 2 Minuten, `DOCUMENT_SYNC_BATCH_SIZE`); der Worker verarbeitet sie danach.
Bei vielen Altdateien läuft das einige Zeit - Fortschritt:

```bash
docker compose exec backend python -m app.workers.document_admin status
```

Sofort statt schrittweise: `... document_admin backfill`. Fehlgeschlagene Aufträge nach einer
Störung erneut einreihen: `... document_admin requeue`. Übernahme pausieren:
`DOCUMENT_BACKFILL_ENABLED=false` (stoppt auch die Anlage für neue Abgabebox-Uploads).

**Überwachung**: `/admin/jobs` → Kategorie Dokumente (`document_sync`, `document_worker`). Ein
überfälliger `document_worker` heisst: Container läuft nicht oder hängt
(`docker compose logs document-worker`). Aufträge mit abgelaufener Lease übernimmt ein neu
gestarteter Worker automatisch.


## 17. Job-Worker und Lastgrenzen (Concurrency-Audit 1.2)

Hintergrund: `ROBUSTNESS_CONCURRENCY_AUDIT.md` (Befunde CONC-001..024), Lasttests unter `loadtest/`.

**Neuer Dienst `job-worker`** (Backend-Image, `python -m app.workers.job_worker`): Galerie-Ingest,
PDF-Aufträge, Vereinsexport, Qualitäts-Backfill, Album-Sync, Virenscan-Nachprüfung und die grossen
Aufräumjobs laufen nicht mehr in den uvicorn-Workern. `deploy.sh` startet und prüft ihn automatisch
(`BACKEND_IMAGE_WORKERS`); ein Rollback auf ein Release ohne Job-Worker stoppt ihn, das ältere
Backend führt die Jobs dann wieder selbst aus. Ohne laufenden Job-Worker entstehen keine PDFs aus
Exporten und keine Galerie-Importe - `/admin/jobs` meldet `job_worker` als überfällig,
`/admin/system` die Prüfung «PDF-Aufträge».

**PDF-Export als Auftrag**: `POST /api/documents/render` prüft Rechte sofort und antwortet 202 mit
einem Auftrag (`document_render_job`); der Browser fragt `GET /api/documents/render-jobs/{id}` ab.
Auch das PDF nach dem Abschliessen eines Protokolls ist ein Auftrag (übersteht Neustarts, wird bei
«Compile-Platz belegt» oder Timeout bis zu dreimal wiederholt). Hängende Aufträge (> 15 min
`running`) setzt der Worker automatisch zurück.

**Überwachung**:
- `/admin/system` → «Auslastung der Dienstprozesse» (`runtime`): Event-Loop-Verzögerung,
  DB-Pool- und Threadpool-Belegung, Pool-Zeitüberschreitungen aller Prozesse der letzten Minute.
  Warnung ab 1 s Loop-Lag oder vollem Pool, kritisch ab 10 s.
- `/admin/system` → «PDF-Aufträge» (`render_queue`): Warteschlange älter als 10 min oder
  gescheiterte Aufträge (24 h).
- `pg_stat_activity.application_name` unterscheidet `hocx-backend`, `hocx-job-worker`,
  `hocx-document-worker`, `hocx-abgabebox-backend` usw.

**Stellschrauben** (Umgebung, Defaults in Klammern):

| Variable | Wirkung |
|---|---|
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` (12/8, Worker kleiner) | DB-Pool je Prozess; bei Erschöpfung nach `DB_POOL_TIMEOUT_SECONDS` (5) Antwort 503 `db_busy` mit Retry-After |
| `DB_ADMISSION_LIMIT` (leer = Pool + Overflow minus `DB_ADMISSION_RESERVE` 4, also 16; im Release-Stack nur über Pool und Reserve einstellbar) / `DB_ADMISSION_WAIT_SECONDS` (20) | gleichzeitige HTTP-Requests je Backend-Worker; der Rest wartet ohne Thread und Verbindung, danach 503 `db_busy`. Verhindert den Stau aus Threadpool und Pool unter Last (`app/core/db_admission.py`). Wer den Pool vergrössert, vergrössert die Annahme mit |
| `OVERLOAD_THRESHOLD_LOW` (0.75) / `OVERLOAD_THRESHOLD_NORMAL` (1.0) / `OVERLOAD_ACTIVE_MINUTES` (15) | Überlast-Schutz nach Abo: ab dieser geglätteten Auslastung (Requests in Arbeit + wartend je Platz der Request-Annahme) sehen *neue* Nutzer von Abos mit Priorität „niedrig“ bzw. „normal“ die Überlast-Seite; „hoch“ wird nie vorab abgewiesen. Wer in den letzten 15 Minuten gearbeitet hat, bleibt drin. Die Stufe je Abo steht im Adminportal (Preiskatalog), Abweisungen unter System → Überlast und als Warnung `overload` (ntfy) |
| `SECURITY_FAILED_LOGINS_WARNING` / `_CRITICAL` (50/200 in 15 min), `SECURITY_FAILED_LOGINS_PER_ACCOUNT` (20 in 15 min), `SECURITY_EXPORTS_PER_HOUR` (3), `SECURITY_ALERT_ADMIN_LOGINS` (false) | Schwellen des Checks «security» in `/admin/system` und ntfy |
| `ASSISTANT_GLOBAL_DATA_CONCURRENCY` (6, ab 1.17) | gleichzeitige Datenfragen des KI-Assistenten über alle Backend-Prozesse (Redis-Lease); eine Organisation belegt höchstens die Hälfte. Jede Datenfrage hält bis zu drei DB-Verbindungen, darum nur zusammen mit dem Verbindungs-Pool erhöhen |
| `GALLERY_UPLOAD_CONCURRENCY` (2) / `GALLERY_UPLOAD_SLOT_WAIT_SECONDS` (60) | gleichzeitige Galerie-Uploads je Backend-Worker, Wartezeit auf einen Platz |
| `CLOUD_IMPORT_MAX_JOB_FILES` (50000) / `CLOUD_IMPORT_MAX_JOB_BYTES` (107374182400 = 100 GiB) | Obergrenzen je Datei-Import (Mandanten › Dateien › Importieren); höchstens die Standardwerte. Einzeldateien behalten die Upload-Grenzen (20 MB Dokument, 100 MB Bild), ZIP-Archive je bis 10 GiB. Import-Uploads (`/api/cloud-import/uploads/`) nutzen dieselbe Upload-Annahme wie die Galerie (`GALLERY_UPLOAD_CONCURRENCY`, eigene Plätze) und stagen unter `UPLOAD_ROOT/_staging/cloud-import/<Auftrag>`; verarbeitet wird im job-worker (Job `cloud_import`) |
| `ABGABEBOX_UPLOAD_CONCURRENCY` (2) / `ABGABEBOX_UPLOAD_SLOT_WAIT_SECONDS` (120) | gleichzeitige öffentliche Uploads je Abgabebox-Worker (seit 1.10 Datei für Datei auf der Platte im /tmp-Volume, bis 2 GiB je Anfrage, im Speicher höchstens ein Bild) |
| `ABGABEBOX_UPLOAD_SLOTS_PER_SOURCE` (4) / `ABGABEBOX_UPLOAD_SLOTS_PER_LINK` (8) / `ABGABEBOX_UPLOAD_MAX_RECEIVING` (32) / `ABGABEBOX_UPLOAD_MAX_SECONDS` (3600) / `ABGABEBOX_UPLOAD_MIN_BYTES_PER_SECOND` (32768) | Abgabebox-Schutz (1.10): gleichzeitige Empfänge je Absender (IPv4 bzw. IPv6-/64), je Abgabe-Link und plattformweit über alle Worker (weitere bekommen 503 und versuchen es selbst erneut; `ABGABEBOX_UPLOAD_CONCURRENCY` gilt nur noch der Verarbeitung nach dem Empfang, ein langsamer Absender hält keinen dieser Plätze), Gesamtfrist eines Uploads und Mindestrate nach einer Minute Anlauf (sonst 408). Link und Sicherheitscheck werden vor dem Body geprüft (Header `X-Abgabebox-Captcha-Session`), Platz wird plattformweit inkl. Staging zugesagt (1 GiB bleibt frei), Staging-Reste älter als 2 h räumt der Quarantäne-Cleanup weg |
| `ABGABEBOX_LARGE_SCAN_WAIT_SECONDS` (60) | so lange wartet ein Abgabebox-Upload auf den plattformweiten Slot für Videos über 100 MB, danach bleibt das Video in der Quarantäne und `abgabebox_rescan` prüft es |
| `DOCUMENT_RENDER_CONCURRENCY` (2) | Typst-Compiles je Prozess (Backend: Vorschau; Job-Worker: PDF-Aufträge) |
| `BACKUP_HEAVY_WINDOW_HOURS` (`1-5`) | lokales Zeitfenster (Europe/Zurich) für Backup-Verify und Restore-Test; der Backup-Worker läuft mit niedriger CPU-Priorität |

Teure Monitor-Zählungen (verwaiste Dateien, Belegung des lokalen S3) rechnet `/admin/system` nur noch
stündlich. Der Admin-Entrypoint hat dieselben Lese-/Schreibfristen (1 h) wie der öffentliche, damit
grosse Mandantenimporte nicht nach Traefiks Default von 60 s abbrechen; vor dem Entpacken eines
Imports wird freier Speicher geprüft.

PostgreSQL läuft mit `max_connections=150` (Budget rund 100, siehe Kommentar in der Compose-Datei).
Wer Pools oder Worker erhöht, rechnet das Budget nach.

**JIT ist für die App aus (1.17).** Jede Verbindung des App-Engines (Backend, job-/document-/backup-worker,
Claude-Connector, Assistent) startet mit `-c plan_cache_mode=force_custom_plan -c jit=off`
(`APP_CONNECTION_OPTIONS` in `backend/app/core/db.py`). Grund: die Sichtbarkeitsbedingungen (Klassifizierung,
RLS, korrelierte EXISTS) heben die Kostenschätzung kurzer Abfragen über `jit_above_cost`; PostgreSQL übersetzte
sie dann bei jedem Aufruf neu (gemessen 190 ms JIT bei 45 ms Laufzeit). Die Einstellung kommt mit der
Verbindung, braucht weder Migration noch `ALTER ROLE` und gilt nicht für `psql`-Sitzungen von Hand oder die
Migrationsrolle. Prüfen: `SHOW jit` in einer App-Verbindung (`tests/test_db_connection_options.py`).

## 18. Eigene Domains der Mandanten

Mandanten tragen eigene Domains selbst ein (Mandant-Einstellungen → Domains, Benutzer-Doku
`benutzer/einstellungen.md`). Das Backend schreibt daraus die Traefik-Datei
`infra/traefik/dynamic/tenant-domains.yml` (im Container `/app/traefik_dynamic`), nur für aktive
Domains mit gebuchtem Feature; Traefik lädt sie ohne Neustart und holt das Zertifikat über
`letsencrypt` (HTTP-Challenge, die Domain muss also schon auf den Server zeigen).

- **Ablauf**: Eine neue Domain ist `pending`, bis TXT-Besitznachweis und CNAME/A-Routing geprüft
  sind. Hat der Mandant für denselben Zweck schon eine aktive Domain, bleibt diese bis zur
  erfolgreichen Prüfung der neuen aktiv; erst dann tauscht `verify_domain` beide in einer
  Transaktion (Migration 0179: je Zweck höchstens eine aktive und eine ausstehende Domain).
- **Kontingente je Mandant und Stunde**: 5× anlegen, 20× prüfen, 10× löschen.
- **Zertifikat fehlt / Browser-Warnung**: Traefik-Logs nach der Domain durchsuchen (ACME-Fehler).
  Häufig zeigt die Domain (noch) nicht auf den Server oder ein CAA-Eintrag verbietet Let's Encrypt.
  Nach der Korrektur genügt es, die Seite erneut aufzurufen; Traefik versucht es selbst wieder.
- **„Nicht erreichbar“**: Der Loop `domain_health_check` prüft aktive Domains alle 30 Minuten (`DOMAIN_HEALTH_CHECK_INTERVAL_MINUTES`). Eine
  Domain, die nicht mehr auf den Server zeigt oder deren Feature nicht mehr gebucht ist, wird als
  ungesund markiert. Ungesunde, aber gebuchte Domains bleiben bewusst geroutet (DNS-Prüfungen können kurz falsch negativ sein); ohne gebuchtes Feature entfernt `regenerate()` den Router.
- **Domain manuell entfernen**: `/admin/domains` → Domain löschen (auditiert, schreibt die
  Traefik-Datei neu). Nie die YAML-Datei von Hand bearbeiten: sie wird beim nächsten
  `regenerate()` überschrieben.
- **Plan-Änderung**: Entfernt ein Admin `custom_domain`/`verify_domain` aus einem Plan, verlieren
  alle Mandanten auf diesem Plan das Feature sofort und die Traefik-Datei wird neu geschrieben.

## 19. Cashflow und Forderungen

`/admin/cashflow` zeigt Kosten und Forderungen. Forderungen entstehen je Abrechnungsperiode ab dem
Abo-Start beim Öffnen der Übersicht, der Forderungsliste oder der Mandantenseite «Abo & Nutzung»
(`cashflow_service.sync_charges`). Der Abgleich ist idempotent (Cursor
`tenant.billing_charged_until`, eindeutig je Mandant und Periodenbeginn) und läuft unter dem
Advisory-Lock `202600040`; lesende Aufrufe warten nicht darauf, sondern überspringen den Abgleich,
wenn er gerade anderswo läuft.

- **Forderung fehlt**: Abo-Start und Plan des Mandanten prüfen; Perioden ohne Preis werden
  übersprungen, der Cursor rückt trotzdem vor (keine rückwirkenden Forderungen nach einer
  Preisänderung).
- **Abo-Start geändert**: offene Forderungen werden verworfen und neu erzeugt, bezahlte und
  erlassene bleiben.
- **Fehler beim Abgleich**: Auf der Mandantenseite werden dann die bisherigen Forderungen gezeigt
  und der Fehler landet im Fehlerprotokoll; im Adminportal antwortet die Übersicht mit 500.

## 20. Wartungsseite bei Updates und Ausfällen

Ab 1.4.3 sehen Nutzer während eines Updates oder wenn ein App-Container nicht erreichbar ist statt
einer nackten Traefik-Fehlerseite (502/503/504, bzw. 404, wenn die Container ganz fehlen) eine
Wartungsseite. API-Aufrufe bekommen ein JSON-503.

**Aufbau**

- Dienst `maintenance-page` in `docker-compose.traefik.yml`: nginx-unprivileged (dasselbe, per
  Digest gepinnte Image wie `docs-site`), read-only, ohne Capabilities, 64 MB / 0.25 CPU, ohne
  Ports, ohne Secrets, nur im internen Netz `maintenance` (das ausser ihm nur Traefik nutzt). Er gehört zum Traefik-Teil des Stacks; ein App-Update erstellt ihn nicht neu.
  `deploy.sh` startet ihn vor den Migrationen und erstellt ihn nur neu, wenn sich
  `infra/maintenance/nginx.conf` ändert (`sync_maintenance_page_config`, Hash unter
  `.releases/maintenance-nginx.sha256`).
- Inhalte in `infra/maintenance/` (read-only gemountet; `deploy.sh` setzt Gruppe 5001 nur lesend,
  `prepare_maintenance_dir`):
  `maintenance.html` (eine Seite für alle Varianten, nginx setzt per SSI Variante, Prüfadresse und
  `tokens.css` ein), `api-503.json`, `tokens.css` (Kopie von `design/tokens.css`, nur über
  `./scripts/sync-design-tokens.sh`), `nginx.conf`.
- Traefik (`infra/traefik/dynamic/maintenance.yml`, Dateiprovider): errors-Middlewares
  `maintenance-errors` (Hauptdomain), `-admin`, `-abgabebox` (HTML, Status 502–504) und
  `maintenance-errors-api` (JSON, nur 502 und 504) stehen an allen App-Routern zuerst (nicht an
  Docs und Website). Sie liegen bewusst im Dateiprovider: fehlt der Container, bleibt die
  Konfiguration gültig und die App läuft unverändert weiter.
- Ausweich-Router (Labels am Dienst): `Host(<Domain>)` mit Priorität 1 je Domain (Hauptdomain,
  Abgabebox, Admin-Zugang) und ein API-Router mit Priorität 50 (über den Frontend-Routern 10, unter
  allen Backend-Routern 100–300). Sie gewinnen nur, wenn die App-Router fehlen.

**Verhalten**

| Fall | Antwort |
|---|---|
| App-Container gestoppt, entfernt oder noch nicht `healthy` (Update, Neustart) | Ausweich-Router: Wartungsseite bzw. JSON, **503**, `Retry-After: 30`, `Cache-Control: no-store` |
| Container läuft, Traefik erreicht ihn nicht (502/504) | errors-Middleware: dieselbe Antwort, Status auf 503 umgeschrieben |
| Backend antwortet selbst mit 503 (Wartungsmodus `maintenance`, Überlast `overloaded`, `db_busy`) | unverändert durchgereicht (das Frontend wertet den Code aus) |
| API während des Ausfalls | `{"detail": "...", "code": "service_unavailable", "retry_after": 30}`; das Frontend zeigt seinen normalen Fehler, die Abgabebox wiederholt Uploads nach `Retry-After` |
| `/api/health`, `/api/system-status/summary` (Uptime Kuma) während des Ausfalls | JSON-503, nie 200 |
| `deploy.sh`/`verify_release.sh` (`traefik_checks.sh`) | `curl --fail`: die Wartungsseite zählt nie als erreichbar |

Die Seite wählt die Sprache nach `navigator.languages` (alle Sprachen aus `i18n/locales.json`,
sonst Deutsch), folgt Hell/Dunkel des Systems, prüft alle 10 s `/api/health` (Admin-Zugang:
`/api/admin/auth/health`) ohne Cookies und lädt neu, sobald dort 200 kommt und die
Seite selbst nicht mehr von der Wartungsseite stammt (Kopfzeile `X-Hocx-Maintenance-Page`). Ohne
JavaScript lädt sie alle 30 s neu.

**Welche Meldung wann (ab 1.5.1)**

| Situation | Ausgeliefert von | Meldung |
|---|---|---|
| Update: Deploy-Fenster offen, alte bzw. neue App läuft | In-App `/maintenance` (angemeldete Nutzer), Hinweis auf `/login`, Banner der Abgabebox | **Update** («hocX wird aktualisiert», `vX → vY`, «Jetzt neu laden», nach 15 min «Das Update dauert länger») |
| Update: Container werden neu gestartet (502–504 bzw. kein Router) | statische Seite `maintenance.html` (hier) | **Update**, dieselben Texte |
| Ausfall ausserhalb eines Updates | statische Seite | **Update** ohne Versionen (die Seite weiss nicht, warum der Container fehlt) |
| Geplante/manuelle Wartung, Speicher, Wiederherstellung | In-App `/maintenance` | **Wartung** (Pill «Wartung läuft», voraussichtliches Ende mit Spanne und Balken bzw. «Noch kein genauer Zeitpunkt», Countdown bis zur nächsten Prüfung) |
| Deploy-Fenster **und** Admin-Wartung gleichzeitig | In-App | **Wartung** (nach dem Update kommt hocX nicht zurück) |

Die öffentliche Statusroute `/api/public/maintenance-status` liefert dafür `kind`
(`update`/`maintenance`) und beim Update `from_version`/`to_version` (nur Zeichen
`0-9A-Za-z._+-`, `maintenance_service.clean_version`); die Abgabebox liest dasselbe über
`maintenance_public_update()` (Migration 0212). Die Versionen schreibt `begin-deploy
--version <neu> --from-version <laufend>` ins Deploy-Fenster (`progress`).

Für die statische Seite schreibt `deploy.sh` vor `begin-deploy` die Datei
`infra/maintenance/update-info.json` (`write_maintenance_info`: Versionen, Beginn, optional
Statusseite; nicht im Repo, `.gitignore`), nginx bettet sie per SSI als JSON-Datenblock ein
(`location = /update-info.json` nur `internal`). Am Ende des Deploys (EXIT-Trap, auch bei Abbruch
oder Rollback) bleibt davon nur der Statusseiten-Link (`clear_maintenance_info`). Eine Info, die
älter als 6 Stunden ist, ignoriert die Seite.

**Statusseite (optional):** `HOCX_STATUS_PAGE_URL=https://…` in `.env` (nur einfache
https-Adressen, sonst ignoriert). Die Update-Seite (In-App und statisch) zeigt dann nach 15 Minuten
«Hält das länger als 15 Minuten an, schau auf der Statusseite nach.»; ohne Wert entfällt der Satz.
Die statische Seite übernimmt den Wert erst mit dem nächsten Deploy.

**Testen**

- Statisch (auch in der CI): `bash scripts/tests/test_maintenance_page.sh`.
- Echt mit Traefik in Docker (Wegwerf-Projekt, zufällige Ports, berührt keine Instanz):
  `flock /docker/.hocx-heavy.lock bash scripts/tests/test_maintenance_page.sh --live`.
- Auf dem Test-Host: `docker compose -p hocx-test … stop frontend` → `https://<Domain>/login`
  zeigt die Wartungsseite (503), `curl -sI https://<Domain>/api/health` nach `stop backend` liefert
  503 mit JSON; danach `… start frontend backend`. Nur auf dem Test-Host, nie auf Prod.

**Anpassen**

- Texte: `infra/maintenance/maintenance.html` (Objekt `TEXTS`, alle Sprachen vollständig; gleiche
  Wortwahl wie `frontend/messages/<locale>/maintenance.json` → `update.*`). Danach
  `bash scripts/tests/test_maintenance_page.sh` – er nennt den neuen CSP-Hash des Skripts, der in
  `infra/maintenance/nginx.conf` (`script-src 'sha256-…'`) eingetragen werden muss. Änderungen an
  HTML/JSON wirken sofort nach dem Deploy-Code-Update, eine geänderte `nginx.conf` erstellt
  `deploy.sh` den Dienst neu.
- Farben/Abstände nur über `design/tokens.css` und `./scripts/sync-design-tokens.sh`.

**Eigene Domains der Mandanten** (Abschnitt 18): `traefik_config_service.regenerate()` hängt an
jeden generierten Router dieselbe errors-Middleware (App-Domain: hocX-Seite, Abgabebox- und
Prüf-Domain: Abgabebox-Seite, API: JSON) und schreibt je Domain die Router `…-fallback`
(Priorität 1) und `…-fallback-api` (50) mit genau den Pfaden der Domain (Prüf-Domain: nur
Prüfseite und ihre API). Sie zeigen auf `maintenance-page@file`. Fehlt
`infra/traefik/dynamic/maintenance.yml` im Verzeichnis, lässt `regenerate()` all das weg.

**Wartungsmodus während des Updates** (`deploy.sh`, `backend/app/maintenance_cli.py`):

1. Vor `alembic upgrade` (Dienst `migrate`, Abschnitt 4): `python -m app.maintenance_cli begin-deploy --version <v> --from-version <laufend>` (per
   `docker compose run --rm --no-deps backend`, mit dem Backend-Image des neuen Releases) legt ein
   volles Wartungsfenster an (`reason_code=deploy`, `source_job_type=deploy`) und setzt es sofort
   aktiv. Die noch laufenden alten Container sperren damit die API (503 `maintenance`); das
   Frontend leitet angemeldete Nutzer auf seine Update-Ansicht, die Anmeldeseite zeigt den
   Hinweis, die Abgabebox ihr Banner (ab 1.5.1 überall die Update-Meldung, siehe oben). Offen bleiben Admin-API, `/api/health`,
   `/api/system-status/summary` und der Wartungsstatus. Idempotent: ein offenes Deploy-Fenster wird
   wiederverwendet. Erste Installation (Tabelle fehlt): übersprungen.
2. Nach den Smoke-Checks, **vor** den Prüfungen über Traefik: `end-deploy --outcome success`. Vorher
   ginge nicht: in voller Wartung sperrt die Abgabebox auch die Prüfseite, deren Prüfung sonst ein
   Rollback auslöste. Lässt sich die Wartung nicht beenden (CLI und SQL scheitern), bricht
   `deploy.sh` hier ab **ohne Rollback** (das neue Release läuft) und nennt den Befehl zum Beenden;
   danach `verify_release.sh` und erneut `deploy.sh`. Die Prüfseiten-Prüfung meldet eine 503 mit
   Code `maintenance` ausdrücklich als «Wartung noch aktiv».
3. `rollback_apps` beendet die Wartung immer (`--outcome rollback`), ebenso eine fehlgeschlagene
   Migration und jeder andere Abbruch (EXIT-Trap, `--outcome aborted`).
4. `end-deploy` beendet nur Fenster mit `source_job_type=deploy` (auch verwaiste aus einem
   abgebrochenen Lauf), nie von Admins geplante oder Speicher-Fenster, und ohne die
   Freigabebedingungen (ein offener Speicher-Cutover hat sein eigenes Fenster). Scheitert die CLI,
   beendet `deploy.sh` das Fenster direkt per SQL im `db`-Container (mit Verlauf und Audit-Eintrag
   `outcome: sql-fallback`); scheitert auch das, steht im
   Log «Wartungsmodus des Updates ist NOCH AKTIV» mit dem Befehl. Von Hand:
   `docker compose -p <projekt> <compose-dateien> run --rm --no-deps backend python -m app.maintenance_cli end-deploy --outcome aborted`
   oder Admin-Portal → System → Wartung → Fenster «Update» freigeben. `status` zeigt offene
   Deploy-Fenster.
5. Begin-Fehler sind nur Warnungen. Abschalten: `HOCX_DEPLOY_MAINTENANCE=0
   ./scripts/deploy.sh <test|prod>`.
6. Systemmonitoring: die Prüfung `deploy_maintenance` (Adminportal → System, ntfy) warnt, wenn ein
   Deploy-Fenster länger als 30 Minuten aktiv ist, kritisch ab 2 Stunden.

Tests: `tests/test_maintenance_cli.py`, `tests/test_traefik_config_service.py` (Backend),
Reihenfolge in `deploy.sh` in `scripts/tests/test_maintenance_page.sh`; der Live-Test prüft mit
`MTEST_TENANT_FILE=<datei>` zusätzlich eine generierte `tenant-domains.yml`.

## 21. Plattform-Admin-Zugang (OpenZiti, Admin-Gate)

Das Plattform-Admin-Panel (`/admin…`, API `/api/admin…`) ist **ausschliesslich** über
`https://<TRAEFIK_ADMIN_DOMAIN>` auf Traefiks Entrypoint `adminsecure` erreichbar. Dessen Host-Port
(`TRAEFIK_ADMIN_PORT`, Default 8443) ist nur an `127.0.0.1` gebunden; erreichbar ist er nur über den
OpenZiti-Tunnel. Seit dem Auth-Audit (SEC-AUTH-001) ist das auf mehreren Ebenen abgesichert:

1. **Router:** Kein öffentlicher Router (Haupt-, Abgabebox-, Docs-, Website-, Mandanten-Domains)
   matcht `/admin` oder `/api/admin` (`!PathPrefix` in den Labels und in `tenant-domains.yml`).
   Mandanten-Domains, die einer Systemdomain gleichen oder Subdomain der Admin-Domain sind, werden
   bei Anlage, Prüfung und Import abgelehnt und beim Generieren übersprungen.
2. **Sperr-Router** `admin-block` (`infra/traefik/dynamic/admin-isolation.yml`, versioniert): auf
   `websecure` mit höchster Priorität für jeden Host, antwortet mit 404 ohne Backend.
3. **Gate-Header und Quelle:** Die Admin-Router setzen `X-Hocx-Admin-Gate` auf `ADMIN_GATE_SECRET`
   (Middleware `admin-gate@file` in `infra/traefik/dynamic/admin-gate.yml`, eine Kette). Davor
   lässt `admin-gate-source` nur die Quelladresse des Ziti-Tunnels zu: Über die Docker-
   Portweiterleitung von `127.0.0.1:<TRAEFIK_ADMIN_PORT>` sieht Traefik das Gateway des Netzes
   `<projekt>_edge`; ein Container im selben Netz, der `traefik:8443` direkt anspricht, bekommt
   403. Traefik hängt nur im Netz `<projekt>_edge` (mit Frontend, Admin-Frontend, Backend,
   Abgabebox, Docs), nicht im Netz von Datenbank und Workern; die Datenbank läuft ohne NET_RAW.
   `deploy.sh` ermittelt das Gateway von `<projekt>_edge` nach `compose up`; abweichend über
   `HOCX_ADMIN_SOURCE_CIDRS` (Komma-Liste, IPv4 mindestens /16, IPv6 mindestens /48).
   `admin-gate.yml` ist 0640 (Deploy-Benutzer), das Verzeichnis `infra/traefik/dynamic` 3770 mit
   Sticky-Bit: das Backend ersetzt nur seine eigene `tenant-domains.yml`. `verify_release.sh`
   vergleicht `admin-gate.yml` mit dem erwarteten Inhalt und prüft die versionierten Dateien
   (`git diff`). `websecure` und `adminsecure` entfernen einen von aussen
   mitgeschickten Header zuerst (`admin-gate-strip@file`).
4. **Backend** (`app/core/admin_gate.py`, äusserste Middleware): `/api/admin/*` nur mit korrektem
   Gate-Header und Host = Admin-Domain, sonst 404. Der Next.js-Server reicht Gate-Header und Host bei
   serverseitigen Admin-Aufrufen weiter (`frontend/lib/admin-gate.ts`), kennt das Secret aber nicht.
5. **Frontend:** Das Admin-Panel läuft als eigener Dienst `admin-frontend` (gleiches Image,
   `HOCX_FRONTEND_ROLE=admin`), nur hinter dem Admin-Entrypoint. Das öffentliche Frontend
   (`HOCX_FRONTEND_ROLE=public`) liefert `/admin` nie aus und reicht nie einen Gate-Header weiter
   (`frontend/proxy.ts`, `frontend/lib/admin-gate.ts`). Der Gate-Header geht nur an ein internes
   `INTERNAL_API_URL` (`deploy.sh` bricht sonst ab). Das Admin-Session-Cookie ist host-only und
   `SameSite=Strict`.
6. **Deploy/Verify** (`scripts/lib/traefik_checks.sh`): prüft über den Admin-Entrypoint
   `GET /api/admin/auth/health` (öffentlich, ohne Session) und über den öffentlichen Entrypoint, dass
   `/api/admin/…` und `/admin/…` auf Haupt-, Abgabebox-, Admin-, Docs-, Website- und einer
   Mandanten-Domain (`HOCX_VERIFY_TENANT_DOMAIN` oder die erste aus `tenant-domains.yml`, falls
   lesbar) 404 **mit** `X-Hocx-Admin-Block: 1` liefern - auch `/api/%61dmin/…`, `//api/admin/…` und
   `POST /api/admin/auth/login`, für alle aktiven Mandanten-Domains (aus dem Backend-Container,
   höchstens `HOCX_VERIFY_TENANT_DOMAIN_LIMIT`, Standard 20). Zusätzlich dürfen im
   Traefik-Dateiprovider-Verzeichnis nur `security.yml`, `admin-isolation.yml`, `admin-gate.yml`
   und `tenant-domains.yml` liegen (das Backend kann dort schreiben; ein eigenes Unterverzeichnis
   ginge nicht, weil Traefik Unterverzeichnisse nicht beobachtet). Sonst scheitert der Deploy mit
   Rollback.

**Secret:** `ADMIN_GATE_SECRET` (64 Hex) erzeugt `scripts/lib/env_migrate.sh` beim ersten Deploy
einmalig in der `.env`. `deploy.sh` schreibt bei jedem Deploy `.secrets/admin_gate_secret` (nur für
das Backend) und `infra/traefik/dynamic/admin-gate.yml` (0660, Gruppe 5001, nicht im Repo, kein
Docker-Label - sonst sähe man den Wert per `docker inspect`). Traefik lädt die Datei per `watch`
selbst; die geänderte `infra/traefik/traefik.yml` (Strip-Middleware an den Entrypoints) übernimmt
`deploy.sh` mit einem automatischen Traefik-Neustart (`sync_traefik_static_config`).
Secret rotieren: Wert in `.env` ersetzen (`openssl rand -hex 32`), `./scripts/deploy.sh <env>`.

**Fehlerbilder:**

- *Admin-Panel/-API überall 404, Fehlerprotokoll «ADMIN_GATE_SECRET fehlt»*: Backend läuft in
  production/test ohne Secret (fail closed). `.env` prüfen, neu deployen.
- *Admin-API 404, Admin-Seiten laden aber*: `admin-gate.yml` fehlt oder enthält einen anderen Wert
  als `.secrets/admin_gate_secret` (z. B. nach einer Rotation ohne Deploy). `deploy.sh` erneut
  laufen lassen. Traefik-Log: `middleware "admin-gate@file" does not exist` → Datei fehlt oder ist
  für Gruppe 5001 nicht lesbar.
- *Admin-API 403 über den Ziti-Zugang*: Quelladresse passt nicht (anderer Tunnel-Endpunkt, Netz neu
  erstellt ohne Deploy). `docker logs <traefik>`/Zugriff prüfen, `HOCX_ADMIN_SOURCE_CIDRS` setzen oder
  `deploy.sh` erneut laufen lassen.
- *Admin über die Hauptdomain erreichbar*: darf nie sein - `traefik_checks.sh` schlägt dann Alarm.
  `infra/traefik/dynamic/admin-isolation.yml` vorhanden? `docker logs <traefik>` auf Fehler im
  Dateiprovider prüfen (ein YAML-Fehler in einer Datei dort legt alle Datei-Middlewares lahm).
- **Entwicklung:** ohne `ADMIN_GATE_SECRET` und mit `HOCX_ENVIRONMENT=development` ist das Gate offen
  (kein OpenZiti-Einstieg, Next-Rewrite statt Traefik). `scripts/dev.sh` legt eine Entwicklungs-
  `admin-gate.yml` an, falls sie fehlt (für `--profile edge`). Die Quellcode-Instanz
  (`docker-compose.yml`) mit `HOCX_ENVIRONMENT=production` startet ohne `ADMIN_GATE_SECRET` und
  `TRAEFIK_ADMIN_DOMAIN` nicht; Produktion läuft über den Release-Stack (`deploy.sh`).
- **Tests:** `scripts/tests/test_admin_isolation.sh` (statisch, Labels, Secret-Verdrahtung) und
  `scripts/tests/test_admin_isolation_live.sh` (echter Traefik in Wegwerf-Containern).

## 22. Admin-Anmeldung: Passwort + Passkey, Notausgang

Seit Migration `0205_admin_passkey_only` melden sich Plattform-Admins **nur** mit Passwort und
Passkey an (WebAuthn, `userVerification: required`). TOTP und das Admin-SSO (OIDC) gibt es nicht
mehr. RP-ID ist die Admin-Domain (`TRAEFIK_ADMIN_DOMAIN`), erwarteter Origin fest
`https://<Admin-Domain>` - nie aus Headern des Clients. Über OpenZiti wird die Admin-Domain ohne
Port aufgerufen; ein Aufruf über den Host-Port (`…:8443`) wird für Passkeys nicht unterstützt.
Ausserhalb der Entwicklung startet die API ohne `TRAEFIK_ADMIN_DOMAIN` und `ADMIN_GATE_SECRET`
(≥ 32 Zeichen) gar nicht.

- **Erster Login / nach dem Update / neues Konto:** Nach dem Passwort verlangt die Login-Seite
  zwingend die Einrichtung eines Passkeys (Trust on first use). Erst danach gibt es eine Session;
  vorher erreicht das Konto keine andere Admin-API.
- **Frist für die Ersteinrichtung (1.9.1, Security-Audit B-02):** Ein Konto ohne Passkey darf den
  ersten Passkey nur innerhalb von `ADMIN_PASSKEY_SETUP_HOURS` (Standard 72 h) ab Anlage bzw.
  Freigabe selbst einrichten (`platform_admin.passkey_setup_until`). Danach lehnt der Login nach dem
  Passwort mit `passkey_setup_expired` ab - das Passwort allein genügt dann nicht mehr. Neu
  freigeben: eine Owner-Person setzt im Panel ein neues Passwort oder reaktiviert das Konto (beides
  mit Passkey bestätigt), oder auf dem Host `admin_cli allow-passkey-setup` (siehe unten);
  `reset-passkeys` setzt die Frist ebenfalls neu. Beim Update auf 1.9.1 bekamen bestehende Konten
  ohne Passkey 7 Tage. Der Systemcheck «Admin-Konten ohne Passkey» warnt nach 24 h und zählt
  abgelaufene Fristen. Auch das Bootstrap-Konto aus `INITIAL_ADMIN_PASSWORD` hat die Frist ab dem
  ersten Start: bei einer neuen Installation innerhalb von 72 h anmelden, sonst zuerst
  `allow-passkey-setup`. Seit 1.17 meldet jede Ersteinrichtung sich sofort bei allen anderen
  Owner-Personen (Admin-Alarm «Passkey hinzugefügt», Mail und ntfy); unerwartet → Konto deaktivieren
  und `reset-passkeys`.
- **Weitere Passkeys** (empfohlen: zweites Gerät oder Sicherheitsschlüssel): Profil-Dialog
  (`/admin/security`). Der letzte Passkey lässt sich nicht entfernen. Sicherheitsschlüssel ohne
  PIN/Biometrie funktionieren nicht - die Nutzerverifikation ist Pflicht.
- **Passkey-Bestätigung (Step-up)** zusätzlich zur Session, gebunden an genau die eine Anfrage
  (Methode, Pfad, SHA-256 des Bodys; `app/core/admin_step_up.py`):
  Passkey hinzufügen/entfernen, Admin anlegen/ändern (Rolle, Passwort, Deaktivieren),
  Mandanten-Konten anlegen/ändern/löschen und ihre Rolle setzen, Benachrichtigungs- und
  E-Mail-Einstellungen (SMTP, ntfy, Status-Token), Mandant löschen/bereinigen/klonen,
  Mandanten-Export, MFA eines Mandanten-Kontos zurücksetzen,
  Speicherprofil löschen, Speicher-Migration anlegen/umschalten/fehlende Objekte akzeptieren,
  Generation endgültig löschen, Backup-Einstellungen, Wiederherstellung, Feature-/Plan-/
  Speicherpaket-Änderungen (Feature ändern, Plan/Paket löschen, Katalog-Import). Alle übrigen
  mutierenden Admin-Routen stehen begründet in `backend/tests/test_admin_step_up.py` (EXEMPT); eine
  neue Route ohne Bestätigung und ohne Begründung lässt die Tests scheitern.
- **Gesperrter Passkey:** Läuft der Zähler eines Passkeys zurück (geklonter Schlüssel?), wird er
  gesperrt (gilt für Login und Bestätigungen nicht mehr); Systemcheck «Admin-Passkeys» kritisch,
  Eintrag im Fehlerprotokoll. Schlüssel prüfen, dann den gesperrten Passkey in den
  Kontoeinstellungen entfernen (Bestätigung mit einem anderen Passkey) oder, falls es der einzige
  war, Notausgang `reset-passkeys`.
- **Prüfadresse** für Deploy, `verify_release.sh` und die Wartungsseite:
  `GET https://<Admin-Domain>/api/admin/auth/health` → `{"status":"ok"}` (ohne Session, ohne DB).
  `/api/admin/auth/oidc/public-config` gibt es nicht mehr.

**Notausgang** (Passkey oder Passwort verloren, letzter Admin ausgesperrt) - nur auf dem Host:

```bash
docker compose -p <projekt> exec backend python -m app.admin_cli reset-passkeys --email <admin-email>
docker compose -p <projekt> exec backend python -m app.admin_cli reset-password --email <admin-email>
docker compose -p <projekt> exec backend python -m app.admin_cli allow-passkey-setup --email <admin-email>
docker compose -p <projekt> exec backend python -m app.admin_cli set-role --email <admin-email> --role owner
docker compose -p <projekt> exec backend python -m app.admin_cli activate --email <admin-email>
docker compose -p <projekt> exec backend python -m app.admin_cli deactivate --email <admin-email>
```

`allow-passkey-setup` gibt die Ersteinrichtung für ein Konto ohne Passkey erneut frei (neue Frist
ab jetzt). `set-role`/`activate`/`deactivate` (1.9.1, Audit B-07) sind der Notausgang, wenn kein
aktives Owner-Konto mehr übrig ist; sie halten dieselben Regeln wie das Panel (mindestens ein
aktives Konto und ein aktiver Owner) unter einer Sperre aller Admin-Zeilen, `deactivate` beendet die
Sessions, `activate` eines Kontos ohne Passkey öffnet die Einrichtungsfrist neu. Alle schreiben den
Audit-Eintrag mit `actor_email = cli` und erscheinen im Check «Sicherheitsereignisse».

`reset-passkeys` löscht alle Passkeys des Kontos, `reset-password` setzt ein neues zufälliges
Passwort und zeigt es genau einmal an. Beide beenden alle Sessions und offenen Login-Vorgänge,
löschen die Sperrzähler des Kontos und schreiben den Audit-Eintrag (`actor_email = cli`) in
derselben Transaktion. Nach `reset-passkeys` richtet das Konto beim nächsten Login nach dem Passwort
einen neuen Passkey ein - wer in diesem Moment das Passwort kennt, kann das tun. Deshalb sofort
selbst anmelden (bei Verdacht vorher `reset-password`).

### Plattform-Admin-Rollen (1.20, RBAC Phase 1)

Fünf feste Rollen (`backend/app/core/platform_admin_catalog.py`, `ROLES`): `owner` (alles, auch Admins
verwalten), `technical` (Betrieb: Status, Jobs, Fehler, Wartung, Speicher, Backups ohne Wiederherstellen
und ohne Einstellungen), `customer_support` (Organisationen betreuen, Konten lesen, Zugangslink senden),
`billing` (Cashflow, Abo/Pakete, Paketanfragen) und `readonly` (genau der Lesestand der früheren Rolle
`support`). Beim Update auf 1.20 wird `owner` zu Owner und `support` zu «Nur lesen» (Migration 3060),
niemand gewinnt oder verliert etwas; danach gezielt vergeben:

```bash
docker compose -p <projekt> exec backend python -m app.admin_cli set-role --email <admin-email> --role technical
```

Jede Route der Admin-Konsole prüft ihr Recht zentral (`core/admin_security.py::require_platform_route_permission`);
ohne Recht antwortet sie 403 und schreibt gedrosselt `admin.authz_denied` ins Audit-Log. Vergeben werden
Rollen nur von Owner-Konten, nie an sich selbst; den letzten aktiven Owner hält zusätzlich ein
Datenbank-Trigger. **Rückweg für eine Version:** `PLATFORM_RBAC_ENFORCE=false` in `.env` und
`scripts/deploy.sh` - dann gilt wieder das Modell bis 1.19 (Owner = alles, alle anderen nur lesen).

### Eigene Datenbankrolle der Plattform-Konsole (1.20, A-10)

Die Plattform-Konsole (`/api/admin/*`, `admin_cli`, Start-Admin) verbindet sich mit der eigenen Rolle
`hocx_platform_admin` über einen eigenen Pool (`PLATFORM_ADMIN_DATABASE_URL`, Migration 3080); die
Mandanten-API bleibt bei `hocx_app`. `hocx_app` darf Admin-Konten nur lesen (ohne Passwort-Hash), Rollen
nur lesen und bei Vier-Augen-Anträgen nur den Status ändern. Beim Update erzeugt `deploy.sh`
(`env_migrate.sh`) `PLATFORM_ADMIN_DB_PASSWORD` und `PLATFORM_ADMIN_DATABASE_URL` selbst und gleicht das
Rollenpasswort ab - kein Schritt von Hand. In der Produktion startet das Backend ohne die URL nicht;
nur in der Entwicklung (`HOCX_ENVIRONMENT=development`) nutzt die Konsole ohne sie mit Warnung die Owner-URL,
sonst bleibt sie bei `hocx_app` und Änderungen an Admin-Konten scheitern (Quellcode-Instanz mit älterer
`.env`: beide Werte ergänzen). Grenze: beide Passwörter liegen im selben Backend-Prozess.

### Vier-Augen-Prinzip (1.20, RBAC Phase 1)

Unumkehrbare und abflussrelevante Aktionen (Liste `FOUR_EYES` in `backend/app/core/platform_admin_catalog.py`:
Organisation bereinigen/zur Löschung vormerken, exportieren/klonen/Finanzarchiv, Wiederherstellen, Admin anlegen/zum Owner
machen/Passwort setzen/Owner reaktivieren, Pseudonym auflösen/Sicherheitsexport, Speicher migrieren oder endgültig löschen, Backup-Einstellungen/Schutz
verkürzen, Alarmkanäle) laufen in drei Schritten: Owner A löst aus und bestätigt mit Passkey → es entsteht ein
Antrag mit 8-stelligem Code (Alarm an die anderen Owner und ntfy) → eine **andere** Owner-Person gibt unter
Adminportal › Freigaben frei (eigener Passkey) **oder** der Betreiber auf dem Server → A löst dieselbe Aktion mit
denselben Angaben innerhalb von 60 Minuten erneut aus (erneuter Passkey). Anträge verfallen nach 24 h (Job
`admin_approval_expiry`). Mit nur einem Owner ist die Server-Konsole der einzige Weg:

```bash
docker compose -p <projekt> exec backend python -m app.admin_cli approve                 # offene Anträge
docker compose -p <projekt> exec backend python -m app.admin_cli approve <CODE> --note "telefonisch bestätigt"
docker compose -p <projekt> exec backend python -m app.admin_cli approve <CODE> --reject
```

Einen zweiten Owner legt man am einfachsten über die Server-Konsole an (das Anlegen im Panel braucht selbst eine
Freigabe):

```bash
printf '%s' "$PASSWORT" | docker compose -p <projekt> exec -T backend python -m app.admin_cli \
  create-admin --email <adresse> --display-name "<Name>" --role owner
```

Audit: `admin.approval_requested|approved|rejected|cancelled|expired|executed`. Antwort der Aktion ohne
gültige Freigabe: 409 `admin_approval_required` (das Panel zeigt den Code und den nächsten Schritt).

**Benutzerkonto mit Login anlegen** (seit 1.5.1 setzt das Admin-Panel keine Passwörter mehr, dort
gibt es «Einladung senden» bzw. «Zurücksetzungslink senden»; die CLI ist für Testumgebungen wie
`scripts/e2e.sh` und Notfälle ohne Mailversand). Passwort nur über stdin, nie als Argument:

```bash
printf '%s' "$PASSWORT" | docker compose -p <projekt> exec -T backend python -m app.admin_cli \
  create-user --tenant-name "<Mandant>" --email <adresse> --role reader
```

## 23. Anmeldeschutz (Auth-Audit 2026-11-20)

Code: `backend/app/auth_security/` (Zähler und Schichten `guard.py`, Risk Engine `risk.py`,
IP-Sperren `blocks.py`, Sessions `sessions.py`, Step-up `step_up.py`, Alarme `threats.py`,
Ereignisse `events.py`), gemeinsame Zähler-Primitive `backend/app/core/rate_limit.py`.

### Was passiert bei einer Anmeldung

1. Quelle gesperrt (automatisch/manuell)? → 429 `source_blocked` (bekannte Geräte ausgenommen).
2. Versuchsrate je Quelle (GCRA: IPv4 /32 und /24, IPv6 /64, /48 und /32) → 429 `rate_limited`.
3. Zähler **vor** der Passwortprüfung (Lua, atomar): Konto+Quelle (`AUTH_ACCOUNT_IP_FAILURES`, 10/15 min,
   hart), Konto (`AUTH_ACCOUNT_FAILURES_CHALLENGE` 30 → zusätzliche Prüfung,
   `AUTH_ACCOUNT_FAILURES_KNOWN_ONLY` 100 → unbekannte Geräte nur noch mit Faktor/E-Mail-Code), Quelle
   (`AUTH_IP_FAILURES_SOFT/HARD` 20/60), Netz (IPv4 /24, IPv6 /48 mit Faktor `AUTH_NET6_FACTOR` 4;
   `AUTH_NET_FAILURES_SOFT` 60/15 min, `AUTH_NET_FAILURES_HARD_HOUR` 300/h), je Gerät (10/15 min,
   danach verliert ein bekanntes Gerät seine Ausnahme), global (Angriffsmodus ab
   `AUTH_GLOBAL_ATTACK_MIN` 100/15 min und 5 × gewohnte Rate; endet von selbst, sobald die
   Fehlversuche im gleitenden 15-min-Fenster abklingen).
4. Risk Engine (Score 0-100, Gründe im Ereignis): normal → wie bisher; moderat/hoch → zweiter Faktor,
   ohne Faktor ein **Code per E-Mail**; kritisch → diese Verbindung 30 min abgewiesen.
5. Erfolg: Gerät wird als bekannt gespeichert (Cookie `__Host-hocx_device`, 90 Tage), Session im Register
   (`auth_session`), Ereignis `login.success`, ggf. Mail an die Person.

**Bekannte Geräte** sind von der Kontosperre und den Quellgrenzen ausgenommen: ein Angreifer kann die
Inhaberin nicht mehr aussperren. Eine Geräte-ID wird nur an ein Konto gebunden, wenn sie bei diesem Konto
neu ausgestellt wurde; das Gerät, auf dem «Passwort vergessen» abgeschlossen wird, gilt danach als bekannt.

**Passwort vergessen** (`POST /api/auth/password-reset/request`, immer 202): je Quelle 10 Anfragen in
15 min (sonst 429 nur für diese Quelle), je Adresse und je Adresse+Quelle höchstens 3 Mails pro Stunde.
Haben Fremde das Adress-Kontingent aufgebraucht, bekommt die Inhaberin von einem **bekannten Gerät
ihres Kontos** (signiertes Cookie `__Host-hocx_device`, Eintrag in `auth_known_device` dieses Kontos)
trotzdem eine Mail: eigenes Kontingent von 3 Mails pro Stunde je Gerät (höchstens 6 pro Stunde und Konto). Konto und Gerät prüft erst die
Hintergrundaufgabe nach der Antwort - Antwort und Laufzeit verraten nichts. Fremde, gefälschte oder einem
anderen Konto gehörende Gerätecookies bekommen kein Zusatzkontingent.

**Ohne E-Mail-Versand** gilt: Konten mit zweitem Faktor werden nie abgewiesen (der Faktor ist die Prüfung).
Konten ohne Faktor auf unbekanntem Gerät werden nur bei Quellsignalen (L1/L2) oder über L5 abgewiesen
(429 `login_denied`, gleich für falsches und richtiges Passwort); der Angriffsmodus allein weist nie ab.
**E-Mail-Versand einrichten** (Adminportal → Benachrichtigungen), dann bekommen diese Fälle einen Code.

**E-Mail-Versand gestört** (ab 1.5.1, `app/notifications/delivery_status.py`): Jeder Versandversuch
(Benachrichtigungen, Login-Code, Test-Mail) meldet Erfolg/Fehler zentral. Ab dem ersten Fehler seit dem
letzten Erfolg gilt der Versand als gestört (Ausnahme: einzelne abgelehnte Empfängeradressen erst ab drei
in Folge, und dann nur als Warnung). Solange er gestört ist, bekommen Anmeldungen, die einen Mailcode
bräuchten, sofort 503 `auth_email_unavailable` («Anmeldung aktuell nicht möglich, wende dich an deinen
Administrator»); höchstens ein Login je Minute versucht den Versand echt. Bekannte Geräte und Konten mit
zweitem Faktor sind nicht betroffen - **ausser** Konten ohne zweiten Faktor, deren Passwort seit 1.5.2 als
geleakt markiert ist (Leak-Prüfung beim Login): sie brauchen bei jeder Anmeldung den Mailcode, auch auf
bekannten Geräten, und sind während einer Störung ausgesperrt. Je nach Verbreitung schwacher Passwörter
kann das viele Konten treffen; Abhilfe ist die Behebung der Störung (nicht das Abschalten der Prüfung).
Einzelne Personen können ein neues Passwort über die Verwaltung bekommen (Zurücksetzungslink ebenfalls
per Mail) oder einen zweiten Faktor einrichten, sobald sie wieder angemeldet sind. `/admin/system` zeigt die Prüfung «E-Mail-Versand» (kritisch, ntfy-
Problem `email:smtp:<grund>`), das Fehlerprotokoll den ersten Fehler je Fehlerklasse (danach stündlich).
Behebung: Adminportal → Einstellungen → Benachrichtigungen, SMTP prüfen, Test-Mail senden; der erste
Erfolg hebt die Störung auf. Bei Verbindungs-, TLS- und Anmeldefehlern prüft zusätzlich der Loop
`notification_dispatch` jede Minute die Verbindung (ohne Mail) und hebt die Störung selbst auf.

### Einstellungen (`.env`, Startwerte aus dem Audit)

| Variable | Standard | Wirkung |
|---|---|---|
| `AUTH_RISK_MODE` | `enforce` | `monitor`: Risk Engine nur protokollieren (Zähler-Sperren gelten weiter) |
| `AUTH_SESSION_IDLE_MINUTES` / `AUTH_SESSION_ABSOLUTE_HOURS` | 480 / 336 | Inaktivität / absolute Dauer einer Session |
| `AUTH_STEP_UP_MFA_MINUTES` / `AUTH_STEP_UP_ADMIN_MINUTES` | 10 / 15 | Höchstalter der letzten starken Anmeldung für Faktor-Änderungen bzw. Rollen, Exporte, Sicherheitseinstellungen |
| `AUTH_ACTION_CONFIRM_TTL_SECONDS` | 120 | Gültigkeit der Bestätigung im Vorgang (1.13, Abschnitt 42) |
| `AUTH_EMAIL_CHANGE_HOLD_HOURS` | 24 | Haltefrist neue Login-Adresse für Konten ohne zweiten Faktor |
| `AUTH_RESET_COOLDOWN_HOURS` | 48 | Sperrfrist sensibler Aktionen nach «Passwort vergessen» ohne Faktor (0 = aus) |
| `AUTH_PASSKEY_GRACE_DAYS` | 3 | Übergangsfrist der Passkey-Pflicht für bestehende Konten |
| `AUTH_NEW_FACTOR_COOLDOWN_HOURS` | 24 | Abkühlung eines neuen Faktors aus neuer Sitzung/unbekanntem Gerät (0 = aus) |
| `AUTH_EVENT_RETENTION_DAYS` | 90 | Aufbewahrung `auth_event` |
| `AUTH_ACCOUNT_IP_FAILURES`, `AUTH_ACCOUNT_FAILURES_CHALLENGE`, `AUTH_ACCOUNT_FAILURES_KNOWN_ONLY` | 10, 30, 100 | Konto-Schichten L4/L5 |
| `AUTH_IP_FAILURES_SOFT/HARD`, `AUTH_NET_FAILURES_SOFT`, `AUTH_NET_FAILURES_HARD_HOUR` | 20/60, 60, 300 | Quell-Schichten L1/L2 |
| `AUTH_GLOBAL_ATTACK_MIN` | 100 | Angriffsmodus (L7) |
| `AUTH_BLOCK_STRIKES`, `AUTH_BLOCK_MINUTES` | 3, `60,360,1440` | Automatische Sperre nach Strikes in 24 h, Dauer je Wiederholung (max. 24 h) |
| `AUTH_DEVICE_TTL_DAYS` | 90 | Lebensdauer «bekanntes Gerät» |
| `AUTH_SECRET_PREVIOUS` | leer | Schlüsselrotation (unten) |
| `AUTH_LEGACY_COOKIE_UNTIL` | leer (= Start + 72 h) | bis wann der bisherige Cookie-Name `hocx_session` noch gelesen wird |
| `AUTH_NET6_FACTOR` | 4 | IPv6: L2-Grenzen je /48 = Netz-Grenzen × Faktor |
| `SECURITY_ALERT_ADMIN_LOGINS` | `true` (neu) | jede Plattform-Anmeldung meldet sich im Check «security» |
| `PASSWORD_LEAK_CHECK` | `on` | Leak-Prüfung neuer Passwörter: `on` (HIBP-Range-API, Rückfall lokale Liste), `local-only`, `off` |
| `PASSWORD_LEAK_MIN_COUNT` | 1 | ab so vielen Vorkommen in HIBP abgelehnt |
| `PASSWORD_LEAK_FETCH_PER_MINUTE` | 600 | höchstens so viele HIBP-Abfragen je Minute (alle Prozesse), darüber lokale Liste |
| `PASSWORD_BREACH_RECHECK_DAYS` | 30 | Leak-Prüfung beim Login (1.5.2): Nachtjob `password_breach_recheck` merkt Konten mit älterer Prüfung vor, die nächste Anmeldung prüft ohne Cache |
| `GEOIP_AUTO_UPDATE` | `true` | Job `geoip_update` lädt DB-IP «IP to Country Lite» monatlich (`false`: kein Download) |

Weitere Werte (Body-Limit 16 KiB für `/api/auth/*`, GCRA-Raten, Alarmschwellen `AUTH_ALERT_*`) stehen in
`backend/app/core/config.py` und können bei Bedarf ebenfalls gesetzt werden (Allowlist in
`scripts/lib/env.sh` und `docker-compose.release.yml` ergänzen).

### Leak-Prüfung neuer Passwörter (SEC-AUTH-015)

Jeder Setzpfad (Einladung, Passwort vergessen, Profil, Verwaltung, Plattform-Admin-Konten) prüft nach
der Stärkeregel, ob das Passwort aus einem Datenleck bekannt ist (`backend/app/core/password_leak.py`,
Antwort 400 `password_leaked`). Standard: Range-API von «Have I Been Pwned» mit k-Anonymität - nur die
ersten **5 Hex-Zeichen** des SHA-1 gehen an `api.pwnedpasswords.com` (Header `Add-Padding: true`,
User-Agent `hocx-password-check`, Timeout 2 s), Antwort je Präfix 1 h im Redis. Nicht erreichbar →
lokale Liste im Image (`backend/app/core/leaked_passwords.bin`, rund 74 000 SHA-1-Präfixe der
häufigsten geleakten Passwörter ab 12 Zeichen aus SecLists, MIT; neu erzeugen mit
`python3 scripts/build-leaked-password-list.py`). Fehlt beides, wird das Passwort angenommen (Warnung im
Log, Check `password_leak` im Systemmonitor). Anmeldungen prüfen nie gegen HIBP.

Ausgehend braucht das Backend dafür HTTPS zu `api.pwnedpasswords.com`; ohne Internetzugang
`PASSWORD_LEAK_CHECK=local-only` setzen.

### Länder-Geolocation (Signal «neues Land»)

Der job-worker lädt monatlich DB-IP «IP to Country Lite» (CC BY 4.0, ohne Konto,
`https://download.db-ip.com/free/dbip-country-lite-JJJJ-MM.mmdb.gz`), prüft die Datei gegen die SHA1-Prüfsumme
der offiziellen Download-Seite (`https://db-ip.com/db/download/ip-to-country-lite`; ohne passende Prüfsumme
wird nichts übernommen), dann inhaltlich (Typ «Country», IPv6-Baum, Grösse, Erstelldatum, Stichproben) und ersetzt die alte atomar im Volume `geoip_data`
(`/var/lib/hocx/geoip`, Backend nur lesend). Job `geoip_update` unter `/admin/jobs` (täglicher Tick,
Download nur bei neuer Monatsausgabe). Gespeichert wird nur der Ländercode (`auth_event.src_country`,
`auth_session.country`, `auth_known_device.last_country`, Migration `0215_auth_geo_country`), nie die IP;
Löschfristen wie die Anmeldeereignisse bzw. Sessions/Geräte. Risk Engine: Land in 90 Tagen erfolgreicher
Anmeldungen nie gesehen → `new_country` (10 Punkte, allein nie entscheidend; ohne frühere Anmeldung mit
Land kein Signal). Fehlt die Datei, entfällt das Signal still (Check `geoip`: «nicht eingerichtet», kein
Alarm). Ohne Internetzugang `GEOIP_AUTO_UPDATE=false` und die MMDB-Datei bei Bedarf selbst ins Volume
legen (`docker compose cp … job-worker:/var/lib/hocx/geoip/dbip-country-lite.mmdb`).

### Notfallzugang und Entsperren

Im Backend-Container (`docker compose exec backend …`):

```bash
python -m app.auth_security.cli list                    # aktive IP-Sperren (nur Pseudonyme)
python -m app.auth_security.cli unblock-ip 203.0.113.7  # Sperre einer Adresse, ihres /24 und ihres Netz-Fingerprints aufheben
python -m app.auth_security.cli unblock <subject>       # Sperre per Pseudonym aus "list"
python -m app.auth_security.cli reset-account person@example.org   # Fehlversuchszähler eines Kontos löschen
python -m app.auth_security.cli attack-mode-off         # Angriffsmodus 1 h aussetzen
```

Dieselben Sperren sind über `/api/admin/auth-security/blocks` (Plattform-Admin, nur Owner) lesbar,
setzbar (Stufe 5, Begründung + Ablauf, max. 30 Tage), verlängerbar (`…/blocks/{subject}/extend`, macht
auch eine automatische Sperre zur manuellen Stufe 5) und aufhebbar - jeweils mit Passkey-Bestätigung
(`security-block`); jedes Setzen/Verlängern/Aufheben erzeugt ein Ereignis `block.set`/`block.clear`
(gekürztes Subjekt, Admin, ab 1.6 Vorfall) und einen Audit-Eintrag.

**Sperren überleben Neustarts (1.19):** Redis läuft flüchtig (tmpfs, ohne Snapshot). Aktive Sperren und
der Wiederholungszähler (7 Tage) liegen deshalb zusätzlich in `auth_source_block`/`auth_block_history`
(Migration 2160, nur Pseudonyme, RLS nur Systemkontext). Nach einem Redis-Neustart bzw. Deploy lädt
der erste Login bzw. die Sperren-Seite die aktiven Sperren automatisch nach (Merker `authsync:blocks`,
höchstens alle 5 Minuten ein Abgleich, nur ein Prozess zugleich). Aufheben (Konsole, `cli unblock`) löscht in der DB und in Redis; danach setzt
der Anmeldeschutz dieselbe Quelle 2 Minuten lang nicht automatisch neu (Grabstein gegen Wettläufe).
Nicht dauerhaft (bewusst): der Zähler «Abgewiesen», die Strike-Zähler (24 h) und die kurzzeitige
Abweisung bei kritischem Risiko. Abgelaufene Zeilen löscht der Job `auth_security_maintenance`.

**Konsole › Sicherheit (1.6):** *Sperren* zeigt die Abwehrleiter (Stufen 1-3 zählen bewusst **Ereignisse** der letzten 24 h -
Fehlversuche, wegen Grenzen abgewiesene Versuche, Zusatzprüfungen -, nicht Quellen, weil es dafür nur
gleitende Redis-Zähler je Quelle ohne Übersicht gibt; 4-5 aktive Sperren), Karten mit Countdown und Zähler «Abgewiesen» (Redis `authblock:hits:*`) und den
Verlauf 7 Tage aus `block.set`/`block.clear` (Ereignisse vor 1.6 haben kein Subjekt und fehlen dort).
*Anmeldeereignisse* filtert mit Pflicht-Zeitraum (max. 14 Tage) nach Pseudonym-Präfixen, Land, Typ,
Ergebnis und Mandant; «Quelle sperren» sperrt den **Netz-Fingerprint** des Ereignisses (Bereich
`net_fp`, dasselbe Pseudonym wie `auth_event.src_net_hash`/`audit_log.ip_hash`, /24 bzw. /48) -
`is_blocked` prüft ihn zusätzlich zu den Zähler-Pseudonymen. *Alarmregeln* zeigt je Regel den Messwert
auch unter der Schwelle, eine Kurve 24 h (Näherung: feste Abschnitte = Fenster der Regel, mind. 15 min,
statt gleitendem Fenster; in der Oberfläche vermerkt) und die Auslösungen 30 Tage (aus `system_health_event`);
Schwellen bleiben `.env`-Einstellungen. Migration `0280_auth_event_subject_index` baut den Index
`(subject_hash, ts)` mit `CREATE INDEX CONCURRENTLY` (ohne Schreibsperre; bei 90 Tagen Aufbewahrung
Sekunden bis wenige Minuten). Bricht sie ab, bleibt ein ungültiger Index zurück, den der nächste Lauf
selbst entfernt und neu baut. Der Plattform-Login ist von den App-IP-Sperren
ausgenommen (Ziti ist der stärkere Nachweis). Wer nicht mehr hineinkommt, obwohl das Konto in Ordnung
ist: vom gewohnten Gerät anmelden (bekannte Geräte sind ausgenommen) oder `reset-account`.

**Konsole › Sicherheit (1.6): Vorfälle und Lagebild.** Der Systemmonitor bündelt jede ausgelöste
Alarmregel zu genau einem offenen Vorfall je Regelschlüssel `auth:<regel>[:<pseudonym>]`
(Migration `0282_security_incidents`, Tabellen `security_incident`, `security_incident_activity`).
Vorfälle schliessen nie von selbst; nach dem Abschliessen eröffnet erst ein neues auslösendes Ereignis
einen neuen. Bearbeiten nur für Owner; je Änderung ein Audit-Eintrag `admin.security_incident_*` mit
Akteur (Notiztext nicht im Audit-Log). Ab 1.12 (Entscheid 2026-12-03) speichern Status, Zuständig/
Übernehmen, Notizen und «Das war ich» **ohne erneuten Passkey** (gedrosselt, 120 Änderungen je Admin und
Stunde); mit Passkey bleiben «Netz sperren (Stufe 5)» (`security-block`), Gerät/Passkey widerrufen,
Admin-Sessions beenden, Mandanten informieren und das Kennzeichen «Datenschutzverletzung»
(`security-incident`). Wechselt ein Vorfall auf «Erledigt» oder «Fehlalarm» (auch über «Das war ich»), bekommen alle
**anderen** aktiven Owner eine Sicherheitsmeldung (nicht abschaltbar; `app/auth_security/incident_notice.py`):
Vorfall-Nummer, neuer Status, Akteur, Zeit und Link `?incident=<id>` (Basis: «Admin-URL» unter
Benachrichtigungen), keine Daten der Betroffenen. Kanal: Plattform-Mail an jede Owner-Adresse; ohne
eingerichtete Mail ersatzweise der ntfy-Kanal. Entprellt wird nur die Wiederholung desselben Abschlusses
(Redis); jedes erneute Schliessen nach Wieder öffnen meldet wieder. Kein Versand bei «Neu», «In
Bearbeitung» oder Wieder öffnen. Gibt es nur einen Owner, entfällt die Meldung. Fehlgeschlagene Zustellungen stehen im Fehlerprotokoll.
Eine unerwartete Meldung ist ein Hinweis auf eine übernommene Session (Vorgehen unten). Verdacht auf eine übernommene Owner-Session: im Audit-Log nach
`admin.security_incident_status`/`_assigned` des Kontos suchen (ungewohnte Fehlalarm-Abschlüsse),
Sitzungen des Admins beenden und die Vorfälle wieder öffnen. Der Vorfall öffnet als Popup über Liste
bzw. Lagebild (`?incident=<id>` öffnet es direkt). Glocke und Nav-Zahl zählen Vorfälle im Status «Neu» (ersetzt die
Quittung aus 1.5.1; 0282 hat aktive Quittungen als «In Bearbeitung» übernommen). Aufbewahrung:
Job `security_incident_retention` (täglich) löscht Vorfälle 365 Tage nach der letzten Aktivität
(`SECURITY_INCIDENT_RETENTION_DAYS`); mit einem Mandanten verschwinden seine Vorfälle (CASCADE).
Als «Datenschutzverletzung» gekennzeichnete Vorfälle bleiben mindestens 730 Tage (Abschnitt 28.7).
ntfy-Meldungen des Anmeldeschutzes verlinken jetzt `/admin/security/incidents`. Das Lagebild
(`/admin/security`) liest `/api/admin/auth-security/situation?range=24h|7d` (30 s Cache). Vorgehen
bei einem neuen Vorfall: übernehmen, «Alle Ereignisse» (Reiter «Beteiligte») prüfen, bei einem fremden Netz ggf. sperren,
mit Begründung «Erledigt» oder «Fehlalarm» setzen. Details: `docs-site/docs/technik/sicherheitsbereich.md`.

**Redis voll (noeviction):** Die Zählerschlüssel sind kurz und laufen nach höchstens 2 h ab; der Check
`auth_protection` warnt ab 70 %. Optional kann ein eigenes Redis nur für die Zähler betrieben werden
(`RATELIMIT_REDIS_URL` in `backend/app/core/config.py`, z. B. mit `maxmemory-policy volatile-lru`):
unter einem Angriff werden dort Zähler verdrängt, statt dass das Haupt-Redis (Login-Tickets) volläuft.
Der Release-Compose bringt diesen Dienst noch nicht mit (offen, Entscheid Betrieb).

**Redis weg/voll:** bekannte Geräte melden sich weiter an (lokale Notgrenze je Prozess, 5/min/IP,
20/min/Konto); unbekannte Geräte bekommen 503 `auth_temporarily_unavailable`; Konten mit zweitem Faktor
brauchen Redis für das Login-Ticket. Bestehende Sessions laufen ohne Redis weiter. Der Check
`auth_protection` wird kritisch (ntfy).

### Alarme (ntfy, Systemstatus)

Check `auth_protection`: Limiter-Ausfälle (kritisch), Redis über 70 % belegt, verlorene Ereignisse,
Anteil Anmeldungen mit privater Quelladresse ≥ 50 % (SEC-AUTH-019: IPv6 über docker-proxy oder zu
weite `TRUSTED_PROXY_CIDRS` - dann teilen sich alle Nutzer einen Zähler; Docker-IPv6 aktivieren bzw.
`TRUSTED_PROXY_CIDRS` auf das Compose-Netz einengen). Probleme `auth:<regel>`: `stuffing` (kritisch),
`spraying`, `account_attack` (Admin: kritisch), `admin_mfa` (kritisch), `admin_new_device`, `blocks`,
`network`, `cross_tenant`, `tenant`, `limiter` (kritisch). Entprellung und «Behoben» wie bei allen
anderen Problemen. Vorgehen bei Stuffing: Angriffsmodus läuft automatisch (unbekannte Geräte brauchen
Code/Faktor); betroffene Konten mit Erfolg aus neuem Netz → Sessions der Person beenden
(`/api/admin/auth-security/events?event_type=login.success`), Passwort zurücksetzen lassen.

**Nach der Anmeldung (1.9.1, Security-Audit D-01/D-05)** - Vorfälle bündeln je Konto-Pseudonym:

- `authz_probe`: ein angemeldetes Mandantenkonto erhält in 10 min mindestens
  `AUTH_ALERT_AUTHZ_DENIALS` (30) Ablehnungen 403/404 (Zähler in Redis je Konto, beim Erreichen ein
  Ereignis `access.denied_burst`, ohne Pfad und IDs). Typisch: Durchprobieren fremder IDs mit einer
  gestohlenen Session oder einem Skript. Vorgehen: Ereignisse des Kontos ansehen, bei Verdacht
  Sessions der Person beenden und den Verein informieren. Falsch-Positiv möglich bei einer
  Oberfläche, die viele veraltete Links abruft - dann Schwelle anheben.
- `rls_violation` (kritisch): Datenbankfehler 42501 (Row-Level-Security bzw. fehlendes Recht),
  Ereignis `access.rls_violation`. Bedeutet: ein Codepfad kam an der Mandantenprüfung vorbei bis zur
  Datenbank, die zweite Linie hat gehalten. Fehlerprotokoll (Traceback, Pfad) prüfen, als Bug
  behandeln.
- `stepup_failures`: mindestens `AUTH_ALERT_STEPUP_FAILURES` (5) falsche Step-up-Bestätigungen eines
  Kontos in 15 min - Hinweis auf eine übernommene Session.
- `privileged_new_country`: Konto mit Verwaltungsrechten meldet sich von unbekanntem Gerät aus einem
  in 90 Tagen nie gesehenen Land an (braucht GeoIP). Person kontaktieren.

Exporte (> 3/h), Restores und Änderungen an Admin-Konten/MFA (inkl. `admin_cli`) meldet weiterhin der
Check `security`. Bei bestätigter Übernahme: Abschnitt 33.

### Sessions und Schlüsselrotation

- Profil › Sicherheit › «Angemeldete Geräte»: einzelne Sessions oder alle anderen abmelden. «Abmelden»
  beendet nur die eigene Session, `/api/auth/logout-all` alle.
- Passwort- oder Faktor-Änderung beendet alle **anderen** Sessions, ein Passwortwechsel vergisst zudem die
  anderen bekannten Geräte; «Passwort vergessen» beendet alle Sessions und vergisst alle Geräte ausser dem,
  auf dem der Reset abgeschlossen wird. Bekannte Geräte lassen sich im Profil einzeln vergessen.
- Sessions auf einer Mandanten-Domain (Domain-Bridge) erben Frische und Ende der Ausgangs-Session und
  enden mit ihr. Sessions von vor dem Update werden bei Passwort-/Faktorwechsel, «Alle anderen
  abmelden» oder Step-up ins Register übernommen, ohne verlängert zu werden.
- **Rotation von `AUTH_SECRET`:** alten Wert in `AUTH_SECRET_PREVIOUS`, neuen in `AUTH_SECRET`,
  `./scripts/deploy.sh`. Sessions und Geräte-Cookies gelten weiter; nach `AUTH_SESSION_ABSOLUTE_HOURS`
  (14 Tage) `AUTH_SECRET_PREVIOUS` leeren und erneut deployen. Pseudonyme (Zähler, Netz-Baselines)
  beginnen nach der Rotation neu - kurz mehr «neues Netz»-Signale, keine Mails dadurch.

### Wartungsjob

«Passwort vergessen»: je Adresse gehen höchstens 3 Mails pro Stunde raus (auch je Quelle 3); weitere
Anfragen bekommen 202 ohne Versand, 429 nur die anfragende Quelle (10 in 15 min).

`auth_security_maintenance` (stündlich, `/admin/jobs`): löscht `auth_event` nach 90 Tagen, beendete
Sessions nach 30 Tagen, Geräte nach 120 Tagen ohne Nutzung und repariert Zähler ohne Ablauf
(`repaired_keys` > 0 im Lauf deutet auf einen Fehler).

## 24. Admin-Konsole, Kennzahlen-Aggregation und Sicherheitsansichten (Admin-Redesign 1.5.0)

**Aufbau:** Das Plattform-Admin ist in sieben Bereiche gegliedert (Übersicht, Mandanten, Benutzer &
Zugänge, Sicherheit, Betrieb, Analysen, Einstellungen); Ctrl+K/⌘K sucht Seiten, Mandanten und Domains
(für owner auch Benutzer, Jobs, Checks, Audit-Codes). Alte Adressen leiten um: `/admin/audit` →
`/admin/security/audit`, `/admin/notifications` → `/admin/settings/notifications` (E-Mail-Versandprotokoll
unter `/admin/operations/delivery`), Profil/Passkeys unter `/admin/account`. `/admin/system` und
`/admin/jobs` bleiben (ntfy-Links).

**Status-Token (Uptime Kuma):** Die Status-URL mit Token wird nur noch direkt nach «Neuen Token
erzeugen» angezeigt (Einstellungen › Benachrichtigungen & E-Mail), danach nur «gesetzt, endet auf …».
Bei Verlust neuen Token erzeugen und in Uptime Kuma eintragen.

**Job `metrics_rollup`** (job-worker, Lock-ID 202600037, Kategorie Wartung, Takt stündlich):
- rechnet fehlende Kalendertage bis gestern (Europe/Zurich) in `platform_metric_daily` und
  `tenant_metric_daily` (RLS) nach, idempotent; der erste Lauf ergänzt 90 Tage rückwirkend aus
  `audit_log`/`created_at`. Speicher, gebuchte Features und MRR gibt es nur ab Einführung (kein Backfill).
- Läuft er nicht (Jobs-Seite «überfällig»), zeigen die Analysen den letzten Stand; ein späterer Lauf holt
  die Lücke ohne Doppelzählung nach. Einen Tag neu rechnen: Zeilen des Tages in beiden Tabellen löschen,
  der nächste Lauf rechnet ihn neu.
- Der Systemmonitor schreibt höchstens alle ~5 min Stichproben nach `system_metric_sample`
  (Aufbewahrung 14 Tage über `log_cleanup`).

**Neue Rechte:** Mandanten-Berechtigung `security.read` (nur Standardrolle «admin») für
Einstellungen › Sicherheit & Anmeldungen (`/tenant-settings/security`, API `/api/auth-security/activity`).
`access.manage` allein reicht dafür nicht mehr; Sitzungen eines Kontos beenden verlangt weiterhin
`access.manage` und eine frische Anmeldung.

**Rechte-Übersicht:** `permissions/route-map.json` führt für Plattform-Routen `admin_level`
(A = jeder Admin, W = owner schreibend, O = owner lesend) und `step_up` (Passkey-Zweck). Eine
Herabstufung erscheint im Diff und gehört begründet in die Commit-Nachricht.

## 25. Upload-Verlauf (1.6)

Migrationen `0250_upload_history`, `0251_capture_change_batches`, `0252_upload_history_abgabebox`
(Tabellen mit RLS, Spalten an `stored_file`/`gallery_upload_job`, zwei Trigger mit SECURITY
DEFINER). Kein neues Secret, keine neue Einstellung, kein neuer periodischer Job (verlassene Vorgänge
schliesst `log_cleanup`). Technik: `docs-site/docs/technik/upload-verlauf.md`.

**Einmal nach dem Update:** Altbestand rekonstruieren (idempotent, je Mandant kurze Transaktionen,
Ausgabe nur Zählungen; darf jederzeit wiederholt oder abgebrochen werden):

```bash
docker compose -p <projekt> <compose-dateien> exec -T backend python -m app.workers.upload_history_backfill
# nur ein Mandant:
docker compose -p <projekt> <compose-dateien> exec -T backend python -m app.workers.upload_history_backfill --tenant <tenant-public-id>
```

Ohne diesen Lauf funktioniert alles; ältere Dateien zeigen dann keinen Upload-Vorgang und lassen sich
nicht über den Verlauf als Ganzes bearbeiten. Last: liest nur Datenbankzeilen (keine Dateien aus S3).

**Kamera-Kürzel:** HKDF je Mandant aus `CAMERA_SERIAL_KEY` (seit 1.9.1; beim Update aus `ADMIN_AUTH_SECRET`
berechnet, die Kürzel bleiben gleich). Wird `CAMERA_SERIAL_KEY` gewechselt, erscheinen ältere und neuere
Fotos derselben Kamera als zwei Geräte; sonst keine Folgen. `ADMIN_AUTH_SECRET` lässt sich unabhängig davon
rotieren.
Für Fotos von vor 1.6 trägt der Job `camera_serial_backfill` (job-worker) die Kürzel selbst nach;
Fortschritt je Verein: `SELECT tenant_id, last_file_id, upper_file_id, checked, keyed, finished_at FROM
camera_serial_backfill WHERE finished_at IS NULL;`. Neu starten für einen Verein (z. B. nach einem
Secret-Wechsel): `UPDATE stored_file SET camera_serial_key = NULL WHERE tenant_id = <id>;` und die
Zeile in `camera_serial_backfill` löschen - der nächste Tick nimmt den Verein neu auf.
Die Seriennummer selbst steht in keiner Datenbankspalte, bleibt aber in den EXIF-Daten der
unverändert gespeicherten Originaldatei (wie vor 1.6, bewusst so entschieden).

**Datenexport:** `Uploads.xlsx` im Vereinsexport enthält neben den Vorgängen die Einträge je Datei
(auch Namen abgelehnter Dateien), Datei-Importe mit Quellpfad und Datumskorrekturen; die Auskunft
einer Person dasselbe für ihre eigenen Vorgänge.

## 26. Foto-Standorte (1.6)

Migration `0260_photo_places`: globale Ortsdaten (`geo_place`, `geo_dataset`, Zwischenablage
`geo_place_import`), Ort je Foto (`photo_location` mit RLS), Rückgängig-Tabellen. Neue DB-Rolle
**`hocx_geo`** nur für den Import der Ortsdaten: sie schreibt die Zwischenablage und führt
`hocx_geo_import_apply` aus, liest `geo_place`/`geo_dataset` und hat keinen Zugriff auf
Mandantentabellen. `hocx_app` liest die Ortsdaten nur. Technik: `backend/UPLOAD_DUPLICATES.md` §16.

**Neues Secret `GEO_DB_PASSWORD` (+ `GEO_DATABASE_URL`).** Upgrade bestehender Installationen:

1. `scripts/deploy.sh` wie gewohnt ausführen. `scripts/lib/env_migrate.sh` ergänzt beide Werte in
   der `.env` (64 Hex-Zeichen, einmalig erzeugt) und meldet «ergaenzt: GEO_DB_PASSWORD»; deploy.sh
   schreibt `.secrets/geo_db_password` (ab 1.9.1 nur Dienst `migrate`, vorher Backend) und `.secrets/geo_database_url`
   (nur job-worker) und bricht ab, wenn das Passwort fehlt oder ein Platzhalter ist.
2. Die Migration legt die Rolle an (fehlt `GEO_DB_PASSWORD` und gibt es die Rolle noch nicht,
   bricht sie ab - wie bei den anderen Rollen). Gibt es die Rolle schon (z. B. beim Restore älterer
   Sicherungen durch den backup-worker), läuft sie ohne Passwort durch und lässt es unverändert.
3. Danach lädt der job-worker die Ortsdaten (Job `geo_places_update`, ~70 MB von
   `download.geonames.org` und `data.geo.admin.ch`, ~1-2 min, ~300 MB in Postgres) und
   `photo_places_resolve` beschriftet den Altbestand in Stücken. Läuft der job-worker in der
   Produktion ohne `GEO_DATABASE_URL` und mit `GEO_PLACES_AUTO_UPDATE=true`, startet er nicht.

Manuelle Installationen ohne deploy.sh (z. B. die Dev-Instanz mit `docker-compose.yml`): vor dem
Update `GEO_DB_PASSWORD` (zufällig, `openssl rand -hex 32`) und
`GEO_DATABASE_URL=postgresql+psycopg://hocx_geo:<passwort>@db:5432/<POSTGRES_DB>` in die `.env`
eintragen. Ohne Netz zu den Quellen: `GEO_PLACES_AUTO_UPDATE=false` und
`docker compose exec job-worker python -m scripts.import_geo_places --geonames-cities … --swissnames …`
(nutzt `GEO_DATABASE_URL`; ausserhalb des Release-Stacks ohne sie den Owner-Zugang aus der `.env`).
Ab 1.9.1 nicht mehr im Backend: es hat weder `GEO_DATABASE_URL` noch die Owner-URL.

Restore auf einen neuen Server: `restore-full` legt `hocx_geo` wie die anderen Laufzeitrollen an,
sofern `GEO_DB_PASSWORD` gesetzt ist (`scripts/lib/restore_from_backup.sh` reicht es durch).
**Passwort wechseln** (die Migration läuft nicht erneut, ein neuer Wert in `.env` allein ändert die
Rolle nicht):

1. In der Datenbank setzen, der Client hasht das Passwort selbst (nicht in Shell-Verlauf/Logs):
   `docker compose -p <projekt> <compose-dateien> exec db psql -U <POSTGRES_USER> -d <POSTGRES_DB> -c '\password hocx_geo'`
2. Denselben Wert als `GEO_DB_PASSWORD` und in `GEO_DATABASE_URL` in die `.env` eintragen.
3. `scripts/deploy.sh` ausführen (schreibt die Secret-Dateien neu, startet den job-worker neu).


## 27. Cloud-Import einrichten (1.6)

Datei-Import direkt aus Cloud-Diensten (Technik: `docs-site/docs/technik/datei-import.md`, Abschnitt
«API-Quellen»). Ein Anbieter erscheint im Wizard nur, wenn er vollständig konfiguriert ist; ZIP- und
Ordner-Import brauchen nichts davon. Dieselbe Anleitung liegt für die Planung unter
`audit-reports/plans/2026-11-25-cloud-import-registrierung.md`.

**Gemeinsam für alle Anbieter**

- Redirect-URI je Umgebung: `https://<TRAEFIK_DOMAIN>/api/cloud-import/oauth/<anbieter>/callback`
  (zentrale Domain; hocX springt danach selbst auf die Vereinsdomain zurück). Andere Basis nur über
  `CLOUD_IMPORT_REDIRECT_BASE_URL`.
- `CLOUD_IMPORT_TOKEN_KEY` (Secret) verschlüsselt die OAuth-Tokens; `deploy.sh` erzeugt ihn einmalig
  (`scripts/lib/env_migrate.sh`). Zusammen mit `.env` sichern. Rotation: neuen Wert setzen, bisherigen
  als `CLOUD_IMPORT_TOKEN_KEY_PREVIOUS`, deployen, nach 7 Tagen `_PREVIOUS` leeren (länger lebt keine
  ungenutzte Verbindung). Geht der Schlüssel verloren, melden sich laufende Importe einfach neu an.
- `CLOUD_IMPORT_ENABLED=false` schaltet alle Cloud-Anbieter ab.
- `CLOUD_IMPORT_MAX_PARALLEL_DOWNLOADS` (Standard 2, höchstens 8): gleichzeitige Downloads je Import im
  job-worker. Zusätzlich bremst ein Token-Bucket je Konto in Redis (der job-worker ist dafür im Netz
  `cache`). Bei vielen 429 im Log den Wert senken.
- Laufende Importe aller Mandanten, Kennzahlen und Notfall-Abbruch: Adminportal → Betrieb →
  **Datei-Importe** (`/admin/cloud-imports`). Der Notfall-Abbruch verlangt eine Passkey-Bestätigung.
- Nach jeder Änderung: `scripts/deploy.sh`; Kontrolle unter /admin/system, Prüfung **Cloud-Import**
  (aktive Importe, hängende Importe, warten auf Anmeldung, Ablauf der Client-Secrets).
- Tokens werden gelöscht, sobald ein Import endet; unterbrochene Importe behalten sie höchstens 7 Tage
  ohne Nutzung (Job `cloud_import` räumt auf).

### 27.1 Microsoft (OneDrive privat, OneDrive for Business, SharePoint)


**Ziel:** eine Entra-App-Registrierung (mehrinstanzenfähig + persönliche Konten), vertraulicher
Client mit Client-Secret, nur delegierte Lese-Berechtigungen, verifizierter Herausgeber.

**Empfehlung zu Umgebungen:** Produktion bekommt eine **eigene** App-Registrierung. Test-Host und
hocx-dev dürfen sich eine zweite Registrierung teilen (zwei Redirect-URIs). So betrifft ein Fehler oder
ein abgelaufenes Secret im Test nie die Vereine in Produktion, und der Consent-Dialog in Produktion
zeigt nie Test-URLs.

#### Voraussetzungen

1. Ein Microsoft-Entra-Tenant des Betreibers (Entra ID Free reicht, kostenlos). Wer noch keinen hat:
   mit dem Betreiberkonto unter <https://entra.microsoft.com> anmelden bzw. einen Microsoft-365-
   oder Azure-Tenant anlegen.
2. Konto mit der Rolle **Anwendungsadministrator** (oder Cloudanwendungsadministrator) in diesem Tenant,
   mit MFA (Pflicht für die Herausgeberverifizierung).
3. Für die Herausgeberverifizierung: die Betreiber-Domain (z. B. die Domain der Website) als
   **verifizierte benutzerdefinierte Domain** im Tenant und ein Konto im **Microsoft AI Cloud Partner
   Program** (Partner Center), siehe Schritt 7. Vorlauf: einige Tage bis Wochen - früh starten.
4. Öffentlich erreichbare Seiten für **Datenschutzerklärung** und **Nutzungsbedingungen** (URLs). Ab 1.6
   liefert die Website sie selbst aus: `https://<TRAEFIK_WEBSITE_DOMAIN>/privacy` und `/terms`
   (Texte in `frontend/messages/<locale>/legal.json`, Platzhalter `[[BITTE ERGÄNZEN: …]]` vor der
   Veröffentlichung ersetzen). `python3 scripts/check-legal-placeholders.py` listet offene
   Platzhalter aller Sprachen; die CI warnt, der Release-Workflow bricht ab (`--release`). Seit
   2026-11-28 sind alle Platzhalter gefüllt und der Schalter `i18n/legal-placeholders-allowed` ist
   entfernt: die Sperre ist scharf, ein neuer Platzhalter verhindert den Release.

#### Schritt 1 - App registrieren

1. <https://entra.microsoft.com> → **Identität** → **Anwendungen** → **App-Registrierungen** →
   **Neue Registrierung**.
2. **Name:** `hocX Datei-Import` (Test: `hocX Datei-Import (Test)`). Der Name erscheint im
   Anmeldedialog der Vereinsmitglieder.
3. **Unterstützte Kontotypen:** «Konten in einem beliebigen Organisationsverzeichnis (beliebiger
   Microsoft Entra ID-Mandant – mehrinstanzenfähig) und persönliche Microsoft-Konten (z. B. Skype,
   Xbox)».
4. **Umleitungs-URI:** Plattform **Web**, `https://<TRAEFIK_DOMAIN>/api/cloud-import/oauth/microsoft/callback`
   - Produktion: `https://<prod-domain>/api/cloud-import/oauth/microsoft/callback`
   - Test-Host: `https://<test-domain>/api/cloud-import/oauth/microsoft/callback`
   - hocx-dev: `https://<dev-domain>/api/cloud-import/oauth/microsoft/callback`
     (Entra verlangt https; `http` nur für `localhost`).
5. **Registrieren**.
6. Auf der Übersichtsseite die **Anwendungs-ID (Client-ID)** kopieren → `.env`:
   `CLOUD_IMPORT_MS_CLIENT_ID=<Anwendungs-ID>`. Die Verzeichnis-(Tenant-)ID wird **nicht** gebraucht
   (hocX nutzt die Autorität `common`).

#### Schritt 2 - Authentifizierung prüfen

**Authentifizierung** (bzw. «Authentication»):

- Weitere Redirect-URIs (Test/Dev) unter **Plattform Web → URI hinzufügen** ergänzen. Keine Wildcards.
- **Implizite Genehmigung und Hybridflows:** beide Häkchen (Zugriffstoken, ID-Token) **aus**.
- **Öffentliche Clientflows zulassen:** **Nein**.
- URL für Front-Channel-Abmeldung: leer lassen.
- **Manifest** → `"requestedAccessTokenVersion": 2` (bzw. `accessTokenAcceptedVersion: 2` im alten
  Manifest). Bei «persönliche Konten» setzt Entra das automatisch; nur kontrollieren.

#### Schritt 3 - Client-Secret mit Ablaufdatum

1. **Zertifikate & Geheimnisse** → **Geheime Clientschlüssel** → **Neuer geheimer Clientschlüssel**.
2. Beschreibung: `hocX <Umgebung> <JJJJ-MM>`; **Ablauf: 24 Monate** (Maximum; kürzer ist sicherer,
   bedeutet aber häufigeres Wechseln).
3. **Wert** (nicht «Geheimnis-ID») sofort kopieren - er ist nur jetzt sichtbar → `.env`:
   - `CLOUD_IMPORT_MS_CLIENT_SECRET=<Wert>`
   - `CLOUD_IMPORT_MS_CLIENT_SECRET_EXPIRES=<Ablaufdatum JJJJ-MM-TT>` (aus der Spalte «Läuft ab»).
4. Erinnerung im Kalender setzen. hocX warnt zusätzlich: Prüfung **Cloud-Import** in /admin/system
   wird 30 Tage vor Ablauf gelb (ntfy), nach Ablauf rot. `deploy.sh` verweigert den Deploy, wenn die
   Client-ID gesetzt ist, aber Secret oder Ablaufdatum fehlen.

**Wechsel vor Ablauf:** neues Secret anlegen (altes bleibt gültig), `.env` mit neuem Wert und neuem
Datum aktualisieren, `scripts/deploy.sh`, danach das alte Secret in Entra löschen. Laufende Importe
behalten ihre Tokens; nur neue Anmeldungen und Refreshes nutzen das neue Secret.

#### Schritt 4 - API-Berechtigungen (nur delegiert, nur lesend)

**API-Berechtigungen** → **Berechtigung hinzufügen** → **Microsoft Graph** → **Delegierte
Berechtigungen**:

| Berechtigung | Wofür | Zeitpunkt der Abfrage in hocX |
|---|---|---|
| `openid`, `profile`, `offline_access` | Anmeldung, Refresh-Token | erste Anmeldung |
| `User.Read` | Anzeige «Verbunden als …» | erste Anmeldung |
| `Files.Read` | eigene Dateien (OneDrive privat/Business; privat inkl. geteilte) | erste Anmeldung |
| `Files.Read.All` | «Für mich freigegeben» (Geschäftskonten) | erst wenn jemand das im Baum aufklappt |
| `Sites.Read.All` | SharePoint-Bibliotheken | erst wenn jemand SharePoint aufklappt |

- **Keine** Anwendungsberechtigungen, **keine** Schreibberechtigungen.
- «Administratorzustimmung für <Betreiber-Tenant> erteilen» ist nur für Konten des Betreiber-Tenants
  nötig; Vereine stimmen in ihrem eigenen Tenant zu.
- Die Liste ist wichtig für den Admin-Consent in Vereins-Tenants: der Link
  `/{tenant}/adminconsent?client_id=…` erteilt genau diese statisch eingetragenen Berechtigungen.

#### Schritt 5 - Branding und Eigenschaften

**Branding & Eigenschaften**:

- Name, **Logo** (hocX-Logo, 215×215 px, PNG/JPG, < 100 KB).
- **URL der Startseite:** Website von hocX.
- **URL der Nutzungsbedingungen** und **URL der Datenschutzerklärung** (Pflicht für Verifizierung
  und Vertrauen im Consent-Dialog; die Datenschutzerklärung beschreibt den Cloud-Import, Plan §11.3).
- **Herausgeberdomäne:** die verifizierte Betreiber-Domain auswählen (statt `*.onmicrosoft.com`).
  Fehlt sie: **Identität → Einstellungen → Domänennamen → Benutzerdefinierte Domäne hinzufügen**, den
  TXT-Eintrag beim DNS-Anbieter setzen, **Überprüfen**.

#### Schritt 6 - Optional: Zustimmung nur für bestimmte Konten

Nicht nötig. hocX schränkt selbst ein (nur Personen mit «Dateien importieren», nur gewählte Ordner).
«Zuweisung erforderlich» in der Unternehmensanwendung **nicht** einschalten - das erzwingt in jedem
Tenant einen Admin-Consent.

#### Schritt 7 - Herausgeberverifizierung (Partner Center)

Ohne Verifizierung können Nutzer in vielen Tenants (Richtlinie «nur verifizierte Herausgeber»,
risikobasierte Zustimmung) der App nicht zustimmen; persönliche Konten sehen eine Warnung.

1. Im **Partner Center** (<https://partner.microsoft.com>) mit einem Geschäftskonto des Betreibers
   das **Microsoft AI Cloud Partner Program** (früher MPN) beitreten: Firmenangaben, Adresse,
   Kontakt; Microsoft prüft die Firma (E-Mail-Bestätigung, ggf. Unterlagen). Kostenlos.
2. Die E-Mail-Domain des Partner-Center-Kontos muss zur **verifizierten Herausgeberdomäne** aus
   Schritt 5 passen.
3. Nach der Freigabe die **Partner One ID** (MPN-ID, Ebene «PartnerGlobal» oder «PartnerLocation»)
   notieren.
4. In der App-Registrierung → **Branding & Eigenschaften** → **Herausgeberverifizierung** →
   **MPN-ID zum Überprüfen des Herausgebers hinzufügen** → ID eintragen → **Überprüfen und speichern**.
   Die ausführende Person braucht MFA, die Rolle Anwendungsadministrator im Tenant und im Partner
   Center «Kontoadministrator» oder «MPN-Administrator».
5. Ergebnis: blaues Häkchen «Verifiziert» im Consent-Dialog.

#### Schritt 8 - Einträge in `.env` (je Umgebung)

```dotenv
# Microsoft (Entra-App aus den Schritten 1-3)
CLOUD_IMPORT_MS_CLIENT_ID=<Anwendungs-ID>
CLOUD_IMPORT_MS_CLIENT_SECRET=<Wert des geheimen Clientschlüssels>
CLOUD_IMPORT_MS_CLIENT_SECRET_EXPIRES=<JJJJ-MM-TT>
# Optional (Standardwerte):
CLOUD_IMPORT_MS_AUTHORITY=common
CLOUD_IMPORT_MS_DOWNLOAD_MODE=auto
CLOUD_IMPORT_REDIRECT_BASE_URL=          # leer = https://TRAEFIK_DOMAIN
CLOUD_IMPORT_ENABLED=true
# CLOUD_IMPORT_TOKEN_KEY erzeugt deploy.sh selbst - nicht eintragen
```

Danach `scripts/deploy.sh`. Das Client-Secret landet als Secret-Datei nur bei backend und job-worker
(`docker-compose.release.yml`).

`CLOUD_IMPORT_MS_DOWNLOAD_MODE`: `auto` lädt bis 31.3.2027 über die vorauthentifizierte URL
(«tempauth») und schickt das Token bei einer Ablehnung bzw. ab dem 1.4.2027 immer an SharePoint mit
(Microsoft schafft tempauth für OneDrive for Business/SharePoint ab). `bearer` erzwingt das sofort,
`tempauth` nie (nur zur Fehlersuche).

#### Schritt 9 - Netz (ausgehend)

backend und job-worker brauchen HTTPS (443) zu: `login.microsoftonline.com`, `graph.microsoft.com`,
`*.sharepoint.com`, `*.1drv.com` (z. B. `public.dm.files.1drv.com`), `*.livefilestore.com`. hocX
verbindet sich zu keinem anderen Host (Allowlist im Code).

#### Schritt 10 - Abnahme mit echten Konten

1. Privates Konto (outlook.com/hotmail.com): Import aus «OneDrive» und «Für mich freigegeben».
2. Geschäftskonto eines Test-Tenants mit Standard-Consent-Richtlinie: erwarteter Hinweis «Freigabe
   durch die IT nötig» → im Wizard Domain eingeben → Admin-Consent-Link als Tenant-Admin öffnen →
   Rückkehr mit «Freigabe erteilt» → erneut anmelden.
3. SharePoint-Bibliothek: im Baum «SharePoint» aufklappen → zweite Zustimmung (`Sites.Read.All`) →
   Bibliothek wählen → importieren.
4. Prüfung **Cloud-Import** in /admin/system grün, Ablaufdatum des Secrets sichtbar.
5. Verbindung trennen bzw. Import beenden → in Entra unter **Unternehmensanwendungen** des Test-Tenants
   bleibt die App (Zustimmung); Tokens sind in hocX gelöscht.

#### Zugriff entziehen (für Vereine)

- Privat: <https://account.live.com/consent/Manage> → hocX Datei-Import → Entfernen.
- Geschäftlich: <https://myapps.microsoft.com> → App → Berechtigungen widerrufen, bzw. die IT entfernt
  die Unternehmensanwendung.

### 27.2 Google (Drive, Google Fotos)

**Ziel:** ein Google-Cloud-Projekt mit OAuth-Client vom Typ «Webanwendung», nur die Scopes
`drive.file` (Google Drive, nur im Picker gewählte Dateien) und `photospicker.mediaitems.readonly`
(Google Fotos über die Photos Picker API), ein Browser-API-Key für den Google Picker. **Kein**
`drive.readonly` (Entscheid E-3 a) - damit entfällt die jährliche Sicherheitsprüfung (CASA). Ganze
Ordner importieren Vereine über Google Takeout (ZIP).

**Empfehlung zu Umgebungen:** Produktion bekommt ein **eigenes** Projekt. Test-Host und hocx-dev teilen
sich ein zweites Projekt, das im Status «Testen» bleibt (nur eingetragene Testnutzer, keine
Verifizierung nötig).

#### Voraussetzungen

1. Ein Google-Konto des Betreibers mit 2-Faktor-Anmeldung (am besten ein eigenes Betreiberkonto bzw.
   Google Workspace des Betreibers, nicht ein privates Konto einer Person).
2. Für Produktion: die Betreiber-Domain (Website) in der **Google Search Console** als Inhaber bestätigt
   (<https://search.google.com/search-console>, DNS-TXT-Eintrag). Google prüft bei der Verifizierung,
   dass Startseite und Datenschutzerklärung auf dieser Domain liegen.
3. Die Datenschutzerklärung der Plattform enthält einen Abschnitt zu Google-Daten: welche Daten hocX
   liest (nur gewählte Dateien/Fotos, Kontokennung), wozu (einmaliger Import), wie lange (Tokens bis
   Importende, widerrufen) und den Satz zur Einhaltung der «Google API Services User Data Policy,
   including the Limited Use requirements». Ohne diesen Abschnitt lehnt Google die Verifizierung ab.
   Steht ab 1.6 unter `https://<TRAEFIK_WEBSITE_DOMAIN>/privacy#cloud-import-google`.

#### Schritt 1 - Projekt anlegen

1. <https://console.cloud.google.com> → oben **Projekt auswählen** → **Neues Projekt**.
2. Name z. B. `hocX Datei-Import Produktion` (bzw. `… Test`), Organisation/Ordner nach Bedarf → **Erstellen**.
3. Im Dashboard unter **Projektinfo** die **Projektnummer** (nur Ziffern) notieren - das ist
   `CLOUD_IMPORT_GOOGLE_APP_ID`. (Nicht die Projekt-ID mit Buchstaben.)

#### Schritt 2 - APIs aktivieren

**APIs und Dienste → Bibliothek**, jeweils suchen und **Aktivieren**:

- **Google Drive API**
- **Google Picker API**
- **Photos Picker API** (nur für Google Fotos)

Keine weiteren APIs (insbesondere nicht die «Photos Library API»).

#### Schritt 3 - Zustimmungsbildschirm (Google Auth Platform)

**APIs und Dienste → OAuth-Zustimmungsbildschirm** (heisst inzwischen **Google Auth Platform**):

1. **Branding:** App-Name `hocX`, Support-E-Mail des Betreibers, optional Logo (ein Logo löst eine
   zusätzliche Prüfung aus), **Startseite**, **Datenschutzerklärung** und **Nutzungsbedingungen** der
   Plattform (alle auf der bestätigten Domain), **Autorisierte Domains**: die Betreiber-Domain und die
   Domain von `TRAEFIK_DOMAIN` (ohne Subdomain, z. B. `hocx.ch`), Entwickler-Kontakt-E-Mail.
2. **Zielgruppe:** Nutzertyp **Extern**. Veröffentlichungsstatus zuerst **Testen**. Unter
   **Testnutzer** die Google-Konten eintragen, die vor der Verifizierung testen dürfen (höchstens 100).
3. **Datenzugriff → Bereiche hinzufügen oder entfernen:** genau diese vier eintragen (unten «Bereiche
   manuell hinzufügen», je eine Zeile):
   ```
   openid
   https://www.googleapis.com/auth/userinfo.email
   https://www.googleapis.com/auth/drive.file
   https://www.googleapis.com/auth/photospicker.mediaitems.readonly
   ```
   `drive.file` und die beiden Anmelde-Scopes stuft Google als **nicht sensibel** ein. Zeigt die
   Konsole `photospicker.mediaitems.readonly` als **sensibel** an, braucht die Veröffentlichung für
   Google Fotos die Verifizierung sensibler Scopes (Schritt 7, ohne CASA). Nichts weiter hinzufügen.

#### Schritt 4 - OAuth-Client (Webanwendung)

1. **Google Auth Platform → Clients → Client erstellen**, Anwendungstyp **Webanwendung**, Name z. B.
   `hocX Produktion`.
2. **Autorisierte JavaScript-Quellen:** nur die Picker-Domain je Umgebung, z. B.
   `https://picker.hocx.ch` (`CLOUD_IMPORT_PICKER_DOMAIN`, siehe Schritt 5a). Keine App-Domain:
   der Picker läuft nur dort.
3. **Autorisierte Weiterleitungs-URIs** - je Umgebung beide (zentrale Domain, keine Vereinsdomain):
   ```
   https://<TRAEFIK_DOMAIN>/api/cloud-import/oauth/google_drive/callback
   https://<TRAEFIK_DOMAIN>/api/cloud-import/oauth/google_photos/callback
   ```
   Beispiel Test-Host und hocx-dev im gemeinsamen Testprojekt: je zwei URIs mit der jeweiligen Domain.
4. **Erstellen** → **Client-ID** und **Clientschlüssel** sofort kopieren (der Schlüssel wird nur jetzt
   vollständig angezeigt). Google-Clientschlüssel laufen nicht von selbst ab; wer einen neuen anlegt
   (Rotation), trägt ihn ein, deployt und löscht danach den alten in der Konsole.

#### Schritt 5 - API-Key für den Google Picker

Der Picker läuft im Browser und braucht einen öffentlichen API-Key. Er ist kein Geheimnis, muss aber
eingeschränkt werden, damit niemand ihn auf fremden Seiten oder für andere APIs nutzt.

1. **APIs und Dienste → Anmeldedaten → Anmeldedaten erstellen → API-Schlüssel**.
2. Schlüssel bearbeiten, Name `hocX Picker`.
3. **Anwendungseinschränkungen:** **Websites** (HTTP-Verweis-URLs), je Umgebung nur die Picker-Domain:
   ```
   https://<CLOUD_IMPORT_PICKER_DOMAIN>/*
   ```
   Vereins- und App-Domains gehören **nicht** dazu: der Picker läuft seit 1.6 nur auf seiner eigenen
   Origin, auch wenn der Verein hocX über eine eigene App-Domain nutzt.
4. **API-Einschränkungen:** **Schlüssel einschränken** → nur **Google Picker API** → **Speichern**.
5. Den Schlüssel als `CLOUD_IMPORT_GOOGLE_API_KEY` notieren.

#### Schritt 5a - Eigene Subdomain für den Picker (DNS, Zertifikat)

Der Google Picker lädt Code von Google. Damit dieser Code nie neben der Vereins-Sitzung läuft, liegt
die Picker-Seite auf einer **eigenen Subdomain ohne hocX-Sitzung** (Security-Review 1.6). Die Seite
erhält nur ein einmaliges Ticket (10 min, an Person und Auftrag gebunden) und schickt die Auswahl
damit zurück; danach springt sie in den Wizard zurück.

1. Namen wählen, z. B. `picker.hocx.ch` (Test-Host: `picker.test.hocx.ch`). Nicht die App-, Admin-,
   Abgabebox-, Doku- oder Website-Domain und keine Vereinsdomain (`deploy.sh` und das Backend
   prüfen die Systemdomains; eine Vereinsdomain mit diesem Namen bekommt keinen Router, weil die
   Picker-Domain reserviert ist).
2. **DNS:** A- bzw. AAAA-Eintrag (oder CNAME) auf denselben Server wie `TRAEFIK_DOMAIN`.
3. **Zertifikat:** holt Traefik selbst (Router `picker-frontend` und `picker-api`, gleicher
   Cert-Resolver wie die App). Mit DNS-Challenge oder Wildcard-Zertifikat ist nichts weiter zu tun.
4. `.env`: `CLOUD_IMPORT_PICKER_DOMAIN=picker.hocx.ch`, danach `scripts/deploy.sh`.
5. Kontrolle: `https://picker.hocx.ch/google-picker` zeigt die Picker-Seite mit dem Hinweis «Zugang
   abgelaufen» (ohne Ticket), `https://picker.hocx.ch/` und `/login` antworten mit 404.

Ohne `CLOUD_IMPORT_PICKER_DOMAIN` wird **Google Drive nicht angeboten** (kein Rückfall auf die
App-Domain). Google Fotos braucht die Subdomain nicht (Auswahl direkt bei Google).

#### Schritt 6 - Testmodus (Dev und Test-Host)

- Im Status **Testen** funktionieren nur die eingetragenen Testnutzer; Google zeigt einen Hinweis «App
  nicht überprüft», den man mit **Weiter** bestätigt.
- Autorisierungen im Testmodus verfallen nach **7 Tagen**. Ein Import, der länger läuft, wartet dann auf
  eine neue Anmeldung (hocX schickt eine Mail, «Neu anmelden» im Assistenten setzt fort).
- Das Testprojekt bleibt dauerhaft im Testmodus; nur das Produktionsprojekt wird veröffentlicht.

#### Schritt 7 - Veröffentlichen und Basis-Verifizierung (Produktion)

1. **Google Auth Platform → Zielgruppe → App veröffentlichen** («In Produktion»).
2. Für die nicht sensiblen Scopes verlangt Google eine **Markenverifizierung** (Branding): Domain in der
   Search Console bestätigt, Startseite erklärt hocX und verlinkt die Datenschutzerklärung, App-Name und
   Logo passen zur Startseite. Unter **Branding → Überprüfungsstatus** die Prüfung anstossen; Dauer
   meist wenige Werktage. Rückfragen kommen per E-Mail an den Entwickler-Kontakt.
3. Falls `photospicker.mediaitems.readonly` als sensibel gilt: in **Datenzugriff** je Scope begründen
   («Vereine übernehmen von der Person ausgewählte Fotos einmalig in ihre Vereinsablage»), ein kurzes
   Demo-Video (nicht gelistet auf YouTube: Anmeldung, Zustimmungsdialog mit sichtbarer Client-ID,
   Auswahl in Google Fotos, Import in hocX) verlinken. Keine Sicherheitsprüfung durch ein Labor (CASA
   gilt nur für eingeschränkte Scopes wie `drive.readonly`).
4. Bis die Verifizierung durch ist, sehen Nutzer den Warnhinweis und es gilt die Grenze von 100 neuen
   Nutzern; der Import funktioniert trotzdem.

#### Schritt 8 - Einträge in `.env` (je Umgebung)

```
# Google (Projekt aus den Schritten 1-5)
CLOUD_IMPORT_GOOGLE_CLIENT_ID=<Client-ID>.apps.googleusercontent.com
CLOUD_IMPORT_GOOGLE_CLIENT_SECRET=<Clientschlüssel>
CLOUD_IMPORT_GOOGLE_API_KEY=<API-Schlüssel aus Schritt 5>
CLOUD_IMPORT_GOOGLE_APP_ID=<Projektnummer aus Schritt 1>
CLOUD_IMPORT_PICKER_DOMAIN=<Picker-Subdomain aus Schritt 5a>
# Optional: nur setzen, wenn der Schlüssel ablaufen soll (Monitoring warnt 30 Tage vorher)
# CLOUD_IMPORT_GOOGLE_CLIENT_SECRET_EXPIRES=JJJJ-MM-TT
```

- Google Drive erscheint nur mit allen fünf Werten (ohne API-Key/App-ID/Picker-Domain kein Picker).
  Google Fotos braucht nur Client-ID und Clientschlüssel.
- `scripts/deploy.sh` prüft die Werte (Client-ID nur mit Secret, API-Key und App-ID nur gemeinsam) und
  legt das Secret als Datei für backend und job-worker ab (`cloud_import_google_client_secret`).
- `CLOUD_IMPORT_TOKEN_KEY` erzeugt deploy.sh selbst - nicht eintragen.

#### Schritt 9 - Netz (ausgehend)

- backend und job-worker: `oauth2.googleapis.com`, `www.googleapis.com`, `docs.google.com` (grosse
  Exporte), `photospicker.googleapis.com`, `lh*.googleusercontent.com` und Umleitungen auf
  `*.googleusercontent.com`. hocX verbindet sich zu keinem anderen Host (Allowlist im Code).
- Browser der Vereine: `accounts.google.com` (Anmeldung), `apis.google.com` und `docs.google.com` (nur
  auf der Picker-Subdomain, eigene CSP nur dort), `photos.google.com` (neues Fenster).

#### Schritt 10 - Abnahme mit echten Konten

1. Google Drive: anmelden (Testnutzer), **In Google Drive auswählen** → je ein Google-Dokument, eine
   Tabelle, eine Präsentation, ein JPG und ein PDF wählen → Import. Erwartet: `.docx`, `.xlsx`, `.pptx`,
   Bild in der Galerie, PDF in den Dokumenten.
2. Ein Google-Dokument mit vielen Bildern (Export > 10 MB) wählen: Import über die Exportlinks oder
   «zu gross» im Bericht, kein Hängen.
3. Bei der Anmeldung das Häkchen für die Dateien abwählen: Wizard meldet «Zugriff nicht erlaubt» und
   bietet «Neu anmelden».
4. Google Fotos: **In Google Fotos auswählen** → im neuen Fenster drei Fotos und ein Video wählen →
   **Fertig** → Wizard listet von selbst auf → Import; das Video steht als «nicht unterstützt» im Bericht.
5. Den Import von der zentralen Domain und (falls vorhanden) von einer eigenen App-Domain eines
   Vereins starten: der Picker öffnet sich immer auf der Picker-Subdomain, nach der Auswahl geht es
   auf die Ausgangsdomain zurück. Im Picker-Tab `document.cookie` bzw. die Entwicklertools: kein
   hocX-Sitzungscookie.
6. Nach dem Import unter <https://myaccount.google.com/connections> prüfen: hocX hat keinen Zugriff mehr
   (Token widerrufen).

#### Zugriff entziehen (für Vereine)

<https://myaccount.google.com/connections> → hocX → **Alle Verbindungen löschen**. In hocX löscht
**Verbindung trennen** den Zugang sofort und widerruft ihn bei Google.
### 27.3 Dropbox

**Ziel:** eine Dropbox-App mit **Scoped access**, Zugriff **Full Dropbox**, nur Lese-Berechtigungen.
Vertraulicher Client (App-Secret) plus PKCE. Dropbox-App-Secrets laufen nicht ab.

**Empfehlung zu Umgebungen:** wie bei Microsoft eine eigene App für Produktion, eine zweite für
Test-Host und hocx-dev (zwei Redirect-URIs). Der App-Name ist bei Dropbox weltweit eindeutig.

#### Schritt 1 - App anlegen

1. Mit dem Betreiberkonto bei Dropbox anmelden, <https://www.dropbox.com/developers/apps> →
   **Create app**.
2. **Choose an API:** **Scoped access**.
3. **Choose the type of access you need:** **Full Dropbox** (nur so sieht hocX die bestehenden Ordner
   des Vereins; «App folder» sähe nur `/Apps/<App-Name>`).
4. **Name your app:** z. B. `hocX Datei-Import` (Test: `hocX Datei-Import Test`). Der Name erscheint
   im Zustimmungsdialog. Ist er vergeben, einen eindeutigen Zusatz wählen.
5. **Create app**.

#### Schritt 2 - Berechtigungen (Reiter «Permissions»)

| Berechtigung | Wofür |
|---|---|
| `account_info.read` | Anzeige «Verbunden als …» (bei Dropbox immer aktiv) |
| `files.metadata.read` | Ordnerbaum, Dateiliste (`files/list_folder`, `files/get_metadata`) |
| `files.content.read` | Download (`files/download`) |

- Nur diese drei; **keine** `files.content.write`, `sharing.*`, `team_*`.
- **Submit** unten auf der Seite nicht vergessen. Werden Berechtigungen später geändert, müssen sich
  verbundene Personen neu anmelden.

#### Schritt 3 - OAuth-Einstellungen (Reiter «Settings»)

1. **App key** kopieren → `.env` `CLOUD_IMPORT_DROPBOX_APP_KEY`; **App secret** (**Show**) →
   `CLOUD_IMPORT_DROPBOX_APP_SECRET` (Secret, landet als Secret-Datei nur bei backend und job-worker).
2. **OAuth 2 → Redirect URIs**, je Umgebung genau eine Zeile (keine Wildcards, nur https):
   - Produktion: `https://<prod-domain>/api/cloud-import/oauth/dropbox/callback`
   - Test-Host: `https://<test-domain>/api/cloud-import/oauth/dropbox/callback`
   - hocx-dev: `https://<dev-domain>/api/cloud-import/oauth/dropbox/callback`
3. **Allow public clients (Implicit Grant & PKCE):** **Disallow** (hocX ist ein vertraulicher
   Client mit App-Secret; PKCE nutzt hocX trotzdem).
4. **Access token expiration:** «Short-lived» (Standard). hocX holt mit `token_access_type=offline`
   ein Refresh-Token und erneuert selbst.
5. **Webhooks:** leer lassen (kein Sync).

#### Schritt 4 - Branding (Reiter «Branding»)

App-Icon (64×64 und 256×256 px), Herausgeber (Betreiber), Website von hocX und die **URL der
Datenschutzerklärung** (beschreibt den Cloud-Import, Plan §11.3). Pflicht für die Produktionsfreigabe.

#### Schritt 5 - Entwicklungsmodus und Produktionsfreigabe

- Eine neue App ist im Status **Development**: zuerst kann nur das Konto des Entwicklers sie
  verbinden. Unter **Settings → Development users** mit **Enable additional users** für weitere
  Konten freigeben (Dropbox erlaubt im Entwicklungsmodus bis zu 500 verbundene Konten).
- **Produktionsfreigabe:** Sobald **50 Konten** die App verbunden haben, bleiben **zwei Wochen**, um
  die Produktionsfreigabe zu beantragen und zu erhalten - sonst friert Dropbox neue Verbindungen ein
  (bestehende laufen weiter). Deshalb früh beantragen: **Settings → Production approval → Apply for
  production**. Dropbox verlangt Branding, Datenschutzerklärung, eine kurze Beschreibung des Zwecks
  («einmaliger Import der Vereinsablage, nur lesend»), ggf. Screenshots/Video des Ablaufs, und prüft
  einige Tage. Für Test-Host/hocx-dev ist keine Freigabe nötig (weniger als 50 Konten).
- Zähler der verbundenen Konten: in der App-Konsole oben auf der Seite («Users»). hocX widerruft das
  Token nach jedem Import (`auth/token/revoke`); verbunden bleibt das Konto in der Zählung trotzdem.

#### Schritt 6 - Einträge in `.env` (je Umgebung)

```dotenv
# Dropbox (App aus den Schritten 1-3). Beide leer = Dropbox wird nicht angeboten.
CLOUD_IMPORT_DROPBOX_APP_KEY=<App key>
CLOUD_IMPORT_DROPBOX_APP_SECRET=<App secret>
# gemeinsam (siehe oben): CLOUD_IMPORT_ENABLED, CLOUD_IMPORT_REDIRECT_BASE_URL, CLOUD_IMPORT_TOKEN_KEY
```

Danach `scripts/deploy.sh` (verweigert den Deploy, wenn nur Key oder nur Secret gesetzt ist).
Kontrolle: Wizard zeigt die Kachel **Dropbox**.

#### Schritt 7 - Netz (ausgehend)

backend und job-worker brauchen HTTPS (443) zu `api.dropboxapi.com` und `content.dropboxapi.com`
(Allowlist im Code). Der Browser der Person öffnet `www.dropbox.com` für die Anmeldung.

#### Schritt 8 - Abnahme mit echtem Konto

1. Persönliches Dropbox-Konto (Entwicklungsmodus: als Development user freigegeben) verbinden,
   Zustimmungsdialog zeigt nur Lesen.
2. Ordner mit mehr als 2000 Einträgen öffnen (Paging über «Weitere laden»), Unterordner wählen,
   auflisten, importieren; Bericht prüfen.
3. Trennen → unter <https://www.dropbox.com/account/connected_apps> ist die App noch gelistet, das
   Token aber widerrufen (erneutes Browsen verlangt neue Anmeldung).
4. Dropbox-Business-Konto: falls der Team-Admin Drittanbieter-Apps sperrt, erscheint bei Dropbox eine
   Fehlermeldung; der Admin muss die App in der Admin-Konsole erlauben.

#### Zugriff entziehen (für Vereine)

<https://www.dropbox.com/account/connected_apps> → hocX Datei-Import → **Trennen**.

### 27.4 WebDAV (kDrive, Nextcloud, SwissDisk)

Keine Registrierung beim Anbieter: der Verein gibt Adresse (bzw. Vorlage kDrive/Nextcloud), Benutzer
und App-Passwort selbst ein (Benutzerdoku «Dateien importieren», Abschnitt App-Passwort).

- Schalter `CLOUD_IMPORT_WEBDAV_ENABLED` (Standard `true`, `false` = Kachel fehlt). Braucht wie alle
  Cloud-Quellen `CLOUD_IMPORT_TOKEN_KEY`: das App-Passwort wird damit verschlüsselt gespeichert und
  bei Auftragsende gelöscht.
- Ausgehend: HTTPS zu beliebigen **öffentlichen** Adressen auf Port 443 oder 8443 (die Adresse kommt
  vom Verein). Interne Netze, Metadaten-Adressen und IP-Literale sind im Code gesperrt
  (`services/cloud_import/dav_http.py`, Technik-Doku «WebDAV»). Ein Egress-Filter ist nicht nötig,
  schadet aber nicht, solange 443/8443 nach aussen offen bleiben.
- Fehlerbilder: «Benutzername oder App-Passwort stimmen nicht» (401), «nicht erreichbar» (DNS/TLS/
  Zeitlimit), «Adresse nicht erlaubt» (intern/privat). Logs enthalten nur Host und Pfad, nie das
  Passwort.
- Verbindungsversuche sind begrenzt (10 je Person in 10 min, 30 je Verein pro Stunde).


## 28. Datenschutzverletzung (Verletzung der Datensicherheit)

Dieser Abschnitt ist der Ablauf für den Ernstfall (Datenschutz-Audit 2026-11-28, LEG-005 / LOG-001).
Er ersetzt keine Rechtsberatung. Alle Angaben in eckigen Klammern (`[…]`) legt der Betreiber fest und
trägt sie hier ein, **bevor** der erste Vorfall eintritt (Kontakte, Stellvertretung, Fristen aus dem
Auftragsbearbeitungsvertrag).

**Begriff.** Eine Verletzung der Datensicherheit liegt vor, wenn Personendaten unbeabsichtigt oder
widerrechtlich verloren gehen, gelöscht, vernichtet oder verändert werden oder Unbefugten offengelegt
oder zugänglich gemacht werden (DSG Art. 5 lit. h; DSGVO Art. 4 Nr. 12). Es zählt jede der drei
Schutzrichtungen: Vertraulichkeit, Integrität, Verfügbarkeit.

Beispiele bei hocX: ein Verein sieht Daten eines anderen (Mandantenübergriff); Export, Mail oder
Benachrichtigung an die falsche Person; ein öffentlicher Link (Freigabe, Abgabebox, Kalender) ist an
Unbefugte gelangt und wurde benutzt; übernommenes Vereins- oder Plattform-Admin-Konto; Zugriff
Dritter auf Server, Datenbank, Objektspeicher oder Backups; verlorenes oder offengelegtes
Backup-Geheimnis bzw. `.env`; Schadsoftware/Ransomware; unwiederbringlicher Datenverlust (Restore
unmöglich); Personendaten in Logs, die an Dritte gingen.

**Kein** Fall für diesen Ablauf, solange nichts abgeflossen ist: abgewehrte Anmeldeversuche
(Abschnitt 23), ein Ausfall ohne Datenverlust, ein Fehlalarm. Im Zweifel als Verdacht behandeln und
unten einstufen.

### 28.1 Rollen

| Rolle | Wer | Aufgabe |
|---|---|---|
| Vorfallleitung | `[Name, Erreichbarkeit]`, Stellvertretung `[Name]` | entscheidet, führt das Verzeichnis, gibt Meldungen frei |
| Technik | `[Name]` | Eindämmen, Beweise sichern, Umfang bestimmen |
| Kommunikation | `[Name]` | Meldungen an Vereine, Rückfragen, Website-Hinweis |
| Rechtliche Abklärung | `[Kanzlei/Person, Kontakt]` | Meldepflicht, Wortlaut, Behördenkontakt |

**Wer meldet wem?**

- **Daten der Vereine** (Mitglieder, Protokolle, Dateien, Finanzen …): Der Verein ist
  Verantwortlicher, der Betreiber Auftragsbearbeiter. **Der Betreiber meldet dem Verein** - jede
  Verletzung, unabhängig vom Risiko (DSG Art. 24 Abs. 3; DSGVO Art. 33 Abs. 2). **Der Verein**
  entscheidet über die Meldung an den EDÖB bzw. die Aufsichtsbehörde und über die Information der
  Betroffenen und führt sie durch; der Betreiber liefert ihm dafür die Angaben und unterstützt
  (Mustertexte unten).
- **Eigene Daten des Betreibers** (Plattform-Admin-Konten, Vertrags- und Abrechnungsdaten der
  Kunden, Daten des Anmeldeschutzes, Support-Korrespondenz): Hier ist der Betreiber selbst
  Verantwortlicher und meldet selbst an den EDÖB bzw. die Aufsichtsbehörde und informiert die
  Betroffenen.
- Unterauftragsbearbeiter (Hosting, Speicher, Mailversand …) melden dem Betreiber; deren Meldung
  löst diesen Ablauf aus.

### 28.2 Fristen

Die beiden Rechtsordnungen getrennt halten. Welche gilt, hängt vom Verein und von den Betroffenen
ab (DSGVO z. B. bei Vereinen oder Betroffenen in der EU/im EWR); im Zweifel beide einhalten.

| | Schweiz: DSG Art. 24, DSV Art. 15 | EU: DSGVO Art. 33 und 34 |
|---|---|---|
| Betreiber → Verein (als Auftragsbearbeiter) | **so rasch als möglich**, jede Verletzung (Art. 24 Abs. 3) | **unverzüglich** nach Bekanntwerden (Art. 33 Abs. 2) |
| Verantwortlicher → Behörde | **so rasch als möglich** an den EDÖB, wenn die Verletzung voraussichtlich zu einem **hohen Risiko** für die Persönlichkeit oder die Grundrechte der Betroffenen führt (Art. 24 Abs. 1) | **unverzüglich, möglichst binnen 72 Stunden** nach Bekanntwerden an die zuständige Aufsichtsbehörde, ausser die Verletzung führt voraussichtlich **nicht zu einem Risiko**; spätere Meldung mit Begründung der Verzögerung (Art. 33 Abs. 1) |
| Verantwortlicher → Betroffene | wenn es **zu ihrem Schutz erforderlich** ist oder der EDÖB es verlangt (Art. 24 Abs. 4); Einschränkung, Aufschub oder Verzicht nur nach Art. 24 Abs. 5 | **unverzüglich** bei voraussichtlich **hohem Risiko** (Art. 34 Abs. 1); Ausnahmen Art. 34 Abs. 3 |
| Schrittweise Meldung | zulässig, wenn nicht alle Angaben vorliegen (DSV Art. 15 Abs. 2) | zulässig (Art. 33 Abs. 4) |
| Dokumentation | Tatsachen, Auswirkungen, Massnahmen; **mindestens 2 Jahre ab der Meldung** aufbewahren (DSV Art. 15 Abs. 4) | **jede** Verletzung dokumentieren, auch nicht gemeldete (Art. 33 Abs. 5) |

Die 72 Stunden laufen beim **Verein**, sobald er Kenntnis hat - sie lassen sich nur halten, wenn
der Betreiber früh meldet. **Frist gegenüber dem Verein: unverzüglich, spätestens 48 Stunden nach
Kenntnis** (so im Auftragsbearbeitungsvertrag, Ziffer 9.3). Die Erstmeldung geht auch dann raus,
wenn noch Angaben fehlen; fehlende Angaben werden nachgemeldet. Eine unvollständige frühe Meldung
ist besser als eine vollständige späte.

### 28.3 Ablauf

1. **Erkennen.** Quellen: Konsole › Sicherheit (Vorfälle, Lagebild, Abschnitt 23), ntfy-Alarme,
   Fehlerprotokoll, Audit-Log, Meldung eines Vereins, einer betroffenen Person, eines
   Unterauftragsbearbeiters oder Dritter. Zeitpunkt der Kenntnisnahme sofort notieren (ab hier
   laufen die Fristen) und die Vorfallleitung informieren.
2. **Einstufen** (Vorfallleitung, innert Stunden): Sind Personendaten betroffen? Welche
   Schutzrichtung? Verdacht oder bestätigt? Eintrag im Verzeichnis (28.6) anlegen - auch wenn sich
   der Verdacht später nicht bestätigt.
3. **Sofortmassnahmen** (Eindämmen, nichts zerstören):
   - Zugang schliessen: betroffene Konten sperren bzw. Sitzungen beenden, Passwörter und
     Passkeys zurücksetzen; betroffene öffentliche Links widerrufen (Mandant › Zugangslinks) bzw.
     den Verein dazu auffordern; angreifende Netze sperren (Konsole › Sicherheit).
   - Geheimnisse erneuern, die offengelegt sein könnten (`.env`-Secrets, Speicher-, SMTP-,
     Backup-Zugänge, OAuth-Client-Secrets) - erst **nach** der Beweissicherung der betroffenen
     Systeme, wenn die Lage es zulässt.
   - Bei laufendem Abfluss oder unklarem Umfang: Wartungsmodus (Abschnitt 20) statt
     weiterlaufen lassen.
   - Fehlerhaften Stand zurücknehmen (vorheriges Image deployen) und einen laufenden Fehlversand
     stoppen.
4. **Beweise sichern**, bevor Löschfristen und Log-Rotation greifen:
   - Geschütztes Backup anlegen (System › Backups, neues Backup mit «geschützt» und Begründung),
     damit Datenbank und Dateien des Zeitpunkts erhalten bleiben und nicht der Retention
     unterliegen (Abschnitt 15).
   - Container-Logs der betroffenen Dienste in eine Datei ausserhalb des Hosts sichern
     (`docker compose logs --since <Zeitpunkt> <dienst>`); sie rotieren.
   - Auszüge aus `audit_log`, `auth_event` (Aufbewahrung nur `AUTH_EVENT_RETENTION_DAYS`, Standard
     90 Tage) und `system_error_log` für den Zeitraum exportieren.
   - Betrifft der Fall einen Vorfall des Sicherheitsbereichs: dort **«Als Datenschutzverletzung
     kennzeichnen»** (Konsole › Sicherheit › Vorfälle, owner mit Passkey). Gekennzeichnete Vorfälle
     bleiben mindestens 730 Tage erhalten statt 365 (28.7).
   - Sicherungen verschlüsselt und zugriffsbeschränkt ablegen `[Ablageort]`; Hashwerte und Zeitpunkt
     notieren. Keine Personendaten in Tickets, Chats oder das Verzeichnis kopieren.
5. **Umfang bestimmen**, je Verein getrennt: welche Vereine, welche Datenkategorien (Stammdaten,
   Kontaktdaten, Protokollinhalte, Finanzdaten, Fotos/Standorte, Einreichungen, Zugangsdaten),
   besonders schützenswerte Daten oder Daten Minderjähriger, ungefähre Anzahl Personen und
   Datensätze, Zeitraum, wer Zugriff hatte, ob die Daten verschlüsselt waren.
6. **Risiko bewerten** und **entscheiden** (28.4). Entscheid und Begründung ins Verzeichnis.
7. **Melden:**
   - an jeden betroffenen Verein (Mustertext 28.8.1), an die Admin-Konten des Vereins und, falls
     hinterlegt, an dessen Datenschutzkontakt. Empfänger je Verein aus der Admin-Konsole; je
     Verein eine eigene Nachricht (nie mehrere Vereine in einer Mail, kein offenes CC).
     Seit 1.10 direkt aus dem Verzeichnis: Konsole › Einstellungen › Datenschutzverletzungen ›
     Eintrag › «Organisationen benachrichtigen» (Text vorausgefüllt mit 28.8.1, je Verein eigene
     Pflichtmitteilung an die Konten mit «Einstellungen verwalten», Passkey, Audit
     `admin.privacy_breach_tenants_notified` ohne Text). Ein Datenschutzkontakt des Vereins
     ausserhalb dieser Konten wird weiterhin von `[Absenderadresse]` angeschrieben.
   - für eigene Daten des Betreibers: Meldung an den EDÖB über dessen Meldeportal bzw. an die
     zuständige EU-Aufsichtsbehörde, Information der Betroffenen (28.8.2).
8. **Nachmelden**, sobald neue Erkenntnisse vorliegen (Umfang, Ursache, Massnahmen), bis der
   Fall abgeschlossen ist.
9. **Abschliessen:** Ursache beheben, Massnahmen gegen Wiederholung festhalten, Verzeichnis
   vervollständigen, Datum des Abschlusses setzen; Nachbesprechung innert `[Frist]` und
   Anpassungen in RUNBOOK, Tests und Monitoring.

### 28.4 Entscheidbaum «meldepflichtig?»

```
Sind Personendaten betroffen (verloren, verändert, offengelegt, Unbefugten zugänglich)?
├─ Nein → kein Datenschutzfall. Als Sicherheits-/Betriebsvorfall behandeln, Entscheid notieren.
└─ Ja  → Verletzung der Datensicherheit. Ins Verzeichnis (28.6), immer.
        │
        ├─ Betroffen sind Daten eines Vereins (Betreiber = Auftragsbearbeiter)?
        │    └─ Ja → dem Verein melden, IMMER und so rasch als möglich - unabhängig vom Risiko
        │            (DSG Art. 24 Abs. 3, DSGVO Art. 33 Abs. 2). Der Verein prüft die Äste unten.
        │
        └─ Betroffen sind eigene Daten des Betreibers (Betreiber = Verantwortlicher)?
             │
             ├─ Schweiz (DSG): Voraussichtlich HOHES Risiko für Persönlichkeit/Grundrechte?
             │    ├─ Ja   → EDÖB so rasch als möglich melden (Art. 24 Abs. 1).
             │    └─ Nein → keine Meldung an den EDÖB; Entscheid und Gründe dokumentieren.
             │    Betroffene informieren, wenn zu ihrem Schutz erforderlich (z. B. damit sie
             │    Passwörter ändern oder auf Betrugsversuche achten) oder wenn der EDÖB es verlangt.
             │
             └─ EU (DSGVO, falls anwendbar): Voraussichtlich KEIN Risiko für Rechte und Freiheiten?
                  ├─ Kein Risiko → keine Meldung; dokumentieren (Art. 33 Abs. 5).
                  ├─ Risiko      → Aufsichtsbehörde binnen 72 Stunden (Art. 33 Abs. 1).
                  └─ Hohes Risiko → zusätzlich Betroffene unverzüglich benachrichtigen (Art. 34).
```

Die Schwellen sind verschieden: Der EDÖB wird erst bei **hohem** Risiko angerufen, die
EU-Aufsichtsbehörde schon bei **einem** Risiko.

Anhaltspunkte für die Risikobewertung (alle festhalten):

| Kriterium | erhöht das Risiko | senkt das Risiko |
|---|---|---|
| Datenart | besonders schützenswerte Daten (Gesundheit, Religion, Massnahmen), Daten Minderjähriger, Finanz- und Zugangsdaten, Standorte | nur Namen/Funktion ohne Kontext |
| Umfang | viele Personen, mehrere Vereine, ganze Bestände | einzelne Datensätze |
| Empfänger | unbekannte Dritte, öffentlich abrufbar, Angreifer | bekannte, vertrauenswürdige Person, die Löschung bestätigt |
| Schutz der Daten | Klartext | stark verschlüsselt und Schlüssel nicht betroffen |
| Dauer | lange unbemerkt | sofort bemerkt und geschlossen |
| Folgen | Identitätsmissbrauch, Betrug, Blossstellung, Gefährdung von Kindern, endgültiger Verlust | keine nachteiligen Folgen erkennbar, Daten wiederhergestellt |

### 28.5 Inhalt der Meldungen

Angaben nach DSV Art. 15 Abs. 1 bzw. DSGVO Art. 33 Abs. 3; der Betreiber liefert sie dem Verein so
weit wie möglich, damit dieser seine eigene Meldung machen kann:

1. Art der Verletzung (was ist passiert, welche Schutzrichtung)
2. Zeitpunkt und Dauer, soweit bekannt; Zeitpunkt der Entdeckung
3. Kategorien und ungefähre Anzahl der betroffenen Personendaten
4. Kategorien und ungefähre Anzahl der betroffenen Personen
5. Folgen und Risiken für die Betroffenen
6. Getroffene und vorgesehene Massnahmen (Behebung, Minderung der Folgen)
7. Name und Kontaktdaten einer Ansprechperson

Gegenüber Betroffenen in einfacher, verständlicher Sprache mindestens 1, 5, 6 und 7 (DSV Art. 15
Abs. 3; DSGVO Art. 34 Abs. 2). Keine Angaben, die den Angriff erleichtern oder Dritte blossstellen.

### 28.6 Verzeichnis der Verletzungen

Seit **1.10** in der Konsole: Einstellungen › **Datenschutzverletzungen** (`/admin/privacy-breaches`,
nur Owner; Erfassen, Ändern und Melden mit Passkey `privacy-breach`; jedes Ändern, Melden und
Öffnen eines Eintrags im Audit-Log `admin.privacy_breach_*`, Freitexte nie im Audit). Eine Zeile je
Verletzung bzw. Verdacht, Nummer `JJJJ-NNN` automatisch; ein nicht bestätigter Verdacht wird mit
Status «Kein Datenschutzfall» abgeschlossen, nicht gelöscht. Felder wie die Vorlage unten; die
Konsole zeigt die Frist von 48 Stunden gegenüber den Vereinen (Kennzahl «Frist verpasst») und
erzeugt die Mustertexte 28.8 aus dem Eintrag. Betroffene Vereine bleiben mit Namen im Eintrag,
auch wenn der Verein gelöscht wird.

Das Verzeichnis enthält **keine** Personendaten der Betroffenen (nur Kategorien und Zahlen).
**Aufbewahrung:** 5 Jahre ab dem letzten der Zeitpunkte Abschluss, Meldung an die Behörde,
Information der Betroffenen, Meldung an einen Verein (DSV Art. 15 Abs. 4 verlangt mindestens 2
Jahre ab der Meldung); danach löscht der Job `privacy_breach_retention` (täglich) den Eintrag.
Offene Einträge werden nie gelöscht. Einträge, die vor 1.10 ausserhalb der Anwendung geführt
wurden, von Hand übertragen.

Vorlage (Felder des Verzeichnisses):

| Nr. | Entdeckt am (Datum, Zeit) | Eingetreten (von-bis) | Gemeldet durch / erkannt über | Art der Verletzung | Betroffene Vereine | Datenkategorien | Anzahl Personen / Datensätze (ca.) | Ursache | Folgen und Risiko (tief/mittel/hoch, Begründung) | Sofortmassnahmen | Meldung an Vereine (Datum, Zeit) | Meldung an Behörde (welche, Datum) oder Grund für Verzicht | Information Betroffener (Datum) oder Grund für Verzicht | Verweis Belege (Vorfall-Nr., Backup, Log-Auszug) | Massnahmen gegen Wiederholung | Abgeschlossen am | Verantwortlich |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `2026-001` | | | | | | | | | | | | | | | | | |

### 28.7 Aufbewahrung der Belege im System

- Vorfälle des Sicherheitsbereichs (`security_incident`) löscht der Job
  `security_incident_retention` 365 Tage nach der letzten Aktivität
  (`SECURITY_INCIDENT_RETENTION_DAYS`). Das ist kürzer als die zwei Jahre für dokumentierte
  Verletzungen. Deshalb das **Kennzeichen «Datenschutzverletzung»** am Vorfall (Migration
  `0334_incident_privacy_breach`): gekennzeichnete Vorfälle bleiben mindestens 730 Tage
  erhalten, gerechnet ab der letzten Aktivität und frühestens ab der Kennzeichnung
  (`SECURITY_INCIDENT_PRIVACY_BREACH_RETENTION_DAYS`, Standard 730; kleinere Werte werden auf 730
  angehoben). Setzen und Entfernen: owner mit Passkey, Audit-Eintrag
  `admin.security_incident_privacy_breach`.
- Grenzen, deshalb bleibt das Verzeichnis (28.6) massgebend: Die Vorfall-Tabelle kennt nur
  Alarme des Anmeldeschutzes (kein Fehlversand, kein verlorenes Backup). Mit der Löschung eines
  Vereins verschwinden dessen Vorfälle, mit der Löschung eines Kontos wird dessen Vorfall
  anonymisiert - auch gekennzeichnete. `auth_event` (90 Tage) und Container-Logs fallen nicht unter
  das Kennzeichen: Auszüge nach 28.3 Schritt 4 sichern.
- Das Audit-Log (`audit_log`) behält Einträge gemäss seiner eigenen Frist; für den Fall nötige
  Auszüge ebenfalls sichern.

### 28.8 Mustertexte

Platzhalter in `[…]` ersetzen; nichts behaupten, was nicht gesichert ist («nach heutigem Stand»).
Die Texte vor dem ersten Einsatz juristisch prüfen lassen.

#### 28.8.1 Meldung an einen Verein (Betreiber als Auftragsbearbeiter)

> **Betreff:** Meldung einer Verletzung der Datensicherheit - hocX, `[Name des Vereins]`
>
> Guten Tag
>
> Als Auftragsbearbeiter Ihrer Organisation melden wir Ihnen eine Verletzung der Datensicherheit
> nach Art. 24 Abs. 3 des Datenschutzgesetzes (DSG) bzw. Art. 33 Abs. 2 der
> Datenschutz-Grundverordnung (DSGVO). `[Erstmeldung / Nachmeldung Nr. …]`, Stand `[Datum, Uhrzeit]`.
>
> **Was ist passiert:** `[Art der Verletzung in ein bis drei Sätzen]`
>
> **Wann:** `[Zeitraum, soweit bekannt]`. Wir haben am `[Datum, Uhrzeit]` davon erfahren.
>
> **Welche Daten Ihrer Organisation sind betroffen:** `[Datenkategorien]`, ungefähr
> `[Anzahl]` Personen bzw. `[Anzahl]` Datensätze. `[Besonders schützenswerte Daten / Daten
> Minderjähriger: ja/nein/noch offen]`
>
> **Mögliche Folgen:** `[Folgen und Risiken für die betroffenen Personen]`
>
> **Was wir getan haben und noch tun:** `[Sofortmassnahmen, geplante Massnahmen, Zeitplan]`
>
> **Was wir Ihnen empfehlen:** `[z. B. Passwörter zurücksetzen, Zugangslinks widerrufen, Mitglieder
> informieren]`
>
> **Noch offen:** `[was noch abgeklärt wird; nächste Mitteilung bis Datum]`
>
> Ihre Organisation ist für diese Daten verantwortlich. Bitte prüfen Sie, ob Sie die Verletzung dem
> Eidgenössischen Datenschutz- und Öffentlichkeitsbeauftragten (EDÖB) bzw. Ihrer Aufsichtsbehörde
> melden und die betroffenen Personen informieren müssen. Falls für Sie die DSGVO gilt, läuft die
> Frist von 72 Stunden ab dieser Mitteilung. Wir unterstützen Sie dabei mit allen Angaben, die uns
> vorliegen.
>
> **Ansprechperson:** `[Name, Funktion, E-Mail, Telefon]`
>
> Freundliche Grüsse
> `[Name, Betreiber]`

#### 28.8.2 Information an betroffene Personen

Verwendet der Betreiber für eigene Daten; Vereine können den Text als Vorlage übernehmen.

> **Betreff:** Wichtige Information zu Ihren Daten bei `[Name des Vereins / hocX]`
>
> Guten Tag `[Anrede]`
>
> Wir informieren Sie über einen Vorfall, der Ihre Daten betrifft.
>
> **Was ist passiert:** `[in einfachen Worten, ohne Fachbegriffe]`
>
> **Welche Ihrer Daten sind betroffen:** `[z. B. Name, E-Mail-Adresse, Telefonnummer]`.
> `[Nicht betroffen sind: …]`
>
> **Was das für Sie bedeuten kann:** `[mögliche Folgen, z. B. betrügerische E-Mails in unserem Namen]`
>
> **Was wir getan haben:** `[Massnahmen]`
>
> **Was Sie tun können:** `[konkrete Schritte, z. B. Passwort ändern, auch bei anderen Diensten mit
> demselben Passwort; bei verdächtigen Nachrichten nicht auf Links klicken]`
>
> Bei Fragen erreichen Sie uns unter `[Name, E-Mail, Telefon]`.
>
> Es tut uns leid, dass es dazu gekommen ist.
>
> Freundliche Grüsse
> `[Name, Organisation]`

### 28.9 Vorbereitung und Übung

- Kontakte in 28.1 eintragen und aktuell halten (die Frist gegenüber den Vereinen steht in 28.2: 48 Stunden);
  Erreichbarkeit ausserhalb der Arbeitszeit regeln.
- Einmal jährlich eine Trockenübung mit einem erfundenen Fall: Einstufen, Belege sichern,
  Verzeichniseintrag, Meldung an einen Testverein. Datum und Erkenntnisse festhalten: `[Datum]`.
- Seit 1.10: Verzeichnis der Datenschutzverletzungen und Versand der Vorfallmeldung an die
  Vereins-Admins aus der Konsole (28.6, 28.3 Schritt 7). Weiter offen (Produkt):
  Datenschutzkontakt je Verein, Vorfalltypen ausserhalb des Anmeldeschutzes.

## 29. Rechtliches: Auftragsbearbeitungsvertrag und Unterauftragsbearbeiter (1.7)

### 29.1 Auftragsbearbeitungsvertrag (AVV)

Datenschutz-Audit 2026-11-28, LEG-003. Konsole › Einstellungen › **Rechtliches** (`/admin/legal`,
owner; Ändern mit Passkey `platform-settings`, jede Änderung im Audit-Log `admin.dpa_version_*`).

1. Der Text liegt als **Entwurf** im Repository: `docs/legal/avv-entwurf.md`. Platzhalter füllen und
   **juristisch prüfen lassen**. Ohne Prüfung nichts veröffentlichen.
2. «Neuer Entwurf»: Versionsnummer (z. B. `1.0`), Gültig-ab-Datum, Titel, geprüften Text einfügen,
   als Quelle Pfad und Commit des Dokuments angeben. Ab 1.10 optional «Was ist neu?»: kurze Übersicht der Änderungen
   gegenüber der letzten Version in einfachen Worten (erscheint im Popup, in der Mail und in den
   Datenschutz-Einstellungen; nach dem Veröffentlichen unveränderlich). Entwürfe sind für Vereine unsichtbar und lassen
   sich ändern oder löschen.
3. **Veröffentlichen** ist der Schalter, ab dem Vereine die Version sehen (ab dem Gültig-ab-Datum)
   und annehmen können. Nicht umkehrbar; der Text ist danach unveränderlich (auch in der Datenbank
   per Trigger). Korrekturen erscheinen als neue Version.
4. Vereine nehmen unter Einstellungen › Datenschutz an (Recht `settings.manage`, frische Anmeldung).
   Gespeichert werden Version, Zeitpunkt, Konto (nur die ID), Rolle und die Prüfsumme des Texts
   (`tenant_dpa_acceptance`, mandantengetrennt mit RLS). Eine fehlende Annahme sperrt nichts; nach
   einer neuen Version sehen die Vereine einen Hinweis.
   **Seit 1.10:** Beim Veröffentlichen geht standardmässig eine Pflichtmitteilung per E-Mail an alle
   Konten mit «Einstellungen verwalten» (Schalter im Dialog, Empfängerzahl vorab; Audit
   `admin.dpa_version_published` mit `notified`). Ab dem Gültig-ab-Datum sehen diese Konten beim
   Öffnen von hocX ein Popup «Ansehen und annehmen» / «Später»; «Später» gilt bis zur nächsten
   Sitzung, das Popup kommt wieder, bis der Verein angenommen hat. Bis dahin gilt die zuletzt
   angenommene Fassung weiter (Vertragsversion ≠ Softwareversion). Die Mail entfällt beim Versand,
   wenn der Verein schon angenommen hat.
5. «Annahmen je Verein» zeigt, wer die aktuelle, eine ältere oder keine Version angenommen hat.
   Nachfassen erfolgt ausserhalb der Anwendung.

Mit der Löschung eines Vereins verschwinden seine Annahmen (CASCADE). Wer den Nachweis darüber
hinaus braucht, exportiert die Übersicht vorher.

### 29.2 Liste der Unterauftragsbearbeiter

Datenschutz-Audit 2026-11-28, LEG-004. Öffentliche Seite `https://<TRAEFIK_WEBSITE_DOMAIN>/subprocessors`
(ohne Website-Domain: `/website/subprocessors`), verlinkt aus der Datenschutzerklärung (Abschnitt
«Hosting, Speicherort und Empfänger») und der Kopfzeile der Rechtsseiten.

- **Pflege:** Konsole › Einstellungen › Rechtliches, Abschnitt «Unterauftragsbearbeiter» (owner,
  Passkey `platform-settings`, Audit `admin.subprocessor_*`). Je Eintrag Anbieter, Zweck, Staat
  (Sitz und, falls abweichend, Ort der Bearbeitung) und Datenkategorien; die Reihenfolge bestimmt
  die Zahl. Die Angaben erscheinen **unverändert öffentlich** - keine Personendaten, nichts Internes.
  Ein Anbieterwechsel braucht keinen neuen Build (Tabelle `subprocessor`, Migration `0332`).
- **Leere Liste:** Die Seite zeigt «Die Liste wird ergänzt», der Systemcheck `subprocessors` warnt
  (`/admin/system`, ntfy). Nach einem Update auf 1.7 ist die Liste leer: **vor** dem Verweis an
  Kunden füllen (mindestens Hosting, Objektspeicher falls extern, Backup-Ziel, Mailversand,
  Captcha-Dienst - die tatsächlichen Anbieter des Betriebs).
- **Vereine informieren:** Änderungen der Liste verschicken **keine** Mail. Die Information löst
  der Betreiber ausdrücklich aus: Knopf «Vereine informieren» (owner, Passkey `platform-settings`,
  Audit `admin.subprocessor_notice_sent`, höchstens dreimal je Stunde). Der Dialog zeigt vorab den
  Empfängerkreis (Zahl der Vereine und der Konten mit «Einstellungen verwalten») und nimmt optional
  das **Datum des Wechsels** und einen **kurzen Text** auf (bis 500 Zeichen, erscheint in der Mail
  als Mitteilung des Betreibers; keine Personendaten). Die Mail ist eine Pflichtmitteilung und geht
  sofort raus; der Link zur Liste setzt `TRAEFIK_WEBSITE_DOMAIN` voraus. Seit 1.10 sehen die
  Empfänger zusätzlich beim nächsten Öffnen von hocX **einmal** ein Popup mit Datum und Text
  (Schliessen = zur Kenntnis genommen, `legal_notice_ack`, Audit `legal.subprocessor_notice_acknowledged`);
  nur die jüngste Information erscheint, ältere als 90 Tage nicht mehr.
- **Ausstehende Information:** Wurde die Liste seit der letzten Information geändert, zeigt die
  Konsole einen Hinweis und der Systemcheck `subprocessor_notice` warnt (`/admin/system`, ntfy), bis
  «Vereine informieren» ausgelöst wurde.
- **Verfahren:** Die Ankündigungsfrist vor einem Wechsel und das Widerspruchsrecht regelt der AVV
  (Ziffer 8). Reihenfolge deshalb: Eintrag anpassen (mit dem künftigen Anbieter), **vor** dem Wechsel
  «Vereine informieren» mit dem Datum des Wechsels, Frist abwarten, dann umstellen. Stimmen Liste
  und Datenschutzerklärung nicht mehr überein, die Erklärung im nächsten Release nachführen.
- Die Einträge werden einsprachig (Deutsch) gepflegt; die Seite weist in anderen Sprachen darauf hin.


## 30. Videos in der Galerie (1.8)

**Update**: Migration `0337_video_assets` (neue Tabelle `video_asset` mit RLS, Spalte
`tenant.video_playback_copies`, kein Backfill). `deploy.sh` startet den neuen Dienst `media-worker`
(Backend-Image, `python -m app.workers.media_worker`) und prüft ffmpeg/ffprobe darin. Neue Ordner
`storage-local/video-cache` (legt `deploy.sh` mit den Rechten der anderen `storage-local`-Ordner an).
ClamAV: `infra/clamav/clamd.conf` erlaubt jetzt 1100 MB je Scan, der Puffer liegt in
`/var/lib/clamav/tmp` (Datenbank-Volume, Platte statt RAM) - der Dienst `clamav` muss dafür neu
starten. Neues internes Netz `media` (Datenbank + media-worker, ohne Internet; ab 1.9.1 im Netz
`database` aufgegangen, Abschnitt 32).

**Schalter**: `VIDEO_UPLOADS_ENABLED` (Standard an). Aus = neue Videos werden mit Code
`videos_disabled` abgewiesen, vorhandene bleiben abspielbar. Weitere Werte optional:
`VIDEO_CLEAN_CACHE_DAYS` (14), `VIDEO_CLEAN_CACHE_MAX_BYTES_PER_TENANT` (20 GiB),
`MEDIA_JOB_LEASE_SECONDS` (900).

**Ressourcen** (WP0, 1.5 CPU): 4K-HEVC → 1080p H.264 rund 2.6x Echtzeit (30 min 4K ≈ 80 min),
Spitze ~0.8 GB (`mem_limit 1536m`); 1-GiB-Scan in clamd ~46 s, plattformweit höchstens einer zur
Zeit. Videos über 30 min werden nicht umgewandelt (nur Download).

**Überwachung**: `/admin/jobs` → `media_worker` (Heartbeat jede Minute), `/admin/system` → Prüfung
`video_queue` (wartende Videos, ältestes, in 24 h gescheiterte). Hängt die Warteschlange:
`docker compose logs media-worker`. Aufträge mit abgelaufener Lease übernimmt ein neu gestarteter
Worker. Mit einem externen S3-Speicherprofil braucht der media-worker eine Route dorthin
(`PARSER_NETWORK_INTERNAL=false`, Abschnitt 32).

**Caches**: Standbilder in `storage-local/thumbnails` (`<id>.jpg`, `<id>-poster.jpg`), bereinigte
Fassungen ohne Telemetriespuren in `storage-local/video-cache` - beide regenerierbar, nicht im
Backup, zählen nicht zum Kontingent. Abspielkopien und Hover-Vorschauen sind eigene Dateien im
Objektspeicher und zählen zum Kontingent («Abspielkopien und Vorschauen»).

**Live Photos: einmalige Nachprüfung (1.12, Migration 0670)**: Bis 1.12 wurden Foto und Live-Clip
nur über den Dateinamen gepaart; ein gleichnamiges normales Video konnte als Live-Clip angehängt
werden (Viewer spielte ein schmaleres Video mit anderem Inhalt). Die Migration legt je vorhandenem
Foto mit Clip eine Zeile in `live_pair_check` an; der media-worker arbeitet sie nach allen anderen
Aufträgen ab (ffprobe und ein Standbild in der Sandbox, ca. 0.3-1 s je Paar, also z. B. 10 000
Live Photos in 1-3 h). Merkmale und Schwellen stehen in `services/live_pair_check.py`
(Seitenverhältnis > Faktor 1.2, Dauer > 4.5 s, pHash-Abstand Mittelbild↔Foto ≥ 26); gehandelt wird
nur bei mindestens zwei Merkmalen: Clip vom Foto lösen und - da ein Live-Clip nie ein eigener
Galerie-Eintrag ist - als eigenes Galerie-Video in den Papierkorb der Organisation legen (Foto
bleibt). Ein Fehlalarm lässt sich dort wiederherstellen (ergibt ein normales Video, wird nicht wieder
angehängt); sonst löscht der Papierkorb ihn nach der üblichen Frist endgültig. Je Mandant entsteht
nach Abschluss ein Audit-Eintrag `gallery.live_pair_check` nur mit Zählern (`checked`, `ok`,
`trashed`, `detached`, `skipped`, `gone`); danach sind seine Zeilen weg. Fortschritt:
`SELECT state, count(*) FROM live_pair_check GROUP BY 1` (leer = erledigt), `/admin/jobs` →
`live_pair_check` (meldet je Prüfung und danach täglich). Kein Eingriff nötig. Betroffene Nutzer
laden das Live Photo (Foto und `.MOV`) einfach erneut hoch: das Foto wird als vorhanden erkannt und
das Live-Video an das bestehende Foto gehängt.

## 31. Secrets rotieren (ab 1.9.1)

Security-Audit 2026-11-28, F-03/F-05/F-06 (Massnahme M5). Grundsätze:

- Werte nur in `.env` ändern und `./scripts/deploy.sh <env>` laufen lassen (gleiche Version genügt).
  `deploy.sh` schreibt `.secrets/` neu und **erstellt jeden Dienst neu, dessen Secret-Datei sich
  geändert hat** (Compose bindet die Datei beim Erstellen des Containers ein; ohne Neuerstellung sähe
  ein laufender Container den alten Wert). Ausnahme: `db` (siehe `POSTGRES_PASSWORD`).
- Neue Zufallswerte: `openssl rand -hex 32`; Fernet-Schlüssel (`DATA_ENCRYPTION_KEY`):
  `openssl rand 32 | openssl base64 -A | tr '+/' '-_'`.
- Rechte: `.env` 0600 (sonst bricht `deploy.sh` ab), `.secrets/` 0700, beide im Besitz des
  Deploy-Benutzers; die Dateien in `.secrets/` bleiben 0644, weil Compose file-Secrets ohne Swarm mit
  den Host-Rechten einbindet und die Container sie als verschiedene UIDs lesen (0400 wäre für alle
  ausser root unlesbar). Schutz ist das Verzeichnis. `deploy.sh` korrigiert zu weite Rechte
  (Schreiben/Ausführen für Gruppe oder andere) und bricht bei Symlinks oder fremden Besitzern ab (F-06).
- Nach einer vermuteten oder bestätigten Kompromittierung die betroffenen Werte nach Abschnitt 33
  (Reihenfolge, ohne `*_PREVIOUS`) rotieren und danach die Notfallmappe (`docs-site/docs/technik/backup/betrieb.md`) aktualisieren.

| Secret | Vorgehen | Ausfall / Folgen |
|---|---|---|
| `AUTH_SECRET` | alten Wert in `AUTH_SECRET_PREVIOUS`, neuen in `AUTH_SECRET`, deployen; nach 14 Tagen (`AUTH_SESSION_ABSOLUTE_HOURS`) `_PREVIOUS` leeren, erneut deployen (Abschnitt 23) | keiner; Zähler/Netz-Baselines beginnen neu |
| `ADMIN_AUTH_SECRET` | alten Wert in `ADMIN_AUTH_SECRET_PREVIOUS`, neuen in `ADMIN_AUTH_SECRET`, deployen; nach `ADMIN_SESSION_TTL_HOURS` (12 h) `_PREVIOUS` leeren, erneut deployen. Mit `_PREVIOUS` gelten nur Sitzungen, die vor dem Neustart des Backends ausgestellt wurden. **Bei Verdacht auf Kompromittierung `_PREVIOUS` leer lassen** (alle Admins melden sich neu an). Signiert seit 1.9.1 nur Admin-Sitzungen | keiner; gespeicherte Geheimnisse bleiben lesbar (eigener `DATA_ENCRYPTION_KEY`). Danach ist ein Zurückgehen auf 1.9.0 nicht mehr möglich (liest Daten mit dem alten Ableitungsweg) |
| `DATA_ENCRYPTION_KEY` | bisherigen Wert in `DATA_ENCRYPTION_KEY_PREVIOUS`, neuen Fernet-Schlüssel in `DATA_ENCRYPTION_KEY`, deployen. `deploy.sh` schlüsselt, sobald das Release läuft, im Dienst `migrate` alle gespeicherten Geheimnisse um (`python -m app.secret_rotation_cli rekey-data`, nur Anzahlen in der Ausgabe). Prüfen: `$DC run --rm --no-deps migrate python -m app.secret_rotation_cli rekey-data --check` meldet «Alle … verschlüsselt» (Exit 0); erst dann `_PREVIOUS` leeren und erneut deployen | keiner; während der Rotation lesen alle Dienste mit beiden Schlüsseln. «unlesbar > 0» = Wert passt zu keinem Schlüssel → `_PREVIOUS` nicht leeren, Ursache klären. Nach der Rotation kein Zurückgehen auf Releases vor 1.9.1 |
| `CAMERA_SERIAL_KEY` | neuen Wert (64 Hex) setzen, deployen | neue Fotos derselben Kamera erscheinen als neues Gerät (Abschnitt 25) |
| `CLIENT_IP_SIGNING_SECRET` (1.13) | neuen Wert (64 Hex) setzen, deployen (backend und frontend werden neu erstellt) | keiner; bis beide neu laufen gilt kurz die Adresse des Frontends (Abschnitt 38) |
| `APP_DB_PASSWORD`, `ABGABEBOX_DB_PASSWORD`, `PHOTO_WORKER_DB_PASSWORD`, `GEO_DB_PASSWORD`, `CONNECTOR_DB_PASSWORD`, `PLATFORM_ADMIN_DB_PASSWORD` | neues Passwort **sowohl** im `*_DB_PASSWORD` **als auch** in der zugehörigen `*_DATABASE_URL` eintragen, deployen. `deploy.sh` prüft, dass beide übereinstimmen, setzt das Rollenpasswort nach der Migration selbst (`python -m app.db_role_passwords sync`: SCRAM-Verifier, kein Klartext an den Server, «Passwort neu gesetzt»/«unverändert» je Rolle) und erstellt die Dienste mit der neuen URL neu | im Wartungsfenster: zwischen Abgleich und Neuerstellung können sich alte Container nicht neu anmelden (bestehende Verbindungen bleiben) |
| `POSTGRES_PASSWORD` (Owner `hocx`, in `DATABASE_URL`) | `$DC exec -T db psql -U hocx -d hocx` → `\password hocx` (neues Passwort), dann `POSTGRES_PASSWORD` und das Passwort in `DATABASE_URL` in `.env` ändern, deployen | kurz: backup-worker wird neu erstellt; `db` läuft weiter (der Wert wirkt nur bei der Erstinitialisierung) |
| `ADMIN_GATE_SECRET` | neuen Wert setzen, deployen (schreibt `admin-gate.yml`, Abschnitt 21) | Admin-API wenige Sekunden 404, bis Traefik die Datei neu liest |
| `REDIS_PASSWORD` | neuen Wert setzen, deployen (`redis` und alle Dienste mit `redis_password` werden neu erstellt) | Redis wenige Sekunden nicht erreichbar (im Wartungsfenster) |
| `CLOUD_IMPORT_TOKEN_KEY` | wie in Abschnitt 27 (`_PREVIOUS`, nach 7 Tagen leeren) | keiner |
| `CONNECTIONS_SECRET_KEY` | bisherigen Wert in `CONNECTIONS_SECRET_KEY_PREVIOUS`, neuen setzen, deployen; der Abgleich schlüsselt gespeicherte Zugänge selbst um (`connections/sync.py::reencrypt_pending`), danach `_PREVIOUS` leeren | ohne `_PREVIOUS`: eCamp-Verbindungen pausieren, Passwort neu eingeben |
| `ABGABEBOX_CAPTCHA_SESSION_SECRET`, `INITIAL_ADMIN_PASSWORD` | neuen Wert setzen, deployen | laufende Captcha-Sitzungen der Abgabebox enden; das Initialpasswort wirkt nur bei leerer Admin-Tabelle |
| `EXPORT_ENCRYPTION_KEY` | ab 1.20: bisherigen Wert in `EXPORT_ENCRYPTION_KEY_PREVIOUS`, neuen (64 Hex, `openssl rand -hex 32`) in `EXPORT_ENCRYPTION_KEY`, deployen. Neue Exporte nutzen den neuen Schlüssel, ältere ohne Passwort öffnet der bisherige (erkannt am `key_id`). Nach `EXPORT_RETENTION_DAYS` (keine alten Exporte mehr offen) `_PREVIOUS` leeren, erneut deployen | keiner; ohne `_PREVIOUS` lassen sich ältere Exporte ohne Passwort nicht mehr öffnen |
| `STORAGE_CREDENTIALS_KEY` | ab 1.20 (F-05): bisherigen Wert in `STORAGE_CREDENTIALS_KEY_PREVIOUS`, neuen (`openssl rand -hex 32`) in `STORAGE_CREDENTIALS_KEY`, deployen. Alle Dienste mit Objektspeicher lesen mit beiden Schlüsseln; sobald das Release läuft, schlüsselt `deploy.sh` im Dienst `migrate` die Zugangsdaten aller Speicherprofile um (`python -m app.secret_rotation_cli rekey-storage`, nur Anzahlen). Prüfen: `$DC run --rm --no-deps migrate python -m app.secret_rotation_cli rekey-storage --check` meldet «Alle Zugangsdaten … verschlüsselt» (Exit 0); erst dann `_PREVIOUS` leeren und erneut deployen. Rotation erst, wenn 1.20 oder neuer läuft; bis zum Umschlüsseln kein Rollback auf ein älteres Release (es kennt `_PREVIOUS` nicht) | keiner; «unlesbar > 0» = Wert passt zu keinem Schlüssel → `_PREVIOUS` nicht leeren, Ursache klären |
| `LOG_SIGNING_KEY` (1.20, TM-06) | neuen Wert (`openssl rand -hex 32`) setzen, deployen; danach den neuen öffentlichen Schlüssel notieren (`docker compose -p hocx exec job-worker python -m app.log_offsite_cli public-key`). Den alten öffentlichen Schlüssel aufbewahren - ältere Objekte im Offsite-Ziel prüft `verify` nur damit | keiner; ältere Objekte bleiben mit dem alten Schlüssel prüfbar |
| `LOCAL_S3_ACCESS_KEY` + `LOCAL_S3_SECRET_KEY`, `LOCAL_S3_ABGABEBOX_ACCESS_KEY` + `LOCAL_S3_ABGABEBOX_SECRET_KEY`, `LOCAL_S3_PHOTO_WORKER_ACCESS_KEY` + `LOCAL_S3_PHOTO_WORKER_SECRET_KEY` | neues **Paar** (Access Key `GK` + 24 Hex, Secret 64 Hex) in `.env`, deployen: `storage-init` importiert einen noch unbekannten Schlüssel und gibt ihn für den Bucket frei (`infra/garage/bootstrap.py`); das Backend trägt ihn beim Start ins eingebaute Profil ein. Nur das Secret bei gleichem Access Key zu ändern wirkt **nicht**. Alten Schlüssel in Garage löschen: manuell (kein Skript). Nur mit Wartungsfenster und Objekt-Backup (Abschnitt 14) | ungetestet; vor dem Ernstfall auf dem Test-Host üben |
| `GARAGE_RPC_SECRET`, `GARAGE_ADMIN_TOKEN` | manuell (kein Skript): Wert ersetzen, deployen, `local-s3` neu erstellen | ungetestet; Garage-Admin-API lauscht nur im Container |
| `CF_DNS_API_TOKEN`, `CLOUD_IMPORT_*_CLIENT_SECRET`, `CLOUD_IMPORT_GOOGLE_API_KEY`, `CLOUD_IMPORT_DROPBOX_APP_SECRET`, `FRIENDLY_CAPTCHA_API_KEY` | beim Anbieter neu ausstellen, in `.env` setzen (bei Cloud-Import auch `_EXPIRES`), deployen, alten Wert beim Anbieter widerrufen (Abschnitt 27.1–27.3); bei `CF_DNS_API_TOKEN` wird `traefik` neu erstellt | bis zum Deploy scheitern neue Anmeldungen beim Anbieter bzw. die Zertifikatserneuerung per DNS-01 |
| `BACKUP_PASSPHRASE`, Borg-Schlüssel | nur nach `docs-site/docs/technik/backup/betrieb.md` (Schlüssel-Export, Notfallmappe) | - |
| `DEMO_TOTP_SEED` (nur Testumgebung) | Wert ersetzen, deployen | Demo-Konten im Authenticator neu einrichten |
| Nicht in `.env`: SMTP-Passwort, ntfy-Token, Status-Token (Uptime Kuma) | im Admin-Panel › Benachrichtigungen neu setzen bzw. neu erzeugen (Passkey); SMTP-Passwort zuerst beim Mailanbieter ändern; Status-Token danach in Uptime Kuma eintragen | bis dahin keine Mails bzw. Alarme |
| Nicht in `.env`: TLS-Schlüssel (`acme.json`), OpenZiti-Identitäten, Deploy-SSH-Schlüssel, Wartungsschlüssel der Storage Box, GitHub/GHCR-Token, Hoster-, DNS- und Storage-Box-Konsole | manuell beim jeweiligen Anbieter (kein Skript) | – |

Nicht geheim und deshalb nicht in der Tabelle: `*_CLIENT_ID`, `*_ACCESS_KEY` allein (ohne Secret),
`FRIENDLY_CAPTCHA_SITEKEY`, Domains, Pfade, Schwellwerte.

**Übergang 1.9.0 → 1.9.1 (M5/F-03):** `env_migrate.sh` schreibt `DATA_ENCRYPTION_KEY` und `CAMERA_SERIAL_KEY`
als genau die Werte, die bis 1.9.0 aus `ADMIN_AUTH_SECRET` abgeleitet wurden: nichts wird umgeschlüsselt,
Kamera-Kürzel bleiben gleich, ein Rollback auf 1.9.0 liest weiter alles. `job-worker` und
`backup-worker` bekommen `ADMIN_AUTH_SECRET` nicht mehr, nur noch die Datenschlüssel; der
`storage-worker` weder `AUTH_SECRET` noch `ADMIN_AUTH_SECRET`. Für ein Backend-Image vor 1.9.1 (Rollback,
`HOCX_VERSION` auf eine ältere Version) hängt `deploy.sh` automatisch `docker-compose.legacy-secrets.yml`
an, das den alten Workern die Werte zurückgibt. Zur vollständigen Trennung nach einer vermuteten
Kompromittierung `DATA_ENCRYPTION_KEY` wie oben rotieren - danach ist kein Rollback auf 1.9.0 mehr möglich:
`deploy.sh` startet ein Backend-Image vor 1.9.1 nur, solange `DATA_ENCRYPTION_KEY`/`CAMERA_SERIAL_KEY` die aus
`ADMIN_AUTH_SECRET` abgeleiteten Werte sind und keine Rotation läuft, sonst bricht es ab (auch der
automatische Rollback).

**Schlüsselprüfung bei jedem Deploy:** nach der Migration prüft `deploy.sh` mit `rekey-data --check`, ob die
gespeicherten Geheimnisse lesbar sind. Ist **kein einziger** Wert lesbar (falscher `DATA_ENCRYPTION_KEY`,
z. B. falsch kopiert oder beim Restore leer gelassen), bricht es vor dem Start der Dienste ab; das bisherige
Release läuft weiter. Einzelne unlesbare Werte (z. B. noch mit einem früher gewechselten `ADMIN_AUTH_SECRET`
verschlüsselt) sind nur ein Hinweis - diese Werte neu setzen (TOTP neu einrichten, SMTP-Passwort neu
eintragen). Bewusst übergehen: `HOCX_ALLOW_UNREADABLE_SECRETS=1 ./scripts/deploy.sh <env>`.

`decrypt_secret` gibt bei einem falschen Schlüssel nicht mehr still den Chiffretext zurück (bis 1.9.0 wurde
er z. B. als SMTP-Passwort verwendet), sondern meldet einen Fehler (Fehlerprotokoll im Admin-Portal).
Werte ohne Fernet-Form (Klartext aus der Zeit vor der Verschlüsselung) kommen unverändert zurück.

## 32. Netze und Container-Härtung (1.9.1)

Security-Audit 2026-11-28 (M2, M16, M17, E-02 bis E-08). Der Release-Stack hat kein flaches
Standardnetz mehr; jeder Dienst hängt nur in den Netzen, die er braucht
(`scripts/tests/test_release_config.sh` prüft die Mitglieder):

| Netz | intern | Mitglieder | Zweck |
|---|---|---|---|
| `edge` | nein | traefik, backend, frontend, admin-frontend, abgabebox-backend, abgabebox-frontend, docs, claude-connector | Traefik → Apps; Frontends → `backend:8000`; Ausgang dieser Dienste |
| `database` | ja | db, backend, migrate, backup-worker, storage-worker, document-worker, media-worker, photo-analysis-worker, job-worker, claude-connector, abgabebox-backend | Postgres (ersetzt `default` und `media`) |
| `scan` | ja | clamav, backend, job-worker, abgabebox-backend | ClamAV :3310 |
| `egress` | nein, ohne Verbindungen untereinander | job-worker, backup-worker, storage-worker | nur Weg nach draussen (SMTP, Datei-Import, GeoIP, eCamp/OpenHolidays, Storage Box, externes S3) |
| `clamav-egress` | nein | clamav | freshclam (Signaturen) |
| `parser-egress` | ja (Standard) | document-worker, media-worker, photo-analysis-worker | Route zu einem externen S3-Profil, nur mit `PARSER_NETWORK_INTERNAL=false` |
| – (`network_mode: none`) | – | parser-worker (1.14) | kein Netz; erreichbar nur über den Unix-Socket in `storage-local/parser` (Abschnitt 44) |
| `storage`, `cache`, `docker-api`, `traefik-docker-api`, `maintenance` | ja | unverändert | |

**Kein Internet** haben: db, redis, die Socket-Proxys, local-s3, maintenance-page und die
Parser-Worker (document-, media-, photo-analysis-worker); der parser-worker (1.14) hat gar kein Netz. Die Kindprozesse des document-worker
(LibreOffice, Poppler, Tesseract, Parser) laufen zusätzlich unter Landlock wie ffmpeg im
media-worker (kein Zugriff auf `/run/secrets` und Speicherpfade, kein TCP). Fehlt Landlock im
Kernel, verarbeitet der document-worker weiter ohne diese Eingrenzung und meldet das einmal im
Fehlerprotokoll.

**Externes S3-Speicherprofil** (Hetzner, AWS, S3-kompatibel): die Parser-Worker erreichen es nur,
wenn `PARSER_NETWORK_INTERNAL=false` in `.env` steht, danach `deploy.sh`. Dieselbe Variable gilt an
zwei Stellen: in Compose steuert sie, ob das Netz `parser-egress` der Worker intern ist, und
`deploy.sh` reicht sie unverändert an das Backend durch (Umgebung `PARSER_NETWORK_INTERNAL`), das
daraus den Wert im Adminportal (Storage und `/admin/system`) und die Sperre ableitet. Solange sie
`true` ist (Standard), lässt das Backend eine Migration auf ein externes Ziel weder anlegen noch
starten oder fortsetzen (409, Code `parser_network_internal`); ein lokales Ziel bleibt erlaubt.
`/admin/system` meldet ein aktives externes Profil ohne Route als Warnung «Netz der Parser-Worker».
Mit dem lokalen S3 die Variable wieder entfernen.

**Client-IP**: Backend, Connector und Abgabebox werten `X-Forwarded-For` nur aus, wenn die
Verbindung von `traefik` kommt (`TRUSTED_PROXY_HOSTS`, Standard `traefik`, Namensauflösung im Netz
`edge`, 30 s zwischengespeichert). Leer gesetzt (`TRUSTED_PROXY_HOSTS=`) gilt wieder jede private
Adresse als Proxy (Stand bis 1.9.0). Zeigt `/admin/system` → Anmeldeschutz viele private
Quelladressen, ist die Auflösung gestört.

**Admin-Gate und Admin-Frontend** (1.10.2): Das Admin-Frontend prüft die Admin-Sitzung serverseitig
direkt bei `http://backend:8000` und reicht dafür Gate-Header und Admin-Domain (`X-Forwarded-Host`)
weiter. Das Backend nimmt diesen Host nur von Traefik (`TRUSTED_PROXY_HOSTS`) oder von den Diensten in
`ADMIN_FRONTEND_HOSTS` (Standard `admin-frontend`, gleiche Namensauflösung und Zwischenspeicherung) an
- nur für die Admin-Domain-Prüfung, nie für die Client-IP; das Gate-Secret bleibt Pflicht. Fehlt der
Dienst dort (1.9.1 bis 1.10.1 ohne Workaround), zeigt jede Konsolen-Seite nach der Anmeldung nur die
Fehlerseite. Der Deploy prüft das mit «Admin: Konsole ohne Anmeldung leitet zur Anmeldung»
(`scripts/lib/traefik_checks.sh`). Ein Workaround `TRUSTED_PROXY_HOSTS=traefik,admin-frontend` in
`.env` ist überflüssig und lässt zusätzlich das Admin-Frontend als Proxy für die Client-IP gelten;
`deploy.sh` warnt davor und nennt den Befehl zum Bereinigen. Fällt die Namensauflösung von
`ADMIN_FRONTEND_HOSTS` aus, gilt die letzte Adresse höchstens 60 s, danach niemand (fail closed;
anders als `TRUSTED_PROXY_HOSTS`, das den letzten Stand behält).

**`tenant-domains.yml` mit falschem Besitzer** (1.10.2): Die Datei muss uid 5000 (Backend) gehören,
sonst darf das Backend sie im Sticky-Verzeichnis (3770) nicht ersetzen. Typische Ursache: ein auf dem
Server mit der Dev-Compose gestartetes Backend (der Deploy warnt dann vor «Spuren der Dev-Compose»).
Das Backend startet trotzdem mit dem bestehenden Stand und meldet den Fehler im Fehlerprotokoll;
`/admin/system` zeigt «Routing-Datei der Mandanten-Domains» kritisch (ntfy-Alarm «Routing-Datei
veraltet»), solange die Datei nicht dem Backend gehört oder das Schreiben scheiterte;
Domain-Änderungen scheitern, bis `scripts/deploy.sh` Besitzer und Rechte repariert und verwaiste
`tenant-domains.yml.*.tmp` (älter als 10 Minuten) entfernt.

**Traefik-Dateiprovider** (E-06): `/admin/system` → «Traefik-Konfigurationsdateien» listet
unbekannte `*.yml`/`*.yaml`/`*.toml` oder Unterordner in `infra/traefik/dynamic` (kritisch, ntfy).
Herkunft klären (das Backend kann dort schreiben), Datei entfernen oder als host-eigene Datei in
`TRAEFIK_HOST_DYNAMIC_FILES` freigeben. Bekannte Dateien: `TRAEFIK_KNOWN_DYNAMIC_FILES` in
`backend/app/services/system_health_service.py`.

**Härtung**: `db` und `redis` laufen read-only mit `no-new-privileges` (Redis ohne
Standard-Capabilities, `/data` im RAM - kurzlebige Zustände gingen schon bisher bei jedem
Neuerstellen verloren); jeder Dienst hat `pids_limit`; job-worker-`/tmp` ist `noexec`; Traefik
(`/ping` nur auf 127.0.0.1:8082 im Container) und die Socket-Proxys haben Healthchecks; der
Backend-Socket-Proxy gibt keine Docker-Ereignisse mehr frei (`EVENTS: 0`). HSTS setzt nur Traefik
(`infra/traefik/dynamic/security.yml`, Entscheid zu Vereinsdomains dort).

**Prüfen nach dem Update** (Test-Host):

```bash
P=hocx; docker compose ps   # alle healthy, traefik mit Health-Status
docker network ls | grep "${P}_"   # database, scan, egress, clamav-egress, parser-egress neu; alte default/media leer
docker exec ${P}-document-worker-1 python3 -c "import socket; socket.create_connection(('1.1.1.1', 443), timeout=5)"   # muss scheitern
docker exec ${P}-job-worker-1 python3 -c "import socket; socket.create_connection(('openholidaysapi.org', 443), timeout=5)"   # klappt
docker run --rm --network ${P}_edge alpine:3.20 nc -zw3 db 5432   # muss scheitern (bad address)
```

Leere alte Netze (`<projekt>_default`, `<projekt>_media`) räumt `docker network rm` weg, sobald
kein Container mehr daran hängt; sie stören nicht.

## 33. Bestätigte Kompromittierung (Sicherheitsvorfall)

Gilt, sobald ein Angreifer nachweislich oder sehr wahrscheinlich **Zugang erlangt hat** (Konto,
Server, Container, Backup-Geheimnis, Daten). Abgewehrte Anmeldeversuche und Alarme ohne
erfolgreichen Zugriff: Abschnitt 23. Meldepflichten, Fristen, Verzeichnis und Mustertexte stehen
**nur** in Abschnitt 28 und laufen parallel ab dem Zeitpunkt der Kenntnis (Security-Audit
2026-11-28, D-04, F-05, H-06, H-07).

Rollen wie 28.1 (Vorfallleitung, Technik, Kommunikation, rechtliche Abklärung). Platzhalter in
`[…]` legt der Betreiber vorab fest.

### 33.1 Schweregrade und Entscheidungsbefugnis

| Stufe | Beispiele | Wer entscheidet | Sofort erlaubt ohne Rückfrage |
|---|---|---|---|
| **K1 kritisch** | Server oder Container übernommen, Plattform-Admin-Konto übernommen, Borg-Passphrase/-Schlüssel oder `.env` abgeflossen, laufender Datenabfluss, Mandantenübergriff | Vorfallleitung; nicht erreichbar innert `[30 min]` → Technik | Wartungsmodus (Abschnitt 20), Dienste stoppen, Netze sperren, Admin-Sessions beenden |
| **K2 hoch** | ein Mandantenkonto übernommen, ein öffentlicher Link missbraucht, OAuth-/SMTP-/S3-Zugang eines Drittanbieters offengelegt | Vorfallleitung | Konto sperren, Sessions beenden, Link widerrufen, betroffenes Secret rotieren |
| **K3 Verdacht** | Alarm `authz_probe`/`rls_violation`/`stepup_failures` (ab 1.9.1), auffälliger Audit-Eintrag, Meldung Dritter ohne Beleg | Technik, Vorfallleitung informiert | nur Beobachten und Beweise sichern (33.3); bei Bestätigung hochstufen |

Im Zweifel die höhere Stufe. Neustarts, Restores, `DROP DATABASE` und das Löschen von Containern
oder Volumes nur auf Entscheid der Vorfallleitung und **erst nach 33.3**.

### 33.2 Reihenfolge der Eindämmung

1. Zeitpunkt der Kenntnis notieren, Vorfallleitung informieren, Eintrag im Verzeichnis 28.6.
2. Laufenden Abfluss stoppen, ohne Spuren zu zerstören: Wartungsmodus bzw. betroffenen Dienst mit
   `docker compose -p hocx stop <dienst>` anhalten (**nicht** `down`, `rm` oder `restart`).
3. Beweise sichern (33.3) – vor jeder Rotation, jedem Neustart und jedem Restore.
4. Zugänge schliessen: Konten sperren, Sessions beenden (33.6), öffentliche Links widerrufen
   (Mandant-Einstellungen › Zugangslinks), angreifende Netze sperren (Konsole › Sicherheit).
5. Secrets rotieren (33.5) in dieser Reihenfolge: Plattform-Admin-Zugang → `AUTH_SECRET`/
   `ADMIN_AUTH_SECRET` → `DATA_ENCRYPTION_KEY` → DB-Rollen → Objektspeicher → Backup → Drittanbieter.
6. Bereinigen: Ursache beheben, bei Server-Kompromittierung Neuaufbau (33.4 C), sonst ggf. Restore.
7. Freigabe nach Prüfung (Anmeldung, Stichproben, Systemstatus grün, erstes Backup erfolgreich),
   danach erhöhte Beobachtung (Konsole › Sicherheit, Audit-Log) für `[14 Tage]`.
8. Mandanten informieren (33.7) und Meldungen nach Abschnitt 28 – parallel ab Schritt 1.

### 33.3 Beweissicherung vor Restore oder Neustart

Container-Logs rotieren nach 3 × 10 MB je Dienst (`max-size: 10m`, `max-file: 3` in den
Compose-Dateien); ein Neustart oder `--force-recreate` verwirft sie. Deshalb zuerst:

```bash
ts=$(date -u +%Y%m%dT%H%M%SZ); mkdir -m 700 -p ~/incident-$ts && cd ~/incident-$ts
# Logs aller Container des Stacks (auch gestoppte), mit Zeitstempeln
for c in $(docker ps -a --filter label=com.docker.compose.project=hocx --format '{{.Names}}'); do
  docker logs --timestamps "$c" > "$c.log" 2>&1
done
docker ps -a --no-trunc > containers.txt
docker inspect $(docker ps -aq --filter label=com.docker.compose.project=hocx) > inspect.json
# Sicherheitstabellen (Owner-Rolle, Zeitraum anpassen)
for q in \
  "auth_event:SELECT * FROM auth_event WHERE ts >= now() - interval '90 days'" \
  "audit_log:SELECT * FROM audit_log WHERE created_at >= now() - interval '90 days'" \
  "security_incident:SELECT * FROM security_incident" \
  "security_incident_activity:SELECT * FROM security_incident_activity" \
  "system_error_log:SELECT * FROM system_error_log WHERE created_at >= now() - interval '30 days'"; do
  docker compose -p hocx exec -T db psql -U hocx -d hocx \
    -c "\copy (${q#*:}) TO STDOUT WITH CSV HEADER" > "${q%%:*}.csv"
done
sha256sum * > SHA256SUMS
```

- Zusätzlich oder statt `psql`: Konsole › Sicherheit › Export (Anmeldeereignisse bzw. Audit-Log,
  höchstens 92 Tage, nur verschlüsselt, owner mit Passkey).
- **Geschütztes Backup** anlegen (System › Backups, «geschützt» mit Begründung), sofern der
  Server als vertrauenswürdig genug gilt; bei Server-Kompromittierung (33.4 C) stattdessen die
  Platte bzw. einen Snapshot beim Hoster sichern `[Weg beim Hoster]`.
- Ordner verschlüsselt und ausserhalb des Hosts ablegen `[Ablageort]`, Hashwerte ins Verzeichnis
  28.6. Die Dateien enthalten Personendaten (pseudonymisiert nur in `auth_event`) – nicht in
  Tickets oder Chats kopieren.
- **Restore:** Wiederherstellungspunkt **vor** dem vermuteten Einbruch wählen (Zeitpunkt aus
  `auth_event`/`audit_log`/Logs, im Zweifel früher). Ein Voll-Restore übernimmt nur `audit_log`;
  `auth_event`, `security_incident*` und `system_health_event` stammen danach aus dem Punkt
  (H-06). Die bisherige Datenbank bleibt als `hocx_pre_restore_<zeit>` erhalten – erst nach
  Abschluss der Auswertung entfernen (Befehl in `docs-site/docs/technik/backup/restore.md`).
  Ebenso die bisherige Storage-Generation.

### 33.4 Checklisten je Szenario

**A – Mandantenkonto übernommen (K2)**

- [ ] Sessions beenden: Vereins-Admin unter Mandant-Einstellungen › Sicherheit «Sitzungen
  beenden» (Recht `access.manage`, frische Bestätigung) oder Plattform-Admin über den Vorfall
  («Gerät widerrufen») bzw. die Mandanten-Kontoverwaltung (Deaktivieren, Passkey).
- [ ] Passwort-Reset auslösen lassen («Passwort vergessen» beendet alle Sessions und vergisst die
  Geräte), zweiten Faktor zurücksetzen (Vereins-Admin oder Plattform-Admin, Passkey) und neu
  einrichten lassen.
- [ ] Vom Konto erstellte öffentliche Links, Kalender-Abos, CalDAV-Verbindungen und
  Claude-Verbindungen widerrufen (Mandant-Einstellungen › Zugangslinks).
- [ ] Cloud-Import-Verbindungen und eCamp-Zugänge des Kontos trennen (Verknüpfungen).
- [ ] Audit-Log des Mandanten für den Zeitraum prüfen: Exporte, Rollen- und Rechteänderungen,
  neue Konten, Löschungen, Freigaben. Neu angelegte Konten/Rollen zurücknehmen.
- [ ] Datenabfluss geprüft? Sonst weiter mit E.

**B – Plattform-Admin-Konto übernommen (K1)**

- [ ] Admin-Sessions beenden: im Vorfall «Admin-Sessions beenden» oder auf dem Host
  `docker compose -p hocx exec backend python -m app.admin_cli reset-password --email <admin>`
  (neues Passwort, beendet alle Sessions und offenen Login-Vorgänge).
- [ ] Passkeys des Kontos entfernen: `… python -m app.admin_cli reset-passkeys --email <admin>`;
  danach sofort selbst anmelden und neuen Passkey einrichten (Abschnitt 22). Ab 1.9.1 gilt für die
  Ersteinrichtung eine Frist; abgelaufen → `… python -m app.admin_cli allow-passkey-setup --email <admin>`.
- [ ] Konto bis zur Klärung sperren: `… python -m app.admin_cli deactivate --email <admin>`
  (wieder freigeben: `activate --email <admin>`), Rolle bei Bedarf herabsetzen:
  `… python -m app.admin_cli set-role --email <admin> --role support` (bzw. `owner`). Diese drei
  Befehle gibt es ab 1.9.1.
- [ ] Alle anderen Admin-Konten prüfen (neue Konten, Rollenwechsel, neue Passkeys) – Audit-Log
  `admin.*`, Konsole › Sicherheit (Regeln `admin_mfa`, `admin_new_device`).
- [ ] Was das Konto konnte, als offengelegt behandeln: Benachrichtigungs- und SMTP-Einstellungen,
  Status-Token, Speicherprofile, Backup-Einstellungen, Mandanten-Exporte → 33.5 (SMTP, ntfy,
  Status-Token, `EXPORT_ENCRYPTION_KEY`, S3) und Audit-Log auf Exporte/Restores prüfen.
- [ ] Zugang über OpenZiti: Identität des betroffenen Geräts im Ziti-Controller widerrufen
  (manuell, nicht im Repo).

**C – Server oder Container kompromittiert (K1)**

- [ ] 33.3 vollständig, inkl. Snapshot beim Hoster; danach Server vom Netz bzw. Wartungsmodus.
- [ ] Container-Übernahme: welche Secrets der Container hatte, steht in
  `docker-compose.release.yml` (`secrets:` je Dienst); diese gelten als abgeflossen. Das Backend
  hält fast alle (Owner-DB-URL, alle Rollenpasswörter, Auth-Secrets) → wie Host-Übernahme
  behandeln. Der `backup-worker` hält Borg-Passphrase und -Schlüssel → zusätzlich D.
- [ ] Host-Übernahme: **Neuaufbau auf neuem Server** (Abschnitt 8, dann
  `./scripts/deploy.sh prod --restore-from-backup`, `docs-site/docs/technik/backup/restore.md`)
  statt Bereinigung. Dabei **alle** Secrets aus 33.5 neu erzeugen, nicht die `.env` aus der
  Notfallmappe unverändert übernehmen; Ausnahme: die Schlüssel, die zum Lesen alter Daten nötig
  sind (`STORAGE_CREDENTIALS_KEY`, `DATA_ENCRYPTION_KEY`, `EXPORT_ENCRYPTION_KEY`), siehe
  Nebenwirkungen in 33.5.
- [ ] Wiederherstellungspunkt vor dem vermuteten Einbruch; Löschjournal läuft automatisch
  (Abschnitt 15).
- [ ] Deploy-Benutzer, SSH-Schlüssel des Hosts, Cloudflare-Token, GHCR-/GitHub-Zugänge,
  Storage-Box-Konsole und OpenZiti-Identitäten des Servers erneuern (manuell, kein Skript).
- [ ] Images nur aus der signierten Promotion (`deploy.sh` prüft die Signatur); keine lokal
  gebauten Images vom alten Server übernehmen.

**D – Backup-Schlüssel oder Borg-Passphrase abgeflossen (K1)**

Wer Passphrase und Schlüssel (bzw. Zugang zum `backup-worker`) hat, kann **alle** Backups lesen;
mit dem append-only-Schlüssel kann er Archive logisch löschen (H-07, H-03).

- [ ] Backup-SSH-Schlüssel auf der Storage Box aus `authorized_keys` entfernen; neuen Schlüssel
  erzeugen und mit `--append-only` hinterlegen (`docs-site/docs/technik/backup/betrieb.md`,
  Schritte 1 und 3).
- [ ] **Kein** `compact` mit dem Wartungsschlüssel, bis geklärt ist, ob Archive gelöscht wurden
  (Wartungsschlüssel: `list` gegen die erwarteten Punkte; Storage-Box-Snapshots prüfen).
- [ ] Neues Repository mit neuer Passphrase: `BACKUP_PASSPHRASE` neu, `BACKUP_REPOSITORY_PATH`
  auf einen neuen Pfad (und `--restrict-to-repository` in `authorized_keys` anpassen),
  `./scripts/deploy.sh prod`, dann
  `docker compose -p hocx exec backup-worker python -m app.backup.cli init --i-understand-this-creates-a-new-repository`,
  neue ID als `BACKUP_REPOSITORY_ID`, `… cli export-key --paper` in die Notfallmappe. Eine
  blosse Passphrasen-Änderung genügt nicht (der Repository-Schlüssel kann bereits exportiert
  sein); einen Befehl dafür gibt es in hocX nicht.
- [ ] Altes Repository nicht sofort löschen (enthält die Punkte vor dem Vorfall); Zugang nur noch
  mit dem Wartungsschlüssel, Löschen nach Entscheid der Vorfallleitung. Für betroffene Vereine ist
  das ein Abfluss nach Abschnitt 28 (alle Daten bis zum ältesten Punkt).
- [ ] Erstes Backup, Restore-Test und Integritätsprüfung im neuen Repository erfolgreich.

**E – Datenabfluss (K1/K2)**

- [ ] Weg bestimmen: Konto (A/B), öffentlicher Link, Export, Fehlversand, Mandantenübergriff
  (Programmfehler), Container/Server (C), Backup (D), Drittanbieter.
- [ ] Weg schliessen: Link widerrufen, Export-/Freigabe-Funktion des Mandanten vorübergehend
  abschalten (Feature/Plan im Plattform-Admin), fehlerhaften Stand zurücknehmen (Abschnitt 5).
- [ ] Umfang je Verein (28.3 Schritt 5) aus `audit_log` (Exporte, Downloads, Freigaben),
  Container-Logs (Traefik/Backend: Pfade, Tokens nur gekürzt) und `auth_event`.
- [ ] Mandantenübergriff durch Programmfehler: RLS-Fehler (`rls_violation`, ab 1.9.1) und
  Fehlerprotokoll prüfen, Fix als Notfall-Patch, Test für den Fremd-Mandanten-Fall.
- [ ] Meldungen nach Abschnitt 28.

### 33.5 Secrets rotieren

Vorgehen und Nebenwirkungen je Secret stehen in **Abschnitt 31 «Secrets rotieren»** (Tabelle aller
Secrets aus `.env*.example` und der Werte ausserhalb der `.env`). `deploy.sh` erstellt jeden Dienst
neu, dessen Secret-Datei sich geändert hat, und gleicht die Passwörter der Datenbankrollen selbst ab.
Bei einer Kompromittierung zusätzlich:

- **Keinen alten Wert als `*_PREVIOUS` stehen lassen**, wenn der alte Wert dem Angreifer bekannt
  sein kann (`AUTH_SECRET`, `ADMIN_AUTH_SECRET`, `CLOUD_IMPORT_TOKEN_KEY`, `CONNECTIONS_SECRET_KEY`) –
  sonst bleiben seine Sessions bzw. Schlüssel gültig. Ausnahme `DATA_ENCRYPTION_KEY`: der alte Wert
  muss als `_PREVIOUS` bleiben, bis `rekey-data --check` alles mit dem neuen Schlüssel meldet
  (er öffnet nur gespeicherte Werte, keine Sessions), danach sofort leeren.
- eCamp-Passwörter (`CONNECTIONS_SECRET_KEY`) und ohne Passwort erstellte Exporte
  (`EXPORT_ENCRYPTION_KEY`) als offengelegt behandeln.
- Alte Werte, die für Restores älterer Punkte nötig sind (`STORAGE_CREDENTIALS_KEY`,
  `DATA_ENCRYPTION_KEY`, `EXPORT_ENCRYPTION_KEY`), in der Notfallmappe als «kompromittiert»
  markiert behalten.

### 33.6 Sessions beenden

| Wer | Weg |
|---|---|
| eigene Sessions (Mandant) | Mein Profil › Sicherheit › Geräte: einzelne oder alle anderen abmelden; `/api/auth/logout-all` |
| ein Mandantenkonto | Vereins-Admin: Mandant-Einstellungen › Sicherheit «Sitzungen beenden» (setzt `session_revoke_at`); Passwort-/Faktor-Reset, Deaktivieren und Login-Entzug beenden ebenfalls alle Sessions |
| ein Mandantenkonto (Plattform) | Vorfall › «Gerät widerrufen»; Mandanten-Konto deaktivieren bzw. MFA zurücksetzen (Passkey) |
| alle Mandantenkonten | `AUTH_SECRET` rotieren ohne `AUTH_SECRET_PREVIOUS` (33.5) |
| ein Plattform-Admin | Vorfall › «Admin-Sessions beenden»; Host: `python -m app.admin_cli reset-password` bzw. `reset-passkeys --email …`; ab 1.9.1 `deactivate --email …` |
| alle Plattform-Admins | `ADMIN_AUTH_SECRET` rotieren (Nebenwirkungen 33.5) |
| Claude-Verbindungen | Mandant-Einstellungen › Claude-Zugriff (je Verbindung); alle: Plattform-Admin › Claude-Zugriff, Notschalter (owner) |
| CalDAV, Kalender-Abos, Freigabe- und Abgabe-Links | Mandant-Einstellungen › Zugangslinks |

### 33.7 Kommunikation an Mandanten

- Pflicht und Inhalt der Meldung an Vereine: Abschnitt 28.2, 28.5, Mustertext 28.8.1 (Frist
  gegenüber Vereinen 48 Stunden).
- Technischer Versand an die Vereins-Admins der beteiligten Mandanten: im Vorfall «Mandanten
  informieren» (nur Vorfälle des Sicherheitsbereichs), sonst per Mail von `[Absenderadresse]`, je
  Verein eine eigene Nachricht.
- Allen Vereinen (auch nicht betroffenen) bei K1 mit Ausfall: Hinweis auf der Statusseite
  `[HOCX_STATUS_PAGE_URL]` und Wartungsseite; keine Details zum Angriffsweg.
- Empfehlungen an die Vereine konkret halten: Passwörter ändern, zweite Faktoren neu einrichten
  (nur falls gespeicherte Geheimnisse unlesbar wurden), Zugangslinks prüfen, Kalender-Abos neu abonnieren.

### 33.8 Nachbereitung

- Ursache und Zeitleiste ins Verzeichnis 28.6; Vorfall im Sicherheitsbereich abschliessen und ggf.
  als «Datenschutzverletzung» kennzeichnen (28.7).
- Fund in `security-audit/REGISTER.md` eintragen (ID, Status, Massnahme) und Test für den Weg des
  Angreifers ergänzen.
- Notfallmappe aktualisieren (neue Secrets; alte nur behalten, wo sie für Restores älterer Punkte
  nötig sind, als «kompromittiert» markiert) – `docs-site/docs/technik/backup/betrieb.md`,
  Abschnitt «Wiederherstellungsziele und Notfallmappe».
- Gesicherte Beweise und `hocx_pre_restore_<zeit>` nach Abschluss der Auswertung und Ablauf der
  Aufbewahrungsfrist (28.6) gezielt löschen.
- Nachbesprechung innert `[Frist]`: was hat gefehlt (Alarm, Befehl, Recht, Kontakt)? Anpassungen in
  diesem Abschnitt, Abschnitt 23/28, Tests und Monitoring.

### 33.9 Trockenübung

Einmal jährlich (zusammen mit 28.9 möglich) ein Szenario aus 33.4 auf dem **Test-Host**
durchspielen: Beweissicherung 33.3 tatsächlich ausführen, mindestens eine Rotation aus 33.5
(abwechselnd DB-Rolle, `LOCAL_S3_*`, `STORAGE_CREDENTIALS_KEY`), Sessions beenden, Meldung an
einen Testverein. Durchführung ist Betreiberaufgabe. Protokoll ablegen unter `[Ablageort]`:

| Feld | Inhalt |
|---|---|
| Datum, Dauer (Start–Ende) | |
| Teilnehmende und Rollen | |
| Szenario (33.4 A–E) und Ausgangslage | |
| Zeit bis Eindämmung / bis Erstmeldung an Verein | |
| Ausgeführte Befehle und Ergebnis | |
| Lücken (fehlender Befehl, Recht, Kontakt, Doku falsch) | |
| Massnahmen, verantwortlich, bis wann | |

Letzte Übung: `[Datum]`.

### 33.10 Offene Punkte (Stand 1.9.1)

- Kein Skript für `POSTGRES_PASSWORD` (Owner) – Vorgehen in Abschnitt 31.
- Nach dem Leeren von `STORAGE_CREDENTIALS_KEY_PREVIOUS` bzw. `EXPORT_ENCRYPTION_KEY_PREVIOUS` sind
  Speicherprofile aus **älteren Backups** bzw. ältere Exporte nur noch mit dem alten Schlüssel lesbar: alten
  Wert in der Notfallmappe (als «alt, bis …») aufbewahren, bis diese Backups abgelaufen sind.
- `STORAGE_CREDENTIALS_KEY` und `EXPORT_ENCRYPTION_KEY` haben seit 1.20 einen Übergangsschlüssel
  (`_PREVIOUS`, F-05); `ADMIN_AUTH_SECRET` und `DATA_ENCRYPTION_KEY` seit 1.9.1 (M5/F-03). Bei einer
  Kompromittierung ohne `_PREVIOUS` rotieren (Abschnitt 33.5).
- Rotation von `LOCAL_S3_*` und `GARAGE_*` ist ungetestet – auf dem Test-Host üben.
- Kein manuell anlegbarer Vorfall für Ereignisse ausserhalb des Anmeldeschutzes und keine Aktion
  «alle Sessions eines Mandanten beenden» (D-04, Produktergänzung).

## 34. Testläufe und CI-Laufzeit

**CI (`.github/workflows/ci.yml`)** läuft auf Pull-Requests nach `main` und auf Pushes nach `main`,
`release/**` und `integrate/**`. Ein neuer Push auf denselben PR/Zweig bricht den laufenden Lauf ab
(nicht auf `main`). Die Required Checks heissen unverändert; zwei davon sind Sammeljobs:

| Check | Läuft als | Prüft zusätzlich |
|---|---|---|
| `backend-tests` | `backend-shard (1..6/6)`, je 4 xdist-Worker | Summe der Shards = ganze Suite, jeder Test hat ein JUnit-Ergebnis; Coverage (zusammengeführt), Audit-Coverage, Dokument-Katalog |
| `e2e-tests` | `e2e-build` (einmal `next build`) → `e2e-shard (1..4/4)`, je eigener Stack | Summe der Specs aller Shards = ganze Suite |

Ein Sammeljob ist rot, sobald ein Shard rot ist; den Fehler im jeweiligen Shard-Job ansehen
(Artefakte `backend-shard-<k>` mit JUnit, `playwright-report-<k>`).

**Verteilung.** Backend: Testdateien nach gemessener Laufzeit (`backend/tests/.test_durations.json`,
`backend/tests/_sharding.py`), neue Dateien werden über die Testanzahl geschätzt. Nach grösseren
Verschiebungen neu messen: JUnit-Dateien aller Shards herunterladen und
`python3 backend/scripts/update_test_durations.py <junit.xml> <junit.serial.xml> …` ausführen, Datei
committen. E2E: Spec-Dateien nach `frontend/e2e/shard.ts`; die Specs, die den ganzen Demo-Mandanten
umstellen (Feature-Gating, Kontingent, Pakete, Claude-Zugriff), laufen immer im letzten Shard nach
dessen übrigen Specs.

**Parallele Backend-Tests.** `backend/scripts/pytest-parallel.sh` (Standardbefehl von `backend-test`
in `docker-compose.tests.yml`, auch `./scripts/test.sh backend`): pytest-xdist, je Worker ein Klon der
migrierten Test-Datenbank (`CREATE DATABASE … TEMPLATE`), eigene Redis-Datenbank, eigenes S3-Präfix,
eigene Arbeitsordner (`backend/tests/_xdist_isolation.py`); danach die Tests mit Marker `serial`
allein auf der Vorlage. Ein Test, der Rollen oder Datenbanken anlegt oder die Test-Datenbank
austauscht, bekommt `pytest.mark.serial`. Worker-Zahl: `HOCX_TEST_WORKERS` (Standard `auto`).
Messung 2026-12-01 (8 Kerne, 6088 Tests): seriell 57 min, parallel 14,5 min (8:40 parallel +
5:30 für `test_zz_backup_full_restore.py` allein). Reihenfolge ist unter xdist nicht mehr alphabetisch:
ein Test darf sich nicht auf Nebenwirkungen einer anderen Datei verlassen (gemeinsame Startzustände
gehören in eine Session-Fixture in `backend/tests/conftest.py`), Parametrize-Werte aus Zufallsdaten
brauchen feste `ids=`.

**E2E** läuft gegen den Produktions-Build des Frontends (`frontend/scripts/e2e-start.sh`), nicht mehr
gegen `next dev`. `scripts/e2e.sh` kennt `E2E_SHARD=k/n`, `HOCX_STACK_SLOT=k` (eigenes Projekt
`hocx-e2e-s<k>`, Ports +10·k) und `E2E_FRONTEND_PREBUILT=1`.

**E2E stabil halten (1.14).**
- **Eigener Mandant je Spec-Datei.** Specs, die mandantenweite Einstellungen, Plan/Features, Rollen,
  Einrichtung oder Sitzungen ändern, nutzen den Fixture `frontend/e2e/isolated-tenant.ts`
  (`const test = isolatedTest("isolated-<spec>", { writer, reader, features })` statt `test` aus
  `@playwright/test`; Worker-Fixture `tenant`, Option `role` für das Konto von `page`) statt der geteilten Konten und des
  Demo-Mandanten «hocX Workspace». Der Fixture nutzt nur Produkt-APIs: Mandanten-Import (Plattform-Admin,
  Passkey-Bestätigung) mit einem Minimal-Archiv liefert Organisation und Admin-Konto mit Zufallspasswort
  (der E2E-Stack hat keinen Mailempfang, das Adminportal legt Konten ohne Passwort an); Plan und
  Features werden wie beim Demo-Mandanten gebucht, Writer/Leser legt der Admin über `POST /api/users` an,
  Admin-TOTP wie in `auth.setup.ts` (`e2e/login.ts`). Jede Spec-Datei braucht einen eigenen Software-
  Passkey (`platformAdminSpecPasskeys` in `e2e/auth.ts`, Name `isolated-<spec>`). Aufräumen: Organisation
  zur Löschung vormerken.
- **Phasen.** `frontend/e2e/run-phases.sh` führt zuerst alles ausser dem Nachlauf aus (`E2E_PHASE=main`),
  dann je Nachlauf-Projekt (`tenant-sessions`, `tenant-wide`, `tenant-quota`, `tenant-packages`,
  `tenant-claude`, `tenant-nonprofit`, `security-spraying`) einen eigenen Aufruf. Ein rotes Spec in
  `chromium` lässt sie so nicht mehr als «did not run» ausfallen. Serielle Projekte (ein Worker):
  `tenant-integrations` (Datei-Import und externe Quellen), `tenant-setup` (Einrichtung). Ohne
  `E2E_PHASE` gelten die `dependencies` der Konfiguration wie früher.
- **Fehlersuche.** Bei jedem CI-Lauf liegen die Logs der Anwendungsdienste als Artefakt
  `e2e-server-logs-<shard>` vor (Backend, Job-Worker, Frontend, Abgabebox; Zugangsdaten geschwärzt).
  Erwartungs-Timeout in der CI: 15 s; in Specs auf die Netzantwort warten (`waitForResponse`), nicht auf Zeit.

## 35. Mitglieder aus hitobito (1.11)

Vereine verbinden MiData (`db.scout.ch`), jubla.db (`db.jubla.ch`) oder cevi.db (`db.cevi.ch`) mit
einem Service-Token (Details: `docs-site/docs/technik/externe-quellen.md#hitobito`).

- **Voraussetzung:** `CONNECTIONS_SECRET_KEY` gesetzt (der Token wird damit verschlüsselt). Fehlt er,
  bietet die Oberfläche das Verbinden nicht an.
- **Abschalten:** `HITOBITO_ENABLED=false` (Einrichtung und Job `hitobito_sync` stoppen, Personen und
  Verknüpfungen bleiben).
- **Weitere Instanzen** (z. B. Testumgebung `jubla.puzzle.ch` auf dem Test-Host):
  `HITOBITO_EXTRA_HOSTS=jubla.puzzle.ch` (kommagetrennt, nur Hostnamen, https:443). Nie produktiv
  setzen. Fällt ein Host aus der Liste, stoppt der Abgleich der betroffenen Verbindungen
  (`instance_changed`).
- **Job:** `hitobito_sync` (job-worker, alle 15 min fällige Verbindungen, Lock 202600520) unter
  `/admin/jobs`. Ein abgelehnter Token pausiert die Verbindung (Mail an die einrichtende Person).
- **Schlüsselrotation:** wie eCamp (Abschnitt 31): `CONNECTIONS_SECRET_KEY_PREVIOUS`, der Job
  `connection_sync` verschlüsselt auch hitobito-Tokens neu.

## 35a. Feiertage und Schulferien (OpenHolidays, 1.15)

- **Zeitraum:** je Verbindung optional `config.months_ahead` (3/6/12/18/24 Monate ab heute); fehlt die Angabe
  (Standard, auch Bestand), gilt wie bisher 1.1. des laufenden bis 31.12. des übernächsten Jahres, keine Migration.
- **Zentraler Zwischenspeicher:** Redis-Schlüssel `openholidays:v1:<host>:<public|school>:<land>:<jahr>`
  (+ `:lock`), nur öffentliche Rohdaten, mandantenunabhängig, von Backend und Job-Worker geteilt. 24 h frisch,
  bei API-Ausfall bis 7 Tage Rückfall (Redis-TTL 7 Tage), höchstens 2 MB je Eintrag. Neu laden erzwingen:
  `redis-cli --scan --pattern 'openholidays:v1:*' | xargs redis-cli del`. Ohne Redis ruft hocX die API
  direkt ab (Plattform-Ratelimit 2/s bleibt).

## 36. Foto-Ansichten der Galerie (1.12)

Der Foto-Viewer zeigt sofort das Vorschaubild (480 px) und lädt dann statt des Originals eine
**Ansicht** (`GET /api/stored-files/{id}/display?w=1280|2048`): WebP, Qualität 80, Orientierung
angewendet, nie grösser als das Original, **ohne Metadaten** (kein EXIF/GPS/XMP, Farbprofil nach
sRGB umgerechnet). Weil die Ansicht keinen Standort enthält, ist sie für alle gleich und lange im
Browser cachebar - auch für Personen ohne Standortrecht. Das Original lädt der Viewer erst beim
Hineinzoomen über die Ansichtsgrösse oder per «Original laden»; Download bleibt unverändert.

**Update**: neuer Ordner `storage-local/photo-display` (legt `deploy.sh` mit den Rechten der anderen
`storage-local`-Ordner an), gemountet in `backend` und `job-worker`. Keine Migration.

**Variable**: `PHOTO_DISPLAY_CACHE_MAX_MB` (Standard 2048, mindestens 64). Pfad fest
`PHOTO_DISPLAY_CACHE_ROOT=/app/storage-local/photo-display` (Compose). Grösse grob: rund 0.2-0.6 MB
je Foto und Breite; 2 GB reichen für einige tausend zuletzt angesehene Fotos.

**Speicher und Last**: Cache mit fester Obergrenze, LRU nach letzter Nutzung (mtime, beim Abruf
höchstens alle 10 min aufgefrischt). Aufgeräumt wird nach dem Schreiben (höchstens jede Minute)
und vom Job `photo_display_cache_cleanup` (Backend, alle 30 min, Lock 202600610, auch von Hand
unter `/admin/jobs`), der zusätzlich Ansichten gelöschter oder ersetzter Dateien entfernt (auch
nach einem Restore). Endgültiges Löschen (Papierkorb, Mandant) entfernt die Einträge sofort. Je
Backend-Prozess höchstens 2 Erzeugungen gleichzeitig (JPEG verkleinert dekodiert per `draft()`),
weitere warten kurz bzw. bekommen 503 - der Viewer versucht die Ansicht nach 0.4 s und 1.2 s erneut
und fällt erst dann aufs Original zurück. Die DB-Verbindung ist während Download und Dekodierung
frei. Formate ausser JPEG werden voll dekodiert und darum für die Ansicht auf 50 MP begrenzt
(JPEG bis 80 MP, verkleinert dekodiert); grössere Bilder und nicht dekodierbare Dateien bekommen
404 (Viewer zeigt das Original), sie werden eine Stunde negativ gecacht (Marker `.<eintrag>.bad`)
und nicht bei jedem Abruf neu geladen.

**Überwachung**: `/admin/system` → Prüfung `photo_display_cache` (belegte MB von Obergrenze, Anzahl
Dateien; Warnung über 120 % der Obergrenze = Aufräumjob läuft nicht oder Ordner nicht beschreibbar).
Ist der Ordner nicht beschreibbar, liefert das Backend die Ansicht trotzdem (ohne Ablage) und
schreibt eine Warnung ins Log. Löschen des Ordnerinhalts ist jederzeit gefahrlos (regenerierbar,
nicht im Backup, kein Kontingent).

## 37. RLS fail-closed: Schalter und Messung ohne Mandantenkontext (M15, ab 1.14)

Seit 1.14 (Migration `0900_rls_fail_closed`, Security-Audit A-03/M15) gilt **kein Kontext = keine
Zeilen**: eine Datenbank-Session ohne gebundenen Mandanten und ohne Systemkontext sieht unter den
Laufzeitrollen keine Mandantenzeilen, und Schreiben scheitert an der Policy (SQLSTATE `42501`). Den
Systemkontext (`app.rls_system`) dürfen sich nur die Rollen `hocx_app` und `hocx_connector` geben;
Foto-Worker (`hocx_photo_worker`) hat eigene Policies nur auf seinen Tabellen, die Abgabebox
(`hocx_abgabebox`) ihren Link-Kontext. Verborgene Zeilen werden nie geändert oder gelöscht.

### Vor dem Update auf 1.14

`/admin/system` → «Abfragen ohne Mandantenkontext (Messung)» bzw. die Auswertung unten: Quellen der
letzten Tage, die nicht nur aus Tests/Einzelfällen stammen, sind Pfade, die nach dem Update nichts mehr
sehen. Mit dem Entwickler klären, bevor ausgerollt wird.

### Schalter `rls_enforcement` (Notfall-Rückfall)

- `enforce` (Standard nach der Migration): fail-closed wie oben.
- `open`: Verhalten bis 1.13 - ohne Kontext ist wieder alles sichtbar. Nur als Rückfall, wenn nach dem
  Update eine Funktion ausfällt, weil ein Pfad seinen Kontext nicht setzt (Fehlerprotokoll: `42501`
  «row-level security policy», leere Listen ohne Grund). Danach Ursache beheben und zurück auf `enforce`.
- Nur die **Eigentümerrolle** darf umschalten (die Laufzeitrollen lesen nur). Deshalb über den
  Einmal-Dienst `migrate` des Release-Stacks (Owner-URL), mit Begründung. Ein Trigger auf
  `rls_enforcement` schreibt **jede** Änderung ins Audit-Log (`platform.rls_mode_changed`, mit
  vorher/nachher, Grund und Datenbankrolle) - auch wenn jemand direkt per SQL umschaltet. Kein
  Env-Schalter, kein Neustart nötig - der Wert gilt ab der nächsten Abfrage für alle Dienste.
- Solange `open` gilt, meldet `/admin/system` die Prüfung «Abfragen ohne Mandantenkontext» als
  **Warnung** (inkl. ntfy-Alarm), bis wieder `enforce` gesetzt ist.

```bash
DC="docker compose -p hocx --env-file .env -f docker-compose.release.yml -f docker-compose.clamav.yml -f docker-compose.traefik.yml"
$DC run --rm --no-deps migrate python -m app.admin_cli rls-mode                                   # Stand anzeigen
$DC run --rm --no-deps migrate python -m app.admin_cli rls-mode --set open --reason "Rückfall: <Grund>"
$DC run --rm --no-deps migrate python -m app.admin_cli rls-mode --set enforce --reason "behoben: <Grund>"
```

(Dieselben Compose-Dateien wie `scripts/deploy.sh`, Abschnitt 3 «Von Hand»; nie nacktes `docker compose`
ohne Release-Datei.) Im Backend-Container lehnt der Befehl ab (Rolle `hocx_app`). Der Stand erscheint
auch auf `/admin/system` in derselben Prüfung.

**Achtung Downgrade:** Ein Rückbau der Migration `0900_rls_fail_closed` (z. B. `alembic downgrade`
beim Zurückgehen auf ein Release vor 1.14) stellt **fail-open** wieder her - ohne Schalter, ohne
Warnung, ohne Audit-Trigger, und die Mandantenzeilen sind dann wieder für alle Laufzeitrollen
lesbar. Für einen Rückfall deshalb immer den Schalter verwenden, nicht den Downgrade.

Weitere Regeln seit 1.14: `app.tenant_id` gilt nur für `hocx_app`, `hocx_connector` und
`hocx_photo_worker` (bindet je Auftrag den Mandanten des Auftrags); die Mandantenzeile (`tenant`) ist
nur im eigenen Mandanten, im Systemkontext und für Organisationen mit Beziehung (Album-Freigabe,
Vertrauen) lesbar - Einladungs-Vorschau und Logo laufen über `hocx_tenant_card`; `audit_log` nimmt
ohne passenden Kontext nur Einträge ohne Mandanten an.

### Messung ohne Kontext (Monitor)

Der Monitor (`backend/app/core/rls_unscoped_monitor.py`) zählt weiter jede Abfrage einer Session ohne
Mandanten- und Systemkontext auf eine Tabelle mit RLS. Unter `enforce` sind das **abgelehnte bzw. leere
Abfragen** - eine Frühwarnung für einen Pfad, der seinen Kontext vergisst; unter `open` wie bis 1.13.
Er selbst sperrt nichts.

- **Was gezählt wird:** Quelle = Route-Vorlage (`GET /api/protocols/{protocol_id}`, nie der konkrete Pfad),
  Job (`job:<name>`) bzw. Prozess (`process:<art>`), dazu die erste Code-Stelle in `app/` (Modul:Funktion)
  und die betroffenen Tabellennamen. Keine Parameter, keine Werte, keine IDs.
- **Wo:** je Tag und Quelle in `rls_unscoped_query` (Migration `0701`, 30 Tage, der Monitor räumt selbst
  auf; jeder Prozess schreibt höchstens jede Minute über eine eigene, ungepoolte Verbindung). Für jede
  Quelle entsteht am ersten Tag ihres Auftretens genau eine Stichprobe im Fehlerprotokoll
  (`/admin/errors`, Typ `RlsUnscopedQuery`).
- **Anzeige:** `/admin/system` → Prüfung «Abfragen ohne Mandantenkontext (Messung)», Gruppe Sicherheit:
  Schalterstand, Treffer und Quellen der letzten 24 h, die drei häufigsten Quellen. Status immer «ok»
  (kein Alarm).
- **Auswerten:** `SELECT source, caller, tables, sum(count) FROM rls_unscoped_query GROUP BY 1,2,3 ORDER BY 4 DESC;`
  Jede Quelle bekommt ihren Kontext: Anfragen binden den Mandanten (`get_optional_current_user`),
  öffentliche Links nach der Token-Prüfung den Mandanten des Links, Systempfade
  `system_session("…")`/`bind_system_scope(db, "…")` (SECURITY-RULES 1.5).
- **Sitzungsauflösung:** `validate_session_token` bindet vor dem Lesen von Konto, Sitzung, Rollen und
  Features den Mandanten des Kontos (DEFINER-Funktion `hocx_auth_account_tenant`, nur `hocx_app`) - kein
  Pfad ohne Kontext mehr.
- **Abschalten der Messung:** `RLS_UNSCOPED_MONITOR=false` (Prüfung zeigt dann «Messung abgeschaltet»).
  In der Testsuite ist der Monitor aus (`backend/tests/conftest.py`).

## 38. Sitzungsnutzung überwachen (1.12.1)

Gegen gestohlene Sitzungs-Cookies: Wird eine bestehende Sitzung plötzlich aus einem anderen **Land** oder
**Netz** (ASN, falls eine ASN-Datei vorliegt) genutzt als bei der Anmeldung bzw. der letzten Bestätigung,
verlangt hocX eine erneute Bestätigung (Step-up: Passkey/TOTP, bei Konten ohne Faktor das Passwort) und
schreibt das Sicherheitsereignis `session.location_changed` (`backend/app/auth_security/session_location.py`).
Bis zur Bestätigung antworten alle angemeldeten Anfragen mit 403 `step_up_required` (`reason:
location_changed`); erreichbar bleiben nur Sitzung lesen, Bestätigung und Abmelden. Der Browser öffnet den
Bestätigungsdialog von selbst; danach gelten Land und Netz der Bestätigung als neue Grundlage.

- **Kein Fehlalarm** bei IP-Wechsel im selben Land/Netz (Mobilfunk, Zwangstrennung). Verglichen wird nur,
  was auf beiden Seiten bekannt ist; private Adressen, fehlende GeoIP-/ASN-Daten und Sitzungen ohne
  Grundlage (vor 1.12.1) lösen nie etwas aus - die Grundlage wird dann bei der nächsten Anfrage gelernt.
- **Alarmregel** `session_location` (Warnung, 1 h, je Konto; Vorfall wie die übrigen Kontoregeln) unter
  Konsole › Sicherheit › Warnungen/Alarmregeln; das Ereignis erscheint auch in den Sicherheitsereignissen
  der Organisation.
- **Einstellungen** (`.env`, Allowlist `scripts/lib/env.sh`; Anzeige unter Konsole › Sicherheit › Richtlinien):
  `AUTH_SESSION_LOCATION_CHECK=step_up|monitor|off` (Standard `step_up`; `monitor` nur Ereignis),
  `AUTH_SESSION_LOCATION_COMPARE=asn|country` (Standard `asn`; `country`, falls Personen oft zwischen WLAN
  und Mobilfunk verschiedener Anbieter wechseln).
- **ASN-Datei (optional):** hocX lädt sie nicht selbst. MMDB mit Feld `autonomous_system_number`
  (DB-IP «IP to ASN Lite», CC BY 4.0, oder GeoLite2-ASN) ins Volume `geoip_data` legen, Pfad
  `GEOIP_ASN_DB_PATH` (Standard `/var/lib/hocx/geoip/dbip-asn-lite.mmdb`); das Backend liest sie nach
  spätestens 5 Minuten. Ohne Datei wird nur das Land verglichen.
- Gespeichert werden nur Ländercode und ASN-Nummer an der Sitzung (`auth_session.country/asn`, Migration
  `0702`), nie die Adresse. Plattform-Admin-Sitzungen sind nicht erfasst (eigener Passkey-Step-up je Aktion).
- **Serverseitig gerenderte Seiten (ab 1.13):** Der Next.js-Server reicht die Client-Adresse (X-Forwarded-For
  von Traefik) bei seinen Backend-Aufrufen im Header `X-Hocx-Client-IP` weiter, HMAC-SHA256-signiert mit
  `CLIENT_IP_SIGNING_SECRET` (`X-Hocx-Client-IP-Sig`, gebunden an Methode, Pfad und Zeit, höchstens 60 s
  gültig). Das Backend übernimmt sie nur von den Diensten in `CLIENT_IP_SIGNER_HOSTS` (Standard `frontend`;
  nicht admin-frontend) und nur mit gültiger Signatur, sonst gilt wie bisher die Adresse des Frontends.
  Damit verlangen auch Seitenaufrufe nach einem Orts- oder Netzwechsel die Bestätigung, bevor serverseitig
  Daten geliefert werden. Fehlersuche: Backend-Log «Signierte Client-Adresse aus dem Frontend nicht
  übernommen (signature|expired|format|chain)» heisst Secret ungleich oder Uhren abweichend; die Werte
  selbst werden nie geloggt. Ohne Secret ist die Funktion aus.
- **Grenzen (bekannt):** Mit `compare=asn` wechseln VPN, iCloud Private Relay
  und WLAN/Mobilfunk verschiedener Anbieter das Netz häufig - dann `country` wählen. Konten ohne Faktor
  bestätigen mit dem Passwort; wurde beides zusammen gestohlen (Infostealer), hilft nur ein zweiter Faktor.
  Eine Sitzung mit offener Bestätigung stellt keine Anmeldung für Organisations-Domains aus (Domain-Bridge).
- Der Live-Editor (WebSocket) prüft dasselbe beim Verbindungsaufbau und bei jeder Revalidierung und trennt
  bei ausstehender Bestätigung.

## 39. Admin-Alarm bei sensiblen Plattform-Aktionen (1.12.1)

**Was:** Jede zerstörerische oder abflussrelevante Aktion im Adminportal meldet sich sofort
(`backend/app/auth_security/admin_action_alert.py`, feste Liste `ACTIONS`): Organisation löschen, Daten
einer Organisation aufräumen, Organisation exportieren (mit Passwort-Hashes im Text gekennzeichnet) oder
klonen, Wiederherstellung (voll und einzelne Organisation), Plattform-Admin anlegen, Rolle/Aktivierung/
Passwort ändern, Passkeys zurücksetzen bzw. Ersteinrichtung freigeben (auch über `app.admin_cli`),
Passwort-Reset und MFA-Reset von Konten, Änderung von Login-Adresse, Login oder Rolle eines Kontos,
eigene Passkeys hinzufügen/entfernen, Sitzungen eines Admins beenden, Export von Sicherheitsereignissen
bzw. Audit-Log, Freigabe eines Organisations-Imports, Abruf des Notfallmappen-Skripts sowie
Sicherheitseinstellungen (ntfy, Plattform-Mail, Status-Token, Sicherungseinstellungen, Schutz eines
Sicherungspunkts reduzieren, Claude-Zugriff). Seit 1.13 zusätzlich `tenant_deletion_scheduled` (Organisation
zur Löschung vorgemerkt) und `tenant_deletion_cancelled` (Vormerkung abgebrochen); `tenant_deleted` kommt
vom Job `tenant_deletion_purge` (Akteur «Hintergrundjob (Löschfrist abgelaufen)») oder von der
Server-Konsole.

### 39.1 Organisation löschen (ab 1.13)

- **Ablauf:** Adminportal › Organisation › Löschen (Passkey-Bestätigung «tenant-delete», nur Owner) merkt
  die Organisation vor: sie ist sofort gesperrt (Anmeldung, Sitzungen, Freigabelinks, Kalender-Abos,
  CalDAV, Claude, Abgabebox), die Daten bleiben unverändert. Nach `TENANT_DELETION_GRACE_DAYS`
  (Standard 7) löscht der Job `tenant_deletion_purge` (job-worker, stündlich, Lock 202600810) endgültig.
- **Abbrechen:** auf der Mandantenseite «Löschung abbrechen» (Passkey); danach ist alles wie vorher,
  bestehende Sitzungen gelten wieder. Exporte bleiben während der Vormerkung möglich.
- **Notfall-Sofortlöschung** nur auf dem Host:
  `$DC exec backend python -m app.admin_cli delete-tenant --tenant <public_id> --confirm-name "<Name>" --immediately`;
  ohne `--immediately` wird nur vorgemerkt. Beides löst den Admin-Alarm an alle aktiven Owner aus.
- Ein Fehlschlag des Jobs steht im Fehlerprotokoll; die Vormerkung bleibt, der nächste Lauf versucht es erneut.
- «Daten aufräumen» ist für eine vorgemerkte Organisation gesperrt (409 `tenant_deletion_scheduled`).

**An wen, welche Kanäle:** Mail an alle **anderen** aktiven Plattform-Admins mit Rolle owner (der
Akteur bekommt nichts; bei `admin_cli` alle aktiven Owner, Akteur «Server-Konsole»), zusätzlich ntfy
mit Priorität kritisch (4) auf dem Überwachungskanal. Inhalt: Aktion, Akteur (Anzeigename), Zeit,
Organisation (Name + public_id), bei Admin-Konten deren Anzeigename, Link ins Adminportal
(`admin_url` unter Einstellungen › Benachrichtigungen). Keine E-Mail-Adressen betroffener Konten,
keine Secrets. Die Kanäle sind unabhängig: fällt Mail aus, geht ntfy trotzdem und umgekehrt; wer
ntfy oder die Mail-Einstellungen ändert, löst den Alarm noch über den Kanal von vorher aus.
Versandfehler und «kein Kanal eingerichtet» stehen im Fehlerprotokoll (`/admin/error-logs`), die
Aktion selbst scheitert nie daran.

**Nicht abschaltbar.** Es gibt keine Einstellung. Voraussetzung ist, dass Plattform-Mail und ntfy
eingerichtet sind und jeder Owner eine erreichbare Adresse hat.

**Bekannte Grenzen:** Keine Drosselung - viele Aktionen in kurzer Zeit erzeugen ebenso viele Alarme.
Der Versand läuft im Backend in einem Hintergrund-Thread; startet der Worker genau dann neu, kann
eine Meldung verloren gehen (das Audit-Log enthält die Aktion trotzdem).

**Unerwarteter Alarm:**
1. Sofort mit der genannten Person klären (Telefon/Chat, nicht per Antwort auf die Mail).
2. War es niemand bekanntes: Adminportal › Sicherheit › Audit-Log prüfen, Sitzungen des Admins beenden
   (Sicherheit › Vorfälle bzw. Konto deaktivieren unter Admins). Ist das Adminportal selbst nicht
   vertrauenswürdig: `python -m app.admin_cli deactivate --email …` auf dem Host (Abschnitt 22).
3. Bei Export/Klon: Daten gelten als abgeflossen → Datenschutzverletzung prüfen (Adminportal ›
   Datenschutzverletzungen); bei Export mit Passwort-Hashes Passwörter der Organisation zurücksetzen
   lassen. Bei Löschung/Restore: Sicherungspunkte schützen, bevor die Aufbewahrung greift.
4. Vorfall dokumentieren (Sicherheit › Vorfälle, Notiz).

## 40. Mail-Domain absichern (hocx.ch: SPF, DKIM, DMARC, MTA-STS, TLS-RPT, CAA)

Gegen gefälschte Mails im Namen von hocX («Passwort zurücksetzen», «Einladung») - Bedrohungsmodell-Review
2026-12-04, Punkt 6. Alles öffentliche DNS-Werte; Secrets gibt es hier keine. Platzhalter in `<…>`.
Mailversand über SMTP2GO (DKIM-Selektor `s1233705`, CNAME auf `dkim.smtp2go.net`; Absender-Domain `em1233705` → `return.smtp2go.net`), MX bei Infomaniak, DNS bei Cloudflare (Stand 2026-12-10: DKIM korrekt, DMARC `p=none` mit `aspf=r`, TLS-RPT, CAA gesetzt; Berichte an `dmarc@`/`tls-berichte@hocx.ch`, Weiterleitung auf `kontakt@`). Prüfung: einmal nach jeder Änderung und
jährlich (Kalender), sowie nach jedem Wechsel des Mail-Anbieters.

**Ist-Stand prüfen**

```bash
dig +short TXT hocx.ch                 # SPF und (falsch platziert) DKIM
dig +short TXT _dmarc.hocx.ch
dig +short TXT _mta-sts.hocx.ch
dig +short TXT _smtp._tls.hocx.ch
dig +short CAA hocx.ch
dig +short MX hocx.ch
```

**1. SPF** (vorhanden, unverändert): `hocx.ch TXT "v=spf1 include:spf.infomaniak.ch -all"`.

**2. DKIM korrekt publizieren**
- Selektor ablesen: eine echte hocX-Mail (z. B. Passwort-vergessen an ein eigenes Postfach) öffnen,
  «Original/Quelltext anzeigen», Header `DKIM-Signature: … d=hocx.ch; s=<selector>; …` suchen. `s=` ist der
  Selektor, `d=` muss `hocx.ch` sein (sonst signiert der Anbieter mit seiner eigenen Domain - dann im
  Infomaniak-Manager DKIM für hocx.ch aktivieren).
- Eintrag: `<selector>._domainkey.hocx.ch TXT "v=DKIM1; k=rsa; p=<öffentlicher Schlüssel aus dem Infomaniak-Manager>"`.
- Den `v=DKIM1; …`-TXT-Eintrag **am Apex `hocx.ch` entfernen** (dort liest ihn kein Empfänger).
- Prüfen: `dig +short TXT <selector>._domainkey.hocx.ch`; Test-Mail an einen Prüfdienst (z. B.
  mail-tester.com) oder an Gmail → «Original anzeigen»: `DKIM: PASS` mit Domain `hocx.ch`.

**3. DMARC (stufenweise)**
- Start: `_dmarc.hocx.ch TXT "v=DMARC1; p=none; rua=mailto:<dmarc-berichte@hocx.ch>; adkim=s; aspf=s; fo=1"`.
- Zwei Wochen Berichte (Aggregate an `rua`) auswerten: Gibt es legitime Absender ausser Infomaniak (z. B.
  Newsletter-Dienst, Ticket-System)? Diese in SPF/DKIM aufnehmen.
- Danach `p=quarantine` (zwei Wochen beobachten), dann `p=reject`. `pct` nicht nötig.
- Prüfen: `dig +short TXT _dmarc.hocx.ch`; Gmail «Original anzeigen» zeigt `DMARC: PASS`.

**4. MTA-STS (eingehende Mail nur über TLS)**
- Policy-Datei: `infra/mail/mta-sts.txt` im Repo (Start `mode: testing`; `mx:` = `mta-gw.infomaniak.ch` laut `dig +short MX hocx.ch` am 2026-12-04, muss dazu
  passen - bei Änderung des MX anpassen).
- Auslieferung unter `https://mta-sts.hocx.ch/.well-known/mta-sts.txt` mit gültigem Zertifikat. hocX-Infra
  liefert die Datei in 1.12.1 **nicht** aus. Möglichkeiten: Hosting/Webspace beim Mail- bzw. DNS-Anbieter oder
  ein beliebiger statischer Host (nur diese eine Datei, `Content-Type: text/plain`). DNS:
  `mta-sts.hocx.ch CNAME/A <statischer Host>`.
- DNS: `_mta-sts.hocx.ch TXT "v=STSv1; id=<JJJJMMTTnn>"` - die `id` bei jeder Änderung der Policy erhöhen.
- Nach zwei Wochen ohne Fehlerberichte (TLS-RPT, unten) `mode: enforce` und `max_age: 604800`, `id` erhöhen.
- Prüfen: `curl -s https://mta-sts.hocx.ch/.well-known/mta-sts.txt`; Prüfdienste (z. B. «MTA-STS validator»).

**5. TLS-RPT (Berichte über TLS-Probleme beim Empfang)**
- `_smtp._tls.hocx.ch TXT "v=TLSRPTv1; rua=mailto:<tls-berichte@hocx.ch>"`.

**6. CAA (nur Let's Encrypt darf Zertifikate für hocx.ch ausstellen)**
- `hocx.ch CAA 0 issue "letsencrypt.org"` und `hocx.ch CAA 0 iodef "mailto:<sicherheit@hocx.ch>"`.
- Gilt auch für Subdomains ohne eigenen CAA-Eintrag (app., admin., mta-sts.). Liefert ein anderer Dienst
  ein Zertifikat für eine Subdomain (z. B. MTA-STS beim Anbieter), dessen CA zusätzlich erlauben
  (`0 issue "<ca-domain>"`). Mandanten-Domains der Organisationen sind davon nicht betroffen.
- Prüfen: `dig +short CAA hocx.ch`; nach dem Setzen ein Traefik-Zertifikat erneuern lassen bzw. im Log
  `acme` auf Fehler prüfen.

**7. Prüfung «Mail-Domain» in /admin/system (1.15)**
- Job `mail_domain_check` (Backend, täglich, unter /admin/jobs auch von Hand) fragt die öffentlichen Einträge oben ab und
  legt das Ergebnis in Redis ab; /admin/system zeigt es als Check «Mail-Domain». Kein Postfach, kein Secret.
- Warnung (und ntfy über den bestehenden Alarmweg, entprellt): SPF fehlt, mehrfach oder ohne den konfigurierten
  `include`; DKIM-Selektor löst nicht zu einem Schlüssel auf; DMARC fehlt oder ist ungültig; CAA fehlt.
  Hinweis ohne Alarm: DMARC `p=none` («Beobachtungsmodus»), MTA-STS und TLS-RPT vorhanden/fehlend.
  Grau ohne Alarm: nicht eingerichtet, noch nicht geprüft, Ergebnis älter als 3 Tage, DNS nicht beantwortbar.
- Einstellungen (`.env`, nur Backend, `deploy.sh` übernimmt sie): `MAIL_DOMAIN_CHECK_DOMAIN` (leer = Domain der
  Absenderadresse aus /admin/notifications), `MAIL_DKIM_SELECTOR` (für hocx.ch heute `s1233705`; leer = DKIM wird nicht
  geprüft), optional `MAIL_SPF_INCLUDE` (nur setzen, wenn der Versanddienst wirklich im SPF der Domain stehen muss -
  bei SMTP2GO prüft SPF die Return-Path-Domain `em1233705`, nicht `hocx.ch`).

**8. Zustellbarkeit der hocX-Mails (1.15)**
- Absendername «<Organisation> via <Absendername aus /admin/notifications>» für Mails einer Organisation (Name ohne
  Klammern, @ und Steuerzeichen, gekürzt, RFC-2047-kodiert); Plattform-Mails behalten den Absendernamen.
- `Reply-To`: `EMAIL_REPLY_TO`, sonst `WEBSITE_CONTACT_EMAIL` (Backend und job-worker); nur eine syntaktisch gültige
  Adresse, sonst ohne Reply-To (Antworten gehen dann an die noreply-Absenderadresse).
- Logo im Mailkopf per Link `https://<App-Domain>/api/public/mail-logo/<kennung>.png` statt eingebettetem Bild (kein
  Anhang «noname» mehr): nur mit HTTPS-Basis-URL, sonst Initialen. Die Kennung ist je Organisation und Logo fest
  (kein Tracking), ein neues Logo ergibt eine neue URL (abrufbar spätestens nach einer Minute; bis dahin Initialen).
  Die Kennung hängt an `AUTH_SECRET`: nach einer Rotation zeigen ältere Mails nur noch die Initialen (rein kosmetisch).
  Fusszeile: Herkunft, Grund der Mail, Link zu den Einstellungen.

**Rückweg:** DMARC jederzeit auf `p=none` zurück; MTA-STS auf `mode: none` setzen und `id` erhöhen (nicht
einfach den TXT-Eintrag löschen - Absender cachen die Policy bis `max_age`).

## 41. Hetzner-Konto-Härtung (Betrieb)

Anlass: Bedrohungsmodell-Review 2026-12-04 - wer das Hetzner-Konto übernimmt, kann Server **und** Backups
löschen (Storage Box, Object Storage). Diese Schritte erledigt der Betreiber im Hetzner-Konto; hocX selbst
ändert daran nichts. Wo nicht sicher ist, ob Hetzner eine Funktion anbietet, steht «prüfen» - vor dem
Abhaken in der Hetzner-Konsole bzw. Dokumentation nachsehen und das Ergebnis hier nachtragen.
Mehrere Backup-Ziele (Borg über SSH) gibt es seit 1.14 - Einrichtung, Umzug und NAS-Abholung in
Abschnitt 46. Zieltyp S3 mit Object Lock und der Umzug alter Sicherungspunkte in der App folgen frühestens
mit 1.15 (Plan `audit-reports/plans/2026-12-04-backup-mehrere-ziele-plan.md`).

**Konto-Zugang**
- [ ] Eigene E-Mail-Adresse nur für Hetzner (nirgends sonst verwendet), bei einem Mail-Anbieter mit Passkey
  bzw. Hardware-Sicherheitsschlüssel für den Postfach-Login. Das Postfach ist der Rücksetzweg des Kontos.
- [ ] Stärksten verfügbaren zweiten Faktor einrichten. **Prüfen:** ob Hetzner Accounts Hardware-Keys/Passkeys
  (WebAuthn/FIDO2) anbietet - falls ja, mindestens zwei Schlüssel registrieren. Sonst TOTP, und zwar **nicht**
  im selben Passwortmanager wie das Passwort (eigene Authenticator-App bzw. eigenes Gerät).
- [ ] Recovery-Codes ausdrucken bzw. offline ablegen (Notfallmappe, getrennt vom Passwort).
- [ ] Login-Benachrichtigungen per Mail einschalten (**prüfen**, wo Hetzner das anbietet) und unerwartete
  Anmeldungen wie einen Vorfall behandeln (RUNBOOK 33).

**Trennung**
- [ ] Zweites Hetzner-Konto nur für Backups (Storage Box / Object Storage für die Sicherungen). Zugangsdaten
  offline (Notfallmappe), im Alltag nie benutzt, eigene E-Mail und eigener zweiter Faktor. Der Produktivserver
  bekommt dort nur die Schreib-/Anhängerechte, die Borg bzw. S3 brauchen (append-only, RUNBOOK 15).
- [ ] Cloud-Projekte für Produktion und Test trennen (eigene Projekte, eigene Zugänge/Mitglieder).
- [ ] Keine konto- oder projektweiten API-Tokens auf dem Server (hocX braucht keine Hetzner-API).
- [ ] S3-Schlüssel je Bucket mit minimalen Rechten statt eines Schlüssels für alles (**prüfen**, wie fein
  Hetzner Object Storage Schlüssel auf Buckets beschränken kann).

**Unveränderliche Kopien**
- [ ] Object Lock **prüfen**: ob Hetzner Object Storage Object Lock im Compliance-Modus (Löschen auch für den
  Konto-Inhaber bis Fristablauf gesperrt) unterstützt und wie es aktiviert wird (meist nur beim Anlegen des
  Buckets). Erst nach dem Test (Löschen eines gesperrten Objekts muss scheitern) als Schutz zählen.
- [ ] 3-2-1: mindestens drei Kopien auf zwei Medien, eine davon ausser Haus und ausserhalb von Hetzner - z. B.
  eigenes NAS, das die Sicherungen selbst abholt (Pull), damit der Server keine Zugangsdaten zum NAS braucht.
  Restore aus dieser Kopie einmal jährlich üben (RUNBOOK 15). Seit 1.14: zweites Ziel nach Abschnitt 46.

**Prüfung:** jährlich und nach jedem Personalwechsel bei den Betreibern - Liste durchgehen, Datum hier vermerken.

## 42. Sicherheit Teil 1 (1.13): Passkey-Pflicht, Bestätigung im Vorgang, gekapertes Postfach

Aus dem Bedrohungsmodell-Review vom 04.12.2026 (TM-01 bis TM-03).

**Passkey-Pflicht (TM-01).** Organisation › Zugriff › Sicherheit › «Passkey-Pflicht»: für alle Logins
(`tenant.require_passkey`) und/oder gewählte Rollen (`tenant_role.require_passkey`, Migration `0800`).
Für betroffene Konten mit Passkey gilt nur noch der Passkey (Login, Step-up, Bestätigung im Vorgang);
TOTP und Passwort werden abgelehnt (`passkey_required` bzw. `step_up_method_unavailable`), den letzten
Passkey kann die Person nicht selbst entfernen. Bestehende Konten ohne Passkey haben
`AUTH_PASSKEY_GRACE_DAYS` (Standard 3) Zeit (`app_user.passkey_grace_until`), danach verlangt der Login
nach dem bisherigen Faktor die Einrichtung eines Passkeys. Sitzungen eines betroffenen Kontos, die nicht
mit Passkey entstanden oder bestätigt wurden (`auth_session.amr`), enden mit `passkey_required`.
Einschalten verlangt einen eigenen Passkey des Admins, frische Anmeldung und wird auditiert
(`tenant.passkey_policy_updated`). Passkey verloren: wie bisher Faktor durch die Verwaltung zurücksetzen
(MFA-Reset), danach richtet die Person beim nächsten Login einen neuen Passkey ein.

**Bestätigung im Vorgang (TM-02).** Faktor hinzufügen/entfernen, Login-Adresse ändern (auch Übernahme aus
der Mitgliederdatenbank), Organisations-Export, neue Claude-Verbindung, Zustimmung in Claude und Passwort
ändern (mit Faktor) sowie das Abschwächen der MFA- bzw. Passkey-Pflicht der Organisation verlangen immer
eine Bestätigung genau dieser Anfrage
(`backend/app/auth_security/action_confirm.py`): 403 `action_confirmation_required` → Dialog «Identität
bestätigen» → `POST /api/auth/step-up` mit `binding` (Methode, Pfad, SHA-256 des Bodys) → Einmal-Token
(nur Hash in Redis, `AUTH_ACTION_CONFIRM_TTL_SECONDS`, Standard 120 s, an Konto und Sitzung gebunden) →
Wiederholung mit Header `X-Hocx-Confirm`. Fehlversuche erscheinen als `stepup.failure` mit
`reason=confirmation_invalid`. Skripte/Automationen, die diese Routen direkt aufrufen, müssen den Ablauf
mitmachen (E2E: `frontend/e2e/step-up.ts::confirmedRequest`).

**Gekapertes Postfach (TM-03).**
- Die Mail an die bisherige Adresse bei einer Adressänderung enthält «Das war ich nicht»
  (`/auth/email-change-veto#token=…`, 7 Tage, einmalig, nur Hash in `account_token.veto_token_hash`,
  Migration `0801`, registriert unter Zugangslinks): bricht die Änderung ab, beendet alle Sitzungen und
  bekannten Geräte, Ereignis `email_change.veto`, Audit `user.email_change_vetoed`. War die Änderung schon
  wirksam, beendet der Link nur die Sitzungen (`already_applied`) - dann die Adresse durch die Verwaltung
  zurücksetzen lassen.
- Die eigene Login-Adresse ändert ein Konto nur im Profil; über Zugriff/Mitglieder antwortet hocX mit
  `own_login_email_via_profile`. «Passwort vergessen» bricht eine offene bzw. gehaltene Adressänderung ab.
- Konten ohne zweiten Faktor: die bestätigte neue Login-Adresse wird erst `AUTH_EMAIL_CHANGE_HOLD_HOURS`
  (Standard 24) nach dem Antrag wirksam (Frist beim Antrag festgelegt, ein danach eingerichteter Faktor
  hebt sie nicht auf); der Job `email_change_apply` (Backend, alle 5 min, Lock 202600801)
  setzt sie dann (Ereignis `email_change.applied`). Ist die Adresse inzwischen vergeben, verfällt die
  Änderung (Ereignis `account_link.email_unavailable`). Mit Faktor gilt die Änderung sofort mit dem Link.
- Nach «Passwort vergessen» ohne zweiten Faktor sind sensible Aktionen `AUTH_RESET_COOLDOWN_HOURS`
  (Standard 48, `0` = aus) gesperrt: Login-Adresse, Faktor hinzufügen, Exporte, Claude-Verbindung,
  Rollen/Rechte und weitere Step-up-Aktionen (403 `reset_cooldown`, Hinweis in der App,
  `app_user.sensitive_locked_until`). Passwort ändern, Faktor entfernen und Sitzungen anderer beenden
  bleiben erlaubt. Aufheben im Notfall (Person verifiziert):
  `UPDATE app_user SET sensitive_locked_until = NULL WHERE public_id = '<id>'` (nur nach Rücksprache,
  im Audit vermerken).

**Neuer zweiter Faktor (TM-14, Nutzer-Entscheid 04.12.2026).**
- Der Hinweis «Zweiter Faktor hinzugefügt» (bei einem weiteren Faktor) enthält «Das war ich nicht – Faktor entfernen»
  (`/auth/factor-veto#token=…`, 7 Tage, einmalig, nur Hash in `user_mfa_factor.veto_token_hash`,
  Migration `0802`): entfernt genau diesen Faktor, beendet alle Sitzungen und bekannten Geräte, Ereignis
  `mfa.remove` (Ergebnis `blocked`, Grund `factor_veto`), Audit `user.mfa_factor_vetoed`.
- **Abkühlung** (`AUTH_NEW_FACTOR_COOLDOWN_HOURS`, Standard 24, `0` = aus): jeder weitere Faktor eines
  Kontos mit bestehendem Faktor (auch die Passkey-Einrichtung nach Ablauf der Passkey-Frist im Login)
  verhindert bis `user_mfa_factor.cooldown_until`, dass andere Faktoren entfernt oder die Login-Adresse
  geändert wird (403 `factor_cooldown`, Hinweis im Profil), und taugt bis dahin nicht als Bestätigung
  (Step-up/Bestätigung im Vorgang nur mit älteren Faktoren). Den neuen Faktor selbst darf die Person
  entfernen; die Verwaltung kann Faktoren weiterhin zurücksetzen. Eigene Faktoren und die eigene
  Login-Adresse lassen sich nicht über Zugriff/Mitglieder ändern (`own_factor_via_profile`,
  `own_login_email_via_profile`). Wiederherstellungscodes gibt es in hocX nicht (Verlust: Reset durch die
  Verwaltung).
- Der Veto-Link kommt nur bei einem **weiteren** Faktor und entfernt nie den letzten: bleibt kein älterer
  Faktor, beendet er nur die Sitzungen (`sessions_ended`). In beiden Fällen gilt danach die Sperrfrist für
  sensible Aktionen (`AUTH_RESET_COOLDOWN_HOURS`).
- Claude-Verbindung erweitern und erneut verbinden (`prepare`) verlangen ebenfalls die Bestätigung im
  Vorgang.


## 43. Finanzen: Hauptbuch und Geschäftsjahre (1.13)

Ab 1.13 spiegelt die Datenbank jede einfache Buchung (`finance_transaction`) ins Hauptbuch
(`ledger_entry`/`ledger_line`, Beträge in Rappen, Soll = Haben). Kategorien sind Konten in
`ledger_account`; Geschäftsjahre stehen in `fiscal_year` (Migration `0860_finance_ledger`). Es gibt
dafür **keine Knöpfe** in der Oberfläche – Prüfen und Nachholen nur über den Einmal-Job.

**Übernahme prüfen** (nach dem Update, ohne Schreiben):

```bash
docker compose -f docker-compose.release.yml run --rm --no-deps backend python -m app.finance_cli ledger-backfill --dry-run
```

Je Organisation eine Zeile mit Buchungen, Hauptbuch-Einträgen, fehlenden, unausgeglichenen und
Konten mit abweichendem Saldo; Exit-Code 1 bei einer Abweichung. Ohne `--dry-run` werden fehlende
Einträge nachgebucht (idempotent) und je Organisation ein Audit-Eintrag `finance.ledger_backfill`
geschrieben. Auf Prod/Test-Host den Befehl über `scripts/deploy.sh`-Umgebung bzw. die Release-Compose
ausführen, nie mit der Dev-Compose.

**Fehlercodes der Datenbank** (landen als 409/400 bzw. im Fehlerprotokoll, wenn ein Codepfad die
App-Prüfung umgeht):

| Code | Bedeutung |
|---|---|
| `HX001 fiscal_year_closed` | Buchung/Hauptbuchzeile in einem abgeschlossenen Geschäftsjahr geändert |
| `HX002 ledger_category_invalid` | Kategorie gehört nicht zur Organisation oder ist kein Ertrag/Aufwand |
| `HX003 ledger_line_tenant_mismatch` | Hauptbuchzeile verweist auf eine andere Organisation |
| `HX004 ledger_entry_unbalanced` | Soll ≠ Haben (verzögert geprüft beim Commit) |

**Abgeschlossenes Jahr korrigieren**: in der App mit «Abgeschlossene Daten ändern» (`history.edit`,
Standard Admin) unter *Kasse › Jahre* wiedereröffnen (Begründung im Audit `fiscal_year.reopened`),
korrigieren, wieder abschliessen. Kein direktes SQL: die Trigger lassen Änderungen in
abgeschlossenen Jahren nicht zu. Eine Organisation zu löschen bleibt möglich (Kaskade).

**Stichtag/Hauptzyklus**: Vor einer Stichtag- oder Hauptzyklus-Änderung legt hocX das laufende
Geschäftsjahr mit dem alten Stichtag fest an; danach folgt ein Übergangsjahr bis zum neuen Stichtag.
Ein Jahreszyklus mit Geschäftsjahren lässt sich nicht löschen (409 `fiscal_years`).

**Vorzeitiger Abschluss** (1.13, `0880`): Ein Jahr lässt sich schon vor seinem letzten Tag abschliessen;
die Sperre gilt dann bis zum Jahresende (Regel «alles bis zum Ende des zuletzt abgeschlossenen Jahres»).
Storno und Bussen-Rückerstattung buchen dann auf den ersten Tag des nächsten Jahres (wird angelegt).
Audit `fiscal_year.closed` mit `early: true`.

**Eingefrorene Kontennamen**: Beim Abschluss schreibt `hocx_fiscal_year_snapshot(id)` Nummer/Name aller
verwendeten Konten nach `fiscal_year.account_snapshot` (jsonb); die Auswertung abgeschlossener Jahre
nimmt diese Werte. Wiedereröffnen setzt die Spalte auf NULL (CHECK `ck_fiscal_year_snapshot`).
Nachprüfen: `SELECT label, jsonb_array_length(account_snapshot) FROM fiscal_year WHERE status = 'closed';`

**Angenommene Jahre** (`fiscal_year.assumed`): rückwirkend mit dem heutigen Stichtag angelegt. In der App
*Kasse › Jahre › Zeitraum anpassen* (finances.manage, Audit `fiscal_year.range_updated`); Nachbarjahre
ziehen mit, abgeschlossene Jahre nie.

**Bussen zurückerstatten**: `POST /api/fines/{id}/refund` bzw. `/api/todo-fines/{id}/refund` (fines.manage
+ finances.manage, Begründung). Gegenbuchung im offenen Jahr auf «Bussen» mit `reversal_of_id` auf die
Bussen-Buchung, Busse `status = 'refunded'`, Audit `fine.refunded` / `todo_fine.refunded`. Doppelt
verhindert der Status und der eindeutige Index `uq_finance_transaction_reversal`. Die
Rückerstattungsbuchung ist wie eine Bussen-Buchung gesperrt (nicht löschbar).

**Währungen**: `ledger_line.currency` = Währung des Geldkontos. Soll = Haben gilt je Währung (`HX004`).
Ändert sich `finance_account.currency_label` (Organisationswährung umbenannt), zieht der Trigger
`trg_finance_account_currency` die Zeilen nach – das ist die einzige Änderung, die der Guard in
abgeschlossenen Jahren zulässt. Eine Kontowährung lässt sich in der App nur ohne Buchungen ändern
(409 `currency_locked`). Fremdwährungskonten erscheinen in `GET /api/finance/ledger/balances` unter
`foreign` (keine Umrechnung). Bussen nur in der Organisationswährung (`fine_account_guard`): Tarif,
Vorlagen-Tarif, Pendenzen-Regel, neue Busse und Einziehen lehnen ein Fremdwährungskonto ab (422/409
`foreign_currency_account`); ein Bussen-Konto lässt sich nicht zur Fremdwährung machen. Migration
`0890_fine_account_currency` setzt alte Verweise zurück (Audit `finance.fine_account_reset`).
Offene Bussen, die schon auf einem Fremdwährungskonto stehen, lassen sich nicht einziehen (409): das
Konto auf die Organisationswährung zurückstellen (geht, solange es keine Buchungen hat) oder die Busse
löschen/erlassen und neu erfassen.

## 44. Parser-Dienst (parser-worker, 1.14, Security-Register C-06)

Hochgeladene Bilder und Word-/PDF-Dateien dekodiert nur der Dienst `parser-worker` (Backend-Image,
`app/parser/`): Vorschaubilder, Ansichtsstufe, pHash, Qualitäts- und Duplikatwerte, EXIF, HEIC→JPEG,
Neukodieren beim Entfernen von Metadaten, Profilbilder, Website-Logos, Bilder im Document Studio,
Bilder für den Claude-Connector, Word-/PDF-Import und die Pixel für den Foto-Worker. Backend,
job-worker, claude-connector, abgabebox-backend und photo-analysis-worker sprechen ihn über den
Unix-Socket `storage-local/parser/parser.sock` an (nur lesend eingebunden, Gruppe 5001).

- **Isolation:** `network_mode: none`, keine Datenbank, keine Secrets, `read_only`, `cap_drop: ALL`,
  `no-new-privileges`, `pids_limit`, `mem_limit 768m`. Jede Dekodierung in einem Kindprozess mit
  bereinigter Umgebung, rlimits (Adressraum 1,5 GB, CPU, Dateigrösse), Landlock (nur Systempfade und
  Code lesen, eigener Arbeitsordner, kein TCP, keine Signale nach aussen) und seccomp-Filter (keine
  Sockets, kein `execve`, kein ptrace/mount/unshare/bpf/io_uring …; Sperrliste, Rest begrenzt Dockers
  Standardprofil). Kinder werden nach 50 Aufträgen, nach jedem Fehler, Zeitlimit oder Absturz und nach
  2 Minuten ohne Auftrag ersetzt bzw. beendet.
- **Protokoll:** Bytes rein, Ergebnis raus (nie Pfade); Längen begrenzt (Eingabe 128 MB, Kopf
  16 KB), Antworten gegen ein Schema geprüft (`app/parser/protocol.py`).
- **Prüfen:** `$DC exec parser-worker python3 -m app.parser.health` (`$DC` wie in Abschnitt 37) →
  `parser-worker: ok (landlock=True, seccomp=True)`. `/admin/system` → «Parser-Dienst (Bilder und
  Dokumente)»: nicht erreichbar = kritisch (ntfy), Landlock oder seccomp fehlt = Warnung (Kernel
  < 5.13 bzw. Docker-Profil prüfen). `deploy.sh` prüft den Dienst bei jedem Update.
- **Ausfall:** Uploads werden trotzdem gespeichert, nur ohne Vorschau (Hinweis «Vorschau folgt» in der
  Upload-Liste); `thumbnail_backfill` (alle 5 Minuten), der Qualitäts- und der Metadaten-Backfill
  holen das Fehlende nach, sobald der Dienst wieder läuft. HEIC-Uploads werden dann als HEIC
  gespeichert (keine JPEG-Umwandlung, wie HEIC aus der Abgabebox; Vorschau, Ansicht und Analyse lesen
  HEIC im Parser-Dienst). Freigaben, Album- und Abgabe-ZIPs, die Fotos ohne Standort/Metadaten
  ausliefern müssen und dafür neu kodieren (HEIC, TIFF, defekte Segmente), scheitern sichtbar mit 503
  «bitte in einigen Minuten erneut versuchen» und Eintrag im Fehlerprotokoll - nie unvollständig ohne
  Hinweis, nie ungefiltert. Ohne Dienst scheitern ausserdem mit «später erneut versuchen»: Profilbilder,
  Word-/PDF-Import, Bild-Assets des Document Studio. Die Foto-Ansicht fällt aufs Original zurück.
  Grenze: der pHash (Hinweis «ähnelt einem vorhandenen Bild», «Ähnliche») von Uploads während eines
  Ausfalls wird nicht nachgeholt. Ausfälle stehen gedrosselt (einmal je
  Minute und Prozess) im Fehlerprotokoll. Der Dienst startet nach einem Absturz selbst neu
  (`restart: unless-stopped`); sonst `scripts/deploy.sh` erneut ausführen.
- **Last und Speicher (1.15, `app/parser/memory.py`):** zwei Plätze (`PARSER_CONCURRENCY`). Vor jedem
  Bildauftrag liest das Kind nur den Kopf (Format, Abmessungen, Modus); der Dienst schätzt daraus den
  Dekodier-Speicher (Bildpunkte, bei JPEG nach der draft-Verkleinerung, mal Bytes je Bildpunkt der
  Operation) und lässt Aufträge nur parallel laufen, solange die Schätzungen zusammen ins Budget passen;
  ein grösserer Auftrag läuft allein. Budget, Plätze und `RLIMIT_AS` je Kind kommen aus dem cgroup-Limit
  des Containers (`/sys/fs/cgroup/memory.max`); die Startzeile im Log nennt sie («Dekodier-Budget …,
  Adressraum je Kind …»). Ein Kind bekommt höchstens so viel Adressraum, wie neben Dienst und zweitem
  Kind frei ist: ein zu grosses Bild endet mit «too_large» im Kind statt mit einem OOM-Kill. Kinder mit
  mehr als 160 MB Restspeicher werden nach dem Auftrag ersetzt. Ist `mem_limit` zu klein für zwei
  Plätze, senkt der Dienst die Zahl selbst (Warnung im Log). Zusätzlich begrenzt `PARSER_INFLIGHT_MB`
  (48 MB) die Eingabe-Bytes, die der Dienst gleichzeitig hält. Wartet eine Anfrage länger als 30 s,
  gilt der Dienst als ausgelastet (wie nicht erreichbar). Der Foto-Worker wartet dann und versucht es
  bis gut eine Minute erneut, danach stellt er den Auftrag zurück (`photo_analysis_job.error` =
  `requeued:<n>`, Pause 60/120/240 s, zurückgestellte Aufträge hinter den übrigen). Nach drei
  Zurückstellungen läuft der Auftrag ein letztes Mal; ein Foto, das der Dienst dann noch nicht annimmt,
  gilt als analysiert ohne Wert («übersprungen», wie zu grosse oder abgebrochene Fotos). Kein Fehler-Job
  (`PhotoAnalysisJobFailed`) wegen eines Parser-Ausfalls.
- **Verbindungen (1.17):** Jeder Aufrufer-Prozess (Backend-Worker, job-worker, Connector, Abgabebox,
  Foto-Worker) schickt höchstens `PARSER_CLIENT_CONCURRENCY` (2) Aufträge gleichzeitig, weitere Threads
  warten im Prozess. Meldet der Dienst «busy», versucht der Aufrufer es nach gestreuten Pausen (etwa
  0,5/2/5 s) erneut. Der Dienst nimmt `PARSER_MAX_CONNECTIONS` (16) Verbindungen an; darüber warten bis
  `PARSER_MAX_WAITING` (32) Verbindungen bis `PARSER_CONNECTION_WAIT_SECONDS` (20 s) auf einen Platz,
  erst dann «zu viele Verbindungen». `ParserUnavailable` steht höchstens einmal je 15 min im
  Fehlerprotokoll (über alle Prozesse); gescheiterte Foto-Analyseaufträge erscheinen je Lauf als ein
  Eintrag je Organisation und Fehlerart.
- **OOM prüfen:** `/admin/system` meldet «killed (out of memory)», wenn der Container beendet wurde.
  Ein vom Kernel beendetes Kind (nicht der Dienst) steht im Log als «Parser-Kindprozess vom Kernel
  beendet» und kommt beim Aufrufer als «busy» an (Datei nicht schuld). Auf dem Host:
  `docker inspect -f '{{.State.OOMKilled}} {{.RestartCount}}' <projekt>-parser-worker-1`.
- **Grenzen:** Schriftdateien des Document Studio (fontTools) und reine Python-Leser für Metadaten
  (JPEG/PNG/WebP-Segmente beim verlustfreien Entfernen von Metadaten, Video-Container, GPS-Entfernen)
  laufen weiter in Backend bzw. Abgabebox (Register C-06, Rest). Die Grenze hält
  `scripts/check-parser-boundary.py` (CI): `Image.open`, `cv2.imdecode`, pillow-heif, python-docx und
  pdfplumber nur im Parser-Dienst und in den bereits eingegrenzten document-/media-workern.

## 45. Gerätegebundene Sitzungen (DBSC, 1.14, Security-Register TM-17)

Ein gestohlenes Session-Cookie (Infostealer, Malware im Browserprofil) genügte bisher, um eine Sitzung
auf einem fremden Gerät weiterzuführen. Seit 1.14 bindet hocX neue Anmeldungen in **Chrome und
kompatiblen Browsern** an einen Geräteschlüssel (W3C-Entwurf «Device Bound Session Credentials»,
`backend/app/auth_security/dbsc.py`): der Browser registriert nach der Anmeldung (bzw. nach der
Domain-Bridge auf einer eigenen Domain) einen öffentlichen Schlüssel an der Sitzung (`auth_session.dbsc_*`,
Migration `0910_dbsc_session_binding`) und erneuert alle 10 Minuten ein
kurzlebiges Cookie `__Host-hocx_bound` mit einem signierten Beweis. Endpunkte: `POST /api/auth/dbsc/register`,
`POST /api/auth/dbsc/refresh` (ruft nur der Browser auf). Header: `Secure-Session-Registration`,
`Secure-Session-Challenge`, `Secure-Session-Response`, `Sec-Secure-Session-Id` - Traefik
(`security.yml`, `admin-isolation.yml`) lässt sie unverändert durch. Andere Browser registrieren nie;
ihre Sitzungen laufen wie bisher (Sitzungsüberwachung Abschnitt 38, Inaktivität).

### Schalter `AUTH_DBSC` (`.env`, wirkt nach `scripts/deploy.sh`)

- `monitor` (Standard 1.14): registrieren, erneuern, messen - **niemand wird abgemeldet**. Eine
  gebundene Sitzung ohne gültiges Kurzzeit-Cookie zählt als «wäre abgewiesen»; ein gescheiterter Beweis
  löst nur die Bindung (Sicherheitsereignis `session.binding_failed`, Ergebnis `info`).
- `enforce`: eine gebundene Sitzung gilt nur mit gültigem Kurzzeit-Cookie derselben Sitzung. Fehlt es
  (z. B. kopiertes langes Cookie auf einem anderen Gerät) oder scheitert der Beweis, wird die Sitzung
  widerrufen (`revoked_reason` `dbsc_missing` bzw. `dbsc_failed`, Ereignis `session.binding_failed`,
  Ergebnis `blocked`) und die Person landet mit kurzem Hinweis auf der Anmeldeseite
  (`/login?reason=device_binding_required`). Die erste Minute nach der Bindung ist ohne Kurzzeit-Cookie
  noch erlaubt (der Browser registriert im Hintergrund, während die Seite lädt). Meldet der Browser eine
  ausgefallene Erneuerung (`Secure-Session-Skipped`, z. B. Redis weg oder Deploy), wird die Anfrage
  abgewiesen, die Sitzung aber nicht widerrufen; Redis-Ausfälle beim Prüfen ergeben 503 statt «gescheitert».
- Kind-Sitzungen der Domain-Bridge einer gebundenen Sitzung müssen sich auf der eigenen Domain selbst
  binden (2 Minuten Zeit); sonst gelten sie in `enforce` als ohne Nachweis (Security-Review: sonst
  würde ein kurz gültiges, mitgestohlenes Kurzzeit-Cookie über die Bridge zu einer dauerhaften Sitzung).
- `off`: nichts anbieten, nichts prüfen; vorhandene Bindungen bleiben gespeichert, wirken aber nicht,
  Browser beenden ihre DBSC-Sitzung beim nächsten Erneuern. `/admin/system` meldet «Gerätegebundene
  Sitzungen» dann als **Warnung** (inkl. ntfy-Alarm).

### Messung und Umschalten auf `enforce`

Auswertung (1.20): `/admin/system` zeigt zusätzlich die Auswertung der Messphase über 14 Tage - «bereit zum
Erzwingen», «läuft (n von 14 Tagen)», «zu wenige gebundene Sitzungen» oder «noch nicht bereit» (zu viele
«wäre abgewiesen» bzw. gescheiterte Erneuerungen gemessen an den Erneuerungen). Dieselbe Auswertung auf dem
Host: `docker compose -p hocx exec backend python -m app.admin_cli dbsc-readiness` (Exit 0 = bereit oder
schon erzwungen). Umgeschaltet wird nie automatisch - der Entscheid bleibt beim Betreiber.

`/admin/system` → «Gerätegebundene Sitzungen (DBSC)»: Modus, aktive gebundene Sitzungen und für die
letzten 7 Tage gebunden / erneuert / Erneuerungen gescheitert / «wäre abgewiesen» / abgewiesen
(Tageszähler in Redis `dbsc:metric:*`, 15 Tage). Nach rund **zwei Wochen** `monitor`:

1. «gebunden» und «erneuert» steigen regelmässig (Chrome-Nutzer vorhanden), «Erneuerungen gescheitert»
   und «wäre abgewiesen» bleiben Einzelfälle. Einzelfälle im Sicherheitsprotokoll
   (`session.binding_failed`) ansehen: gleiche Person immer wieder = Browser/Gerät prüfen; fremdes Netz =
   möglicher Cookie-Diebstahl (Abschnitt 33).
2. Viele «wäre abgewiesen» ohne Muster: nicht umschalten, mit dem Entwickler klären (z. B. ein Pfad, der
   Anfragen ohne Browser-Cookies weiterreicht).
3. Umschalten: `AUTH_DBSC=enforce` in `.env`, `scripts/deploy.sh`. Danach zwei, drei Tage «abgewiesen»
   beobachten.

### Rückfall

`AUTH_DBSC=monitor` (niemand wird mehr abgemeldet, Messung läuft weiter) bzw. `AUTH_DBSC=off` (gar keine
Bindung), jeweils `scripts/deploy.sh`. Kein Datenbank-Eingriff nötig; die Bindung hängt an der Sitzung
und verschwindet mit deren Ablauf (Wartungsjob `sessions.purge`).

### Grenzen

- Nur Chrome und kompatible Browser mit DBSC; andere Browser bleiben ungebunden.
- Plattform-Admin-Sitzungen (`hocx_admin_session`, ohne Sitzungsregister) sind nicht gebunden.
- WebSocket (Live-Zusammenarbeit): geprüft beim Aufbau mit den Cookies des Handshakes. In `enforce` wird
  der Aufbau ohne gültiges Kurzzeit-Cookie abgewiesen, die Sitzung aber nicht widerrufen (der Browser
  kann einen Handshake nicht zurückhalten und erneuern; der Editor verbindet neu, sobald eine normale
  Anfrage das Cookie erneuert hat). Danach prüft die offene Verbindung alle 30 s nur die Sitzung; eine
  widerrufene Sitzung trennt sie bei der nächsten Revalidierung. Ereignis `session.binding_failed` mit
  Grund `ws_…`.
- Wartung: `POST /api/auth/dbsc/refresh` ist vom Wartungsmodus ausgenommen, damit Kurzzeit-Cookies
  während einer Wartung erneuert werden können.
- Eigene Domains: jede Kind-Sitzung der Domain-Bridge registriert für ihren Host separat.
- Bestehende Sitzungen von vor dem Update werden nicht nachträglich gebunden (erst die nächste Anmeldung).
- Was ein Angreifer im kurzen Fenster eines Diebstahls (langes und Kurzzeit-Cookie zusammen, höchstens
  ~11 Minuten) anlegt - z. B. Claude-Verbindungen, Kalender-Abos, CalDAV-App-Passwörter -, bleibt bestehen;
  bei Verdacht Abschnitt 33 (Sitzungen und Zugänge des Kontos widerrufen).
- Redis nicht erreichbar: keine Einladung zur Bindung (Sitzung bleibt ungebunden); Erneuerung antwortet 503
  - in `enforce` landen gebundene Sitzungen dann bei der Anmeldung.

## 46. Backups an mehrere Orte (1.14, Security-Register H-08)

Anlass: ein übernommenes Hetzner-Konto kann Server **und** die Storage Box löschen (Abschnitt 41). Seit 1.14
sichert hocX zusätzlich in bis zu zwei weitere Borg-Repositories über SSH - empfohlen: Storage Box in einem
**zweiten** Hetzner-Konto; ebenso ein eigener Server oder ein NAS mit SSH und Borg.

**Was hocX tut**
- Ziel 1 ist das bisherige Repository (`BACKUP_*`, unverändert). Weitere Ziele: `BACKUP_TARGET2_*`,
  `BACKUP_TARGET3_*` in `.env`. Je Ziel eigener SSH-Schlüssel, eigene Passphrase, gepinnter Host-Key und
  gepinnte Repository-ID; `deploy.sh` schreibt sie nach `.secrets/backup_target<n>_*`, nur der backup-worker
  bekommt sie.
- Je Ziel eigene Läufe (eigene Erfassung, eigener Inhaltsindex), eigener Status, eigene Integritätsprüfung,
  eigener Restore-Test und eigene Verbindungsprüfung. Weitere Ziele laufen im Raster 30 Minuten je Nummer
  versetzt (ohne eigene Werte); ein Ziel, das ausfällt, hält die anderen nicht auf.
- Zeitplan/Aufbewahrung je Ziel optional über `BACKUP_TARGET<n>_INTERVAL_HOURS`, `_OFFSET_MINUTES`,
  `_KEEP_WITHIN_DAYS`, `_KEEP_DAILY`, `_KEEP_WEEKLY`, `_KEEP_MONTHLY` - sonst gelten die Werte aus Adminportal ›
  Backups › Einstellungen.
- `BACKUP_TARGET<n>_IMMUTABLE=true` («unveränderlich», Standard der geführten Einrichtung): hocX entfernt dort
  nie Sicherungspunkte (keine Retention, keine Bereinigung); aufgeräumt wird nur offline mit eigenem Schlüssel
  (`borg prune`/`compact`). Speicherplatz dafür einplanen. Ohne «unveränderlich» und ohne eigene
  `_KEEP_*`-Werte gilt die Aufbewahrung aus dem Adminportal auch dort - eine übernommene Owner-Sitzung könnte
  sie (mit Passkey) verkürzen; der Anhängen-Schlüssel macht Löschungen bis zum nächsten `compact` rückgängig.
- Ziele lassen sich **nicht** im Adminportal anlegen oder umleiten. Startet der backup-worker mit einem neuen,
  geänderten (Adresse, gepinnte Identität, Host-Key, unveränderlich) oder entfernten Ziel, bekommen alle
  Owner den Admin-Alarm «Backup-Ziele geändert» (Mail + ntfy, Abschnitt 39). Ein unerwarteter Alarm ist ein
  Vorfall (Abschnitt 33).
- Status je Ziel: Adminportal › Backups › Übersicht (Karten «Backup-Ziele»); Systemstatus-Prüfung «Weitere
  Backup-Ziele» meldet ein Ziel ohne erfolgreiche Sicherung seit mehr als zwei Intervallen bzw. ein nicht
  erreichbares Ziel (ntfy wie die übrigen Systemalarme).
- Bisherige Sicherungspunkte bleiben auf Ziel 1 (läuft mit voller Historie weiter); ein neues Ziel beginnt leer.
- Das Vorab-Backup eines Deploys geht nur an Ziel 1.

**Einrichten (geführt)**
1. Im zweiten Hetzner-Konto eine Storage Box bestellen, SSH-Support (Port 23) einschalten. Konto-Härtung nach
   Abschnitt 41 (eigene E-Mail, zweiter Faktor, Zugangsdaten offline). Kein API-Token auf den Server.
2. Auf dem Server: `./scripts/deploy.sh prod --add-backup-target`. Das Skript fragt Name, Host, Benutzer,
   Port, Pfad und «unveränderlich», erzeugt einen SSH-Schlüssel und gibt die fertige `authorized_keys`-Zeile
   aus (`borg serve --append-only --restrict-to-repository …`). Diese Zeile im zweiten Konto eintragen
   (Hetzner Konsole bzw. per SFTP **von einem anderen Gerät**, nicht mit einem Schlüssel des Servers).
3. Das Skript holt den Host-Key und zeigt den Fingerabdruck - mit der Hetzner-Dokumentation vergleichen,
   nur bei genauer Übereinstimmung bestätigen. Danach erzeugt es die Passphrase, legt das Repository an
   (`borg init`, clientseitig verschlüsselt) und pinnt die Repository-ID in `.env`. `borg init` läuft im
   Backend-Image der Version aus `.env`: es muss lokal vorliegen (die Einrichtung zieht nie ein Image) und die
   Signaturprüfung bestehen; der Lauf ist auf den geprüften Digest festgelegt. Steht in `.env` schon eine noch
   nicht deployte Version, bricht das Skript vor allen Handgriffen ab - zuerst deployen oder `HOCX_VERSION`
   auf das laufende Release setzen.
4. `./scripts/deploy.sh prod` (startet den backup-worker mit dem Ziel; alle Owner bekommen den Alarm). Erst
   danach kennt der laufende backup-worker das neue Ziel.
5. Schlüssel auf Papier sichern: `docker compose … exec backup-worker python -m app.backup.cli --target 2 export-key --paper`.
6. Adminportal › Backups: Karte des Ziels, «Verbindung jetzt prüfen», erstes Backup abwarten (oder «Backup
   jetzt»), danach Notfallmappe neu erstellen und bestätigen (sie listet alle Ziele mit Passphrase,
   Host-Key-Fingerabdruck und Papier-Schlüssel).

Von Hand statt geführt: die Variablen aus `.env.prod.example` («Weitere Backup-Ziele») setzen, Schlüssel und
`known_hosts` mit Modus 600 ablegen, `… cli --target <n> init --i-understand-this-creates-a-new-repository`,
ausgegebene ID als `BACKUP_TARGET<n>_REPOSITORY_ID` eintragen, deployen. `deploy.sh` prüft die Angaben
(fehlende Variablen, ungültige Werte, gleiche Storage Box wie Ziel 1) und bricht sonst ab.

**Restore aus einem bestimmten Ziel**
- Laufender Server: Adminportal › Backups › Wiederherstellung - zuerst das Ziel wählen, dann den Punkt (die
  API verlangt `target_id` ausdrücklich). Der Rettungspunkt vor einem Voll-Restore geht an dasselbe Ziel.
- Neuer Server: `./scripts/deploy.sh prod --restore-from-backup` fragt nach dem Ziel, sobald in der `.env`
  bzw. Notfallmappe weitere Ziele stehen (vorgeben mit `RESTORE_BACKUP_TARGET=<n>`). Die Notfallmappe führt
  für jedes Ziel den gepinnten Host-Key-Fingerabdruck und die Repository-ID; ein abweichender Host-Key bricht den
  Restore ab - auch für die Ziele 2 und 3. Die übrigen eingerichteten Ziele bereitet der Restore ebenfalls vor
  (deploy.sh braucht die Dateien aller eingeschalteten Ziele): ihre Pfade zeigen unter `$HOME/.hocx-backup`
  (weitere Ziele `…/target<n>/`), Host-Keys kommen aus der Mappe, SSH-Schlüssel nach Rückfrage aus der Mappe
  oder neu (die `authorized_keys`-Zeile wird ausgegeben; bis sie eingetragen ist, scheitern die Sicherungen an
  diesem Ziel sichtbar). Fehlt der Host-Key eines weiteren Ziels, bleibt es ausgeschaltet (nie ungeprüft
  übernommen) - danach Host-Key prüfen, Pfad setzen, Ziel wieder einschalten. Wurde das erste Konto
  übernommen, aus Ziel 2 wiederherstellen und danach Ziel 1 neu einrichten bzw. `BACKUP_STORAGEBOX_*` auf ein
  neues Repository setzen.
- CLI: `python -m app.backup.cli --target <n> list|show|verify|restore-full …`.

**Umzug: Repository manuell an einen neuen Ort kopieren** (nur Doku, kein Vorgang in der App)
Borg-Repositories lassen sich als Verzeichnis kopieren; die Sicherungspunkte bleiben gültig (gleiche
Repository-ID, gleicher Schlüssel, gleiche Passphrase).
1. Backups an das alte Ziel pausieren: Ziel per `BACKUP_TARGET<n>_ENABLED=false` ausschalten und deployen
   (bei Ziel 1: Zeitplan im Adminportal aus und laufende Aufträge abwarten).
2. Vom alten an den neuen Ort kopieren, z. B. auf einem Admin-Gerät `rsync -a` über SFTP bzw.
   `rclone sync` (die Storage Box bietet SFTP/rsync auf Port 23). Danach `borg check --repository-only`
   gegen die Kopie.
3. Am neuen Ort die `authorized_keys`-Zeile wie oben eintragen, Host/Benutzer/Pfad in `.env` umstellen, Host-Key
   neu pinnen. Die Repository-ID bleibt gleich. Borg merkt sich den bisherigen Ort und lehnt den neuen ab
   (Fehlercode `repository_relocated`; hocX bestätigt einen Ortswechsel nie selbst). Nach eigener Prüfung den
   gemerkten Ort ersetzen: in `backups/borg-work/targets/<n>/borg/.config/borg/security/<repository-id>/location`
   (Ziel 1: `backups/borg-work/borg/.config/borg/security/<repository-id>/location`) die neue Adresse
   eintragen, wie sie `… cli --target <n> info` anzeigt. Danach `… cli --target <n> info` erneut.
4. Deploy; die Adressänderung löst den Alarm «Backup-Ziele geändert» aus (erwartet). Die Historie in der App
   wird beim nächsten Retention-Lauf aus dem Repository abgeglichen.
5. Die alte Kopie erst löschen, wenn am neuen Ort ein Backup, die Integritätsprüfung und ein Restore-Test
   gelaufen sind.

**NAS holt die Sicherungen ab (Pull, nur Doku)**
Statt dass der Server auf ein NAS schreibt, holt das NAS eine verschlüsselte Kopie eines Ziels ab - der
Server braucht dann keine Zugangsdaten zum NAS:
1. In der Storage Box des Ziels einen **Sub-Account nur lesend** auf das Repository-Verzeichnis anlegen.
2. Auf dem NAS zeitgesteuert `rsync -a --delete-after` bzw. `rclone sync` vom Sub-Account in ein lokales
   Verzeichnis (mit Versionierung/Snapshots des NAS, damit ein gelöschtes Original nicht die Kopie leert).
3. Danach auf dem NAS `borg check --repository-only <pfad>` (braucht keine Passphrase) und Ergebnis
   überwachen. Die Kopie ist ohne Passphrase/Schlüssel nicht lesbar; für einen Restore beide aus der
   Notfallmappe nehmen.
4. Restore aus der NAS-Kopie: wie «Umzug» Schritt 3 (Kopie als Ziel einbinden) oder auf einem neuen Server
   per `--restore-from-backup` mit der NAS-Adresse als Ziel.

**Grenzen 1.14**
- Nur Borg über SSH. S3 mit Object Lock als Zieltyp und das Übertragen alter Sicherungspunkte zwischen Zielen
  in der App sind geplant (frühestens 1.15).
- Ob ein zweiter Ort tatsächlich betrieben wird, ist Betrieb: erst wenn Ziel 2 eingerichtet, geprüft und
  einmal aus ihm wiederhergestellt wurde, gilt die Aussage auf der Sicherheitsseite als erfüllt.

## 47. Hash-Kette der Sicherheitsprotokolle (1.14, Security-Register TM-06)

Anlass: `hocx_app` darf `audit_log`, `auth_event` und `security_incident_activity` seit 0143/0370 nur
anfügen. Wer aber die Datenbank als Eigentümerin erreicht (Superuser, Backup-Kopie, übernommener
`migrate`-Container), konnte Einträge unbemerkt ändern oder löschen. Seit 1.14 fällt das auf.

**Was hocX tut**
- Job `log_chain_seal` (job-worker, alle 5 min): `hocx_log_seal()` ordnet unversiegelte Zeilen je Tabelle
  einem Abschnitt zu und schreibt ein Siegel in `log_seal` (Digest über die Zeilen-Hashes, Hash des
  vorherigen Siegels). Spät committete Zeilen landen im nächsten Abschnitt. Altbestand (Zeilen von vor
  dem Update) versiegelt derselbe Job in Stapeln als `legacy` - nachweisbar ist dafür nur der Stand ab
  dem Update.
- Job `log_chain_verify` (alle 15 min): neue Siegel fortlaufend, alle 7 Tage die ganze Kette inkl.
  Grabsteinen. Einmal täglich Mail/ntfy «Anker der Sicherheitsprotokolle» mit Siegelnummer und Kopf-Hash
  jeder Kette an alle aktiven Owner. Geprüft wird in Stapeln (Migration 1010): jede Anweisung prüft nur
  einige zehntausend Zeilen (eigenes Limit je Stapel), der Fortschritt steht in `log_chain_state`
  (`full_next_seq`, `full_started_at`); ein voller Durchgang über einen grossen Bestand läuft über
  mehrere Ticks weiter und gilt erst am Kopf als «voll geprüft». Reihenfolge je Tick: fortlaufende
  Prüfung, Anker, Stück der vollen Prüfung - scheitert die volle Prüfung, laufen die anderen beiden
  trotzdem (Job «fehlgeschlagen», Fehlerprotokoll).
- Jedes Backup-Manifest (`hocx-backup.json`, Feld `log_chain`) enthält den Kopf jeder Kette; die
  Integritätsprüfung vergleicht ihn mit der Datenbank.
- Abweichung: Systemstatus `log_chain` rot, Vorfall «Sicherheitsprotokolle verändert» (kritisch) und
  sofortige Meldung an alle Owner. Personenbezug bleibt löschbar (Vergessen, gelöschte Konten): die Felder
  werden geleert, die Kette bleibt über gespeicherte Commitments gültig. Fristlöschungen und gelöschte
  Organisationen hinterlassen für versiegelte Zeilen einen Grabstein (ID + Hash), vollständig gelöschte
  Abschnitte gelten als «gelöscht nach Frist».
- Restore: die wiederhergestellte Datenbank bekommt je Kette ein Restore-Siegel mit dem Kopf der bisherigen
  Live-Kette; übernommene Audit-Einträge werden als neue Zeilen versiegelt. Anker aus Backups von vor dem
  Restore gleicht die Prüfung nicht mehr ab («restored_since»).

**Kopf-Hash mit der Anker-Mail abgleichen**

    docker compose -p <projekt> exec backend python -m app.admin_cli log-chain           # Kopf + Zustand
    docker compose -p <projekt> exec backend python -m app.admin_cli log-chain --verify  # sofort voll prüfen

Für jede Tabelle der Mail: Siegel mit derselben Nummer suchen
(`SELECT seal_hash FROM log_seal WHERE table_name = '…' AND seq = …`, Dienst `migrate`) - der Hash muss
gleich sein, und die Nummer in der Datenbank darf nur wachsen. Weicht ein Hash ab oder fehlt das Siegel,
wurde die Kette neu berechnet: Datenbankzugänge (Owner-URL, Superuser, Backups) klären, wie Abschnitt 39
vorgehen, den Stand aus einem Backup vergleichen.

**Rot zurücksetzen (nach Klärung)**
Eine Abweichung bleibt rot, bis eine volle Prüfung wieder fehlerfrei ist; Abweichungen zum Backup-Anker
bleiben auch dann rot. Nach der Klärung (Vorfall dokumentiert) quittiert die Eigentümerrolle mit Grund
(landet im Audit-Log):

    $DC run --rm --no-deps migrate python -m app.admin_cli log-chain --acknowledge --reason "…"

Ist die Kette weiterhin gebrochen, meldet die nächste volle Prüfung sofort wieder.

**Offsite-Kopie der Siegel (1.20)**

Job `log_offsite_export` (job-worker, alle 15 min, `app/services/log_offsite_service.py`): jedes neue Siegel
geht als signiertes JSON-Objekt an ein S3-kompatibles Ziel ausserhalb des Servers
(`<prefix>/<tabelle>/<bis>-<von>-<hash>.json`, Ed25519, Schlüssel `LOG_SIGNING_KEY`). Im Objekt stehen nur
Siegel-Felder (Bereich, Anzahl, Digest, Vorgänger- und Siegel-Hash, Zeitpunkte) - keine Protokollinhalte
und keine Personendaten; die Inhalte liegen in den Backups. Vorhandene Objekte werden nie überschrieben.
Vor jedem Export liest der Job das zuletzt kopierte Objekt aus dem Ziel zurück, prüft die Signatur und
verlangt, dass die Datenbank dieses Siegel unverändert hat und die neuen Siegel daran anschliessen;
sonst kopiert er nichts und meldet (Systemstatus `log_offsite` rot, Vorfall und Meldung wie oben). Eine
neu berechnete Kette fällt so beim nächsten Lauf auf; zusätzlich gleicht er einmal täglich ab. Ein
Restore dazwischen erscheint gelb als «Zweig» (nach Klärung: `verify` ausführen). Systemstatus gelb
bei Fehlern, fehlendem Objekt oder Rückstand über 2 h; ohne Ziel nur der Hinweis «nicht eingerichtet».
Grenze: wer den Server übernimmt, kann Job, Zustand und Meldungen unterdrücken - der eigentliche Anker
ist die Prüfung mit dem notierten Schlüssel (unten).

Einrichten (Betreiber):
1. Bucket bei einem Anbieter ausserhalb des Servers anlegen, **mit Versionierung und Object Lock
   (Compliance-Modus)**, Aufbewahrung mindestens so lange wie die Protokolle (Audit-Log). Zugang (Access Key)
   nur mit `PutObject`, `GetObject`, `ListBucket`, `ListBucketVersions`, **ohne Löschrecht**; wenn der Anbieter
   es kann, eine Bucket-Policy, die Überschreiben verbietet (Bedingung `s3:if-none-match`). hocX schreibt nur
   mit `If-None-Match: *`; `verify` meldet Objekte mit mehr als einer Version als überschrieben.
2. In `.env`: `LOG_OFFSITE_ENDPOINT` (https), `LOG_OFFSITE_BUCKET`, `LOG_OFFSITE_ACCESS_KEY`,
   `LOG_OFFSITE_SECRET_KEY`, optional `LOG_OFFSITE_REGION`, `LOG_OFFSITE_PREFIX`,
   `LOG_OFFSITE_ADDRESSING_STYLE` (path/virtual). `LOG_SIGNING_KEY` erzeugt `deploy.sh` selbst.
   `./scripts/deploy.sh prod`.
3. Öffentlichen Schlüssel notieren (Notfallmappe **und** getrennt, z. B. Passwortmanager):
   `docker compose -p hocx exec job-worker python -m app.log_offsite_cli public-key`.
4. Ersten Lauf auslösen und prüfen: `… exec job-worker python -m app.log_offsite_cli export`, danach
   `/admin/system` «Offsite-Kopie der Siegel» grün.

Prüfen mit dem **notierten** Schlüssel (quartalsweise und bei jedem Verdacht) - nicht dem Wert aus der
laufenden Installation; nach einer Rotation von `LOG_SIGNING_KEY` alle früheren Schlüssel mitgeben
(`--public-key` mehrfach; einen `LOG_SIGNING_KEY_PREVIOUS` gibt es bewusst nicht, signiert wird nur mit
dem aktuellen):

    docker compose -p hocx exec job-worker python -m app.log_offsite_cli verify --public-key <64 hex> [--public-key <alt>]

Prüft alle Objekte (Signatur, Verkettung `prev_hash`, Lücken, überschriebene Versionen, Abgleich mit der
Datenbank). Exit 2 = Abweichung: nicht übergehen, wie bei einer gebrochenen Kette vorgehen. Exit 4 = Zweige,
Lücken oder Unterschiede nach einem Restore: von Hand bestätigen (Restore-Zeitpunkt mit dem Zweig
vergleichen). Der Befehl läuft auf dem Server selbst; bei Verdacht auf eine Übernahme des Servers zusätzlich
die Objekte mit einer Kopie des Repositorys auf einem anderen Rechner prüfen.

**Grenzen**
- Wer das Backend kontrolliert, kann weiterhin falsche Einträge anfügen; sie werden mitversiegelt.
- Einträge der letzten Minuten sind bis zur nächsten Versiegelung nicht geschützt (gelb ab 30 min Rückstand).
- Wer die Datenbank als Eigentümerin übernimmt, kann die Kette neu berechnen - das zeigt erst der Abgleich
  mit einer Anker-Mail, einem Backup-Manifest oder der Offsite-Kopie (1.20). Der Signaturschlüssel liegt
  auf dem Server: wer ihn übernimmt, kann ab dann falsch signieren; bereits kopierte Objekte schützt nur ein
  unveränderliches Ziel (Object Lock, Zugang ohne Löschrecht). Die Offsite-Kopie enthält die Siegel, nicht
  die Protokollinhalte.
- `security_incident` (bearbeitbar), `system_error_log` und `system_health_event` sind nicht versiegelt.
- Neue Spalten in den drei Tabellen müssen in der Migration der Kette eingeordnet werden
  (`tests/test_log_chain.py::test_all_columns_classified`).


## 48. Prüfung «Container wegen Speichermangel beendet» (1.14)

`/admin/system` zeigt die Prüfung `container_oom` (24 h kritisch, ein ntfy-Alarm, danach «Behoben»). Zwei Quellen:

- **Container-Neustart mit `OOMKilled`** (Docker-API über den docker-socket-proxy, keine neuen Rechte).
- **Kernel beendet einen Kindprozess** (z. B. einen Postgres-Backend; der Container läuft weiter, Docker meldet nichts): der Zähler `oom_kill` in `memory.events` des Container-cgroups. Dafür hängt das Backend nur `/sys/fs/cgroup/system.slice` des Hosts schreibgeschützt unter `/host-cgroup/system.slice` ein (nicht den ganzen cgroup-Baum) (`docker-compose.release.yml`, Dienst `backend`; kein privileged, keine Capabilities). Der Mount kommt mit `deploy.sh` - er steckt in der Compose-Datei, es ist nichts von Hand einzurichten.

Voraussetzung: cgroup v2 und der systemd-Treiber (Debian-Standard; `docker info | grep -i cgroup` zeigt `Cgroup Driver: systemd`, `Cgroup Version: 2`). Mit cgroupfs-Treiber liegen die Container unter `/sys/fs/cgroup/docker` und sind nicht eingehängt; dann (ebenso ohne Mount oder mit cgroup v1) bleibt die Prüfung grün und zeigt den Hinweis «Überwachung einzelner Prozesse nicht verfügbar»; Neustarts mit `OOMKilled` werden weiter erkannt. Der erste Lauf nach dem Start merkt sich nur die Zählerstände (Redis `hocx:system_monitor:oom_kill_counts`), gemeldet wird erst ein Anstieg. Ursache beheben: Speicher-Limit (`mem_limit`) des betroffenen Dienstes prüfen.

## 49. Abhängigkeiten, Dependabot und Release-Sperre (1.14)

Ziel: Abhängigkeitsupdates laufen über GitHub (gratis, volle CI je PR) statt über den Claude-Nachtlauf, und
ein Release geht nicht raus, solange Funde offen und unentschieden sind. Öffentliche Ausgaben nennen nur
Zahlen; Einzelheiten stehen in GitHub (Reiter Security) bzw. im privaten Bericht.

**Was läuft**

| Baustein | Datei | Wirkung |
|---|---|---|
| Dependabot | `.github/dependabot.yml` | wöchentlich Version-Updates für pip, npm, docker, compose, Actions (mit Cooldown), Sicherheitsupdates sofort; Gruppen `*-patch`, `*-minor`, `*-security`, Major einzeln; Ziel `main` |
| Auto-Merge | `.github/workflows/dependabot-automerge.yml` | nur PRs von `dependabot[bot]` nach `main`: Patch (pip/npm) und Sicherheitsupdates (alle Ökosysteme) bekommen `gh pr merge --auto`; gemergt wird erst bei grünen Pflicht-Checks. Minor/Major sowie Patches von Actions/Docker bleiben offen (nächstes Release) |
| Dependency Review | `.github/workflows/dependency-review.yml` | PRs mit neuer/geänderter Abhängigkeit ab «high» werden rot |
| Wöchentlicher Scan | `.github/workflows/dependency-scan.yml` | Di 04:43 UTC: pip-audit, npm audit, Trivy (Lockdateien) als SARIF in Code Scanning (Kategorien `dependency-audit`, `trivy-fs`); blockiert nichts. Ausnahmen: Alert in GitHub verwerfen mit Grund, npm/Trivy zusätzlich `.github/*-allowlist.json` |
| Release-Sperre | `.github/workflows/release-gate.yml`, `scripts/ci/release-gate.py` | Check auf PRs `release/X.Y-int` nach `main` und vor der Promotion in `release.yml` |
| Semgrep (1.15) | `.github/workflows/semgrep.yml`, `scripts/ci/filter-sarif.py` | vor dem Upload entfernt: Funde mit SARIF-«suppressions», aber nur mit `nosemgrep: <regel> -- <Begründung>` in der Fundzeile (bzw. als Kommentarzeile davor); ein nacktes `# nosemgrep` versteckt nichts. Jeder entfernte Fund steht mit Regel, Datei und Zeile im Log - Änderungen an `.github/` und `scripts/ci/` in der Review prüfen |
| CodeQL (1.15) | `.github/workflows/codeql.yml`, `.github/codeql/sarif-exclusions.json` | «advanced setup» mit denselben Sprachen und der Standard-Suite; Ausnahmen nur je Regel UND Datei mit Begründung, höchstens `max` Treffer (Standard 1) - ein weiterer Fund bleibt sichtbar (heute: `py/weak-sensitive-data-hashing` in `backend/app/core/password_leak.py`, SHA-1 ist das Format der HIBP-k-Anonymitäts-Abfrage, kein Passwortspeicher). Eine Ausnahme ohne Treffer meldet das Log als «noch nötig?» |

Bootstrap: Fehlt `scripts/ci/release-gate.py` auf `main` (erster Release-PR mit diesem Check), nimmt der Check das Skript aus dem PR, aber nur bei PRs aus demselben Repo und Zweig `release/X.Y-int`; das Log meldet «Bootstrap: Skript aus PR, nicht aus main», und das Skript bekommt dann kein `RELEASE_GATE_TOKEN`. Fork-PRs und andere Zweige bleiben rot. Nach dem ersten Merge nach `main` entfällt der Rückfall von selbst.

Im PR-Lauf der Release-Sperre kommen Skript und Token-Nutzung aus `main` (nicht aus dem PR); nur `REGISTER.md` wird aus dem PR gelesen. Änderungen an `.github/` und `scripts/ci/` gehören trotzdem in die Review (CODEOWNERS ist nicht eingerichtet). Fork-PRs zählen nicht. `strict_sources` gilt nur vor der Promotion; im PR-Check bleibt fehlendes Token ein Hinweis. In der öffentlichen Ausgabe stehen je Quelle nur «sperrend» und «verschoben», nach Schwere aufgeschlüsselt nur lokal.

Der Auto-Merge nutzt `pull_request` (nicht `pull_request_target`), checkt nichts aus, läuft nur bei Autor und Akteur
`dependabot[bot]` aus dem eigenen Repo, mit Schreibrechten nur in diesem Job. Metadaten gehen nur über `env` in die Shell.
Hinweis: ein Merge per Auto-Merge löst je nach GitHub-Verhalten keinen Push-Lauf von CI auf `main` aus (Token-Regel);
der nächste Push bzw. das Release-PR prüft ohnehin den ganzen Stand.

**Release-Sperre: Regeln**

Gezählt werden (mit Quelle): offene PRs aus Zweigen `nightly/…` oder `bug-…`; offene Dependabot-Warnungen;
offene Code-Scanning-Warnungen (CodeQL, Semgrep, Trivy, pip-audit/npm audit); offene private Advisories
(Entwurf/Sichtung); Einträge in `security-audit/REGISTER.md` mit Status offen/geplant/teilweise.

- **Kritisch/hoch** sperren, bis behoben (PR gemergt oder geschlossen, Warnung behoben oder begründet verworfen, REGISTER-Eintrag umgesetzt oder «akzeptiert (Begründung)»). REGISTER: P1 = hoch (sperrt solange offen), P2 = mittel, P3/INFO/VERIFY = tief.
- **Mittel/tief** müssen entschieden sein: behoben, im Release enthalten (PR gemergt) oder bewusst verschoben:
  - PR: Label `zielversion:X.Y` (X.Y grösser als das Release) oder Zeile `Zielversion: X.Y` in der Beschreibung,
  - private Advisory: Zeile `Zielversion: X.Y` in der Beschreibung,
  - Dependabot-/Code-Scanning-Warnung: in GitHub verwerfen (Dismiss) mit Kommentar `Zielversion X.Y: <Grund>` (zählt dann als «verschoben»),
  - REGISTER: Zielversion in «Version / Plan» grösser als das Release; Einträge mit Zielversion kleiner/gleich Release sind fällig und sperren.
- Schwere eines Bug-PR über Label `schwere:kritisch|hoch|mittel|tief`; ohne Label gilt «hoch» (unklassifiziert sperrt). Labels einmalig anlegen.
- Verschobene Funde stehen als Zahl in der Zusammenfassung des Laufs; in die Release-Checkliste/PR-Beschreibung übernimmt sie die Person, die das Release macht (lokal `--details`).

**Private Advisories und Dependabot-Warnungen lesen**

Das Standard-Token (`GITHUB_TOKEN`) kann beides nicht lesen. Der Check nutzt deshalb das optionale Repository-Secret
`RELEASE_GATE_TOKEN` (fein granuliertes Token, nur Lesen: Dependabot alerts, Repository security advisories; Metadaten).
Ohne Token: diese zwei Quellen erscheinen als «nicht geprüft». Im PR-Check ist das nur ein Hinweis; vor der
Promotion (`release.yml`, `strict_sources`) scheitert der Lauf, bis Token gesetzt ist oder die Sperre mit
`allow_open_findings` und Begründung (mind. 20 Zeichen) bewusst übergangen wird. Lokal ohne Secret prüfen:

    GATE_TOKEN="$(gh auth token)" python3 scripts/ci/release-gate.py --version 1.14 --repo FrissBrot/hocX --details

`--details` nennt Kennungen und ist in CI gesperrt (öffentliches Log).

**Einmalig in GitHub einstellen (Repo-Owner; Claude ändert keine Repo-Einstellungen)**

1. Settings › Advanced Security: Dependency graph, Dependabot alerts, Dependabot security updates, Secret scanning und Push protection einschalten; Code scanning (CodeQL) bleibt an.
2. Settings › General › Pull Requests: «Allow auto-merge» einschalten (sonst scheitert `gh pr merge --auto`).
3. Branch-Schutz `main`: Pflicht-Checks wie bisher; zusätzlich `dependency-review` (Job aus `Dependency Review`) und `gate` (Job aus `Release-Sperre`) als Required Checks. Beide werden bei Nicht-Zutreffen übersprungen und zählen dann als bestanden. Ohne Pflicht-Checks würde Auto-Merge sofort mergen.
4. Actions › General: Workflow permissions auf «Read repository contents» als Standard (die Workflows setzen ihre Rechte selbst).
5. Secret `RELEASE_GATE_TOKEN` anlegen (siehe oben), ausserdem Labels `schwere:kritisch`, `schwere:hoch`, `schwere:mittel`, `schwere:tief` und je Bedarf `zielversion:X.Y`.
6. Dependabot-Secrets: Dependabot-PRs sehen nur «Dependabot secrets» (nicht die Actions-Secrets); braucht die CI Secrets, dort hinterlegen.
7. Nach dem Merge dieses Pakets: `dependabot.yml` wird neu eingelesen (Insights › Dependency graph › Dependabot); nicht mehr gewünschte alte Dependabot-PRs schliessen.
8. CodeQL auf «advanced» umstellen (1.15, nach dem Merge von `codeql.yml` nach `main`): Settings › Advanced Security › CodeQL analysis › «…» › «Switch to advanced». Solange das Default-Setup aktiv ist, überspringt `codeql.yml` die Analyse mit einem Hinweis (GitHub nähme den Upload nicht an), und die Ausnahme greift nicht. Danach die alte Warnung zu `password_leak.py` schliesst der nächste Lauf von selbst.

**Der Nachtlauf** (ausserhalb des Repos, `/docker/nightly`) lässt die Phase «Abhängigkeiten» weg; Funde legt er weiter als PRs `nightly/bug-…` ab, die diese Sperre zählt.

## 50. Passkey-Pflicht für Admins: Notweg bei Geräteverlust (1.15)

Regel (`backend/app/core/passkey_policy.py`): Konten mit einem Recht mit `requires_passkey` (alle
Verwaltungsrechte mit MFA-Pflicht) oder einer Rolle mit dem MFA-Schalter melden sich nur mit Passkey an,
fest und ohne Frist. Fehlt der Passkey, richtet das Konto ihn nach dem bisherigen Faktor ein. Kalender-Abo,
CalDAV und Claude-Zugriff liefern so lange nichts.

**Reihenfolge bei Verlust:** eigener zweiter Passkey → zweite Person mit «Benutzer & Rollen verwalten»
(Zugriff › Person › MFA › Faktor entfernen) → hocX-Support. Nach jedem Rücksetzen eines Pflicht-Kontos ohne
verbleibenden Passkey geht ein Einmal-Link an die Login-Adresse (24 h, `account_token` Zweck
`passkey_reset`); der neue Passkey entsteht nur mit Link und Passwort, danach sind heikle Aktionen 48 h
gesperrt. Abgelaufener oder widerrufener Link (neues Passwort, neue Adresse, Deaktivierung): Zugriff › Person ›
MFA › «Einrichtungslink neu senden» (je Konto begrenzt). Ob der Link verlangt ist, hängt am Zustand des Kontos
(Faktoren zurückgesetzt, kein Passkey), nicht am Link: auch Konten, die schon vor 1.15 zurückgesetzt wurden
und noch keinen Passkey haben, brauchen nach dem Update einen gesendeten Link.

**Support (Plattform-Admin), nur wenn die Organisation keine zweite Person mit Admin-Rechten hat:**
1. Anfrage nie über den Kanal beantworten, auf dem sie kam. Rückruf bzw. Mail nur an eine Adresse/Nummer,
   die hocX schon kennt (Kontaktadresse der Organisation, Login-Adresse des Kontos).
2. Adminportal › Benutzer › Person › MFA: Grund und Prüfvermerk (wie wurde die Identität bestätigt?)
   eintragen, mit Passkey bestätigen → «Rücksetzung planen». Direktes Löschen einzelner Faktoren ist für
   Pflicht-Konten gesperrt (`support_reset_required`).
3. Die Organisation (alle Admins, die Person selbst) bekommt sofort einen Hinweis und kann unter Zugriff › Sicherheit bzw.
   Mein Profil › Sicherheit abbrechen. Nach 24 h führt der Job `mfa_support_reset` die Rücksetzung aus
   (Faktoren weg, Sitzungen beendet, Einrichtungslink, Hinweis). Audit: `admin.user_mfa_support_reset_scheduled`
   (mit Grund und Prüfvermerk), `user.mfa_support_reset_cancelled`, `user.mfa_support_reset_done`.
4. Wiederherstellungscodes gibt es bewusst nicht.

**Gesperrter Passkey (Zähler lief zurück, möglicher Klon):** Login endet mit `passkey_locked`, Eintrag im
Fehlerprotokoll. Schlüssel mit der Person klären, dann über den Notweg oben zurücksetzen.

**Domainwechsel einer selbst gehosteten Instanz:** Passkeys hängen an der RP-ID (`TRAEFIK_DOMAIN`). Ein
Wechsel macht alle Passkeys ungültig; vorher planen und danach jedes Pflicht-Konto über den Notweg
zurücksetzen (Organisationen mit nur einer Person mit Admin-Rechten: Support-Weg mit Wartefrist).

## 51. KI-Assistent: Evaluation mit Testmandant (1.17)

Testset und Lauf liegen im Repo (`backend/tests/assistant_eval/`: `seed.py` Testmandant «Jugendverein
Chäsloch» mit nur erfundenen Daten, `questions.yaml` rund 200 Fragen de/fr/it/en, `harness.py` Lauf und
Bewertung). Die CI fährt offline eine Teilmenge mit einem deterministischen Testmodell
(`tests/test_assistant_eval.py`, ganzes Set mit `ASSISTANT_EVAL_FULL=1`). Der echte Lauf gegen Infomaniak
läuft **nur auf dem Testhost** und **nur vom Menschen** (SECURITY-RULES 7), nie auf Produktion (das Skript
bricht dort ab).

Voraussetzungen auf dem Testhost:

1. Ein Infomaniak-Schlüssel, der **ausdrücklich für Tests** bestimmt ist, in der Server-Konfiguration
   (`ASSISTANT_PROVIDER=infomaniak`, `ASSISTANT_BASE_URL`, `ASSISTANT_API_KEY_FILE` über `deploy.sh`).
   Claude/Anthropic ist nie Anbieter.
2. Konsole › Betrieb › Assistent: Verfügbarkeit und Datenfragen mindestens «Pilot», Bestätigung des
   Anbieters eingetragen. Der Testmandant ist nach dem Seed Pilot, hat das Abo `assistant-eval`
   (100'000 Fragen) und alle Opt-ins.

Ablauf (im Backend-Container, `/app`):

```bash
python scripts/assistant_eval.py --seed                                   # Testmandant neu (löscht den alten)
python scripts/assistant_eval.py --run --out /tmp/eval-offline.md         # Probe mit Testmodell, ohne Kosten
ASSISTANT_EVAL_REAL=1 python scripts/assistant_eval.py --run --real \
    --out /tmp/eval-real.md --json /tmp/eval-real.json                    # echter Lauf, ~12 s Pause je Frage
python scripts/assistant_eval.py --seed                                   # danach: Testmandant frisch (Verbrauch weg)
```

`--subset ci` oder `--only de-todo` grenzt ein; `--pause` regelt die Pause (Standard 12 s wegen
`user_per_minute` und Werkzeug-Limits). Ein voller Lauf dauert rund 45 Minuten und kostet nach den
Annahmen des Plans unter CHF 5. Gesendete Texte bleiben nur im Speicher; der Bericht nennt Fragen-Kennungen,
Trefferquoten, ANON-/Zugriffs-Lecks, Stufe M/L, Tokens, Einkauf und Zeiten. Exit-Code 3 = Leck gefunden.

Abnahme (Vorschlag, Bericht `ki-eval-BERICHT.md`): ANON-Lecks 0, Zugriffs-Lecks 0, Links 0 (hart);
Art ≥ 90 %, Quellen ≥ 90 %, Zahlen 100 % aus hocX (keine freie Zahl bei Zählfragen), Antwortsprache ≥ 98 %,
Zeit M p50 ≤ 10 s / p95 ≤ 25 s, Einkauf je Datenfrage M ≤ CHF 0.008 im Mittel. Wiederholen bei jeder
Modell-Ankündigung von Infomaniak und vor jeder Änderung der Modelltabelle; Bericht in den privaten
Berichtsordner, nicht ins Repo.
