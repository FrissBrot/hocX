---
rubrik: Wichtig beim Update
---
- **Migration** `0860_finance_ledger` (Finanz-Fundament) läuft automatisch: neue Tabellen
  `ledger_account`, `ledger_entry`, `ledger_line`, `fiscal_year` (je mit `tenant_id` und RLS, ohne
  Rechte für den Claude-Connector), neue Spalten `finance_transaction.category_id`, `reversal_of_id`,
  `reversal_reason` sowie Trigger für Hauptbuch, Unveränderlichkeit abgeschlossener Jahre
  (Fehlercode `HX001`), Soll = Haben (`HX004`) und Bussen-Kategorie. Die Migration übernimmt alle
  bisherigen Buchungen ins Hauptbuch, prüft je Konto Saldo vorher = nachher (bricht sonst ab) und
  schreibt je Organisation einen Zähler-Eintrag `finance.ledger_backfill` ins Audit-Log. Nachprüfen
  bzw. erneut übernehmen: `python -m app.finance_cli ledger-backfill [--dry-run]` (RUNBOOK
  «Finanzen: Hauptbuch und Geschäftsjahre»).
- **Migration** `0870_history_edit` läuft automatisch: neues Recht «Abgeschlossene Daten ändern»
  (`history.edit`), nur Admin. **Verhaltensänderung:** historische Listen bearbeiten (bisher
  «Vorlagen verwalten») und abgeschlossene Protokolle wiedereröffnen (bisher «Protokolle freigeben»)
  geht nur noch mit dem bisherigen Recht **und** diesem Recht, jeweils mit Begründung. Eigene Rollen bekommen es nicht automatisch;
  Organisationen, die das bisher z. B. dem Aktuar erlaubten, weisen das Recht gezielt zu.
- **Migration** `0880_finance_followup` läuft automatisch: `fiscal_year.account_snapshot` (eingefrorene
  Kontennamen abgeschlossener Jahre, für bereits abgeschlossene Jahre sofort erstellt) und
  `fiscal_year.assumed`; Bussen-Status `refunded` mit `refunded_at`, `refunded_by_user_id`,
  `refund_reason`, `refund_transaction_id` (Anwesenheits- und Pendenzen-Bussen); `ledger_line.currency`
  (aus der Währung des Geldkontos übernommen, Soll = Haben je Währung). **Verhaltensänderung:** Eine
  Änderung der Organisationswährung stellt nur noch Konten in der bisherigen Organisationswährung um;
  Fremdwährungskonten behalten ihre Währung.
- **Migration** `0890_fine_account_currency` läuft automatisch: setzt Bussen-Standardkonten
  (Tarif, Vorlagen-Tarif, Pendenzen-Regel), die auf ein Fremdwährungskonto zeigen, zurück (bis 0880
  konnte es keine geben; Audit `finance.fine_account_reset` nur, falls etwas zurückgesetzt wurde).
