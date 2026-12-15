"""Abschluss-Check für Protokolle (hocX 1.18, Konzept 2026-12-15, Bauaufträge D1/D2).

- ``rules``: Regelkatalog (Codes, Gruppe, Modus ab Werk, Schwellen)
- ``text_rules``: Stufe 1, Textregeln Deutsch, rein lokal und ohne Datenbank (Messtest gegen den Korpus)
- ``service``: Prüfung eines Protokolls (Datenprüfungen + Textregeln), Vorschlagsformat ``model.Finding``
- ``store``: Entscheide je Protokoll, Zähler ohne Inhalt, Modus je Regel (Migration 1690)
- ``review``: täglicher Job ``close_check_rule_review`` (Selbstkorrektur)
"""
