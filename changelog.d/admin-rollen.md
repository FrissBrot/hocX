---
rubrik: Sicherheit
---
- **Plattform-Admin: feste Admin-Rollen.** Die Admin-Konsole kennt fünf feste Rollen: Owner, Technik, Support, Abrechnung und «Nur lesen». Jede Aktion prüft zentral das Recht ihrer Rolle; ein abgelehnter Zugriff steht im Audit-Log. Bestehende Owner bleiben Owner, bisherige Lese-Admins erhalten «Nur lesen» mit unverändertem Umfang. Rollen vergeben nur Owner, nie an sich selbst; den letzten aktiven Owner schützt zusätzlich die Datenbank. Die Rollenwahl in der Konsole folgt; bis dahin setzt der Betreiber Rollen über die Server-Konsole (`admin_cli set-role`).
