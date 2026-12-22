---
rubrik: Neu
---
- **Texterkennung für alle Uploads und Suche im Dateiinhalt.** Die globale Suche (Ctrl+K / ⌘K) hat die Gruppe «Im Dateiinhalt» mit kurzem Auszug: Text aus PDF-, Office- und Textdateien sowie erkannter Text in gescannten PDFs und neu auch in Bildern (JPG, PNG, WebP, HEIC) aus Dateien und Abgaben. Präfixsuche, alle Wörter müssen vorkommen, nur Dateien, die die Person öffnen darf. Die Erkennung läuft lokal (Tesseract im abgeschotteten Dokumentdienst), im Hintergrund und blockiert den Upload nicht; Fotos der Galerie werden nicht ausgelesen. Den Bestand liest hocX nach dem Update automatisch und gedrosselt nach (neue Uploads zuerst). Der Assistent bzw. Claude-Connector sieht bei Treffern von `file_text_search`, ob der Text aus der Texterkennung stammt.
