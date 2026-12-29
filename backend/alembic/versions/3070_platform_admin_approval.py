"""Vier-Augen-Anträge der Plattform-Admins (RBAC Phase 1 Paket RB3, 1.20, Register TM-05)

Tabelle ``platform_admin_approval``: ein Owner löst eine Aktion der Vier-Augen-Liste aus
(``core/platform_admin_catalog.py::FOUR_EYES``) und bestätigt mit Passkey - es entsteht ein Antrag,
gebunden an genau diese Anfrage (``binding`` = Methode, Pfad, SHA-256 des Bodys wie beim Step-up).
Ein **anderer** Owner gibt im Panel frei (``decided_via = 'panel'``) oder der Betreiber auf dem Server
(``admin_cli approve``, ``decided_via = 'cli'``, ohne Admin-Konto). Danach führt die antragstellende
Person innerhalb ``approved_until`` aus (erneuter Passkey), der Antrag ist dann ``executed``.
Anträge verfallen nach 24 h (Job ``admin_approval_expiry``).

Selbstfreigabe ist auch in der Datenbank ausgeschlossen (CHECK). Keine Mandantendaten: Plattform-
Tabelle (``rls_global_tables.json``); für Fremdrollen gesperrt.

Revision ID: 3070_platform_admin_approval
Revises: 3060_platform_admin_roles
Create Date: 2026-12-29
"""

from alembic import op

revision = "3070_platform_admin_approval"
down_revision = "3060_platform_admin_roles"
branch_labels = None
depends_on = None

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker", "hocx_geo")
GROUPS = ("tenant_delete", "tenant_export", "backup_restore", "admin_rights", "security_data", "storage_destructive",
          "backup_settings", "alarm_channels")


def upgrade() -> None:
    groups = ", ".join(f"'{group}'" for group in GROUPS)
    op.execute(
        f"""
        CREATE TABLE public.platform_admin_approval (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7() UNIQUE,
            code text NOT NULL UNIQUE CHECK (code ~ '^[A-Z2-9]{{8}}$'),
            group_code text NOT NULL CHECK (group_code IN ({groups})),
            route_key text NOT NULL CHECK (length(route_key) <= 300),
            binding text NOT NULL CHECK (length(binding) <= 2200),
            requested_by_admin_id bigint NOT NULL REFERENCES public.platform_admin(id) ON DELETE CASCADE,
            requested_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'executed', 'cancelled')),
            decided_by_admin_id bigint REFERENCES public.platform_admin(id) ON DELETE SET NULL,
            decided_via text CHECK (decided_via IN ('panel', 'cli')),
            decided_at timestamptz,
            approved_until timestamptz,
            executed_at timestamptz,
            note text CHECK (note IS NULL OR length(note) <= 500),
            -- geheimnisfreie Zusammenfassung für die zweite Person (Felder, Organisation, Zielkonto)
            summary jsonb NOT NULL DEFAULT '{{}}'::jsonb CHECK (octet_length(summary::text) <= 4000),
            CONSTRAINT ck_platform_admin_approval_not_self
                CHECK (decided_by_admin_id IS NULL OR decided_by_admin_id <> requested_by_admin_id),
            CONSTRAINT ck_platform_admin_approval_decision
                CHECK ((status IN ('approved', 'rejected', 'executed')) = (decided_at IS NOT NULL AND decided_via IS NOT NULL)
                       OR status IN ('expired', 'cancelled')),
            CONSTRAINT ck_platform_admin_approval_window
                CHECK (status NOT IN ('approved', 'executed') OR approved_until IS NOT NULL)
        )
        """  # sql-ok: feste Gruppen-Codes aus dieser Datei
    )
    op.execute(
        "CREATE INDEX idx_platform_admin_approval_open ON public.platform_admin_approval (requested_by_admin_id, binding) "
        "WHERE status IN ('pending', 'approved')"
    )
    op.execute("CREATE INDEX idx_platform_admin_approval_requested ON public.platform_admin_approval (requested_at DESC)")
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.platform_admin_approval FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollennamen
    # Anträge sind Nachweis: die Laufzeitrolle löscht nicht (Ablauf setzt nur den Status)
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_app') THEN "
        "REVOKE DELETE, TRUNCATE ON public.platform_admin_approval FROM hocx_app; END IF; END $$"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.platform_admin_approval")
