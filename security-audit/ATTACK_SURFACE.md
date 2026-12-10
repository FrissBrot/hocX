# ATTACK_SURFACE (Grobbild)

Stand: 1.14 (gekürzt am 2026-12-10). Öffentlich steht hier nur das Grobbild der Eintrittspunkte und
ihrer Schutzschichten. Die detaillierte Fassung (Dienste, Netze, eingehängte Secrets, Einzelrouten)
führt der Betreiber privat; offene Feststellungen stehen allgemein in [`REGISTER.md`](REGISTER.md).
Akteure, Rollen und Vertrauensgrenzen: `SECURITY_MODEL.md`.

> **Bei jedem x.y.0 prüfen:** Kommt ein neuer Eintrittspunkt dazu (neue Domain, neuer öffentlicher
> Link-Typ, neuer Dienst mit eigenem Eingang)? Dann hier eine Zeile ergänzen - ohne Ports, Hosts,
> Secrets oder Code-Stellen. Die vollständige Route-zu-Recht-Zuordnung ist generiert:
> `permissions/route-map.json`.

## Eingänge

| Eingang | Wer | Schutz (Grobbild) |
|---|---|---|
| Hauptanwendung (Web und API) | Internet | nur HTTPS, Sicherheits-Header, Anfragebegrenzung, Anmeldung mit Rollen- und Rechteprüfung je Route, Datenbankregeln je Organisation |
| Öffentliche Links (Freigaben, Kalender-Abo, persönliche Abgabe-Links, Konto-Links) | Internet, mit Link | Token je Link, Ablauf und Widerruf in den Einstellungen der Organisation |
| Abgabebox | Internet, mit Link | eigener Dienst und eigene Datenbankrolle, Captcha, Upload-Prüfung und Virenprüfung |
| Kalender (CalDAV) | Geräte der Personen | eigenes Gerätepasswort je Gerät, widerrufbar |
| Claude-Verbindung | freiwillig, je Organisation | OAuth mit Zustimmung der Person, eigene Rechte, widerrufbar |
| Domains der Organisationen | Internet | Zertifikat je Domain, Anmeldung über die Hauptanwendung |
| Plattform-Verwaltung | nur über privaten Tunnel | eigener Zugang, Passwort und Passkey, Bestätigung je Aktion, Audit-Log |
| Zusammenarbeit in Protokollen (WebSocket) | angemeldete Personen | Sitzung wie die API, Herkunftsprüfung, laufende Neuprüfung |

## Verarbeitung nicht vertrauenswürdiger Eingaben

Hochgeladene Dateien, Bilder, Videos und Dokumente werden geprüft (Format am Inhalt, Grösse,
Virenprüfung) und in getrennten Diensten mit eingeschränkten Rechten verarbeitet. Importe und
Verbindungen zu Drittsystemen laufen nur zu festgelegten Zielen.

## Lieferkette und Betrieb

Pflichtprüfungen vor jeder Zusammenführung, signierte Releases mit Stückliste, Prüfung der
Signatur beim Deploy, verschlüsselte Sicherungen. Einzelheiten: Sicherheitsseite der Website und
`RUNBOOK.md`.
