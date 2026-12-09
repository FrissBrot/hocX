---
rubrik: Wichtig beim Update
---
- **Hash-Kette: Altbestand wird nach dem Update versiegelt.** Migration `0940_log_hash_chain` ergänzt an `audit_log`, `auth_event` und `security_incident_activity` drei Spalten und einen Teilindex (kurze Sperre beim Indexaufbau), versiegelt selbst aber nichts. Danach versiegelt der Job `log_chain_seal` die vorhandenen Einträge in Stapeln als «Altbestand» (jede Zeile wird dabei einmal geändert - die Tabellen wachsen vorübergehend, bis Autovacuum aufräumt); für diese Einträge ist nur der Stand ab dem Update nachweisbar. `/admin/system` › «Hash-Kette der Sicherheitsprotokolle» zeigt den Fortschritt. Ab dem ersten Tag kommt täglich eine Mail «Anker der Sicherheitsprotokolle» an alle Owner - aufbewahren (RUNBOOK Abschnitt 47).
