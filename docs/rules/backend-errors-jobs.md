# Regeln: Fehlererfassung, Hintergrundjobs, Systemmonitoring

Verbindlich. Aus CLAUDE.md ausgelagert (wird bei Backend-Arbeit an Routen/Services/Jobs gelesen).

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

1. Einen Eintrag in `backend/app/core/job_registry.py` (`JOB_DEFINITIONS`: Takt, Kategorie, `max_silence_seconds`). Backend-Loops zusätzlich mit eindeutiger Lock-ID in `BACKGROUND_LOCK_IDS` (Register `backend/app/core/lock_ids.py`, ab 1.14) und Aufruf `run_advisory_locked_loop(name="<job>", ...)` – das meldet jeden Lauf automatisch. Lock-IDs anderer Dienste auf derselben DB (abgabebox) gehören in `EXTERNAL_LOCK_IDS`.
2. Übersetzungen `admin.jobs.jobNames.<job>.title/description` in allen Locales (`frontend/messages/<locale>/admin/`).
3. Dienste ausserhalb des Backends (abgabebox, Worker, künftige Host-Cronjobs) melden über die SQL-Funktionen `record_job_run`/`record_job_start`/`record_job_heartbeat` (Migration `0105_system_job_status.py`), nie per direktem `INSERT`. Ein Job, der meldet, aber nicht registriert ist, erscheint als „Nicht registriert“.

Meldungen erst schreiben, nachdem Lock-Verbindung und Session des Ticks freigegeben sind (siehe Kommentar in `run_advisory_locked_loop`), sonst erschöpft der gleichzeitige Start aller Loops den Connection-Pool.

Host-Cronjobs immer über `scripts/run_job.sh <job> <befehl>` starten (meldet Läufe, siehe RUNBOOK Abschnitt 10).

## Systemmonitoring (verbindlich)

`/admin/system` und die ntfy-Alarme beruhen auf `backend/app/services/system_health_service.py` (Sammeln, Schwellwerte) und `system_alert_service.py` (Probleme ableiten, entprellen, benachrichtigen). Beim Erweitern:

- Neue Dienst-Prüfung: in `collect_checks` ergänzen, deutscher Titel/Text für ntfy in `system_alert_service.py` (`_CHECK_TITLES_DE`, `_CHECK_PROBLEM_TITLES_DE`, `_check_message`) und Übersetzungen `admin.system.checks.<key>.title/detail/problem` in allen Locales. Zahlen in `detail` immer als `{param, number}`.
- Probleme haben stabile Schlüssel `<quelle>:<subjekt>[:<zusatz>]` und einen `reason`; die Oberfläche übersetzt über `admin.system.problems.<quelle>.<reason>` - neue Gründe dort ergänzen.
- Das Backend bekommt nie den Docker-Socket, nur den `docker-socket-proxy` (nur GET auf Container) im internen Netz `docker-api`. Keine weiteren Proxy-Rechte (`POST`, `EXEC`, ...) freischalten.
