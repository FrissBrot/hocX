---
rubrik: Wichtig beim Update
---
- **Neuer Signaturschlüssel `LOG_SIGNING_KEY`.** `deploy.sh` erzeugt ihn beim Update selbst. Danach den öffentlichen Schlüssel notieren (`docker compose -p hocx exec job-worker python -m app.log_offsite_cli public-key`) und die Notfallmappe neu erstellen. Die Offsite-Kopie der Siegel ist erst mit `LOG_OFFSITE_*` in `.env` aktiv (RUNBOOK «Hash-Kette», Abschnitt Offsite-Kopie).
