"""Klassifizierung - vertrauliche Termine nie über Connector und Abgabebox (hocX 1.16, Paket K6)

Mit K6 lässt sich die Stufe eines Termins setzen (``event.classification``, Spalten aus 1020).
Zwei Laufzeitrollen lesen ``event`` ausserhalb der App:

- ``hocx_connector`` (Claude-Connector, Kanal connector, höchstens «intern»): filtert selbst
  (``Principal.clearance``, ``emit``); diese RESTRICTIVE-Policy hält die Grenze auch bei einem
  vergessenen Filter (Plan 2.6, «Option Härtung»).
- ``hocx_abgabebox`` (Abgabebox-Links, Kanal share, höchstens «intern»): zeigt Termintitel als
  Abgabe-Elemente. Vertrauliche Termine erscheinen dort nicht mehr; ``event_cycle`` prüft über
  ``event`` (0133) und folgt automatisch.

Nur SELECT (beide Rollen schreiben ``event`` nicht). Keine Datenänderung (Bestand bleibt «intern»,
Spalten-Default aus 1020).

Revision ID: 1220_event_classification
Revises: 1200_event_attendance
Create Date: 2026-12-13
"""

from alembic import op

revision = "1220_event_classification"
down_revision = "1200_event_attendance"
branch_labels = None
depends_on = None

# Stufe «intern» (permissions/catalog.json, classification.channels.connector/share)
MAX_LEVEL = 1
POLICIES = {
    "hocx_connector": "event_classification_connector",
    "hocx_abgabebox": "event_classification_abgabebox",
}


def upgrade() -> None:
    for role, policy in POLICIES.items():
        op.execute(
            f"CREATE POLICY {policy} ON public.event AS RESTRICTIVE FOR SELECT TO {role} "  # sql-ok: feste Bezeichner
            f"USING (GREATEST(classification, classification_min) <= {MAX_LEVEL})"
        )


def downgrade() -> None:
    for policy in POLICIES.values():
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.event")  # sql-ok: feste Bezeichner
