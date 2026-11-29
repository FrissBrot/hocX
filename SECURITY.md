# Sicherheitsrichtlinie / Security Policy

*English version below.*

## Schwachstelle melden

Bitte melde Sicherheitslücken **vertraulich** über das GitHub-Formular
«Private vulnerability reporting»:

**[Schwachstelle melden](https://github.com/FrissBrot/hocX/security/advisories/new)**
(Reiter «Security» des Repositorys › «Report a vulnerability»).

Bitte **kein öffentliches Issue, keinen Pull Request und keine Diskussion** mit Details zu einer
Lücke eröffnen. Ist das Formular nicht erreichbar, eröffne ein Issue nur mit dem Hinweis, dass du
eine Sicherheitslücke vertraulich melden möchtest – ohne technische Details –, damit wir einen
vertraulichen Weg vereinbaren können.

Hilfreich in einer Meldung:

- betroffene Komponente und Version (oder Commit),
- Beschreibung und mögliche Auswirkung (z. B. Zugriff auf Daten eines anderen Vereins),
- Schritte zum Nachvollziehen bzw. ein Proof of Concept,
- ob und wo die Lücke schon anderweitig bekannt ist.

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
Do not open public issues, pull requests or discussions containing details. If the form is not
available, open an issue that only says you would like to report a vulnerability privately, without
technical details.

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
