---
rubrik: Behoben
---
- **Konto und Personen: verständliche Fehlermeldungen in allen Sprachen.** Fehlt für einen Login die E-Mail-Adresse oder das Passwort, liegt der Austritt vor dem Eintritt oder ist eine E-Mail-Adresse ungültig, erscheint die Meldung übersetzt statt als deutscher bzw. englischer Rohtext. Ein Passwort für eine Person ohne Login wird abgelehnt statt still gespeichert; Rollen und Standardrolle zugleich anzugeben ist nicht mehr möglich.
- **Mitgliederliste:** Ausgetretene Personen erscheinen beim Login nicht mehr als «Aktiv». Die Mehrfachaktion «Einladen» nennt bei einer bereits vergebenen Login-Adresse diesen Grund statt «Schutzregel». Wird ein Login gleichzeitig zweimal eingeschaltet, meldet hocX nicht mehr fälschlich «Benutzerlimit erreicht». Ein doppelt abgeschickter Personen-Import legt keine Dubletten mehr an (gleiche Namen bleiben erlaubt).
- **Sicherheit › Aktivität:** «Sitzungen beenden» sagt bei einem Konto mit mehr Berechtigungen, warum es nicht geht, statt nur «fehlgeschlagen».
- **Bussentarife:** Wer die Finanzen sehen darf, sieht auch die Tarif-Zuordnung der Personen (wie in der Mitgliederliste); zuweisen bleibt der Bussenverwaltung vorbehalten.
- **Mitteilungen an Personen ohne Login:** Die E-Mail-Adresse wird beim Speichern geprüft; eine ungültige ältere Adresse wird beim Versand übersprungen statt mehrfach erfolglos versucht.
- **Anfragen mit `NaN` oder `Infinity`** in JSON werden mit einer Validierungsmeldung abgelehnt statt mit einem Serverfehler.

Doku: Benutzerdoku «Benachrichtigungen › Personen ohne Login» nachgeführt (gültige Adresse, Recht zum Einschalten).
