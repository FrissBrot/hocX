---
rubrik: Wichtig beim Update
---
- **Neue Datenbankrolle der Admin-Konsole (`hocx_platform_admin`).** `scripts/deploy.sh` erzeugt `PLATFORM_ADMIN_DB_PASSWORD` und `PLATFORM_ADMIN_DATABASE_URL` beim Update selbst und gleicht das Rollenpasswort ab; ohne diese Werte startet das Backend in der Produktion nicht. Quellcode-Instanzen mit eigener `.env` ergänzen die beiden Werte (Vorlage `.env.example`), sonst nutzt die Konsole mit Warnung die Owner-Verbindung.
