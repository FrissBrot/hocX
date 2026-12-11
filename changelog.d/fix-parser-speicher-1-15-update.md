---
rubrik: Wichtig beim Update
---
- **`parser-worker`: Speicherlimit 1536 MB statt 768 MB.** Das grösste zulässige Bild braucht in einem Kindprozess bis rund 850 MB. Im Leerlauf bleibt der Dienst klein (Kindprozesse starten bei Bedarf). Wer das Limit in einem eigenen Override kleiner setzt, bekommt automatisch weniger gleichzeitige Plätze; sehr grosse Bilder werden dann als «zu gross» abgelehnt statt den Dienst zu beenden. Keine neue Einstellung in der `.env`, `scripts/deploy.sh` übernimmt die Änderung.
