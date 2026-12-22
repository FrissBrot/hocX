"""Volltextsuche in Dateitexten (hocX 1.19, Paket B)

Textschicht ist die bestehende Extraktion (``document_extraction.plain_text``, Migration 0115) - keine
zweite Tabelle mit einer Kopie des Texts. Neu:

- ``document_extraction.search_vector`` (tsvector, Konfiguration ``simple`` über
  ``hocx_search_fold``: klein, ohne Akzente - gleich für alle vier UI-Sprachen, keine Stammformen,
  die Suche arbeitet mit Präfixen) und ``search_indexed_at`` (wann zuletzt berechnet, auch wenn der
  Text keinen Vektor ergab). Gepflegt von einem BEFORE-Trigger bei jedem Schreiben von
  ``plain_text``; höchstens die ersten ``_MAX_CHARS`` Zeichen (Grenze 1 MB je tsvector). Ein Fehler
  beim Berechnen setzt nur ``search_vector`` auf NULL, das Speichern der Extraktion scheitert nie.
- GIN-Index auf ``search_vector``.
- ``document_job.priority`` (0 = neuer Upload, 1 = Bestand/Nachverarbeitung): der document-worker
  nimmt neue Uploads vor dem schrittweisen Bestand (Backfill in ``document_sync``).

Bestand: die Migration ändert keine Daten. Vektoren für vorhandene Texte und die Texterkennung für
vorhandene Bilder holt der Loop ``document_sync`` gedrosselt nach (``document_text_backfill``).
Mandantentrennung unverändert: ``document_extraction`` hängt per RLS an ``document_version`` (0134),
die Stufen-Policies für Connector/Assistent (1660) gelten für die ganze Zeile.

Revision ID: 1960_document_text_search
Revises: 1950_invoice_editor_v2
Create Date: 2026-12-22
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision = "1960_document_text_search"
down_revision = "1950_invoice_editor_v2"
branch_labels = None
depends_on = None

# Gleich wie app.services.document_text_search.MAX_INDEXED_CHARS
_MAX_CHARS = 300_000


def upgrade() -> None:
    op.add_column("document_extraction", sa.Column("search_vector", TSVECTOR(), nullable=True))
    op.add_column("document_extraction", sa.Column("search_indexed_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.hocx_document_extraction_search_vector() RETURNS trigger
            LANGUAGE plpgsql SET search_path = pg_catalog, public
            AS $$
        BEGIN
            NEW.search_indexed_at := NOW();
            IF NEW.plain_text IS NULL THEN
                NEW.search_vector := NULL;
                RETURN NEW;
            END IF;
            BEGIN
                NEW.search_vector := to_tsvector('simple'::regconfig, public.hocx_search_fold(left(NEW.plain_text, {_MAX_CHARS})));
            EXCEPTION WHEN OTHERS THEN
                -- z. B. «string is too long for tsvector»: ohne Suchindex speichern statt scheitern
                NEW.search_vector := NULL;
            END;
            RETURN NEW;
        END
        $$
    """)  # sql-ok: feste Bezeichner, Grenze als Literal
    op.execute(
        "CREATE TRIGGER trg_document_extraction_search_vector BEFORE INSERT OR UPDATE OF plain_text "
        "ON public.document_extraction FOR EACH ROW EXECUTE FUNCTION public.hocx_document_extraction_search_vector()"
    )
    op.create_index(
        "idx_document_extraction_search", "document_extraction", ["search_vector"], postgresql_using="gin",
    )
    # Bestand ohne Vektor (Backfill in document_sync) schnell finden
    op.create_index(
        "idx_document_extraction_unindexed", "document_extraction", ["id"],
        postgresql_where=sa.text("search_indexed_at IS NULL AND plain_text IS NOT NULL"),
    )

    op.add_column("document_job", sa.Column("priority", sa.SmallInteger(), nullable=False, server_default=sa.text("0")))
    op.create_check_constraint("ck_document_job_priority", "document_job", "priority IN (0, 1)")
    op.drop_index("idx_document_job_queued", table_name="document_job")
    op.create_index(
        "idx_document_job_queued", "document_job", ["priority", "run_after"], postgresql_where=sa.text("status = 'queued'"),
    )


def downgrade() -> None:
    op.drop_index("idx_document_job_queued", table_name="document_job")
    op.create_index("idx_document_job_queued", "document_job", ["run_after"], postgresql_where=sa.text("status = 'queued'"))
    op.drop_constraint("ck_document_job_priority", "document_job", type_="check")
    op.drop_column("document_job", "priority")

    op.drop_index("idx_document_extraction_unindexed", table_name="document_extraction")
    op.drop_index("idx_document_extraction_search", table_name="document_extraction")
    op.execute("DROP TRIGGER IF EXISTS trg_document_extraction_search_vector ON public.document_extraction")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_document_extraction_search_vector()")
    op.drop_column("document_extraction", "search_indexed_at")
    op.drop_column("document_extraction", "search_vector")
