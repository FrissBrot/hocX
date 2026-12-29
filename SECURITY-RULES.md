# hocX Sicherheitsregeln (verbindlich)

Gilt für **jede** Änderung, von Menschen und von AI-Agents (Claude Code, Codex, Gemini, Tabnine …).
hocX ist mandantenfähig: der schwerste Fehler ist, dass ein Verein Daten eines anderen sieht oder
ändert. Hintergrund und Ablauf: Wiki-Seite [Sicherheit](https://github.com/FrissBrot/hocX/wiki/Sicherheit).
Akteure und Angriffsfläche: `security-audit/SECURITY_MODEL.md`; offene Funde mit Status: `security-audit/REGISTER.md`.

Automatisch geprüft (nur neu eingeführte Verstösse): `python3 scripts/check-security-rules.py <Datei>`
- nach jeder Dateiänderung durch Claude Code (Hook), im Pre-Commit-Hook und in der CI
(`security-lint`). Eine Meldung wird behoben, nicht umgangen. Eine bewusste Ausnahme wird in
derselben Zeile **begründet** markiert; eine Markierung ohne echten Grund ist ein Fehler.

## 1. Mandantentrennung

1. **Jeder Zugriff ist auf den Mandanten des Aufrufers gescoped.** IDs aus Pfad, Query oder Body
   immer über `public_id_service.get_by_public_id(db, Model, public_id, tenant_id=user.current_tenant_id)`
   bzw. `resolve_internal_id(..., tenant_id=...)` auflösen. Ohne `tenant_id=` nur mit
   `# nosemgrep: public-id-lookup-without-tenant -- <Begründung>`, wenn danach nachweislich eine
   eigene Mandantenprüfung folgt.
2. **Schreiben ist strenger als Lesen.** Eine Schreibroute nutzt nie nur `ensure_can_read_*`: was ein
   Partner lesen darf (geteilte Alben), darf er deshalb noch nicht ändern (vgl. SEC-003). Bewusste
   Ausnahme: ein akzeptierter Partner mit `files.manage` darf in ein geteiltes Album Fotos beitragen
   und "Beste" markieren, aber nicht einladen oder freigeben (RBAC-Entscheidung E-7).
3. **Berechtigungen und Features** über `require_permission(user, P.<KEY>)` (`app/core/security.py`,
   Katalog `permissions/catalog.json`) bzw. `require_feature` prüfen, bevor etwas geladen oder
   geändert wird - nie über Rollen-Codes (`"admin"`, `"writer"` …). Eine neue Funktion nutzt eine
   bestehende Permission oder bekommt eine neue im Katalog (`scripts/sync-permission-catalog.py`,
   Migration ordnet sie den Standardrollen zu). Ressourcenregeln (Mandant, Protokollstatus,
   Teilnehmer-Zuordnung, eigene Daten) bleiben in `services/access_service.py`.
   `tests/test_route_permission_inventory.py` schlägt fehl, wenn eine Route keine Prüfung hat;
   `permissions/route-map.json` (`scripts/sync-route-permissions.py`) zeigt jede Änderung an
   einer Prüfung als Diff. Kein Vergleich mit Rollen-Codes (`# rbac-ok:` nur begründet).
   Hintergrund: `docs/RBAC_ARCHITECTURE_PROPOSAL.md`.
4. **Rollen und Zuweisungen nur über `services/role_service.py`** (keine Rechteausweitung, letzter
   Administrator, kein Selbstentzug, Mandantensperre) - auch aus dem Plattform-Admin-Panel und
   aus Importen.
5. **Fremde Mandanten sind die Ausnahme.** Mandantenübergreifend dürfen nur Plattform-Admin,
   Hintergrundjobs und ausdrücklich dafür gebaute Wege (geteilte Fotoalben, öffentliche Links)
   arbeiten. `tenant_scope_suspended(db)` nur für Prüfungen, die nichts Fremdes zurückgeben (Ja/Nein,
   Anzahl), immer mit `# rls-ok: <Begründung>`.
   **Jede Session sagt, für wen sie arbeitet** (Security-Audit M8): Anfragen binden den Mandanten
   des Kontos; Systempfade (Jobs, Worker, Plattform-Admin, Anmeldung, öffentliche Links) setzen
   ausdrücklich einen Systemkontext mit festem Grund - `system_session("job:…")`,
   `bind_system_scope(db, …)` bzw. Router-Abhängigkeit `system_scope_dependency(…)`
   (`app/core/db.py`, `app/core/tenant_scope.py`). Ein Job, der je Mandant arbeitet, bindet diesen
   Abschnitt mit `tenant_scope(db, tenant_id)`. Eine neue `SessionLocal()` ohne Bindung meldet der
   Checker (`unbound-session`). **Kein Kontext = keine Zeilen** (seit 1.14, M15, Migration
   `0900_rls_fail_closed`): ohne Mandant und ohne Systemkontext liefert die Datenbank nichts, Schreiben
   scheitert (42501). Den Systemkontext erkennt die Datenbank nur für die Rollen `hocx_app`,
   `hocx_connector` und `hocx_platform_admin` an, einen gesetzten Mandanten zusätzlich für `hocx_photo_worker`; Foto-Worker und Abgabebox arbeiten mit eigenen, engen Policies bzw. ihrem
   Link-Kontext. **Öffentliche Links** suchen nur das Token im Systemkontext und binden danach den
   Mandanten des Links (`bind_tenant_scope`); bewusst mandantenübergreifend bleiben nur Anmeldung,
   Plattform-Admin, Jobs/Worker und die öffentliche Website (`public_catalog`). Rückfall nur über den
   Schalter `rls_enforcement` durch die Eigentümerrolle (RUNBOOK 37), nie im Code.
6. **Antwort ohne Existenz-Orakel:** fremde und nicht existierende IDs ergeben dieselbe Antwort
   (meist 404).
   Das gilt auch für Login-Adressen (plattformweit eindeutig): Vereins-Pfade prüfen nie direkt, ob
   eine Adresse vergeben ist, sondern erst die Bestätigung per Link an diese Adresse
   (`notifications/account.py`, 1.10); nur der Plattform-Admin sieht es direkt. Bekanntes
   Rest-Orakel: ohne eingerichteten Mailversand bleibt der direkte Weg (Rate-Limit je Person,
   Sicherheitsereignis `login_email.direct_conflict`).

## 2. Datenbank

1. **Neue Tabelle mit Mandantendaten → `tenant_id` (NOT NULL) und RLS-Policy im selben Change**
   (Vorlage: Wiki [Datenbank und Migrationen](https://github.com/FrissBrot/hocX/wiki/Datenbank-und-Migrationen#row-level-security)).
   Eine Untertabelle ohne eigene `tenant_id` bekommt eine Policy über ihre Elterntabelle
   (`0134_child_table_rls.py`). `tests/test_rls_inventory.py` liest alle Tabellen aus dem Katalog und
   schlägt fehl, wenn eine Tabelle weder `tenant_id` mit Policy hat noch nachweisbar über eine
   geschützte Elterntabelle geschützt ist noch begründet in `backend/rls_global_tables.json` steht
   (Plattform, globale Referenzdaten). Läuft auch im RLS-Testmodus jeder PR (CI-Job `backend-rls`).
2. Keine Tabelle, in der dieselbe Art Daten mal über `tenant_id`, mal nur über eine Beziehung zum
   Mandanten gehört (vgl. `protocol_todo` vor `0131`) - im Zweifel per Trigger füllen.
3. **SQL nur mit gebundenen Parametern** (`text("... :id")`, `{"id": value}`), nie als f-String
   mit Werten. f-Strings nur für feste Bezeichner aus dem Code, markiert mit `# sql-ok: <Begründung>`.
4. Laufzeitrollen (`hocx_app`, `hocx_abgabebox`, `hocx_photo_worker`, `hocx_connector`,
   `hocx_platform_admin`) bekommen nur die nötigen Rechte, nie `SECURITY DEFINER`-Funktionen ohne `SET search_path`. Die Abgabebox liest
   nur über ihren Link-Kontext (`abgabebox-backend/app/link_scope.py`). Der Claude-Connector hat die
   eigene, nur lesende Rolle `hocx_connector` ohne Default-Rechte (0371): liest er eine neue
   Tabelle, gibt eine Migration sie frei; eine Policy mit Rollenliste, die `hocx_app` nennt, nennt
   auch `hocx_connector` (`tests/test_connector_db_role.py`). Die Werkzeug-Phase des KI-Assistenten
   läuft per `SET LOCAL ROLE` unter der eigenen, nur lesenden Rolle `hocx_assistant` (1620,
   `app/claude_access/tool_db_role.py`) mit denselben Leserechten wie der Connector und eigenen
   Stufen-Policies («intern», «vertraulich» nur für eine bestätigte Frage): gibt eine Migration dem
   Connector eine Tabelle frei oder nennt eine Policy ihn, gilt dasselbe für `hocx_assistant`
   (`tests/test_assistant_tool_role.py`).
   Die Plattform-Konsole (`/api/admin/*`, `admin_cli`, Start-Admin) arbeitet mit der eigenen Login-Rolle
   `hocx_platform_admin` über einen eigenen Pool (1.20, Migration 3080, Register A-10, `app/core/db.py`):
   sie hat dieselben Rechte und Policies wie `hocx_app` (eine Policy, die `hocx_app` nennt, nennt auch
   sie) und allein das Schreiben auf Admin-Konten, Rollen und Vier-Augen-Anträge; `hocx_app` liest
   Admin-Konten nur ohne Passwort-Hash (`tests/test_platform_admin_db_role.py`). Neue Admin-Tabellen
   gibt eine Migration nur dieser Rolle zum Schreiben frei. Grenze: beide Passwörter liegen im selben
   Backend-Prozess (Schutz gegen SQL- und Logikfehler, nicht gegen die Übernahme des Containers).
   Sicherheitsprotokolle (`audit_log`, `auth_event`, Vorfälle) sind für `hocx_app` append-only;
   Aufbewahrung und Anonymisierung laufen nur über die schmalen DEFINER-Funktionen (0143, 0370).
5. Migrationen, die bereits produktiv liefen, werden nicht geändert; Korrekturen als neue Revision.

## 3. Authentifizierung, Sessions, Requests

1. Zustandsändernde Endpunkte sind `POST/PUT/PATCH/DELETE`, nie `GET` (Origin-Prüfung und
   SameSite greifen nur dort).
   Einzige Ausnahme: **Lese-Audit** - ein `GET` auf besonders schützenswerte Daten darf einen
   append-only-Eintrag ins Audit-Log schreiben (keine Fachdaten, keine Werte, gedrosselt je
   Betrachter), nämlich Öffnen des Verlaufs (`activity.viewed`) und Ansehen fremder Kontaktdaten
   (`participant.contact_viewed`, `person_contact_service.audit_view`; Privatadressen von
   Geschäftspartnern `business_partner.address_viewed`; geschützte Empfängeradressen auf Rechnungen
   über dieselben Wege bzw. `finance_invoice.address_viewed` für eingetippte Adressen), sowie die CSV-Exporte der
   Plattform-Konsole (nur mit dem Recht des Exports - Owner, Cashflow und Organisationsliste auch
   Rolle «Abrechnung» -, gedrosselt, ohne Personendaten: `admin.cashflow_exported`,
   `admin.assistant_exported`) und abgelehnte Zugriffe auf die Plattform-Konsole ohne Recht
   (`admin.authz_denied`, je Konto und Recht gedrosselt, 1.20). Weitere nur mit Begründung hier.
2. **Geheimnisse nie in URLs** (Query-Parameter landen in Logs, Verlauf und Referer): Tokens und
   Passwörter in Body oder Header, Einmal-Links per URL-Fragment (vgl. Domain-Bridge).
3. Konten prüfen wie `get_optional_current_user`: aktiv, Login erlaubt, `session_revoke_at`, MFA.
   Wer Sessions eines Kontos beenden muss (Passwort, Deaktivierung, MFA-Reset), setzt
   `session_revoke_at`.
4. Öffentliche und Login-nahe Endpunkte haben ein Rate-Limit (`enforce_rate_limit`).
5. Redirects nur auf relative Pfade oder fest konfigurierte Domains (kein Open Redirect).
6. **Jede Art von öffentlichem Link** (Token, Slug, Einmal-Link, Zugriff ohne Anmeldung) wird in
   `backend/app/public_links/providers.py` registriert, damit Vereins-Admins sie unter
   Mandant-Einstellungen › Zugangslinks sehen. `tests/test_public_link_registry.py` schlägt fehl,
   solange eine Token-Spalte oder eine Route ohne Anmeldung weder einem Anbieter zugeordnet noch in
   `EXEMPT_COLUMNS`/`EXEMPT_PUBLIC_ROUTES` begründet ausgenommen ist.

## 4. Dateien, Eingaben, Ausgaben

1. Uploads: Grössenlimit, Magic-Byte-Prüfung, ClamAV, Pfade nie aus Benutzereingaben bauen.
2. Frontend: kein `dangerouslySetInnerHTML` mit Benutzer- oder Mandantendaten. Nur für feste,
   eigene Inhalte, markiert mit `{/* security-ok: <Begründung> */}`. Neue Skripte brauchen die
   Nonce der CSP (`frontend/proxy.ts`, `abgabebox-frontend/proxy.ts`), kein `'unsafe-inline'`.
3. Fehler: `raise HTTPException(...) from exc` in jedem `except`-Block (siehe CLAUDE.md, Zentrale
   Fehlererfassung). Interne Details (Stacktraces, SQL, Pfade) gehören ins Fehlerprotokoll, nicht in
   die Antwort.
4. Exporte mit Personendaten verlassen den Server nur verschlüsselt (`export_crypto.py`). Einzige
   Ausnahme: Tabellenexporte aus dem Document Studio (CSV/Excel) sind standardmässig verschlüsselt
   (Excel mit Passwort, `documents/exports.py::encrypt_xlsx`, wahlweise AES-ZIP), die Person kann
   die Verschlüsselung im Export-Dialog aber bewusst abwählen (auditiert, `document.export_*` mit
   `encrypted: false`).
   Ebenfalls ausgenommen (Entscheid 1.6): ICS- und Markdown-Exporte des Document Studio. ICS dient
   dem Import in einen Kalender, Markdown dem Einfügen aus der Zwischenablage (z. B. in einen
   Chat); verschlüsselt wären beide dafür unbrauchbar. Jeder solche Export wird ohne Inhalt
   auditiert (`document.export_ics` / `document.export_markdown`, `encrypted: false`). Kalender-Abos
   sind kein Export, sondern öffentliche Links nach 3.6.
   Ebenfalls ausgenommen (Entscheid 1.18): der **pain.001-Zahlungsauftrag** (ISO 20022,
   `services/pain001.py`, Route `finance/payment-orders/{id}/pain001`). Die XML-Datei enthält
   Empfängernamen und IBANs, muss zum Hochladen ins E-Banking aber unverschlüsselt sein
   (verschlüsselt wäre sie dafür unbrauchbar, wie ICS/Markdown). Sie wird nur der Kasse
   (`finances.manage`) ausgeliefert und ohne Inhalt auditiert (`finance.pain001_exported`, nur
   Anzahl und Summe, keine Namen/Konten). hocX sendet nichts an die Bank.
   Ebenfalls ausgenommen (Entscheid 1.19, R9): das **Protokoll-PDF als Mail-Anhang** beim Versand
   eines Protokolls (`services/meeting_dispatch_service.py`, `notifications/meetings.py`). Es enthält
   Personendaten, muss für die Empfänger aber ohne Passwort lesbar sein (verschlüsselt wäre der
   Versand nutzlos, wie ICS/Markdown). Erlaubt nur, wenn alles gilt: das Protokoll ist
   abgeschlossen und höchstens «intern» (vertraulich/streng vertraulich nie als Anhang und ohne
   Traktandentitel, nur ein neutraler Hinweis mit Link); Empfänger sind nur Personen der
   Organisation, die das Protokoll und genau dieses PDF lesen dürfen (beim Versand je Empfänger neu
   geprüft, nie frei eingetippte Adressen); je Empfänger eine eigene Mail (kein CC/BCC); das PDF ist
   kleiner als die Mail-Obergrenze, sonst nur der Link. Jeder Versand mit Anhang wird ohne Inhalt
   auditiert (`protocol.mail_exported`, nur Anzahl, `encrypted: false`). Die Kalenderdatei (ICS)
   einer Einladung folgt der Ausnahme für ICS oben (nur bis «intern»).
   Ebenfalls ausgenommen (Entscheid 1.19, P8): die **Beilage «Stundennachweis»** zur Rechnung aus der
   Projekt-Verrechnung (`documents/timesheet_pdf.py`, `notifications/invoice_dispatch.py`). Sie enthält
   Tätigkeitstexte und, nur wenn die Kasse «mit Personen» wählt, Personennamen, und muss für den Kunden ohne
   Passwort lesbar sein. Erlaubt nur zusammen mit der Rechnung an deren Empfänger (nie frei eingetippte
   Adressen), nur bis «intern» (vertrauliche Projekte ohne Beilage), Standard «ohne Personen», unter der
   Mail-Obergrenze; jeder Versand ohne Inhalt auditiert (`finance_invoice.timesheet_mailed`, `encrypted: false`).

## 5. Secrets und Abhängigkeiten

1. Keine Secrets, Tokens, echten Domains oder Kundendaten im Repo, in Tests oder Logs (Gitleaks im
   Pre-Commit und in der CI). Testpasswörter zur Laufzeit erzeugen.
2. Ein neues Secret wird vollständig verdrahtet: `app/core/config.py` (inkl. `_FILE`),
   `.env*.example`, `scripts/lib/env.sh` (Allowlist), `scripts/lib/env_migrate.sh` (einmalig erzeugen),
   `scripts/deploy.sh` (Prüfung und Secret-Datei), `docker-compose.release.yml` (Secret nur für die
   Dienste, die es brauchen).
3. Abhängigkeiten gepinnt, Actions und Images per SHA/Digest. `pip-audit`, `npm audit` und Trivy
   blockieren bekannte Schwachstellen; ein Fund ohne Fix wird begründet ausgenommen.

## 6. Vor dem Abschluss einer Änderung

- `python3 scripts/check-security-rules.py <geänderte Dateien>` meldet `Sicherheitsregeln: ok`.
- Bei Routen oder Berechtigungen: `python3 scripts/sync-permission-catalog.py --check` und
  `python3 scripts/sync-route-permissions.py --check` sind ok, der Diff von
  `permissions/route-map.json` ist gelesen und jede schwächere Prüfung begründet.
- Tests für Fremd-Mandanten-Fälle der Änderung (fremde ID → abgelehnt, Partner nur lesend …);
  bei Datenbankänderungen zusätzlich `tests/test_tenant_rls.py` und der RLS-Testmodus
  (Wiki [Testprozess](https://github.com/FrissBrot/hocX/wiki/Testprozess#rls-testmodus)).
- Berührt die Änderung Auth, Mandantenzugriff, öffentliche Endpunkte, Uploads, Migrationen oder
  Secrets: vor dem Commit ein Security-Review des Diffs (in Claude Code: Agent `security-reviewer`
  bzw. `/security-review`). Funde werden behoben oder mit Begründung im Commit erwähnt.
- **Sicherheitsseite wahr halten:** Ändert sich etwas an Anmeldung/MFA/Passkeys, Sitzungen,
  Kryptografie, Backups, RLS/Mandantentrennung, Admin-Zugang, Release-/Deploy-Ablauf oder Hosting,
  im selben Change `website/content/security-claims.json` prüfen und nachführen (Text, Status,
  Belege), danach `python3 scripts/check-security-claims.py`. Jede Aussage braucht einen Beleg;
  «vorhanden» nur mit Code- oder Testbeleg, Geplantes nur als «geplant» mit Zielversion, keine
  genauen Schwellen, Limits oder internen Hosts. Betroffene Registereinträge
  (`security-audit/REGISTER.md`) im selben Change nachführen; die CI prüft Belege und Übersicht.

## 7. KI-gestützte Entwicklung

Gilt für alle KI-Agenten (Claude Code, Codex, Gemini, Tabnine …) und alle, die sie einsetzen.

1. KI-Agenten entwickeln und testen **ausschliesslich mit Testdaten**: E2E- und Test-Stacks,
   Seeds, zur Laufzeit erzeugte Testkonten.
2. KI-Agenten haben **keinen Zugang** zu produktiven Datenbanken, Backups, Secrets oder Prod-Hosts.
   Befehle auf dem Prod- oder Test-Host gibt nur der Mensch selbst ein.
3. Was der Mensch aus dem Betrieb teilt (Screenshots, Fehlerprotokolle, Auszüge), dient nur der
   Fehleranalyse: nicht speichern, nicht in Repo, Berichte, Commits oder Tests übernehmen. Namen und
   Daten von Organisationen und Personen werden dafür anonymisiert.
4. Secrets nie auslesen oder ausgeben (auch keine `.env`- oder Secret-Dateien einer Instanz); nur
   Namen, Referenzen und Pfade verwenden.

