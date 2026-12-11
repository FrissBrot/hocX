# Externe Quellen, Zeitmarker, eCamp3 und Feiertage

Stand hocX 1.7. Benutzersicht: [Externe Quellen und Aktivitäten](../benutzer/externe-quellen.md).
Plan und belegte eCamp-Fakten: `audit-reports/plans/2026-11-27-1.7-connections-ecamp3.md`.

## Aufbau

| Schicht | Ort | Aufgabe |
|---|---|---|
| Anbieter-Adapter | `backend/app/services/connections/providers/` (`base.py`, `ecamp3.py`) | Lager-URL parsen, anmelden, Snapshot holen, in `MarkerRecord` normalisieren, Programmdatei lesen |
| Sync-Dienst | `services/connections/sync.py` | Anmeldemodi, Sitzung, Lauf je Verbindung, Backoff, Pause, Hintergrundjob, Schlüsselrotation |
| Zeitmarker | `services/connections/markers.py` | CRUD, CSV, Upsert/Tombstones eines Snapshots |
| Foto-Zuordnung | `services/connections/matching.py` | `photo_time_marker_link` (eine Zeile je Foto, `auto`/`manual`), gezielte Neuberechnung |
| Geheimnisse | `services/connections/secrets.py` | MultiFernet mit `CONNECTIONS_SECRET_KEY` (+ `_PREVIOUS`) |
| Routen | `api/routes/external_sources.py`, `api/routes/time_markers.py`, `api/routes/files.py::bulk_link_time_marker` | `integrations.manage` bzw. `photos.read` (lesen), `time_markers.manage` (Aktivitäten ändern), `photos.manage` (fest zuordnen) |
| Fake | `services/connections/fake_ecamp3.py` | eCamp-API in aufgezeichneter HAL-Form für Tests (kein Netz) |

Migration `0300_connections_time_markers.py`: `integration_connection`, `integration_source`,
`time_marker`, `photo_time_marker_link`, alle mit `tenant_id` und RLS, dazu die Berechtigung
`integrations.manage` (Standard: Rolle admin; `time_markers.manage` folgt in `0301_time_markers_manage.py`) und der Trigger, der beim Wegfall der einrichtenden
Person (`created_by` → NULL) Passwort und Sitzung löscht und die Verbindung pausiert.

Ein neuer Anbieter ist ein Adapter plus Registry-Eintrag (`providers/__init__.py`); der Sync-Dienst
kennt keine Anbieter-Details.

### Oberfläche (Design 2026-11-29)

`frontend/components/settings/external-sources-settings.tsx` (Seite, Verbindungskarten, Katalog
«Quelle hinzufügen»), `external-sources-connect.tsx` (Verbinden in Schritten: Weg › Anmeldung ›
Lager › Abgleich › Fertig bzw. Weg › Programmdatei › Fertig), `external-sources-dialogs.tsx`
(Abgleich, Programmdatei mit Anleitung, Einstellungen, Trennen), `external-sources-shared.tsx`
(Typen, `KNOWN_PROVIDERS`). Die Seite zeigt nur Anbieter aus `/api/integrations/providers`, die in
`KNOWN_PROVIDERS` stehen und Texte unter `tenantSettings.externalSources.providers.<key>` haben; der
Filter nach Anbieter erscheint erst ab zwei Anbietern mit Verbindungen. Weitere Anbieter sind nicht
geplant, es gibt bewusst keine Platzhalter.

Die Anleitung zur Programmdatei baut die Export-Links (`/api/camps/<id>/activities.jsonhal`,
`/api/camps/<id>.jsonhal`) aus einer eingefügten Lager-Adresse: `lib/integrations/ecamp.ts::parseCampId`
nimmt nur `https://<ECAMP3_HOST>/camps/<12 hex>` (Host aus der Provider-Antwort) oder die nackte ID.

`ConnectionRead.photo_count` (verschiedene zugeordnete Fotos der Verbindung, nur sichtbare, `null`
ohne `photos.read`) und `SourceRead.first_starts_at`/`last_ends_at` (Zeitraum der Aktivitäten, Wanduhrzeit)
füllen die Kennzahlen der Karte.

## Anmeldemodi

| `auth_mode` | Gespeichert | Abgleich |
|---|---|---|
| `once` | nichts (weder Passwort noch Sitzung) | `POST …/sync` mit Anmeldedaten im Body |
| `stored` | `secret_encrypted` (E-Mail + Passwort) und `session_encrypted` (Cookies), `consent_at`/`consent_by` | Job `connection_sync` nach `next_sync_at`, manuell ohne Body |
| `file` | nichts | `POST …/upload` mit Programmdatei(en) |

Ablauf `stored`: gespeicherte Sitzung wiederverwenden → abgelaufen: einmal `token/refresh` →
Refresh abgelehnt: mit gespeichertem Passwort neu anmelden → Anmeldung abgelehnt: Status
`needs_reauth`, Passwort und Sitzung gelöscht, `next_sync_at = NULL`, Audit `integration.login_failed`,
Benachrichtigung `integration.paused` (Kategorie `integrations`). Danach kein weiterer Versuch, bis
jemand das Passwort neu eingibt (`PATCH …/connections/{id}` mit `identifier`, `password`, `consent`).

Andere Fehler (Netz, 5xx, 429 mit `Retry-After`): Backoff 5/15/60/180 Minuten, nach 6 Fehlschlägen in
Folge Status `error` (pausiert, Passwort bleibt). Hat die einrichtende Person das Recht verloren oder
ist inaktiv, pausiert der Job vor jeder Anmeldung (`creator_no_permission`) und löscht das Passwort.

Rate-Limit je Anmeldung bei eCamp: 5 pro 10 Minuten je Person, 20 pro Stunde je Organisation. Ein Lauf je
Verbindung gleichzeitig (Zeilensperre, sonst 409 `sync_running`).

## Sicherheit

- Ausgehend nur über `cloud_import.http.SafeHttpClient` mit fester Host-Allowlist (`ECAMP3_HOST`,
  https, Port 443, keine automatischen Redirects). Die Lager-URL wird nur geparst, nie abgerufen;
  HAL-Links auf fremde Hosts werden abgelehnt (`bad_response`).
- Wechselt `ECAMP3_HOST`, sendet hocX gespeicherte Zugänge nicht an den neuen Host
  (`instance_changed`).
- Passwörter sind `SecretStr`, stehen nie in Antworten, Logs, Audit oder Benachrichtigungen;
  `ConnectionRead` kennt nur `has_stored_password`.
- Fremde und unbekannte IDs ergeben 404.
- Fotozähler der Aktivitäten (`photo_count`) zählen nur Fotos, die die Fotoliste der Person zeigt
  (`StoredFileRepository.visible_image_ids`: Reichweite «nur zugewiesene», lesbare Protokolle).
- Wird das Konto der einrichtenden Person gelöscht, leert der Trigger neben Passwort und Sitzung auch
  `account_label` (eCamp-Anmeldeadresse).
- Programmdateien: kaputtes, zu tief verschachteltes oder aufgeblähtes JSON ist ein Eingabefehler
  (`file_not_json`), kein Serverfehler.
- `activityResponsibles`, Kommentare und Profile aus eCamp werden nicht übernommen.

## Konfiguration

| Variable | Bedeutung |
|---|---|
| `CONNECTIONS_SECRET_KEY` (`_FILE`) | Schlüssel für gespeicherte Zugänge. Leer: «Passwort merken» ist nicht wählbar |
| `CONNECTIONS_SECRET_KEY_PREVIOUS` | alter Schlüssel während einer Rotation; der Job verschlüsselt neu (`reencrypt_pending`), danach leeren |
| `ECAMP3_HOST` | Hostname der eCamp-Instanz (Standard `app.ecamp3.ch`) |
| `ECAMP3_ENABLED` | `false` schaltet Anmeldung und Abgleich ab (Bestand bleibt lesbar) |

Job `connection_sync` (Dienst `job-worker`, `/admin/jobs`): fällige Verbindungen abgleichen,
pausieren, nach Schlüsselrotation neu verschlüsseln.

## Zeitmarker und Zuordnung

- Zeiten sind **Wanduhrzeit** («floating», gleiche Konvention wie `exif_taken_at`), `tz` hält die
  gemeinte Zone fest. eCamp liefert `+00:00`, meint aber lokale Zeit; der Adapter liest sie ohne
  Umrechnung. Die API gibt Zeiten ohne Offset aus (`2026-07-12T14:00`), das Frontend rechnet nie über
  `Date` um (`frontend/lib/photos/time-markers.ts`).
- **Kürzeste passende Aktivitäten** (Migration `0355_time_marker_single_link`): von allen Markern mit
  `starts_at <= t < ends_at` (wirksamer Aufnahmezeitpunkt: Korrektur vor EXIF, nie
  `created_at`/Uploaddatum) gelten nur die mit dem kleinsten Zeitrahmen `ends_at - starts_at`.
  Übergeordnete Aktivitäten zählen nicht, solange eine kürzere passt (die übergeordnete Zuordnung ist
  der Termin nach Datum). Fotos ohne Uhrzeit passen nur auf ganztägige Marker (Tag in
  `[starts_at::date, ends_at::date)`), auch dort gilt der kürzeste. Beispiel: 15.07. 11:00 →
  «Kräuterkunde» 10–12 Uhr, nicht «Hauptlager» 07.–20.07.
- **Parallele Programme:** mehrere gleich kurze passende Marker (z. B. vier Gruppen je 09:00–11:00)
  → das Foto gehört zu allen (eine Zeile je Marker, PK `(tenant_id, stored_file_id, marker_id)`
  bleibt). Zähler, Galerie-Filter und Suche zählen es bei jeder. Die Foto-Ansicht zeigt eine Zeile:
  `lib/photos/time-markers.ts::activityLabel` - längstes gemeinsames **Wort**-Präfix nach
  Normalisierung (NFC, Leerraum, Gross-/Kleinschreibung, Satzzeichen am Wortende und reine
  Trennzeichen wie «–», «/» egal, Programmnummer am Anfang wie «2.a» ignoriert), mindestens ein Wort,
  Schreibweise des ersten Titels (API sortiert nach Titel). «Zweitageswanderung Knochenknacker» +
  «Zweitageswanderung Bigfoots» → «Zweitageswanderung»; «Wanderung»/«Wanderweg» haben keinen
  gemeinsamen Teil (nur ganze Wörter). Ohne gemeinsamen Teil: «A, B, +2». Link auf die
  Aktivitätsseite nur bei einer einzigen Aktivität.
- Die Regel steht nur in den SQL-Funktionen `hocx_time_marker_relink_files`/`_markers` (0355; die
  Treffer-Bedingung `_MATCH` stammt unverändert aus 0300).
- **Gleich wie Termine** (`gallery_image.event_id`/`event_auto_linked`): Zustand `auto` (Regel) oder
  `manual` (fest, Mehrfachauswahl «Aktivität», `POST /api/files/bulk-time-marker-link` mit
  `mode=set|auto`, Recht `photos.manage` wie `bulk-event-link`; nur Fotos, fremde/gelöschte Aktivität
  404). Eine feste Zuordnung gilt für genau eine Aktivität und ist exklusiv: sie ersetzt alle
  automatischen (auch parallele) Zuordnungen des Fotos (`uq_photo_time_marker_link_manual`, höchstens
  eine feste je Foto; neben einer festen löscht `relink_files` jede automatische) und übersteht jede
  Neuberechnung; `auto` gibt sie an die Regel zurück. Die
  Foto-Ansicht zeigt die Aktivität wie den Termin als Zeile in «Details»
  (`components/photos/viewer/photo-viewer-activities.tsx`), ohne Bedienelemente.
- Neuberechnung gezielt: Aufnahmezeit geändert (Trigger auf `stored_file`, auch Rückgängig) → nur
  diese Fotos; Marker neu/geändert/Tombstone (`relink_markers`) → Fotos, die ihm zugeordnet sind (alter
  Zeitraum), ∪ Fotos im neuen Zeitraum (ein kleinerer Marker verdrängt einen grösseren). Fällt eine
  Zeile weg (Marker hart gelöscht, Verbindung mit Aktivitäten getrennt, feste Zuordnung zurückgegeben,
  Tombstone), ordnet der Statement-Trigger `trg_time_marker_link_refill` die Fotos sofort neu zu.
- Bestand bei 0355: `rejected` entfällt; `confirmed`, das die Aufnahmezeit ohnehin ergibt, entfällt
  (Regel entscheidet); `confirmed` gegen die Aufnahmezeit wird `manual` (bei mehreren der kürzeste
  Marker, dann späterer Beginn, dann kleinere ID); danach Neuberechnung aller Fotos der Mandanten mit Markern. Downgrade: `manual` → `confirmed`,
  alte Regel «alle Treffer».
- Snapshot: Upsert über `(source_id, external_id)`, Änderung über Inhalts-Hash (eCamp liefert keine
  Änderungszeit). Tombstone erst nach zwei vollständigen Läufen ohne den Eintrag; taucht er wieder
  auf, wird derselbe Datensatz reaktiviert.
- Abbildung eCamp: Camp → Quelle, Period → Marker `period` (ganztägig), ScheduleEntry → Marker
  `activity` (`external_id = se:<id>`, Titel = Aktivitätstitel ohne führende Programmnummer wie «7.1 »; die Nummer steht in `metadata.number`). Eine Activity mit zwei
  Terminen ergibt zwei Marker.
- Galerie: `GET /api/files?time_marker_id=…` (nur mit `photos.read`, fremde ID 404) zeigt die Fotos,
  deren Zuordnung diese Aktivität ist - dieselbe Menge wie `photo_count`. Ein Lager zählt darum nur
  Fotos ohne kleinere passende Aktivität.
- **Fotosuche:** `hocx_photo_search_refresh` nimmt den Titel der zugeordneten Aktivität (seit 0355
  die kürzesten; Bedingung `state <> 'rejected'` aus 0300 trifft jede Zeile, nicht gelöscht) in die starken Begriffe von `photo_search_doc` auf,
  Gewicht wie Termin und Album. 0300 ersetzt die Funktion auf dem Stand von 0260 (Keywords aus 0217,
  Ortsnamen aus 0260). Wer die Funktion später erneut ersetzt, muss vom Stand 0300 ausgehen.
  Trigger auf `photo_time_marker_link` und auf Titel/Löschung von `time_marker` bauen die
  betroffenen Suchdokumente neu.

## Rechte

| Recht | Wofür | Standard |
|---|---|---|
| `integrations.manage` | Verbindungen anlegen, abgleichen, trennen, Passwort hinterlegen | admin |
| `photos.read` | Aktivitäten und Zuordnungen sehen, Galerie-Filter | wie bisher |
| `time_markers.manage` | Aktivitäten anlegen, ändern, löschen, CSV | admin, writer; Migration 0301 gibt es jeder Rolle mit `photos.manage` |
| `photos.manage` | Fotos fest einer Aktivität zuordnen bzw. an die Regel zurückgeben (wie «Termin») | wie bisher |

Die Foto-Ansicht zeigt die Aktivität nur an (`GET /api/stored-files/{id}/time-markers`, höchstens ein Eintrag); `can_decide` und die Route zum Bestätigen/Ablehnen gibt es seit 0355 nicht mehr.

## Tests

`backend/tests/test_connections_ecamp3.py`, `backend/tests/test_time_markers.py`,
`backend/tests/test_migration_time_marker_single_link.py`, `frontend/e2e/photo-viewer.spec.ts`
(Aktivität in «Details»), `frontend/components/photos/photo-bulk-bar.test.tsx`,
`frontend/components/settings/external-sources-settings.test.tsx`,
`frontend/lib/photos/time-markers.test.ts`.

## Nicht in 1.7

Aktivitäten als Termine (Projektion/Übernahme), OAuth (wartet auf eCamp-Issue #9753).

## Feiertage und Schulferien (OpenHolidays, 1.9) {#openholidays}

Datenconnector zur [OpenHolidays API](https://openholidaysapi.org) (Lizenz **ODbL**, Namensnennung
«Daten: OpenHolidays API (ODbL)» in Oberfläche, Terminbeschreibung und Doku). Ziel sind **Termine**
(`event`), nicht Zeitmarker. Benutzersicht: [Feiertage und Schulferien](../benutzer/feiertage.md).

### API-Befunde (geprüft 2026-11-29, Swagger v1)

| Punkt | Befund |
|---|---|
| Zugang | öffentlich, kein Token, kein Rate-Limit-Header; Antworten `application/json` (auch `text/csv`, `text/calendar`) |
| Endpunkte | `/Countries`, `/Languages`, `/Subdivisions?countryIsoCode=`, `/Groups?countryIsoCode=[&subdivisionCode=]`, `/PublicHolidays`, `/SchoolHolidays` (`countryIsoCode`, `validFrom`, `validTo` Pflicht; `languageIsoCode`, `subdivisionCode`, `groupCode` optional), `…ByDate`, `/Statistics/…` |
| Zeitraum | höchstens **1095 Tage** je Anfrage (sonst 400 «The maximum date range is 1095 days»). hocX fragt je Kalenderjahr ab, das das Fenster berührt (Standard: 3 Jahre × 2 Arten = 6 Anfragen), und nur, wenn der zentrale Zwischenspeicher (Redis, siehe unten) den Schlüssel nicht frisch hat |
| Überschneidung | geliefert wird alles, was den Zeitraum berührt (Weihnachtsferien 2025/26 in 2025 und 2026) – IDs werden zusammengefasst |
| Sprachen | ohne `languageIsoCode` alle Sprachen in `name[]`/`comment[]` (Codes gross: DE, FR, IT, EN, teils RM); hocX wählt selbst (Sprache der Organisation → DE → EN) |
| CH-Regionen | `CH-ZH` (Kanton) › `CH-ZH-ZH` (Bezirk) › `CH-ZH-ZH-ZH` (Gemeinde); `/Subdivisions?countryIsoCode=CH` ≈ 650 KB, ≈ 2000 Knoten (24 h im Prozess zwischengespeichert, flach an die Oberfläche) |
| CH-Gruppen | 11 Schulgruppen in AI, AR, BE, GR, SO, ZH (`CH-ZH-VS` Volksschule, `-MS` Mittelschule, `-BS` Berufsfachschule, `CH-BE-EO` écoles obligatoires); Einträge ohne `groups` gelten für alle |
| Typen | `Public`, `Optional`, `Bank`, `School`, `BackToSchool`, `EndOfLessons` (letztere zwei = Stichtage, nie importiert); `temporalScope` `FullDay`/`HalfDay` mit `comment` (z. B. «ab 12:00 Uhr»); `regionalScope` National/Regional/Local; `nationwide` |
| Datenstand | Feiertage CH bis 2030, Schulferien teils bis 2033, Folgejahre oft unvollständig (2027/2028 weniger Kantone) |
| Fehler | unbekanntes Land → 200 mit `[]`; Validierung → 400 `application/problem+json` |

### Aufbau

- `services/connections/holidays/api.py` – `OpenHolidaysProvider` im Anbieter-Register
  (`providers/__init__.py`), Abruf nur über `SafeHttpClient` mit Host-Allowlist
  (`OPENHOLIDAYS_HOST`), Drosselung 2 Anfragen/s (Token-Bucket wie eCamp), Antworten ≤ 8 MB und
  ≤ 5000 Einträge, Redirects abgelehnt.
- `normalize.py` – Einstellung (`HolidayConfig`, in `integration_connection.config`), Filter und
  Zusammenfassen. Regel Region: Eintrag gilt, wenn `nationwide` oder eine `subdivision` gleich der
  gewählten Region oder ihr übergeordnet ist. Schulgruppen nur, wenn für den Kanton gewählt.
  Gleiche Art + Zeitraum + Name → ein Termin; `external_id = <art>:<von>:<bis>:<sha256(Art|Name EN)>`
  (sprachunabhängig).
- `sync.py` – Upsert über `integration_event_link`, Job `holiday_sync`, Einrichten/Ändern/Trennen.
- `fake.py` + `fixtures/` – aufgezeichnete echte Antworten (2026-11-29, gekürzt auf CH national,
  ZH, BE, LU, SO); im E2E-Stack über `CONNECTIONS_FAKE_PROVIDERS`.
- Routen: `routes/holiday_sources.py` (`/api/integrations/openholidays/options|preview|connections`),
  Abgleich und Trennen über die gemeinsamen `/api/integrations/connections/{id}/sync` und
  `DELETE …?keep_events=`. Die eCamp-Routen für Passwort, Upload und Quellen-Schalter lehnen
  Feiertags-Verbindungen mit `not_supported` ab.

### Datenmodell (Migration `0360_openholidays`)

- `event_category` `holiday` «Ferien & Feiertage» mit **fester ID 5** (globale Nachschlagetabelle,
  gilt für alle Mandanten; Backend `services/event_categories.py`, Frontend `lib/events/categories.ts`).
  Export/Import/Klonen übertragen die Kategorie über den Code.
- `integration_connection`: Anbieter `openholidays`, Modus `none` (CHECK: nur dieser Anbieter, nie
  Geheimnisse), Intervall bis 10080 min (wöchentlich), `config jsonb` (≤ 16 KB, keine Personendaten).
- `integration_source.mode = 'events'` (eine Quelle je Verbindung).
- `integration_event_link` (`tenant_id` NOT NULL, RLS `tenant_isolation`, Trigger: Termin im
  selben Mandanten): `external_id`, `event_id` (SET NULL = von Hand gelöscht), `content_hash`
  (zuletzt geschriebener Stand), `modified_at`, `missing_runs`.
- `calendar_feed.include_holidays` (Standard aus).

### Abgleich

- Fenster: Standard (ohne `config.months_ahead`, auch Bestandsverbindungen, keine Migration) 1.1. des
  laufenden bis 31.12. des übernächsten Jahres; wählbar rollierend heute bis heute + `months_ahead`
  Monate (3/6/12/18/24). Vergangenes bleibt.
- Zentraler Zwischenspeicher (`holidays/api.py`, Redis-Schlüssel `openholidays:v1:<host>:<art>:<land>:<jahr>`):
  nur öffentliche Rohdaten (alle Sprachen, ganzes Land), mandantenunabhängig und prozessübergreifend.
  24 h frisch, bei API-Ausfall bis 7 Tage als Rückfall, höchstens 2 MB je Eintrag, Single-Flight über
  eine Redis-Sperre (30 s). Das Plattform-Ratelimit (2/s) bleibt. Region, Gruppe und Sprache werden erst
  beim Normalisieren je Organisation angewendet.
- Termin von Hand geändert ⇔ Hash der besessenen Felder (Titel, Beschreibung, Daten, Zeiten,
  Kategorie, Ort, Tag, abgesagt) ≠ `content_hash` → `modified_at`, nie mehr überschrieben oder
  gelöscht. Teilnehmende/Rollen gehören nicht dazu.
- Termin-API: `EventRead.integration_source` = `{provider, managed}` (`services/event_sources.py`,
  Eigenschaft `Event.integration_source`, in `GET /events` und CSV-Import in einer Abfrage je Mandant
  vorgeladen, sonst je Termin nachgeladen; immer an `event.tenant_id` gebunden). Der Termin-Dialog
  zeigt daraus den Hinweis «nachgeführt» bzw. «von Hand geändert».
- Tombstone nach zwei vollständigen Läufen ohne Eintrag (nach geänderter Einstellung sofort).
  Termine mit Protokoll, Abgaben oder von Hand zugeordneten Fotos bleiben als eigene.
- Modus «normale Termine»: Kategorie `other`, Standard-Zyklen wie beim Anlegen, Fotozuordnung nach
  dem Commit (`sync_photos_for_event`). Wechsel auf «nur Info» entfernt Zyklen und automatische Fotos.
- Fehler: Backoff 5/15/60/180 min, nach 6 Fehlschlägen `error` («Pausiert») + Mail
  `integration.paused` + Audit `integration.sync_paused`; «Jetzt abgleichen» setzt fort.
- Job `holiday_sync` (job-worker, stündlich, Lock-ID 202600360, `/admin/jobs`). Keine eigene
  Systemprüfung: die Job-Überwachung meldet Ausfälle, Pausen gehen per Mail an die Organisation.

### Wirkung der Kategorie «Ferien & Feiertage»

| Stelle | Wirkung |
|---|---|
| Fotos (`photo_event_link_service`: `find_matching_event`, `_events_for_days`, `sync_photos_for_event`) | ausgeschlossen, bestehende Auto-Links werden gelöst |
| Statistik (`statistics_common.fetch_group_*`) | ausgeschlossen (auch mit Gruppen-Tag) |
| Anwesenheit/Bussen | nicht betroffen (kommen aus Protokollblöcken, Termine haben keine Personen) |
| Zyklen (`event_service._apply_default_cycle_assignments`, `apply_cycle_config_to_events`) | keine Zuordnung |
| Terminfilter (`event_filter.event_matches_filter`, Frontend `event-filter.ts`) | nur mit `include_holidays: true` – gilt für Terminliste (7), Sitzungsdatum (10), Matrix, «Pro Termin», Protokoll-PDF; Editor-Schalter «Ferien & Feiertage einbeziehen» |
| Document Studio (`EventSelectionParams.include_holidays`) | Terminliste/Kalender/Agenda/ICS nur auf Wunsch; Bindung «nächste Termine» nie |
| Kalender-Abo (`calendar_feed_service._event_entries`) | nur mit `include_holidays` |
| Terminliste (Frontend `event-manager.tsx`) | sichtbar mit Badge, eigener Seitenleisten-Filter, ausblendbar (localStorage) |
| Dashboard «Nächste Termine» (`use-dashboard-data.ts`) | ausgeschlossen |
| Fälligkeits-Termine (`routes/todos.py` due-events), Abgaben (`submission_repository.list_events_by_tag`), Aufgabenpakete, Word-Import | ausgeschlossen |
| Suche (Ctrl+K) | durchsucht keine Termine – keine Änderung |

### Konfiguration

| Variable | Bedeutung |
|---|---|
| `OPENHOLIDAYS_ENABLED` | Standard `true`; `false` schaltet Einrichtung und Abgleich ab (Termine bleiben) |
| `OPENHOLIDAYS_HOST` | Hostname der API (Standard `openholidaysapi.org`, nur https:443) |

### Tests

`backend/tests/test_holidays_normalize.py` (ohne DB: Parser, Regionen, Gruppen, Halbtage,
Mehrfachregionen, Sprachen, Allowlist), `backend/tests/test_connections_holidays.py` (DB: Upsert,
Idempotenz, manuelle Änderung, Tombstone, Backoff/Pause, Trennen, RLS, fremde IDs, Wirkung auf
Fotos/Statistik/Terminlisten/Kalender-Abo), Terminfilter-Katalog `tests/fixtures/event_filter_parity.json`,
`frontend/components/settings/holiday-sources.test.tsx`, E2E `frontend/e2e/external-sources-holidays.spec.ts`.

## Mitglieder aus hitobito (MiData, Jubla, Cevi, 1.11) {#hitobito}

Plan: `audit-reports/plans/2026-11-29-hitobito-plan.md` (inkl. Abschnitt 13 «Jubla»). Richtung nur
hitobito → hocX, nur lesend. Erstes Inkrement: nur Personen, nur Service-Token, Felder Vorname,
Nachname, E-Mail, Ein- und Austritt; Anzeigename immer «Vorname Nachname»; Gruppen nur als Filter;
keine Anlässe; in allen Abos (kein Feature-Eintrag).

### Aufbau

| Datei | Aufgabe |
|---|---|
| `services/connections/hitobito/instances.py` | feste Instanzen (`db.scout.ch`, `db.jubla.ch`, `db.cevi.ch`) + `HITOBITO_EXTRA_HOSTS`, Verbandsprofile (Ebenentyp, Rollenkategorien, nie gezählte Rollen) |
| `services/connections/hitobito/api.py` | JSON:API-Abruf: Token nur im Header `X-Token`, feste Pfade (`/api/roles`, `/api/groups`, `/api/role_types`, nie `.json`), Sparse Fieldsets, `links.next` nur gleicher Host/Pfad, Parser mit Allowlist (Vorname, Nachname, E-Mail; Rollen: Gruppe, Typ, Beginn, Ende) |
| `services/connections/hitobito/people.py` | Zuordnung, Vorschau, Abgleich, Konflikte, Einrichten, Trennen, Job `hitobito_sync` |
| `services/connections/hitobito/fake.py` | nachgebaute Instanz (Szenario `jubla_schar()`, Austritt-Automatik), Tests und E2E (`CONNECTIONS_FAKE_PROVIDERS`) |
| `api/routes/hitobito_sources.py` | Instanzen, Optionen (Ebenen/Gruppen/Rollen), Vorschau, Einrichten, Einstellungen/Token, Konflikte, Ignorierte |
| `frontend/components/settings/hitobito/*` | Verbinden-Dialog (`HitobitoConnectDialog`), Entscheidungen, Einstellungen, Trennen |

Abgleich «Jetzt abgleichen» und Trennen laufen über die gemeinsamen Endpunkte
(`POST /api/integrations/connections/{id}/sync`, `DELETE …/{id}`). Einstieg von aussen (z. B.
Einrichtungs-Assistent): `/tenant-settings/external-sources?connect=hitobito` öffnet den Dialog.

### Datenmodell (Migration `0520_hitobito_people`)

- `integration_connection`: Anbieter `hitobito`, `auth_mode = 'token'` (CHECK: Token-Modus genau für
  hitobito, nie eine Sitzung). Token verschlüsselt in `secret_encrypted` (`{"token": …}`, MultiFernet,
  `CONNECTIONS_SECRET_KEY`), nur mit `consent_at`. Auswahl in `config`: `layer_group_id`,
  `layer_name`, `group_ids[]`, `role_types[]`, `profile`, `role_types_hash`.
- `integration_source.mode = 'people'` (eine Quelle je Verbindung = hitobito-Ebene).
- `integration_person_link`: `external_id` ↔ `app_user_id` je Verbindung, `state`
  (`linked|ignored|pending`), `applied_values` (zuletzt übernommene Werte), `overrides` (Felder, die
  bei hocX bleiben), `roles_json` (nur Gruppe/Typ/Daten), `pending_values` (nur bei `pending`),
  `missing_count`, `last_seen_on`. FK `(tenant_id, app_user_id)` mit `SET NULL`; Trigger setzt den
  Link dann auf `ignored` und leert alle Werte (die Person wird nicht neu angelegt).
  `unlinked_user_id` (Migration `0640_hitobito_ownership`, nur bei `ignored`): bisheriges Mitglied
  nach «Verknüpfung aufheben», für «wieder verknüpfen».
- `integration_conflict`: offene Entscheidungen (`field`, `exit`, `return`, `email_login`, `match`).
- Beide Tabellen `tenant_id NOT NULL`, mandantengleiche FKs, RLS `tenant_isolation`.
- Trigger «einrichtende Person gelöscht»: auch für `token` (Token weg, `needs_reauth`).

### Regeln

- **Gezählte Rollen** = gewählte Rollentypen in gewählten Gruppen. Austritt-Rollen (`kind=alumnus`,
  `…::Alumnus`), Ehemaligen-Gruppen (`*AlumnusGroup`, `Ehemalige`), Versandadressen und
  `kind=future` sind nie wählbar (Server prüft die Auswahl erneut gegen hitobito). Jubla:
  Voreinstellung «Leitungsteam», Kinder per Häkchen (E9).
- **Zuordnung:** «sicher» nur bei gleicher E-Mail und gleichem Vor- und Nachnamen (genau ein Treffer,
  eine hocX-Person nie für zwei). Gleiche E-Mail allein ist nur ein Vorschlag (Geschwister mit
  Eltern-E-Mail). Im laufenden Abgleich: sicher → verknüpfen, kein Treffer → anlegen (ohne Login,
  Standardrolle), sonst `pending` + Entscheidung `match`.
- **Datenhoheit (1.12, `ownership.py`):** bei verknüpften Personen einer Verbindung im Zustand
  `active`/`error` sind Vorname, Nachname, Anzeigename, E-Mail, Eintritt, Austritt in hocX gesperrt.
  `ParticipantService.update_participant` (ausser `source="hitobito"`), `UserService._update_user_core`
  (Verwaltung) und `POST /users/me/email-change` antworten 409 `hitobito_managed` (`fields`,
  `instance`); unveränderte Werte gehen durch und werden dabei verworfen. Plattform-Admin
  (`actor=None`) ist die Ausnahme mit Audit `user.hitobito_managed_override` (nur Feldnamen). Lesend:
  `external_managed_fields`, `external_url` (`https://<host>/people/<id>`, nur zugelassene Hosts),
  `external_pending_email` in `ParticipantOverviewRead` und `UserRead`.
  Abgleich: hitobito-Wert gilt immer, keine `field`-Konflikte/`overrides` mehr (Altbestand löst der
  nächste Lauf auf, Zähler `ownership_resolved`). Leere Werte überschreiben nie. Eintritt nur nach
  vorne. E-Mail ohne Login direkt; mit Login nur über `account.request_email_change(...,
  source="hitobito")` (Link an die neue Adresse, Hinweis an die alte), je Adresse einmal
  (`applied_values.email_requested`; Rückkehr oder neue Adresse in hitobito verwirft die offene
  Anfrage), Hinweis `email_login` bis zur Bestätigung; Konten mit `*.manage`, `*.export` oder
  `participants.contacts` (`email_needs_approval`) erst nach «Bestätigung anfordern» (`access.manage`,
  Schutzregel 1, Step-up); ohne Mailversand nie. Alte `field`-Konflikte zur E-Mail eines Logins laufen
  ebenfalls über diesen Weg. Wiedereintritt (`return`) von Personen mit Login nur nach Bestätigung.
- **Verknüpfung aufheben / wieder verknüpfen:** `POST …/people/{link_id}/unlink`,
  `POST /integrations/hitobito/people/{participant_id}/unlink`, `POST …/people/{link_id}/relink`
  (`link` mit `participant_id` bzw. `reevaluate`), Liste `GET …/people?state=linked|ignored`. Aufheben
  verwirft eine offene Login-Adresse aus hitobito; Audit `integration.person_unlinked` /
  `integration.person_relinked` ohne Namen. Trennen der Verbindung verwirft sie ebenso.
- **Austritt:** fehlt eine verknüpfte Person im vollständigen Abruf, fragt hocX
  `filter[active][eq]=<last_seen_on>` nach und setzt `left_at = end_on`; ohne Ergebnis nach zwei
  Läufen `left_at = last_seen_on`. Haben alle gezählten Rollen ein (künftiges) Ende, wird es schon
  vorher übernommen. Personen mit `access.manage` (seit 1.12 nicht mehr alle mit Login): nur als
  Entscheidung `exit` (Bestätigen braucht `access.manage`). Wiedereintritt ≤ 30 Tage: Austritt zurück, Eintritt bleibt.
- **Unvollständiger Abruf** (Fehler auf einer Seite): nichts geändert, Backoff wie eCamp.
- **Token abgelehnt (401/403):** `pause_for_auth` (Token gelöscht, `needs_reauth`, Mail). Der Job prüft
  vor jedem Lauf, ob die einrichtende Person noch `integrations.manage` **und** `participants.manage`
  hat, sonst ebenso.
- **Obergrenzen:** 2000 Personen je Verbindung, 3 Verbindungen je Organisation, 40 Seiten je Abruf.

### Rechte und Datenschutz

- Alle hitobito-Routen: `integrations.manage` + `participants.manage`; E-Mails nur mit
  `participants.contacts`. «Jetzt abgleichen» und Trennen verlangen zusätzlich `participants.manage`.
- Rate-Limits: Abrufe mit Token 30/10 min je Person, 120/h je Organisation; «Jetzt abgleichen» 6/h je
  Verbindung.
- Token nie in Antworten, Logs, Audit, URLs. Audit nur Zähler (`integration.people_sync`,
  `integration.token_saved`, `integration.token_removed`, `integration.conflicts_resolved`).
- Datenauskunft: Abschnitt `external_links` (Verbindung, Instanz, ID, Zustand, seit, zuletzt,
  gepflegte/übersteuerte Felder).
- Trennen löscht Token, Links und Entscheidungen; Personen bleiben als gewöhnliche hocX-Personen.

### Konfiguration

| Variable | Bedeutung |
|---|---|
| `HITOBITO_ENABLED` | Standard `true`; `false` schaltet Einrichtung und Abgleich ab (Personen bleiben) |
| `HITOBITO_EXTRA_HOSTS` | weitere Instanzen (kommagetrennt, nur Hostnamen, https:443), z. B. Testumgebung `jubla.puzzle.ch` – nie produktiv |
| `CONNECTIONS_SECRET_KEY` | Pflicht für das Speichern des Tokens |

### Offene Annahmen (vor dem ersten echten Einsatz prüfen)

Form der Antwort von `/api/role_types`, Höchstwert `page[size]` (wir nutzen 200), `include=layer_group`
auf dem Rollen-Index, Rollennamen von Pfadi und Cevi (Profile dort zusätzlich per Bezeichnung).
Testweg (E10): lokale hitobito_jubla-Seeds → `jubla.puzzle.ch` über `HITOBITO_EXTRA_HOSTS` → Pilot-Schar
nur mit Vorschau.

### Tests

`backend/tests/test_connections_hitobito.py` (Klassifizierung Jubla/Pfadi/Cevi/Rückfall, Token nur im
Header, Vorschau/Geschwister, Einrichten, Feldhoheit, Konflikte, Austritt über `end_on` trotz
Austritt-Rolle, Austritt mit Login, Rollenwechsel, Eintritt nur nach vorne, Tombstone,
unvollständiger Abruf, fremder `links.next`, gelöschte Person, Token abgelehnt, Datenminimierung,
Host-Allowlist, Mandantentrennung, Datenauskunft, Trennen, Job),
`frontend/components/settings/hitobito/hitobito-connect-dialog.test.tsx`, E2E
`frontend/e2e/external-sources-hitobito.spec.ts`.

## hitobito: Anlässe und Lager (1.12) {#hitobito-anlaesse}

- Code: `backend/app/services/connections/hitobito/events_api.py` (Abruf, Belege im hitobito-Quellcode),
  `events.py` (Entscheide, Zuordnung, Abgleich, Regeln, Sperre), Routen `api/routes/hitobito_events.py`,
  Fake `fake_events.py`, Migration `0650_hitobito_events`, Job `hitobito_events_sync` (Lock 202600650).
- Endpunkte: `GET /api/events?filter[group_id][eq]=…&filter[after_or_on][eq]=…&include=dates`
  (Bereich `events`, sonst 403 über `ApiScopeAbility`), gezielt `filter[id][eq]=…` für verknüpfte
  Anlässe ausserhalb des Fensters (fehlt → `remote_state=deleted`), `GET /api/event_participations?
  filter[event_id][eq]=…&include=roles` mit Sparse Fieldsets `event_id,participant_id,participant_type`
  bzw. `type` (Bereich `event_participations`). Kein `include=person`: hitobito-Personen-IDs dienen nur
  dem Abgleich mit `integration_person_link` und werden nicht gespeichert.
- Abgesagt: nur `Event::Course` liefert `state` (`canceled`); Lager (`Event::Camp`) haben in der
  JSON:API keinen Zustand.
- Rollengruppen (`kind`) aus `app/models/event/role/*.rb` (leader/helper/participant) bzw. Wagons
  (`Event::Camp::Role::Coach` = weitere). Zuordnung `role_map`: Schlüssel Rollentyp oder `kind:<gruppe>`,
  Werte `{people, count}`; Zahlen = verschiedene aktive Teilnahmen mit einer zugeordneten Rolle.
- Sperre: `EventService.update_event` → `ManagedFieldsError` (409 `managed_by_hitobito`) für Felder aus
  `locked_fields(field_map, role_map)`, solange `state=linked`. Schreiben nur über
  `EventService.create_external_event`/`apply_external_values` (ohne Commit, Absage-Folgen, Zyklen).
- Termin in hocX gelöscht → Trigger `hocx_hitobito_event_link_check` setzt den Link auf `ignored`.
