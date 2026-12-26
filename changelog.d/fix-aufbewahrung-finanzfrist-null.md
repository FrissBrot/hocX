---
rubrik: Behoben
---
- **Aufbewahrung: ungültige Finanzfrist.** Ein ausdrückliches `finance_years: null` an der Schnittstelle ergab einen Serverfehler (500); es wird jetzt mit 422 abgelehnt, die Frist bleibt unverändert.
