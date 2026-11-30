# Fundregister Sicherheit

Stand: 2026-11-30 (hocX 1.9.0 auf `main`, dazu 1.9.1 in Arbeit). Zentrales Register aller offenen
und erledigten Feststellungen (Security-Audit 2026-11-28, I-02). Ersetzt `FINDINGS.md` und
`TODO.md` dieses Ordners als Arbeitsliste.

**Pflegeregel:** Bei jedem Release (auch Patch) wird der Status jeder berührten Feststellung
nachgeführt; neue Funde (Review, Nachtlauf, Vorfall, Audit) kommen mit ID und Status hinzu. Kein
Eintrag ohne Status. «umgesetzt» nur mit Beleg (CHANGELOG-Eintrag, Commit auf `main` oder
überprüfbare Einstellung); Einträge «(1.9.1)» beziehen sich bis zum Release auf den Zweig
`fix/sec-1.9.1-detect` und erhalten beim Release den CHANGELOG-Beleg.

Status-Werte: «umgesetzt (Version)», «teilweise (Version) – Rest: …», «geplant (Version)»,
«akzeptiert (Begründung)», «offen».

Quellen: Feststellungen und Prioritäten aus
`/docker/audit-reports/security-architecture-2026-11-28/03-GAP-ANALYSIS.md`, Massnahmen M1–M22 /
Q1–Q10 aus `09-ROADMAP.md`, Zielversionen aus dem Versionsplan
`/docker/audit-reports/plans/2026-11-29-versionsplan-sicherheit.md`. Der Versionsplan sah viele
Punkte für 1.8.1 bzw. 1.9.0 vor; 1.8.1 ist nicht erschienen und 1.9.0 enthält keine dieser
Massnahmen. Sie laufen in den Zweigen `fix/sec-1.9.1-*` und stehen hier als «geplant (1.9.1)» –
Zielversion beim Merge prüfen.

## Übersicht

| Status | Anzahl |
|---|---|
| umgesetzt | 14 |
| teilweise | 9 |
| geplant | 39 |
| akzeptiert | 5 |
| offen | 14 |
| **Summe** | **81** |

## Register (Security-Audit 2026-11-28)

| ID | Prio | Feststellung (kurz) | Massnahme | Status | Version / Plan | Beleg |
|---|---|---|---|---|---|---|
| G-01 | P1 | Kein erzwungenes Gate zwischen Commit und Produktion | Q1 | umgesetzt (GitHub-Einstellung, vor 1.8.0) | – | `gh api repos/…/branches/main/protection` am 2026-11-30: 10 Pflicht-Checks (u. a. `backend-tests`, `e2e-tests`, `security-lint`, `secret-scan`, `dependency-audit`), `enforce_admins`, kein Force-Push |
| A-01 | P2 | Owner-DB-Zugang im Backend-Container | M1 | geplant (1.9.1) | Versionsplan 1.8.1; Arbeit aus `fix/sec-1.8.1-migrations` (34ce62d9, 20d1e789, nicht auf `main`) | – |
| A-02 | P2 | Kein Start-Check, dass die Laufzeit als `hocx_app` läuft | Q4 | umgesetzt (1.6.2) | – | CHANGELOG 1.6.2 «Start-Check der Datenbankrolle (A-02)», c7fbf445 |
| A-03 | P2 | RLS ohne gebundenen Mandanten offen (fail-open) | M8 (Etappen a/b), M15 (c) | geplant (1.9.1 / 1.10.0) | Versionsplan 1.9.0 (M8), 1.10.0 (M15) | – |
| B-01 | P2 | Admin-API akzeptiert Origin der Hauptdomain | Q5 | umgesetzt (1.6.2) | – | CHANGELOG 1.6.2 (B-01), 4b15ed46 |
| B-02 | P2 | Admin-Konto ohne Passkey: Passwort allein genügt (TOFU ohne Frist) | Q6, M11 | teilweise (1.6.2, 1.9.1) – Rest: Einmal-Registrierungscode statt Vertrauen auf das Passwort | Versionsplan 1.9.0 (M11) | Teil 1: CHANGELOG 1.6.2 «Admin-Konten ohne Passkey (B-02)», 4b15ed46; Teil 2 (Frist für die Ersteinrichtung, `admin_cli allow-passkey-setup`): Zweig 1.9.1 |
| C-01 | P2 | Dokument-Worker ohne Netzabschottung | M2 | geplant (1.9.1) | Versionsplan 1.8.1 | – |
| C-02 | P2 | Kein einheitliches Pixel-Limit (auch Abgabebox) | M3 | geplant (1.9.1) | Versionsplan 1.8.1 | – |
| D-01 | P2 | Keine Erkennung von Autorisierungs-/Enumerationsmustern nach der Anmeldung | M10 | teilweise (1.9.1) – Rest: ID-Enumeration über öffentliche Tokens | Versionsplan 1.9.0 | Zweig 1.9.1: Regel `authz_probe` (403/404-Häufung je Konto), Regel `rls_violation` (RLS-Fehler 42501) |
| D-02 | P2 | Alarmkanal nicht selbst überwacht | M7 | umgesetzt (1.9.1) | Versionsplan 1.8.1 | Zweig 1.9.1: Check `alert_channel` mit Lebenszeichen |
| D-03 | P2 | Sicherheitsprotokolle gegenüber kompromittiertem Backend nicht geschützt | M1, M18 | geplant (1.9.1) | Versionsplan 1.8.1 (M1), 1.9.1 (M18) | – |
| D-04 | P2 | Kein Ablauf für bestätigte Kompromittierung | M6 | umgesetzt (1.9.1) | – | RUNBOOK Abschnitt 31 (Zweig 1.9.1), Abschnitt 28 (1.7.0, 8d2f45d2); Trockenübung ist Betreiberaufgabe (31.9) |
| E-02 | P2 | Keine Egress-Beschränkung | M2; Host-Egress-Filter (langfristig) | geplant (1.9.1) | Versionsplan 1.8.1 (M2), Host-Filter Backlog | – |
| F-01 | P2 | Backend hält Superuser-URL und alle Rollenpasswörter | M1 | geplant (1.9.1) | Versionsplan 1.8.1 | – |
| F-02 | P2 | storage-/backup-worker mit unnötigen Secrets | Q7 | teilweise (1.6.2) – Rest: Secret-Dateien `auth_secret`/`admin_auth_secret` aus `docker-compose.release.yml` entfernen (`WORKER_SECRETS_PHASE_2`) | Versionsplan 1.8.1 | CHANGELOG 1.6.2 (F-02, F-07), 5b37789a; Compose 1.9.0 hängt die Dateien noch ein |
| F-03 | P2 | `ADMIN_AUTH_SECRET` zugleich Session- und Datenschlüssel, ohne Rotation | M5 | geplant (1.9.1) | Versionsplan 1.8.1 | – |
| F-04 | P2 | Foto-Worker mit vollem Haupt-S3-Schlüssel | M21 | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| G-02 | P2 | `security-lint` ausser Betrieb, nicht bei Push | Q2 | umgesetzt (1.6.2) | – | CHANGELOG 1.6.2 (G-02/G-03), 132c06fa |
| G-03 | P2 | RBAC-/RLS-Audit rot; RLS-Testmodus in keiner CI | Q3, M9 | teilweise (1.6.2) – Rest: RLS-Testmodus über die ganze Suite in CI (M9) | Versionsplan 1.9.0 (M9) | CHANGELOG 1.6.2 (G-02/G-03), 132c06fa |
| G-04 | P2 | Image-Scan rot, Gate nur CRITICAL | M4 | geplant (1.9.1) | Versionsplan 1.8.1 (M4-Rest) | – |
| G-05 | P2 | Kein generisches SAST, Dependabot-Warnungen aus | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | `gh api …/code-scanning/default-setup` am 2026-11-30: `not-configured` |
| H-01 | P2 | RPO/RTO nicht definiert und nicht gemessen | M13 | teilweise (1.9.1) – Rest: Zielwerte vom Betreiber bestätigen, Restore-Dauer im Admin-Portal anzeigen, RTO in einer DR-Übung messen | Versionsplan 1.9.0 | `docs-site/docs/technik/backup/betrieb.md` «Wiederherstellungsziele und Notfallmappe», RUNBOOK 15 (Zweig 1.9.1) |
| H-02 | P2 | Notfallmappe ohne Aktualitätskontrolle | M13 | teilweise (1.9.1) – Rest: Fingerabdruck der Secret-Namen und «Mappe bestätigt am» im Systemstatus | Versionsplan 1.9.0 | wie H-01 (Checkliste, Prüfdatum, Pflicht nach Deploy mit neuen Secrets) |
| I-01 | P2 | Threat Model und Angriffsfläche veraltet | M14 | umgesetzt (1.9.1) | – | `security-audit/SECURITY_MODEL.md`, `ATTACK_SURFACE.md` (Stand 2026-11-30) |
| I-02 | P2 | Kein zentrales Fundregister | M14 | umgesetzt (1.9.1) | – | diese Datei |
| A-04 | P3 | Keine Regel, welche Jobs den Mandanten binden | M8 | geplant (1.9.1) | Versionsplan 1.9.0 | – |
| A-05 | P3 | Mandantenbezogene Tabellen ohne RLS, teils undokumentiert | – | offen | nicht im Versionsplan | – |
| A-06 | P3 | Vollständigkeitstest erkennt neue Untertabellen nicht | – | offen | nicht im Versionsplan | – |
| A-07 | P3 | Lookup-Regel nur diff-basiert, 58 Altbestand-Aufrufe | – | offen | nicht im Versionsplan | – |
| A-08 | P3 | RLS-Testmodus nur wöchentlich, 8 Dateien | M9 | geplant (1.9.1) | Versionsplan 1.9.0 | – |
| A-10 | P3 | Mandanten-API und Plattform-Admin teilen eine DB-Rolle | M18 (Teil), getrennte Rollen (langfristig) | geplant (1.9.1) | Versionsplan 1.9.1 (M18), volle Trennung Backlog | – |
| B-03 | P3 | Mandanten-Passkey-Prüfung schwächer als Admin-Pfad | M19 | geplant (1.10.0) | Versionsplan 1.10.0 | – |
| B-04 | P3 | WebAuthn-Kern: `crossOrigin`, Zähler 0, Backup-Flags | M19 | geplant (1.10.0) | Versionsplan 1.10.0 | – |
| B-05 | P3 | Admin-Session zustandslos, 12 h, kein Einzel-Widerruf | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | – |
| B-06 | P3 | Anzeige der Sicherheitseinstellungen weicht ab | Q8 | umgesetzt (1.8.0, 1.9.1) | – | Anzeige: b15337fd (auf `main`, 1.8.0); getrennte Step-up-Vorgangsdauer 2 min: Zweig 1.9.1 |
| B-07 | P3 | «Letzter Owner» ohne Sperre; kein Break-Glass für Rolle/Aktivierung | M11 | umgesetzt (1.9.1) | – | Zweig 1.9.1: Sperre bei der Prüfung, `admin_cli set-role`, `activate`, `deactivate` |
| B-08 | P3 | Organisations-Verifizierung ohne Passkey-Bestätigung | M20 | geplant (1.10.0) | Versionsplan 1.10.0 | – |
| B-09 | P3 | Import-Ticket 2 h, nicht an Inhalt gebunden | – | geplant (1.10.0) | Versionsplan 1.10.0 | – |
| B-10 | P3 | Mandanten-Step-up ohne Inventar | M20 | geplant (1.10.0) | Versionsplan 1.10.0 | – |
| C-03 | P3 | Document-Studio-Assets ohne Scan-Status/Rescan | M12 | geplant (1.9.1) | Versionsplan 1.9.0 | – |
| C-04 | P3 | Inline-Auslieferung mit ungeprüftem Import-MIME | M12 | geplant (1.9.1) | Versionsplan 1.9.0 | – |
| C-05 | P3 | Mandantenimport ungeprüft; `pending`-Abgabebox-Dateien gesperrt | M12 | geplant (1.9.1) | Versionsplan 1.9.0 | – |
| C-06 | P3 | Bild-/Video-/Word-Parser ausserhalb der Sandbox | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | – |
| C-07 | P3 | Persönlicher Abgabe-Link ohne Trennung der Abgabebox | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig»; in `ATTACK_SURFACE.md` geführt | – |
| C-08 | P3 | Staging-Ordner ohne altersbasiertes Aufräumen | – | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| D-05 | P3 | Step-up-Fehlversuche (Mandant) ohne Alarm | M10 | umgesetzt (1.9.1) | – | Zweig 1.9.1: Regel `stepup_failures` |
| D-06 | P3 | Status-Token laut Doku in der URL | – | teilweise (1.9.1) – Rest: Oberfläche zeigt weiter die URL mit `?token=`, Query-Weg nicht als veraltet markiert | nicht im Versionsplan | Zweig 1.9.1: RUNBOOK Abschnitt 12 empfiehlt den Header `Authorization: Bearer` |
| E-03 | P3 | Flaches Netz `default` | M16 | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| E-04 | P3 | `db`/`redis` ohne `no-new-privileges` usw. | M17 | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| E-05 | P3 | `pids_limit` nur an drei Workern | M17 | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| E-06 | P3 | Backend kann Traefik-Dateiprovider-Dateien anlegen | – | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| F-05 | P3 | Rotationsverfahren nur für drei Secrets | M6, M5 | teilweise (1.9.1) – Rest: Rollenpasswort-Abgleich per `ALTER ROLE` in `deploy.sh`, Übergangsschlüssel für `STORAGE_CREDENTIALS_KEY`/`ADMIN_AUTH_SECRET` (M5), Rotationen auf dem Test-Host üben | Versionsplan 1.8.1 (M5) | RUNBOOK 31.5: Tabelle aller Secrets aus `.env*.example` mit Weg und Nebenwirkung (Zweig 1.9.1) |
| G-06 | P3 | Kein SBOM/Provenance, Promotion prüft Signatur nicht | M22 | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| G-07 | P3 | Python-Abhängigkeiten ohne Hashes | M22 | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| G-08 | P3 | Härtung der GitHub-Einstellungen | Q1 (Teil) | teilweise (GitHub-Einstellung) – Rest: `sha_pinning_required`, erlaubte Actions einschränken, Umgebung `production` mit Branch-Policy, Job-Rechte in `release.yml` | nicht im Versionsplan | Branch-Schutz wie G-01; `gh api …/actions/permissions` am 2026-11-30: `sha_pinning_required: false`, `allowed_actions: all` |
| G-09 | P3 | Testnachweis an Token statt Test-Host gebunden | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | – |
| H-03 | P3 | `compact` macht böswillige Löschungen endgültig | – | offen | nicht im Versionsplan | – |
| H-04 | P3 | Weg «neuer Server» nicht geübt | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig»; Messvorlage in `backup/betrieb.md` | – |
| I-03 | P3 | Review ist Konvention, nicht nachweisbar | – | offen | nicht im Versionsplan | Branch-Schutz verlangt Checks, keine Review-Pflicht nachgewiesen |
| I-04 | P3 | Kein Meldeweg für Schwachstellen | Q10 | teilweise (1.8.0) – Rest: «Private vulnerability reporting» im Repository einschalten | – | `SECURITY.md`, 2e3be849; `gh api …/private-vulnerability-reporting` am 2026-11-30: `enabled: false` |
| I-05 | P3 | Lokale Leitplanken opt-in | – | offen | nicht im Versionsplan | – |
| X-01 | P3 | Passwort-Hashing nicht memory-hard | – (langfristig) | geplant (Backlog, ohne Termin) | Versionsplan «Langfristig» | – |
| X-02 | P3 | `ValueError`-Texte ungefiltert an den Client | – | geplant (1.10.0) | Versionsplan 1.10.0 | – |
| X-03 | P3 | Strenge der Eingabeschemata nicht flächendeckend | – | offen | nicht im Versionsplan | – |
| A-09 | VERIFY | Kein Katalognachweis für `SECURITY DEFINER`-Funktionen | – | offen | nicht im Versionsplan | – |
| C-11 | VERIFY | Laufzeitwirksamkeit der Upload-Kontrollen nicht geprüft | – | offen | nicht im Versionsplan | – |
| H-05 | VERIFY | Widersprüchliche Offsite-Doku; Borg in Produktion nicht belegt | – | offen | nicht im Versionsplan | RUNBOOK Abschnitt 10 nennt weiterhin «kein Offsite-Backup aktiv» |
| I-06 | VERIFY | Nachtlauf im Repo nicht beschrieben | – | offen | nicht im Versionsplan | – |
| X-05 | VERIFY | S3-Endpunktprüfung lässt private Netze zu | – | offen | nicht im Versionsplan | – |
| C-09 | INFO | Verschlüsselte Container für ClamAV nicht prüfbar | – | akzeptiert (systembedingte Grenze jedes Scanners; solche Dateien werden nie inline ausgeliefert und nur im document-worker geöffnet) | – | 03-GAP-ANALYSIS C-09 |
| C-10 | INFO | Container-Subtyp nicht geprüft | – | akzeptiert (bewusster, im Code dokumentierter Entscheid; Folge nur falscher Typ beim Download) | – | 03-GAP-ANALYSIS C-10 |
| D-07 | INFO | Vorfälle überdauern ihre Belege | – | akzeptiert (kurze Frist für `auth_event` datenschutzrechtlich begründet; Belege für Verletzungen nach RUNBOOK 28.3/31.3 sichern, Kennzeichen «Datenschutzverletzung» hält Vorfälle 730 Tage) | – | CHANGELOG 1.7.0 (LEG-005/LOG-001) |
| E-01 | INFO | Socket-Proxys: Vermutung Lesezugriff widerlegt | Q9 | umgesetzt (1.8.0) | – | Regressionstest 0cef901d (auf `main`) |
| E-07 | INFO | Fehlende Healthchecks, `/tmp` ohne `noexec` | M17 | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| E-08 | INFO | HSTS uneinheitlich, `preload` auch für Mandanten-Domains | – | geplant (1.9.1) | Versionsplan 1.9.1 | – |
| F-06 | INFO | Secret-Dateien 0644, doppelte Ablage | M5 | geplant (1.9.1) | Versionsplan 1.8.1 («F-06 Secret-Dateirechte») | – |
| F-07 | INFO | Tote `REDIS_URL` im backup-worker | Q7 | umgesetzt (1.6.2) | – | CHANGELOG 1.6.2 (F-02, F-07), 5b37789a |
| G-10 | INFO | Pflegehinweise Workflows | – | offen | nicht im Versionsplan | `ci.yml` am 2026-11-30: Schritt «Install BorgBackup» weiter doppelt, Kommentar «Non-blocking» unverändert |
| H-06 | INFO | Voll-Restore verliert Anmeldeereignisse/Vorfälle seit dem Punkt | M6 | umgesetzt (1.9.1) | – | RUNBOOK 31.3: alte DB `hocx_pre_restore_<zeit>` erst nach Auswertung entfernen (Zweig 1.9.1) |
| H-07 | INFO | Vertraulichkeit der Backups hängt am Produktivserver | – | akzeptiert (bei einem selbst sichernden System unvermeidbar und dokumentiert; Vorgehen bei Abfluss in RUNBOOK 31.4 D) | – | `docs-site/docs/technik/backup/sicherheit.md` |
| X-04 | INFO | CSP `style-src 'unsafe-inline'`; Permissions-Policy nur am Edge | – | akzeptiert (bewusst, begründet in `frontend/lib/csp.ts`) | – | 03-GAP-ANALYSIS X-04 |

## Frühere Audits

Die IDs älterer Audits und Reviews (`SEC-…`, `SEC-AUTH-…`, `PRIV-…`, `CONC-…`, `MAIN-…`, `FAR-…`,
dazu Datenschutz-Audit 2026-11-28 `LEG-…`, `INV-…`, `ABG-…`, `PBD-…`, Nachtlauf-Funde) werden hier
nicht einzeln geführt. Sie sind behoben bzw. entschieden und in Code-Kommentaren, Tests und im
`CHANGELOG.md` mit ihrer ID belegt (Suche nach der ID). `FINDINGS.md`, `TODO.md` und `STATE.md` in
diesem Ordner sind der abgeschlossene Stand des Audits 2026-09-30. Wird ein solcher Fund wieder
aktuell (Regression), bekommt er hier eine Zeile mit seiner alten ID.
