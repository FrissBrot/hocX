"""Plattform-Admin-Rollen (RBAC Phase 1, 1.20, Register TM-05/B-4)

Neue Tabelle ``platform_admin_role_assignment``: Rolle je Admin-Konto (fünf feste Rollen aus
``core/platform_admin_catalog.py::ROLES``, Entscheid R1) mit Spalte ``scope`` (in 1.20 immer «all»,
Entscheid R2 - die Zuweisung einzelner Organisationen kommt später ohne Umbau).

Übernahme (Entscheid R7): ``platform_admin.role = 'owner'`` -> Owner, ``'support'`` -> «Nur lesen»
(genau der bisherige Lesestand). Niemand gewinnt oder verliert etwas.

``platform_admin.role`` bleibt eine Version als Rückweg (``PLATFORM_RBAC_ENFORCE=false``) und wird per
Trigger gleich gehalten:
- Zuweisung geändert -> ``role`` = owner, sobald die Rolle Owner zugewiesen ist, sonst support;
- neues Admin-Konto ohne Zuweisung (Start-Admin, alte Wege) -> Zuweisung aus ``role``;
- ``role`` direkt geändert (alte Wege) -> Zuweisung angepasst (owner bzw. «Nur lesen»).

Letzter aktiver Owner (bisher nur im Dienst, Audit B-07): zusätzlich ein zurückgestellter
Constraint-Trigger - gibt es aktive Admin-Konten, muss mindestens eines davon Owner sein. Geprüft
unter einem Advisory-Lock (``RESERVED_LOCK_IDS["platform_admin_last_owner"]``), damit zwei gleichzeitige
Herabstufungen nicht beide «es bleibt ein Owner» sehen.

Revision ID: 3060_platform_admin_roles
Revises: 3050_register_betrieb
Create Date: 2026-12-29
"""

from alembic import op

revision = "3060_platform_admin_roles"
down_revision = "3050_register_betrieb"
branch_labels = None
depends_on = None

# core/lock_ids.py::RESERVED_LOCK_IDS["platform_admin_last_owner"] (Wert nie ändern)
LAST_OWNER_LOCK_ID = 202603060

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker", "hocx_geo")

FUNCTIONS = f"""
CREATE OR REPLACE FUNCTION public.hocx_platform_admin_role_sync() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
    target bigint := CASE WHEN TG_OP = 'DELETE' THEN OLD.platform_admin_id ELSE NEW.platform_admin_id END;
    wanted text;
BEGIN
    wanted := CASE WHEN EXISTS (SELECT 1 FROM public.platform_admin_role_assignment
                                WHERE platform_admin_id = target AND role_code = 'owner')
                   THEN 'owner' ELSE 'support' END;
    UPDATE public.platform_admin SET role = wanted WHERE id = target AND role IS DISTINCT FROM wanted;
    IF TG_OP = 'UPDATE' AND OLD.platform_admin_id <> NEW.platform_admin_id THEN
        UPDATE public.platform_admin SET role = 'support' WHERE id = OLD.platform_admin_id
            AND NOT EXISTS (SELECT 1 FROM public.platform_admin_role_assignment
                            WHERE platform_admin_id = OLD.platform_admin_id AND role_code = 'owner');
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION public.hocx_platform_admin_default_role() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.platform_admin_role_assignment WHERE platform_admin_id = NEW.id) THEN
        INSERT INTO public.platform_admin_role_assignment (platform_admin_id, role_code, scope)
        VALUES (NEW.id, CASE WHEN NEW.role = 'owner' THEN 'owner' ELSE 'readonly' END, 'all');
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION public.hocx_platform_admin_legacy_role() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    -- Nur direkte Änderungen der Spalte (alte Wege); die Gleichhaltung aus der Zuweisung läuft tiefer
    IF pg_trigger_depth() > 1 THEN
        RETURN NULL;
    END IF;
    IF NEW.role = 'owner' AND NOT EXISTS (SELECT 1 FROM public.platform_admin_role_assignment
                                          WHERE platform_admin_id = NEW.id AND role_code = 'owner') THEN
        INSERT INTO public.platform_admin_role_assignment (platform_admin_id, role_code, scope) VALUES (NEW.id, 'owner', 'all');
        DELETE FROM public.platform_admin_role_assignment WHERE platform_admin_id = NEW.id AND role_code <> 'owner';
    ELSIF NEW.role = 'support' AND EXISTS (SELECT 1 FROM public.platform_admin_role_assignment
                                           WHERE platform_admin_id = NEW.id AND role_code = 'owner') THEN
        INSERT INTO public.platform_admin_role_assignment (platform_admin_id, role_code, scope)
        VALUES (NEW.id, 'readonly', 'all') ON CONFLICT DO NOTHING;
        DELETE FROM public.platform_admin_role_assignment WHERE platform_admin_id = NEW.id AND role_code = 'owner';
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION public.hocx_platform_admin_last_owner() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    PERFORM pg_advisory_xact_lock({LAST_OWNER_LOCK_ID});
    IF EXISTS (SELECT 1 FROM public.platform_admin WHERE is_active)
       AND NOT EXISTS (SELECT 1 FROM public.platform_admin a
                       JOIN public.platform_admin_role_assignment r ON r.platform_admin_id = a.id AND r.role_code = 'owner'
                       WHERE a.is_active) THEN
        RAISE EXCEPTION 'at least one active owner platform admin is required' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;
"""  # sql-ok: feste Lock-ID aus dem Register, keine Werte


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.platform_admin_role_assignment (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            platform_admin_id bigint NOT NULL REFERENCES public.platform_admin(id) ON DELETE CASCADE,
            role_code text NOT NULL,
            scope text NOT NULL DEFAULT 'all',
            granted_by_admin_id bigint REFERENCES public.platform_admin(id) ON DELETE SET NULL,
            granted_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_platform_admin_role_code CHECK (role_code IN ('owner', 'technical', 'customer_support', 'billing', 'readonly')),
            CONSTRAINT ck_platform_admin_role_scope CHECK (scope = 'all'),
            CONSTRAINT uq_platform_admin_role_assignment UNIQUE (platform_admin_id, role_code, scope)
        )
        """
    )
    op.execute("CREATE INDEX idx_platform_admin_role_owner ON public.platform_admin_role_assignment (platform_admin_id) WHERE role_code = 'owner'")
    # Übernahme R7: owner -> Owner, support -> «Nur lesen»
    op.execute(
        "INSERT INTO public.platform_admin_role_assignment (platform_admin_id, role_code, scope) "
        "SELECT id, CASE WHEN role = 'owner' THEN 'owner' ELSE 'readonly' END, 'all' FROM public.platform_admin"
    )
    op.execute(FUNCTIONS)
    op.execute(
        "CREATE TRIGGER trg_platform_admin_role_sync AFTER INSERT OR UPDATE OR DELETE ON public.platform_admin_role_assignment "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_platform_admin_role_sync()"
    )
    op.execute(
        "CREATE TRIGGER trg_platform_admin_default_role AFTER INSERT ON public.platform_admin "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_platform_admin_default_role()"
    )
    op.execute(
        "CREATE TRIGGER trg_platform_admin_legacy_role AFTER UPDATE OF role ON public.platform_admin "
        "FOR EACH ROW WHEN (OLD.role IS DISTINCT FROM NEW.role) EXECUTE FUNCTION public.hocx_platform_admin_legacy_role()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_platform_admin_role_last_owner AFTER UPDATE OR DELETE ON public.platform_admin_role_assignment "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_platform_admin_last_owner()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_platform_admin_active_last_owner AFTER UPDATE OF is_active ON public.platform_admin "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (OLD.is_active AND NOT NEW.is_active) "
        "EXECUTE FUNCTION public.hocx_platform_admin_last_owner()"
    )
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.platform_admin_role_assignment FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollennamen


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_platform_admin_active_last_owner ON public.platform_admin")
    op.execute("DROP TRIGGER IF EXISTS trg_platform_admin_legacy_role ON public.platform_admin")
    op.execute("DROP TRIGGER IF EXISTS trg_platform_admin_default_role ON public.platform_admin")
    op.execute("DROP TABLE IF EXISTS public.platform_admin_role_assignment")
    for name in ("hocx_platform_admin_last_owner", "hocx_platform_admin_legacy_role", "hocx_platform_admin_default_role", "hocx_platform_admin_role_sync"):
        op.execute(f"DROP FUNCTION IF EXISTS public.{name}()")  # sql-ok: feste Funktionsnamen
