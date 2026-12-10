---
rubrik: Behoben
---
- **Restore auf neuem Server mit mehreren Backup-Zielen.** Die Wiederherstellung bereitet jetzt alle eingerichteten Ziele vor (Pfade unter `$HOME/.hocx-backup`, Host-Keys aus der Notfallmappe, SSH-Schlüssel nach Rückfrage aus der Mappe oder neu) und bricht nicht mehr ab, wenn neben dem gewählten Ziel weitere eingerichtet sind. Pfade der Ziele 2 und 3 aus der Notfallmappe werden wie die von Ziel 1 nie übernommen. Ausgeschaltete Ziele brauchen beim Deploy keine Schlüsseldateien mehr.
- **Weiteres Backup-Ziel einrichten.** `deploy.sh --add-backup-target` startet `borg init` nur noch mit dem lokal vorhandenen, signaturgeprüften Backend-Image (auf dessen Digest festgelegt, ohne Pull); der Papier-Export des Schlüssels folgt erst nach dem Deploy (RUNBOOK «Backup-Ziele»).
- **Parser-Dienst.** Der Smoke-Check des Deploys scheitert, wenn der Parser-Dienst nicht läuft, statt ihn zu überspringen. Abgabebox und Foto-Worker erreichen den Socket in Entwicklung/E2E (Gruppe 5001), die Abgabebox im Release ausdrücklich über die Gruppe 5001. `PARSER_CONCURRENCY` wird im Release durchgereicht.
- **Gerätegebundene Sitzungen.** `AUTH_DBSC_COOKIE_SECONDS` lässt sich in der `.env` setzen (vorher abgelehnt); `deploy.sh` prüft `AUTH_DBSC` (off/monitor/enforce) und die Lebensdauer vor dem Update.
