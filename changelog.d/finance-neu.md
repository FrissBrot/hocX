---
rubrik: Neu
---
- **Finanzen: Hauptbuch im Hintergrund.** Jede einfache Buchung ist intern Soll an Haben zwischen
  Geldkonto und Kategorie, Beträge in Rappen; die Buchungs-API liefert zusätzlich `amount_rappen`.
- **Kategorien mit Vorlagen** (Organisation minimal, Jugendorganisation): Auswahl beim Erfassen,
  Verwaltung unter *Kasse › Jahre*; Bussen buchen automatisch auf «Bussen».
- **Geschäftsjahre am Hauptzyklus** als feste Einträge, Abschluss eines Jahres (danach unveränderlich),
  Wiedereröffnen nur mit «Abgeschlossene Daten ändern» und Begründung; Stichtagswechsel gilt ab dem
  nächsten Jahr (Übergangsjahr); ein Zyklus mit Geschäftsjahren ist nicht löschbar. Auswertung je
  Jahr: Einnahmen und Ausgaben je Kategorie, Anfangs- und Endbestand je Konto.
- **Storno statt Löschen** nach dem Abschluss: Gegenbuchung mit Verweis und Pflicht-Begründung.
- **Recht «Abgeschlossene Daten ändern»** für historische Listen, abgeschlossene Geschäftsjahre und
  das Wiedereröffnen abgeschlossener Protokolle, jeweils mit Begründung im Audit.
- **Busse zurückerstatten**: einkassierte Anwesenheits- und Pendenzen-Bussen lassen sich mit Begründung
  zurückerstatten (Bussen- und Finanz-Recht). hocX bucht die Gegenbuchung im offenen Geschäftsjahr auf
  «Bussen» mit Verweis auf die ursprüngliche Buchung – auch wenn diese in einem abgeschlossenen Jahr
  liegt; die Busse erhält den Status «Zurückerstattet» (nur einmal möglich).
- **Vorzeitiger Abschluss**: ein Geschäftsjahr lässt sich schon vor seinem letzten Tag abschliessen
  (Rückfrage mit Hinweis, bis wann gesperrt wird); die Sperre gilt bis zum Jahresende, ein Storno landet
  dann im nächsten Jahr.
- **Fremdwährungskonten**: ein Konto kann eine eigene Währung haben (nur ohne Buchungen änderbar). Die
  Jahresauswertung zeigt es in einem eigenen Abschnitt je Währung mit eigenen Summen, ohne Umrechnung.
  Bussen laufen nur über Konten in der Organisationswährung: Fremdwährungskonten stehen bei Tarif,
  Pendenzen-Regel und neuer Busse nicht zur Wahl, die API lehnt sie ab (`foreign_currency_account`).
- **Angenommene Geschäftsjahre**: rückwirkend mit dem heutigen Stichtag angelegte Jahre sind als
  «angenommen» markiert; Beginn und Ende lassen sich korrigieren, solange sie offen sind.
- **Mobile Kasse** mit Kategorie-Auswahl und Storno gesperrter Buchungen; «Busse zurückerstatten» auch
  in der mobilen Bussen-Ansicht; der Filter «Dieses Jahr» folgt dem laufenden Geschäftsjahr.
