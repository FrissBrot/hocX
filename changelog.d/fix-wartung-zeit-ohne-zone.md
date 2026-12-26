---
rubrik: Behoben
---
- **Wartungsfenster (Plattform-Admin).** Beginn und Ende ohne Zeitzone (z. B. `2026-12-30T10:00:00`) ergaben beim Anlegen oder Ändern einen Serverfehler (500); die Schnittstelle verlangt jetzt eine Zeitzone und antwortet sonst mit 422.
