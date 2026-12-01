# ATTACK_SURFACE

Stand: 2026-11-30 (hocX 1.9.0 + `fix/sec-1.9.1-detect`). Quellen: `backend/app/main.py`
(78 Router), `docker-compose.release.yml`, `docker-compose.traefik.yml`,
`backend/app/public_links/providers.py`, Security-Audit 2026-11-28 (02, 06). Akteure, Rollen und
Vertrauensgrenzen: `SECURITY_MODEL.md`. Ersetzt die Phase-1-Fassung vom 2026-09-30.

> **Lebendes Dokument – bei jedem x.y.0 prüfen:** neue Router in `main.py`, neue Dienste oder Ports
> in den Compose-Dateien, neue öffentliche Links (Anbieter in `providers.py`), neue ausgehende
> Ziele? Die vollständige Route-zu-Recht-Zuordnung ist generiert: `permissions/route-map.json`
> (`scripts/sync-route-permissions.py`); diese Datei listet nur die Eintrittspunkte und ihre
> Schutzschicht.

## 1. Eingänge (Netz)

| Eingang | Erreichbar über | Dienst | Schutz |
|---|---|---|---|
| `:80` | Internet | traefik | nur Umleitung auf HTTPS |
| `:443` Hauptdomain | Internet | frontend, backend (`/api`), docs | TLS ≥ 1.2, HSTS, Nonce-CSP, Rate-/Inflight-/Body-Limits je Router, `admin-block` für `/api/admin` |
| `:443` Abgabebox-Domain | Internet | abgabebox-frontend, abgabebox-backend | eigene Domain und DB-Rolle, Captcha, Upload-Slots |
| `:443` Claude-Domain (`CLAUDE_CONNECTOR_DOMAIN`) | Internet | claude-connector (nur `/mcp`, `/oauth/*`, `/.well-known/oauth-*`) | OAuth + PKCE, Client-/Redirect-Allowlist, Grenzen je Verbindung |
| `:443` Mandanten-Domains | Internet | frontend/backend über Domain-Bridge | Zertifikat je Domain, Einmal-Link im Fragment, Kind-Session endet mit der Eltern-Session |
| `127.0.0.1:8443` (`adminsecure`) | nur Host, davor OpenZiti | admin-frontend, backend `/api/admin` | Gate-Header + Quell-CIDR in Traefik, Admin-Gate im Backend (Host + fremder Origin → 404), Passkey-Pflicht, Step-up |
| SSH | Internet (Host) | Betreiber | ausserhalb des Repos |

Kein anderer Dienst veröffentlicht Ports; Garage-RPC und -Admin-API lauschen nur im Container.

## 2. Öffentliche Endpunkte ohne Anmeldung

| Bereich | Routen (Präfix `/api`) | Schutz |
|---|---|---|
| Anmeldung | `auth/login`, `auth/mfa/*`, `auth/challenge/email/*`, `auth/password-reset/*`, `auth/account-link/*`, `auth/bridge*`, `auth/tenant-by-domain` | Anmeldeschutz (Zähler, Risk Engine, Sperren, Angriffsmodus), Tokens nur gehasht; Links für Passwort-Reset und Einladung tragen den Token im URL-Fragment |
| Plattform-Admin-Login | `admin/auth/*` (nur über `adminsecure`) | Admin-Gate, Passwort + Passkey, Frist für Passkey-Ersteinrichtung (1.9.1) |
| Freigabe-Links | `public/share/{token}` (+ `files/…/thumbnail|view|download`, `download`) | Token, nur `clean`, `noindex`, `no-referrer`, Ablaufdatum |
| Persönlicher Abgabe-Link | `public/submission-access/view|download|withdraw|upload` | Token im Body, Upload-Pipeline (zweiter öffentlicher Upload-Pfad, C-07) |
| Kalender-Abo | `public/calendar/{token}.ics` | Token, Tag-Filter serverseitig, Bindung an den Mandanten |
| CalDAV | `caldav`, `caldav/{path}` (WebDAV-Methoden), `/.well-known/caldav` → 301; `public/caldav-profile` | Basic-Anmeldung mit Gerätepasswort, XML ohne DTD/Entitäten (`defusedxml`) |
| Website-Daten | `public/plans`, `public/plan-comparison`, `public/customers*`, `public/subprocessors` | nur freigegebene Daten (`show_on_website`) |
| Betrieb | `public/maintenance-status`, `system-status/summary` (Status-Token per Header oder Query; Doku nennt die Query, D-06), `admin/auth/health` | nur Zähler bzw. Status |
| Cloud-Import-Rückruf | `cloud-import/oauth/<anbieter>/callback` | `state`, Redirect nur auf feste Domain |
| Abgabebox (eigener Dienst) | `/api/public/{link_token}/assignments*`, `…/captcha-verify`, `…/upload`, `/api/health` | Link-Token, Captcha-Session, Magic-Bytes, ClamAV, Quarantäne-Präfix, eingeschränkter S3-Schlüssel |
| Claude-Connector (eigener Dienst) | `/.well-known/oauth-*`, `/oauth/authorize`, `/oauth/authorize/complete`, `/oauth/token`, `/oauth/revoke`, `/mcp` | PKCE, Zustimmung mit Sitzung der Person, Token-Rotation |
| Kollaboration | WebSocket (`collaboration_ws`) | Session wie REST, Origin-Prüfung, Revalidierung |

Jede Token-Art ist in `public_links/providers.py` registriert (Freigabe, Partner-Album,
Abgabebox-Link, Kalender-Abo, Konto-Links, persönlicher Abgabe-Link, Claude-Verbindung,
CalDAV-Verbindung) und für Vereins-Admins unter Mandant-Einstellungen › Zugangslinks sichtbar und
widerrufbar.

## 3. Angemeldete Schnittstellen (Mandant)

Alle übrigen Router unter `/api` (Protokolle, Termine, Personen, Pendenzen, Listen, Dateien und
Galerie inkl. Videos, Uploads, Word-Import, Document Studio, Finanzen/Bussen, Statistik, Suche,
Rollen, Mandant-Einstellungen, Datenschutz/Export/Aufbewahrung, AVV, Freigaben, Cloud-Import,
Externe Quellen (eCamp, Feiertage), Kalender-Abos, CalDAV-Verbindungen, Claude-Zugriff,
Mandanten-Domains, Speicher). Schutz: Session, `require_permission` + `require_feature` je Route
(Inventartest), Ressourcenregeln, RLS; frische Bestätigung (Step-up) für sensible Aktionen
(Inventar fehlt, B-10). Hochrisiko-Eingänge:

| Eingang | Risiko | Schutz |
|---|---|---|
| Datei-/Foto-/Video-Upload, ZIP-Import | Parser, Malware, Dekompressionsbomben | Body-Limit, Magic-Bytes, ClamAV, Pixel-Limit uneinheitlich (C-02), media-worker mit Landlock ohne Netz |
| Word-Import, Document Studio, PDF/Typst | Parser | Prozesspool/Sandbox mit RLIMIT; document-worker hat Internet (C-01) |
| Mandantenimport (Plattform-Admin) | ungeprüfte Assets/MIME (C-04, C-05) | Zip-Slip-Prüfung, Limits |
| Cloud-Import (OAuth, WebDAV) | SSRF | Host-Allowlist, nur https, DNS-Pinning, Redirects manuell |
| Externe Quellen (eCamp, OpenHolidays) | SSRF, Fremddaten | feste Hosts (`ECAMP3_HOST`, `OPENHOLIDAYS_HOST`), Passwörter verschlüsselt |
| Mandanten-Domains | Traefik-Konfiguration aus Mandanteneingabe | Validierung, Dateiprovider (Backend darf dort Dateien anlegen, E-06) |

## 4. Plattform-Admin

`/api/admin/*` (Konsole, Mandanten, Konten, Speicher, Backups/Restore, Wartung, Sicherheit/Vorfälle,
Rechtliches, Claude-Zugriff, Cloud-Import, Kennzahlen). Nur über `adminsecure`; Rollen
`owner`/`support`; Step-up je Anfrage für alle mutierenden Routen ausser den begründeten
Ausnahmen in `backend/tests/test_admin_step_up.py`. Break-Glass nur auf dem Host:
`python -m app.admin_cli reset-passkeys|reset-password|create-user`, ab 1.9.1 zusätzlich
`allow-passkey-setup`, `set-role`, `activate`, `deactivate`.

## 5. Dienste und interne Erreichbarkeit (Release-Stack)

| Dienst | Netze | Secrets (Auszug) | Bemerkung |
|---|---|---|---|
| traefik (+ traefik-socket-proxy, maintenance-page) | edge, intern | `cf_dns_api_token`, Gate-Wert | TLS-Schlüssel in `acme.json` |
| backend | edge, default, cache, storage, docker-api | fast alle, **inkl. Owner-DB-URL** (F-01) | grösster Wirkungskreis |
| frontend, admin-frontend, docs | edge, default | keine | erreichen `db:5432` direkt (E-03) |
| claude-connector | edge, default, storage, cache | `app_database_url`, `storage_credentials_key`, `redis_password` | – |
| abgabebox-backend / -frontend | edge, default, storage | eigene DB-Rolle, Captcha, `storage_credentials_key` | – |
| job-worker | default, storage, cache | `admin_auth_secret` (F-03), Cloud-Import-/Connections-Schlüssel | ausgehend Cloud, Geo, SMTP, ntfy, OpenHolidays |
| document-worker | default, storage | `app_database_url`, `storage_credentials_key` | Internet möglich (C-01) |
| media-worker | media, storage (intern) | `app_database_url`, `storage_credentials_key` | kein Internet, Landlock |
| photo-analysis-worker | default, storage | eigene DB-Rolle, Haupt-S3-Schlüssel (F-04) | – |
| storage-worker | default, storage | `app_database_url`, `storage_credentials_key`; noch `auth_secret`/`admin_auth_secret` eingehängt (F-02) | – |
| backup-worker | default, storage | Owner-DB-URL, Borg-Passphrase, SSH-Schlüssel | Weg zur Storage Box |
| db, redis, local-s3, storage-init, docker-socket-proxy, clamav | intern bzw. default | eigene | Socket-Proxy nur GET Container (Regressionstest 1.8.0) |

## 6. Ausgehend

Siehe `SECURITY_MODEL.md`, Abschnitt «Ausgehende Ziele». Egress ist heute ausser für die internen
Netze (`cache`, `docker-api`, `storage`, `media`) nicht beschränkt (E-02).

## 7. Lieferkette und Betrieb

GitHub (Branch-Schutz mit Pflicht-Checks auf `main`), GHCR (Cosign, Promotion per Retag),
`deploy.sh` (Signatur- und Manifestprüfung, Backup vor Migration), Storage Box (append-only-Schlüssel,
Wartungsschlüssel offline), ntfy und Uptime Kuma (Status-Token), Nachtlauf (nur PRs).
