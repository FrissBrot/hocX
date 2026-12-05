"""Organisation löschen erst nach Frist (1.13, Bedrohungsmodell-Review TM-05)

Der Plattform-Admin löscht eine Organisation nicht mehr sofort, sondern merkt sie zur Löschung vor:
``tenant.deletion_scheduled_at`` (Vormerkung), ``deletion_due_at`` (frühestens endgültig, Standard
7 Tage später) und ``deletion_requested_by_admin_id``. Solange ``deletion_due_at`` gesetzt ist, ist
die Organisation gesperrt (keine Anmeldung, keine Sitzungen, öffentliche Links und Abgabebox
antworten wie bei einem unbekannten Link); die Daten bleiben unverändert. Abbruch setzt die Spalten
zurück. Der Job ``tenant_deletion_purge`` löscht nach Ablauf über die bestehende Löschlogik
(services/tenant_deletion_service.py).

Die Abgabebox (Rolle hocx_abgabebox) hat keine Rechte auf ``tenant``; sie fragt die Sperre über
``abgabebox_tenant_locked()`` ab (SECURITY DEFINER, nur für den Mandanten des gebundenen Links,
Muster 0183 abgabebox_storage_quota). Die RLS-Policies von ``tenant`` (seit 0700) bleiben
unverändert; die Funktion ist SECURITY DEFINER.

Downgrade bricht ab, solange Organisationen zur Löschung vorgemerkt sind: ohne die Spalten wären sie
stillschweigend wieder entsperrt. Vorher die Vormerkungen abbrechen (Adminportal) oder ausführen.

Revision ID: 0810_tenant_deletion_pending
Revises: 0802_factor_veto
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0810_tenant_deletion_pending"
# 0800/0801 (Passkey-Pflicht, Adressänderung mit Haltefrist) entstehen im selben Paket davor.
down_revision = "0802_factor_veto"
branch_labels = None
depends_on = None

ROLE = "hocx_abgabebox"

LOCKED = """
CREATE OR REPLACE FUNCTION public.abgabebox_tenant_locked() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT COALESCE((SELECT t.deletion_due_at IS NOT NULL FROM public.tenant t
                     WHERE t.id = public.hocx_rls_abgabebox_tenant()), false)
$$
"""


def upgrade() -> None:
    op.add_column("tenant", sa.Column("deletion_scheduled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tenant", sa.Column("deletion_due_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "tenant",
        sa.Column(
            "deletion_requested_by_admin_id", sa.BigInteger(),
            sa.ForeignKey("platform_admin.id", ondelete="SET NULL", name="fk_tenant_deletion_requested_by_admin"), nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_tenant_deletion_pending_consistent", "tenant",
        "(deletion_due_at IS NULL) = (deletion_scheduled_at IS NULL)",
    )
    # Der Job sucht nur fällige Vormerkungen - fast immer keine Zeile
    op.create_index("idx_tenant_deletion_due", "tenant", ["deletion_due_at"], postgresql_where=sa.text("deletion_due_at IS NOT NULL"))
    op.execute(LOCKED)
    op.execute("REVOKE ALL ON FUNCTION public.abgabebox_tenant_locked() FROM PUBLIC")
    op.execute(
        f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN "  # sql-ok: fester Rollenname aus dem Code
        f"GRANT EXECUTE ON FUNCTION public.abgabebox_tenant_locked() TO {ROLE}; END IF; END $$"
    )


def downgrade() -> None:
    pending = op.get_bind().execute(sa.text("SELECT count(*) FROM public.tenant WHERE deletion_due_at IS NOT NULL")).scalar()
    if pending:
        raise RuntimeError(
            f"0810 downgrade abgebrochen: {pending} Organisation(en) zur Löschung vorgemerkt. "
            "Vormerkungen zuerst abbrechen oder ausführen - sonst wären sie ohne Hinweis wieder entsperrt."
        )
    op.execute("DROP FUNCTION IF EXISTS public.abgabebox_tenant_locked()")
    op.drop_index("idx_tenant_deletion_due", table_name="tenant")
    op.drop_constraint("ck_tenant_deletion_pending_consistent", "tenant", type_="check")
    op.drop_column("tenant", "deletion_requested_by_admin_id")
    op.drop_column("tenant", "deletion_due_at")
    op.drop_column("tenant", "deletion_scheduled_at")
