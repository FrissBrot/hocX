---
rubrik: Wichtig beim Update
---
- **Gerätegebundene Sitzungen starten in der Messphase.** Ohne Eintrag in `.env` gilt `AUTH_DBSC=monitor`: niemand wird abgemeldet, `/admin/system` › «Gerätegebundene Sitzungen (DBSC)» zeigt die Messung. Nach rund zwei Wochen mit wenigen gescheiterten Nachweisen `AUTH_DBSC=enforce` setzen und `scripts/deploy.sh` ausführen; Rückfall jederzeit mit `monitor` bzw. `off` (RUNBOOK Abschnitt 45). Bestehende Sitzungen werden erst bei der nächsten Anmeldung gebunden. Die Lebensdauer des Kurzzeit-Cookies lässt sich mit `AUTH_DBSC_COOKIE_SECONDS` in der `.env` setzen; `deploy.sh` prüft `AUTH_DBSC` (off/monitor/enforce) und die Lebensdauer vor dem Update. Migration `0910_dbsc_session_binding` ergänzt nur Spalten an `auth_session`.
