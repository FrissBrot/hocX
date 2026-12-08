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

@design/DESIGN.md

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

Details, Bausteinverträge und Checkliste: `design/KEYBOARD_ACCESSIBILITY.md`, Befunde: `KEYBOARD_AUDIT.md`.
Bei **jeder** neuen oder geänderten interaktiven Oberfläche ohne ausdrückliche Nachfrage prüfen und
im selben Change sicherstellen:

- Alles ohne Maus bedienbar: Tab-Reihenfolge logisch, Enter/Leertaste/Escape/Pfeile wie im
  Bausteinvertrag, sichtbarer Fokus, nichts Unsichtbares im Tab-Fluss, keine Falle. Aktionen auf
  `onClick` (nie nur `onPointerDown`/`onMouseDown`), klickbare Fläche = `<button>`/`<a>`,
  Drag-and-Drop nur mit Tastatur-Alternative (`ReorderButtons` bzw. Alt+Pfeil).
- Gemeinsame Bausteine statt Nachbau (`Modal`, `useConfirm`, `Popover`/`ActionMenu`,
  `SearchableSelect`, `Tabs` …); eigene Overlays nur mit `lib/a11y`-Hilfen.
- Neue Tastenkürzel nur über die Registry `frontend/lib/keyboard/registry.ts` + `useShortcut`
  (Übersetzung in allen Sprachen, erscheint automatisch in der Hilfe «?»); kein eigener
  `keydown`-Listener auf `window`/`document`.
- Tests: Tastaturvertrag in Vitest (Verhalten, nicht Handler), neuer Workflow mit Tastaturschritt
  in Playwright. `python3 scripts/check-keyboard-a11y.py` muss `Tastatur-Regeln: ok` melden
  (Hook, Pre-Commit, CI; Altbestand in `scripts/keyboard-a11y-baseline.json` nur verkleinern).
  Ausnahme nur begründet mit `a11y-ok: <Begründung>` in derselben Zeile.

## Internationalisierung / i18n – VERBINDLICH

hocX ist eine mehrsprachige Anwendung (next-intl, ohne URL-Locale-Routing). Die aktuell unterstützten
Sprachen werden **ausschliesslich** aus `i18n/locales.json` bestimmt (Default: `de`) — generiert via
`python3 scripts/sync-i18n-config.py` nach `frontend/i18n/locale-config.generated.ts`,
`abgabebox-frontend/i18n/locale-config.generated.ts` und `backend/app/core/locale_config_generated.py`
(analog zu `design/tokens.css` + `sync-design-tokens.sh`: Quelle einmal ändern, Sync-Skript laufen
lassen, generierte Dateien nie von Hand editieren). Eine Sprachliste wie `["de", "en", "fr", "it"]`
darf an **keiner weiteren Stelle** im Code auftauchen — CI, Tests, Language Selector und
Backend-Validierung lesen immer aus dieser generierten Konfiguration.

Verbindliche Regeln:

1. Kein neuer benutzersichtbarer UI-Text wird direkt in React-/TSX-Komponenten geschrieben.
   Jeder neue Text braucht einen semantischen Translation Key (`participants.delete.confirmTitle`,
   nicht `text1`) in `frontend/messages/<locale>/<namespace>.json` bzw.
   `abgabebox-frontend/messages/<locale>/<namespace>.json`. Grosse Namespaces (`admin`, `tenantSettings`,
   `documentStudio`, `documentPdf`, `templates`, `website`) liegen als Ordner `messages/<locale>/<namespace>/<teil>.json`
   (Ziel unter ca. 500 Zeilen je Teil, nach Funktion geschnitten); die Teile werden tief zu einem Namespace
   zusammengeführt, die Keys bleiben `<namespace>.<key>`, ein doppelter Key ist ein Fehler. Neuer Key: in den
   passenden Teil, in allen Sprachen **dieselbe Datei**. Lader: `frontend/i18n/load-messages.ts` (Tests,
   `request.ts`), `scripts/i18n_catalog.py` (Skripte); nie `messages/<locale>/<ns>.json` direkt lesen.
2. Bei jeder neuen Funktion/UI-Änderung müssen im selben Change Übersetzungen für **alle** aktuell
   registrierten Sprachen ergänzt werden (`python3 scripts/check-i18n-completeness.py` muss „ok"
   melden) — auch wenn der Auftrag Mehrsprachigkeit nicht ausdrücklich erwähnt. Eine UI-Aufgabe gilt
   nicht als abgeschlossen, solange Übersetzungen fehlen.
3. Client-Komponenten: `useTranslations("<namespace>")` aus `next-intl`. Async Server Components
   (`page.tsx` ohne `"use client"`): `getTranslations("<namespace>")` aus `next-intl/server`. Reine
   Hilfsfunktionen/Modul-Konstanten ohne eigene Komponente (z.B. `section-tabs.ts`) nehmen `t` als
   Parameter entgegen, statt selbst einen Hook aufzurufen — siehe `app-shell-nav.ts::formatRoleLabel`
   und `section-tabs.ts` als Vorbild.
4. Variablen und Pluralisierung immer über ICU-Syntax (`t("key", { count })` mit
   `"{count, plural, one {...} other {...}}"`), nie String-Konkatenation.
5. Datum/Zeit/Zahlen: `formatDateTime`/`formatTime`/`formatWeekdayDate`/`formatRappen` aus
   `frontend/lib/utils/format.ts` nehmen optional die aktuelle UI-Locale (`useLocale()`) entgegen.
   Ausnahme bewusst: `formatDate`/`formatDateInputValue`/`DateInput` bleiben **immer** `TT.MM.JJJJ`
   (siehe `design/DESIGN.md` Abschnitt 6 — das ist ein festes Eingabeformat, keine Sprachfrage).
6. Sprachauswahl persistiert für eingeloggte Nutzer in `app_user.preferred_language` (Pydantic-
   validiert gegen die zentrale Locale-Liste, siehe `backend/app/schemas/user.py`) und wird bei
   Login/Session-Abruf/Self-Update serverseitig in den Cookie `hocx_locale` gespiegelt
   (`issue_locale_cookie` in `backend/app/core/security.py`) — Priorität bei der Ermittlung:
   gespeicherte Präferenz → Cookie → Browser-Sprache → Default. Eine unbekannte/nicht unterstützte
   Locale fällt immer auf `de` zurück, bricht nie die Anwendung.
7. Prüfungen vor Abschluss jeder UI-Aufgabe (siehe auch Abschnitt „Prüfen" unten):
   `python3 scripts/check-i18n-completeness.py`, `python3 scripts/check-i18n-hardcoded-text.py`
   und `python3 scripts/check-i18n-key-resolution.py` müssen „ok" melden. Ein echter Fund im
   Hardcoded-Text-Check wird übersetzt; ein False Positive (kein UI-Text) wird mit
   `// i18n-ok: <Begründung>` in derselben Zeile markiert. Completeness/Hardcoded-Text prüfen nur
   Key-Parität zwischen Locales bzw. hartcodierten Text — ein `t("key")`-Aufruf, der syntaktisch
   korrekt aussieht, aber den falschen Namespace oder einen nicht existierenden Key trifft (z. B.
   `useTranslations("nav")` gefolgt von `t("breadcrumbNav")`, obwohl der Key in `common.json`
   liegt), fällt erst zur Laufzeit mit next-intls `MISSING_MESSAGE` auf — das deckt
   `check-i18n-key-resolution.py` ab, mit der bekannten Grenze, dass mehrstufige
   Parameter-Weiterleitung (TFunc-Muster, siehe unten) nicht immer statisch auflösbar ist; solche
   Fälle werden übersprungen statt geraten, nie als Fehlalarm gemeldet.
8. Neue Sprache hinzufügen: ausschliesslich `i18n/locales.json` ergänzen, `sync-i18n-config.py`
   laufen lassen, dann für jeden registrierten Namespace eine `messages/<neue-locale>/<namespace>.json`
   anlegen. Language Selector, CI und Tests erkennen sie danach automatisch — kein Code in
   Komponenten, CI-Workflows oder Testdateien wird dafür angepasst.
9. Bei UI-Reviews explizit auf i18n-Vollständigkeit achten (fehlende Keys, hart codierte Strings,
   fehlende Pluralregeln).
10. **Begriffe: Sichtbare Texte sagen «Organisation», nicht «Verein»** (en organisation, fr
   organisation, it organizzazione) - in App, Abgabebox, Mails, Dokumenttexten, Website und
   Benutzerdoku. Rechtstexte (`legal.json`-Body, AVV) nur nach fachlicher Prüfung. Liste und
   Ausnahmen: `i18n/terminology.json`; `python3 scripts/check-terminology.py` vor jedem Commit mit
   UI-/Mail-Text (läuft auch im Pre-Commit und in der CI). Code-Bezeichner bleiben unverändert.
   Ebenso: nie «hitobito» in sichtbaren Texten, sondern der Name der verbundenen Datenbank
   (MiData, jubla.db, cevi.db bzw. Verbindungsname; Fallback «Mitgliederdatenbank»), per Platzhalter
   `{source}` aus `instances.display_name()` bzw. `lib/integrations/hitobito-source.ts`. Einzige
   Ausnahme: Kategorie-Überschrift in Einstellungen › Externe Quellen.

## Berechtigungen / RBAC (verbindlich)

hocX prüft Rechte über systemseitig definierte Berechtigungen, nicht über Rollen-Codes. Ein Konto hat
eine oder mehrere Rollen seines Mandanten (`tenant_role`, `user_role`); vier Standardrollen
(`admin`, `writer`, `kassier`, `reader`) legt ein Trigger für jeden Mandanten an, `admin` hat immer
alle Berechtigungen. Details: `docs/RBAC_ARCHITECTURE_PROPOSAL.md`.

- Quelle der Berechtigungen ist ausschliesslich `permissions/catalog.json` → `python3 scripts/sync-permission-catalog.py`
  (generiert `backend/app/core/permissions_generated.py` und `frontend/lib/permissions.generated.ts`, nie von Hand
  editieren; CI prüft mit `--check`).
- Backend: `require_permission(user, P.X)` im Routenrumpf, `user.can(P.X)` für Verzweigungen. Frontend nur zur
  Benutzerführung: `can(session, "x.y")` aus `frontend/lib/permissions.ts`. Nie `"admin"`/`"writer"` vergleichen.
- Neue Berechtigung: Katalog ergänzen, Sync, Migration fügt sie in `permission` ein und den passenden
  Standardrollen hinzu (auch in `hocx_seed_tenant_roles`), Übersetzungen `roles.permissions.<bereich>.<aktion>.label/description`
  in allen Locales.
- Rollen ändern/zuweisen nur über `services/role_service.py` (Schutzregeln, Savepoint-Guard).
- Durchgesetzt wird das automatisch:
  - `check-security-rules.py` (Hook, Pre-Commit, CI) meldet Rollen-Code-Vergleiche
    (`role-code-comparison`) und Schreibzugriffe auf Rollentabellen ausserhalb von `role_service.py`
    (`role-write-outside-role-service`). Ausnahme nur begründet mit `# rbac-ok: <Begründung>`.
  - `sync-permission-catalog.py --check` verlangt zu jedem Key Übersetzungen in allen Locales, eine
    Migration und mindestens eine Prüfung im Backend.
  - `tests/test_route_permission_inventory.py` schlägt fehl, wenn eine Route keine Prüfung hat.
- **Rechte-Übersicht:** `permissions/route-map.json` (Route → geprüfte Berechtigung) wird generiert
  und eingecheckt. Nach jeder Änderung an Routen oder Prüfungen `python3 scripts/sync-route-permissions.py`
  ausführen; CI und Pre-Commit prüfen mit `--check`. Den Diff dieser Datei vor dem Commit bewusst
  lesen: eine wegfallende `requires`-Prüfung oder eine neue `note`-Ausnahme gehört begründet in die
  Commit-Nachricht.
- Wöchentlich prüft `.github/workflows/rbac-audit.yml` den Stand von `main` erneut (RBAC-, RLS- und
  Inventar-Tests, ganze Suite im RLS-Testmodus, E2E `rbac-roles`, Übersicht und Katalog); jede PR
  prüft eine Teilmenge im RLS-Testmodus (CI-Job `backend-rls`, Liste `RLS_PR_TESTS` in `ci.yml`).

## Abo-Features / Entitlements (verbindlich)

Buchbare Produkt-Features (was ein Mandant im Abo hat) sind von Berechtigungen (was ein Benutzer darf)
getrennt. Details: `docs/FEATURE_ENTITLEMENT_ARCHITECTURE.md`, Produktstruktur: `docs/PRODUCT_MODULE_ARCHITECTURE.md`.

- Einzige Quelle ist `permissions/features.json` → `python3 scripts/sync-feature-catalog.py` (generiert
  `backend/app/core/features_generated.py` und `frontend/lib/features.generated.ts`; CI und Pre-Commit prüfen mit `--check`).
- Backend: nach `require_permission` zusätzlich `require_feature(user, F.X, write=...)`; `write=False` nur für reine
  Lese-Endpunkte (gilt dann auch im Nur-Lesen-Zustand nach einem Downgrade). Hintergrundjobs prüfen
  `tenant_feature.access == 'full'` selbst. Frontend nur zur Benutzerführung: `featureAccess(session, "x")`.
- Neues Feature: Eintrag in `features.json`, Sync, Migration (Tabelle `feature`, Bestandsschutz-Backfill für bestehende
  Mandanten, `plan_feature`), Prüfungen, Übersetzungen `common.features.<code>` und `common.featureDescriptions.<code>` in allen Locales (Vorrang vor den deutschen DB-Werten, `lib/feature-labels.ts`).
- Downgrade löscht nie Daten: `downgrade: read_only` (lesen ja, ändern nein) oder `blocked` (nur für Dienste wie Domains).
- Keine Feature-Flags für einzelne Buttons oder Einstellungen; Grundfunktionen (Datenschutz, Export, Standardrollen) nie an ein Abo binden.

## Zentrale Fehlererfassung (verbindlich)

Unerwartete Backend-Fehler laufen in `system_error_log` zusammen und werden ausschliesslich im Platform-Admin-Panel angezeigt (`backend/app/core/error_log.py`, Tabelle `system_error_log`; für `abgabebox-backend` analog über `insert_error_log` in `abgabebox-backend/app/repository.py`). Das passiert **automatisch**, aber nur solange der folgende Kettenmechanismus nicht unterbrochen wird:

- Der globale `Exception`-Handler in `main.py` fängt alles, was eine Route nicht selbst behandelt hat, und loggt es (Sicherheitsnetz).
- Der globale `HTTPException`-Handler loggt zusätzlich jede Route, die eine unerwartete Exception abfängt und als `raise HTTPException(status_code=..., detail="<kuratierte Meldung>") from exc` weiterwirft — er prüft `exc.__cause__`. **Ohne `from exc` (bzw. `from e`) ist `__cause__` immer `None` und der Fehler verschwindet spurlos**, obwohl die Response unverändert aussieht. Das ist der häufigste Bugtyp hier: beim Refactoring von `except ...: raise HTTPException(...)` das `from exc` zu vergessen.
- `ValueError` ist die Konvention für bereits kuratierte, erwartete Validierungsfehler und wird bewusst NICHT geloggt — nur andere Exception-Typen zählen als „unerwarteter Fehler“.

Beim Schreiben oder Ändern von Backend-Code (Routen, Services) gilt deshalb:

1. Jedes neue/geänderte `except Exception as exc: raise HTTPException(...)` bekommt **immer** `from exc` (nie nacktes `raise HTTPException(...)`, nie `raise HTTPException(...) from None`, ausser der Fehler ist wirklich erwartet/kuratiert).
2. Code, der **ausserhalb** eines HTTP-Request/Response-Zyklus läuft — Background-Loops (`app/core/background_loops.py`, `abgabebox-backend/app/main.py::quarantine_cleanup_loop`), WebSocket-Handler (`collaboration_ws.py`), Queue-/Batch-Worker, `asyncio.create_task`, Startup/Lifespan-Tasks — wird von den globalen Handlern **nicht** erreicht (Starlettes `ExceptionMiddleware`, die `@app.exception_handler` trägt, greift nur im `http`-Scope, nie bei WebSockets oder Tasks ausserhalb eines Requests). Dort muss jeder `except Exception`-Block, der den Fehler nicht weiterwirft, ihn explizit selbst loggen: `record_system_error(db, exc=exc, tenant_id=..., actor_email=...)` in `backend/`, `insert_error_log(db, tenant_id=None, request_method=None, request_path=None, status_code=None, ...)` in `abgabebox-backend/` (Muster siehe `background_loops.py`, `collaboration_ws.py::_record_ws_error`, `abgabebox-backend/app/main.py::_record_background_error`).
3. **`source` nie selbst überschreiben.** `system_error_log.source` hat ein DB-`CHECK` (`ck_system_error_log_source`, siehe `sql/baseline_schema.sql`), das nur `"backend"` und `"abgabebox-backend"` erlaubt — genau die zwei Werte, die die Frontend-Filterliste (`admin-error-log.tsx`, `SOURCE_LABELS`) kennt. `record_system_error(...)`/`insert_error_log(...)` immer mit dem Default aufrufen, nie ein drittes `source=` erfinden (z. B. `"background_loop"`): ein abweichender Wert lässt den `INSERT` an der `CHECK`-Constraint scheitern, was `record_system_error` selbst abfängt (rollback + nur `logger.exception`) — der Fehler verschwindet dann für den Aufrufer unsichtbar ein zweites Mal, obwohl der Code "sich richtig anfühlt". Genau dieser Bug (`source="background_loop"` in `background_loops.py`) war die Hauptursache dafür, dass sämtliche Wartungs-Loop-Fehler nie in der Admin-Page ankamen — bei jeder neuen `source=`-Angabe zuerst die Constraint in `sql/baseline_schema.sql` prüfen, nicht raten.
4. Ein `except Exception`-Block, der eine Exception **schluckt** (nur `logger.exception(...)`, `pass`, oder in eine Ergebnisliste/Toast-Text umwandelt, ohne erneut zu raisen) — auch innerhalb eines Requests — verliert den Fehler ebenfalls für `system_error_log`. Sofern es sich nicht um einen bewusst harmlosen Best-Effort-Fall handelt (z. B. optionale EXIF-Metadaten, DNS-Lookup mit Fallback), zusätzlich `record_system_error(...)`/`insert_error_log(...)` aufrufen.
5. Nach jeder Änderung an einem `except Exception`-Block in `backend/`/`abgabebox-backend/` kurz gegenprüfen: landet ein hier auftretender, bislang unbekannter Fehler tatsächlich in `system_error_log` (inkl. eines Blicks auf den tatsächlich verwendeten `source`-Wert), oder wird die Kette (raise mit `from exc` / expliziter Logging-Call / Constraint) unterbrochen?

## Hintergrundjobs (verbindlich)

Jeder periodische Job erscheint unter `/admin/jobs` und braucht dafür drei Dinge im selben Change:

1. Einen Eintrag in `backend/app/core/job_registry.py` (`JOB_DEFINITIONS`: Takt, Kategorie, `max_silence_seconds`). Backend-Loops zusätzlich mit eindeutiger Lock-ID in `BACKGROUND_LOCK_IDS` und Aufruf `run_advisory_locked_loop(name="<job>", ...)` – das meldet jeden Lauf automatisch. Lock-IDs anderer Dienste auf derselben DB (abgabebox) gehören in `EXTERNAL_LOCK_IDS`.
2. Übersetzungen `admin.jobs.jobNames.<job>.title/description` in allen Locales (`frontend/messages/<locale>/admin.json`).
3. Dienste ausserhalb des Backends (abgabebox, Worker, künftige Host-Cronjobs) melden über die SQL-Funktionen `record_job_run`/`record_job_start`/`record_job_heartbeat` (Migration `0105_system_job_status.py`), nie per direktem `INSERT`. Ein Job, der meldet, aber nicht registriert ist, erscheint als „Nicht registriert“.

Meldungen erst schreiben, nachdem Lock-Verbindung und Session des Ticks freigegeben sind (siehe Kommentar in `run_advisory_locked_loop`), sonst erschöpft der gleichzeitige Start aller Loops den Connection-Pool.

Host-Cronjobs immer über `scripts/run_job.sh <job> <befehl>` starten (meldet Läufe, siehe RUNBOOK Abschnitt 10).

## Systemmonitoring (verbindlich)

`/admin/system` und die ntfy-Alarme beruhen auf `backend/app/services/system_health_service.py` (Sammeln, Schwellwerte) und `system_alert_service.py` (Probleme ableiten, entprellen, benachrichtigen). Beim Erweitern:

- Neue Dienst-Prüfung: in `collect_checks` ergänzen, deutscher Titel/Text für ntfy in `system_alert_service.py` (`_CHECK_TITLES_DE`, `_CHECK_PROBLEM_TITLES_DE`, `_check_message`) und Übersetzungen `admin.system.checks.<key>.title/detail/problem` in allen Locales. Zahlen in `detail` immer als `{param, number}`.
- Probleme haben stabile Schlüssel `<quelle>:<subjekt>[:<zusatz>]` und einen `reason`; die Oberfläche übersetzt über `admin.system.problems.<quelle>.<reason>` - neue Gründe dort ergänzen.
- Das Backend bekommt nie den Docker-Socket, nur den `docker-socket-proxy` (nur GET auf Container) im internen Netz `docker-api`. Keine weiteren Proxy-Rechte (`POST`, `EXEC`, ...) freischalten.

## Öffentliche Website (verbindlich)

- Preise, Abos, Pakete, Funktionsvergleich und Kundenliste kommen live aus der DB (`routes/public_catalog.py`); nie Zahlen, Preise oder Paketlisten fest in `website.json` oder Komponenten schreiben. Vereine erscheinen nur mit dem Adminportal-Schalter `show_on_website`, sonst nur in der gerundeten Anzahl.
- **Jede Feature-Version (x.y.0) braucht `website/content/<x.y.0>.json`** (kundenverständliche Zusammenfassung in allen Locales, optional Feature-Codes), angelegt als Entwurf (`"draft": true`) sobald `[Unveröffentlicht]` neue Funktionen hat, beim Release ohne `draft`. Danach `python3 scripts/sync-website-content.py`; `--check` läuft in CI, Pre-Commit und Release-Workflow (RUNBOOK Abschnitt 3, «Website-Inhalte»).
- **Sicherheitsseite `/security`:** alle Aussagen kommen aus `website/content/security-claims.json` (Text je Locale, Status `vorhanden`/`geplant`/`betrieb`/`grenze`, Belege mit Pfad und Symbol bzw. Testname), nie fest in `page.tsx` oder `website.json`. `python3 scripts/check-security-claims.py` prüft die Belege und erzeugt `frontend/lib/website/security-claims.generated.json`; jede neue Feature-Version erzwingt eine erneute Prüfung (`version`).

## Parallele Arbeit ohne Konflikte (verbindlich, seit 1.14)

- **Changelog:** nie `CHANGELOG.md` bearbeiten. Je Änderung eine Datei `changelog.d/<slug>.md` (Rubrik + Eintrag, Format
  `changelog.d/README.md`); `python3 scripts/changelog-assemble.py --preview` zeigt das Ergebnis, `--release X.Y.Z` setzt es
  beim Release zusammen (RUNBOOK Abschnitt 3). Der Text steht nur dort; Website, Release-Notes und Sicherheitsseite lesen daraus.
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