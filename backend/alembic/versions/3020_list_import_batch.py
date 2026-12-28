"""Listen-Import: Stapel, Quelldatei, Rückgängig (1.20 T1/T6)

Revision ID: 3020_list_import_batch
Revises: 2410_billing_function_grants
Create Date: 2026-12-28

Konzept Dokument-Editor §14.3 (T1 Übernahme aus abgelegter Datei, T4 .xls/.ods, T6 Rückgängig für Listen-Einträge),
Entscheide Nutzer 24.12.2026 (O2 Verweis Datei <-> Liste) und 28.12.2026 (E6 Listen über den Assistenten):

* ``import_batch`` (1.19 I1, bisher nur Termine) kennt das Ziel ``list``: ``list_definition_id`` (mandantengleicher FK,
  ``ON DELETE CASCADE`` - ohne Liste kein Stapel), ``updated_count`` (Einträge, die der Import über die Schlüsselspalte
  geändert hat; Rückgängig nimmt nur angelegte zurück) und - für die Übernahme aus «Dateien» - die Quelldatei
  ``source_stored_file_id`` (``ON DELETE SET NULL``; ein Trigger stellt sicher, dass sie im selben Mandanten liegt).
  Neue Herkunft ``stored_file``. Weiterhin keine Inhalte, keine Dateinamen.
* ``list_entry.import_batch_id`` - FK (Stapel, Liste) auf ``import_batch (id, list_definition_id)``: ein Eintrag kann nur
  zu einem Stapel derselben Liste (und damit desselben Mandanten) gehören; ``ON DELETE SET NULL (import_batch_id)``.
  Bestehende Einträge bleiben ohne Stapel (kein Backfill).
* Der KI-Assistent (Rolle ``hocx_assistant``, nur lesend) darf von ``import_batch`` nur die Spalten lesen, die
  ``list_get`` für «übernommen aus Datei …» braucht (Stapel, Liste, Quelldatei, Zeitpunkt) - keine Zähler, keine
  Personen. Der Claude-Connector bekommt nichts (er kennt keine Listen).
* ``document_file.role`` kennt ``xlsx``: die vom document-worker aus ``.xls``/``.ods`` erzeugte Tabellenfassung (T4),
  aus der die Übernahme liest. Nur neue Uploads bzw. bei Bedarf erneut verarbeitete Versionen (kein Massenlauf).
"""

from __future__ import annotations

from alembic import op

revision = "3020_list_import_batch"
down_revision = "2410_billing_function_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion: Constraints sofort prüfen.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.import_batch DROP CONSTRAINT ck_import_batch_target")
    op.execute("ALTER TABLE public.import_batch DROP CONSTRAINT ck_import_batch_source")
    op.execute("ALTER TABLE public.import_batch ADD CONSTRAINT ck_import_batch_target CHECK (target IN ('event', 'list'))")
    op.execute(
        "ALTER TABLE public.import_batch ADD CONSTRAINT ck_import_batch_source "
        "CHECK (source IN ('file', 'text', 'assistant', 'image', 'stored_file'))"
    )
    op.execute("ALTER TABLE public.import_batch ADD COLUMN list_definition_id bigint")
    op.execute("ALTER TABLE public.import_batch ADD COLUMN source_stored_file_id bigint REFERENCES public.stored_file(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE public.import_batch ADD COLUMN updated_count integer NOT NULL DEFAULT 0")
    op.execute(
        "ALTER TABLE public.import_batch ADD CONSTRAINT fk_import_batch_list FOREIGN KEY (tenant_id, list_definition_id) "
        "REFERENCES public.list_definition (tenant_id, id) ON DELETE CASCADE"
    )
    op.execute(
        "ALTER TABLE public.import_batch ADD CONSTRAINT ck_import_batch_list_target "
        "CHECK ((target = 'list') = (list_definition_id IS NOT NULL))"
    )
    op.execute("ALTER TABLE public.import_batch ADD CONSTRAINT ck_import_batch_updated CHECK (updated_count >= 0)")
    op.execute("ALTER TABLE public.import_batch ADD CONSTRAINT uq_import_batch_id_list UNIQUE (id, list_definition_id)")
    op.execute(
        "CREATE INDEX idx_import_batch_list ON public.import_batch (list_definition_id, created_at DESC) "
        "WHERE list_definition_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX idx_import_batch_source_file ON public.import_batch (source_stored_file_id) "
        "WHERE source_stored_file_id IS NOT NULL"
    )
    # Quelldatei nur aus dem eigenen Mandanten (stored_file hat keinen Schlüssel (tenant_id, id) für einen
    # mandantengleichen FK). Fest auf public, ohne SECURITY DEFINER: sieht die Rolle die Datei nicht, scheitert es.
    op.execute(
        """
        CREATE FUNCTION public.hocx_import_batch_source_tenant() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
        BEGIN
            IF NEW.source_stored_file_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.stored_file f WHERE f.id = NEW.source_stored_file_id AND f.tenant_id = NEW.tenant_id
            ) THEN
                RAISE EXCEPTION 'import_batch: Quelldatei gehört nicht zum Mandanten' USING ERRCODE = '23503';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_import_batch_source_tenant BEFORE INSERT OR UPDATE OF source_stored_file_id, tenant_id "
        "ON public.import_batch FOR EACH ROW EXECUTE FUNCTION public.hocx_import_batch_source_tenant()"
    )

    op.execute("ALTER TABLE public.list_entry ADD COLUMN import_batch_id bigint")
    op.execute(
        "ALTER TABLE public.list_entry ADD CONSTRAINT fk_list_entry_import_batch FOREIGN KEY (import_batch_id, list_definition_id) "
        "REFERENCES public.import_batch (id, list_definition_id) ON DELETE SET NULL (import_batch_id)"
    )
    op.execute("CREATE INDEX idx_list_entry_import_batch ON public.list_entry (import_batch_id) WHERE import_batch_id IS NOT NULL")

    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_assistant') THEN "
        "GRANT SELECT (id, tenant_id, target, list_definition_id, source_stored_file_id, created_at) ON public.import_batch TO hocx_assistant; "
        "END IF; END $$"
    )

    op.execute("ALTER TABLE public.document_file DROP CONSTRAINT ck_document_file_role")
    op.execute("ALTER TABLE public.document_file ADD CONSTRAINT ck_document_file_role CHECK (role IN ('original', 'pdf', 'preview', 'xlsx'))")
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # Erzeugte Tabellenfassungen entfernen (die Dateizeilen räumt remove_orphaned_generated_files nicht auf, weil sie
    # ohne document_file nicht mehr als erzeugt erkennbar wären): erst die Zuordnung, dann die Dateien selbst
    op.execute(
        "CREATE TEMP TABLE _hocx_xlsx_files ON COMMIT DROP AS "
        "SELECT stored_file_id FROM public.document_file WHERE role = 'xlsx' AND is_generated"
    )
    op.execute("DELETE FROM public.document_file WHERE role = 'xlsx'")
    op.execute("DELETE FROM public.stored_file WHERE id IN (SELECT stored_file_id FROM _hocx_xlsx_files)")
    op.execute("ALTER TABLE public.document_file DROP CONSTRAINT ck_document_file_role")
    op.execute("ALTER TABLE public.document_file ADD CONSTRAINT ck_document_file_role CHECK (role IN ('original', 'pdf', 'preview'))")

    op.execute("DROP INDEX IF EXISTS public.idx_list_entry_import_batch")
    op.execute("ALTER TABLE public.list_entry DROP CONSTRAINT IF EXISTS fk_list_entry_import_batch")
    op.execute("ALTER TABLE public.list_entry DROP COLUMN IF EXISTS import_batch_id")

    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_assistant') THEN "
        "REVOKE ALL ON public.import_batch FROM hocx_assistant; END IF; END $$"
    )
    op.execute("DROP TRIGGER IF EXISTS trg_import_batch_source_tenant ON public.import_batch")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_import_batch_source_tenant()")
    op.execute("DELETE FROM public.import_batch WHERE target = 'list'")
    op.execute("UPDATE public.import_batch SET source = 'file' WHERE source = 'stored_file'")
    op.execute("DROP INDEX IF EXISTS public.idx_import_batch_source_file")
    op.execute("DROP INDEX IF EXISTS public.idx_import_batch_list")
    for constraint in ("uq_import_batch_id_list", "ck_import_batch_updated", "ck_import_batch_list_target", "fk_import_batch_list",
                       "ck_import_batch_source", "ck_import_batch_target"):
        op.execute(f"ALTER TABLE public.import_batch DROP CONSTRAINT IF EXISTS {constraint}")  # sql-ok: feste Namen
    for column in ("updated_count", "source_stored_file_id", "list_definition_id"):
        op.execute(f"ALTER TABLE public.import_batch DROP COLUMN IF EXISTS {column}")  # sql-ok: feste Namen
    op.execute("ALTER TABLE public.import_batch ADD CONSTRAINT ck_import_batch_target CHECK (target IN ('event'))")
    op.execute("ALTER TABLE public.import_batch ADD CONSTRAINT ck_import_batch_source CHECK (source IN ('file', 'text', 'assistant', 'image'))")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
