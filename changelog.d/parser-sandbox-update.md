---
rubrik: Wichtig beim Update
---
- **Neuer Dienst `parser-worker`** (Backend-Image, kein eigenes Image): `deploy.sh` legt `storage-local/parser` (Socket-Ordner, Gruppe 5001) an und startet und prüft den Dienst ohne manuelle Schritte. Speicher: Grenze 768 MB, im Leerlauf rund 90 MB. Der Claude-Connector braucht dafür weniger: sein `mem_limit` sinkt von 1280 MB auf 768 MB. `PARSER_CONCURRENCY` wird aus der `.env` durchgereicht; Abgabebox und Foto-Worker erreichen den Socket über die Gruppe 5001. Der Smoke-Check von `deploy.sh` scheitert, wenn der Dienst nicht läuft.
