# Sicherheitsrichtlinie / Security Policy

*English version below.*

## Schwachstelle melden

Bitte melde Sicherheitslücken **vertraulich** über das GitHub-Formular
«Private vulnerability reporting»:

**[Schwachstelle melden](https://github.com/FrissBrot/hocX/security/advisories/new)**
(Reiter «Security» des Repositorys › «Report a vulnerability»).

Das ist der einzige Meldeweg. Bitte **keine öffentlichen Issues für Sicherheitslücken** – auch
keine Pull Requests oder Diskussionen mit Details zu einer Lücke.

Hilfreich in einer Meldung:

- betroffene Komponente und Version (oder Commit),
- Beschreibung und mögliche Auswirkung (z. B. Zugriff auf Daten eines anderen Vereins),
- Schritte zum Nachvollziehen bzw. ein Proof of Concept,
- ob und wo die Lücke schon anderweitig bekannt ist.

## Überblick für Kundinnen, Kunden und ihre IT

Die Sicherheitsseite der hocX-Website (Pfad `/security`) fasst zusammen, wie hocX Konten,
Organisationen und Daten schützt und wo die Grenzen liegen. Jede Aussage dort ist mit einer
Fundstelle belegt: [`website/content/security-claims.json`](website/content/security-claims.json)
(geprüft von `scripts/check-security-claims.py` in der CI). Maschinenlesbar nennt
`/.well-known/security.txt` (RFC 9116) denselben Meldeweg.

## Unterstützte Versionen

Sicherheitskorrekturen erscheinen als Patch-Release der **jeweils neuesten Minor-Version**
(siehe [CHANGELOG.md](CHANGELOG.md)). Ältere Versionen erhalten keine Korrekturen; bitte auf die
neueste Version aktualisieren.

| Version | Sicherheitskorrekturen |
|---|---|
| neueste Minor-Version (oberster Eintrag im CHANGELOG) | ja |
| ältere Versionen | nein |

## Umfang

Im Umfang ist der Code in diesem Repository: Backend und Frontend (inkl. Plattform-Admin),
Abgabebox, Worker, Dokumentation sowie die mitgelieferten Compose-Dateien und Deploy-Skripte.
Besonders interessiert uns alles, was die Trennung der Mandanten (Vereine), die Anmeldung,
öffentliche Links oder Uploads betrifft.

Nicht im Umfang:

- Konfigurationsfehler einzelner selbst betriebener Installationen,
- Lücken in Drittsoftware ohne konkrete Auswirkung auf hocX (bitte direkt beim Hersteller melden),
- Denial of Service durch reine Last, Spam, Social Engineering, physische Angriffe,
- Befunde automatischer Scanner ohne nachvollziehbare Auswirkung.

Bitte teste nur gegen eine **eigene Installation** (z. B. den lokalen Entwicklungs- oder E2E-Stack,
siehe [README.md](README.md), «Lokale Entwicklung»), nie gegen Instanzen Dritter, und greife nicht auf fremde Daten zu.

## Ablauf

hocX wird von einem kleinen Team betreut. Wir bemühen uns, den Eingang einer Meldung **innerhalb
von etwa einer Woche** zu bestätigen und dich über den Stand der Behebung auf dem Laufenden zu
halten. Das ist eine Absicht, keine zugesicherte Frist. Nach der Behebung veröffentlichen wir eine
Sicherheitsmeldung (GitHub Security Advisory) und nennen dich auf Wunsch als Finder:in.

---

## Reporting a vulnerability (English)

Please report security issues **privately** via GitHub's «Private vulnerability reporting»:
**[Report a vulnerability](https://github.com/FrissBrot/hocX/security/advisories/new)**.
This is the only reporting channel. Please do not open public issues for security vulnerabilities,
and no pull requests or discussions containing details.

**Overview:** the security page of the hocX website (path `/security`) summarises how hocX protects
accounts, organisations and data, with evidence for every statement in
[`website/content/security-claims.json`](website/content/security-claims.json).
`/.well-known/security.txt` (RFC 9116) names the same reporting channel.

**Supported versions:** security fixes are released as patch releases of the latest minor version
only.

**Scope:** the code in this repository (backend, frontend, platform admin, Abgabebox, workers,
documentation, compose files and deploy scripts). Out of scope: misconfiguration of individual
self-hosted installations, third-party issues without impact on hocX, volumetric DoS, spam, social
engineering, and scanner output without demonstrated impact. Only test against your own
installation, never against third-party instances or data.

**Process:** hocX is maintained by a small team. We aim to acknowledge reports within about one
week and to keep you informed; this is a goal, not a guaranteed deadline. Fixed issues are
published as GitHub Security Advisories, crediting the reporter on request.
