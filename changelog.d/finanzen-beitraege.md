---
rubrik: Neu
---
- **Beiträge und Rechnungslauf.** Mit dem Feature «Rechnungen» legt die Kasse Beitragsarten an (Betrag, Ertragskonto) und stellt mit einem Rechnungslauf die Mitgliederbeiträge als Rechnungen aus. Beiträge und Läufe gehören zu einem Buch; das Geschäftsjahr ist je Buch.
  - Zuordnung ohne Personenfelder: eine Beitragsart gilt für alle Personen einer **Liste** oder alle mit einer **Funktion**; bei mehreren Treffern entscheidet die Priorität. Die betroffenen Mitglieder werden erst beim Lauf live aufgelöst (ausgetretene bleiben aussen vor).
  - Der Lauf-Assistent führt durch «Was → Wer → Prüfen → Ausstellen und senden»: Vorschau mit Anzahl, Summe und Ausnahmen (ohne Adresse/E-Mail, nur Druck); Personen ausschliessen oder Betrag anpassen. Ausgestellt wird nur mit der zuletzt geprüften Vorschau; ändern sich die Daten, verlangt hocX eine neue Prüfung.
  - Das Ausstellen läuft im Hintergrund in Portionen und erzeugt je Mitglied eine QR-Rechnung (F4), idempotent und ohne Doppelrechnung: je Geschäftsjahr und Beitragsart erhält eine Person höchstens eine Rechnung, ausser in einem ausdrücklichen **Nachlauf**. Rechnungen mit E-Mail werden automatisch versandt, die übrigen über den **Sammeldruck** (ein PDF, nur für die Kasse mit zweitem Faktor; die Datei wird nach 24 Stunden gelöscht).
  - In der **Personenliste** zeigt eine Spalte den Beitragsstatus (bezahlt/offen/überfällig), nur mit dem Recht «Finanzen lesen».
  Doku: Benutzerdoku «Finanzen › Beiträge».
  KI-Werkzeuge: geprüft – kein neuer Assistent-Zugriff (Finanzzahlen kommen mit Paket FK); Hilfe-Landkarte um die Beitragsseite ergänzt.
