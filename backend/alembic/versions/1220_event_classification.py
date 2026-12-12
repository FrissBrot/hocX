"""Klassifizierung - vertrauliche Termine nie über Connector und Abgabebox (hocX 1.16, Paket K6)

Mit K6 lässt sich die Stufe eines Termins setzen (``event.classification``, Spalten aus 1020).
Zwei Laufzeitrollen lesen ``event`` ausserhalb der App:

- ``hocx_connector`` (Claude-Connector, Kanal connector, höchstens «intern»): filtert selbst
  (``Principal.clearance``, ``emit``); diese RESTRICTIVE-Policy hält die Grenze auch bei einem
  vergessenen Filter (Plan 2.6, «Option Härtung»).
- ``hocx_abgabebox`` (Abgabebox-Links, Kanal share, höchstens «intern»): zeigt Termintitel als
  Abgabe-Elemente. Vertrauliche Termine erscheinen dort nicht mehr; ``event_cycle`` prüft über
  ``event`` (0133) und folgt automatisch.

Nur SELECT (beide Rollen schreiben ``event`` nicht).

Fotosuche (Security-Review K6): ``hocx_photo_search_refresh`` (Stand 0300) schreibt Termintitel in
den Suchtext der Fotos (``photo_search_doc.ctx_text``). Titel vertraulicher Termine kommen nicht mehr
hinein (Join nur bis «intern»), und der Trigger auf ``event`` frischt die Fotos auch bei einem
Stufenwechsel auf. Keine Datenänderung (Bestand bleibt «intern», Spalten-Default aus 1020; es gibt
vor dieser Version keine vertraulichen Termine im Suchtext).

Revision ID: 1220_event_classification
Revises: 1200_event_attendance
Create Date: 2026-12-13
"""

import importlib.util
from pathlib import Path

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


# Anker im Suchtext-Aufbau (0204, unverändert durch 0217/0260/0300): Join auf den Termin eines
# Galeriefotos bzw. einer Abgabe-Datei
_JOINS = (
    "LEFT JOIN event e ON e.id = gi.event_id AND e.tenant_id = gi.tenant_id",
    "LEFT JOIN event e ON e.id = up.event_id AND e.tenant_id = sa.tenant_id",
)
_LEVEL = f" AND GREATEST(e.classification, e.classification_min) <= {MAX_LEVEL}"
_EVENT_CHANGED_OLD = "(n.title, n.event_date, n.event_end_date) IS DISTINCT FROM (o.title, o.event_date, o.event_end_date)"
_EVENT_CHANGED_NEW = (
    "(n.title, n.event_date, n.event_end_date, n.classification, n.classification_min) "
    "IS DISTINCT FROM (o.title, o.event_date, o.event_end_date, o.classification, o.classification_min)"
)


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv, ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _refresh_sql(*, restricted: bool) -> str:
    original = _load("0300_connections_time_markers.py")._patched_refresh_sql()
    if not restricted:
        return original
    for join in _JOINS:
        if original.count(join) != 1:
            raise RuntimeError(f"Suchfunktion unerwartet: Anker fehlt ({join})")
        original = original.replace(join, join + _LEVEL)
    return original


def _event_trigger_sql(*, with_level: bool) -> str:
    m0204 = _load("0204_photo_search.py")
    events = dict(m0204.TRIGGERS["event"])
    if with_level:
        if events["UPDATE"].count(_EVENT_CHANGED_OLD) != 1:
            raise RuntimeError("Trigger-Abfrage auf event unerwartet")
        events["UPDATE"] = events["UPDATE"].replace(_EVENT_CHANGED_OLD, _EVENT_CHANGED_NEW)
    return m0204._trigger_function_sql("event", events)


def upgrade() -> None:
    op.execute(_refresh_sql(restricted=True))
    op.execute(_event_trigger_sql(with_level=True))
    for role, policy in POLICIES.items():
        op.execute(
            f"CREATE POLICY {policy} ON public.event AS RESTRICTIVE FOR SELECT TO {role} "  # sql-ok: feste Bezeichner
            f"USING (GREATEST(classification, classification_min) <= {MAX_LEVEL})"
        )


def downgrade() -> None:
    for policy in POLICIES.values():
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.event")  # sql-ok: feste Bezeichner
    op.execute(_event_trigger_sql(with_level=False))
    op.execute(_refresh_sql(restricted=False))
