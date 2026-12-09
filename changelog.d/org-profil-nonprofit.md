---
rubrik: Geändert
---
- **Organisationsprofil neu gegliedert.** Einstellungen › Organisation › Profil zeigt Logo, Angaben und
  eine Live-Vorschau (Seitenleiste und Kopf der Einladungs-E-Mail, auch mit dem noch nicht gespeicherten
  Logo) nebeneinander. Das Logo lässt sich per Klick oder Drag & Drop wählen, «Logo entfernen» fragt
  zuerst nach. Der verifizierte Name steht als Text mit Abzeichen und Support-Link, Organisations-ID und
  Domain sind unter «Kennung & Echtheit» ausgelagert. Statt des grauen Knopfs erscheint bei
  ungespeicherten Änderungen eine Speicherleiste mit «Verwerfen» (im Einrichtungs-Assistenten
  unverändert). Nur Oberfläche, kein Backend.
- **Nonprofit-Antrag als Entwurf im Popup.** Der Antrag (und die Bestätigung alle zwei Jahre) öffnet im
  Popup und wird ca. 1 Sekunde nach der letzten Eingabe sowie beim Schliessen automatisch als Entwurf
  gespeichert, serverseitig und für alle Administratoren der Organisation sichtbar (nicht für hocX; die
  zwei Bestätigungen werden nie gespeichert). Die Seite zeigt den Entwurf mit Bearbeiter, Zeitpunkt und
  fehlenden Pflichtangaben («Weiter bearbeiten», «Entwurf verwerfen»), den Stand als Zeilen mit Datum
  statt mehrerer Banner (höchstens ein Hinweis), die eingereichten Angaben während der Prüfung und die
  Nonprofit-Abos als Tabelle. Neue Tabelle `nonprofit_draft` (Migration 0920, mit RLS), `PUT`/`DELETE
  /api/nonprofit/draft`, `GET /api/nonprofit` liefert `draft`. Preise und Buchung unverändert.
