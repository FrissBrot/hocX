"""Import-Stapel für Termine (1.19 I1)

Revision ID: 2090_event_import_batch
Revises: 2080_invoice_rounding_all
Create Date: 2026-12-23

Konzept ``release-1.19/assistent-import-KONZEPT.md`` 2.5, Entscheide 23.12.2026 (E7, E8):

* ``import_batch`` - ein Eintrag je Importvorgang (heute nur Termine, ``target = 'event'``): wer, wann,
  Herkunft (Datei, eingefügter Text, Assistent, Bild), Anzahl angelegt/ausgelassen und - nach
  «Rückgängig» - wann, von wem, wie viele gelöscht bzw. behalten. Keine Inhalte (keine Titel, keine
  Dateinamen). ``tenant_id`` NOT NULL, RLS ``tenant_isolation``, REVOKE für Connector, Assistent,
  Abgabebox und Foto-Dienst (der Assistent schreibt nie und braucht die Stapel nicht).
* ``event.import_batch_id`` - mandantengleicher FK auf den Stapel, ``ON DELETE SET NULL (import_batch_id)``.
  Bestehende Termine bleiben ohne Stapel (kein Backfill).

«Rückgängig» (30 Tage, ``services/event_import_batch_service.py``) löscht nur Termine des Stapels, die
seither nicht verändert und nicht verknüpft wurden; der Stapel bleibt als Nachweis stehen.
"""

from __future__ import annotations

from alembic import op

revision = "2090_event_import_batch"
down_revision = "2080_invoice_rounding_all"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion: Constraints sofort prüfen.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(
        """
        CREATE TABLE public.import_batch (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            target text NOT NULL DEFAULT 'event',
            source text NOT NULL DEFAULT 'file',
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_count integer NOT NULL DEFAULT 0,
            skipped_count integer NOT NULL DEFAULT 0,
            undone_at timestamptz,
            undone_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            undone_count integer,
            kept_count integer,
            CONSTRAINT uq_import_batch_public_id UNIQUE (public_id),
            CONSTRAINT uq_import_batch_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT ck_import_batch_target CHECK (target IN ('event')),
            CONSTRAINT ck_import_batch_source CHECK (source IN ('file', 'text', 'assistant', 'image')),
            CONSTRAINT ck_import_batch_counts CHECK (created_count >= 0 AND skipped_count >= 0),
            CONSTRAINT ck_import_batch_undone CHECK (
                (undone_at IS NULL AND undone_count IS NULL AND kept_count IS NULL)
                OR (undone_at IS NOT NULL AND undone_count >= 0 AND kept_count >= 0)
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_import_batch_tenant_created ON public.import_batch (tenant_id, created_at DESC)")
    for column in ("created_by", "undone_by"):
        op.execute(f"CREATE INDEX idx_import_batch_{column} ON public.import_batch ({column}) WHERE {column} IS NOT NULL")  # sql-ok: feste Spaltennamen
    op.execute(f"CREATE POLICY tenant_isolation ON public.import_batch FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.import_batch ENABLE ROW LEVEL SECURITY")
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.import_batch FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollennamen

    op.execute("ALTER TABLE public.event ADD COLUMN import_batch_id bigint")
    op.execute(
        "ALTER TABLE public.event ADD CONSTRAINT fk_event_import_batch FOREIGN KEY (tenant_id, import_batch_id) "
        "REFERENCES public.import_batch (tenant_id, id) ON DELETE SET NULL (import_batch_id)"
    )
    op.execute("CREATE INDEX idx_event_import_batch ON public.event (import_batch_id) WHERE import_batch_id IS NOT NULL")
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP INDEX IF EXISTS public.idx_event_import_batch")
    op.execute("ALTER TABLE public.event DROP CONSTRAINT IF EXISTS fk_event_import_batch")
    op.execute("ALTER TABLE public.event DROP COLUMN IF EXISTS import_batch_id")
    op.execute("DROP TABLE IF EXISTS public.import_batch")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
