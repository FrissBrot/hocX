# Übersicht für Organisationen

hocX begleitet eine Organisation durch den kompletten Zyklus einer Sitzung und eines Arbeitsjahres:

```mermaid
flowchart LR
    A[Vorlage erstellen] --> B[Protokoll aus Vorlage]
    B --> C[Protokoll ausfüllen<br/>In Vorbereitung / Sitzung / Nachbearbeitung]
    C --> D[Abschliessen]
    D --> E[PDF-Export]
```

## Kernbereiche

| Bereich | Was damit geht |
|---|---|
| [Übersicht (Startseite)](uebersicht.md) | Widgets je Schwerpunkt, direkt erledigen, Übersicht anpassen |
| [Zyklen & Vorlagen](vorlagen.md) | Wiederkehrende Struktur einer Sitzungsart definieren (Traktanden, Blöcke, Tabellen) |
| [Protokolle](protokolle.md) | Konkrete Sitzung planen, durchführen, abschliessen, exportieren |
| [Termine](termine.md) | Sitzungstermine und weitere Events verwalten |
| [Mitglieder & Logins](mitglieder.md) | Wer gehört dazu, wer nimmt an welcher Sitzung teil, wer kann sich anmelden |
| [Konto & Anmeldung](konto.md) | Anmelden, Passwort, zweiter Faktor |
| [Benachrichtigungen](benachrichtigungen.md) | Welche E-Mails hocX schickt und wie man sie abbestellt |
| [Finanzen & Bussen](finanzen.md) | Konten, Buchungen, Bussenverwaltung |
| [Listen](listen.md) | Frei konfigurierbare Listen (z. B. Vorstand, Inventar) |
| [Todos](todos.md) | Aufgaben aus Protokollen nachverfolgen |
| [Anliegen](anliegen.md) | Punkte für kommende Sitzungen sammeln |
| [Statistik](statistik.md) | Kennzahlen, Gruppen und wer welche Zahlen sieht |
| [Abgabebox](abgabebox.md) | Öffentlicher, anmeldefreier Datei-Upload für Externe |
| [Word-Import (entfernt)](word-import.md) | Wird neu gebaut; bis dahin Altprotokolle als Datei ablegen |
| [Dokumente & Document Studio](dokumente.md) | PDFs exportieren, Vorlagen gestalten, Corporate Design festlegen |
| [Echtheit prüfen](echtheit.md) | Prüfen, ob ein PDF unverändert aus hocX stammt; Name, Logo und Verifizierung auf der Prüfseite |

## Rollen

Der Zugriff innerhalb einer Organisation (Mandant) ist rollenbasiert. Details siehe
[Rollen & Berechtigungen](rollen.md).
