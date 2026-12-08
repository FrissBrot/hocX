---
name: backend-rules
description: Verbindliche hocX-Backend-Regeln für Routen, Services, Berechtigungen (RBAC-Katalog, Rollen), Abo-Features/Entitlements, Fehlererfassung (system_error_log, «from exc»), Hintergrundjobs (job_registry, Lock-IDs) und Systemmonitoring. Einsetzen vor jeder Änderung in backend/ oder abgabebox-backend/ an Routen, Services, Rechten, Features, except-Blöcken, Loops/Jobs oder Health-Checks.
---

# Backend-Änderung in hocX

Vor dem ersten Edit lesen (verbindlich, CI prüft vieles davon):

1. `SECURITY-RULES.md` (ist über CLAUDE.md schon geladen) – Mandantentrennung, RLS, SQL, Auth.
2. `docs/rules/rbac-features.md` – bei Routen, Rechten, Rollen, Features.
3. `docs/rules/backend-errors-jobs.md` – bei except-Blöcken, Hintergrund-Loops, Jobs, Monitoring.

Vor dem Commit: `python3 scripts/check-security-rules.py <Dateien>`; bei Routen/Rechten
`python3 scripts/sync-route-permissions.py --check` und `python3 scripts/sync-permission-catalog.py --check`;
gezielte Backend-Tests (`./scripts/test.sh backend <pfad>`). Security-Review (Agent `security-reviewer`) bei
Auth, Mandantenzugriff, öffentlichen Endpunkten, Uploads, Migrationen oder Secrets.
