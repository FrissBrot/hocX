"""Klassifizierung am Protokoll (hocX 1.15, Paket K3)

Stufe am Protokoll: ``protocol.classification`` (gewählt) und ``classification_min`` (Mindeststufe
aus dem Inhalt) gibt es seit 1020. Neu:

- ``protocol.classification_content``: Stufe, die der Inhalt verlangt, OHNE Ausnahme der
  Organisation/Vorlage (Bussen bzw. Personaldaten -> 2). Festgehalten beim Abschliessen; Grundlage
  der Übersicht «Klassifizierungs-Abweichungen» (Inhalt höher als das Protokoll).
- ``protocol.classification_auto``: die Mindeststufe aus dem Inhalt wird beim Abschliessen
  angewendet. Bestand ``false`` (Spalte mit konstantem Default, kein Rewrite), neue Protokolle
  ``true`` (Default danach umgestellt). So bleiben bestehende Protokolle «intern» (Entscheid: keine
  Sichtänderung beim Update), ihre Abweichung erscheint aber in der Übersicht.
- Funktion ``hocx_protocol_content_reasons(protocol_id)``: warum der Inhalt «vertraulich» verlangt
  (``fines``: Bussenliste bzw. Anwesenheits-/Pendenzenbussen, nur mit eingeschaltetem
  Bussen-System; ``personnel``: Ein-/Austritte). Eine Quelle für Backfill und App
  (``app/services/protocol_classification.py``).

Backfill: ``classification_content`` für alle Protokolle aus der Funktion (nur Spalten des
Protokolls, ohne Sichtänderung, weil ``classification_min`` unverändert bleibt).

Revision ID: 1100_protocol_classification
Revises: 1090_passkey_reset_paths
Create Date: 2026-12-11
"""

from alembic import op

revision = "1100_protocol_classification"
down_revision = "1090_passkey_reset_paths"
branch_labels = None
depends_on = None

# Elementtypen, deren Inhalt «vertraulich» verlangt - wie
# app/services/protocol_classification.CONTENT_ELEMENT_TYPES (Test vergleicht beides).
REASONS_FUNCTION = """
    CREATE OR REPLACE FUNCTION public.hocx_protocol_content_reasons(p_protocol_id bigint) RETURNS text[]
        LANGUAGE sql
        STABLE
        SET search_path = public
    AS $$
        WITH p AS (
            SELECT pr.id, t.fines_enabled
              FROM protocol pr
              JOIN tenant t ON t.id = pr.tenant_id
             WHERE pr.id = p_protocol_id
        ),
        blocks AS (
            SELECT DISTINCT et.code
              FROM protocol_element pe
              JOIN protocol_element_block b ON b.protocol_element_id = pe.id
              JOIN element_type et ON et.id = b.element_type_id
             WHERE pe.protocol_id = p_protocol_id AND et.code IN ('fine_list', 'entry_exit')
        )
        SELECT array_remove(ARRAY[
            CASE WHEN (SELECT fines_enabled FROM p) AND (
                    EXISTS (SELECT 1 FROM blocks WHERE code = 'fine_list')
                 OR EXISTS (SELECT 1 FROM attendance_fine f WHERE f.protocol_id = p_protocol_id AND f.status <> 'deleted')
                 OR EXISTS (
                        SELECT 1
                          FROM todo_fine tf
                          JOIN protocol_todo td ON td.id = tf.protocol_todo_id
                          JOIN protocol_element_block b ON b.id = td.protocol_element_block_id
                          JOIN protocol_element pe ON pe.id = b.protocol_element_id
                         WHERE pe.protocol_id = p_protocol_id AND tf.status <> 'deleted'
                    )
                 ) THEN 'fines' END,
            CASE WHEN EXISTS (SELECT 1 FROM blocks WHERE code = 'entry_exit') THEN 'personnel' END
        ], NULL)
          FROM p
    $$
"""


def upgrade() -> None:
    # 1. Schema (konstante Defaults: reine Katalogänderung); Daten erst danach
    op.execute(
        "ALTER TABLE public.protocol "
        "ADD COLUMN classification_content smallint NOT NULL DEFAULT 0, "
        "ADD COLUMN classification_auto boolean NOT NULL DEFAULT false, "
        "ADD CONSTRAINT ck_protocol_classification_content CHECK (classification_content BETWEEN 0 AND 2)"
    )
    # Bestand bleibt false (keine Mindeststufe), neue Protokolle wenden sie beim Abschluss an
    op.execute("ALTER TABLE public.protocol ALTER COLUMN classification_auto SET DEFAULT true")
    op.execute(REASONS_FUNCTION)
    op.execute("GRANT EXECUTE ON FUNCTION public.hocx_protocol_content_reasons(bigint) TO PUBLIC")

    # 2. Bestand: Inhaltsstufe festhalten (nur für die Abweichungs-Übersicht)
    op.execute(
        "UPDATE public.protocol SET classification_content = 2 "
        "WHERE cardinality(public.hocx_protocol_content_reasons(id)) > 0"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.hocx_protocol_content_reasons(bigint)")
    op.execute(
        "ALTER TABLE public.protocol DROP CONSTRAINT IF EXISTS ck_protocol_classification_content, "
        "DROP COLUMN IF EXISTS classification_content, DROP COLUMN IF EXISTS classification_auto"
    )
