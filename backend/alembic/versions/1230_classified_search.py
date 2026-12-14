"""Klassifizierung - Fotosuche ohne vertrauliche Kontexte (hocX 1.16, Paket K7)

Der Suchtext eines Fotos (``photo_search_doc``, ``hocx_photo_search_refresh``) enthält die
Bezeichnungen aller Zusammenhänge, in denen es steht: Protokoll (Nummer, Titel, Blocktitel),
Protokoll-Export, Word-Import eines Protokolls, Abgabe-Auftrag (Titel, Element), Album (Name), Termin. Ein Foto, das selbst
sichtbar ist (z. B. in der Galerie), aber auch in einem vertraulichen Protokoll, Auftrag oder Album
steht, wäre so über den vertraulichen Titel auffindbar - die Suche verriete ihn (Orakel).

Wie K6 für Termine (1220): Bezeichnungen aus Protokollen, Aufträgen und Alben kommen nur bis
«intern» in den Suchtext. Die Trigger auf ``protocol``, ``submission_assignment`` und
``photo_album`` frischen die Fotos auch bei einem Stufenwechsel auf. Bestand: Fotos in Kontexten ab
«vertraulich» werden einmal neu aufgebaut (vor 1.15 gab es keine).

Nebenwirkung (bewusst, wie K6): auch wer «vertraulich» sehen darf, findet Fotos nicht mehr über
vertrauliche Titel - der Suchtext ist einer je Foto, nicht je Person.

Revision ID: 1230_classified_search
Revises: 1220_event_classification
Create Date: 2026-12-13
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "1230_classified_search"
down_revision = "1220_event_classification"
branch_labels = None
depends_on = None

# Stufe «intern» (permissions/catalog.json, classification.channels.mail/share)
MAX_LEVEL = 1


def _level(alias: str) -> str:
    return f" AND GREATEST({alias}.classification, {alias}.classification_min) <= {MAX_LEVEL}"


# Anker im Suchtext-Aufbau (Stand 1220) → Einschränkung auf «intern»
_JOINS = (
    # Galeriefoto aus einer Abgabe: Titel des Auftrags
    ("ON sa.id = gi.submission_assignment_id AND sa.tenant_id = gi.tenant_id", _level("sa")),
    # Protokollbild: Nummer, Titel, Blocktitel
    ("JOIN protocol p ON p.id = pe.protocol_id AND p.tenant_id = sf.tenant_id", _level("p")),
    # Abgabe-Datei: Auftrag, Termin, Element
    ("JOIN submission_assignment sa ON sa.id = up.assignment_id AND sa.tenant_id = sf.tenant_id", _level("sa")),
    # Protokoll-Export
    ("JOIN protocol p ON p.id = d.protocol_id", _level("p")),
    # Alben
    ("JOIN photo_album a ON a.id = ai.album_id AND a.tenant_id = sf.tenant_id", _level("a")),
    # Word-Import zu einem Protokoll (Dateiname des Imports)
    (
        "WHERE w.stored_file_id = sf.id AND w.tenant_id = sf.tenant_id",
        " AND NOT EXISTS (SELECT 1 FROM protocol wp WHERE wp.id = w.protocol_id"
        f" AND GREATEST(wp.classification, wp.classification_min) > {MAX_LEVEL})",
    ),
)
# Bezeichnung des Abgabe-Elements am Galeriefoto nur, wenn Auftrag und Termin bis «intern» liegen
_GALLERY_LABEL_OLD = "concat_ws(' ', e.title, sa.title, gi.submission_element_label, cc.name)"
_GALLERY_LABEL_NEW = (
    "concat_ws(' ', e.title, sa.title, "
    "CASE WHEN (gi.submission_assignment_id IS NULL OR sa.id IS NOT NULL) AND (gi.event_id IS NULL OR e.id IS NOT NULL) "
    "THEN gi.submission_element_label END, cc.name)"
)

# Trigger: auch ein Stufenwechsel ändert den Suchtext
_TRIGGER_CHANGES = {
    "protocol": (
        "(n.protocol_number, n.title, n.protocol_date) IS DISTINCT FROM (o.protocol_number, o.title, o.protocol_date)",
        "(n.protocol_number, n.title, n.protocol_date, n.classification, n.classification_min) "
        "IS DISTINCT FROM (o.protocol_number, o.title, o.protocol_date, o.classification, o.classification_min)",
    ),
    "submission_assignment": (
        "WHERE n.title IS DISTINCT FROM o.title",
        "WHERE (n.title, n.classification, n.classification_min) IS DISTINCT FROM (o.title, o.classification, o.classification_min)",
    ),
    "photo_album": (
        "AND o.name IS DISTINCT FROM n.name",
        "AND (o.name, o.classification, o.classification_min) IS DISTINCT FROM (n.name, n.classification, n.classification_min)",
    ),
}

# Bestand: Fotos in Kontexten ab «vertraulich» (feste SQL ohne Werte)
_AFFECTED = f"""
SELECT public.hocx_photo_search_refresh(ARRAY(
    SELECT pi.stored_file_id FROM protocol_image pi
      JOIN protocol_element_block b ON b.id = pi.protocol_element_block_id
      JOIN protocol_element pe ON pe.id = b.protocol_element_id
      JOIN protocol p ON p.id = pe.protocol_id
     WHERE GREATEST(p.classification, p.classification_min) > {MAX_LEVEL}
    UNION
    SELECT df.stored_file_id FROM document_file df
      JOIN document_version dv ON dv.id = df.document_version_id
      JOIN document d ON d.id = dv.document_id
      JOIN protocol p ON p.id = d.protocol_id
     WHERE df.role = 'original' AND GREATEST(p.classification, p.classification_min) > {MAX_LEVEL}
    UNION
    SELECT w.stored_file_id FROM word_import_document w
      JOIN protocol p ON p.id = w.protocol_id
     WHERE GREATEST(p.classification, p.classification_min) > {MAX_LEVEL}
    UNION
    SELECT gi.stored_file_id FROM gallery_image gi
      JOIN submission_assignment sa ON sa.id = gi.submission_assignment_id
     WHERE GREATEST(sa.classification, sa.classification_min) > {MAX_LEVEL}
    UNION
    SELECT f.stored_file_id FROM submission_upload_file f
      JOIN submission_upload up ON up.id = f.upload_id
      JOIN submission_assignment sa ON sa.id = up.assignment_id
     WHERE GREATEST(sa.classification, sa.classification_min) > {MAX_LEVEL}
    UNION
    SELECT sf.id FROM photo_album_item ai
      JOIN photo_album a ON a.id = ai.album_id
      JOIN stored_file sf ON sf.public_id = ai.file_id
     WHERE GREATEST(a.classification, a.classification_min) > {MAX_LEVEL}
))
"""


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv bzw. stehen in der Kette davor)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise RuntimeError(f"Suchfunktion unerwartet: Anker fehlt oder mehrfach ({old})")
    return source.replace(old, new)


def _refresh_sql(*, restricted: bool) -> str:
    sql = _load("1220_event_classification.py")._refresh_sql(restricted=True)
    if not restricted:
        return sql
    for anchor, condition in _JOINS:
        sql = _replace_once(sql, anchor, anchor + condition)
    return _replace_once(sql, _GALLERY_LABEL_OLD, _GALLERY_LABEL_NEW)


def _trigger_sql(table: str, *, with_level: bool) -> str:
    m0204 = _load("0204_photo_search.py")
    events = dict(m0204.TRIGGERS[table])
    if with_level:
        old, new = _TRIGGER_CHANGES[table]
        if events["UPDATE"].count(old) != 1:
            raise RuntimeError(f"Trigger-Abfrage auf {table} unerwartet")
        events["UPDATE"] = events["UPDATE"].replace(old, new)
        if table == "protocol":
            # Word-Importe des Protokolls (Suchtext enthält den Dateinamen des Imports)
            events["UPDATE"] += " UNION SELECT w.stored_file_id FROM changed c JOIN word_import_document w ON w.protocol_id = c.id"
    return m0204._trigger_function_sql(table, events)


def upgrade() -> None:
    op.execute(_refresh_sql(restricted=True))
    for table in _TRIGGER_CHANGES:
        op.execute(_trigger_sql(table, with_level=True))
    op.execute(_AFFECTED)


def downgrade() -> None:
    for table in _TRIGGER_CHANGES:
        op.execute(_trigger_sql(table, with_level=False))
    op.execute(_refresh_sql(restricted=False))
