# Fundregister Sicherheit

Stand: 2026-12-10 (Querreview 1.14 und Release-Sperre 1.14 nachgeführt; davor 2026-12-05, hocX 1.12.2 auf `main`, 1.13.0 im Zweig `release/1.13-int`). Zentrales Register aller offenen
und erledigten Feststellungen (Security-Audit 2026-11-28, I-02). Ersetzt `FINDINGS.md` und
`TODO.md` dieses Ordners als Arbeitsliste.

**Pflegeregel:** Bei jedem Release (auch Patch) wird der Status jeder berührten Feststellung
nachgeführt; neue Funde (Review, Nachtlauf, Vorfall, Audit) kommen mit ID und Status hinzu. Kein
Eintrag ohne Status. «umgesetzt» nur mit Beleg (CHANGELOG-Eintrag, Commit auf `main` oder
überprüfbare Einstellung); Einträge «(1.9.1)» belegt der Abschnitt `[1.9.1]` im `CHANGELOG.md`.

**Öffentlich nur allgemein (seit 1.14):** Das Repository ist öffentlich. Einträge, die noch nicht
erledigt sind (offen, geplant, teilweise), nennen nur ein allgemeines Thema und die Zielversion
(P1/P2: x.y, «Betrieb» oder «ohne Termin») - keine Code-Stellen, Dateipfade, Bezeichner oder
Abläufe, die einen Angriff erleichtern. Einzelheiten führt der Betreiber im privaten Register.
Nach der Behebung bekommt der Eintrag die volle Beschreibung mit Beleg.
`scripts/check-security-claims.py` prüft das in der CI.

Status-Werte: «umgesetzt (Version)», «teilweise (Version) – Rest: …», «geplant (Version)»,
«akzeptiert (Begründung)», «offen».

Quellen: Feststellungen und Prioritäten aus
`/docker/audit-reports/security-architecture-2026-11-28/03-GAP-ANALYSIS.md`, Massnahmen M1–M22 /
Q1–Q10 aus `09-ROADMAP.md`, Zielversionen aus dem Versionsplan
`/docker/audit-reports/plans/2026-11-29-versionsplan-sicherheit.md`. Der Versionsplan sah viele
Punkte für 1.8.1 bzw. 1.9.0 vor; 1.8.1 ist nicht erschienen und 1.9.0 enthält keine dieser
Massnahmen. Sie sind mit 1.9.1 umgesetzt (Zweige `fix/sec-1.9.1-*`, zusammengeführt in
`release/1.9.1-int`); Reste stehen als «teilweise» mit Zielversion.

## Übersicht

| Status | Anzahl |
|---|---|
| umgesetzt | 52 |
| teilweise | 16 |
| geplant | 8 |
| akzeptiert | 8 |
| offen | 18 |
| **Summe** | **102** |

Gezählt sind die Tabellen «Register» und «Bedrohungsmodell-Review»; `scripts/check-security-claims.py`
prüft die Zahlen in der CI (die Sicherheitsseite der Website zeigt sie).

## Register (Security-Audit 2026-11-28)

| ID | Prio | Feststellung (kurz) | Massnahme | Status | Version / Plan | Beleg |
|---|---|---|---|---|---|---|
| G-01 | P1 | Kein erzwungenes Gate zwischen Commit und Produktion | Q1 | umgesetzt (GitHub-Einstellung, vor 1.8.0) | – | `gh api repos/…/branches/main/protection` am 2026-11-30: 10 Pflicht-Checks (u. a. `backend-tests`, `e2e-tests`, `security-lint`, `secret-scan`, `dependency-audit`), `enforce_admins`, kein Force-Push |
| A-01 | P2 | Owner-DB-Zugang im Backend-Container | M1 | umgesetzt (1.9.1) | Versionsplan 1.8.1; Arbeit aus `fix/sec-1.8.1-migrations` (34ce62d9, 20d1e789, nicht auf `main`) | CHANGELOG [1.9.1] «Migrationen in einem eigenen Einmal-Dienst»; `scripts/tests/test_release_config.sh`, `app/core/db_role_guard.py` |
| A-02 | P2 | Kein Start-Check, dass die Laufzeit als `hocx_app` läuft | Q4 | umgesetzt (1.6.2) | – | CHANGELOG 1.6.2 «Start-Check der Datenbankrolle (A-02)», c7fbf445 |
| A-03 | P2 | RLS ohne gebundenen Mandanten offen (fail-open) | M8 (Etappen a/b), M15 (c) | umgesetzt (1.14) | Etappen a/b 1.9.1, Messphase 1.12.1, Etappe c 1.14 | Etappen a/b: CHANGELOG [1.9.1] «Ausdrücklicher Systemkontext»; Messphase: `app/core/rls_unscoped_monitor.py` (0701, CHANGELOG 1.12.1); Etappe c «kein Kontext = keine Zeilen»: Migration `backend/alembic/versions/0900_rls_fail_closed.py` (Systemzweig nur `hocx_app`/`hocx_connector` per `session_user`, Schalter `rls_enforcement` nur Eigentümer, `admin_cli rls-mode`, Änderungen per Trigger auditiert, Warnung auf /admin/system; Security-Review 1.14: `app.tenant_id` nur für App/Connector/Foto-Worker, Mandantenzeile nur mit Beziehung, `hocx_tenant_card`, `audit_insert` eingeschränkt), Tests `backend/tests/test_rls_fail_closed.py`, `backend/tests/test_migration_0900_rls_fail_closed.py`, CI `backend-rls` unter enforce, RUNBOOK 37, `changelog.d/rls-fail-closed.md` |
| B-01 | P2 | Admin-API akzeptiert Origin der Hauptdomain | Q5 | umgesetzt (1.6.2) | – | CHANGELOG 1.6.2 (B-01), 4b15ed46 |
| B-02 | P2 | Ersteinrichtung des Passkeys für Admin-Konten noch nicht vollständig abgesichert | Q6, M11 | teilweise (1.6.2, 1.9.1) – Rest: Ersteinrichtung weiter absichern | Rest: 1.16 (verschoben im Release 1.14; davor Versionsplan 1.9.0, M11); verschoben im Release 1.15 | CHANGELOG 1.6.2 (B-02) und [1.9.1] |
| C-01 | P2 | Dokument-Worker ohne Netzabschottung | M2 | umgesetzt (1.9.1) | Versionsplan 1.8.1 | CHANGELOG [1.9.1] «Netze getrennt» (`parser-egress` intern) und «Landlock für den document-worker» |
| C-02 | P2 | Kein einheitliches Pixel-Limit (auch Abgabebox) | M3 | umgesetzt (1.9.1) | Versionsplan 1.8.1 | CHANGELOG [1.9.1] «Einheitliches Pixel-Limit (80 MP)» (`app/core/image_limits.py`, Abgabebox, Foto-Worker) |
| D-01 | P2 | Keine Erkennung von Autorisierungs-/Enumerationsmustern nach der Anmeldung | M10 | teilweise (1.9.1) – Rest: weitere Erkennungsregeln | Rest: 1.16 (verschoben im Release 1.14, Umfang) | CHANGELOG [1.9.1] |
| D-02 | P2 | Alarmkanal nicht selbst überwacht | M7 | umgesetzt (1.9.1) | Versionsplan 1.8.1 | CHANGELOG [1.9.1]: Check `alert_channel` mit Lebenszeichen |
| D-03 | P2 | Sicherheitsprotokolle gegenüber kompromittiertem Backend nicht geschützt | M1, M18 | umgesetzt (1.9.1) | Versionsplan 1.8.1 (M1), 1.9.1 (M18) | CHANGELOG [1.9.1]: Owner-URL nur im Dienst `migrate` (M1), Sicherheitsprotokolle append-only (M18, `0370_security_log_append_only`) |
| D-04 | P2 | Kein Ablauf für bestätigte Kompromittierung | M6 | umgesetzt (1.9.1) | – | RUNBOOK Abschnitt 33, Abschnitt 28 (1.7.0, 8d2f45d2); Trockenübung ist Betreiberaufgabe (33.9) |
| E-02 | P2 | Keine Egress-Beschränkung | M2; Host-Egress-Filter (langfristig) | teilweise (1.9.1) – Rest: Host-Egress-Filter (langfristig) | Rest: 1.16 (verschoben im Release 1.14; Host-Filter ist Betriebsumbau) | CHANGELOG [1.9.1] «Netze getrennt» |
| F-01 | P2 | Backend hält Superuser-URL und alle Rollenpasswörter | M1 | umgesetzt (1.9.1) | Versionsplan 1.8.1 | CHANGELOG [1.9.1] «Migrationen in einem eigenen Einmal-Dienst» |
| F-02 | P2 | storage-/backup-worker mit unnötigen Secrets | Q7 | umgesetzt (1.9.1) | Versionsplan 1.8.1 | CHANGELOG [1.9.1] «`ADMIN_AUTH_SECRET` signiert nur noch Admin-Sitzungen»: Worker ohne Sitzungs-Secrets (`WORKER_SECRETS_PHASE_2` aktiv, `test_release_config.sh`); Rollback über `docker-compose.legacy-secrets.yml` |
| F-03 | P2 | `ADMIN_AUTH_SECRET` zugleich Session- und Datenschlüssel, ohne Rotation | M5 | umgesetzt (1.9.1) | Versionsplan 1.8.1 | CHANGELOG [1.9.1]: `DATA_ENCRYPTION_KEY`, `CAMERA_SERIAL_KEY`, `ADMIN_AUTH_SECRET_PREVIOUS`, `rekey-data` |
| F-04 | P2 | Foto-Worker mit vollem Haupt-S3-Schlüssel | M21 | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1] «Foto-Worker nur lesend auf den Objektspeicher» (`0381_storage_readonly_key`); externe Profile: Nur-Lese-Schlüssel optional mit Warnhinweis |
| G-02 | P2 | `security-lint` ausser Betrieb, nicht bei Push | Q2 | umgesetzt (1.6.2) | – | CHANGELOG 1.6.2 (G-02/G-03), 132c06fa |
| G-03 | P2 | RBAC-/RLS-Audit rot; RLS-Testmodus in keiner CI | Q3, M9 | umgesetzt (1.9.1) | Versionsplan 1.9.0 (M9) | CHANGELOG [1.9.1]: ganze Backend-Suite im RLS-Testmodus im wöchentlichen RBAC-Audit (`.github/workflows/rbac-audit.yml`) |
| G-04 | P2 | Image-Scan rot, Gate nur CRITICAL | M4 | umgesetzt (1.9.1) | Versionsplan 1.8.1 (M4-Rest) | CHANGELOG [1.9.1] «Lieferkette»: Gate HIGH/CRITICAL mit Fix, Laufzeit-Images ohne pip/npm, `.github/trivy-allowlist.json` |
| G-05 | P2 | Kein generisches SAST, Dependabot-Warnungen aus | – (langfristig) | teilweise (1.12.1) – Rest: Sichtung der Funde als Daueraufgabe (Repo-Owner) | Betrieb (Daueraufgabe) | CHANGELOG 1.12.1 |
| H-01 | P2 | RPO/RTO nicht definiert und nicht gemessen | M13 | teilweise (1.9.1) – Rest: Wiederherstellungsdauer anzeigen und in einer Notfallübung messen | Rest: 1.16 (verschoben im Release 1.14; Messung braucht eine Notfallübung); verschoben im Release 1.15 | RUNBOOK 15, CHANGELOG [1.9.1] |
| H-02 | P2 | Notfallmappe ohne Aktualitätskontrolle | M13 | umgesetzt (1.9.1) | Versionsplan 1.9.0 | CHANGELOG [1.9.1] «Notfallmappe» (`0366_recovery_kit`): Bestätigung mit Zeitpunkt/Person, Meldung «veraltet» bei geänderter Schlüsselliste |
| I-01 | P2 | Threat Model und Angriffsfläche veraltet | M14 | umgesetzt (1.9.1) | – | `security-audit/SECURITY_MODEL.md`, `ATTACK_SURFACE.md` (Stand 2026-11-30) |
| I-02 | P2 | Kein zentrales Fundregister | M14 | umgesetzt (1.9.1) | – | diese Datei |
| A-04 | P3 | Keine Regel, welche Jobs den Mandanten binden | M8 | umgesetzt (1.9.1) | Versionsplan 1.9.0 | SECURITY-RULES §1.5 (Systemkontext), Checker `unbound-session` in `scripts/check-security-rules.py` |
| A-05 | P3 | Mandantenbezogene Tabellen ohne RLS, teils undokumentiert | – | teilweise (1.12.1, 1.14) – Rest: Spaltentrennung interner Felder mit A-10 | – | 1.14: `tenant` lesend nur noch eigene und verbundene Organisationen (Policy `tenant_read`, Migration `0900_rls_fail_closed`, A-03), Einladungsvorschau/Logo über die schmale DEFINER-Funktion `hocx_tenant_card`; Migration `0700_rls_inventory_gaps` (audit_log/tenant_charge Lese-Policy, tenant_trust, tenant nur eigene Zeile schreibbar, legacy_ref ohne Rechte); Liste `backend/rls_global_tables.json` |
| A-06 | P3 | Vollständigkeitstest erkennt neue Untertabellen nicht | – | umgesetzt (1.12.1) | – | `backend/tests/test_rls_inventory.py` (Katalog: tenant_id, Untertabelle über Elterntabelle oder begründete Liste; Akzeptanztest mit neuer Tabelle), SECURITY-RULES 2.1 |
| A-07 | P3 | Statische Regel für Datenbankabfragen prüft den Altbestand nicht vollständig | – | offen | nicht im Versionsplan | – |
| A-08 | P3 | RLS-Testmodus nur wöchentlich, 8 Dateien | M9 | umgesetzt (1.12.1) | – | CI-Job `backend-rls` in `ci.yml` (Teilmenge `RLS_PR_TESTS` je PR), ganze Suite weiter wöchentlich (`rbac-audit.yml`, CHANGELOG [1.9.1]) |
| A-10 | P3 | Mandanten-API und Plattform-Admin teilen eine DB-Rolle | M18 (Teil), getrennte Rollen (langfristig) | teilweise (1.9.1) – Rest: getrennte DB-Rolle für den Plattform-Admin (langfristig) | Rest: 1.16 (verschoben im Release 1.14; volle Trennung ist ein grösserer Umbau) | CHANGELOG [1.9.1] (M18) |
| B-03 | P3 | Passkey-Prüfung für Organisationskonten an den Admin-Pfad angleichen | M19 | umgesetzt (1.15) | 1.15 | `app/services/mfa_service.py` (`_take_flow`, `check_passkey_assertion`), `app/services/step_up_service.py`; Test `backend/tests/test_webauthn_hardening.py` |
| B-04 | P3 | Passkey-Prüfung um weitere Prüfpunkte ergänzen | M19 | umgesetzt (1.15) | 1.15 | `app/core/webauthn.py` (`_verify_flags`, `_verify_client_data`, Zählerregel), Migration `1080_passkey_backup_flags`; Test `backend/tests/test_webauthn_hardening.py` |
| B-05 | P3 | Admin-Sitzungen nicht einzeln widerrufbar | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | – |
| B-06 | P3 | Anzeige der Sicherheitseinstellungen weicht ab | Q8 | umgesetzt (1.8.0, 1.9.1) | – | Anzeige: b15337fd (auf `main`, 1.8.0); getrennte Step-up-Vorgangsdauer 2 min: CHANGELOG [1.9.1] |
| B-07 | P3 | «Letzter Owner» ohne Sperre; kein Break-Glass für Rolle/Aktivierung | M11 | umgesetzt (1.9.1) | – | CHANGELOG [1.9.1]: Sperre bei der Prüfung, `admin_cli set-role`, `activate`, `deactivate` |
| B-08 | P3 | Bestätigung im Vorgang für weitere Plattform-Admin-Aktionen | M20 | geplant (1.16) | 1.16 (Entscheid offen); verschoben im Release 1.15 | – |
| B-09 | P3 | Import-Ablauf der Plattform-Verwaltung enger binden | – | geplant (1.16) | 1.16; verschoben im Release 1.15 | – |
| B-10 | P3 | Mandanten-Step-up ohne Inventar | M20 | teilweise (1.13.0) – Rest: Inventartest für Mandanten-Routen, Entscheid zu Konto löschen, Aufbewahrung und Datenschutz-Einstellungen | 1.16 – in 1.14 nicht umgesetzt (Querreview 10.12.2026); verschoben im Release 1.15 | Bestätigung im Vorgang für Faktoren, Login-Adressen (auch fremder Konten), Export, Claude und Abschwächen der Sicherheitsregeln: `app/auth_security/action_confirm.py`, `tests/test_action_confirm.py`, `tests/test_passkey_policy.py` |
| C-03 | P3 | Document-Studio-Assets ohne Scan-Status/Rescan | M12 | umgesetzt (1.9.1) | Versionsplan 1.9.0 | CHANGELOG [1.9.1] «Scan-Status und Dateityp auf allen Eingangswegen» |
| C-04 | P3 | Inline-Auslieferung mit ungeprüftem Import-MIME | M12 | umgesetzt (1.9.1) | Versionsplan 1.9.0 | CHANGELOG [1.9.1] «Scan-Status und Dateityp auf allen Eingangswegen» (feste Inline-Typenliste) |
| C-05 | P3 | Mandantenimport ungeprüft; `pending`-Abgabebox-Dateien gesperrt | M12 | umgesetzt (1.9.1) | Versionsplan 1.9.0 | CHANGELOG [1.9.1] «Scan-Status und Dateityp auf allen Eingangswegen» (Mandantenimport, Nachscan Abgabebox) |
| C-06 | P3 | Bild-/Video-/Word-Parser ausserhalb der Sandbox | Parser-Dienst (1.14) | teilweise (1.14) – Rest: einzelne Verarbeitungsschritte für Dateien laufen noch ausserhalb des abgeschotteten Dienstes; Härtung des Dienstes ausbauen | Rest: 1.16 (verschoben im Release 1.14; Ausbau nach dem Parser-Dienst aus 1.14); verschoben im Release 1.15 | `backend/app/parser/` (Dienst `parser-worker`: `network_mode: none`, ohne DB/Secrets, Kindprozesse mit Landlock, seccomp, rlimits), `backend/tests/test_parser_service.py`, Inventar `scripts/check-parser-boundary.py` (CI) + `backend/tests/test_parser_boundary.py`, `scripts/tests/test_release_config.sh`, `changelog.d/parser-sandbox.md`; Querreview 1.14: Dokumente der Dateiablage (PDF/DOCX/ODT/RTF/XLSX, Vorschau, Volltext, OCR) öffnet weiter der `document-worker` mit Datenbankzugang (ohne Internet, Landlock), XLSX-Import im Backend-Kindprozess - Sicherheitsseite DAT-U5/DAT-LIM-PARSER entsprechend präzisiert; Smoke-Check des Parser-Dienstes im Deploy Pflicht (`deploy.sh` `run_smoke_checks`), Socket-Gruppe für Abgabebox und Foto-Worker in Release- und Dev-Compose; 1.15: `RLIMIT_AS` je Kindprozess aus dem Container-Limit abgeleitet (nie mehr über dem Limit), Speicherbudget nach Dekodier-Bedarf (`backend/app/parser/memory.py`, `backend/tests/test_parser_memory.py`) |
| C-07 | P3 | Persönlicher Abgabe-Link: Abgabebox weiter härten | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | – |
| C-08 | P3 | Staging-Ordner ohne altersbasiertes Aufräumen | – | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1]: Staging-Ordner nach 24 h geleert |
| D-05 | P3 | Step-up-Fehlversuche (Mandant) ohne Alarm | M10 | umgesetzt (1.9.1) | – | CHANGELOG [1.9.1]: Regel `stepup_failures` |
| D-06 | P3 | Übergabe des Status-Tokens vereinheitlichen | – | teilweise (1.9.1) – Rest: Oberfläche nachführen | nicht im Versionsplan | CHANGELOG [1.9.1], RUNBOOK 12 |
| E-03 | P3 | Flaches Netz `default` | M16 | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1] «Netze getrennt»; RUNBOOK Abschnitt 32 |
| E-04 | P3 | `db`/`redis` ohne `no-new-privileges` usw. | M17 | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1] «Container gehärtet» |
| E-05 | P3 | `pids_limit` nur an drei Workern | M17 | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1] «Container gehärtet» (`pids_limit` je Dienst) |
| E-06 | P3 | Backend kann Traefik-Dateiprovider-Dateien anlegen | – | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1]: Check `traefik_files` im Systemstatus (kritisch, ntfy) |
| F-05 | P3 | Rotationsverfahren nur für drei Secrets | M6, M5 | teilweise (1.9.1) – Rest: Übergangsschlüssel für weitere Secrets, Rotationen auf dem Test-Host üben | Rest: 1.16 (verschoben im Release 1.14; Rotationen werden auf dem Test-Host geübt) | CHANGELOG [1.9.1], RUNBOOK 31 |
| G-06 | P3 | Kein SBOM/Provenance, Promotion prüft Signatur nicht | M22 | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1]: SBOM/Provenance, cosign-signierte SBOM, Prüfung vor Promotion und in `deploy.sh` |
| G-07 | P3 | Python-Abhängigkeiten ohne Hashes | M22 | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1]: Lockdateien mit Hashes (`scripts/lock-python-deps.sh`) |
| G-08 | P3 | Härtung der GitHub-Einstellungen | Q1 (Teil) | teilweise (GitHub-Einstellung) – Rest: weitere Einstellungen härten (Repo-Owner) | nicht im Versionsplan | Branch-Schutz wie G-01 |
| G-09 | P3 | Testnachweis an Token statt Test-Host gebunden | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | – |
| H-03 | P3 | Aufräumen am Sicherungsziel kann böswillige Löschungen endgültig machen | – | offen | nicht im Versionsplan | – |
| H-04 | P3 | Weg «neuer Server» nicht geübt | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | – |
| I-03 | P3 | Review ist Konvention, nicht nachweisbar | – | offen | nicht im Versionsplan | Branch-Schutz verlangt Checks, keine Review-Pflicht nachgewiesen |
| I-04 | P3 | Kein Meldeweg für Schwachstellen | Q10 | umgesetzt (1.8.0, GitHub-Einstellung) | – | `SECURITY.md`, 2e3be849; `gh api …/private-vulnerability-reporting` am 2026-12-05: `enabled: true`; Sicherheitsseite /security und `/.well-known/security.txt` verweisen darauf (1.13.0) |
| I-05 | P3 | Lokale Leitplanken opt-in | – | offen | nicht im Versionsplan | – |
| X-01 | P3 | Passwort-Hashing auf ein neueres Verfahren umstellen | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | – |
| X-02 | P3 | Fehlermeldungen geben teils interne Texte an den Client weiter | – | geplant (später) | 1.16 (verschoben im Release 1.14); verschoben im Release 1.15 | – |
| X-03 | P3 | Strenge der Eingabeschemata nicht flächendeckend | – | offen | nicht im Versionsplan | – |
| A-09 | VERIFY | Nachweis für Datenbankfunktionen mit erweiterten Rechten fehlt | – | offen | nicht im Versionsplan | – |
| C-11 | VERIFY | Laufzeitwirksamkeit der Upload-Kontrollen nicht geprüft | – | offen | nicht im Versionsplan | – |
| H-08 | P2 | Server und alle Sicherungen hängen an einem Anbieterkonto (Bedrohungsmodell-Review 2026-12-04) | Sicherungen an mehrere unabhängige Ziele | teilweise (1.14) – Rest: zweites Ziel tatsächlich in Betrieb nehmen und einmal daraus wiederherstellen (Betreiber, RUNBOOK 46); Zieltyp S3 mit Object Lock und Umzug alter Sicherungspunkte in der App (frühestens 1.15) | Plan «Backups an mehrere Orte» (4.12.2026), Konto-Härtung RUNBOOK 41 | 1.14: bis zu drei Borg-Ziele über SSH (`app/backup/config.py` `load_targets`, Migration `0920_backup_targets`), Läufe/Status/Prüfungen/Restore je Ziel, Fehler eines Ziels isoliert, «unveränderliche» Ziele ohne Retention, Ziele nur serverseitig (`deploy.sh --add-backup-target`), Admin-Alarm `backup_targets_changed`; Tests `tests/test_backup_targets.py`; Querreview 1.14 (Funde 4, 8): Restore auf neuem Server bereitet die übrigen Ziele vor (`scripts/lib/restore_from_backup.sh` `restore_prepare_other_targets`), Pfade aller Ziele aus der Notfallmappe nie übernommen (`scripts/lib/recovery_kit.sh`), `--add-backup-target` startet das Image erst nach Signaturprüfung und mit `--pull never` (`backup_target_verified_image`); Tests `scripts/tests/test_recovery_kit.sh`, `scripts/tests/test_backup_targets.sh` |
| H-05 | VERIFY | Widersprüchliche Offsite-Doku; Borg in Produktion nicht belegt | – | offen – Rest: Borg-Lauf in Produktion belegen (Betreiber) | nicht im Versionsplan | RUNBOOK Abschnitt 10 seit 1.13.0 präzisiert (Hinweis gilt nur ohne Borg, Abschnitt 15); Sicherheitsseite nennt das Ziel nur als «vorgesehen» und führt den fehlenden Nachweis als Grenze; 1.14: weitere Ziele (H-08) zeigen Zustand und Prüfungen je Ziel im Adminportal - der Nachweis eines Borg-Laufs in Produktion bleibt Betrieb |
| I-06 | VERIFY | Nachtlauf im Repo nicht beschrieben | – | offen | nicht im Versionsplan | – |
| X-05 | VERIFY | S3-Endpunktprüfung lässt private Netze zu | – | akzeptiert (Eingabe nur durch Plattform-Admins über den privaten Admin-Zugang; private Netze für eigene Speicher sind gewollt) | – | – |
| C-09 | INFO | Verschlüsselte Container für ClamAV nicht prüfbar | – | akzeptiert (systembedingte Grenze jedes Scanners; solche Dateien werden nie inline ausgeliefert und nur im document-worker geöffnet) | – | 03-GAP-ANALYSIS C-09 |
| C-10 | INFO | Container-Subtyp nicht geprüft | – | akzeptiert (bewusster, im Code dokumentierter Entscheid; Folge nur falscher Typ beim Download) | – | 03-GAP-ANALYSIS C-10 |
| D-07 | INFO | Vorfälle überdauern ihre Belege | – | akzeptiert (kurze Frist für `auth_event` datenschutzrechtlich begründet; Belege für Verletzungen nach RUNBOOK 28.3/33.3 sichern, Kennzeichen «Datenschutzverletzung» hält Vorfälle 730 Tage) | – | CHANGELOG 1.7.0 (LEG-005/LOG-001) |
| E-01 | INFO | Socket-Proxys: Vermutung Lesezugriff widerlegt | Q9 | umgesetzt (1.8.0) | – | Regressionstest 0cef901d (auf `main`) |
| E-07 | INFO | Fehlende Healthchecks, `/tmp` ohne `noexec` | M17 | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1] «Container gehärtet» (Healthchecks Traefik/Socket-Proxys, `/tmp` `noexec`) |
| E-08 | INFO | HSTS uneinheitlich, `preload` auch für Mandanten-Domains | – | umgesetzt (1.9.1) | Versionsplan 1.9.1 | CHANGELOG [1.9.1]: HSTS nur in Traefik, Entscheid in `infra/traefik/dynamic/security.yml` |
| F-06 | INFO | Secret-Dateien 0644, doppelte Ablage | M5 | umgesetzt (1.9.1) | Versionsplan 1.8.1 («F-06 Secret-Dateirechte») | CHANGELOG [1.9.1]: `deploy.sh` prüft `.secrets/` (0700, Besitzer, keine Symlinks) |
| F-07 | INFO | Tote `REDIS_URL` im backup-worker | Q7 | umgesetzt (1.6.2) | – | CHANGELOG 1.6.2 (F-02, F-07), 5b37789a |
| G-10 | INFO | Pflegehinweise Workflows | – | offen | nicht im Versionsplan | – |
| H-06 | INFO | Voll-Restore verliert Anmeldeereignisse/Vorfälle seit dem Punkt | M6 | umgesetzt (1.9.1) | – | RUNBOOK 33.3: alte DB `hocx_pre_restore_<zeit>` erst nach Auswertung entfernen (CHANGELOG [1.9.1]) |
| H-07 | INFO | Vertraulichkeit der Backups hängt am Produktivserver | – | akzeptiert (bei einem selbst sichernden System unvermeidbar und dokumentiert; Vorgehen bei Abfluss in RUNBOOK 33.4 D) | – | `docs-site/docs/technik/backup/sicherheit.md` |
| X-04 | INFO | CSP `style-src 'unsafe-inline'`; Permissions-Policy nur am Edge | – | akzeptiert (bewusst, begründet in `frontend/lib/csp.ts`) | – | 03-GAP-ANALYSIS X-04 |
| BG-01 | P2 | Fehler des Foto-Analyse-Dienstes erschienen nicht im Fehlerprotokoll der Plattform-Administration (Altfund Audit 2026-09-30) | Backend überträgt fehlgeschlagene Aufträge ins Fehlerprotokoll | umgesetzt (1.14) | – | `app/services/file_service.py` (`report_failed_analysis_jobs`, im durchgehenden Job `photo_quality_backfill`), `tests/test_photo_analysis_auto_queue.py`, `changelog.d/fix-fotoanalyse-fehlerprotokoll.md` |
| WS-01 | P3 | WebSocket der Live-Bearbeitung akzeptierte als Origin die App-Domains aller Organisationen (Altfund Audit 2026-09-30) | Origin nur Hauptdomain und gebuchte, aktive Domains der eigenen Organisation | umgesetzt (1.14) | – | `app/api/routes/collaboration_ws.py` (`_origin_allowed_for_tenant`), `tests/test_collaboration_ws.py`, `changelog.d/sicherheit-live-bearbeitung-domains.md` |
| PUB-01 | INFO | Virenscanner-Status nannte Lesern der Abgaben die ClamAV-Version (Altfund Audit 2026-09-30) | Nur online/offline ausgeben | umgesetzt (1.14) | – | `app/api/routes/submission_assignments.py` (`get_clamav_status`), `tests/test_clamav_status_route.py`, `changelog.d/sicherheit-virenscanner-status.md` |

## Bedrohungsmodell-Review 2026-12-04 (TM-)

Quelle: Bedrohungsmodell-Review vom 04.12.2026 (Szenarien Phishing-Proxy, gekapertes Postfach,
Plattform-Admin, Lieferkette, Server-Härtung …). Umsetzung 1.12.1 und 1.13.0 (CHANGELOG
[Unveröffentlicht] «Sicherheit», RUNBOOK 39 und 42).

| ID | Prio | Feststellung (kurz) | Massnahme | Status | Version / Plan | Beleg |
|---|---|---|---|---|---|---|
| TM-01 | P1 | Kein phishing-resistenter Faktor erzwingbar | Passkey-Pflicht je Organisation und Rolle; ab 1.15 fest für Verwaltungsrechte | umgesetzt (1.13.0, 1.15) | – | `app/core/passkey_policy.py` (`rule_requires_passkey`), `tests/test_passkey_policy.py`, `tests/test_passkey_admin_rule.py`; Notweg `app/services/passkey_reset_service.py`, `tests/test_passkey_reset_paths.py`; RUNBOOK 42, 50 |
| TM-02 | P1 | Frische (abgephishte) Sitzung erfüllt den Step-up automatisch | Faktor-Bestätigung im Vorgang, an die Anfrage gebunden | umgesetzt (1.13.0) | – | `app/auth_security/action_confirm.py`, `tests/test_action_confirm.py` |
| TM-03 | P1 | Kontoübernahme über das Postfach weiter erschweren | Veto-Link, Haltefrist, Sperrfrist nach Reset | akzeptiert (Betreiberentscheid 2026-12-10 für 1.14: Kontowiederherstellung per E-Mail ist branchenüblich, Konten mit zweitem Faktor bzw. Passkey bleiben durch diesen geschützt; mit der Passkey-Pflicht in 1.15 sind alle Konten mit Rechten abgedeckt) – umgesetzt in 1.13.0: Veto-Link, Haltefrist, Sperrfrist nach Reset; Rest 1.15: Benachrichtigung und Wartefrist nach einem Reset | 1.13.0, Rest 1.15 | `tests/test_email_change_hold.py`, Migration `0801`, RUNBOOK 42 |
| TM-04 | P1 | Schutzeinträge der Mail-Domain (DNS) unvollständig | DNS-Einträge setzen | akzeptiert (Betreiberentscheid 2026-12-10 für 1.14: Grundschutz der Mail-Domain gesetzt und geprüft; Verschärfung schrittweise nach Auswertung der Berichte im Betrieb; seit 1.15 tägliche Prüfung der Einträge im Systemmonitor mit Alarm) | 1.14 (Betrieb), 1.15 (Überwachung) | RUNBOOK 40, `backend/app/services/mail_domain_check.py` |
| TM-05 | P2 | Plattform-Admin: zerstörerische Aktionen ohne Meldung, Frist oder Vier-Augen | Admin-Alarm, Löschfrist, Vier-Augen | teilweise (1.12.1, 1.13.0) – Rest: Vier-Augen-Prinzip | Rest: 1.16 (verschoben im Release 1.14; folgt mit den Rollen für Plattform-Admins) | CHANGELOG 1.12.1 und 1.13.0 |
| TM-06 | P2 | Sicherheitsprotokolle ohne Hash-Kette und laufende Offsite-Kopie | Hash-Kette, externer Anker | teilweise (1.14) – Rest: laufende Kopie der Protokolle ausserhalb des Servers und Signatur der Siegel; Altbestand nur ab dem Update nachweisbar | Rest: 1.16 (verschoben im Release 1.14; Hash-Kette mit 1.14 umgesetzt); verschoben im Release 1.15 | Migration `0950_log_hash_chain`, Prüfung in Stapeln mit gemerktem Fortschritt `1010_log_chain_verify_batches` (Querreview 1.14, Fund 3), `app/services/log_chain_service.py`, `tests/test_log_chain.py`, Systemstatus `log_chain`, RUNBOOK «Hash-Kette» |
| TM-07 | P2 | Erkennung ungewöhnlicher Datenabflüsse ausbauen | Erkennungsregel | offen | ohne Termin | – |
| TM-08 | P2 | Härtung der GitHub-Einstellungen (Freigaben, Rechte) | GitHub-Einstellungen | offen | Betrieb (ergänzt G-08, I-03) | – |
| TM-09 | P2 | Host-Härtung nicht dokumentiert und nicht überprüfbar | Host-Baseline im RUNBOOK | offen | Betrieb | – |
| TM-10 | P3 | Umgang mit Zugangsschlüsseln für Drittsysteme verbessern | Laufzeit, Umfang, Widerruf | offen | – | – |
| TM-11 | P3 | Zusätzliche Schutz-Header für ausgelieferte Dateien | Antwort-Header | offen | – | – |
| TM-12 | P3 | Freigabe-Links zusätzlich geschützt speichern | Speicherung härten | offen | – | – |
| TM-13 | INFO | Sicherheitsmodell um neue Angreiferfähigkeiten ergänzen | Modell ergänzen | offen | – | – |
| TM-14 | P2 | Neuer Faktor aus frischer Sitzung als Persistenz (auch Passkey-Einrichtung nach Fristablauf) | Abkühlung und «Das war ich nicht» für jeden weiteren Faktor | umgesetzt (1.13.0) | – | `tests/test_factor_veto.py`, Migration `0802_factor_veto`, `AUTH_NEW_FACTOR_COOLDOWN_HOURS` |
| TM-15 | P3 | Vertrauensgrenze bei der Übernahme der Client-Adresse nachschärfen (Härtung, Security-Review 1.13) | Härtung | offen | – | – |
| TM-16 | P2 | Verwaltung konnte die Login-Adresse eines anderen Kontos ohne Bestätigung im Vorgang ändern (nur Zeitfenster); danach «Passwort vergessen» an die neue Adresse | Bestätigung im Vorgang auf allen Wegen (`/users`, `/participants`, hitobito-Übernahme); Hinweis mit «Das war ich nicht» an die bisherige Adresse und Haltefrist wie beim eigenen Wechsel | umgesetzt (1.13.0) | – | `app/api/routes/users.py` (`_changes_foreign_login_email`), `tests/test_action_confirm.py` (`test_foreign_login_email_change_needs_confirmation_on_every_path`), `tests/test_email_change_hold.py` |
| TM-17 | P3 | Sitzungen nicht kryptografisch an das Gerät gebunden (gestohlenes Cookie) | Gerätegebundene Sitzungen (DBSC) und kurzlebige Cookies | teilweise (1.14) – Rest: Bindung nach der Messphase erzwingen (Betreiberentscheid); weitere Browser und Zugänge | Rest: 1.16 (Messphase in 1.14, Erzwingen nach Betreiberentscheid); verschoben im Release 1.15 | `app/auth_security/dbsc.py`, Migration `0910_dbsc_session_binding`, `tests/test_dbsc.py`, Systemstatus `session_binding`, RUNBOOK «Gerätegebundene Sitzungen» |

## Nachtlauf- und Review-Funde 1.9.1

| ID | Prio | Feststellung (kurz) | Status | Beleg |
|---|---|---|---|---|
| NL-2026-11-29-domain | P3 | Domain-/Mandanten-Routen unterscheiden fremd (403) und unbekannt (404) | umgesetzt (1.9.1) | CHANGELOG [1.9.1] «Kein Existenz-Orakel» |
| NL-2026-11-29-passkey | P3 | Passkey-Duplikat in Mandanten-Session ergibt 500 | umgesetzt (1.9.1) | CHANGELOG [1.9.1] «Kein Existenz-Orakel» (409) |
| NL-2026-12-01-caldav-nul | P3 | NUL im CalDAV-Basic-Header ergibt wiederholbaren 500 ohne Anmeldung | umgesetzt (1.9.1) | `tests/test_caldav_basic_auth_nul.py` |
| NL-2026-12-01-json-tiefe | P3 | Tief verschachteltes JSON ergibt 500 auf jeder JSON-Route (vor Rate-Limit) | umgesetzt (1.9.1) | `tests/test_deeply_nested_json_body.py` |
| NL-2026-12-01-caldav-eingaben | INFO | CalDAV: DUE im Jahr 9999 und kaputte Multiget-URL ergeben 500 | umgesetzt (1.9.1) | `tests/test_caldav_input_edge_cases.py` |
| NL-anmeldung-zeit | P3 | Konto-Orakel über die Antwortzeit der Passwortprüfung (Alt-Hashes, fester Dummy-Hash) | umgesetzt (1.9.1); Härtung «Re-Hash beim Login» offen | CHANGELOG [1.9.1] «Anmeldung verrät nicht, ob es ein Konto gibt» |

## Review-Funde 1.15

| ID | Prio | Feststellung (kurz) | Status | Beleg |
|---|---|---|---|---|
| F-153 | P3 | Das Recht «Entwürfe ansehen» öffnete auch Ablage-Dokumente und Fotos ohne Protokollbezug (Abweichung von der Rechte-Dokumentation) | umgesetzt (1.15) | `backend/app/services/access_service.py` (`_ensure_role_can_read_stored_file`: Ablage nur mit `files.read`, Fotos nur mit `photos.read`), `backend/tests/test_reading_circles.py` (`test_read_drafts_alone_does_not_open_storage_files`), CHANGELOG [1.15.0] |
| K2-R1 | P3 | Offene Pendenzen eines Vorgängerprotokolls wurden auch in ein Folgeprotokoll mit anderem Lesekreis bzw. tieferer Klassifizierung übernommen | umgesetzt (1.15) | `backend/app/services/protocol_service.py` (`_carry_over_filter`: nur gleicher Lesekreis und Stufe nicht höher als die des neuen Protokolls), `backend/tests/test_protocol_classification.py` (`test_carry_over_needs_same_circle_and_level`) |
| K2-R2 | P3 | Kommende Sitzungen mit Lesekreis zeigten zugeordneten Personen ausserhalb des Kreises Titel und Anwesenheit | umgesetzt (1.15) | `backend/app/api/routes/protocols.py` (`_sessions_for`: nicht lesbare Sitzungen nur als neutraler Termin), `backend/tests/test_protocol_classification.py` (`test_upcoming_sessions_neutral_outside_level`) |
| K2-R3 | P3 | Offene Anliegen einer Sitzungsvorlage mit Lesekreis waren für zugeordnete Personen ausserhalb des Kreises sichtbar | umgesetzt (1.15) | `backend/app/services/access_service.py` (`_open_agenda_template_allows`), `backend/tests/test_protocol_classification.py` (`test_open_agenda_items_of_circle_template_hidden_outside`) |
| R-14 | P3 | Freigabe-Links prüften die Stufe ihrer Inhalte nur beim Anlegen | umgesetzt (1.15) | `backend/app/services/share_link_service.py` (`ensure_shareable_files`, `file_ids_for_link`, `link_contains_file`, `resolve_active`: Kanal `share` bis «intern», je Abruf), `backend/tests/test_classification_hard_limits.py`, Inventar `backend/tests/test_public_exit_classification.py`, CHANGELOG [1.15.0] |
| R-17 | P3 | Vorschauen und Datei-Inhalte bis zu sieben Tage ungeprüft im Browser-Cache | umgesetzt (1.15) | `backend/app/core/http_cache.py` (`private, no-cache` mit ETag, 304 erst nach der Rechteprüfung), `backend/tests/test_public_exit_classification.py` (`test_file_routes_no_longer_cache_previews_for_days`), CHANGELOG [1.15.0] |
| K3-O1 | P3 | Entzug des Leserechts wirkt bei laufender gemeinsamer Bearbeitung eines Protokolls erst verzögert | geplant (1.16) | – |
| K3-O2 | P3 | Neutrale Anzeige von Sitzungsterminen ausserhalb der Stufe noch nicht vollständig | geplant (1.16) | – |
| K4-O1 | P3 | Stufenprüfung für weitere Freigabewege folgt, sobald dort Stufen setzbar sind | umgesetzt (1.16) | Abgabe-Links: `abgabebox-backend/app/repository.py` (`_shareable`) und Datenbank-Policy `backend/alembic/versions/1180_abgabebox_classification.py`; persönliche Abgabe-Links: `backend/app/services/submission_access_service.py` (`assignment_shareable`, `shareable_file_ids`); Partner-Alben: `backend/app/services/photo_album_share_service.py` (`partner_level_ok`), `backend/app/services/file_classification.py` (`file_allows`); Tests `backend/tests/test_file_classification.py`, Inventar `backend/tests/test_public_exit_classification.py` |
| P4-O1 | P3 | Zusätzliche Bestätigung für weitere Finanzaktionen | geplant (1.16) | – |

## Review-Funde 1.16

| ID | Prio | Feststellung (kurz) | Status | Beleg |
|---|---|---|---|---|
| L1-R1 | P2 | Kreise aus Listen: Umbenennen eines Gruppen-Kreises auf den Namen eines anderen Kreises bzw. über Termintitel oder Position ohne Listen-Schutz | umgesetzt (1.16) | `backend/app/services/circle_source_service.py` (`_check_actor`: `circle_name_collision`; Bezeichnung nur Text, stabiler Ersatzname), `backend/tests/test_circle_sources.py` (`test_group_list_creates_renames_and_archives_circles`, `test_set_without_label_gets_stable_name_and_event_label_is_refused`) |
| L1-R2 | P2 | Aufräumen «Listen ganz löschen» scheiterte an gebundenen Listen | umgesetzt (1.16) | `backend/app/services/tenant_cleanup_service.py` (`release_all_for_cleanup`), `backend/tests/test_circle_sources.py` (`test_cleanup_of_lists_releases_bindings`) |
| L1-R3 | P3 | Schutzprüfung verriet über die Anzahl, wer von Hand Mitglied eines Listen-Kreises ist | umgesetzt (1.16) | `backend/app/services/circle_source_service.py` (`_diffs(for_guard=True)`), `backend/tests/test_circle_sources.py` (`test_guard_does_not_reveal_manual_members_and_errors_carry_no_counts`) |
| L1-O1 | P3 | Zusätzliche Begrenzung von Änderungen an Lesekreisen über Listen | geplant (1.17) | – |
| K6-R1 | P1 | Vertrauliche Termine: Inhalte gelangten über Blöcke «pro Termin», Block aus Termin und Feldabgleich in Protokolle tieferer Stufe | umgesetzt (1.16) | `backend/app/services/event_visibility.py` (`event_level_cap_for_protocol`), `backend/app/services/protocol_service.py` (`_event_repeat_contexts`), `backend/app/api/routes/protocol_elements.py`, `backend/app/services/block_field_sync.py`, `backend/app/documents/providers/protocol.py` (`_linked_event`); Test `backend/tests/test_event_classification.py` (`test_block_field_sync_never_writes_a_confidential_event`) |
| K6-R2 | P1 | Vertrauliche Termine: Titel als Fälligkeit von Pendenzen (App, PDF, Kalender, Claude) | umgesetzt (1.16) | `backend/app/services/event_visibility.py` (`shown_title_expr`), `backend/app/repositories/protocol_todo_repository.py`, `backend/app/documents/repository.py`; Test `test_shown_title_hides_confidential_titles_on_todo_due_labels` |
| K6-R3 | P2 | Vertrauliche Termine: Titel in Fotosuche, Import-Zuordnung und Abgleich externer Quellen; Tag umbenennen zählte und änderte verborgene Termine | umgesetzt (1.16) | Migration `backend/alembic/versions/1220_event_classification.py` (Suchtext und Trigger), `backend/app/services/import_matching.py`, `backend/app/services/word_import_service.py`, `backend/app/services/connections/hitobito/events.py`, `backend/app/api/routes/events.py` (`rename_tag`); Tests `test_photo_search_text_drops_confidential_event_titles`, `test_rename_tag_counts_and_changes_only_visible_events` |
| K6-R4 | P3 | Vertrauliche Termine: gespeicherte Postfach-Einträge behielten nach dem Hochstufen den Titel | umgesetzt (1.16) | `backend/app/api/routes/events.py` (`put_event_classification`); Test `test_raising_an_event_neutralizes_stored_inbox_copies` |
| K6-O1 | P3 | Stufenprüfung für weitere, seltene Terminbezüge vervollständigen | umgesetzt (1.16) | `backend/app/services/protocol_service.py` (`create_from_template`), `backend/app/services/list_service.py` (`_normalize_values`), `backend/app/services/storage_usage_history_service.py` (`_visible_title`), `backend/app/services/event_table_format.py` (`org_examples`), `backend/app/services/task_package_service.py` (`event_tag_summary`); Tests `backend/tests/test_notification_classification.py` (`test_protocol_from_a_confidential_event_answers_like_an_unknown_event`, `test_list_value_with_a_confidential_event_answers_like_an_unknown_event`, `test_storage_history_names_no_confidential_contexts`) |
| K7-R1 | P2 | Mails und Postfach zu Pendenzen, Bussen und Abgaben nannten Inhalte vertraulicher Protokolle und Aufträge; gespeicherte Postfach-Kopien behielten sie nach dem Hochstufen | umgesetzt (1.16) | `backend/app/services/notification_classification.py` (eine Regel, Inventar aller Mitteilungsarten), `backend/app/notifications/dispatch.py`, `backend/app/notifications/inbox.py`, `backend/app/api/routes/inbox.py`; Tests `backend/tests/test_notification_classification.py` |
| K7-R2 | P3 | Fotosuche fand sichtbare Fotos über Titel vertraulicher Protokolle, Aufträge und Alben | umgesetzt (1.16) | Migration `backend/alembic/versions/1230_classified_search.py`; Tests `test_photo_search_text_drops_confidential_protocol_titles`, `test_photo_search_text_drops_confidential_album_and_assignment_titles` |
| K7-O1 | P3 | Öffentliche Echtheitsprüfung zeigte bei vertraulichen Dokumenten Titel, Status und Version | umgesetzt (1.16) | Migration `backend/alembic/versions/1240_classification_protection.py` (`document_registry.classification`, View und Prüffunktionen nur «echt»), `abgabebox-frontend/components/verify-check.tsx`; Tests `backend/tests/test_classification_protection.py` (`test_verify_confirms_only_authenticity_for_confidential_documents`), `abgabebox-backend/tests/test_verify.py` (`test_confidential_document_is_confirmed_without_details`) |
| K8-R1 | P2 | Verschlüsselte Downloads: Vorschau-PDF des Document Studio lieferte vertrauliche Inhalte unverschlüsselt | umgesetzt (1.16) | `backend/app/api/routes/documents.py` (`preview_document_pdf`), `backend/app/documents/service.py` (`PreviewPdf.level`) |
| K8-R2 | P2 | Verschlüsselte Downloads: Stufe von Partner-Fotos aus geteilten Alben ohne den Zusammenhang der besitzenden Organisation; Speichern von Abgabe-PDFs über den Ansichtsweg | umgesetzt (1.16) | `backend/app/services/protected_download.py` (`download_level`), `backend/app/api/routes/submission_assignments.py` (`get_submission_file_content`, `download`) |
| K8-R3 | P3 | Verschlüsselte Downloads: Aufräumen temporärer Dateien nach Abbruch, Begrenzung der Last, hochgeladene ZIP-Dateien unverändert | umgesetzt (1.16) | `backend/app/services/file_service.py` (`cleanup_gallery_staging`), `backend/app/services/protected_download.py` (`enforce_limit`, `protect_response`) |
| K8-O1 | P3 | Zusätzliche Datenbank-Grenzen für den Claude-Connector bei weiteren Dateitabellen | geplant (1.17) | – |
| K9-R1 | P2 | Veröffentlichen: offene Protokolle hatten noch keine Mindeststufe aus dem Inhalt (Bussen, Personaldaten, Bilder) | umgesetzt (1.16) | `backend/app/services/publication.py` (`_ensure_publishable`), `backend/app/services/content_access.py` (`_public_status_clause`); Test `backend/tests/test_classification_publication.py` (`test_protocol_publication_and_final_protocols_keep_their_level`) |
| K9-R2 | P3 | Harte Grenze für Dateien ausserhalb der App: Export-Dateien folgten nicht der aktuellen Stufe ihres Protokolls; Abgabe-Alben ohne Stufe ihres Auftrags veröffentlichbar; Kanal public ohne Pflicht-Prüfpunkt bei leerer Prüfliste | umgesetzt (1.16) | `backend/app/services/content_access.py` (`stored_file_within`), `backend/app/services/publication.py` (`_ensure_publishable`), `backend/app/public_links/__init__.py` (`register`); Tests `backend/tests/test_classification_publication.py` (`test_export_file_follows_the_current_level_of_its_protocol`, `test_a_public_channel_exit_must_check_publication`) |
| K9-R3 | P2 | Veröffentlichte Protokolle aus der Zeit vor 1.15 (ohne automatische Mindeststufe) blieben beim Abschluss veröffentlicht, auch wenn der Inhalt inzwischen Bussen, Personaldaten oder nicht öffentliche Bilder enthielt; das Zurückziehen über die Mindeststufe geschah still (ohne Audit/Hinweis) | umgesetzt (1.16, K9-Zusatz) | `backend/app/services/publication.py` (`withdraw_for_content`), `backend/app/services/protocol_service.py` (`_run_status_transition_hooks`); Tests `backend/tests/test_classification_publication.py` (`test_closing_withdraws_a_publication_when_the_content_is_not_public`, `test_status_steps_towards_closing_check_every_protocol`) |
| K9-O1 | P2 | Veröffentlichung folgte dem Zusammenhang nur in der App: die Datenbank zog ein veröffentlichtes, abgeschlossenes Protokoll nicht zurück, wenn ein enthaltenes Bild höher gestuft oder ein nicht öffentliches Bild eingefügt wurde (Direktzugriff, Wartung, künftige Schreibwege, Wettlauf Stufe ∥ Einfügen) | umgesetzt (1.17) | Migration `backend/alembic/versions/1430_publication_context_guard.py` (`hocx_publication_context_file`, `hocx_publication_context_image`), `backend/app/services/publication.py` (`run_consistency_job`); Tests `backend/tests/test_publication_context.py` (`test_raising_an_image_withdraws_its_closed_protocol`, `test_adding_a_non_public_image_withdraws_the_closed_protocol`, `test_trigger_works_under_the_app_role_with_rls`), `backend/tests/test_migration_1430_publication_context_guard.py` |
| K9-R6 | P3 | Bussen, die nach dem Abschluss an einem veröffentlichten Protokoll entstanden, zogen die Veröffentlichung nicht zurück | umgesetzt (1.17) | `backend/app/services/publication.py` (`run_consistency_job`, Job `publication_consistency`); Test `backend/tests/test_publication_context.py` (`test_job_withdraws_protocol_with_fines_after_closing_and_notifies_once`) |
| K9-R7 | P3 | Datei, deren Zusammenhang (Protokoll, Abgabe-Auftrag, Export, Album ab «vertraulich») höher gestuft wurde, galt weiter als veröffentlicht und wäre nach einem späteren Senken ohne neuen Schritt wieder erschienen | umgesetzt (1.17) | Migration `backend/alembic/versions/1430_publication_context_guard.py` (`hocx_publication_context_protocol`, `hocx_publication_context_assignment`, `hocx_publication_context_export`, `hocx_publication_context_album`), `backend/app/services/publication.py` (`_files_context_clause`); Tests `backend/tests/test_publication_context.py` (`test_raising_a_protocol_withdraws_its_files_and_lowering_never_republishes`, `test_raising_an_album_above_internal_withdraws_its_photos`) |
| K9-R8 | P3 | Abgeschlossene Protokolle mit Bildern liessen sich kaum veröffentlichen (Protokoll verlangte öffentliche Bilder, Bilder wurden erst mit öffentlichem Protokoll öffentlich) | umgesetzt (1.17) | `backend/app/services/publication.py` (`_protocol_images`, `_follows_protocol`); Test `backend/tests/test_publication_context.py` (`test_publishing_a_closed_protocol_publishes_its_images`) |
| K9-R5 | P3 | Neue PDF-Fassung nach dem Veröffentlichen: ein laufender Abschluss-PDF-Auftrag wurde wiederverwendet (kein PDF «Öffentlich») | umgesetzt (1.16, K9-Zusatz) | `backend/app/services/document_render_jobs.py` (`enqueue_protocol_pdf(after_change=True)`); Test `backend/tests/test_classification_publication.py` (`test_new_version_after_publishing_does_not_reuse_a_running_job`) |
| L2-R1 | P2 | Lesekreis-Stand: Bussen-Liste im PDF eines abgeschlossenen Protokolls nahm Bussen aus Protokollen mit anderem eingefrorenem Stand derselben Linie auf | umgesetzt (1.16) | `backend/app/services/circle_freeze.py` (`fines_circle_ids`), `backend/tests/test_circle_freeze.py` (`test_fines_of_closed_protocol_only_from_same_state`) |
| L2-R2 | P3 | Lesekreis-Stand: erneutes Speichern des Ursprungskreises fror ein abgeschlossenes Protokoll still auf den heutigen Stand um | umgesetzt (1.16) | `backend/app/services/circle_freeze.py` (`is_origin_of`), `backend/tests/test_circle_freeze.py` (`test_resaving_origin_on_closed_protocol_changes_nothing`) |
| L2-R3 | P3 | Lesekreis-Stand: Entfernen einer Person meldete Erfolg, obwohl sie über den Ursprungskreis weiter las | umgesetzt (1.16) | `backend/app/services/circle_freeze.py` (`remove_member`), `backend/tests/test_circle_freeze.py` (`test_live_member_cannot_be_removed_from_frozen_state`) |
| L4-R1 | P1 | Lesekreise aus Matrizen (vor Auslieferung): Abschluss ohne handelnde Person (Word-Import) übernahm Neue ohne Prüfung | umgesetzt (1.17) | `backend/app/services/circle_source_matrix.py` (`_hold_reason`: `no_actor`), `backend/tests/test_circle_source_matrix.py` (`test_close_without_actor_is_held`) |
| L4-R2 | P2 | Lesekreise aus Matrizen (vor Auslieferung): Personen aus Vorbelegung, Liste oder Abgleich kamen ohne Zell-Schutz in den Kreis | umgesetzt (1.17) | `backend/app/services/circle_source_matrix.py` (`guard_block_change`, `_unchecked_added`), `backend/tests/test_circle_source_matrix.py` (`test_unchecked_prefill_is_held_checked_cell_is_applied`, `test_saving_alongside_does_not_vouch_for_prefill`, `test_checked_marker_cannot_be_forged_and_same_people_need_no_mfa`) |
| L4-R3 | P3 | Lesekreise aus Matrizen (vor Auslieferung): Nachrechnen legte neue Spalten-Kreise ohne Schutzregeln an | umgesetzt (1.17) | `backend/app/services/circle_source_matrix.py` (`apply_current(allow_create=False)`) |

## Review-Funde 1.17 – Kontaktdaten (P1)

| ID | Prio | Feststellung (kurz) | Status | Beleg |
|---|---|---|---|---|
| P1-R1 | P3 | Kontaktdaten der Personen (Adresse, Telefon, Geburtsdatum) reisten vor Auslieferung auch in Struktur-Exporten einer Organisation mit | umgesetzt (1.17) | `backend/app/services/tenant_export_service.py` (`_export_person_contacts` nur im vollen Export); Test `backend/tests/test_person_contact.py` (`test_structure_export_carries_no_contact_details`) |
| P1-R2 | P3 | Formelle Datenauskunft ohne Recht «Kontaktdaten ansehen» liess die Kontaktdaten weg, ohne dass es nachweisbar war | umgesetzt (1.17) | `backend/app/services/data_export/personal.py` (`respond`: Audit `contact_included`); Test `test_personal_data_export_contains_own_contacts_and_history` |
| P1-R3 | P3 | Mandanten-Import brach an beschädigten Verlaufszeilen der Kontaktdaten ab (unbekanntes Feld, Quelle, fehlender Zeitpunkt) | umgesetzt (1.17) | `backend/app/services/tenant_import_service.py` (`_import_person_contacts`); Test `test_import_skips_damaged_history_rows` |
| P1-R4 | P3 | Übername mit unsichtbaren Steuer- oder Bidi-Zeichen bzw. gleich dem Namen einer anderen Person (Nummerierung der Namensmaskierung) | umgesetzt (1.17) | `backend/app/services/person_contact_service.py` (`_normalize_text`), `backend/app/claude_access/masking.py` (`from_people`: Übernamen nach den Namen); Test `test_nickname_rejects_invisible_characters_and_does_not_steal_names` |

## KI-Assistent 1.16

| ID | Prio | Feststellung (kurz) | Status | Beleg |
|---|---|---|---|---|
| AI-01 | P2 | Externer KI-Anbieter für den Assistenten erst nach schriftlicher Bestätigung von Verarbeitungsort und Unterauftragsbearbeitern; bis dahin bleibt der Assistent ausgeschaltet | geplant (1.17) | – |

## Frühere Audits

Die IDs älterer Audits und Reviews (`SEC-…`, `SEC-AUTH-…`, `PRIV-…`, `CONC-…`, `MAIN-…`, `FAR-…`,
dazu Datenschutz-Audit 2026-11-28 `LEG-…`, `INV-…`, `ABG-…`, `PBD-…`, Nachtlauf-Funde) werden hier
nicht einzeln geführt. Sie sind behoben bzw. entschieden und in Code-Kommentaren, Tests und im
`CHANGELOG.md` mit ihrer ID belegt (Suche nach der ID). `STATE.md` in diesem Ordner ist der
abgeschlossene Stand des Audits 2026-09-30; dessen `FINDINGS.md`, `TODO.md` und `findings-draft/`
sind in 1.14 entfernt (alle Funde behoben, die letzten drei oben als BG-01, WS-01, PUB-01; Inhalt in
der Git-Historie). Wird ein solcher Fund wieder
aktuell (Regression), bekommt er hier eine Zeile mit seiner alten ID.
