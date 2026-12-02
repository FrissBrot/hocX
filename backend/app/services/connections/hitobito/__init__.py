"""Mitglieder aus hitobito (MiData/Pfadi, Jubla, Cevi) lesend abgleichen (Plan 2026-11-29, hocX 1.11).

Schichten (docs-site/docs/technik/externe-quellen.md, Abschnitt hitobito):

- ``instances``: feste Instanzen (Entscheid E2a) plus ``HITOBITO_EXTRA_HOSTS`` und je Verband ein
  Profil (Ebenentyp, Rollenkategorien, nie gezählte Rollen) - Plan Abschnitt 13.5.
- ``api``: JSON:API-Abruf mit Service-Token im Header ``X-Token`` (nie in der URL), feste Pfade,
  Sparse Fieldsets, ``links.next`` nur auf demselben Host und Pfad, Parser mit Allowlist: alles
  ausser Vorname, Nachname, E-Mail und den Rollendaten wird verworfen, bevor etwas gespeichert
  oder geloggt wird.
- ``people``: Zuordnung, Vorschau, Abgleich (Feldhoheit, Konflikte, Austritte), Einrichten, Trennen.
- ``fake``: nachgebaute hitobito-Instanz für Tests und den E2E-Stack (``CONNECTIONS_FAKE_PROVIDERS``).
"""
