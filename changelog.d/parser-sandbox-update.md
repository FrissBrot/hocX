---
rubrik: Wichtig beim Update
---
- **Neuer Dienst `parser-worker`** (Backend-Image, kein eigenes Image): `deploy.sh` legt `storage-local/parser` (Socket-Ordner, Gruppe 5001) an und startet und prüft den Dienst ohne manuelle Schritte. Speicher: Grenze 768 MB, im Leerlauf rund 90 MB. Der Claude-Connector braucht dafür weniger: sein `mem_limit` sinkt von 1280 MB auf 768 MB.
