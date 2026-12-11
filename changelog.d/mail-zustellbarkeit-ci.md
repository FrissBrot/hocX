---
rubrik: Neu
---
- **Mails von hocX besser zustellbar.** Absender «*Organisation* via hocX», Antworten gehen an eine echte Kontaktadresse statt an noreply, die Fusszeile nennt den Grund der Mail und verlinkt die Benachrichtigungs-Einstellungen (alle Sprachen). Das Logo der Organisation wird per fester Adresse geladen statt eingebettet – Gmail zeigt keinen Anhang «noname» mehr.
- **Prüfung «Mail-Domain» im Systemmonitor.** Täglich werden die öffentlichen DNS-Einträge der Absender-Domain geprüft (SPF, DKIM, DMARC samt Stufe, CAA; MTA-STS und TLS-RPT als Hinweis); Abweichungen erscheinen unter System und als Alarm (RUNBOOK 40).
- **CI:** Semgrep lädt begründet markierte Funde (`nosemgrep`) nicht mehr als neue Warnungen hoch; CodeQL läuft als eigener Workflow mit einer eng begründeten Ausnahme (HIBP-Prüfung, RUNBOOK 49 – Umstellung in den Repo-Einstellungen nötig).
