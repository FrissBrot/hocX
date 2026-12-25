---
rubrik: Wichtig beim Update
---
- **Nachbuchung offener Posten (automatisch, einmalig).** Nach dem Update eröffnet der Einmal-Job «Eröffnung offener Posten» in Büchern mit doppelter Buchhaltung alle Kunden- und Lieferantenrechnungen aus der Kassenbuch-Zeit, die noch keine Debitoren-/Kreditoren-Buchung haben (nur der offene Teil; Rechnungen, die nach der Umstellung schon «Bank an Debitoren» bezahlt wurden, bekommen den fehlenden Ertrag). Bestehende Zahlungsbuchungen von Rechnungen werden beim Update gesperrt (Migration 2160, nur Verweise, keine Beträge). Nichts zu tun; der Lauf erscheint unter /admin/jobs, danach leere Läufe. Meldet die «Prüfung der Debitoren» danach einen Fund, bitte melden.
