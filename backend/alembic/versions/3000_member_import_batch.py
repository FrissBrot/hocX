"""Mitglieder-Import: Stapel und Rückgängig (1.20 I8)

Revision ID: 3000_member_import_batch
Revises: 2410_billing_function_grants
Create Date: 2026-12-28

Konzept ``release-1.19/assistent-import-KONZEPT.md`` (I8), Entscheid E5 vom 28.12.2026: Mitglieder über den
Assistenten neu anlegen **und** aktualisieren, mit Dubletten-Vorschau, als Stapel rücknehmbar.

* ``import_batch`` - Ziel ``participant`` zusätzlich zu ``event``; ``updated_count`` zählt aktualisierte
  Personen (bei Terminen immer 0). Weiterhin keine Inhalte.
* ``app_user.import_batch_id`` - mandantengleicher FK auf den Stapel, ``ON DELETE SET NULL (import_batch_id)``.
  Bestehende Personen bleiben ohne Stapel (kein Backfill).
* ``import_batch_change`` - je aktualisiertem Feld der alte und der neue Wert, nur damit «Rückgängig» sie
  zurücksetzen kann. Personendaten: ``tenant_id`` NOT NULL, RLS ``tenant_isolation``, Person und Stapel
  mandantengleich mit ``ON DELETE CASCADE`` (Löschen einer Person löscht ihre Einträge), REVOKE für
  Connector, Assistent, Abgabebox und Foto-Dienst. Gelöscht nach «Rückgängig» bzw. nach Ablauf der Frist
  (30 Tage, Job ``contact_history_purge``); in der Selbstauskunft enthalten (``data_export/personal.py``).
"""

from __future__ import annotations

from alembic import op

revision = "3000_member_import_batch"
down_revision = "2410_billing_function_grants"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
_FIELDS = ("first_name", "last_name", "display_name", "email", "joined_at", "nickname", "birthdate", "phone_mobile",
           "street", "zip", "town", "address_extra", "country")


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion: Constraints sofort prüfen.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.import_batch DROP CONSTRAINT IF EXISTS ck_import_batch_target")
    op.execute("ALTER TABLE public.import_batch ADD CONSTRAINT ck_import_batch_target CHECK (target IN ('event', 'participant'))")
    op.execute("ALTER TABLE public.import_batch ADD COLUMN updated_count integer NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE public.import_batch ADD CONSTRAINT ck_import_batch_updated CHECK (updated_count >= 0)")

    op.execute("ALTER TABLE public.app_user ADD COLUMN import_batch_id bigint")
    op.execute(
        "ALTER TABLE public.app_user ADD CONSTRAINT fk_app_user_import_batch FOREIGN KEY (tenant_id, import_batch_id) "
        "REFERENCES public.import_batch (tenant_id, id) ON DELETE SET NULL (import_batch_id)"
    )
    op.execute("CREATE INDEX idx_app_user_import_batch ON public.app_user (import_batch_id) WHERE import_batch_id IS NOT NULL")

    fields = ", ".join(f"'{name}'" for name in _FIELDS)
    op.execute(
        f"""
        CREATE TABLE public.import_batch_change (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL,
            batch_id bigint NOT NULL,
            user_id bigint NOT NULL,
            field text NOT NULL,
            old_value text,
            new_value text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_import_batch_change_batch FOREIGN KEY (tenant_id, batch_id)
                REFERENCES public.import_batch (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_import_batch_change_user FOREIGN KEY (tenant_id, user_id)
                REFERENCES public.app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT uq_import_batch_change_field UNIQUE (batch_id, user_id, field),
            CONSTRAINT ck_import_batch_change_field CHECK (field IN ({fields}))
        )
        """  # sql-ok: feste Feldnamen aus diesem Modul
    )
    op.execute("CREATE INDEX idx_import_batch_change_user ON public.import_batch_change (tenant_id, user_id)")
    op.execute("CREATE INDEX idx_import_batch_change_age ON public.import_batch_change (created_at)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.import_batch_change FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.import_batch_change ENABLE ROW LEVEL SECURITY")
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.import_batch_change FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollennamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP TABLE IF EXISTS public.import_batch_change")
    op.execute("DROP INDEX IF EXISTS public.idx_app_user_import_batch")
    op.execute("ALTER TABLE public.app_user DROP CONSTRAINT IF EXISTS fk_app_user_import_batch")
    op.execute("ALTER TABLE public.app_user DROP COLUMN IF EXISTS import_batch_id")
    # Stapel der Mitglieder gibt es vorher nicht (die Personen bleiben, nur ohne Stapel)
    op.execute("DELETE FROM public.import_batch WHERE target = 'participant'")
    op.execute("ALTER TABLE public.import_batch DROP CONSTRAINT IF EXISTS ck_import_batch_updated")
    op.execute("ALTER TABLE public.import_batch DROP COLUMN IF EXISTS updated_count")
    op.execute("ALTER TABLE public.import_batch DROP CONSTRAINT IF EXISTS ck_import_batch_target")
    op.execute("ALTER TABLE public.import_batch ADD CONSTRAINT ck_import_batch_target CHECK (target IN ('event'))")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
