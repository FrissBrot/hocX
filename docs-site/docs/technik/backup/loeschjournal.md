# Löschjournal und geschützte Sicherungspunkte

Ein Backup enthält alles, was zum Sicherungszeitpunkt vorhanden war – auch das, was danach gelöscht
wurde. Ohne Gegenmassnahme brächte jede Wiederherstellung gelöschte Personen, Dateien und Mandanten
unbemerkt zurück. Das Löschjournal verhindert das: es hält fest, **was** gelöscht wurde, und jede
Wiederherstellung löscht es erneut.

## Was journaliert wird – und was nicht

Tabelle `erasure_journal`, ein Eintrag je endgültiger Löschung, in derselben Transaktion wie die
Löschung: **Art**, **ID** (`public_id`) des Gelöschten, ID des Mandanten, **Zeitpunkt**. Keine
Namen, keine Inhalte.

| Journaliert (wird nach einem Restore erneut gelöscht) | Nicht journaliert (kommt mit einem Restore zurück) |
|---|---|
| Mandant (`tenant`) | Pendenzen, Listen und Listeneinträge |
| Person/Konto (`app_user`) | Finanzbuchungen und -konten, Anliegen |
| Protokoll (`protocol`), Termin (`event`) | Fotoalben, Document-Studio-Dokumente, Protokollblöcke |
| Abgabe und Einreichung (`submission_assignment`, `submission_upload`) | widerrufene Freigabe-, Abgabe- und Kalenderlinks, entfernte MFA-Faktoren |
| einzelne Datei (`stored_file`) samt Einreichungs-, Word-Import-, Pendenz- und Export-Verweis | Papierkorb-Zustand, deaktivierte Konten, Passwortwechsel, Berichtigungen |

Die rechte Spalte ist nach einer Wiederherstellung von Hand nachzuarbeiten; im Zweifel alle
öffentlichen Links des betroffenen Zeitraums neu ausstellen.

Was von einem journalierten Objekt abhängt (Dateien eines Protokolls, Konten eines Mandanten),
erledigt dessen Löschweg beim Nachspielen selbst.

## Wo das Journal liegt

1. **In der Datenbank** (`erasure_journal`). Die Laufzeitrolle darf nur anlegen und lesen.
2. **Im Borg-Repository** als eigenes kleines Archiv `hocx-erasure-<UTC-Zeit>` mit der Datei
   `erasure/journal.jsonl` – derselbe Inhalt, nur Art, IDs und Zeitpunkt. Der Backup-Worker schreibt
   es nach jedem Backup und jeder Wiederherstellung und sonst alle 15 Minuten, sobald sich das Journal
   geändert hat (Job `erasure_journal_export` unter `/admin/jobs`). Jeder Export vereinigt die
   Einträge der Datenbank mit denen des letzten Archivs: das **jüngste Archiv ist immer
   vollständig**, auch wenn die Datenbank zwischendurch auf einen alten Stand zurückgesetzt wurde.

Warum Borg und nicht der Objektspeicher: das Repository liegt ausser Haus, ist verschlüsselt, mit
dem Backup-Schlüssel nur anfügbar – und es ist genau das, was ein Katastrophen-Restore ohnehin
braucht. Das lokale S3 steht auf demselben Server wie die Datenbank und wäre im selben Schadensfall
verloren. Zugriff auf die Journal-Kopie hat, wer das Repository samt Passphrase lesen kann – derselbe
Kreis wie für die Vollsicherungen.

**Grenze:** Löschungen der letzten bis zu 15 Minuten vor einem Totalausfall können in der Kopie
fehlen (länger, wenn gerade ein Backup lief – der Export wartet auf dessen Ende).

## Aufbewahrung

- **Einträge:** mindestens 400 Tage (`ERASURE_JOURNAL_RETENTION_DAYS`, Untergrenze in der
  Datenbankfunktion `erasure_journal_purge`), und immer mindestens so lange, wie der älteste
  vorhandene Sicherungspunkt alt ist, plus 30 Tage Reserve. Ein Restore eines alten Punkts findet
  seine Löschungen also immer noch im Journal.
- **Archive im Repository:** die jüngsten 10 und je Tag das jüngste der letzten 30 Tage; den Rest
  entfernt der Retention-Lauf.

## Geschützte Sicherungspunkte laufen ab

Ein geschützter Punkt übersteht die Aufbewahrungsregeln – aber nur befristet (`backup_set.protected_until`):

| Auslöser | Schutz |
|---|---|
| vor einem Update (`deploy.sh`) | 30 Tage |
| Rettungspunkt vor einer Wiederherstellung | 90 Tage |
| von Hand | Pflichtdatum, höchstens 3650 Tage |

Nach Ablauf entfernt der Retention-Lauf das Kennzeichen; ob der Punkt bleibt, entscheiden danach die
normalen Regeln. System → Backups → Verlauf → «Details» eines Backups zeigt «geschützt bis …»;
Owner wählen dort ein Datum, ändern die Frist oder heben den Schutz auf (Audit-Log
`backup.set.protect` / `backup.set.unprotect`). Auf der Kommandozeile:
`enqueue-backup --protect [--protect-days N]`.

Entfernte Punkte liegen physisch im Repository, bis `compact` mit dem Wartungsschlüssel gelaufen ist
([Betrieb](betrieb.md)).

## Was bei welcher Wiederherstellung passiert

| Weg | Journal |
|---|---|
| Voll-Restore im Admin-Portal | Einträge der laufenden Datenbank seit dem Sicherungspunkt werden vor dem Umschalten auf die wiederhergestellte Datenbank angewendet und in sie übernommen. |
| Mandant als Kopie | Einträge des Quellmandanten seit dem Punkt werden in der Kopie angewendet. |
| `restore-full` (CLI), `deploy.sh --restore-from-backup` | Einträge kommen aus der Journal-Kopie im Repository; angewendet nach Schema-Upgrade und Speicherumstellung, vor der Wartung. Ohne Journal im Repository beginnt der Restore nicht. |
| `scripts/restore_db.sh` (lokaler SQL-Dump) | **nichts automatisch** – Handgriff unten. |

Jeder nicht nachspielbare Eintrag steht einzeln im Bericht (Art, ID, Fehlerklasse; Einzelheiten im
Fehlerprotokoll). Im Admin-Portal bricht der Voll-Restore dann ab (`erasure_replay_failed`), die CLI
endet mit Exit-Code 2 – die Datenbank ist wiederhergestellt, aber nicht freigegeben.

**«Neu verknüpft»:** Eine Datei, auf die ein Verweis zeigt, der *jünger* ist als ihr Journal-Eintrag,
bleibt stehen und wird einzeln ausgewiesen. Das kommt nur vor, wenn das Journal nachträglich auf
einen Stand angewendet wird, in dem schon weitergearbeitet wurde: dann hat jemand die Datei nach der
Wiederherstellung bewusst wieder verwendet. Solche Dateien von Hand prüfen.

## Welche Einträge nachgespielt werden

Ein Eintrag trägt den Beginn seiner Transaktion, nicht den Commit – der Zeitpunkt allein sagt also
nicht, ob eine Löschung im Sicherungsstand schon enthalten ist. Entscheidend ist das Journal des
Sicherungsstands selbst: der Dump enthält genau die Einträge, deren Löschung vor dem Punkt
abgeschlossen war. Nachgespielt wird, was

1. im Journal der **wiederhergestellten** Datenbank fehlt (gesucht ab 24 Stunden vor dem Punkt, damit
   Löschungen, die den Punkt überspannten, gefunden werden), und
2. nicht als **verzichtet** gekennzeichnet ist (nächster Abschnitt).

Ein Objekt, das vor dem Punkt gelöscht und vor dem Punkt legitim wieder angelegt wurde (z. B. Mandant
als Kopie mit gleichen IDs), hat seinen Eintrag im Journal des Stands und bleibt stehen. Bei der
Mandanten-Kopie (Ziel ist die laufende Datenbank) zählen die Einträge des Quellmandanten nach dem Punkt.

## Abschalten

Nur mit Begründung, und die Begründung wird festgehalten:

- Admin-Portal: Häkchen «Löschungen nach dem Sicherungspunkt erneut anwenden» entfernen und
  begründen → Audit-Log `backup.restore.create`, Ereignis `erasures_not_replayed`.
- CLI: `restore-full --skip-erasure-replay --skip-erasure-reason "<Begründung>"` → Audit-Log
  `backup.restore.erasures_not_replayed` der wiederhergestellten Datenbank.

Abschalten heisst: **alles**, was seit dem Sicherungspunkt gelöscht wurde, ist wieder da. Sinnvoll
nur, wenn genau das gewollt ist (z. B. Wiederherstellung nach einer irrtümlichen Massenlöschung,
Aufbewahrungspflicht in einem Rechtsstreit).

**Verzicht.** Die Einträge der Objekte, die ein solcher Restore wieder in Kraft setzt, bleiben im
Journal, werden aber als *verzichtet* gekennzeichnet (`erasure_journal.waived_at`, `waived_reason`;
auch in der Kopie im Repository). Kein späterer Restore wendet sie an – sonst löschte die
Wiederherstellung eines späteren Sicherungspunkts die bewusst zurückgeholten Daten erneut, bei einem
Mandanten den ganzen Mandanten. Auch `erasure-journal apply` übergeht sie. Soll ein solches Objekt
doch weg: regulär in der Anwendung löschen (ergibt einen neuen, wirksamen Eintrag). Einträge, deren
Objekt es im wiederhergestellten Stand gar nicht gibt, bleiben wirksam.

## Sicherung vor hocX 1.7 wiederherstellen

Ein Repository, in dem der Backup-Worker noch nie mit 1.7 oder neuer lief, enthält kein
Löschjournal (`erasure-journal show` endet mit Exit-Code 3). `restore-full` verweigert dann den
Start, bevor etwas verändert wird, und nennt den bewussten Weg:

```bash
… -m app.backup.cli restore-full --archive <Punkt> --target-db hocx_restored … \
  --skip-erasure-replay --skip-erasure-reason "Sicherung vor 1.7, kein Löschjournal vorhanden"
```

Die Begründung (mindestens 10 Zeichen) steht danach als `backup.restore.erasures_not_replayed` im
Audit-Log der wiederhergestellten Datenbank. Der geführte Restore (`deploy.sh --restore-from-backup`)
erkennt den Fall selbst und fragt nach Zustimmung und Begründung. Folge: was nach dem gewählten Punkt
gelöscht wurde, ist wieder da und lässt sich nicht automatisch nachholen – Löschaufträge aus dieser
Zeit (Personen, Mandanten) von Hand erneut ausführen.

Gibt es ein Journal, ist der gewählte Punkt aber älter als dessen erste Einträge (Punkt aus der
Zeit vor 1.7, Journal seit dem Update), läuft der Restore normal: angewendet wird alles, was das
Journal seit dem Punkt kennt. Löschungen zwischen dem Punkt und dem Update auf 1.7 stehen nur darin,
soweit die Tabelle `erasure_journal` sie beim ersten Export noch enthielt (sie wird seit 1.2 geführt).

## Passkey-Bestätigung beim Schutz

Schützen und Verlängern gehen ohne. **Schutz aufheben** und **Frist verkürzen** verlangen nach einer
Rückfrage eine frische Passkey-Bestätigung (Zweck «Backup-Einstellungen», wie das Ändern der
Aufbewahrungsregeln): danach kann die Retention den Punkt früher entfernen.

## Schutz vor einem falschen oder lückenhaften Journal (CLI)

Die CLI liest das Journal aus dem Repository und vertraut ihm nicht blind:

- **Mandanten:** Einträge der Art `tenant` löschen ganze Mandanten. Die CLI zeigt ID und Name jedes
  betroffenen Mandanten an (auch mit `--yes`) und wendet sie **nur** mit `--allow-tenant-erasure` an.
  Ohne das Flag bleiben die Mandanten stehen, der Lauf endet mit Exit-Code 2, und die Löschung lässt
  sich nach Prüfung nachholen: `erasure-journal apply --since <Punkt> --allow-tenant-erasure`.
- **Zukunftsdaten:** Ein Archiv mit einem Eintrag, der nach dem Zeitpunkt des Archivs liegt, wird als
  Ganzes abgelehnt (ein solcher Eintrag fiele nie aus der Frist und gälte für jeden künftigen Restore).
- **Lücken:** Ist das jüngste Journal-Archiv unlesbar oder das Journal älter als der Punkt, der
  wiederhergestellt wird, bricht `restore-full` (und `erasure-journal apply`) ab, bevor etwas verändert
  wird. Bewusst trotzdem: `--accept-journal-gap-reason "<Begründung>"` (steht als `journal_gap` im
  Audit-Eintrag), ein bestimmtes Archiv wählen (`--erasure-journal-archive` bzw. `--archive`) oder das
  Replay mit Begründung überspringen. Der geführte Restore bricht in diesem Fall ab.
- **Grösse:** Ein Journal über 128 MiB wird abgelehnt, ohne es weiterzulesen.

## Handgriff: Journal nachträglich anwenden

Nach einem Restore ohne Replay (alter Dump über `restore_db.sh`, übersprungenes Replay, Restore mit
einem Image vor 1.7) – **bevor** die Wartung freigegeben wird:

```bash
# Was liegt im Repository?
docker compose -p hocx run --rm --no-deps --entrypoint python backup-worker -m app.backup.cli erasure-journal show

# Löschungen seit dem wiederhergestellten Punkt erneut anwenden (Name des Punkts oder Zeitpunkt mit Zeitzone)
docker compose -p hocx run --rm --no-deps --entrypoint python backup-worker -m app.backup.cli \
  erasure-journal apply --since hocx-rp-20261128T031500Z-<backup-id>
#   … oder nach restore_db.sh:  --since 2026-11-28T03:15:00+01:00   (Zeitpunkt des Dumps)
```

Der Befehl zeigt die Anzahl, fragt nach, wendet die Einträge auf die Datenbank aus `DATABASE_URL` an,
übernimmt das Erledigte in deren Journal und schreibt `backup.restore.erasures_replayed` ins Audit-Log.
Er darf wiederholt werden: Erledigtes steht danach im Journal der Datenbank und wird nicht noch einmal
angefasst, Fehlgeschlagenes wird erneut versucht, Verzichtetes nie. Exit-Code 2: einzelne Einträge sind
fehlgeschlagen – sie stehen in der Ausgabe und im Fehlerprotokoll.
