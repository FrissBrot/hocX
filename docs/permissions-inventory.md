# Berechtigungs-Inventar

GENERIERT von `python3 scripts/sync-route-permissions.py` (Plan «Berechtigungen, Datei-Kontexte
und Kontext-Freigaben», Phase 0). Nicht von Hand bearbeiten. Quelle: `permissions/route-map.json`;
Rollen-Matrix: `permissions/permission-matrix.json` (geprüft von `tests/test_permission_matrix.py`).

## Übersicht

- Routen gesamt: 1441 (Plattform-Admin: 271)
- Mandanten-Routen mit Rechteprüfung: 1011
- Mandanten-Routen mit eigenem Sicherheitsmodell (begründete Ausnahme): 148
- Mandanten-Routen ohne Prüfung und ohne Begründung (Lücken): 11
- Routen, die Dateiinhalt ausliefern: 57

## Lücken (Routen ohne Prüfung und ohne Begründung)

- `POST /api/events/{event_id}/attendance/close` (event_attendance.close_attendance)
- `POST /api/events/{event_id}/attendance/guests` (event_attendance.add_guest)
- `DELETE /api/events/{event_id}/attendance/guests/{participant_id}` (event_attendance.remove_guest)
- `POST /api/events/{event_id}/attendance/mark-present` (event_attendance.mark_open_present)
- `POST /api/events/{event_id}/attendance/reopen` (event_attendance.reopen_attendance)
- `POST /api/events/{event_id}/attendance/rsvp-links/revoke` (event_attendance.revoke_rsvp_links)
- `PUT /api/events/{event_id}/attendance/settings` (event_attendance.put_attendance_settings)
- `POST /api/events/{event_id}/attendance/{participant_id}/rsvp` (event_attendance.set_rsvp_on_behalf)
- `POST /api/events/{event_id}/attendance/{participant_id}/status` (event_attendance.set_attendance_status)
- `POST /api/finance/fiscal-years/{fiscal_year_id}/close` (finance_ledger.close_fiscal_year)
- `POST /api/protocol-todos/{todo_id}/submission-upload` (todos.upload_todo_submission)

## Befunde Phase 0 (18.11.2026)

- Die statische Analyse rechnete Methodenaufrufe (`service.repository.list_assignments(...)`)
  der gleichnamigen Route zu und zeigte dadurch mehr Prüfungen als tatsächlich laufen. Behoben;
  betroffen waren zehn Routen, inhaltlich nur `GET /api/submission-assignments/summaries`
  (angezeigt `submissions.manage`, geprüft `submissions.read` – Leser sehen den Fortschritt aller
  Abgaben; passt zu ihrem Leserecht, keine Lücke). Bei den übrigen fiel nur `meetings.read` weg,
  das `meetings.edit`/`templates.edit`/`files.manage` ohnehin enthalten bzw. voraussetzen.
- Laufzeit-Matrix (`tests/test_permission_matrix.py`): alle GET-Routen weisen genau die Rollen
  ausserhalb der Matrix mit 403 ab.

## Dateiauslieferung (Download, Vorschau, Thumbnail, ZIP, Export)

| Route | Handler | Prüfung |
|---|---|---|
| `GET /api/admin/assistant/export.csv` | admin_assistant.export_assistant_csv | Plattform-Admin (analytics.tenant.read: owner) |
| `POST /api/admin/auth-security/export` | admin_auth_security.export_security_data | Plattform-Admin (security.export: owner), Step-up security-export |
| `GET /api/admin/cashflow/export` | admin_cashflow.cashflow_export | Plattform-Admin (finance.billing.export: owner, billing) |
| `GET /api/admin/storage/migrations/{migration_id}/report` | admin_storage.download_report | Plattform-Admin (storage.reports.read: owner) |
| `GET /api/admin/tenant-list/export` | admin.export_tenant_list | Plattform-Admin (tenants.list.export: owner, billing) |
| `POST /api/admin/tenants/{tenant_id}/export` | admin.export_tenant | Plattform-Admin (tenants.export: owner), Step-up tenant-export |
| `GET /api/admin/tenants/{tenant_id}/finance-archives/{archive_id}/download` | admin.download_finance_archive | Plattform-Admin (tenants.export: owner) |
| `POST /api/assistant/ask/stream` | assistant.ask_assistant_stream | assistant.use |
| `ANY /api/caldav` | caldav.caldav_root | meetings.read |
| `ANY /api/caldav/{path:path}` | caldav.caldav_endpoint | meetings.read |
| `GET /api/document-assets/{asset_id}/content` | document_studio.get_document_asset_content | meetings.read |
| `GET /api/document-studio/examples/{example_key}/thumbnail` | document_studio.get_design_example_thumbnail | meetings.read |
| `GET /api/document-studio/fonts/{file_name}` | document_studio.get_builtin_font | meetings.read |
| `GET /api/document-templates/{template_id}/thumbnail` | document_studio.get_document_template_thumbnail | meetings.read |
| `POST /api/documents/export` | documents.export_document_format | meetings.read |
| `POST /api/documents/preview/pdf` | documents.preview_document_pdf | meetings.read, settings.manage, templates.edit |
| `GET /api/documents/{document_id}/versions/{version_id}/files/{role}` | managed_documents.get_document_file | meetings.read |
| `GET /api/dpa/{version_id}/document` | dpa.download_dpa_document | settings.manage |
| `GET /api/events/import-template` | events.download_event_import_template | meetings.edit |
| `GET /api/expenses/{claim_id}/files/{file_id}/content` | expenses.get_expense_file | expenses.decide oder expenses.submit oder finances.manage · Feature finance (lesen) |
| `GET /api/files/trash/{file_id}/thumbnail` | files.get_trash_thumbnail | files.manage oder photos.manage |
| `POST /api/finance/events/{event_id}/receipts-export` | finance_receipts.export_event_receipts | finances.read |
| `POST /api/finance/export/banana` | finance_reports.export_banana | finances.read · Feature accounting (lesen) |
| `POST /api/finance/invoices/print` | finance_invoices.print_invoices | finances.manage · je nach Fall: participants.contact_details · Feature invoicing |
| `POST /api/finance/invoices/reminders/post-print` | finance_invoices.print_reminders_for_post | finances.manage · je nach Fall: participants.contact_details · Feature invoicing |
| `GET /api/finance/invoices/reminders/{reminder_id}/pdf` | finance_invoices.reminder_pdf_route | finances.read · je nach Fall: participants.contact_details · Feature invoicing (lesen) |
| `GET /api/finance/invoices/{invoice_id}/pdf` | finance_invoices.invoice_pdf_route | finances.read · je nach Fall: participants.contact_details · Feature invoicing (lesen) |
| `GET /api/finance/invoices/{invoice_id}/timesheet.pdf` | project_billing.timesheet_pdf | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/payment-orders/{order_id}/pain001` | finance_payment_orders.export_pain001 | finances.manage · je nach Fall: participants.contact_details · Feature finance |
| `GET /api/finance/receipts/{receipt_id}/content` | finance_receipts.get_receipt_content | finances.read |
| `GET /api/finance/receipts/{receipt_id}/thumbnail` | finance_receipts.get_receipt_thumbnail | finances.read |
| `GET /api/lists/{list_definition_id}/import-template` | lists.download_list_import_template | meetings.edit |
| `POST /api/participants/export` | participants.export_participants | participants.export |
| `POST /api/partners/{partner_id}/personal-data` | business_partners.export_business_partner_data | participants.export, partners.read · Feature business_partners (lesen) |
| `GET /api/public/caldav-profile/d/{download_id}/hocx-pendenzen.mobileconfig` | caldav_connections.fetch_caldav_profile | Apple-Profil-Download nach dem POST: zufälliges Einmal-Handle (TTL 120 s, max. 3 Abrufe, Redis verschlüsselt) aus eingelöstem Ticket + Rate-Limit |
| `GET /api/public/calendar/{token}.ics` | calendar_feeds.get_calendar_feed | öffentlicher .ics-Abruf: Token + can_subscribe in calendar_feed_service.resolve |
| `GET /api/public/customers/logos/{key}.png` | public_catalog.get_public_customer_logo | Logo eines auf der Website gelisteten Mandanten: nicht erratbare Kennung, IP-Rate-Limit, sonst 404 |
| `GET /api/public/mail-logo/{key}.png` | public_catalog.get_mail_logo | Logo einer Organisation im Mailkopf (1.15): nicht erratbare, für alle Empfänger gleiche Kennung, IP-Rate-Limit, sonst 404 |
| `GET /api/public/share/{token}/download` | public_share.download_public_share_all | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/download` | public_share.download_public_share_file | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/poster` | public_share.get_public_share_poster | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/thumbnail` | public_share.get_public_share_thumbnail | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/view` | public_share.view_public_share_file | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `POST /api/public/submission-access/download` | public_submission_access.download_submission_file | persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service) |
| `GET /api/stored-files/{stored_file_id}/content` | files.get_stored_file_content | meetings.read |
| `GET /api/stored-files/{stored_file_id}/display` | files.get_stored_file_display | meetings.read |
| `GET /api/stored-files/{stored_file_id}/download` | files.download_stored_file | meetings.read |
| `GET /api/stored-files/{stored_file_id}/playback` | files.get_video_playback | meetings.read |
| `GET /api/stored-files/{stored_file_id}/poster` | files.get_video_poster | meetings.read |
| `GET /api/stored-files/{stored_file_id}/preview` | files.get_video_preview | meetings.read |
| `GET /api/stored-files/{stored_file_id}/thumbnail` | files.get_stored_file_thumbnail | meetings.read |
| `GET /api/submission-assignments/{assignment_id}/download-zip` | submission_assignments.download_all_files_zip | submissions.read |
| `GET /api/submission-uploads/{upload_id}/files/{file_id}/content` | submission_assignments.get_submission_file_content | submissions.read |
| `GET /api/submission-uploads/{upload_id}/files/{file_id}/thumbnail` | submission_assignments.get_submission_file_thumbnail | submissions.read |
| `GET /api/tenant-data-exports/{export_id}/download` | tenant_data_export.download_tenant_data_export | data.export |
| `POST /api/time/export` | time_tracking.export_entries | time.approve oder time.read_all · Feature time_tracking (lesen) |
| `POST /api/time/timesheet.pdf` | time_tracking.timesheet_report_pdf | time.approve oder time.manage oder time.read_all oder time.track · Feature time_tracking (lesen) |

## Eigenes Sicherheitsmodell (begründete Ausnahmen)

| Route | Begründung |
|---|---|
| `GET /api/admin/auth/health` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/login` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/logout` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/mfa/passkey/setup/complete` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/mfa/passkey/setup/start` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/mfa/passkey/start` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/mfa/passkey/verify` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `GET /api/admin/auth/session` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `GET /api/approvals/mine` | eigene Anfragen mit Entscheid (nur anfragende Person im eigenen Mandanten, 1.20 K12) |
| `GET /api/approvals/{approval_id}` | Anfrage-Detail: nur anfragende Person oder wer sie nach dem Recht ihrer Art entscheiden darf, sonst 404 wie fremd (1.20 K12) |
| `POST /api/approvals/{approval_id}/withdraw` | eigene Anfrage zurückziehen: nur die anfragende Person, sonst 404 wie fremd (1.20 K12) |
| `DELETE /api/assistant/history` | ganzen eigenen Verlauf löschen (nur eigene Person und Mandant; 1630) |
| `DELETE /api/assistant/history/{conversation_id}` | eigene Unterhaltung im Verlauf löschen (nur eigene Person und Mandant, fremde 404; 1630) |
| `GET /api/assistant/status` | eigener Zustand des KI-Assistenten (verfügbar ja/nein, keine Daten); Fragen prüfen assistant.use |
| `POST /api/auth/account-link/complete` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/account-link/confirm` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/account-link/preview` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/bridge` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/bridge/preview` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/challenge/email/resend` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/challenge/email/verify` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/dbsc/refresh` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/dbsc/register` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/email-change/veto` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/factor-veto` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/login` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/logout` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/logout-all` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/passkeys/assertion/start` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/passkeys/assertion/verify` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/passkeys/setup/complete` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/passkeys/setup/start` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/setup/skip` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/totp/setup/complete` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/totp/setup/start` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/totp/verify` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `GET /api/auth/password-reset/available` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/password-reset/request` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `GET /api/auth/session` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `GET /api/auth/step-up` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/step-up` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/step-up/passkey/start` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `GET /api/auth/tenant-by-domain` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `GET /api/caldav-connections` | eigene CalDAV-Verbindungen (Kalender-Apps) |
| `DELETE /api/caldav-connections/{connection_id}` | eigene CalDAV-Verbindung widerrufen (immer erlaubt, auch nach Rechteentzug) |
| `GET /api/caldav-connections/{connection_id}` | eigene CalDAV-Verbindung (Prüfung «Verbindung erkannt») |
| `GET /api/calendar-feeds` | eigene Kalender-Abos |
| `DELETE /api/calendar-feeds/{kind}` | eigene Kalender-Abos |
| `POST /api/claude-access/consent/deny` | Zustimmung ablehnen (gibt nichts frei); Rate-Limit |
| `POST /api/claude-access/consent/inspect` | Zustimmungsseite: zeigt nur eigene vorbereitete Verbindungen; Rate-Limit |
| `GET /api/claude-access/me` | eigener Zustand des Claude-Zugriffs (Freigaben, keine Vereinsdaten) |
| `GET /api/claude-access/me/connections` | eigene Claude-Verbindungen |
| `GET /api/claude-access/me/connections/{connection_id}/log` | Zugriffsprotokoll der eigenen Claude-Verbindung |
| `POST /api/claude-access/me/connections/{connection_id}/revoke` | eigene Claude-Verbindung widerrufen (immer erlaubt, auch nach Rechteentzug) |
| `GET /api/claude-access/me/connections/{connection_id}/status` | Zustand der eigenen Claude-Verbindung (Assistent wartet auf Claude); Rate-Limit |
| `GET /api/cloud-import/oauth/{provider_key}/callback` | OAuth-Callback ohne Sitzung: einmaliger state (Person/Mandant), PKCE, Rate-Limit; Verbindung erst mit Sitzung über finish (files.import) |
| `POST /api/cloud-import/oauth/{provider_key}/callback` | OAuth-Callback ohne Sitzung: einmaliger state (Person/Mandant), PKCE, Rate-Limit; Verbindung erst mit Sitzung über finish (files.import) |
| `GET /api/dashboard` | eigene Übersicht: je Widget prüft dashboard_service dieselben Rechte wie der Fach-Endpunkt (ruft dessen Route auf); ohne Recht kein Widget |
| `GET /api/events/{event_id}/attendance` | Termin-Anwesenheit: meetings.read oder eingeladen (eigene Zeile, Ressourcenregel), sonst 404 wie fremd (_require_view, kein Orakel); Liste/Grund zusätzlich nach Leseregel bzw. attendance.manage (1.16) |
| `GET /api/fines` | eigene Bussen; alle nur mit reports.personal (im Rumpf) |
| `GET /api/fines/open-summary` | Summe der eigenen Bussen; alle nur mit reports.personal (im Rumpf, wie list_fines) |
| `GET /api/inbox` | eigene Benachrichtigungen in der App |
| `POST /api/inbox/items/{item_id}/read` | eigene Benachrichtigung gelesen/ungelesen |
| `POST /api/inbox/read-all` | eigene Benachrichtigungen alle gelesen |
| `POST /api/inbox/seen` | eigene Benachrichtigungen zu einem geöffneten Subjekt gelesen |
| `GET /api/inbox/summary` | eigene Benachrichtigungen in der App (Zähler) |
| `GET /api/my/events` | eigene Einladungen (nur Termine mit eigener Zeile, nur Eckdaten, 1.16) |
| `POST /api/my/events/{event_id}/rsvp` | eigene Rückmeldung: nur die eigene Zeile, nur eingeladen, nur bis Beginn (1.16) |
| `GET /api/public/caldav-profile` | nur 303 auf die öffentliche Seite /connections/apple-profile, liefert keine Daten |
| `POST /api/public/caldav-profile` | Apple-Profil: Einmal-Ticket im POST-Body (10 min, einmalig) + Rate-Limit; Person frisch aufgelöst (meetings.read in caldav.connections._resolve_user) |
| `GET /api/public/caldav-profile/d/{download_id}/hocx-pendenzen.mobileconfig` | Apple-Profil-Download nach dem POST: zufälliges Einmal-Handle (TTL 120 s, max. 3 Abrufe, Redis verschlüsselt) aus eingelöstem Ticket + Rate-Limit |
| `GET /api/public/calendar/{token}.ics` | öffentlicher .ics-Abruf: Token + can_subscribe in calendar_feed_service.resolve |
| `GET /api/public/customers` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/public/customers/count` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/public/customers/logos/{key}.png` | Logo eines auf der Website gelisteten Mandanten: nicht erratbare Kennung, IP-Rate-Limit, sonst 404 |
| `POST /api/public/event-rsvp/answer` | persönlicher Termin-Link (An-/Abmelden, 1.19 D1): Token im Body + Rate-Limit (event_rsvp_link_service) |
| `POST /api/public/event-rsvp/view` | persönlicher Termin-Link (An-/Abmelden, 1.19 D1): Token im Body + Rate-Limit (event_rsvp_link_service) |
| `POST /api/public/expense-link/submit` | persönlicher Auslagen-Link (1.20 K13): Token im Body + Rate-Limit, reicht nur als die Person des Links ein (expense_link_service) |
| `POST /api/public/expense-link/view` | persönlicher Auslagen-Link (1.20 K13): Token im Body + Rate-Limit, reicht nur als die Person des Links ein (expense_link_service) |
| `GET /api/public/mail-logo/{key}.png` | Logo einer Organisation im Mailkopf (1.15): nicht erratbare, für alle Empfänger gleiche Kennung, IP-Rate-Limit, sonst 404 |
| `GET /api/public/maintenance-status` | öffentlicher Wartungsstatus |
| `GET /api/public/plan-comparison` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/public/plans` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/public/share/{token}` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/download` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/download` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/poster` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/thumbnail` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/view` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `POST /api/public/submission-access/download` | persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service) |
| `POST /api/public/submission-access/upload` | persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service) |
| `POST /api/public/submission-access/view` | persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service) |
| `POST /api/public/submission-access/withdraw` | persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service) |
| `GET /api/public/subprocessors` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/setup` | Einrichtung: Vereinsschritte nur mit settings.manage (Service), sonst nur eigene persönliche Schritte |
| `POST /api/setup/card` | eigene Einrichtungskarte ein-/ausblenden |
| `POST /api/setup/desktop-link` | Link an die eigene Login-Adresse (ohne Token, 3 pro Stunde) |
| `POST /api/setup/finish` | eigene Einrichtung (Assistent beendet) |
| `PUT /api/setup/steps/{key}` | Einrichtung: Vereinsschritt settings.manage + Rechte/Feature des Schritts im Service, persönlicher Schritt nur eigenes Konto |
| `GET /api/setup/summary` | Einrichtung: wie get_setup, nur Zahlen und nächste Schritte |
| `POST /api/setup/welcome-seen` | eigene Einrichtung (Willkommen gesehen) |
| `GET /api/system-status/summary` | Status-Token (kein Benutzer) |
| `GET /api/tenants` | TenantService._manageable_tenant_ids (settings.manage) |
| `PATCH /api/tenants/{tenant_id}` | TenantService (settings.manage) |
| `GET /api/tenants/{tenant_id}/charges` | TenantService (settings.manage) |
| `GET /api/tenants/{tenant_id}/domains` | TenantService (settings.manage) |
| `POST /api/tenants/{tenant_id}/domains` | TenantService.require_manageable (settings.manage) |
| `DELETE /api/tenants/{tenant_id}/domains/{domain_id}` | TenantService.require_manageable (settings.manage) |
| `POST /api/tenants/{tenant_id}/domains/{domain_id}/verify` | TenantService.require_manageable (settings.manage) |
| `GET /api/tenants/{tenant_id}/profile-image` | Vereinslogo: angemeldet eigener Mandant/vertraute Partner, ohne Anmeldung nur Login-Branding der App-Domain bzw. Prüfseite (tenant_logo_is_public), IP-Rate-Limit, sonst 404 |
| `GET /api/tenants/{tenant_id}/subscription` | TenantService (settings.manage) |
| `GET /api/todo-fines` | eigene Pendenzen-Bussen; alle nur mit reports.personal (im Rumpf) |
| `GET /api/users` | UserService (access.manage) |
| `POST /api/users` | UserService (access.manage) |
| `GET /api/users/me` | eigenes Konto |
| `PATCH /api/users/me` | eigenes Konto |
| `GET /api/users/me/assignments` | eigene Zuweisungen aus Profil-Listen (1.17, P3): Route ohne Personen-ID, nur das angemeldete Konto |
| `GET /api/users/me/contact` | eigene Kontaktdaten (1.17): Route ohne Personen-ID, nur das angemeldete Konto |
| `PATCH /api/users/me/contact` | eigene Kontaktdaten ändern (1.17, Selbstbearbeitung): nur das angemeldete Konto, Verlauf und Audit |
| `POST /api/users/me/contact/erase` | eigenen Wert samt Verlauf entfernen (1.17, Löschbegehren): nur das angemeldete Konto |
| `GET /api/users/me/contact/history` | eigener Verlauf der Kontaktdaten (1.17): nur das angemeldete Konto |
| `GET /api/users/me/dashboard` | eigenes Layout der Übersicht (nur Widget-IDs, gefiltert nach eigenen Rechten) |
| `PUT /api/users/me/dashboard` | eigenes Layout der Übersicht speichern (nur erlaubte Widgets/Schwerpunkte) |
| `GET /api/users/me/devices` | eigene bekannte Geräte |
| `DELETE /api/users/me/devices/{device_id}` | eigenes bekanntes Gerät vergessen, fremde ergeben 404 |
| `DELETE /api/users/me/email-change` | eigene ausstehende Login-Adresse verwerfen |
| `POST /api/users/me/email-change` | eigene Login-Adresse (Bestätigung per Link an die neue Adresse, Step-up) |
| `POST /api/users/me/hitobito-email/accept` | eigene Login-Adresse aus hitobito übernehmen (Bestätigung per Link, Step-up) |
| `POST /api/users/me/hitobito-email/ignore` | eigenen Login-Adress-Vorschlag aus hitobito verwerfen |
| `GET /api/users/me/mfa` | eigene MFA |
| `DELETE /api/users/me/mfa/factors/{factor_id}` | eigene MFA |
| `POST /api/users/me/mfa/passkeys/complete` | eigene MFA |
| `POST /api/users/me/mfa/passkeys/start` | eigene MFA |
| `PATCH /api/users/me/mfa/preferred-method` | eigene MFA |
| `POST /api/users/me/mfa/support-reset/cancel` | eigene MFA: geplante Rücksetzung durch den hocX-Support abbrechen (schwächt nichts) |
| `POST /api/users/me/mfa/totp/complete` | eigene MFA |
| `POST /api/users/me/mfa/totp/start` | eigene MFA |
| `GET /api/users/me/notification-preferences` | eigene E-Mail-Benachrichtigungen |
| `PUT /api/users/me/notification-preferences` | eigene E-Mail-Benachrichtigungen |
| `POST /api/users/me/password` | eigenes Passwort |
| `POST /api/users/me/personal-data` | eigene Datenauskunft (rate-limitiert) |
| `GET /api/users/me/security-activity` | eigene Sicherheitsaktivität (nur eigenes Konto) |
| `GET /api/users/me/sessions` | eigene Sitzungen (Angemeldete Geräte) |
| `POST /api/users/me/sessions/revoke-others` | eigene übrige Sitzungen beenden |
| `DELETE /api/users/me/sessions/{session_id}` | eigene Sitzung beenden, fremde ergeben 404 |
| `GET /api/users/me/ui-preferences` | eigene UI-Einstellungen (Bedienzustände, nur Allowlist-Schlüssel) |
| `PUT /api/users/me/ui-preferences/{key}` | eigene UI-Einstellung speichern (Allowlist, strenge Wertform, Grössenlimit) |
| `WEBSOCKET /api/ws/protocols/{protocol_id}` | WebSocket: can_read_protocol beim Verbinden und alle 30 s, Schreiben nur mit meetings.edit (_can_edit) |

## Alle Mandanten-Routen

| Route | Prüfung |
|---|---|
| `GET /api/activity` | activity.read |
| `GET /api/admin/auth/health` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/login` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/logout` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/mfa/passkey/setup/complete` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/mfa/passkey/setup/start` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/mfa/passkey/start` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `POST /api/admin/auth/mfa/passkey/verify` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `GET /api/admin/auth/session` | Plattform-Anmeldung: eigenes Sicherheitsmodell (core/admin_security.py, Rate-Limit) |
| `GET /api/agenda-items` | meetings.read |
| `POST /api/agenda-items` | meetings.edit |
| `GET /api/agenda-items/template-preference` | meetings.edit |
| `PUT /api/agenda-items/template-preference` | meetings.edit |
| `GET /api/agenda-items/templates` | meetings.read |
| `DELETE /api/agenda-items/{item_id}` | meetings.edit |
| `PATCH /api/agenda-items/{item_id}` | meetings.edit |
| `POST /api/agenda-items/{item_id}/postpone` | meetings.edit |
| `GET /api/approvals/mine` | eigene Anfragen mit Entscheid (nur anfragende Person im eigenen Mandanten, 1.20 K12) |
| `GET /api/approvals/to-decide` | <*svc.decide_permissions()> oder finances.manage oder time.approve |
| `GET /api/approvals/{approval_id}` | Anfrage-Detail: nur anfragende Person oder wer sie nach dem Recht ihrer Art entscheiden darf, sonst 404 wie fremd (1.20 K12) |
| `POST /api/approvals/{approval_id}/decide` | <spec.decide_permission> |
| `POST /api/approvals/{approval_id}/request-changes` | <svc.kind_of(request).decide_permission> |
| `POST /api/approvals/{approval_id}/withdraw` | eigene Anfrage zurückziehen: nur die anfragende Person, sonst 404 wie fremd (1.20 K12) |
| `POST /api/assistant/ask` | assistant.use |
| `POST /api/assistant/ask/stream` | assistant.use |
| `POST /api/assistant/feedback` | assistant.use |
| `DELETE /api/assistant/history` | ganzen eigenen Verlauf löschen (nur eigene Person und Mandant; 1630) |
| `GET /api/assistant/history` | assistant.use |
| `DELETE /api/assistant/history/{conversation_id}` | eigene Unterhaltung im Verlauf löschen (nur eigene Person und Mandant, fremde 404; 1630) |
| `GET /api/assistant/history/{conversation_id}` | assistant.use |
| `POST /api/assistant/import/analyze-file` | assistant.use, meetings.edit |
| `POST /api/assistant/import/analyze-text` | assistant.use, meetings.edit |
| `POST /api/assistant/import/list/analyze` | assistant.use, meetings.edit |
| `POST /api/assistant/import/members/analyze` | assistant.use, participants.manage |
| `GET /api/assistant/my-week` | assistant.use |
| `GET /api/assistant/status` | eigener Zustand des KI-Assistenten (verfügbar ja/nein, keine Daten); Fragen prüfen assistant.use |
| `GET /api/assistant/tenant` | settings.manage |
| `PUT /api/assistant/tenant` | settings.manage · Feature assistant |
| `PUT /api/assistant/tenant/data` | settings.manage · Feature assistant |
| `PUT /api/assistant/tenant/history` | settings.manage · Feature assistant |
| `PUT /api/assistant/tenant/import` | settings.manage · Feature assistant |
| `GET /api/attendance/circles` | attendance.manage oder templates.edit oder templates.manage |
| `GET /api/attendance/people` | attendance.manage oder meetings.read |
| `POST /api/auth-security/accounts/{user_id}/revoke-sessions` | access.manage |
| `GET /api/auth-security/activity` | security.read |
| `POST /api/auth/account-link/complete` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/account-link/confirm` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/account-link/preview` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/bridge` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/bridge/preview` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/challenge/email/resend` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/challenge/email/verify` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/dbsc/refresh` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/dbsc/register` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/email-change/veto` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/factor-veto` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/login` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/logout` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/logout-all` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/passkeys/assertion/start` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/passkeys/assertion/verify` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/passkeys/setup/complete` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/passkeys/setup/start` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/setup/skip` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/totp/setup/complete` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/totp/setup/start` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/mfa/totp/verify` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `GET /api/auth/password-reset/available` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/password-reset/request` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `GET /api/auth/session` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `GET /api/auth/step-up` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/step-up` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `POST /api/auth/step-up/passkey/start` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `GET /api/auth/tenant-by-domain` | Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung |
| `ANY /api/caldav` | meetings.read |
| `GET /api/caldav-connections` | eigene CalDAV-Verbindungen (Kalender-Apps) |
| `POST /api/caldav-connections` | meetings.read |
| `POST /api/caldav-connections/preview` | meetings.read |
| `DELETE /api/caldav-connections/{connection_id}` | eigene CalDAV-Verbindung widerrufen (immer erlaubt, auch nach Rechteentzug) |
| `GET /api/caldav-connections/{connection_id}` | eigene CalDAV-Verbindung (Prüfung «Verbindung erkannt») |
| `PATCH /api/caldav-connections/{connection_id}` | meetings.read |
| `POST /api/caldav-connections/{connection_id}/reset-password` | meetings.read |
| `GET /api/caldav-settings` | settings.manage |
| `PATCH /api/caldav-settings` | settings.manage |
| `GET /api/caldav-write-policy` | meetings.read |
| `ANY /api/caldav/{path:path}` | meetings.read |
| `GET /api/calendar-feeds` | eigene Kalender-Abos |
| `GET /api/calendar-feeds/tag-options` | meetings.read |
| `DELETE /api/calendar-feeds/{kind}` | eigene Kalender-Abos |
| `PUT /api/calendar-feeds/{kind}` | meetings.read |
| `POST /api/calendar-feeds/{kind}/preview` | meetings.read |
| `POST /api/calendar-feeds/{kind}/regenerate` | meetings.read |
| `GET /api/capture-changes` | photos.manage |
| `POST /api/capture-changes/{batch_id}/undo` | photos.manage |
| `GET /api/clamav/status` | submissions.read |
| `GET /api/classification/deviations` | settings.manage |
| `GET /api/classification/policy` | settings.manage |
| `PUT /api/classification/policy` | settings.manage |
| `POST /api/claude-access/consent/approve` | files.read oder meetings.read oder photos.read oder submissions.read · Feature claude_access |
| `POST /api/claude-access/consent/deny` | Zustimmung ablehnen (gibt nichts frei); Rate-Limit |
| `POST /api/claude-access/consent/inspect` | Zustimmungsseite: zeigt nur eigene vorbereitete Verbindungen; Rate-Limit |
| `GET /api/claude-access/me` | eigener Zustand des Claude-Zugriffs (Freigaben, keine Vereinsdaten) |
| `GET /api/claude-access/me/connections` | eigene Claude-Verbindungen |
| `POST /api/claude-access/me/connections` | files.read oder meetings.read oder photos.read oder submissions.read · Feature claude_access |
| `PATCH /api/claude-access/me/connections/{connection_id}` | files.read oder meetings.read oder photos.read oder submissions.read · Feature claude_access |
| `GET /api/claude-access/me/connections/{connection_id}/log` | Zugriffsprotokoll der eigenen Claude-Verbindung |
| `POST /api/claude-access/me/connections/{connection_id}/prepare` | files.read oder meetings.read oder photos.read oder submissions.read · Feature claude_access |
| `POST /api/claude-access/me/connections/{connection_id}/revoke` | eigene Claude-Verbindung widerrufen (immer erlaubt, auch nach Rechteentzug) |
| `GET /api/claude-access/me/connections/{connection_id}/status` | Zustand der eigenen Claude-Verbindung (Assistent wartet auf Claude); Rate-Limit |
| `GET /api/claude-access/me/options` | files.read oder meetings.read oder photos.read oder submissions.read |
| `POST /api/claude-access/me/preview` | files.read oder meetings.read oder photos.read oder submissions.read · Feature claude_access |
| `GET /api/claude-access/tenant` | settings.manage |
| `PUT /api/claude-access/tenant` | settings.manage · Feature claude_access |
| `GET /api/claude-access/tenant/connections` | settings.manage |
| `GET /api/claude-access/tenant/connections/{connection_id}/log` | settings.manage |
| `POST /api/claude-access/tenant/connections/{connection_id}/revoke` | settings.manage |
| `GET /api/claude-access/tenant/users` | settings.manage |
| `POST /api/claude-access/tenant/users/search` | settings.manage |
| `PUT /api/claude-access/tenant/users/{user_id}` | settings.manage · Feature claude_access |
| `GET /api/cloud-import/jobs` | files.import |
| `POST /api/cloud-import/jobs` | files.import |
| `GET /api/cloud-import/jobs/{job_id}` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/browse` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/cancel` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/disconnect` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/finish-listing` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/google-drive/picker-ticket` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/google-photos/session` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/google-photos/session/poll` | files.import |
| `GET /api/cloud-import/jobs/{job_id}/items` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/manifest` | files.import |
| `GET /api/cloud-import/jobs/{job_id}/pending-uploads` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/preview` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/resume` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/selection` | files.import |
| `POST /api/cloud-import/jobs/{job_id}/start` | files.import · je nach Fall: files.manage, photos.manage |
| `POST /api/cloud-import/jobs/{job_id}/webdav/connect` | files.import |
| `POST /api/cloud-import/oauth/finish` | files.import |
| `GET /api/cloud-import/oauth/{provider_key}/callback` | OAuth-Callback ohne Sitzung: einmaliger state (Person/Mandant), PKCE, Rate-Limit; Verbindung erst mit Sitzung über finish (files.import) |
| `POST /api/cloud-import/oauth/{provider_key}/callback` | OAuth-Callback ohne Sitzung: einmaliger state (Person/Mandant), PKCE, Rate-Limit; Verbindung erst mit Sitzung über finish (files.import) |
| `POST /api/cloud-import/oauth/{provider_key}/start` | files.import |
| `POST /api/cloud-import/picker/google-drive/apply` | files.import |
| `POST /api/cloud-import/picker/google-drive/token` | files.import |
| `GET /api/cloud-import/providers` | files.import |
| `POST /api/cloud-import/uploads/{job_id}/archive` | files.import |
| `POST /api/cloud-import/uploads/{job_id}/files` | files.import |
| `GET /api/context-files/submission-photos` | meetings.read |
| `GET /api/context-visibility` | settings.manage |
| `PUT /api/context-visibility/{module}` | settings.manage |
| `GET /api/cycle-configs` | meetings.read |
| `POST /api/cycle-configs` | templates.manage |
| `DELETE /api/cycle-configs/{cycle_config_id}` | templates.manage |
| `GET /api/cycle-configs/{cycle_config_id}` | meetings.read |
| `PUT /api/cycle-configs/{cycle_config_id}` | templates.manage |
| `GET /api/cycle-configs/{cycle_config_id}/cycles` | meetings.read |
| `GET /api/cycle-configs/{cycle_config_id}/delete-impact` | templates.manage |
| `POST /api/cycle-configs/{cycle_config_id}/primary` | templates.manage |
| `GET /api/dashboard` | eigene Übersicht: je Widget prüft dashboard_service dieselben Rechte wie der Fach-Endpunkt (ruft dessen Route auf); ohne Recht kein Widget |
| `POST /api/dispatches/{dispatch_id}/retry` | meetings.read |
| `GET /api/document-assets` | meetings.read |
| `POST /api/document-assets` | settings.manage |
| `POST /api/document-assets/merge-duplicates` | settings.manage |
| `DELETE /api/document-assets/{asset_id}` | settings.manage |
| `PATCH /api/document-assets/{asset_id}` | settings.manage |
| `GET /api/document-assets/{asset_id}/content` | meetings.read |
| `GET /api/document-assets/{asset_id}/references` | meetings.read |
| `GET /api/document-brands` | meetings.read |
| `POST /api/document-brands` | settings.manage |
| `DELETE /api/document-brands/{brand_id}` | settings.manage |
| `GET /api/document-brands/{brand_id}` | meetings.read |
| `PATCH /api/document-brands/{brand_id}` | settings.manage |
| `POST /api/document-brands/{brand_id}/archive` | settings.manage |
| `GET /api/document-brands/{brand_id}/revisions` | meetings.read |
| `POST /api/document-brands/{brand_id}/revisions/{revision_id}/restore` | settings.manage |
| `GET /api/document-components` | meetings.read |
| `POST /api/document-components` | templates.edit · Feature document_designer |
| `DELETE /api/document-components/{component_id}` | templates.edit |
| `PATCH /api/document-components/{component_id}` | templates.edit · Feature document_designer |
| `GET /api/document-settings` | meetings.read |
| `PATCH /api/document-settings` | settings.manage |
| `GET /api/document-studio/capabilities` | meetings.read |
| `GET /api/document-studio/catalog` | meetings.read |
| `GET /api/document-studio/examples` | meetings.read |
| `POST /api/document-studio/examples/{example_key}/import` | settings.manage, templates.edit · Feature document_designer |
| `GET /api/document-studio/examples/{example_key}/thumbnail` | meetings.read |
| `GET /api/document-studio/fonts/{file_name}` | meetings.read |
| `GET /api/document-studio/protocols/{protocol_id}/design` | templates.edit · Feature document_designer |
| `POST /api/document-studio/protocols/{protocol_id}/design` | templates.edit · Feature document_designer |
| `GET /api/document-studio/session-templates/{template_id}/designs` | meetings.read |
| `POST /api/document-studio/session-templates/{template_id}/designs/{document_type}` | templates.edit · Feature document_designer |
| `GET /api/document-template-assignments` | meetings.read |
| `PUT /api/document-template-assignments` | settings.manage |
| `GET /api/document-templates` | meetings.read |
| `POST /api/document-templates` | templates.edit · Feature document_designer |
| `POST /api/document-templates/archive-unused` | settings.manage, templates.edit |
| `POST /api/document-templates/validate` | meetings.read |
| `DELETE /api/document-templates/{template_id}` | settings.manage, templates.edit |
| `GET /api/document-templates/{template_id}` | meetings.read |
| `PATCH /api/document-templates/{template_id}` | settings.manage, templates.edit · Feature document_designer |
| `POST /api/document-templates/{template_id}/archive` | settings.manage, templates.edit |
| `GET /api/document-templates/{template_id}/compare` | meetings.read |
| `DELETE /api/document-templates/{template_id}/draft` | templates.edit |
| `PUT /api/document-templates/{template_id}/draft` | templates.edit · Feature document_designer |
| `POST /api/document-templates/{template_id}/duplicate` | templates.edit · Feature document_designer |
| `GET /api/document-templates/{template_id}/protocol-structure` | meetings.read |
| `POST /api/document-templates/{template_id}/publish` | settings.manage, templates.edit · Feature document_designer |
| `GET /api/document-templates/{template_id}/revisions` | meetings.read |
| `GET /api/document-templates/{template_id}/revisions/{revision_id}` | meetings.read |
| `POST /api/document-templates/{template_id}/revisions/{revision_id}/restore` | templates.edit · Feature document_designer |
| `GET /api/document-templates/{template_id}/thumbnail` | meetings.read |
| `GET /api/document-verification` | meetings.read |
| `PATCH /api/document-verification` | settings.manage |
| `DELETE /api/document-verification/request` | settings.manage |
| `POST /api/document-verification/request` | settings.manage |
| `POST /api/documents/export` | meetings.read |
| `POST /api/documents/export/columns` | meetings.read |
| `POST /api/documents/export/preview` | meetings.read |
| `GET /api/documents/exports` | meetings.read |
| `POST /api/documents/preview` | meetings.read, settings.manage, templates.edit |
| `POST /api/documents/preview/canvas` | meetings.read, settings.manage, templates.edit |
| `POST /api/documents/preview/pdf` | meetings.read, settings.manage, templates.edit |
| `POST /api/documents/render` | meetings.read |
| `GET /api/documents/render-jobs/{job_id}` | meetings.read |
| `GET /api/documents/sources/{source}` | finances.read, meetings.read + meetings.edit oder participants.manage · je nach Fall: meetings.edit, photos.read |
| `GET /api/documents/{document_id}` | meetings.read |
| `GET /api/documents/{document_id}/crop` | meetings.read |
| `POST /api/documents/{document_id}/crop` | files.manage oder photos.manage |
| `POST /api/documents/{document_id}/reprocess` | meetings.edit |
| `GET /api/documents/{document_id}/versions/{version_id}/files/{role}` | meetings.read |
| `POST /api/documents/{document_id}/versions/{version_id}/files/{role}/protected-download` | meetings.read |
| `GET /api/documents/{document_id}/versions/{version_id}/text` | meetings.read |
| `GET /api/dpa` | settings.manage |
| `POST /api/dpa/accept` | settings.manage |
| `GET /api/dpa/{version_id}/document` | settings.manage |
| `GET /api/element-definitions` | meetings.read |
| `POST /api/element-definitions` | templates.edit |
| `DELETE /api/element-definitions/{element_definition_id}` | templates.edit |
| `GET /api/element-definitions/{element_definition_id}` | meetings.read |
| `PATCH /api/element-definitions/{element_definition_id}` | templates.edit |
| `GET /api/event-field-config` | meetings.read |
| `PUT /api/event-field-config` | settings.manage |
| `GET /api/event-reminder-settings` | settings.manage |
| `PUT /api/event-reminder-settings` | settings.manage |
| `GET /api/event-reminder-settings/preview` | settings.manage |
| `GET /api/events` | meetings.read |
| `POST /api/events` | meetings.edit |
| `GET /api/events/attendance-summary` | meetings.read |
| `GET /api/events/import-batches` | meetings.edit |
| `POST /api/events/import-batches/{batch_id}/undo` | meetings.edit |
| `GET /api/events/import-batches/{batch_id}/undo-preview` | meetings.edit |
| `POST /api/events/import-csv` | meetings.edit |
| `POST /api/events/import-csv/preview` | meetings.edit |
| `GET /api/events/import-format` | meetings.edit |
| `POST /api/events/import-free/analyze-file` | meetings.edit |
| `POST /api/events/import-free/analyze-image` | meetings.edit |
| `POST /api/events/import-free/analyze-text` | meetings.edit |
| `POST /api/events/import-rows` | meetings.edit |
| `POST /api/events/import-rows/preview` | meetings.edit |
| `GET /api/events/import-template` | meetings.edit |
| `GET /api/events/people` | meetings.read |
| `POST /api/events/rename-tag` | meetings.edit |
| `DELETE /api/events/{event_id}` | meetings.edit |
| `PATCH /api/events/{event_id}` | meetings.edit |
| `GET /api/events/{event_id}/attendance` | Termin-Anwesenheit: meetings.read oder eingeladen (eigene Zeile, Ressourcenregel), sonst 404 wie fremd (_require_view, kein Orakel); Liste/Grund zusätzlich nach Leseregel bzw. attendance.manage (1.16) |
| `POST /api/events/{event_id}/attendance/close` | je nach Fall: attendance.manage |
| `POST /api/events/{event_id}/attendance/guests` | je nach Fall: attendance.manage |
| `DELETE /api/events/{event_id}/attendance/guests/{participant_id}` | je nach Fall: attendance.manage |
| `POST /api/events/{event_id}/attendance/mark-present` | je nach Fall: attendance.manage |
| `POST /api/events/{event_id}/attendance/reopen` | je nach Fall: attendance.manage |
| `POST /api/events/{event_id}/attendance/rsvp-links/revoke` | je nach Fall: attendance.manage |
| `PUT /api/events/{event_id}/attendance/settings` | je nach Fall: attendance.manage |
| `POST /api/events/{event_id}/attendance/{participant_id}/rsvp` | je nach Fall: attendance.manage |
| `POST /api/events/{event_id}/attendance/{participant_id}/status` | je nach Fall: attendance.manage |
| `PUT /api/events/{event_id}/classification` | meetings.edit |
| `GET /api/events/{event_id}/delete-impact` | meetings.edit |
| `GET /api/events/{event_id}/dispatch/preview` | meetings.read |
| `POST /api/events/{event_id}/dispatch/send` | meetings.read |
| `POST /api/events/{event_id}/hitobito/relink` | integrations.manage, participants.manage · je nach Fall: meetings.edit |
| `POST /api/events/{event_id}/hitobito/unlink` | integrations.manage, participants.manage · je nach Fall: meetings.edit |
| `GET /api/events/{event_id}/origin` | meetings.read |
| `DELETE /api/events/{event_id}/publication` | meetings.edit |
| `POST /api/events/{event_id}/publication` | meetings.edit, sharing.public |
| `POST /api/events/{event_id}/todo-takeover` | meetings.edit, meetings.read |
| `GET /api/events/{event_id}/todo-takeover/candidates` | meetings.edit, meetings.read |
| `GET /api/events/{event_id}/todo-takeover/proposal` | meetings.edit, meetings.read |
| `POST /api/expenses` | expenses.submit · Feature finance |
| `GET /api/expenses/links` | expenses.decide · Feature finance |
| `POST /api/expenses/links` | expenses.decide · Feature finance |
| `DELETE /api/expenses/links/{link_id}` | expenses.decide · Feature finance |
| `GET /api/expenses/mine` | expenses.submit · Feature finance |
| `DELETE /api/expenses/{claim_id}` | expenses.submit · Feature finance |
| `GET /api/expenses/{claim_id}` | expenses.decide oder expenses.submit oder finances.manage · Feature finance (lesen) |
| `PUT /api/expenses/{claim_id}` | expenses.submit · Feature finance |
| `PUT /api/expenses/{claim_id}/accounts` | expenses.decide · Feature finance |
| `POST /api/expenses/{claim_id}/files` | expenses.submit · Feature finance |
| `DELETE /api/expenses/{claim_id}/files/{file_id}` | expenses.submit · Feature finance |
| `GET /api/expenses/{claim_id}/files/{file_id}/content` | expenses.decide oder expenses.submit oder finances.manage · Feature finance (lesen) |
| `POST /api/expenses/{claim_id}/pay` | finances.manage · Feature finance |
| `POST /api/expenses/{claim_id}/payment-order` | finances.manage · Feature finance |
| `POST /api/expenses/{claim_id}/submit` | expenses.submit · Feature finance |
| `GET /api/files` | files.read oder photos.read · je nach Fall: photos.read |
| `GET /api/files/album-pending-releases` | photos.read |
| `GET /api/files/album-share-requests` | photos.read |
| `GET /api/files/albums` | photos.read |
| `POST /api/files/albums` | photos.manage |
| `DELETE /api/files/albums/{album_id}` | photos.manage |
| `PATCH /api/files/albums/{album_id}` | photos.manage |
| `PUT /api/files/albums/{album_id}/classification` | photos.manage |
| `POST /api/files/albums/{album_id}/items` | photos.manage, photos.read |
| `POST /api/files/albums/{album_id}/items/remove` | photos.manage, photos.read |
| `PATCH /api/files/albums/{album_id}/items/{file_id}/best` | photos.manage, photos.read |
| `PATCH /api/files/albums/{album_id}/my-share` | photos.manage |
| `DELETE /api/files/albums/{album_id}/publication` | photos.manage |
| `POST /api/files/albums/{album_id}/publication` | photos.manage, sharing.public |
| `POST /api/files/albums/{album_id}/release` | photos.manage |
| `POST /api/files/albums/{album_id}/respond` | photos.manage · Feature photo_sharing |
| `POST /api/files/albums/{album_id}/shares` | photos.manage · Feature photo_sharing |
| `DELETE /api/files/albums/{album_id}/shares/{tenant_public_id}` | photos.manage |
| `PATCH /api/files/albums/{album_id}/shares/{tenant_public_id}` | photos.manage · Feature photo_sharing |
| `GET /api/files/analysis-progress` | photos.read |
| `POST /api/files/bulk-assign-target` | photos.manage · je nach Fall: submissions.manage |
| `POST /api/files/bulk-capture-date` | photos.manage |
| `POST /api/files/bulk-capture-date/preview` | photos.manage |
| `POST /api/files/bulk-classification` | files.manage oder photos.manage |
| `POST /api/files/bulk-delete` | photos.manage |
| `POST /api/files/bulk-event-link` | photos.manage |
| `POST /api/files/bulk-keywords` | files.manage oder photos.manage · je nach Fall: <P.FILES_MANAGE if write else P.FILES_READ>, <P.PHOTOS_MANAGE if write else P.PHOTOS_READ> |
| `POST /api/files/bulk-tags` | photos.manage · je nach Fall: files.manage |
| `POST /api/files/bulk-time-marker-link` | photos.manage |
| `POST /api/files/discard-uploads` | files.manage oder photos.manage |
| `POST /api/files/document-uploads` | files.manage · je nach Fall: photos.manage, submissions.manage |
| `POST /api/files/duplicate-check` | files.read oder photos.read |
| `GET /api/files/gallery-upload-jobs` | photos.manage |
| `GET /api/files/gallery-upload-jobs/{job_id}` | photos.manage |
| `POST /api/files/gallery-uploads` | photos.manage · je nach Fall: submissions.manage |
| `POST /api/files/keywords-summary` | files.read oder photos.read · je nach Fall: <P.FILES_MANAGE if write else P.FILES_READ>, <P.PHOTOS_MANAGE if write else P.PHOTOS_READ> |
| `GET /api/files/similarity-groups` | photos.read |
| `GET /api/files/stats` | files.read oder photos.read |
| `GET /api/files/tags` | files.read oder photos.read |
| `GET /api/files/timeline` | photos.read |
| `GET /api/files/trash` | files.manage oder photos.manage |
| `POST /api/files/trash` | files.manage oder photos.manage |
| `POST /api/files/trash/empty` | files.manage oder photos.manage |
| `POST /api/files/trash/purge` | files.manage oder photos.manage |
| `POST /api/files/trash/restore` | files.manage oder photos.manage |
| `GET /api/files/trash/{file_id}/thumbnail` | files.manage oder photos.manage |
| `POST /api/files/upload-precheck` | files.manage oder photos.manage |
| `GET /api/files/upload-target-shared-albums` | photos.manage · je nach Fall: submissions.manage |
| `PATCH /api/files/{file_id}/best` | photos.manage |
| `GET /api/finance-settings` | meetings.read |
| `PATCH /api/finance-settings` | settings.manage · Feature finance |
| `PUT /api/finance-settings/fines` | settings.manage · Feature finance |
| `GET /api/finance/accounting/settings` | finances.read |
| `PUT /api/finance/accounting/settings` | settings.manage · je nach Fall: finances.close, finances.manage · Feature finance |
| `GET /api/finance/accounts` | finances.read |
| `POST /api/finance/accounts` | finances.manage |
| `DELETE /api/finance/accounts/{account_id}` | finances.manage |
| `PATCH /api/finance/accounts/{account_id}` | finances.manage |
| `GET /api/finance/accounts/{account_id}/balance` | finances.read |
| `GET /api/finance/accounts/{account_id}/summary` | finances.read |
| `GET /api/finance/accounts/{account_id}/transactions` | finances.read |
| `POST /api/finance/accounts/{account_id}/transactions` | finances.manage |
| `GET /api/finance/archive` | finances.read · Feature finance (lesen) |
| `POST /api/finance/archive/imports` | finances.manage · Feature finance |
| `POST /api/finance/archive/preview` | finances.manage · Feature finance |
| `DELETE /api/finance/archive/{batch_id}` | finances.manage · Feature finance |
| `GET /api/finance/archive/{batch_id}` | finances.read · Feature finance (lesen) |
| `GET /api/finance/assets` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/assets` | finances.manage · Feature accounting |
| `DELETE /api/finance/assets/{asset_id}` | finances.manage · Feature accounting |
| `GET /api/finance/assets/{asset_id}` | finances.read · Feature accounting (lesen) |
| `PATCH /api/finance/assets/{asset_id}` | finances.manage · Feature accounting |
| `POST /api/finance/assets/{asset_id}/book` | finances.manage · Feature accounting |
| `POST /api/finance/assets/{asset_id}/book-due` | finances.manage · Feature accounting |
| `POST /api/finance/assets/{asset_id}/depreciation/{year}/reverse` | finances.manage · Feature accounting |
| `GET /api/finance/bank/accounts` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/bank/csv-imports` | finances.manage · Feature accounting |
| `POST /api/finance/bank/csv-preview` | finances.manage · Feature accounting |
| `GET /api/finance/bank/imports` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/bank/imports` | finances.manage · Feature accounting |
| `GET /api/finance/bank/imports/{import_id}` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/bank/imports/{import_id}/confirm-clear` | finances.manage · Feature accounting |
| `GET /api/finance/bank/invoice-candidates` | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/bank/lines/confirm` | finances.manage · Feature accounting |
| `POST /api/finance/bank/lines/{line_id}/assign-invoice` | finances.manage · Feature accounting |
| `POST /api/finance/bank/lines/{line_id}/assign-supplier-invoice` | finances.manage · Feature accounting, business_partners |
| `POST /api/finance/bank/lines/{line_id}/book` | finances.manage · Feature accounting |
| `POST /api/finance/bank/lines/{line_id}/ignore` | finances.manage · Feature accounting |
| `POST /api/finance/bank/lines/{line_id}/undo` | finances.manage · Feature accounting |
| `GET /api/finance/bank/settings` | finances.read · Feature accounting (lesen) |
| `PUT /api/finance/bank/settings` | finances.manage · je nach Fall: settings.manage · Feature accounting |
| `GET /api/finance/books` | finances.read |
| `POST /api/finance/books` | finances.manage · Feature finance |
| `PATCH /api/finance/books/{book_id}` | finances.manage · Feature finance |
| `POST /api/finance/books/{book_id}/archive` | finances.manage · Feature finance |
| `POST /api/finance/books/{book_id}/default` | finances.manage · Feature finance |
| `POST /api/finance/books/{book_id}/method` | finances.manage, settings.manage · Feature finance |
| `GET /api/finance/books/{book_id}/method-back` | finances.close, finances.manage, settings.manage · Feature finance |
| `POST /api/finance/books/{book_id}/method-back` | finances.close, finances.manage, settings.manage · Feature finance |
| `POST /api/finance/books/{book_id}/method-preview` | finances.manage, settings.manage · Feature finance |
| `POST /api/finance/books/{book_id}/unarchive` | finances.manage · Feature finance |
| `GET /api/finance/budget` | finances.read · Feature accounting (lesen) |
| `DELETE /api/finance/budget/accounts/{account}` | finances.manage · Feature accounting |
| `PUT /api/finance/budget/accounts/{account}` | finances.manage · Feature accounting |
| `GET /api/finance/categories` | finances.read |
| `POST /api/finance/categories` | finances.manage |
| `POST /api/finance/categories/apply-template` | finances.manage |
| `DELETE /api/finance/categories/{category_id}` | finances.manage |
| `PATCH /api/finance/categories/{category_id}` | finances.manage |
| `GET /api/finance/credit-balances` | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/credit-balances/{credit_id}/apply` | finances.manage · Feature invoicing |
| `POST /api/finance/credit-balances/{credit_id}/keep` | finances.manage · Feature invoicing |
| `POST /api/finance/credit-balances/{credit_id}/refund` | finances.manage · Feature invoicing |
| `POST /api/finance/credit-balances/{credit_id}/refund/cancel` | finances.manage · Feature invoicing |
| `GET /api/finance/decisions` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/decisions` | finances.manage · Feature accounting |
| `DELETE /api/finance/decisions/{decision}` | finances.manage · Feature accounting |
| `GET /api/finance/decisions/{decision}` | finances.read · Feature accounting (lesen) |
| `PUT /api/finance/decisions/{decision}` | finances.manage · Feature accounting |
| `GET /api/finance/dues/member-status` | finances.read · Feature invoicing (lesen) |
| `GET /api/finance/dues/runs` | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/dues/runs` | finances.manage · Feature invoicing |
| `DELETE /api/finance/dues/runs/{run_id}` | finances.manage · Feature invoicing |
| `GET /api/finance/dues/runs/{run_id}` | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/dues/runs/{run_id}/issue` | finances.manage · Feature invoicing |
| `PATCH /api/finance/dues/runs/{run_id}/items/{item_id}` | finances.manage · Feature invoicing |
| `POST /api/finance/dues/runs/{run_id}/recompute` | finances.manage · Feature invoicing |
| `GET /api/finance/dues/types` | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/dues/types` | finances.manage · Feature invoicing |
| `PATCH /api/finance/dues/types/{type_id}` | finances.manage · Feature invoicing |
| `POST /api/finance/dues/types/{type_id}/archive` | finances.manage · Feature invoicing |
| `GET /api/finance/event-options` | finances.read |
| `POST /api/finance/events/{event_id}/receipts-export` | finances.read |
| `GET /api/finance/events/{event_id}/settlement` | finances.read |
| `POST /api/finance/export/banana` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/fiscal-years` | finances.read |
| `PATCH /api/finance/fiscal-years/{fiscal_year_id}` | finances.manage |
| `POST /api/finance/fiscal-years/{fiscal_year_id}/close` | je nach Fall: finances.close, finances.manage |
| `POST /api/finance/fiscal-years/{fiscal_year_id}/reopen` | history.edit · je nach Fall: finances.close, finances.manage |
| `GET /api/finance/handovers` | finances.read · Feature finance (lesen) |
| `POST /api/finance/handovers` | finances.manage · Feature finance |
| `GET /api/finance/handovers/{handover_id}` | finances.read · Feature finance (lesen) |
| `PATCH /api/finance/handovers/{handover_id}` | finances.manage · Feature finance |
| `POST /api/finance/handovers/{handover_id}/cancel` | finances.manage · Feature finance |
| `POST /api/finance/handovers/{handover_id}/confirm` | finances.manage · Feature finance |
| `POST /api/finance/handovers/{handover_id}/refresh` | finances.manage · Feature finance |
| `POST /api/finance/import/chart` | finances.manage · Feature accounting |
| `POST /api/finance/import/chart/apply` | finances.manage · Feature accounting |
| `GET /api/finance/invoices` | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/invoices` | finances.manage · je nach Fall: partners.read · Feature business_partners, invoicing |
| `POST /api/finance/invoices/print` | finances.manage · je nach Fall: participants.contact_details · Feature invoicing |
| `GET /api/finance/invoices/recipients` | finances.manage · Feature invoicing |
| `GET /api/finance/invoices/reminders` | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/invoices/reminders/post-print` | finances.manage · je nach Fall: participants.contact_details · Feature invoicing |
| `POST /api/finance/invoices/reminders/send` | finances.manage · Feature invoicing |
| `POST /api/finance/invoices/reminders/{reminder_id}/cancel` | finances.manage · Feature invoicing |
| `POST /api/finance/invoices/reminders/{reminder_id}/mark-sent` | finances.manage · Feature invoicing |
| `GET /api/finance/invoices/reminders/{reminder_id}/pdf` | finances.read · je nach Fall: participants.contact_details · Feature invoicing (lesen) |
| `GET /api/finance/invoices/settings` | finances.read · Feature invoicing (lesen) |
| `PUT /api/finance/invoices/settings` | finances.manage · Feature invoicing |
| `GET /api/finance/invoices/vat-report` | finances.read · Feature invoicing (lesen) |
| `DELETE /api/finance/invoices/{invoice_id}` | finances.manage · Feature invoicing |
| `GET /api/finance/invoices/{invoice_id}` | finances.read · Feature invoicing (lesen) |
| `PATCH /api/finance/invoices/{invoice_id}` | finances.manage · je nach Fall: partners.read · Feature business_partners, invoicing |
| `GET /api/finance/invoices/{invoice_id}/billing` | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/invoices/{invoice_id}/billing/{billing_key}/remove` | billing.manage oder finances.manage · Feature invoicing, project_billing, projects |
| `POST /api/finance/invoices/{invoice_id}/cancel` | finances.manage · Feature invoicing |
| `POST /api/finance/invoices/{invoice_id}/credit` | finances.manage · Feature invoicing |
| `POST /api/finance/invoices/{invoice_id}/fees/waive` | finances.manage · Feature invoicing |
| `POST /api/finance/invoices/{invoice_id}/issue` | finances.manage · Feature invoicing |
| `POST /api/finance/invoices/{invoice_id}/payments` | finances.manage · Feature invoicing |
| `GET /api/finance/invoices/{invoice_id}/pdf` | finances.read · je nach Fall: participants.contact_details · Feature invoicing (lesen) |
| `DELETE /api/finance/invoices/{invoice_id}/reminder-block` | finances.manage · Feature invoicing |
| `PUT /api/finance/invoices/{invoice_id}/reminder-block` | finances.manage · Feature invoicing |
| `POST /api/finance/invoices/{invoice_id}/send` | finances.manage · Feature invoicing |
| `PUT /api/finance/invoices/{invoice_id}/timesheet-mode` | finances.manage, finances.read · Feature invoicing, invoicing (lesen) |
| `GET /api/finance/invoices/{invoice_id}/timesheet.pdf` | finances.read · Feature invoicing (lesen) |
| `POST /api/finance/invoices/{invoice_id}/write-off` | finances.manage · Feature invoicing |
| `POST /api/finance/invoices/{invoice_id}/write-off/reverse` | finances.manage · Feature invoicing |
| `GET /api/finance/journal` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/journal` | finances.manage · Feature accounting |
| `GET /api/finance/journal-templates` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/journal-templates` | finances.manage · Feature accounting |
| `DELETE /api/finance/journal-templates/{template_id}` | finances.manage · Feature accounting |
| `PATCH /api/finance/journal-templates/{template_id}` | finances.manage · Feature accounting |
| `GET /api/finance/journal/{entry_id}/receipts` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/journal/{entry_id}/receipts` | finances.manage · Feature accounting |
| `POST /api/finance/journal/{entry_id}/reverse` | finances.manage · Feature accounting |
| `GET /api/finance/ledger-accounts` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/ledger-accounts` | finances.manage · Feature accounting |
| `POST /api/finance/ledger-accounts/apply-template` | finances.manage · Feature accounting |
| `DELETE /api/finance/ledger-accounts/{account_id}` | finances.manage · Feature accounting |
| `PATCH /api/finance/ledger-accounts/{account_id}` | finances.manage · Feature accounting |
| `GET /api/finance/ledger/balances` | finances.read |
| `DELETE /api/finance/partners/{partner_id}/reminder-block` | finances.manage, partners.manage · Feature business_partners, invoicing |
| `PUT /api/finance/partners/{partner_id}/reminder-block` | finances.manage, partners.manage · Feature business_partners, invoicing |
| `GET /api/finance/payers` | finances.read, partners.read · Feature business_partners (lesen), invoicing (lesen) |
| `POST /api/finance/payers` | finances.manage, partners.read · je nach Fall: participants.contact_details, partners.manage · Feature business_partners, invoicing |
| `POST /api/finance/payers/{link_id}/confirm` | finances.manage, partners.read · Feature business_partners, invoicing |
| `POST /api/finance/payers/{link_id}/end` | finances.manage, partners.read · Feature business_partners, invoicing |
| `POST /api/finance/payers/{link_id}/reject` | finances.manage, partners.read · Feature business_partners, invoicing |
| `GET /api/finance/payment-orders` | finances.read · Feature finance (lesen) |
| `POST /api/finance/payment-orders` | finances.manage · Feature finance |
| `DELETE /api/finance/payment-orders/{order_id}` | finances.manage · Feature finance |
| `GET /api/finance/payment-orders/{order_id}` | finances.read · Feature finance (lesen) |
| `PUT /api/finance/payment-orders/{order_id}` | finances.manage · Feature finance |
| `POST /api/finance/payment-orders/{order_id}/lines` | finances.manage · Feature finance |
| `DELETE /api/finance/payment-orders/{order_id}/lines/{line_id}` | finances.manage · Feature finance |
| `PUT /api/finance/payment-orders/{order_id}/lines/{line_id}` | finances.manage · Feature finance |
| `POST /api/finance/payment-orders/{order_id}/pain001` | finances.manage · je nach Fall: participants.contact_details · Feature finance |
| `GET /api/finance/project-budget` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/project-budget/events/{event}` | finances.read · Feature accounting (lesen) |
| `DELETE /api/finance/project-budget/events/{event}/accounts/{account}` | finances.manage · Feature accounting |
| `PUT /api/finance/project-budget/events/{event}/accounts/{account}` | finances.manage · Feature accounting |
| `GET /api/finance/project-options` | finances.read |
| `GET /api/finance/projects/{project_id}/financials` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/projects/{project_id}/lines` | finances.read · Feature accounting (lesen) |
| `POST /api/finance/receipts/scan` | finances.manage |
| `DELETE /api/finance/receipts/{receipt_id}` | finances.manage |
| `PUT /api/finance/receipts/{receipt_id}/classification` | finances.manage |
| `GET /api/finance/receipts/{receipt_id}/content` | finances.read |
| `POST /api/finance/receipts/{receipt_id}/protected-download` | finances.read |
| `GET /api/finance/receipts/{receipt_id}/thumbnail` | finances.read |
| `GET /api/finance/reports/balance-sheet` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/reports/consolidated/balance-sheet` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/reports/consolidated/income-statement` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/reports/group/{account_id}` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/reports/income-statement` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/reports/kpis` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/reports/liquidity` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/supplier-invoices` | finances.read · Feature business_partners (lesen), finance (lesen) |
| `POST /api/finance/supplier-invoices` | finances.manage, partners.read · Feature business_partners, finance |
| `GET /api/finance/supplier-invoices-vat-report` | finances.read · Feature business_partners (lesen), finance (lesen) |
| `POST /api/finance/supplier-invoices/payment-check` | finances.manage · Feature business_partners, finance |
| `POST /api/finance/supplier-invoices/payment-order` | finances.manage · Feature business_partners, finance |
| `POST /api/finance/supplier-invoices/scan` | finances.manage · Feature business_partners, finance |
| `GET /api/finance/supplier-invoices/settings` | finances.read · Feature business_partners (lesen), finance (lesen) |
| `PUT /api/finance/supplier-invoices/settings` | finances.manage, settings.manage · Feature business_partners, finance |
| `DELETE /api/finance/supplier-invoices/{invoice_id}` | finances.manage · Feature business_partners, finance |
| `GET /api/finance/supplier-invoices/{invoice_id}` | finances.read · Feature business_partners (lesen), finance (lesen) |
| `PUT /api/finance/supplier-invoices/{invoice_id}` | finances.manage, partners.read · Feature business_partners, finance |
| `POST /api/finance/supplier-invoices/{invoice_id}/approve` | finances.manage · Feature business_partners, finance |
| `POST /api/finance/supplier-invoices/{invoice_id}/cancel` | finances.manage · Feature business_partners, finance |
| `POST /api/finance/supplier-invoices/{invoice_id}/capture` | finances.manage · Feature business_partners, finance |
| `POST /api/finance/supplier-invoices/{invoice_id}/payments` | finances.manage · Feature business_partners, finance |
| `POST /api/finance/supplier-invoices/{invoice_id}/payments/{payment_id}/reverse` | finances.manage · Feature business_partners, finance |
| `GET /api/finance/supplier-invoices/{invoice_id}/receipts` | finances.read · Feature business_partners (lesen), finance (lesen) |
| `POST /api/finance/supplier-invoices/{invoice_id}/receipts` | finances.manage · Feature business_partners, finance |
| `POST /api/finance/supplier-invoices/{invoice_id}/write-off` | finances.manage · Feature business_partners, finance |
| `GET /api/finance/task-package-budget` | finances.read · Feature accounting (lesen) |
| `GET /api/finance/task-package-budget/packages/{package}` | finances.read · Feature accounting (lesen) |
| `DELETE /api/finance/task-package-budget/packages/{package}/accounts/{account}` | finances.manage · Feature accounting |
| `PUT /api/finance/task-package-budget/packages/{package}/accounts/{account}` | finances.manage · Feature accounting |
| `GET /api/finance/task-package-options` | finances.read |
| `DELETE /api/finance/transactions/{tx_id}` | finances.manage |
| `PATCH /api/finance/transactions/{tx_id}` | finances.manage |
| `GET /api/finance/transactions/{tx_id}/receipts` | finances.read |
| `POST /api/finance/transactions/{tx_id}/receipts` | finances.manage |
| `POST /api/finance/transactions/{tx_id}/reverse` | finances.manage |
| `POST /api/finance/transfers` | finances.manage · Feature finance |
| `POST /api/finance/transfers/{transfer_group}/reverse` | finances.manage · Feature finance |
| `GET /api/fines` | eigene Bussen; alle nur mit reports.personal (im Rumpf) · Feature finance (lesen), fines (lesen) |
| `POST /api/fines` | fines.manage |
| `GET /api/fines/open-summary` | Summe der eigenen Bussen; alle nur mit reports.personal (im Rumpf, wie list_fines) · Feature finance (lesen), fines (lesen) |
| `GET /api/fines/tariff` | meetings.read · Feature finance (lesen), fines (lesen) |
| `PUT /api/fines/tariff` | fines.manage · Feature finance |
| `DELETE /api/fines/{fine_id}` | fines.manage |
| `POST /api/fines/{fine_id}/collect` | fines.manage · Feature finance |
| `POST /api/fines/{fine_id}/refund` | finances.manage, fines.manage · Feature finance |
| `POST /api/fines/{fine_id}/reopen` | fines.manage · Feature finance |
| `POST /api/fines/{fine_id}/restore` | fines.manage |
| `GET /api/inbox` | eigene Benachrichtigungen in der App |
| `POST /api/inbox/items/{item_id}/read` | eigene Benachrichtigung gelesen/ungelesen |
| `POST /api/inbox/read-all` | eigene Benachrichtigungen alle gelesen |
| `POST /api/inbox/seen` | eigene Benachrichtigungen zu einem geöffneten Subjekt gelesen |
| `GET /api/inbox/summary` | eigene Benachrichtigungen in der App (Zähler) |
| `GET /api/integrations/connections` | integrations.manage |
| `POST /api/integrations/connections` | integrations.manage |
| `POST /api/integrations/connections/upload` | integrations.manage |
| `DELETE /api/integrations/connections/{connection_id}` | integrations.manage · je nach Fall: participants.manage |
| `PATCH /api/integrations/connections/{connection_id}` | integrations.manage |
| `GET /api/integrations/connections/{connection_id}/runs` | integrations.manage |
| `POST /api/integrations/connections/{connection_id}/sync` | integrations.manage · je nach Fall: participants.manage |
| `GET /api/integrations/connections/{connection_id}/upcoming` | integrations.manage, meetings.read |
| `POST /api/integrations/connections/{connection_id}/upload` | integrations.manage |
| `POST /api/integrations/ecamp3/camps` | integrations.manage |
| `POST /api/integrations/hitobito/connections` | integrations.manage, participants.manage · je nach Fall: access.manage |
| `PATCH /api/integrations/hitobito/connections/{connection_id}` | integrations.manage, participants.manage |
| `GET /api/integrations/hitobito/connections/{connection_id}/conflicts` | integrations.manage, participants.manage |
| `POST /api/integrations/hitobito/connections/{connection_id}/conflicts/resolve` | integrations.manage, participants.manage · je nach Fall: access.manage |
| `GET /api/integrations/hitobito/connections/{connection_id}/events` | integrations.manage, participants.manage · je nach Fall: meetings.edit |
| `PUT /api/integrations/hitobito/connections/{connection_id}/events/settings` | integrations.manage, participants.manage · je nach Fall: meetings.edit |
| `POST /api/integrations/hitobito/connections/{connection_id}/events/sync` | integrations.manage, participants.manage · je nach Fall: meetings.edit |
| `GET /api/integrations/hitobito/connections/{connection_id}/events/{link_id}` | integrations.manage, participants.manage · je nach Fall: meetings.edit |
| `POST /api/integrations/hitobito/connections/{connection_id}/events/{link_id}/decide` | integrations.manage, participants.manage · je nach Fall: meetings.edit |
| `POST /api/integrations/hitobito/connections/{connection_id}/events/{link_id}/reopen` | integrations.manage, participants.manage · je nach Fall: meetings.edit |
| `POST /api/integrations/hitobito/connections/{connection_id}/ignored/reset` | integrations.manage, participants.manage |
| `GET /api/integrations/hitobito/connections/{connection_id}/options` | integrations.manage, participants.manage |
| `GET /api/integrations/hitobito/connections/{connection_id}/people` | integrations.manage, participants.manage |
| `POST /api/integrations/hitobito/connections/{connection_id}/people/{link_id}/relink` | integrations.manage, participants.manage · je nach Fall: access.manage |
| `POST /api/integrations/hitobito/connections/{connection_id}/people/{link_id}/unlink` | integrations.manage, participants.manage |
| `PUT /api/integrations/hitobito/connections/{connection_id}/person-fields` | integrations.manage, participants.manage |
| `PUT /api/integrations/hitobito/connections/{connection_id}/roles-to-function` | integrations.manage, participants.manage · je nach Fall: reading_circles.manage |
| `GET /api/integrations/hitobito/instances` | integrations.manage, participants.manage |
| `POST /api/integrations/hitobito/options` | integrations.manage, participants.manage |
| `POST /api/integrations/hitobito/people/{participant_id}/unlink` | integrations.manage, participants.manage |
| `POST /api/integrations/hitobito/preview` | integrations.manage, participants.manage |
| `POST /api/integrations/openholidays/connections` | integrations.manage |
| `PATCH /api/integrations/openholidays/connections/{connection_id}` | integrations.manage |
| `GET /api/integrations/openholidays/options` | integrations.manage oder settings.manage |
| `POST /api/integrations/openholidays/preview` | integrations.manage |
| `GET /api/integrations/providers` | integrations.manage |
| `PATCH /api/integrations/sources/{source_id}` | integrations.manage |
| `GET /api/legal-notices` | settings.manage |
| `POST /api/legal-notices/subprocessors/ack` | settings.manage |
| `DELETE /api/list-assignments/{assignment_id}` | meetings.edit |
| `PATCH /api/list-assignments/{assignment_id}` | meetings.edit |
| `GET /api/list-circle-bindings` | meetings.edit |
| `GET /api/list-entries` | meetings.edit |
| `DELETE /api/list-entries/{list_entry_id}` | meetings.edit |
| `PATCH /api/list-entries/{list_entry_id}` | meetings.edit |
| `POST /api/list-import-batches/{batch_id}/undo` | meetings.edit · je nach Fall: reading_circles.manage |
| `GET /api/list-import-batches/{batch_id}/undo-preview` | meetings.edit |
| `GET /api/lists` | meetings.edit |
| `POST /api/lists` | meetings.edit |
| `POST /api/lists/from-file` | meetings.edit · je nach Fall: participants.manage |
| `POST /api/lists/from-file/errors` | meetings.edit |
| `POST /api/lists/from-file/preview` | meetings.edit |
| `DELETE /api/lists/{list_definition_id}` | meetings.edit |
| `PATCH /api/lists/{list_definition_id}` | meetings.edit |
| `PUT /api/lists/{list_definition_id}/classification` | meetings.edit |
| `POST /api/lists/{list_definition_id}/columns` | meetings.edit |
| `PUT /api/lists/{list_definition_id}/columns/order` | meetings.edit |
| `DELETE /api/lists/{list_definition_id}/columns/{column_id}` | meetings.edit |
| `PATCH /api/lists/{list_definition_id}/columns/{column_id}` | meetings.edit |
| `POST /api/lists/{list_definition_id}/columns/{column_id}/convert/preview` | meetings.edit |
| `GET /api/lists/{list_definition_id}/columns/{column_id}/usages` | meetings.edit |
| `GET /api/lists/{list_definition_id}/entries` | meetings.edit |
| `POST /api/lists/{list_definition_id}/entries` | meetings.edit |
| `POST /api/lists/{list_definition_id}/import` | meetings.edit · je nach Fall: participants.manage, reading_circles.manage |
| `GET /api/lists/{list_definition_id}/import-batches` | meetings.edit |
| `GET /api/lists/{list_definition_id}/import-format` | meetings.edit |
| `GET /api/lists/{list_definition_id}/import-template` | meetings.edit |
| `POST /api/lists/{list_definition_id}/import/errors` | meetings.edit |
| `POST /api/lists/{list_definition_id}/import/preview` | meetings.edit |
| `GET /api/lists/{list_definition_id}/source-files` | meetings.read |
| `POST /api/lists/{list_id}/assignments/history` | meetings.edit |
| `GET /api/lists/{list_id}/entries/{entry_id}/assignments` | meetings.edit |
| `POST /api/lists/{list_id}/entries/{entry_id}/succession` | meetings.edit |
| `GET /api/media-settings` | settings.manage |
| `PATCH /api/media-settings` | settings.manage |
| `GET /api/member-imports` | participants.manage |
| `POST /api/member-imports` | participants.manage |
| `POST /api/member-imports/preview` | participants.manage |
| `POST /api/member-imports/{batch_id}/undo` | participants.manage |
| `GET /api/member-imports/{batch_id}/undo-preview` | participants.manage |
| `GET /api/my/events` | eigene Einladungen (nur Termine mit eigener Zeile, nur Eckdaten, 1.16) |
| `POST /api/my/events/{event_id}/rsvp` | eigene Rückmeldung: nur die eigene Zeile, nur eingeladen, nur bis Beginn (1.16) |
| `GET /api/nonprofit` | settings.manage |
| `DELETE /api/nonprofit/application` | settings.manage |
| `POST /api/nonprofit/application` | settings.manage |
| `POST /api/nonprofit/confirmation` | settings.manage |
| `DELETE /api/nonprofit/draft` | settings.manage |
| `PUT /api/nonprofit/draft` | settings.manage |
| `GET /api/organization-details` | settings.manage |
| `PUT /api/organization-details` | settings.manage |
| `GET /api/package-requests` | settings.manage |
| `POST /api/package-requests` | settings.manage · Feature assistant |
| `POST /api/package-requests/{request_id}/withdraw` | settings.manage |
| `DELETE /api/participants` | participants.manage · je nach Fall: access.manage |
| `GET /api/participants` | participants.read |
| `POST /api/participants` | participants.manage |
| `POST /api/participants/assignment-visibility` | meetings.edit oder submissions.manage · je nach Fall: meetings.edit, submissions.manage |
| `POST /api/participants/bulk-invite` | access.manage, participants.manage |
| `POST /api/participants/bulk-roles` | access.manage, participants.manage |
| `POST /api/participants/export` | participants.export |
| `POST /api/participants/import` | participants.manage |
| `POST /api/participants/import-csv` | participants.manage |
| `POST /api/participants/import/preview` | participants.manage |
| `POST /api/participants/import/preview-update` | participants.manage |
| `POST /api/participants/import/update` | participants.manage |
| `GET /api/participants/invites` | access.manage |
| `GET /api/participants/table` | participants.read |
| `GET /api/participants/table/columns` | participants.read |
| `DELETE /api/participants/{participant_id}` | participants.manage · je nach Fall: access.manage |
| `GET /api/participants/{participant_id}` | participants.read |
| `PATCH /api/participants/{participant_id}` | participants.manage · je nach Fall: access.manage |
| `GET /api/participants/{participant_id}/assignments` | participants.read |
| `GET /api/participants/{participant_id}/contact` | participants.contact_details |
| `PATCH /api/participants/{participant_id}/contact` | participants.contact_details, participants.manage |
| `POST /api/participants/{participant_id}/contact/erase` | participants.contact_details, participants.manage |
| `GET /api/participants/{participant_id}/contact/history` | participants.contact_details, participants.manage |
| `DELETE /api/participants/{participant_id}/email-change` | access.manage, participants.manage |
| `POST /api/participants/{participant_id}/hitobito-email/accept` | access.manage, participants.contacts, participants.manage |
| `POST /api/participants/{participant_id}/hitobito-email/ignore` | access.manage, participants.contacts, participants.manage |
| `DELETE /api/participants/{participant_id}/invite` | access.manage, participants.manage |
| `POST /api/participants/{participant_id}/invite` | access.manage, participants.manage |
| `POST /api/participants/{participant_id}/personal-data` | participants.export |
| `GET /api/participants/{participant_id}/templates` | meetings.read |
| `PUT /api/participants/{participant_id}/templates` | participants.manage |
| `GET /api/partners` | partners.read · Feature business_partners (lesen) |
| `POST /api/partners` | partners.manage · Feature business_partners |
| `DELETE /api/partners/{partner_id}` | partners.manage · Feature business_partners |
| `GET /api/partners/{partner_id}` | partners.read · Feature business_partners (lesen) |
| `PUT /api/partners/{partner_id}` | partners.manage · Feature business_partners |
| `POST /api/partners/{partner_id}/anonymize` | partners.manage · Feature business_partners |
| `POST /api/partners/{partner_id}/archive` | partners.manage · Feature business_partners |
| `POST /api/partners/{partner_id}/personal-data` | participants.export, partners.read · Feature business_partners (lesen) |
| `POST /api/partners/{partner_id}/restore` | partners.manage · Feature business_partners |
| `PUT /api/partners/{partner_id}/roles` | partners.manage · Feature business_partners |
| `GET /api/people-block-options` | meetings.edit |
| `POST /api/photo-places/assign` | photos.manage |
| `GET /api/place-changes` | photos.manage |
| `POST /api/place-changes/{batch_id}/undo` | photos.manage |
| `GET /api/places/search` | files.read oder photos.read |
| `GET /api/places/sources` | files.read oder photos.read |
| `GET /api/privacy-settings` | settings.manage |
| `PATCH /api/privacy-settings` | settings.manage |
| `GET /api/project-types` | projects.read · Feature projects (lesen) |
| `POST /api/project-types` | projects.manage · Feature projects |
| `DELETE /api/project-types/{type_id}` | projects.manage · Feature projects |
| `PUT /api/project-types/{type_id}` | projects.manage · Feature projects |
| `POST /api/project-types/{type_id}/archive` | projects.manage · Feature projects |
| `POST /api/project-types/{type_id}/restore` | projects.manage · Feature projects |
| `GET /api/projects` | projects.read · Feature projects (lesen) |
| `POST /api/projects` | projects.manage · Feature projects |
| `GET /api/projects/adoption-candidates` | finances.read, projects.manage · Feature accounting (lesen), projects |
| `GET /api/projects/item-project` | projects.read · Feature projects (lesen) |
| `DELETE /api/projects/{project_id}` | projects.manage · Feature projects |
| `GET /api/projects/{project_id}` | projects.read · Feature projects (lesen) |
| `PUT /api/projects/{project_id}` | projects.read · Feature projects |
| `POST /api/projects/{project_id}/archive` | projects.manage · Feature projects |
| `GET /api/projects/{project_id}/billing/candidates` | billing.manage · Feature invoicing, project_billing |
| `POST /api/projects/{project_id}/billing/drafts` | billing.manage, partners.read · Feature business_partners, invoicing, project_billing |
| `POST /api/projects/{project_id}/billing/preview` | billing.manage, partners.read · Feature business_partners, invoicing, project_billing |
| `GET /api/projects/{project_id}/billing/summary` | billing.manage oder finances.read · Feature project_billing (lesen) |
| `POST /api/projects/{project_id}/cancel` | projects.read · Feature projects |
| `GET /api/projects/{project_id}/charges` | billing.manage oder finances.read · Feature project_billing (lesen) |
| `POST /api/projects/{project_id}/charges` | billing.manage · Feature invoicing, project_billing |
| `DELETE /api/projects/{project_id}/charges/{charge_id}` | billing.manage · Feature invoicing, project_billing |
| `PUT /api/projects/{project_id}/charges/{charge_id}` | billing.manage · Feature invoicing, project_billing |
| `POST /api/projects/{project_id}/close` | projects.read · Feature projects |
| `GET /api/projects/{project_id}/close-check` | projects.read · Feature projects |
| `GET /api/projects/{project_id}/history` | projects.read · Feature projects (lesen) |
| `GET /api/projects/{project_id}/link-candidates` | projects.read · Feature projects |
| `GET /api/projects/{project_id}/links` | projects.read · Feature projects (lesen) |
| `POST /api/projects/{project_id}/links` | projects.read · Feature projects |
| `DELETE /api/projects/{project_id}/links/{kind}/{item_id}` | projects.read · Feature projects |
| `GET /api/projects/{project_id}/overview` | projects.read · Feature projects (lesen) |
| `POST /api/projects/{project_id}/reopen` | projects.read · Feature projects |
| `POST /api/projects/{project_id}/restore` | projects.manage · Feature projects |
| `PUT /api/projects/{project_id}/status` | projects.read · Feature projects |
| `DELETE /api/protocol-element-blocks/{protocol_element_block_id}` | meetings.edit |
| `PATCH /api/protocol-element-blocks/{protocol_element_block_id}` | meetings.edit |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/attendance/{participant_id}` | meetings.edit |
| `GET /api/protocol-element-blocks/{protocol_element_block_id}/images` | meetings.read |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/images` | meetings.edit |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/list-snapshot/entries/{entry_id}/accept-tracked-change` | meetings.edit |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/list-snapshot/refresh` | meetings.edit |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/list-snapshot/sync` | meetings.edit |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/list-snapshot/undo` | meetings.edit |
| `PATCH /api/protocol-element-blocks/{protocol_element_block_id}/matrix-cells` | meetings.edit |
| `GET /api/protocol-element-blocks/{protocol_element_block_id}/people-readers` | meetings.edit |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/reset-to-template` | meetings.edit |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/rows/{row_id}/accept-tracked-change` | meetings.edit |
| `PATCH /api/protocol-element-blocks/{protocol_element_block_id}/settings` | meetings.edit |
| `PUT /api/protocol-element-blocks/{protocol_element_block_id}/text` | meetings.edit |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/text/accept-tracked-changes` | meetings.edit |
| `GET /api/protocol-element-blocks/{protocol_element_block_id}/todos` | meetings.read |
| `POST /api/protocol-element-blocks/{protocol_element_block_id}/todos` | meetings.edit |
| `PATCH /api/protocol-elements/{protocol_element_id}` | meetings.edit |
| `PUT /api/protocol-elements/{protocol_element_id}/block-order` | meetings.edit |
| `POST /api/protocol-elements/{protocol_element_id}/blocks` | meetings.edit |
| `POST /api/protocol-elements/{protocol_element_id}/blocks/from-event` | meetings.edit |
| `GET /api/protocol-elements/{protocol_element_id}/linkable-events` | meetings.edit |
| `GET /api/protocol-elements/{protocol_element_id}/new-event-defaults` | meetings.edit |
| `DELETE /api/protocol-images/{image_id}` | meetings.edit |
| `PATCH /api/protocol-images/{image_id}` | meetings.edit |
| `DELETE /api/protocol-todos/{todo_id}` | meetings.edit |
| `PATCH /api/protocol-todos/{todo_id}` | meetings.edit oder todos.complete_own |
| `POST /api/protocol-todos/{todo_id}/accept-tracked-change` | meetings.edit |
| `POST /api/protocol-todos/{todo_id}/collective` | meetings.edit |
| `POST /api/protocol-todos/{todo_id}/collective/close` | meetings.edit |
| `POST /api/protocol-todos/{todo_id}/collective/members` | meetings.edit · je nach Fall: submissions.manage |
| `POST /api/protocol-todos/{todo_id}/create-submission` | meetings.edit, submissions.manage |
| `GET /api/protocol-todos/{todo_id}/details` | meetings.read |
| `PUT /api/protocol-todos/{todo_id}/details` | meetings.edit oder meetings.read + meetings.edit oder todos.complete_own |
| `GET /api/protocol-todos/{todo_id}/due-events` | meetings.read |
| `GET /api/protocol-todos/{todo_id}/fine` | meetings.read · Feature todo_fines (lesen) |
| `PUT /api/protocol-todos/{todo_id}/fine` | fines.manage · Feature todo_fines |
| `POST /api/protocol-todos/{todo_id}/fine/preview` | fines.manage · Feature todo_fines |
| `PUT /api/protocol-todos/{todo_id}/own-due` | meetings.edit |
| `POST /api/protocol-todos/{todo_id}/remind` | meetings.edit |
| `GET /api/protocol-todos/{todo_id}/reminder` | meetings.edit |
| `POST /api/protocol-todos/{todo_id}/stop-submission` | meetings.edit, submissions.manage |
| `GET /api/protocol-todos/{todo_id}/submission` | submissions.read oder todos.complete_own · je nach Fall: meetings.read, submissions.read · Feature abgabebox (lesen) |
| `POST /api/protocol-todos/{todo_id}/submission-upload` | je nach Fall: submissions.manage, todos.complete_own · Feature abgabebox |
| `GET /api/protocols` | meetings.read |
| `GET /api/protocols/create-suggestion` | meetings.edit |
| `POST /api/protocols/from-template` | meetings.edit |
| `GET /api/protocols/next-session` | meetings.read |
| `GET /api/protocols/preview` | meetings.edit |
| `GET /api/protocols/template-preference` | meetings.edit |
| `PUT /api/protocols/template-preference` | meetings.edit |
| `GET /api/protocols/upcoming-sessions` | meetings.read |
| `DELETE /api/protocols/{protocol_id}` | meetings.edit |
| `GET /api/protocols/{protocol_id}` | meetings.read |
| `PATCH /api/protocols/{protocol_id}` | meetings.edit · je nach Fall: history.edit, meetings.approve |
| `GET /api/protocols/{protocol_id}/agenda-items` | meetings.read |
| `POST /api/protocols/{protocol_id}/agenda-items` | meetings.edit |
| `GET /api/protocols/{protocol_id}/attendance-roster` | meetings.read |
| `POST /api/protocols/{protocol_id}/attendance/{participant_id}/excuse` | meetings.edit |
| `GET /api/protocols/{protocol_id}/block-changes` | meetings.read |
| `GET /api/protocols/{protocol_id}/block-images` | meetings.read |
| `GET /api/protocols/{protocol_id}/block-todos` | meetings.read |
| `GET /api/protocols/{protocol_id}/classification` | meetings.read |
| `PUT /api/protocols/{protocol_id}/classification` | meetings.edit |
| `POST /api/protocols/{protocol_id}/close-check` | meetings.edit |
| `POST /api/protocols/{protocol_id}/close-check/decisions` | meetings.edit |
| `DELETE /api/protocols/{protocol_id}/close-check/decisions/{key}` | meetings.edit |
| `GET /api/protocols/{protocol_id}/cycle-events` | meetings.read |
| `POST /api/protocols/{protocol_id}/delete` | meetings.edit |
| `GET /api/protocols/{protocol_id}/deletion-preview` | meetings.edit |
| `GET /api/protocols/{protocol_id}/dispatch/preview` | meetings.edit |
| `POST /api/protocols/{protocol_id}/dispatch/send` | meetings.edit |
| `PUT /api/protocols/{protocol_id}/element-order` | meetings.edit |
| `GET /api/protocols/{protocol_id}/elements` | meetings.read |
| `POST /api/protocols/{protocol_id}/elements` | meetings.edit |
| `GET /api/protocols/{protocol_id}/finance-view` | meetings.read · Feature finance (lesen) |
| `GET /api/protocols/{protocol_id}/fines` | meetings.read · je nach Fall: reports.personal · Feature finance (lesen), fines (lesen) |
| `GET /api/protocols/{protocol_id}/matrix-circle-bindings` | meetings.edit |
| `GET /api/protocols/{protocol_id}/pdf-coverage` | meetings.read |
| `GET /api/protocols/{protocol_id}/pending-fines` | meetings.read · je nach Fall: reports.personal · Feature finance (lesen), fines (lesen) |
| `GET /api/protocols/{protocol_id}/pending-todos` | meetings.read |
| `GET /api/protocols/{protocol_id}/period` | meetings.read |
| `DELETE /api/protocols/{protocol_id}/publication` | meetings.edit |
| `POST /api/protocols/{protocol_id}/publication` | meetings.edit, sharing.public |
| `POST /api/protocols/{protocol_id}/quick-todos` | meetings.edit |
| `GET /api/protocols/{protocol_id}/reading-circle` | meetings.edit oder reading_circles.manage oder templates.manage |
| `PUT /api/protocols/{protocol_id}/reading-circle` | meetings.edit · je nach Fall: reading_circles.manage |
| `POST /api/protocols/{protocol_id}/revert-status` | meetings.edit · je nach Fall: history.edit, meetings.approve |
| `GET /api/protocols/{protocol_id}/scroll-position` | meetings.read |
| `PUT /api/protocols/{protocol_id}/scroll-position` | meetings.read |
| `POST /api/protocols/{protocol_id}/sync-template` | meetings.edit |
| `GET /api/protocols/{protocol_id}/template-changes` | meetings.read |
| `POST /api/protocols/{protocol_id}/template-changes/apply` | meetings.edit, templates.edit |
| `GET /api/public-links` | settings.manage |
| `GET /api/public-links/partner-history` | settings.manage |
| `GET /api/public/caldav-profile` | nur 303 auf die öffentliche Seite /connections/apple-profile, liefert keine Daten |
| `POST /api/public/caldav-profile` | Apple-Profil: Einmal-Ticket im POST-Body (10 min, einmalig) + Rate-Limit; Person frisch aufgelöst (meetings.read in caldav.connections._resolve_user) |
| `GET /api/public/caldav-profile/d/{download_id}/hocx-pendenzen.mobileconfig` | Apple-Profil-Download nach dem POST: zufälliges Einmal-Handle (TTL 120 s, max. 3 Abrufe, Redis verschlüsselt) aus eingelöstem Ticket + Rate-Limit |
| `GET /api/public/calendar/{token}.ics` | öffentlicher .ics-Abruf: Token + can_subscribe in calendar_feed_service.resolve |
| `GET /api/public/customers` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/public/customers/count` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/public/customers/logos/{key}.png` | Logo eines auf der Website gelisteten Mandanten: nicht erratbare Kennung, IP-Rate-Limit, sonst 404 |
| `POST /api/public/event-rsvp/answer` | persönlicher Termin-Link (An-/Abmelden, 1.19 D1): Token im Body + Rate-Limit (event_rsvp_link_service) |
| `POST /api/public/event-rsvp/view` | persönlicher Termin-Link (An-/Abmelden, 1.19 D1): Token im Body + Rate-Limit (event_rsvp_link_service) |
| `POST /api/public/expense-link/submit` | persönlicher Auslagen-Link (1.20 K13): Token im Body + Rate-Limit, reicht nur als die Person des Links ein (expense_link_service) |
| `POST /api/public/expense-link/view` | persönlicher Auslagen-Link (1.20 K13): Token im Body + Rate-Limit, reicht nur als die Person des Links ein (expense_link_service) |
| `GET /api/public/mail-logo/{key}.png` | Logo einer Organisation im Mailkopf (1.15): nicht erratbare, für alle Empfänger gleiche Kennung, IP-Rate-Limit, sonst 404 |
| `GET /api/public/maintenance-status` | öffentlicher Wartungsstatus |
| `GET /api/public/plan-comparison` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/public/plans` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/public/share/{token}` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/download` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/download` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/poster` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/thumbnail` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `GET /api/public/share/{token}/files/{file_id}/view` | öffentliche Freigabelinks: Token + Rate-Limit (share_link_service) |
| `POST /api/public/submission-access/download` | persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service) |
| `POST /api/public/submission-access/upload` | persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service) |
| `POST /api/public/submission-access/view` | persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service) |
| `POST /api/public/submission-access/withdraw` | persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service) |
| `GET /api/public/subprocessors` | öffentlicher Preis-/Kundenkatalog der Website |
| `GET /api/reading-circle-sources` | reading_circles.manage |
| `POST /api/reading-circle-sources` | reading_circles.manage |
| `POST /api/reading-circle-sources/matrix` | reading_circles.manage |
| `GET /api/reading-circle-sources/matrix-options` | reading_circles.manage |
| `POST /api/reading-circle-sources/matrix-preview` | reading_circles.manage |
| `POST /api/reading-circle-sources/preview` | reading_circles.manage |
| `DELETE /api/reading-circle-sources/{source_id}` | reading_circles.manage |
| `POST /api/reading-circle-sources/{source_id}/apply-pending` | reading_circles.manage |
| `POST /api/reading-circle-sources/{source_id}/sync` | reading_circles.manage |
| `GET /api/reading-circles` | meetings.edit oder reading_circles.manage oder templates.manage |
| `POST /api/reading-circles` | reading_circles.manage |
| `GET /api/reading-circles/member-options` | reading_circles.manage |
| `DELETE /api/reading-circles/{circle_id}` | reading_circles.manage |
| `PATCH /api/reading-circles/{circle_id}` | reading_circles.manage |
| `POST /api/reading-circles/{circle_id}/frozen-members` | reading_circles.manage |
| `DELETE /api/reading-circles/{circle_id}/frozen-members/{person_id}` | reading_circles.manage |
| `GET /api/reading-circles/{circle_id}/frozen-states` | reading_circles.manage |
| `GET /api/reading-circles/{circle_id}/history` | reading_circles.manage |
| `PUT /api/reading-circles/{circle_id}/matrix-source` | reading_circles.manage |
| `PUT /api/reading-circles/{circle_id}/members` | reading_circles.manage |
| `DELETE /api/reading-circles/{circle_id}/source` | reading_circles.manage |
| `PUT /api/reading-circles/{circle_id}/source` | reading_circles.manage |
| `GET /api/retention/policy` | settings.manage |
| `PUT /api/retention/policy` | settings.manage |
| `GET /api/retention/proposals` | settings.manage |
| `POST /api/retention/proposals/decide` | settings.manage · je nach Fall: finances.manage |
| `POST /api/retention/proposals/refresh` | settings.manage |
| `GET /api/roles` | access.manage |
| `POST /api/roles` | access.manage · Feature custom_roles |
| `GET /api/roles/catalog` | access.manage |
| `DELETE /api/roles/{role_id}` | access.manage |
| `PATCH /api/roles/{role_id}` | access.manage · Feature custom_roles |
| `POST /api/search` | files.read oder meetings.edit oder participants.read oder photos.read oder templates.edit |
| `GET /api/search-synonyms` | settings.manage |
| `PUT /api/search-synonyms` | settings.manage |
| `GET /api/settings/function-list` | meetings.edit, settings.manage |
| `PUT /api/settings/function-list` | meetings.edit, settings.manage |
| `GET /api/settings/function-list/preview` | meetings.edit, settings.manage |
| `GET /api/setup` | Einrichtung: Vereinsschritte nur mit settings.manage (Service), sonst nur eigene persönliche Schritte |
| `POST /api/setup/card` | eigene Einrichtungskarte ein-/ausblenden |
| `POST /api/setup/desktop-link` | Link an die eigene Login-Adresse (ohne Token, 3 pro Stunde) |
| `POST /api/setup/finish` | eigene Einrichtung (Assistent beendet) |
| `PUT /api/setup/mode` | settings.manage |
| `PUT /api/setup/steps/{key}` | Einrichtung: Vereinsschritt settings.manage + Rechte/Feature des Schritts im Service, persönlicher Schritt nur eigenes Konto |
| `GET /api/setup/summary` | Einrichtung: wie get_setup, nur Zahlen und nächste Schritte |
| `GET /api/setup/team` | access.manage, settings.manage |
| `POST /api/setup/team/remind` | access.manage, settings.manage |
| `POST /api/setup/welcome-seen` | eigene Einrichtung (Willkommen gesehen) |
| `GET /api/share-links` | sharing.public |
| `POST /api/share-links` | sharing.public + files.read oder photos.read · je nach Fall: files.read, photos.read · Feature photo_sharing |
| `DELETE /api/share-links/{share_link_id}` | sharing.public |
| `PATCH /api/share-links/{share_link_id}/expiry` | sharing.public + files.read oder photos.read · je nach Fall: photos.read · Feature photo_sharing |
| `GET /api/statistics/finance-charts` | finances.read · Feature finance (lesen) |
| `GET /api/statistics/finance-years` | finances.read · Feature finance (lesen) |
| `GET /api/statistics/overview` | meetings.read |
| `GET /api/storage/history` | settings.manage |
| `GET /api/storage/usage` | settings.manage |
| `GET /api/stored-files/{file_id}/time-markers` | photos.read |
| `PATCH /api/stored-files/{stored_file_id}/capture-correction` | photos.manage |
| `PATCH /api/stored-files/{stored_file_id}/capture-date` | photos.manage |
| `PUT /api/stored-files/{stored_file_id}/classification` | files.manage oder photos.manage |
| `GET /api/stored-files/{stored_file_id}/content` | meetings.read |
| `GET /api/stored-files/{stored_file_id}/display` | meetings.read |
| `GET /api/stored-files/{stored_file_id}/download` | meetings.read |
| `GET /api/stored-files/{stored_file_id}/keywords` | files.read oder photos.read · je nach Fall: files.read, photos.read |
| `PATCH /api/stored-files/{stored_file_id}/keywords` | files.manage oder photos.manage · je nach Fall: files.manage, photos.manage |
| `GET /api/stored-files/{stored_file_id}/metadata` | meetings.read |
| `PATCH /api/stored-files/{stored_file_id}/name` | <P.PHOTOS_MANAGE if is_gallery_media_mime(stored_file.mime_type) else P.FILES_MANAGE> + files.manage oder photos.manage |
| `GET /api/stored-files/{stored_file_id}/playback` | meetings.read |
| `GET /api/stored-files/{stored_file_id}/poster` | meetings.read |
| `GET /api/stored-files/{stored_file_id}/preview` | meetings.read |
| `POST /api/stored-files/{stored_file_id}/protected-download` | meetings.read |
| `DELETE /api/stored-files/{stored_file_id}/publication` | files.manage oder photos.manage |
| `POST /api/stored-files/{stored_file_id}/publication` | sharing.public + files.manage oder photos.manage |
| `PATCH /api/stored-files/{stored_file_id}/tags` | <P.PHOTOS_MANAGE if is_gallery_media_mime(stored_file.mime_type) else P.FILES_MANAGE> + files.manage oder photos.manage |
| `GET /api/stored-files/{stored_file_id}/thumbnail` | meetings.read |
| `POST /api/stored-files/{stored_file_id}/video/prepare` | meetings.read |
| `GET /api/submission-assignments` | submissions.read |
| `POST /api/submission-assignments` | submissions.manage |
| `POST /api/submission-assignments/preview` | submissions.manage |
| `GET /api/submission-assignments/reviewer-candidates` | submissions.manage |
| `GET /api/submission-assignments/summaries` | submissions.read |
| `DELETE /api/submission-assignments/{assignment_id}` | submissions.manage |
| `PATCH /api/submission-assignments/{assignment_id}` | submissions.manage |
| `PUT /api/submission-assignments/{assignment_id}/classification` | submissions.manage |
| `POST /api/submission-assignments/{assignment_id}/delete` | submissions.manage |
| `GET /api/submission-assignments/{assignment_id}/deletion-preview` | submissions.manage |
| `GET /api/submission-assignments/{assignment_id}/display-date-notices` | submissions.read |
| `POST /api/submission-assignments/{assignment_id}/display-date-notices/confirm` | submissions.manage |
| `POST /api/submission-assignments/{assignment_id}/display-date-notices/undo` | submissions.manage |
| `POST /api/submission-assignments/{assignment_id}/display-date-notices/write-capture` | photos.manage, submissions.manage |
| `GET /api/submission-assignments/{assignment_id}/download-zip` | submissions.read |
| `GET /api/submission-assignments/{assignment_id}/elements` | submissions.read |
| `POST /api/submission-assignments/{assignment_id}/elements/{element_ref}/close` | submissions.review |
| `POST /api/submission-assignments/{assignment_id}/elements/{element_ref}/reopen` | submissions.review |
| `POST /api/submission-assignments/{assignment_id}/elements/{element_ref}/restore-withdrawn` | submissions.manage |
| `POST /api/submission-assignments/{assignment_id}/protected-download` | submissions.read |
| `DELETE /api/submission-assignments/{assignment_id}/publication` | submissions.manage |
| `POST /api/submission-assignments/{assignment_id}/publication` | sharing.public, submissions.manage |
| `POST /api/submission-assignments/{assignment_id}/rescan-pending` | submissions.manage |
| `GET /api/submission-assignments/{assignment_id}/summary` | submissions.read |
| `GET /api/submission-assignments/{assignment_id}/upload-log` | submissions.read |
| `GET /api/submission-links` | submissions.manage |
| `POST /api/submission-links` | sharing.public, submissions.manage |
| `DELETE /api/submission-links/{link_id}` | sharing.public, submissions.manage |
| `PATCH /api/submission-links/{link_id}` | submissions.manage · je nach Fall: sharing.public |
| `POST /api/submission-links/{link_id}/regenerate` | sharing.public, submissions.manage |
| `DELETE /api/submission-uploads/{upload_id}` | submissions.manage |
| `DELETE /api/submission-uploads/{upload_id}/files/{file_id}` | submissions.manage |
| `GET /api/submission-uploads/{upload_id}/files/{file_id}/content` | submissions.read |
| `GET /api/submission-uploads/{upload_id}/files/{file_id}/metadata` | submissions.read |
| `POST /api/submission-uploads/{upload_id}/files/{file_id}/protected-download` | submissions.read |
| `PATCH /api/submission-uploads/{upload_id}/files/{file_id}/tags` | submissions.manage |
| `GET /api/submission-uploads/{upload_id}/files/{file_id}/thumbnail` | submissions.read |
| `GET /api/system-status/summary` | Status-Token (kein Benutzer) |
| `GET /api/table-snapshots/cycles` | meetings.edit |
| `POST /api/table-snapshots/{cycle_config_id}/{cycle_year}/lists/{list_public_id}/reconstruct` | meetings.edit |
| `GET /api/table-snapshots/{cycle_config_id}/{cycle_year}/lists/{list_public_id}/reconstruct-draft` | meetings.edit |
| `GET /api/table-snapshots/{cycle_config_id}/{cycle_year}/{table_name}` | meetings.edit |
| `DELETE /api/table-snapshots/{cycle_config_id}/{cycle_year}/{table_name}/rows/{row_public_id}` | history.edit, templates.manage |
| `PUT /api/table-snapshots/{cycle_config_id}/{cycle_year}/{table_name}/rows/{row_public_id}` | history.edit, templates.manage |
| `GET /api/tag-config` | meetings.read |
| `PATCH /api/tag-config` | templates.manage |
| `GET /api/task-packages` | templates.manage · Feature task_packages (lesen) |
| `POST /api/task-packages` | templates.manage · Feature task_packages |
| `GET /api/task-packages/event-tags` | templates.manage · Feature task_packages (lesen) |
| `DELETE /api/task-packages/{package_id}` | templates.manage · Feature task_packages |
| `GET /api/task-packages/{package_id}` | templates.manage · Feature task_packages (lesen) |
| `PUT /api/task-packages/{package_id}` | templates.manage · Feature task_packages |
| `POST /api/task-packages/{package_id}/cycles` | templates.manage · Feature task_packages |
| `DELETE /api/task-packages/{package_id}/cycles/{package_cycle_id}` | templates.manage · Feature task_packages |
| `PATCH /api/task-packages/{package_id}/cycles/{package_cycle_id}` | templates.manage · Feature task_packages |
| `POST /api/task-packages/{package_id}/duplicate` | templates.manage · Feature task_packages |
| `POST /api/task-packages/{package_id}/items` | templates.manage · Feature task_packages |
| `POST /api/task-packages/{package_id}/items/reorder` | templates.manage · Feature task_packages |
| `DELETE /api/task-packages/{package_id}/items/{item_id}` | templates.manage · Feature task_packages |
| `PUT /api/task-packages/{package_id}/items/{item_id}` | templates.manage · Feature task_packages |
| `GET /api/task-packages/{package_id}/preview` | templates.manage · Feature task_packages (lesen) |
| `GET /api/task-packages/{package_id}/removal-impact` | templates.manage · Feature task_packages (lesen) |
| `POST /api/task-packages/{package_id}/sync` | templates.manage · Feature task_packages |
| `DELETE /api/template-elements/{template_element_id}` | templates.edit |
| `PATCH /api/template-elements/{template_element_id}` | templates.edit |
| `PATCH /api/template-elements/{template_element_id}/behavior` | templates.edit |
| `POST /api/template-elements/{template_element_id}/detach` | templates.edit |
| `GET /api/templates` | meetings.read |
| `POST /api/templates` | templates.manage |
| `GET /api/templates/pattern-preview` | templates.manage |
| `POST /api/templates/presets/{preset}` | templates.edit, templates.manage |
| `DELETE /api/templates/{template_id}` | templates.manage |
| `GET /api/templates/{template_id}` | meetings.read |
| `PATCH /api/templates/{template_id}` | templates.manage |
| `GET /api/templates/{template_id}/attendance-defaults` | attendance.manage oder templates.edit |
| `PUT /api/templates/{template_id}/attendance-defaults` | templates.edit |
| `POST /api/templates/{template_id}/duplicate` | templates.manage |
| `GET /api/templates/{template_id}/elements` | meetings.read |
| `POST /api/templates/{template_id}/elements` | templates.edit |
| `GET /api/templates/{template_id}/fine-tariff` | templates.manage · Feature finance, fines (lesen) |
| `PUT /api/templates/{template_id}/fine-tariff` | templates.manage · Feature finance, fines |
| `GET /api/templates/{template_id}/matrix-circle-bindings` | reading_circles.manage oder templates.edit oder templates.manage |
| `GET /api/templates/{template_id}/participants` | participants.manage |
| `PUT /api/templates/{template_id}/participants` | participants.manage |
| `PUT /api/templates/{template_id}/reading-circle` | templates.manage |
| `GET /api/tenant-data-exports` | data.export |
| `POST /api/tenant-data-exports` | data.export |
| `GET /api/tenant-data-exports/{export_id}/download` | data.export |
| `GET /api/tenants` | TenantService._manageable_tenant_ids (settings.manage) |
| `GET /api/tenants/lookup` | photos.manage |
| `GET /api/tenants/trusted` | photos.manage |
| `PATCH /api/tenants/{tenant_id}` | TenantService (settings.manage) |
| `GET /api/tenants/{tenant_id}/charges` | TenantService (settings.manage) |
| `GET /api/tenants/{tenant_id}/domains` | TenantService (settings.manage) |
| `POST /api/tenants/{tenant_id}/domains` | TenantService.require_manageable (settings.manage) |
| `DELETE /api/tenants/{tenant_id}/domains/{domain_id}` | TenantService.require_manageable (settings.manage) |
| `POST /api/tenants/{tenant_id}/domains/{domain_id}/verify` | TenantService.require_manageable (settings.manage) |
| `DELETE /api/tenants/{tenant_id}/profile-image` | settings.manage |
| `GET /api/tenants/{tenant_id}/profile-image` | Vereinslogo: angemeldet eigener Mandant/vertraute Partner, ohne Anmeldung nur Login-Branding der App-Domain bzw. Prüfseite (tenant_logo_is_public), IP-Rate-Limit, sonst 404 |
| `GET /api/tenants/{tenant_id}/subscription` | TenantService (settings.manage) |
| `GET /api/time-markers` | photos.read |
| `POST /api/time-markers` | time_markers.manage |
| `POST /api/time-markers/import-csv` | time_markers.manage |
| `POST /api/time-markers/import-csv/preview` | time_markers.manage |
| `GET /api/time-markers/sources` | photos.read |
| `DELETE /api/time-markers/{marker_id}` | time_markers.manage |
| `GET /api/time-markers/{marker_id}` | photos.read |
| `PATCH /api/time-markers/{marker_id}` | time_markers.manage |
| `GET /api/time/activities` | time.approve oder time.manage oder time.read_all oder time.track · Feature time_tracking (lesen) |
| `POST /api/time/activities` | time.manage · Feature time_tracking |
| `DELETE /api/time/activities/{activity_id}` | time.manage · Feature time_tracking |
| `PUT /api/time/activities/{activity_id}` | time.manage · Feature time_tracking |
| `POST /api/time/activities/{activity_id}/archive` | time.manage · Feature time_tracking |
| `GET /api/time/activities/{activity_id}/rates` | time.manage · Feature time_tracking |
| `POST /api/time/activities/{activity_id}/rates` | time.manage · Feature time_tracking |
| `DELETE /api/time/activities/{activity_id}/rates/{rate_id}` | time.manage · Feature time_tracking |
| `POST /api/time/activities/{activity_id}/restore` | time.manage · Feature time_tracking |
| `GET /api/time/entries` | time.approve oder time.manage oder time.read_all oder time.track · Feature time_tracking (lesen) |
| `POST /api/time/entries` | time.approve oder time.track · Feature time_tracking |
| `POST /api/time/entries/approve` | time.approve · Feature time_tracking |
| `POST /api/time/entries/reject` | time.approve · Feature time_tracking |
| `POST /api/time/entries/submit` | time.approve oder time.track · Feature time_tracking |
| `POST /api/time/entries/withdraw` | time.approve oder time.track · Feature time_tracking |
| `DELETE /api/time/entries/{entry_id}` | time.approve oder time.track · Feature time_tracking |
| `GET /api/time/entries/{entry_id}` | time.approve oder time.manage oder time.read_all oder time.track · Feature time_tracking (lesen) |
| `PUT /api/time/entries/{entry_id}` | time.approve oder time.track · Feature time_tracking |
| `POST /api/time/entries/{entry_id}/correct` | time.approve · Feature time_tracking |
| `POST /api/time/export` | time.approve oder time.read_all · Feature time_tracking (lesen) |
| `GET /api/time/locks` | time.approve oder time.manage oder time.read_all oder time.track · Feature time_tracking (lesen) |
| `POST /api/time/locks` | time.manage · Feature time_tracking |
| `DELETE /api/time/locks/{month}` | time.manage · Feature time_tracking |
| `GET /api/time/report` | time.approve oder time.manage oder time.read_all oder time.track · Feature time_tracking (lesen) |
| `GET /api/time/settings` | time.approve oder time.manage oder time.read_all oder time.track · Feature time_tracking (lesen) |
| `PUT /api/time/settings` | time.manage · Feature time_tracking |
| `GET /api/time/suggestions` | time.approve oder time.track · Feature time_tracking |
| `POST /api/time/timesheet.pdf` | time.approve oder time.manage oder time.read_all oder time.track · Feature time_tracking (lesen) |
| `GET /api/todo-assign-groups` | meetings.edit, participants.read |
| `GET /api/todo-fines` | eigene Pendenzen-Bussen; alle nur mit reports.personal (im Rumpf) · Feature todo_fines (lesen) |
| `GET /api/todo-fines/filter-options` | fines.manage · Feature todo_fines |
| `GET /api/todo-fines/rules` | finances.read · Feature todo_fines (lesen) |
| `POST /api/todo-fines/rules` | fines.manage · Feature todo_fines |
| `PUT /api/todo-fines/rules/order` | fines.manage · Feature todo_fines |
| `DELETE /api/todo-fines/rules/{rule_id}` | fines.manage · Feature todo_fines |
| `PUT /api/todo-fines/rules/{rule_id}` | fines.manage · Feature todo_fines |
| `GET /api/todo-fines/tariff-members` | finances.read · Feature finance (lesen), fines (lesen) |
| `PUT /api/todo-fines/tariff-members` | fines.manage · Feature finance |
| `PUT /api/todo-fines/tariff-members/{participant_id}` | fines.manage · Feature finance |
| `GET /api/todo-fines/tariffs` | finances.read · Feature finance (lesen), fines (lesen) |
| `POST /api/todo-fines/tariffs` | fines.manage · Feature finance |
| `PUT /api/todo-fines/tariffs/order` | fines.manage · Feature finance |
| `DELETE /api/todo-fines/tariffs/{tariff_id}` | fines.manage · Feature finance |
| `PUT /api/todo-fines/tariffs/{tariff_id}` | fines.manage · Feature finance |
| `POST /api/todo-fines/{fine_id}/collect` | fines.manage · Feature finance, todo_fines |
| `POST /api/todo-fines/{fine_id}/refund` | finances.manage, fines.manage · Feature finance, todo_fines |
| `POST /api/todo-fines/{fine_id}/reopen` | fines.manage · Feature todo_fines |
| `POST /api/todo-fines/{fine_id}/restore` | fines.manage · Feature todo_fines |
| `POST /api/todo-fines/{fine_id}/waive` | fines.manage · Feature todo_fines |
| `GET /api/todos` | meetings.read |
| `POST /api/todos` | meetings.edit |
| `GET /api/todos/blocks` | meetings.read |
| `GET /api/todos/my` | meetings.read oder todos.complete_own |
| `GET /api/todos/tags` | meetings.read |
| `GET /api/upload-jobs` | files.import oder files.manage oder meetings.read oder photos.manage oder settings.manage oder submissions.read |
| `POST /api/upload-jobs` | files.manage oder photos.manage · je nach Fall: files.manage, photos.manage |
| `GET /api/upload-jobs/{job_id}` | files.import oder files.manage oder meetings.read oder photos.manage oder settings.manage oder submissions.read |
| `POST /api/upload-jobs/{job_id}/client-results` | files.manage oder photos.manage |
| `POST /api/upload-jobs/{job_id}/complete` | files.manage oder photos.manage |
| `GET /api/upload-jobs/{job_id}/file-ids` | files.import oder files.manage oder meetings.read oder photos.manage oder settings.manage oder submissions.read |
| `GET /api/upload-jobs/{job_id}/items` | files.import oder files.manage oder meetings.read oder photos.manage oder settings.manage oder submissions.read |
| `GET /api/users` | UserService (access.manage) |
| `POST /api/users` | UserService (access.manage) |
| `GET /api/users/me` | eigenes Konto |
| `PATCH /api/users/me` | eigenes Konto |
| `GET /api/users/me/assignments` | eigene Zuweisungen aus Profil-Listen (1.17, P3): Route ohne Personen-ID, nur das angemeldete Konto |
| `GET /api/users/me/contact` | eigene Kontaktdaten (1.17): Route ohne Personen-ID, nur das angemeldete Konto |
| `PATCH /api/users/me/contact` | eigene Kontaktdaten ändern (1.17, Selbstbearbeitung): nur das angemeldete Konto, Verlauf und Audit |
| `POST /api/users/me/contact/erase` | eigenen Wert samt Verlauf entfernen (1.17, Löschbegehren): nur das angemeldete Konto |
| `GET /api/users/me/contact/history` | eigener Verlauf der Kontaktdaten (1.17): nur das angemeldete Konto |
| `GET /api/users/me/dashboard` | eigenes Layout der Übersicht (nur Widget-IDs, gefiltert nach eigenen Rechten) |
| `PUT /api/users/me/dashboard` | eigenes Layout der Übersicht speichern (nur erlaubte Widgets/Schwerpunkte) |
| `GET /api/users/me/devices` | eigene bekannte Geräte |
| `DELETE /api/users/me/devices/{device_id}` | eigenes bekanntes Gerät vergessen, fremde ergeben 404 |
| `DELETE /api/users/me/email-change` | eigene ausstehende Login-Adresse verwerfen |
| `POST /api/users/me/email-change` | eigene Login-Adresse (Bestätigung per Link an die neue Adresse, Step-up) |
| `POST /api/users/me/hitobito-email/accept` | eigene Login-Adresse aus hitobito übernehmen (Bestätigung per Link, Step-up) |
| `POST /api/users/me/hitobito-email/ignore` | eigenen Login-Adress-Vorschlag aus hitobito verwerfen |
| `GET /api/users/me/mfa` | eigene MFA |
| `DELETE /api/users/me/mfa/factors/{factor_id}` | eigene MFA |
| `POST /api/users/me/mfa/passkeys/complete` | eigene MFA |
| `POST /api/users/me/mfa/passkeys/start` | eigene MFA |
| `PATCH /api/users/me/mfa/preferred-method` | eigene MFA |
| `POST /api/users/me/mfa/support-reset/cancel` | eigene MFA: geplante Rücksetzung durch den hocX-Support abbrechen (schwächt nichts) |
| `POST /api/users/me/mfa/totp/complete` | eigene MFA |
| `POST /api/users/me/mfa/totp/start` | eigene MFA |
| `GET /api/users/me/notification-preferences` | eigene E-Mail-Benachrichtigungen |
| `PUT /api/users/me/notification-preferences` | eigene E-Mail-Benachrichtigungen |
| `POST /api/users/me/password` | eigenes Passwort |
| `POST /api/users/me/personal-data` | eigene Datenauskunft (rate-limitiert) |
| `GET /api/users/me/security-activity` | eigene Sicherheitsaktivität (nur eigenes Konto) |
| `GET /api/users/me/sessions` | eigene Sitzungen (Angemeldete Geräte) |
| `POST /api/users/me/sessions/revoke-others` | eigene übrige Sitzungen beenden |
| `DELETE /api/users/me/sessions/{session_id}` | eigene Sitzung beenden, fremde ergeben 404 |
| `GET /api/users/me/ui-preferences` | eigene UI-Einstellungen (Bedienzustände, nur Allowlist-Schlüssel) |
| `PUT /api/users/me/ui-preferences/{key}` | eigene UI-Einstellung speichern (Allowlist, strenge Wertform, Grössenlimit) |
| `GET /api/users/mfa-policy` | access.manage |
| `PUT /api/users/mfa-policy` | access.manage |
| `PUT /api/users/passkey-policy` | access.manage |
| `GET /api/users/protocol-policy` | settings.manage |
| `PUT /api/users/protocol-policy` | settings.manage |
| `DELETE /api/users/{user_id}` | access.manage |
| `GET /api/users/{user_id}` | access.manage |
| `PATCH /api/users/{user_id}` | access.manage |
| `GET /api/users/{user_id}/access-preview` | access.manage |
| `GET /api/users/{user_id}/mfa` | access.manage |
| `DELETE /api/users/{user_id}/mfa/factors/{factor_id}` | access.manage |
| `POST /api/users/{user_id}/mfa/passkey-reset-link` | access.manage |
| `POST /api/users/{user_id}/mfa/support-reset/cancel` | access.manage |
| `PUT /api/users/{user_id}/roles` | access.manage |
| `WEBSOCKET /api/ws/protocols/{protocol_id}` | WebSocket: can_read_protocol beim Verbinden und alle 30 s, Schreiben nur mit meetings.edit (_can_edit) |
