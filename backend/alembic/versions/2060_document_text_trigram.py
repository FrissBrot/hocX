"""Trigramm-Index für die Teilwortsuche in Dateitexten (hocX 1.19, EN-03)

Teilwörter («weekend» in «Arbeitsweekend») suchten bisher alle Wörter des tsvector je Text ab
(globale Suche, ``unnest(search_vector)``) bzw. falteten jeden Text bei jeder Suche neu (Werkzeug
``file_text_search`` des Connectors/Assistenten, ``hocx_search_fold(plain_text) LIKE``) - beides ohne
Index. Neu:

- ``public.hocx_search_fold_imm(text)``: dieselbe Faltung wie ``hocx_search_fold`` (0204: ``lower`` +
  ``unaccent`` mit fest benanntem Wörterbuch ``public.unaccent``), als IMMUTABLE deklariert, damit sie
  in einem Index-Ausdruck stehen darf. ``hocx_search_fold`` bleibt STABLE (Trigger, Suchdokumente).
  Ändert sich das unaccent-Wörterbuch (Postgres-Update mit neuen Regeln), muss der Index neu gebaut
  werden (``REINDEX INDEX idx_document_extraction_text_trgm``) - wie bei jedem Ausdrucksindex über unaccent.
- GIN-Trigramm-Index ``idx_document_extraction_text_trgm`` auf ``hocx_search_fold_imm(plain_text)``
  (pg_trgm seit 0204). Er trägt ``LIKE '%teil%'`` ab drei Zeichen; die Abfragen in
  ``services/document_text_search.py`` (``_infix_match``) und ``claude_access/sources/files.py``
  (``text_search``) nutzen genau diesen Ausdruck. Kein zweites Feld mit einer Kopie des Texts.

Kein ``CONCURRENTLY``: das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion
(alembic/env.py), ``CREATE INDEX CONCURRENTLY`` geht dort nicht. Dauer: der Index liest jeden Text
einmal (Grössenordnung wie der Bestand an extrahiertem Text, bei Vereinen meist Sekunden); während des
Baus warten Schreibzugriffe auf ``document_extraction`` (Dokument-Worker), Lesen geht weiter.
Daten ändert die Migration nicht; Mandantentrennung/RLS unverändert (Index auf bestehender Tabelle).

Revision ID: 2060_document_text_trigram
Revises: 2050_invoice_vat
Create Date: 2026-12-23
"""

from alembic import op

revision = "2060_document_text_trigram"
down_revision = "2050_invoice_vat"
branch_labels = None
depends_on = None

INDEX = "idx_document_extraction_text_trgm"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_search_fold_imm(p text) RETURNS text
            LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog, public
            AS $$ SELECT lower(public.unaccent('public.unaccent'::regdictionary, coalesce(p, ''))) $$
        """
    )
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDEX} ON public.document_extraction "  # sql-ok: fester Indexname aus dieser Migration
        "USING gin (public.hocx_search_fold_imm(plain_text) public.gin_trgm_ops) WHERE plain_text IS NOT NULL"
    )


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS public.{INDEX}")  # sql-ok: fester Indexname aus dieser Migration
    op.execute("DROP FUNCTION IF EXISTS public.hocx_search_fold_imm(text)")
