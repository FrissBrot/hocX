# Benachrichtigungen

Zentraler, einheitlicher Weg, um Personen zu benachrichtigen. Heute nur per E-Mail (SMTP), später
weitere Kanäle. Code: `backend/app/notifications/`, Migrationen `0170_notifications` und `0171_account_tokens`.

## Entscheidungen (2026-11-11)

| Frage | Entscheidung |
|---|---|
| Versand | SMTP, konfiguriert in `/admin/notifications` (Passwort verschlüsselt per `secret_crypto`, kein Env-Secret) |
| Absender | eine hocX-Adresse; der Vereinsname steht im Betreff und im Text |
| Personen ohne Login | nur, wenn ein Admin es bei der Person einschaltet (`app_user.notify_without_login`) |
| Menge | bewusst wenig: Sammelnachrichten, jede Erinnerung je Aufgabe nur einmal |
| Aufgaben aus Protokollen | erst beim Abschluss des Protokolls, alle offenen auf einmal |
| Aufgaben ohne Protokoll | beim Erstellen bzw. neu Verantwortlichen (10 Minuten Bündelungsfenster) |
| Erinnerungen | täglich ab 07:00: «fällig in 3 Tagen» und «seit gestern überfällig», je einmal |

## Ablauf

1. **Veröffentlichen:** Fachcode ruft `notifications.publish(db, kind=..., tenant_id=..., recipient_ids=..., subject_id=..., dedupe=...)`
   in seiner eigenen Transaktion auf. Bei einem Rollback wird nichts verschickt. `dedupe` macht eine
   Benachrichtigung je Empfänger einmalig (Unique-Index `uq_notification_dedupe_key`).
2. **Warteschlange:** Tabelle `notification` (eine Zeile je Empfänger, `deliver_after`, Status
   `pending/sent/skipped/failed`). Sie ist zugleich Versandprotokoll (90 Tage, dann gelöscht) und
   steht im Datenschutz-Export der Person.
3. **Versand:** Loop `notification_dispatch` im job-worker (jede Minute). Je Empfänger und Gruppe
   eine Mail. Vor dem Versand wird neu geprüft:
   - Konto aktiv, gleicher Mandant, E-Mail vorhanden, Login oder `notify_without_login`
   - Kategorie in den Einstellungen der Person nicht abgeschaltet (`notification_preference`)
   - Eintrag noch aktuell (Aufgabe offen, Person noch verantwortlich, Fälligkeit unverändert)
   Übersprungenes bekommt einen `skip_reason`. SMTP-Fehler: Wiederholung nach 5, 15, 60, 240 Minuten,
   danach `failed`. Ist der Versand aus, verfallen Einträge nach 7 Tagen (`email_disabled`).
4. **Abgabe eingegangen:** Die Abgabebox schliesst Abgabe-Aufgaben über den Datenbank-Trigger
   `trg_sync_todo_status` (Migration 0164), ohne Code im Backend. Der Versand-Loop sucht deshalb vor
   jedem Durchlauf erledigte Abgabe-Aufgaben der letzten 24 Stunden mit passender Einreichung und
   ohne Benachrichtigung für diesen Abschluss (`todos.scan_submission_done`). Schliesst der
   Abgleich im Backend (`submission_service.sync_submission_todos`), meldet er direkt. Von Hand
   erledigte Aufgaben haben keine passende Einreichung und lösen nichts aus.
5. **Zeitgesteuert:** Loop `todo_reminders` (alle 30 Minuten, wirkt ab 07:00 Ortszeit) legt die
   Erinnerungen idempotent an.

## Katalog

`backend/app/notifications/catalog.py` ist die einzige Stelle für Arten und Kategorien:

| Art | Kategorie | Gruppe (eine Mail) | Verzögerung |
|---|---|---|---|
| `todo.assigned` | `todo_new` | `todo.new` | 10 Minuten |
| `todo.due_soon` | `todo_reminders` | `todo.reminder` | – |
| `todo.overdue` | `todo_reminders` | `todo.reminder` | – |
| `todo.submission_done` | `todo_submissions` | `todo.done` | 2 Minuten |
| `account.password_reset` | `account` (Pflicht) | `account.password_reset` | – |
| `account.invite` | `account` (Pflicht) | `account.invite` | – |
| `security.password_changed`, `security.mfa_added`, `security.mfa_removed` | `account` (Pflicht) | `account.security` | – |
| `export.ready`, `export.failed` | `exports` | `export` | – |
| `fine.upcoming` | `fines` | `fine.upcoming` | – |
| `fine.issued` | `fines` | `fine.issued` | 10 Minuten |
| `platform.subprocessors_changed` | `platform_notices` (Pflicht, `settings.manage`) | `platform.subprocessors` | – |
| `platform.dpa_published` (1.10, entfällt nach Annahme) | `platform_notices` (Pflicht, `settings.manage`) | `platform.dpa` | – |
| `platform.privacy_breach` (1.10, je Verein) | `platform_notices` (Pflicht, `settings.manage`) | `platform.privacy_breach` | – |

| `event.reminder` (1.19, Roadmap D2) | `event_reminders` | `event.reminder` | – |
| `event.invitation` (1.19, D3) | `meeting_mail` | `meeting.invitation#<Versand>` | – |
| `protocol.sent` (1.19, D3) | `meeting_mail` | `meeting.protocol#<Versand>` | – |
| `submission.received` (1.19, D4) | `submission_arrivals` (`submissions.read`) | `submission.received` | 10 Minuten bzw. 18:00 |
| `time.week_open` (1.19, Zeit-Reste) | `time_reminders` (`time.track`) | `time.week_open` | – |

**Versandzeitpunkt und Gruppe je Vorgang (1.19, Roadmap D0):** `publish(..., deliver_after=<Zeitpunkt>)`
legt einen festen Versandzeitpunkt fest (nie früher als die Wartezeit der Art; z. B. die gesammelte
Abgaben-Meldung um 18:00 über `core/swiss_date.next_swiss_time`). `publish(..., group_suffix=<Vorgang>)`
speichert die Gruppe als `<gruppe>#<vorgang>`: je Vorgang (Versand einer Einladung) eine eigene Mail, die
nie mit einer anderen verschmilzt; Lader (`ITEM_LOADERS`) und Texte gelten für die Katalog-Gruppe
(`catalog.base_group`). Anhänge reicht ein Renderer über `Rendered.attachments` an den Versand weiter.
Zeit-Helfer in Schweizer Zeit (Sommerzeit): `swiss_datetime`, `next_swiss_time`, `swiss_time_reached`.

Kategorien schalten Personen im Profil (Reiter «Benachrichtigungen») ein oder aus; Standard ist ein.
Die Kategorie `account` ist Pflicht (`configurable=False`): sie erscheint nicht in den Einstellungen und
erreicht die Person immer. Einladungen (`account.invite`) gehen auch an Konten ohne Login
(`GROUPS_WITHOUT_LOGIN`), alles andere nur mit Login oder `notify_without_login`.

## Bussen-Mails (Design «hocX E-Mails», M11/M12)

Code: `backend/app/notifications/fines.py`.

- **Busse droht** (`fine.upcoming`): Der Loop `todo_reminders` prüft bei «in 3 Tagen fällig», ob
  bei Verspätung eine Pendenzen-Busse anfiele (Regel oder Fixbetrag, Modul `todo_fines` voll
  gebucht). Dann bekommt die Person statt der normalen Erinnerung diese Mail, mit der Staffel der
  ersten drei Beträge (`todo_fine_service.evaluate` für die Tage nach der Fälligkeit, Tarif der
  Person). Hat die Person Bussen-Mails abgeschaltet, kommt die normale Erinnerung.
- **Busse erhalten** (`fine.issued`): Anwesenheitsbussen beim Abschluss des Protokolls (vorher
  sind sie Entwurf), Pendenzen-Bussen beim Einfrieren (`sync_todo`). Mehrere in einer Mail, mit
  der Summe aller offenen Bussen der Person. Gelöschte oder kassierte Bussen fallen beim Versand weg.

## Aussehen (render.py)

Ein Rahmen für alle Mails (Design «hocX E-Mails» in claude.ai/design): Vereinslogo und -name,
weisse Karte mit Rubrik, Titel und höchstens einer Aktion, Fusszeile ausserhalb. Das HTML ist mit
Tabellen und Inline-Styles gebaut (Outlook, Gmail), ohne Webfonts und ohne nachgeladene Bilder. Das
Vereinslogo reist als eingebettetes Bild (`cid:`, multipart/related) mit, sonst stehen die
Initialen. Aktionen in die App und der Link zu den Einstellungen erscheinen nur für Personen mit
Login; ohne Login steht «Fragen zu dieser Nachricht? Wende dich an …».

## Einmal-Links: «Passwort vergessen» und Einladung (Phase 3)

Code: `backend/app/notifications/account.py`, Tabelle `account_token` (Migration `0171_account_tokens`).

1. **Anfrage:** `POST /api/auth/password-reset/request` (öffentlich, je IP 10 pro 15 Minuten, je
   Adresse 3 pro Stunde) antwortet immer `202`, ob es das Konto gibt oder nicht. Der Link entsteht
   erst nach der Antwort im Hintergrund (`BackgroundTasks`), damit auch die Antwortzeit nichts
   verrät. Nur aktive Konten mit Login. Einladung: `POST /api/participants/{id}/invite`
   (`participants.manage` + `access.manage`, keine Übernahme Höherberechtigter), nur für aktive
   Personen ohne Login mit E-Mail; E-Mail-Eindeutigkeit und Benutzerlimit werden geprüft.
2. **Zeile ohne Token:** `account_token` mit Zweck, offene ältere Links derselben Art werden widerrufen.
3. **Versand:** Erst der Versand-Loop erzeugt das Token (`secrets.token_urlsafe(32)`), speichert nur
   den SHA-256-Hash und setzt die Gültigkeit ab Versand (Passwort 60 Minuten, Einladung 7 Tage). Das
   Token steht nur in der Mail, im URL-Fragment: `<Basis-URL>/auth/set-password#token=…`.
4. **Einlösen:** Die Seite `/auth/set-password` liest das Fragment, entfernt es aus Adresszeile und
   Verlauf und schickt es nur im Body (`/api/auth/account-link/preview` und `/complete`, je IP 30 pro
   15 Minuten). Einmalig (Zeilensperre), setzt das Passwort und `session_revoke_at`; die Einladung
   schaltet zusätzlich den Login frei. Ein zweiter Faktor bleibt bestehen und wird beim Login weiter
   verlangt. Danach Sicherheitshinweis (nur beim Zurücksetzen) und Audit-Eintrag.
5. **Aufräumen:** benutzte, widerrufene und abgelaufene Links nach 90 Tagen (Loop `notification_dispatch`).
   Der Datenschutz-Export der Person zeigt Zweck und Zeitpunkte (Bereich «security»), nie den Hash.

Sicherheitshinweise (Passwort geändert, auch durch die Verwaltung; zweiter Faktor hinzugefügt oder
entfernt) entstehen in `user_service` und `mfa_service` in derselben Transaktion wie die Änderung.
«Datenexport fertig» kommt aus `services/data_export/tenant.py` an die bestellende Person.

## Benachrichtigungen in der App (1.11)

Eine Quelle: `publish` legt neben der Mail-Warteschlange den App-Eintrag an
(`app/notifications/inbox.py`, Tabelle `inbox_item`, Migration `0540_inbox_item`).

- **Kanäle:** `Kind.mail`/`Kind.inbox` im Katalog. Einmal-Links (Passwort, Einladung, Adresse
  bestätigen) erscheinen nie in der App; `storage.threshold` nur in der App (Warteschlangen-Zeile
  gleich `skipped`/`app_only`, dient nur der Einmaligkeit). Einstellung je Kategorie:
  `notification_preference.enabled` (Mail, unverändert) und `app_enabled` (App, Standard an);
  mindestens ein Kanal bleibt an, Pflichtmitteilungen haben Mail fest.
- **Empfänger:** nur Konten im Mandanten mit Login, aktiv, nicht ausgetreten; Kategorien mit
  Berechtigung beim Anlegen und beim Anzeigen geprüft.
- **Subjekt** je Art (`_RESOLVERS`): `todo`, `fine`, `submission_assignment`, `export`,
  `import_job`, `integration`, `account` (`self`), `claude_connection`, `dpa`, `charge`, `storage`,
  sonst `notice` (eigener Eintrag, wird in der Glocke geöffnet). Titel/Parameter ohne
  Personendaten Dritter. Neue Arten ohne eigenen Resolver fallen auf `notice` zurück und brauchen
  nur `inbox.kinds.<art>.title` in allen Locales.
- **Bündelung:** offener Eintrag (ungelesen, nicht erledigt) gleicher Art zum selben Subjekt zählt
  `event_count` hoch (`todo.due_soon`/`todo.overdue` teilen sich einen Eintrag).
- **Automatisch gelesen:** `mark_subject_read` (Route `POST /api/inbox/seen` aus Detailansichten,
  auch nach dem Start eines Export-Downloads; der GET selbst bleibt ohne Seiteneffekt); **erledigt:** `resolve_subject` (Pendenz erledigt/abgebrochen/gelöscht/
  Zuständigkeit entfernt, Busse bezahlt/gelöscht/erlassen, AVV angenommen). Den Rest holt der Job
  `inbox_maintenance` (stündlich, Lock 202600540) nach und löscht nach 90 Tagen.
- **Zähler:** `GET /api/inbox/summary` über den Teilindex `idx_inbox_item_open`; das Frontend fragt
  im sichtbaren Tab mit Backoff ab (`lib/inbox/inbox-store.ts`), kein Websocket.
- **Erweiterungspunkte:** Speicher (`inbox.storage_threshold`, Stufen 80/95 %, je Monat einmal) für
  die Messung aus «Speicherverbrauch» 1.11. «Einrichtung offen» für Admins und «neue Rechnung» gibt es
  als Ereignis noch nicht: eigene Art im Katalog + `publish` genügt.
- **Nicht doppelt zur Übersicht:** die Übersicht zeigt «Meine Pendenzen» als Liste; die App-Einträge
  melden nur Ereignisse (neu, Erinnerung, Abgabe), keinen Dauerzustand wie «X offene Pendenzen».

## Neue Benachrichtigung hinzufügen

1. Art (und bei Bedarf Kategorie) im Katalog ergänzen.
2. An der fachlichen Stelle `publish(...)` aufrufen, mit `dedupe`, wenn sie einmalig sein soll.
3. Für eine neue Gruppe: Lader der aktuellen Daten in `dispatch.ITEM_LOADERS` und Texte in
   `render.py`. Die Texte stehen in `frontend/messages/<locale>/documentPdf.json` unter `email.*`
   (`python3 scripts/sync-document-i18n.py` kopiert sie ins Backend).
4. Für eine neue Kategorie: Übersetzungen `settings.profileModal.notifications.category.<key>`.
5. Tests in `backend/tests/test_notifications.py` (Versand über `email_transport.override_transport`).

## Roadmap D (1.19): Erinnerungen, Versand, neue Abgaben

- **Erinnerungen an Sitzungen** (`notifications/event_reminders.py`, Job `event_reminders`, Lock 202602230):
  Organisation `tenant.event_reminder_config` (aus nach dem Update), Termin `event.reminders_off`; ab 07:00
  Ortszeit, je Termin/Abstand/Zeitpunkt einmal (`dedupe`), Lader `events.reminder_items_for` prüft Datum und Zeit.
- **Einladung/Protokoll versenden** (`services/meeting_dispatch_service.py`, `notifications/meetings.py`,
  Tabellen `meeting_dispatch`/`meeting_dispatch_recipient`): je Versand eine Gruppe (`group_suffix`), Anhänge
  (ICS, Protokoll-PDF bis «intern», SECURITY-RULES 4.4), Endstatus vor dem Aufräumen der Warteschlange.
- **Neue Abgaben** (`notifications/submissions.py::scan_arrivals`, im Job `submission_todo_sync`): je Datei
  einmal (`submission_upload_file.arrival_notified_at`), «täglich» per `deliver_after` 18:00.
- **Woche nicht eingereicht** (`notifications/time_reminders.py`, Job `time_week_reminders`, Lock 202602430):
  Organisation `time_settings.week_reminder` (Vorgabe an), montags ab 07:00 Ortszeit für die Vorwoche an Personen mit
  Einträgen im Entwurf/zurückgewiesen (Projekt offen, Monat nicht gesperrt, Recht `time.track`), je Person und Woche
  einmal (`dedupe` = Montag der Vorwoche); Lader `time_reminders.items_for` zählt beim Versand neu.

## Sicherheit und Datenschutz

- Mails enthalten nur das Nötige: Aufgabe, Fälligkeit, Herkunft. Links nur auf feste Pfade der App
  (`/todos`, `/settings`), an Personen ohne Login gar keine.
- HTML-Teil: alle Werte escaped. Header `Auto-Submitted: auto-generated`.
- SMTP-Passwort nur verschlüsselt gespeichert, nie in Antworten; Fehlermeldungen ohne Zugangsdaten.
- `notification` und `notification_preference` haben `tenant_id` und RLS.
- Mandanten-Export und -Klon übernehmen `notify_without_login` (Spalte an `app_user`), nicht aber
  Warteschlange und Einstellungen der Personen (Standard gilt wieder).

## Audit: wo Benachrichtigungen sinnvoll sind

Stand 2026-11-11. Prio P0 = vor der Vermarktung nötig, P3 = nice to have.

| Bereich | Ereignis | Empfänger | Prio | Status |
|---|---|---|---|---|
| Konto/Sicherheit (Pflicht, nicht abbestellbar) | Passwort zurücksetzen (Einmal-Link) | Person | P0 | **umgesetzt** |
| | Konto-Einladung statt vom Admin gesetztem Passwort | neue Person | P0 | **umgesetzt** |
| | Passwort geändert, MFA geändert/zurückgesetzt | Person | P1 | **umgesetzt** |
| | Sitzungen beendet («überall abmelden» durch die Verwaltung) | Person | P2 | offen |
| | Vereins-Datenexport fertig | Besteller | P1 | **umgesetzt** |
| Aufgaben | neue Aufgabe (Sammelmail) | Verantwortliche | P1 | **umgesetzt** |
| | fällig in 3 Tagen / seit gestern überfällig | Verantwortliche | P1 | **umgesetzt** |
| Sitzungen | Einladung mit Traktandenliste (von Hand, Versandprotokoll) | Teilnehmende | P1 | offen |
| | Protokoll abgeschlossen (PDF-Link) | Teilnehmende | P1 | offen |
| | Sitzung in X Tagen, später mit Abmeldelink | Teilnehmende | P2 | offen |
| | neues/vertagtes Anliegen | Verantwortliche/Ersteller | P3 | offen |
| Bussen | neue Anwesenheitsbussen, Pendenzen-Busse läuft/fixiert | betroffene Person | P2 | offen |
| | Konflikte bei Pendenzen-Bussen (Sammelmail) | Kasse | P2 | offen |
| | Busse einkassiert/erlassen | betroffene Person | P3 | offen |
| Abgabebox | neue Abgabe (einzeln oder Tageszusammenfassung) | Verantwortliche | P2 | offen |
| | Upload in Quarantäne | Mandantenadmin | P3 | offen |
| Fotos | Einladung zu geteiltem Album, angenommen/abgelehnt | Admins Partnerverein / Einladender | P2/P3 | offen |
| Verwaltung | neue Löschvorschläge (Aufbewahrung) | `settings.manage` | P2 | offen |
| | Speicher-/Benutzerlimit fast erreicht, Domain-Prüfung fehlgeschlagen | Admins | P2 | offen |
| | geplante Wartung | alle aktiven Konten | P2 | offen |
| Plattform | Systemalarme, Backups, Jobs | Plattform-Admin | – | bleibt ntfy |

## Phasen

1. **Fundament** – ✅ Katalog, Warteschlange, SMTP, Versand-Loop, Admin-Seite, Einstellungen im Profil.
   Offen: Mailpit im Dev-/E2E-Stack, Prüfung «E-Mail» in `/admin/system` mit ntfy-Alarm.
2. **Aufgaben** – ✅ neue Aufgaben, Erinnerungen, Personen ohne Login per Admin.
3. **Konto und Sicherheit** – ✅ Passwort zurücksetzen und Einladung (öffentliche Endpunkte mit
   Rate-Limit, Einmal-Token gehasht, Link per URL-Fragment), Sicherheitshinweise, Export fertig.
4. **Sitzungen** – Einladung/Protokoll versenden mit Versandprotokoll, Erinnerung vor Sitzungen,
   später An-/Abmeldung per Link.
5. **Rest** – Bussen, Abgabebox, Aufbewahrung, Limits, Wartung, geteilte Alben; dazu Abmelden mit
   einem Klick (`List-Unsubscribe`) ohne Login.
6. **Weitere Kanäle** – Web-Push für die PWA (Service Worker), Posteingang in der App.

## Ausblick

Weitere Benachrichtigungen aus dem Audit (Versand von Einladung/Protokoll, Bussen, Abgabebox,
Aufbewahrung, Wartung) nutzen denselben Weg.
Weitere Kanäle (Web-Push für die PWA, Posteingang in der App) werden als zusätzlicher Versand je
Zeile ergänzt, ohne den Fachcode zu ändern. Für echtes Abmelden ohne Login (`List-Unsubscribe`)
braucht es noch einen öffentlichen Endpunkt mit Rate-Limit, nach dem Muster der Einmal-Links.
