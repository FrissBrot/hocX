---
rubrik: Behoben
---
- **Speicher-Migration: gleichzeitige Profiländerung.** Wurde das Zielprofil geändert (z. B. neue Zugangsdaten), während eine Migration angelegt wurde, merkte sich die Migration den alten Profilstand und brach beim Start mit «Profil geändert» ab. Die Anlage sperrt jetzt die beteiligten Profile und übernimmt den Stand nach der Änderung bzw. verlangt den neuen Verbindungstest.
