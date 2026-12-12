---
rubrik: Behoben
---
- **Plattform-Admin: Preise, Limits und Speicher im Katalog.** Zu grosse Zahlen bei Plänen, Speicherpaketen und Paketmenge wurden nicht abgewiesen und endeten als Serverfehler; sie werden jetzt mit einer Validierungsmeldung abgelehnt.
- **Anliegen: Ändern während des Löschens.** Wird ein Anliegen gelöscht, während es jemand anderes bearbeitet, meldet die Bearbeitung jetzt «nicht gefunden» statt eines Fehlers.
- **Listen: gleichzeitiges Bearbeiten verschiedener Zellen.** Ändern zwei Personen gleichzeitig verschiedene Zellen desselben Listeneintrags, bleibt jetzt beides erhalten (vorher ging die Änderung der ersten still verloren).
- **Aufgabenpakete: Löschen und Zyklus lösen gleichzeitig mit dem Abgleich.** Lief beim Löschen eines Pakets («alle Pendenzen löschen») gleichzeitig ein Abgleich, blieb dessen neue Pendenz als normale Pendenz übrig. Löschen und Zyklus lösen warten jetzt auf den Abgleich.
- **Sammelpendenz: Personen gleichzeitig hinzufügen oder umwandeln.** Fügten zwei Personen gleichzeitig dieselbe Person hinzu (oder wandelten dieselbe Pendenz gleichzeitig um), entstanden doppelte Pendenzen für diese Person. Die Eltern-Pendenz wird jetzt gesperrt.
- **Upload mit ungewöhnlicher Dateiendung.** Ein Dateiname mit sehr langer oder unzulässiger Endung (mehr als 255 Zeichen, Steuerzeichen) liess den Upload mit einem Serverfehler scheitern. Die Endung des Zwischenspeichers wird jetzt begrenzt; der Dateityp wird wie bisher am Inhalt erkannt.
- **Adminportal: keine Forderungen und keine Laufrate nach Vertragsende.** Für Perioden, die nach dem Vertragsende eines Mandanten beginnen, entstehen keine neuen Forderungen mehr; wird das Vertragsende verschoben, läuft die Abrechnung ohne Lücke weiter. Mandanten mit beendetem Vertrag zählen auch nicht mehr zur monatlichen Laufrate im Cashflow.
