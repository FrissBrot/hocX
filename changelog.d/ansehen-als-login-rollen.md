---
rubrik: Neu
---
- **«Ansehen als» neu gestaltet, «Login & Rollen» auf der Personenseite überarbeitet.** Die Vorschau zeigt
  Anmeldung, Rollen und zweiten Faktor als Kacheln mit klaren Hinweisen (Konto deaktiviert, Anmeldung nicht
  freigeschaltet, zweiter Faktor fehlt), die Seitenleiste als Miniatur mit den echten Symbolen und die Rechte
  je Bereich mit Zähler «x von y». Jedes Recht nennt die Rolle, aus der es kommt; «Auch zeigen, was fehlt»
  blendet fehlende Rechte durchgestrichen ein. Ist ein Konto nicht ansehbar (es hat Rechte, die man selbst
  nicht hat), erklärt ein eigener Zustand den Grund. Links führen zur Person und zum Verlauf.
  Auf der Personenseite gliedert sich «Login & Rollen» in Anmeldung (Statuskarte je Zustand mit MFA, letzter
  Anmeldung und «Login entziehen»), Rollen (Kacheln, ab sechs Rollen eine Liste mit «Rolle hinzufügen») und
  «Was das Konto darf» (gleiche Darstellung wie die Vorschau). Eine Rolle lässt sich direkt im Seitenpanel
  bearbeiten, mit Hinweis, dass die Änderung für alle Konten der Rolle gilt. Backend: die Vorschau liefert je
  Recht die gebende Rolle (`granted_by`), die Personen-API die letzte Anmeldung (`last_login_at`, nur mit
  `access.manage`). Keine Migration.
