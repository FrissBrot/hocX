# Live-Zusammenarbeit im Protokoll (Collaboration 1.7)

Mehrere Personen bearbeiten dasselbe Protokoll. Gespeichert wird immer über die normalen
REST-Endpunkte; der WebSocket trägt nur Anwesenheit, Sperren und Live-Ereignisse. Er darf ausfallen,
ohne dass das Speichern leidet.

Seit 1.7 gilt: **Der Server ist der einzige Verteiler bestätigter Änderungen.** Vorher meldete der
Client seine Änderung selbst an die anderen; ging diese Meldung verloren, blieb der Stand der
anderen veraltet. Hintergrund und Funde (F-01 bis F-14): `COLLABORATION_AUDIT.md`.

Code:

| Teil | Ort |
|---|---|
| WebSocket, Sperren, Anwesenheit | `backend/app/api/routes/collaboration_ws.py`, `services/collaboration_service.py` |
| Revision, Änderungsverlauf, Verteilen | `backend/app/services/collab_events.py` |
| Feldgenaue Konflikte | `backend/app/services/field_conflicts.py` |
| Client-Verbindung | `frontend/lib/hooks/use-protocol-collaboration.ts` |
| Revision im Client, Nachladen, Zusammenführen | `frontend/lib/collab/revision-tracker.ts`, `resync.ts`, `merge-elements.ts` |
| Konflikte, Matrixzellen, «zuletzt geändert» | `frontend/lib/collab/field-conflict.ts`, `matrix-cells.ts`, `block-changes-store.ts` |

## Revision und Änderungsverlauf

| Migration | Inhalt |
|---|---|
| `0283_protocol_revision` | Tabelle `protocol_revision`: lückenloser Zähler je Protokoll. Routen erhöhen ihn am Ende der Transaktion; ein zurückgestellter Constraint-Trigger erhöht ihn für alle übrigen Schreibwege, höchstens +1 je Transaktion. |
| `0284_protocol_change_log` | Tabelle `protocol_change_log` (RLS): Revision, Traktandum/Block, Art, Person, Zeit. **Keine Inhalte.** |

Der Verlauf wird 365 Tage aufbewahrt (`protocol_change_log_retention_days`, täglicher Lösch-Job) und
verschwindet mit dem Protokoll. Er steht im Datenexport der Organisation und in der Datenauskunft.
`GET /api/protocols/{id}/block-changes` liefert die letzte Änderung je Block; der Editor zeigt sie
als «Zuletzt geändert von X, 14:32» unter dem Blocktitel.

## Ablauf einer Änderung

```mermaid
sequenceDiagram
  participant A as Editor A
  participant S as Server
  participant B as Editor B
  A->>S: REST speichern (Header X-Collab-Connection)
  S->>S: Commit, Revision n
  S-->>A: Antwort
  S-->>B: Ereignis mit revision n, origin_connection_id
  S-->>A: dasselbe Ereignis (wird als eigenes Echo übersprungen)
```

- Der Editor nennt bei jedem schreibenden Aufruf seine WebSocket-Verbindung im Header
  `X-Collab-Connection`. Der Server gibt sie als `origin_connection_id` im Ereignis mit. Genau dieser
  Editor überspringt das Ereignis; **andere Tabs derselben Person übernehmen es**.
- Ereignisse: `field_update` (Text, Blockkonfiguration, Pendenzen, Bilder, Hinweise), `agenda_changed`,
  `status_changed`, `notes_changed`, `structure_changed` (Block hinzugefügt/entfernt, Titel/Datum des
  Protokolls), `list_changed`.
- Der Client darf über den WebSocket keine Inhalte mehr verteilen. Erlaubt bleiben Hinweise ohne
  Inhalt, etwa `event-created`/`event-updated` nur mit der ID; der Empfänger lädt die Termine selbst
  (mit seinen eigenen Rechten).

## Nachladen (Resync)

Der Client merkt sich die zuletzt lückenlos gesehene Revision. Er lädt nach, wenn

- in den Ereignissen eine Revision fehlt und nach 2,5 s nicht eingetroffen ist,
- der `snapshot` beim (Wieder-)Verbinden eine höhere Revision nennt,
- die Revisionsmeldung des Servers (alle 30 s) höher ist als der eigene Stand,
- der Server ein Update ablehnt (`field_update_rejected`).

Nachgeladen wird über die bestehenden Endpunkte, zuerst der Protokollkopf mit der Revision, dann
Punkte, Pendenzen, Bilder und Anliegen (`lib/collab/resync.ts`). **Blöcke mit eigenen, noch nicht
gespeicherten Änderungen behalten ihren lokalen Stand**; eine fremde Änderung am selben Block meldet
danach der Konfliktweg beim Speichern. Schlägt das Nachladen fehl, stösst die nächste
Revisionsmeldung es erneut an.

Verbindung: Neuverbinden mit exponentieller Wartezeit und ±50 % Streuung. Bleibt 75 s jede Nachricht
aus, gilt die Verbindung als halboffen und wird neu aufgebaut. Bei einer Trennung vergisst der Client
fremde Sperren und Anwesenheit; die eigene Sperre fordert er nach dem Verbinden neu an.

## Sperren

Sperren gelten **je Verbindung**, nicht je Person. Hält ein anderer Tab oder ein anderes Gerät
derselben Person das Feld, zeigt der Editor «Von dir in einem anderen Tab oder Gerät in Bearbeitung»
mit **Hier übernehmen** (`lock_request` mit `takeover: true`, nur für die eigene Person). Sperren
sind Komfort: den Inhalt schützen Zeilensperren und die Prüfungen unten.

## Konflikte

| Inhalt | Prüfung | Bei Abweichung |
|---|---|---|
| Text | `expected_content` | 409, Serverstand wird geladen, eigene Eingabe bleibt als Entwurf |
| Blockkonfiguration | `expected_config_version` | 409 `config_conflict`, Serverstand wird geladen |
| Matrixzelle | `PATCH …/matrix-cells`, `expected` je Zelle | 409 `version_conflict` → Dialog |
| Pendenz, Anliegen, Termin, Traktandentitel | `expected` mit den Ausgangswerten der geänderten Felder | 409 `version_conflict` → Dialog |
| Sitzungsnotizen | `expected_session_notes` | 409, Hinweis |

Feldgenau heisst: Ändern zwei Personen **verschiedene** Felder derselben Pendenz, führt der Server
beides still zusammen. Erst dasselbe Feld löst die Rückfrage aus: beide Fassungen, **Fassung von X
behalten** oder **Meine übernehmen** (`lib/hooks/use-conflict-choice.ts`, Desktop und Mobil).
Tastaturvertrag: Der Startfokus liegt auf «Fassung von X behalten»; Enter, Escape und ein Klick
daneben behalten die fremde Fassung. Die eigene Fassung zu übernehmen braucht den eigenen, als
heikel gekennzeichneten Knopf. Ohne `expected` (ältere Clients) gilt wie bisher «wer zuletzt
speichert».

Matrixzellen gehen einzeln an den Server; er führt sie unter Zeilensperre in den aktuellen Stand ein.
Wurde die Spalte inzwischen entfernt (`matrix_structure_changed`), lädt der Editor den Block neu.
Spalten anlegen oder entfernen bleibt eine Speicherung des ganzen Blocks.

## Grenzen und Kennzahlen

- Höchstens 10 Sockets je Konto, 20 Nachrichten je Sekunde und Verbindung (Token-Bucket).
- Schliesscodes: 1012 Neustart bzw. Pub/Sub neu verbunden (Client verbindet neu und gleicht ab),
  1013 «später erneut».
- Zähler (Sockets, Nachrichten, Ablehnungen, Publish-Fehler) stehen in `runtime_metrics`,
  Publish-Fehler zusätzlich im Fehlerprotokoll.

## Rückwärtskompatibilität

Offene Tabs mit altem Client bekommen während eines Deploys weiter alle Änderungen, weil der Server
im bisherigen Format sendet. Neue Felder (`revision`, `origin_connection_id`) und neue
Nachrichtentypen ignorieren sie. Ein neuer Client an einem alten Server arbeitet ohne
Revisionsvergleich wie bisher.

## Bekannte Grenzen

- Der Ausgangswert für Pendenzen (Desktop und Mobil) und Traktandentitel ist der zuletzt im Editor
  bekannte Stand. Kam
  die fremde Änderung schon live an, während die eigene Eingabe noch offen war, wird sie nicht als
  Konflikt erkannt. Matrixzellen, Anliegen und Termine merken sich den Stand beim ersten Tastendruck.
- Termine haben keine Revision des Protokolls; sie kommen über den Hinweis mit ID, nicht über das
  Nachladen.
