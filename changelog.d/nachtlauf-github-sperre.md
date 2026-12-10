---
rubrik: Geändert
---
- **Betrieb: Abhängigkeiten über Dependabot, Release-Sperre.** Dependabot liefert Version- und Sicherheitsupdates gruppiert; Patch- und Sicherheitsupdates werden bei grüner CI automatisch gemergt, Minor/Major bleiben offen. Neue Abhängigkeiten mit bekannter Schwachstelle lassen den PR rot werden (Dependency Review), ein wöchentlicher Scan (pip-audit, npm audit, Trivy) meldet Funde als Code-Scanning-Alert. Ein Release-Check sammelt offene Nachtlauf-PRs, Sicherheitswarnungen und Register-Einträge und sperrt bei kritisch/hoch oder unentschiedenem mittel/tief (RUNBOOK Abschnitt 49). Kein Einfluss auf die Anwendung.
