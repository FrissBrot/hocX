# Jahreszyklus

Ein **Jahreszyklus** teilt die Zeit eurer Organisation in Jahre ein, zum Beispiel ins Scharjahr von
August bis Juli. hocX nutzt ihn, um Termine, Protokolle und Abgaben sauber nach Jahren zu trennen:
Protokolle werden pro Jahr nummeriert, Terminlisten zeigen das laufende Jahr, und Abgaben können
auf Termine bestimmter Jahre beschränkt werden. Ein einzelnes Jahr eines Jahreszyklus heisst in
Auswahlfeldern kurz **Zyklus** (z. B. «aktueller Zyklus», «vorheriger Zyklus»).

Den Jahreszyklus verwaltest du unter **Sitzungsvorlagen → Jahreszyklus**. Dafür braucht es das
Recht «Vorlagen verwalten» (Standardrolle: Admin). Neue Organisationen legen ihn im
Einrichtungs-Assistenten an.

## Vorlagen {#vorlagen}

Beim Anlegen wählst du eine Vorlage. Sie füllt Name, Stichtag und Namensmuster vor; alles lässt
sich danach anpassen.

| Vorlage | Stichtag | Ein Jahr dauert | Name (Beispiel) |
|---|---|---|---|
| Kalenderjahr | 31. Dezember | 1. Januar – 31. Dezember | 2027 |
| Scharjahr | 31. Juli | 1. August – 31. Juli (nach dem Sommerlager) | Scharjahr 2026/2027 |
| Saison | 30. Juni | 1. Juli – 30. Juni | Saison 2026/2027 |
| Geschäftsjahr (GV-Jahr) | frei wählbar, Vorgabe 31. März | von GV zu GV | Geschäftsjahr 2026/2027 |
| Eigener | frei | frei | frei |

Zur **Saison**: Gespielt bzw. geübt wird meist von August bis Juni. Der Stichtag liegt trotzdem am
30. Juni, damit der Juli (Sommerpause, Vorbereitung) schon zum neuen Jahr gehört. Das ist auch der
übliche Saisonwechsel vieler Sportverbände.

## Hauptzyklus {#hauptzyklus}

Genau ein Jahreszyklus ist der **Hauptzyklus**. Der erste, den du anlegst, ist es automatisch.
Überall, wo ein Jahreszyklus gewählt wird – Protokollvorlagen, Aufgabenpakete, Bilder hochladen mit
Bezug «Zyklus», Termin-Filter in Vorlagen, Diagramme im Protokoll –, ist der Hauptzyklus
vorausgewählt bzw. zuoberst. Gibt es nur einen Jahreszyklus, blendet hocX die Auswahl ganz aus
und verwendet ihn still.

- Mit **«Als Hauptzyklus festlegen»** machst du einen anderen Jahreszyklus zum Hauptzyklus; der
  bisherige verliert die Markierung.
- Der Hauptzyklus lässt sich **nicht löschen**, solange es weitere Jahreszyklen gibt. Lege zuerst
  einen anderen als Hauptzyklus fest.

Beim Update auf 1.11 hat hocX bestehenden Organisationen einen Hauptzyklus gegeben: bei einem einzigen
Jahreszyklus diesen, bei mehreren den, den die meisten Protokollvorlagen nutzen (bei Gleichstand
den ältesten).

## Stichtag {#stichtag}

Jeder Jahreszyklus hat einen **Stichtag**: den letzten Tag eines Jahres. Das neue Jahr beginnt am
Tag danach. Existiert der Tag in einem Monat nicht (z. B. 30. Februar), gilt der letzte Tag des
Monats.

**Was beim Anlegen und Ändern passiert:**

- Ein **neuer Jahreszyklus** ordnet sich sofort allen bestehenden Terminen zu – jeder Termin landet
  in dem Jahr, in das sein Datum fällt.
- Wird der **Stichtag geändert**, wandern alle Termine mit, deren Zuordnung noch dem Standard
  entsprach. Termine, die du von Hand einem anderen Jahr zugeordnet hast, bleiben, wie sie sind.
- Die **Geschäftsjahre der Finanzen** folgen dem Hauptzyklus. Eine Änderung des Stichtags (oder ein
  anderer Hauptzyklus) gilt für sie erst ab dem nächsten Geschäftsjahr; dazwischen entsteht ein
  kürzeres Übergangsjahr ([Finanzen › Geschäftsjahr](finanzen.md#geschaeftsjahr)). Ein Jahreszyklus
  mit Geschäftsjahren lässt sich nicht löschen.

## Namensmuster {#namensmuster}

Das Namensmuster bestimmt, wie ein einzelnes Jahr heisst. Platzhalter:

- `[cy]` – Startjahr (z. B. 2025)
- `[cy_end]` – Endjahr (z. B. 2026)

Beispiel: `Scharjahr [cy]/[cy_end]` ergibt «Scharjahr 2025/2026». Ohne Muster heisst ein Jahr
einfach «2025/2026».

## Aktueller Zyklus {#aktueller-zyklus}

Die Terminliste zeigt Termine des **aktuellen Zyklus** – also des Jahres, in das das heutige Datum
(Schweizer Zeit) fällt – und aller **späteren** Zyklen. Ein Termin gehört dazu, wenn er zeitlich
hineinfällt oder danach liegt (auch mehrtägig überlappend) oder ausdrücklich diesem oder einem
späteren Jahr zugeordnet ist. Unter **Ansicht** blendest du zusätzlich frühere Jahre ein; gibt es mehrere Jahreszyklen, kannst du dort einen davon
wählen.

Wie du einen Termin von Hand einem Jahr zuordnest, steht unter
[Termine → Zyklen](termine.md#zyklen).

## Zuordnung zu Vorlagen und Abgaben {#verwendung}

- **Vorlagen**: Eine Protokollvorlage kann einen Jahreszyklus verwenden (neue Vorlagen: der
  Hauptzyklus). Daraus ergeben sich die Protokollnummer pro Jahr und die Platzhalter für Titel
  (siehe [Zyklen & Vorlagen](vorlagen.md)). Im Protokoll zeigt das Terminübersicht-Popup
  standardmässig die Termine des Jahres, in das das Protokolldatum fällt.
- **Abgaben**: Eine Abgabe pro Termin kann auf Termine bestimmter Jahre eingeschränkt werden
  (z. B. «nur aktueller Zyklus»), siehe [Abgabebox](abgabebox.md).

## Löschen {#loeschen}

Ein Jahreszyklus lässt sich nur löschen, solange ihn keine Vorlage und keine Abgabe mehr verwendet
und er nicht der Hauptzyklus neben weiteren Jahreszyklen ist. Sonst meldet hocX, was ihn noch hält.
Die Zuordnungen der Termine verschwinden beim Löschen mit; die Termine selbst bleiben erhalten.
