"""Lesekreise aus Matrizen (1.17, Paket L4).

Eine Kreis-Quelle (``circle_source``, 1160) kann neu auch eine **Personen-Zeile eines Matrix-Blocks**
einer Sitzungsvorlage sein. Massgebend ist das jüngste abgeschlossene Protokoll der Vorlage; die
Mitglieder bleiben materialisiert in ``circle_member`` (``source_id``) wie bei Listen. Regeln:
``services/circle_source_matrix.py``.

Schema:

- ``circle_source.kind`` zusätzlich ``matrix_row`` (ein Kreis ← Zeile, alle Spalten oder eine
  bestimmte) und ``matrix_columns`` (je Spalte ein Kreis).
- Anker: ``template_element_id`` (Traktandum der Vorlage) + ``matrix_block_key`` (ID des Blocks in
  der Element-Definition, stabil über Speichern/Kopieren) + ``matrix_row_id`` (+ optional
  ``matrix_column_id``). ``template_element_block`` ist nur noch Altbestand (neue Protokollblöcke
  verweisen nicht darauf) und taugt nicht als Anker. Fremdschlüssel auf ``template_element`` mit
  ON DELETE SET NULL: fällt das Traktandum weg (z. B. mit der Vorlage), bleibt die Quelle als
  «Quelle fehlt» stehen, die Kreise behalten ihre letzten Mitglieder (nie stilles Leeren, nie
  weiter). Die Oberfläche sperrt das Löschen vorher mit 409. ``template_element`` hat keine
  ``tenant_id``: der Dienst prüft über die Vorlage.
- ``source_protocol_id``: Protokoll, dessen Stand gilt; ``pending_protocol_id``: zurückgehaltener
  Abgleich (mehr als 10 Neue oder Selbsteintrag beim Abschluss) bis zur Übernahme durch
  Kreis-Verwaltende. Beide ON DELETE SET NULL; Mandant prüft der Dienst.
- ``circle.source_key``: Spalten-ID bei ``matrix_columns`` (Gegenstück zu ``source_entry_id``),
  eindeutig je Quelle.

Kein neues Recht, kein neues GRANT (der Connector liest weiter ``circle``/``circle_member``).
Bestand: keine Datenänderung. Rückbau: Matrix-Quellen samt abgeleiteten Zeilen entfernen (die
Kreise bleiben als gewöhnliche Kreise mit den von Hand gesetzten Mitgliedern), Spalten und CHECKs
zurück.

Revision ID: 1420_circle_source_matrix
Revises: 1430_publication_context_guard
Create Date: 2026-12-14
"""

from __future__ import annotations

from alembic import op

revision = "1420_circle_source_matrix"
down_revision = "1430_publication_context_guard"
branch_labels = None
depends_on = None

_OLD_COLUMNS_CHECK = (
    "(list_definition_id IS NOT NULL AND person_column_id IS NOT NULL"
    " AND (kind <> 'list_entries' OR label_column_id IS NOT NULL))"
    " OR (list_definition_id IS NULL AND person_column_id IS NULL AND label_column_id IS NULL AND filter_column_id IS NULL)"
)


def upgrade() -> None:
    op.execute("ALTER TABLE circle_source ADD COLUMN template_element_id bigint REFERENCES template_element(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE circle_source ADD COLUMN matrix_block_key text")
    op.execute("ALTER TABLE circle_source ADD COLUMN matrix_row_id text")
    op.execute("ALTER TABLE circle_source ADD COLUMN matrix_column_id text")
    op.execute("ALTER TABLE circle_source ADD COLUMN source_protocol_id bigint REFERENCES protocol(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE circle_source ADD COLUMN pending_protocol_id bigint REFERENCES protocol(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE circle_source DROP CONSTRAINT ck_circle_source_kind")
    op.execute(
        "ALTER TABLE circle_source ADD CONSTRAINT ck_circle_source_kind "
        "CHECK (kind IN ('list_column', 'list_entries', 'matrix_row', 'matrix_columns'))"
    )
    op.execute("ALTER TABLE circle_source DROP CONSTRAINT ck_circle_source_columns")
    # Listen-Quellen wie bisher (ohne Matrix-Felder); Matrix-Quellen ohne Listen-Felder, mit
    # vollständigem Anker oder - Traktandum weggefallen - ohne Traktandum («Quelle fehlt»)
    op.execute(
        "ALTER TABLE circle_source ADD CONSTRAINT ck_circle_source_columns CHECK ("
        f" (kind IN ('list_column', 'list_entries') AND template_element_id IS NULL AND matrix_block_key IS NULL"
        f"  AND matrix_row_id IS NULL AND matrix_column_id IS NULL AND ({_OLD_COLUMNS_CHECK}))"
        " OR (kind IN ('matrix_row', 'matrix_columns') AND list_definition_id IS NULL AND person_column_id IS NULL"
        "  AND label_column_id IS NULL AND filter_column_id IS NULL AND filter_value IS NULL"
        "  AND matrix_block_key IS NOT NULL AND matrix_row_id IS NOT NULL"
        "  AND (kind = 'matrix_row' OR matrix_column_id IS NULL))"
        ")"
    )
    op.execute("ALTER TABLE circle_source ADD CONSTRAINT ck_circle_source_matrix_keys CHECK ("
               "(matrix_block_key IS NULL OR char_length(matrix_block_key) BETWEEN 1 AND 64)"
               " AND (matrix_row_id IS NULL OR char_length(matrix_row_id) BETWEEN 1 AND 128)"
               " AND (matrix_column_id IS NULL OR char_length(matrix_column_id) BETWEEN 1 AND 128))")
    op.execute(
        "CREATE INDEX idx_circle_source_template_element ON circle_source (template_element_id) WHERE template_element_id IS NOT NULL"
    )
    op.execute("CREATE INDEX idx_circle_source_protocol ON circle_source (source_protocol_id) WHERE source_protocol_id IS NOT NULL")
    op.execute("CREATE INDEX idx_circle_source_pending ON circle_source (pending_protocol_id) WHERE pending_protocol_id IS NOT NULL")

    op.execute("ALTER TABLE circle ADD COLUMN source_key text")
    op.execute("ALTER TABLE circle ADD CONSTRAINT ck_circle_source_key CHECK (source_key IS NULL OR (source_id IS NOT NULL AND char_length(source_key) <= 128))")
    op.execute("CREATE UNIQUE INDEX uq_circle_source_key ON circle (source_id, source_key) WHERE source_key IS NOT NULL")


def downgrade() -> None:
    # Matrix-Quellen weg: abgeleitete Zeilen fallen per ON DELETE CASCADE, die Kreise behalten die
    # von Hand gesetzten Mitglieder (circle.source_id per ON DELETE SET NULL (source_id))
    op.execute("DROP INDEX IF EXISTS uq_circle_source_key")
    op.execute("ALTER TABLE circle DROP CONSTRAINT IF EXISTS ck_circle_source_key")
    op.execute("ALTER TABLE circle DROP COLUMN IF EXISTS source_key")
    op.execute("DELETE FROM circle_member WHERE source_id IN (SELECT id FROM circle_source WHERE kind IN ('matrix_row', 'matrix_columns'))")
    op.execute("DELETE FROM circle_source WHERE kind IN ('matrix_row', 'matrix_columns')")
    for index in ("idx_circle_source_pending", "idx_circle_source_protocol", "idx_circle_source_template_element"):
        op.execute(f"DROP INDEX IF EXISTS {index}")  # sql-ok: feste Indexnamen
    op.execute("ALTER TABLE circle_source DROP CONSTRAINT IF EXISTS ck_circle_source_matrix_keys")
    op.execute("ALTER TABLE circle_source DROP CONSTRAINT IF EXISTS ck_circle_source_columns")
    op.execute(f"ALTER TABLE circle_source ADD CONSTRAINT ck_circle_source_columns CHECK ({_OLD_COLUMNS_CHECK})")  # sql-ok: feste Bedingung
    op.execute("ALTER TABLE circle_source DROP CONSTRAINT IF EXISTS ck_circle_source_kind")
    op.execute("ALTER TABLE circle_source ADD CONSTRAINT ck_circle_source_kind CHECK (kind IN ('list_column', 'list_entries'))")
    for column in ("pending_protocol_id", "source_protocol_id", "matrix_column_id", "matrix_row_id", "matrix_block_key", "template_element_id"):
        op.execute(f"ALTER TABLE circle_source DROP COLUMN IF EXISTS {column}")  # sql-ok: feste Spaltennamen
