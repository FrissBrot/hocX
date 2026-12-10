# SECURITY_MODEL

Stand: 2026-11-30 (hocX 1.9.0 und 1.9.1), Grenzen und Rollen nachgeführt am 2026-12-10 (1.14). Quellen:
Security-Audit `security-architecture-2026-11-28` (02-SECURITY-CONTROL-INVENTORY.md,
06-INFRASTRUCTURE-AND-SECRETS.md), `backend/app/main.py` (Router), `docker-compose.release.yml`,
`backend/app/public_links/providers.py`. Ersetzt die Fassung aus dem Audit 2026-09-30.

> **Lebendes Dokument – bei jedem x.y.0 prüfen:** neue Akteure, neue Schnittstellen (Routen,
> Protokolle, öffentliche Links), neue Dienste/Secrets, neue ausgehende Ziele? Änderungen hier und
> in `ATTACK_SURFACE.md` nachführen; offene Punkte gehören ins Fundregister `REGISTER.md`.
> Bekannte Grenzen zu offenen Punkten stehen hier wie im Register nur allgemein (Prüfung in
> `scripts/check-security-claims.py`); Einzelheiten führt der Betreiber privat.

## Akteure

| Akteur | Identität / Nachweis | Reichweite |
|---|---|---|
| **Anonym** | keiner | öffentliche Website, Preis- und Paketkatalog (`/api/public/plans`, `/api/public/plan-comparison`), Unterauftragsbearbeiter, Login-, Reset- und Einladungsseiten, Prüfseite für PDFs, Wartungs-/Statusantworten |
| **Inhaber eines öffentlichen Links** | Token bzw. Slug (registriert in `public_links/providers.py`, sichtbar unter Mandant-Einstellungen › Zugangslinks) | genau die freigegebenen Objekte: Freigabe-Link (Dateien, Album, Partner-Album), Abgabebox-Link, persönlicher Abgabe-Link, Kalender-Abo (Termine/Pendenzen, optional Tag-Filter), Konto-Links (Reset/Einladung, im Fragment) |
| **Abgabebox-Uploader** | Abgabebox-Link + Captcha-Session (Friendly Captcha, in Produktion fail-closed) | Uploads in eine Abgabe; eigene Domain, eigener Dienst, eigene DB-Rolle |
| **Mandantenkonto** | Session-Cookie (`__Host-`, HMAC mit `AUTH_SECRET`, Register `auth_session`), optional/Pflicht zweiter Faktor (TOTP, Passkey, E-Mail-Code risikobasiert) | genau ein Mandant je Session; Rechte aus dem **Berechtigungskatalog** (`permissions/catalog.json`, 31 Berechtigungen) über eine oder mehrere Rollen des Mandanten (Standardrollen `admin`, `writer`, `kassier`, `reader`, eigene Rollen möglich), dazu Abo-Features (`permissions/features.json`) und Ressourcenregeln (`access_service.py`). Geprüft je Request aus der DB, nie aus dem Client |
| **Partner-Mandant** | Mandantenkonto eines anderen Vereins mit akzeptierter Album-Freigabe | lesend auf geteilte Alben, mit `files.manage` Beiträge ins Album (RBAC-Entscheid E-7) |
| **Gerät per CalDAV** (Apple Erinnerungen, DAVx⁵, Thunderbird) | Basic-Anmeldung mit Gerätepasswort je Verbindung (widerrufbar, Zugangslinks) | Pendenzen des Kontos lesen; Abhaken nur, wenn je Verbindung erlaubt und der Verein es nicht sperrt; nie mehr als die eigenen Rechte |
| **Claude-Connector** (MCP, eigener Dienst `claude-connector`) | OAuth 2 mit PKCE, Zustimmung der Person, Refresh-Token-Rotation mit Widerruf bei Wiederverwendung; nur erlaubte Client-IDs/Redirects (`CLAUDE_ALLOWED_*`) | nur lesend, nur freigegebene Bereiche und Filter je Verbindung, Grenzen je Verbindung, Obergrenzen des Vereins, Notschalter im Plattform-Admin |
| **Plattform-Admin** | eigenes Prinzipal (`PlatformAdmin`), eigenes Cookie und Secret (`ADMIN_AUTH_SECRET`), **Passwort + Passkey Pflicht** (RP-ID = Admin-Domain), Step-up je Anfrage (an Methode, Pfad und Body gebunden) | nur über die Admin-Domain: Host-Port `127.0.0.1:8443`, davor **OpenZiti**; **Admin-Gate** (Gate-Header aus Traefik + Host-Prüfung, fremder Origin → 404). Rollen `owner`/`support`; Ersteinrichtung des Passkeys nur innerhalb einer Frist (ab 1.9.1), Break-Glass nur über die Host-CLI `admin_cli` |
| **Betreiber auf dem Host** | Deploy-Benutzer, SSH | `.env`, `.secrets/`, `deploy.sh`, Host-CLIs (`admin_cli`, `auth_security.cli`, `backup.cli`, `maintenance_cli`), Wartungsschlüssel der Storage Box nur offline |
| **Hintergrundjobs** | Prozessart ohne Login-Secrets (job-worker, document-worker, media-worker, storage-worker, backup-worker, photo-analysis-worker) | mandantenübergreifend nur, wo dafür gebaut; mandantenbezogene Aufträge binden den Mandanten (A-04, M8, seit 1.9.1) |
| **Externe Dienste, die hocX aufrufen** | – | Uptime Kuma (Status-Token, nur Zähler), OAuth-Rückrufe der Cloud-Anbieter, Claude (MCP-Client) |

## Laufzeit- und Datenbankrollen

| Rolle | Wer nutzt sie | Rechte |
|---|---|---|
| `hocx` (Owner) | Migration (eigener Einmal-Dienst, seit 1.9.1 nicht mehr im Backend, A-01/F-01), backup-worker | Eigentümer, umgeht RLS |
| `hocx_app` | backend, job-worker, document-worker, media-worker, storage-worker, claude-connector | `NOSUPERUSER NOBYPASSRLS`, RLS über `app.tenant_id`; Start in Produktion bricht ab, wenn die Rolle RLS umgeht (A-02). Ohne gebundenen Mandanten und ohne Systemkontext keine Zeilen (seit 1.14, A-03) |
| `hocx_abgabebox` | abgabebox-backend | strikte Policies über das Link-Token, spaltenweise Grants |
| `hocx_photo_worker` | photo-analysis-worker | nur Job-Tabelle und zwei Spalten von `stored_file` |
| `hocx_geo` | job-worker (Ortsdaten-Import) | nur Zwischenablage + eine `SECURITY DEFINER`-Funktion |
| Garage-Schlüssel | Haupt-Schlüssel (Backend, Worker), nur lesender Schlüssel für den photo-analysis-worker (F-04, seit 1.9.1), eingeschränkter Abgabebox-Schlüssel | Bucket `hocx-main` bzw. `hocx-abgabebox` |

## Assets

- Mandantendaten: Personen, Termine, Protokolle, Pendenzen, Listen, Finanzen/Bussen, Abgaben,
  Anliegen, Document-Studio-Dokumente, Fotos und **Videos** (inkl. Standort, Kamera-Seriennummer),
  Einreichungen aus der Abgabebox.
- Zugangsdaten: Passwort-Hashes, TOTP-Secrets (mit `ADMIN_AUTH_SECRET` verschlüsselt), Passkeys,
  Gerätepasswörter (CalDAV), OAuth-Tokens der Cloud-Verbindungen (`CLOUD_IMPORT_TOKEN_KEY`),
  eCamp-Passwörter (`CONNECTIONS_SECRET_KEY`), Claude-Tokens (nur Hash), Speicherprofil-Zugangsdaten
  (`STORAGE_CREDENTIALS_KEY`), SMTP-Passwort, ntfy- und Status-Token.
- Öffentliche Tokens (siehe Akteure) und eigene **Mandanten-Domains** (Traefik-Dateiprovider,
  Zertifikate).
- Sicherheitsprotokolle: `auth_event`, `audit_log`, `security_incident*`, `system_error_log`,
  `system_health_event`. Für `hocx_app` append-only (D-03, 0143/0370); `audit_log`, `auth_event` und
  `security_incident_activity` zusätzlich in einer Hash-Kette versiegelt (1.14, TM-06, `0950_log_hash_chain`):
  Ändern/Löschen als Eigentümerin fällt auf, Anker im Backup-Manifest und täglich per Mail. Ohne Schutz
  bleiben `security_incident` (bearbeitbar), `system_error_log`, `system_health_event`.
- Backups (Borg, Storage Box) samt Löschjournal; Notfallmappe.
- Lieferkette: signierte Images (Cosign, an `main` gebunden), signiertes Deploy-Manifest.

## Vertrauensgrenzen

```
Internet ─► Traefik :443 ─┬─► frontend (Next.js) ─► backend :8000 ─► db (hocx_app, RLS)
                          ├─► backend /api (inkl. /api/caldav, WebSocket Kollaboration)
                          ├─► claude-connector (/mcp, /oauth/*, /.well-known/oauth-*) ─► db (hocx_app)
                          ├─► abgabebox-frontend ─► abgabebox-backend ─► db (hocx_abgabebox)
                          ├─► Mandanten-Domains (Domain-Bridge, eigene Zertifikate)
                          └─► docs
OpenZiti ─► Host 127.0.0.1:8443 ─► Traefik adminsecure ─► admin-frontend / backend /api/admin (Gate-Header)
Worker (job, document, media, storage, photo-analysis, backup) ─► db, local-s3 (Garage, Netz storage)
backend ─► docker-socket-proxy (nur GET Container, Netz docker-api)
backup-worker ─► Storage Box (SSH, append-only-Schlüssel)
CI (GitHub Actions, Branch-Schutz) ─► GHCR (Cosign) ─► deploy.sh (Signaturprüfung, Digest) ─► Docker Compose
```

Interne Netze ohne Internet: `cache` (Redis), `docker-api`, `storage` (Garage), `media`
(media-worker), dazu getrennte Netze je Dienstgruppe (E-03, seit 1.9.1); Internet nur über eigene Egress-Netze (E-02 teilweise).

## Ausgehende Ziele

| Ziel | Dienst | Zweck |
|---|---|---|
| Let's Encrypt, Cloudflare-API | traefik | Zertifikate (HTTP-01, DNS-01), auch für Mandanten-Domains |
| `api.pwnedpasswords.com` | backend | Leak-Prüfung neuer Passwörter (k-Anonymität) |
| `api.friendlycaptcha.com` | abgabebox-backend | Captcha-Prüfung |
| Microsoft (`login.microsoftonline.com`, `graph.microsoft.com`), Google (`accounts.google.com`, `oauth2.googleapis.com`, `www.googleapis.com`, `photospicker.googleapis.com`), Dropbox (`api.dropboxapi.com`, `content.dropboxapi.com`), WebDAV-Hosts der Nutzer (nur https, SSRF-Schutz) | backend, job-worker | Cloud-Import |
| `app.ecamp3.ch` (`ECAMP3_HOST`) | backend, job-worker | Externe Quelle eCamp |
| `openholidaysapi.org` (`OPENHOLIDAYS_HOST`) | backend, job-worker | Feiertage und Schulferien |
| `download.db-ip.com`, `download.geonames.org`, `data.geo.admin.ch` | job-worker | Länder-Geolocation, Ortsdaten |
| ntfy-Server, SMTP-Server (Konfiguration im Admin-Panel) | backend, job-worker | Alarme, Mails |
| Hetzner Storage Box (SSH :23) | backup-worker | Offsite-Backup |
| externes S3 (nur bei externem Speicherprofil) | Worker | Objektspeicher |
| Mandanten-Domains | backend | Domain-Prüfung |
| freshclam-Spiegel | clamav | Signaturen |

## Security-Invarianten

| # | Invariante | Durchgesetzt durch | Bekannte Grenze |
|---|---|---|---|
| I1 | Rechte je Request aus der DB, nie aus dem Client | `build_current_user`, `require_permission`, `require_feature` | – |
| I2 | Jede Route hat eine Prüfung | `test_route_permission_inventory.py`, `permissions/route-map.json` | Ausnahmen begründet im Inventartest |
| I3 | Zugriff mandantengescoped | `get_by_public_id(..., tenant_id=…)`, RLS als zweite Linie | statische Regel deckt den Altbestand noch nicht vollständig ab (A-07) |
| I4 | Plattform-Admin getrennt | eigenes Prinzipal, Admin-Gate, OpenZiti, Passkey + Step-up | Admin-Sitzungen noch nicht einzeln widerrufbar (B-05) |
| I5 | Öffentliche Links registriert und widerrufbar | `public_links/providers.py`, `test_public_link_registry.py` | – |
| I6 | Fremde und fehlende IDs gleich beantwortet | Konvention + Tests; ab 1.9.1 Alarm bei 403/404-Häufung (`authz_probe`) | weitere Erkennungsregeln geplant (D-01) |
| I7 | Uploads nur `clean` ausgeliefert | Magic-Bytes, ClamAV, `scan_status`, Rescan | – (C-03 bis C-05 seit 1.9.1 umgesetzt) |
| I8 | Parser isoliert | Bilder und Word/PDF-Import nur im parser-worker (1.14: ohne Netz, DB und Secrets, Kindprozesse mit Landlock, seccomp, rlimits; Inventar `check-parser-boundary.py`), document-worker (Sandbox), media-worker (Landlock); document-, media- und photo-analysis-worker ohne Internet (`parser-egress` intern, seit 1.9.1) | einzelne Verarbeitungsschritte laufen noch ausserhalb des abgeschotteten Dienstes (C-06, Rest geplant); mit externem Speicherprofil brauchen die Worker einen Weg nach draussen |
| I9 | Exporte mit Personendaten nur verschlüsselt | `export_crypto.py` | Ausnahmen SECURITY-RULES 4.4 |
| I10 | Secrets nur als Dateien, je Dienst nur die nötigen | `docker-compose.release.yml`, `test_release_config.sh` | – (F-01, F-02 seit 1.9.1 umgesetzt) |
| I11 | Nur signierte Images aus `main` | Cosign-Prüfung in `deploy.sh`, Branch-Schutz | – (SBOM und Provenance seit 1.9.1, G-06) |

## Frühere Fassung

Die Phase-1-Hypothesen des Audits 2026-09-30 (u. a. I3 «stiller No-op») sind abgeschlossen (das
damalige `FINDINGS.md` ist seit 1.14 nur noch in der Git-Historie); offene Punkte aller Audits stehen in
`REGISTER.md`.
