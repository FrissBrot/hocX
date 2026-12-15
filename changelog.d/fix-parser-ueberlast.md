---
rubrik: Behoben
---
- **Bildverarbeitung unter Last.** Bei vielen gleichzeitigen Bildaufträgen lehnte der Bilddienst Anfragen mit «zu viele Verbindungen» ab. Aufträge warten jetzt kurz in einer Warteschlange, jeder Dienst schickt nur wenige gleichzeitig und versucht es bei Auslastung nach kurzen Pausen erneut. Ein Ausfall erscheint im Fehlerprotokoll nur noch einmal je Viertelstunde statt aus jedem Dienst einzeln, und gescheiterte Foto-Analyseaufträge einer Organisation werden je Fehlerart zu einem Eintrag zusammengefasst.
