# hocX – Hinweise für Claude Code

Monorepo: `frontend/` (Next.js, Hauptapp + Plattform-Admin), `abgabebox-frontend/` (öffentliche Upload-Seite), `backend/` (FastAPI), `design/` (Design-Tokens und -Regeln). Kommentare und Entwicklerdokumentation: Deutsch. UI-Texte: siehe Abschnitt „Internationalisierung / i18n" unten — hocX ist mehrsprachig, kein UI-Text wird mehr direkt auf Deutsch in Komponenten geschrieben.

## Codebase-Navigation und Kontext

- Für Exploration und das Auffinden relevanter Implementierungen zuerst `context-engine`/CCE verwenden, statt breite `grep`-, `find`- oder Verzeichnis-Scans auszuführen.
- CCE dient zur Navigation und Kontextauswahl. Bevor Code geändert wird, die konkret betroffenen Dateien normal lesen und die tatsächliche Implementierung sowie relevante Aufrufer/Tests verstehen.
- Keine großen Dateien, Logs, Testausgaben oder Verzeichnisbäume vorsorglich vollständig einlesen. Nur den für die Aufgabe benötigten Kontext laden.
- Bestehende Implementierungen und Tests bevorzugt über CCE auffinden; `grep`/`rg` gezielt einsetzen, wenn eine exakte Textsuche sinnvoller ist.
- Tests zunächst möglichst nah an der Änderung und gezielt ausführen. Breitere Suites und E2E erst verwenden, wenn die Änderung oder Verifikation sie erfordert.

## Sicherheitsregeln (verbindlich)

@SECURITY-RULES.md

Kurzfassung, falls die Datei nicht geladen wurde:

- Jeder Datenzugriff ist auf den Mandanten des Aufrufers gescoped (`get_by_public_id(..., tenant_id=...)`); Schreiben ist strenger als Lesen.
- Neue Tabelle mit Mandantendaten: `tenant_id NOT NULL` und RLS-Policy im selben Change (Untertabellen über die Elterntabelle).
- SQL nur mit gebundenen Parametern; keine Geheimnisse in URLs, Logs oder im Repo; zustandsändernd nie per `GET`.
- `python3 scripts/check-security-rules.py <Dateien>` muss `Sicherheitsregeln: ok` melden (läuft auch als Hook, im Pre-Commit und in der CI). Ausnahmen nur begründet in derselben Zeile markieren.
- Änderungen an Auth, Mandantenzugriff, öffentlichen Endpunkten, Uploads, Migrationen oder Secrets: vor dem Commit Security-Review des Diffs (Agent `security-reviewer`).
- Änderungen an Auth/MFA, Sitzungen, Krypto, Backups, RLS, Admin-Zugang, Release/Deploy oder Hosting: im selben Change `website/content/security-claims.json` (Sicherheitsseite `/security`) und `security-audit/REGISTER.md` nachführen; `python3 scripts/check-security-claims.py` (CI, Pre-Commit). Jede Aussage belegt, Geplantes nie als vorhanden (SECURITY-RULES 6).
- KI-gestützte Entwicklung (SECURITY-RULES 7): nur mit Testdaten (E2E-/Test-Stacks, Seeds); kein Zugang zu produktiven Datenbanken, Backups, Secrets oder Prod-Hosts – Befehle auf Prod-/Test-Host gibt nur der Mensch ein. Geteilte Prod-Inhalte (Screenshots, Fehlerprotokolle) nur zur Fehleranalyse, nicht speichern und nicht in Repo/Berichte/Tests übernehmen (Organisationen und Personen anonymisieren). Secrets nie auslesen, nur Namen/Pfade.

## Design-Regeln (verbindlich)

Vollständige Regeln: `design/DESIGN.md` – **vor jeder UI-Änderung lesen** (in Claude Code lädt das die Skill `ui-design`).

Kurzfassung, falls die Datei nicht geladen wurde:

- Bei jeder UI-Änderung zuerst `design/DESIGN.md` lesen. Standardbausteine (`Modal`, `useConfirm`, `useToast`, `SearchableSelect`, `ActionMenu`, `DataTable`, `Badge`, …) statt Nachbauten. Dropdown-Entscheidungsbaum steht in Abschnitt 5, Datumsfelder (`DateInput`) und Uhrzeiten in Abschnitt 6.
- Jede Uhrzeit-Eingabe ist `TimeInput` (`@/components/ui/time-input`); Formate/Korrektur (1130 → 11:30, 230 → 02:30, 14 Uhr …) nur in `parseTimeInputValue` (`frontend/lib/utils/time.ts`), Anzeige gespeicherter Zeiten mit `formatTimeValue`. Kein eigenes Zeitfeld, keine eigene Zeit-Regex.
- Buttons: Höhe und Farbe nur aus der Variante (`button-primary|secondary|danger|ghost`, Token `--button-height`). Bereichs-CSS ändert keine Höhe/kein vertikales Padding einer Variante oder einer Klasse, die im TSX neben einer Variante steht und setzt andere Farben über `--button-bg`/`--button-hover-bg`, nie `background` direkt. Kacheln/Karten als `<button>` bekommen eine eigene Klasse ohne `button-`-Präfix (DESIGN.md Abschnitt 7; Checker `button-hoehe`/`button-hintergrund`, E2E `button-consistency`).
- Tastenkürzel nie fest als «Ctrl+…»/«Strg+…» beschriften (Mac: ⌘): Platzhalter `{shortcut}` im Text, gefüllt mit `useShortcutLabel()` aus `@/lib/search/shortcuts`; Tastendrücke über die Registry (`matchesCombo`/`useShortcut`, Strg und ⌘ gleichwertig), siehe Abschnitt «Tastaturbedienung».
- Reiter/Ansichtsumschalter in Popups: Dialog bleibt beim Wechsel gleich hoch (feste Höhe, nur der Reiterinhalt scrollt), damit Reiter und Buttons nicht springen (DESIGN.md Abschnitt 8, «Modals»).
- Nur Tokens aus `design/tokens.css` (Farben, `--radius-*`, `--text-*`, `--space-*`, `--shadow-*`, `--z-*`, `--dur-*`). Keine Hex-Farben, keine Radius-/Schrift-/z-index-Literale, keine `var(--x, #hex)`-Fallbacks.
- Neue Optik als Klasse in `frontend/app/globals.css` oder, wenn sie nur bestimmte Routen brauchen, in `frontend/app/styles/<bereich>.css` (Prüfung: `python3 scripts/check-css-scopes.py`), nicht als Inline-Style. Light **und** Dark prüfen.
- Tokens nur in `design/tokens.css` ändern, danach `./scripts/sync-design-tokens.sh` (die Kopien in `frontend/app/tokens.css` und `abgabebox-frontend/app/tokens.css` nie von Hand bearbeiten).
- Vor jedem Commit mit UI-Änderung: `python3 scripts/check-design-rules.py` muss `Design-Regeln: ok` melden. Ausnahmen nur mit `design-ok`-Kommentar in derselben Zeile und kurzer Begründung.

## Tastaturbedienung (verbindlich)

Bei jeder neuen/geänderten interaktiven Oberfläche: alles ohne Maus bedienbar, sichtbarer Fokus, gemeinsame
Bausteine, Kürzel nur über die Registry. **Details: `docs/rules/keyboard.md`** (vor UI-Arbeit lesen) und
`design/KEYBOARD_ACCESSIBILITY.md`. `python3 scripts/check-keyboard-a11y.py` muss `Tastatur-Regeln: ok` melden.

## Internationalisierung / i18n – VERBINDLICH

Kein UI-Text direkt in Komponenten: semantische Keys in `frontend/messages/<locale>/` bzw. `abgabebox-frontend/messages/`,
Übersetzungen für **alle** Sprachen aus `i18n/locales.json` im selben Change, ICU für Variablen/Plural, sichtbar
«Organisation» statt «Verein». **Details: `docs/rules/i18n.md`** (vor jeder UI-/Textänderung lesen). Prüfen:
`check-i18n-completeness.py`, `check-i18n-hardcoded-text.py`, `check-i18n-key-resolution.py`, `check-terminology.py`.

## Berechtigungen / RBAC und Abo-Features (verbindlich)

Rechte nur über den Katalog `permissions/catalog.json` (`require_permission`, nie Rollen-Codes vergleichen), Rollen nur
über `services/role_service.py`, Features über `permissions/features.json` (`require_feature`). Nach Routen-/Rechte-
Änderungen `sync-route-permissions.py` und `sync-permission-catalog.py --check`. **Details: `docs/rules/rbac-features.md`**
(vor Arbeit an Routen, Rechten, Rollen oder Features lesen).

## Fehlererfassung, Hintergrundjobs, Monitoring (verbindlich)

`raise HTTPException(...) from exc` in jedem `except`-Block; ausserhalb von Requests (Loops, WebSocket, Tasks) selbst
`record_system_error`/`insert_error_log` aufrufen, `source` nie selbst setzen. Neuer periodischer Job: Eintrag in
`job_registry.py` (Lock-ID in `BACKGROUND_LOCK_IDS`, Register `backend/app/core/lock_ids.py`) + Übersetzungen. **Details: `docs/rules/backend-errors-jobs.md`**
(vor Arbeit an Routen, Services, Jobs oder Monitoring lesen).

## KI-Assistent und Connector (verbindlich, seit 1.16)

Jede neue Funktion wird auf den Assistenten geprüft: (1) Lese-Werkzeug des Claude-Connectors neu oder
erweitern (`backend/app/claude_access/tools`, nie über «intern», nur lesend), (2) neue Seite oder neuer
Hauptknopf = Eintrag in der Hilfe-Landkarte `help/map.json` (Aktion mit `data-help-id="<id>"` im
Frontend, Kurztext in allen Sprachen) und Benutzerdoku, danach `python3 scripts/sync-help-map.py`
(CI `--check`), (3) Rechte/Features im Eintrag wie in der Navigation, (4) Zahlen rechnet hocX, nie das
Modell. Im Produkt nur europäische KI-Anbieter (`app/assistant/provider.py`), Fragen/Antworten nie
loggen und nie speichern - einzige, bewusste Ausnahme ist der **Verlauf** (1.17, `app/assistant/history.py`,
Migration 1630): nur wenn die Organisation 7 oder 30 Tage gewählt hat (Standard aus, Obergrenze der
Plattform), nur der gezeigte Stand (nie pseudonymisierte Fassungen, rohe Werkzeugergebnisse,
Suchbegriffe oder Bestätigungs-Token), nur für die Person selbst (jede Abfrage auf Mandant UND Person),
beim Öffnen Quellen erneut geprüft, Löschlauf im Job `assistant_cleanup`, nur in der Selbstauskunft.
Kontext für Folgefragen kommt nur serverseitig aus diesem Verlauf oder - ohne Verlauf - aus dem flüchtigen
Kurzgedächtnis (1.19, `history.memory_context`: Redis verschlüsselt, 30 Minuten, nie DB/Log/Export), läuft durch
ANON, vertrauliche Paare nur mit neuer Bestätigung. Neue Speicherorte für Fragen/Antworten gehören in dieses Modul.

## Produktgrundsätze: Anonymisierung gegenüber externer KI (verbindlich, seit 1.17)

An einen externen KI-Anbieter geht nie ein Klartext-Bezug auf Personen oder Organisationen. Alles,
was hocX an den Anbieter schickt (Frage, Werkzeugergebnisse), läuft durch die zentrale
Pseudonymisierung **ANON** (`backend/app/claude_access/anon.py`): typisierte Platzhalter
(`[Person 3]`, `[Übername 3]`, `[Organisation 1]`, `[Partnerorganisation 1]`, `[E-Mail 1]`, `[Telefon 1]`,
`[Adresse 1]`, `[Ort 1]`, `[Betrag 1]`, `[Konto 1]`, `[Kennnummer 1]`, `[AHV-Nr. 1]`, `[Geburtsdatum 1]`,
`[Eintrag 1]`, `[Projekt 1]` = Titel eines vertraulichen Projekts), je
Frage neu vergeben, nach der Antwort wieder eingesetzt (nur gesendete Platzhalter, kollisionssicher).
Erkennung lokal, ohne externes Modell: alles, was hocX kennt (`load_known_entities`) plus feste Muster.
Kalenderdaten, Sitzungs-/Traktandennummern und Zählungen bleiben; Geburtsdaten gehen nie hinaus. Nicht
abschaltbar. Werkzeuge des Kanals `assistant` geben nur über `policy.emit` aus (dort zentral ANON,
Inventar-Test `tests/test_claude_access_anon.py`). **Neue Datenart, die zum Assistenten gehen kann**
(z. B. Kunden, Stammdaten): in `KnownEntities`/`load_known_entities` bzw. als Muster in ANON aufnehmen,
Testset `tests/anon_testset.py` ergänzen, Sicherheitsseite nachführen.

## Öffentliche Website (verbindlich)

- Preise, Abos, Pakete, Funktionsvergleich und Kundenliste kommen live aus der DB (`routes/public_catalog.py`); nie Zahlen, Preise oder Paketlisten fest in `website.json` oder Komponenten schreiben. Vereine erscheinen nur mit dem Adminportal-Schalter `show_on_website`, sonst nur in der gerundeten Anzahl.
- **Jede Feature-Version (x.y.0) braucht `website/content/<x.y.0>.json`** (kundenverständliche Zusammenfassung in allen Locales, optional Feature-Codes), angelegt als Entwurf (`"draft": true`) sobald `changelog.d/` Fragmente der Rubrik «Neu» enthält, beim Release ohne `draft`. Danach `python3 scripts/sync-website-content.py`; `--check` läuft in CI, Pre-Commit und Release-Workflow (RUNBOOK Abschnitt 3, «Website-Inhalte»).
- **Sicherheitsseite `/security`:** alle Aussagen kommen aus `website/content/security-claims.json` (Text je Locale, Status `vorhanden`/`geplant`/`betrieb`/`grenze`, Belege mit Pfad und Symbol bzw. Testname), nie fest in `page.tsx` oder `website.json`. `python3 scripts/check-security-claims.py` prüft die Belege und erzeugt `frontend/lib/website/security-claims.generated.json`; jede neue Feature-Version erzwingt eine erneute Prüfung (`version`).
- **Roadmap `/roadmap`:** Inhalte nur aus `website/content/roadmap.json` (Spalten Jetzt/Als Nächstes/Später, Texte je Locale), nie fest in der Seite. Sichtbar keine Versionen, Termine, Sicherheitsdetails oder Interna; Sicherheit nur als allgemeiner Satz mit Link auf `/security`. «Jetzt» trägt eine interne `target_version` und fällt beim Release automatisch heraus. `python3 scripts/sync-roadmap.py` (CI, Pre-Commit) prüft und erzeugt `frontend/lib/website/roadmap.generated.json`; neue Texte erst nach Freigabe durch den Nutzer veröffentlichen (`published`).
- **Benutzerdoku:** Neue Funktion (Fragment «Neu») → Benutzerdoku unter `docs-site/docs/benutzer/` im selben Change nachführen (Texte und Knopfnamen wortgleich aus `frontend/messages/de/*`, nur beschreiben, was im Code ist). Entfällt sie, steht im Fragment «Doku: nicht nötig – <Grund>». `scripts/check-docs-updated.py` warnt im PR (CI, nicht blockierend).
- **Öffentliches Register:** `security-audit/REGISTER.md` nennt nicht erledigte Einträge nur allgemein mit Zielversion (Checker in `check-security-claims.py`); Einzelheiten, Audit- und Nachtlaufberichte nie ins Repo, nur in den privaten Berichtsordner.

## Parallele Arbeit ohne Konflikte (verbindlich, seit 1.14)

- **Changelog:** nie `CHANGELOG.md` bearbeiten. Je Änderung eine Datei `changelog.d/<slug>.md` (Rubrik + Eintrag, Format
  `changelog.d/README.md`); `python3 scripts/changelog-assemble.py --preview` zeigt das Ergebnis, `--release X.Y.Z` setzt es
  beim Release zusammen (RUNBOOK Abschnitt 3). Der Text steht nur dort; Website, Release-Notes und Sicherheitsseite lesen daraus.
- **Benutzerdoku:** Neue Funktion (Fragment «Neu») → Benutzerdoku im selben Change nachführen (Details im Abschnitt «Öffentliche Website»).
- **Generierte Dateien** (`*.generated.*`, `permissions/route-map.json`, `docs/permissions-inventory.md`, Kopien wie
  `frontend/app/tokens.css`) nie mergen oder von Hand ändern: `./scripts/regen-all.sh` erzeugt alle neu (CI-Schritt
  «Generierte Dateien aktuell»). Einmalig pro Klon `./scripts/hooks/setup-merge-driver.sh` (Merge-Treiber `regen` nimmt «ours»,
  danach `regen-all.sh`). Verweise auf fremde Dateien nie mit Zeilennummern (nur Datei/Überschrift).
- **Migrationen:** immer `python3 scripts/new-migration.py <slug>` (nächste Nummer in 10er-Schritten, korrektes
  `down_revision`, Deploy-Testgerüst). CI `scripts/check-migration-chain.py`: genau ein Head, linear, Dateiname = revision.
  **Deploy-naher Test als Standard:** das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion; jede Migration mit
  Datenänderung bekommt einen Test nach `backend/tests/migration_deploy.py` (Stand des letzten Release-Tags -> head, mit
  Daten in allen berührten Tabellen, danach Rückbau und erneut Upgrade; Vorbild `test_migration_1_13_chain.py`).
  Einzeltests, die nur die Migrationsfunktion aufrufen, ersetzen ihn nicht.
- **Advisory-Lock-IDs:** nur im Register `backend/app/core/lock_ids.py` (Werte nie ändern, neue dort eintragen und importieren);
  `python3 scripts/check-lock-ids.py` (CI) verbietet doppelte Werte und Literale im Code.

## Prüfen

Projektabhängigkeiten und Projektbefehle laufen in Containern. Auf dem Host installiertes Node/Python dient auch Dev-Tools und ist kein Grund, Frontend- oder Backend-Abhängigkeiten auf dem Host zu installieren oder Projektbefehle dorthin zu verlagern.

- Typecheck/Tests Frontend: `docker compose exec frontend node_modules/.bin/tsc --noEmit` bzw. `.../vitest run`
- i18n (vor jedem Commit mit UI-Änderung): `python3 scripts/check-i18n-completeness.py`, `python3 scripts/check-i18n-hardcoded-text.py`, `python3 scripts/check-i18n-key-resolution.py` und `python3 scripts/check-terminology.py` (Organisation statt Verein), nach jeder Änderung an `i18n/locales.json` zusätzlich `python3 scripts/sync-i18n-config.py`
- Backend-Tests: `./scripts/test.sh backend` (parallel mit pytest-xdist, `HOCX_TEST_WORKERS`, danach die `serial`-Tests allein). Einzelne Dateien gezielt laufen lassen. Tests dürfen sich nicht auf die Reihenfolge oder Nebenwirkungen anderer Dateien verlassen; wer Rollen/Datenbanken anlegt, bekommt `pytest.mark.serial` (RUNBOOK §34).
- E2E-Stack (eigene DB, Wegwerf-Konten): `./scripts/e2e.sh up` / `test` / `down`
- E2E läuft gegen den Produktions-Build; einzelne Shards mit `E2E_SHARD=k/n`, mehrere Stacks nebeneinander mit `HOCX_STACK_SLOT=k` (RUNBOOK §34). Die CI teilt Backend in 6 und E2E in 4 Shards; die Required Checks `backend-tests` und `e2e-tests` sind Sammeljobs.
- Für visuelle Vergleiche Playwright-Screenshots gegen den E2E-Stack (`mcr.microsoft.com/playwright:v1.65.1-noble@sha256:…` - Image-Tag (per Digest gepinnt) muss `frontend/package.json`s `@playwright/test`-Version entsprechen, siehe `scripts/e2e.sh`), Light/Dark, 1440 und 390 px.
- Auf dem Test-Host (`/etc/hocx/environment` = `test`): nach einem Update Skill `testhost-abnahme` ausführen und selbst auswerten (`.claude/skills/testhost-abnahme/SKILL.md`).
- Zuerst die kleinste relevante Prüfung ausführen; vollständige Test- oder E2E-Suites nur, wenn sie für die Änderung sinnvoll sind.
- `docker builder prune`/`docker image prune -a` (oder `-f`-Varianten) nicht als Routine-Aufräumschritt während des Testens ausführen: `backend-test`/`abgabebox-backend-test`/`photo-analysis-worker-test` und `frontend-test`/`abgabebox-frontend-test` (`docker-compose.tests.yml`) sind bewusst so gebaut, dass ein unveränderter `requirements*.txt`/`package*.json` die pip-/npm-Install-Layer aus dem Docker-Build-Cache wiederverwendet statt neu zu installieren – ein Cache-Prune zwingt den nächsten `--build`-Lauf zur vollständigen Neuinstallation (mehrere Minuten) und kann bei `npm`/`pip` sogar andere (neuere) Paketversionen auflösen als die zuvor getestete, gecachte Schicht. Bei echtem Platzmangel gezielt alte, nicht mehr referenzierte Images/Volumes identifizieren statt pauschal zu pruning.

## Sonstiges

- Nichts committen oder pushen, ohne dass es verlangt wurde.
- Zugangsdaten der laufenden Dev-Instanz (`.env`) nicht auslesen oder weitergeben. Für Tests den E2E-Stack nutzen.