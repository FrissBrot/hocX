"""Revisor-Ablaufdatum + Finanzarchiv-Auftrag (1.18, Paket 7)

Zwei Teile:

* ``user_role.expires_at`` (nullable): eine Rollenzuweisung kann befristet sein. NULL = unbefristet
  (bisheriges Verhalten, Standard). Nach Ablauf gibt die Zuweisung serverseitig keinen Zugriff mehr
  (gefiltert in ``core/security.py::_load_role_rows``, dem einzigen Berechtigungstor je Anfrage).
  Gesetzt wird das Ablaufdatum nur für benutzerdefinierte Rollen (``system_key IS NULL``) wie den
  Revisor - die fünf Systemrollen bleiben unbefristet (eine ablaufende Admin-Rolle spürte sonst eine
  Aussperrung). Das erzwingt zusätzlich der CHECK ``ck_user_role_expiry_non_system`` über die
  angehängte Spalte ``role_system_key`` (per Trigger gefüllt), damit auch ein direkter DB-Schreiber
  nie eine Systemrolle befristet.

* ``finance_archive_export``: Auftragstabelle für das asynchrone Finanzarchiv vor der Organisations-
  Löschung (vorher synchron in der Admin-Route gebaut). Der Plattform-Admin stösst den Bau an, der
  Hintergrundjob ``finance_archive_export`` baut das AES-ZIP und legt es im Objektspeicher ab; die
  Datei ist danach ``FINANCE_ARCHIVE_TTL`` abrufbar und wird dann gelöscht. Das ZIP-Passwort liegt
  nur bis zum Bau verschlüsselt (secret_crypto) in ``password_encrypted``. RLS wie die übrigen
  Mandantentabellen (Plattform-Admin und Job arbeiten im Systemkontext mandantenübergreifend).

Revision ID: 1930_revisor_expiry
Revises: 1920_cash_handover
Create Date: 2026-12-19
"""

from alembic import op

revision = "1930_revisor_expiry"
down_revision = "1920_cash_handover"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Trigger füllt user_role.role_system_key aus der zugehörigen tenant_role. So kann ein CHECK ohne
# Unterabfrage (CHECK darf keine Unterabfrage enthalten) erzwingen, dass nur benutzerdefinierte
# Rollen (system_key IS NULL) ein Ablaufdatum tragen - auch gegenüber einem direkten DB-Schreiber.
# REVOKE EXECUTE FROM PUBLIC: eine neue DEFINER-nahe Trigger-Funktion ist nicht frei aufrufbar.


def upgrade() -> None:
    # ── Teil 1: Ablaufdatum an der Rollenzuweisung ────────────────────────────────────────────
    op.execute("ALTER TABLE user_role ADD COLUMN expires_at timestamptz")
    # Gespiegelter system_key der Rolle (vom Trigger gefüllt), nur für den CHECK unten.
    op.execute("ALTER TABLE user_role ADD COLUMN role_system_key text")
    op.execute("CREATE OR REPLACE FUNCTION public.hocx_user_role_system_key() RETURNS trigger LANGUAGE plpgsql SET search_path = public AS $$ BEGIN SELECT r.system_key INTO NEW.role_system_key FROM tenant_role r WHERE r.id = NEW.role_id; RETURN NEW; END $$")
    op.execute("REVOKE EXECUTE ON FUNCTION public.hocx_user_role_system_key() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER user_role_system_key BEFORE INSERT OR UPDATE OF role_id ON user_role "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_user_role_system_key()"
    )
    # Bestand füllen (alle bisherigen Zuweisungen sind unbefristet, expires_at bleibt NULL).
    op.execute("UPDATE user_role ur SET role_system_key = r.system_key FROM tenant_role r WHERE r.id = ur.role_id")
    # Nur benutzerdefinierte Rollen (system_key IS NULL) dürfen befristet werden.
    op.execute(
        "ALTER TABLE user_role ADD CONSTRAINT ck_user_role_expiry_non_system "
        "CHECK (expires_at IS NULL OR role_system_key IS NULL)"
    )

    # ── Teil 2: Auftragstabelle Finanzarchiv (asynchron) ──────────────────────────────────────
    op.execute(
        """
        CREATE TABLE finance_archive_export (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            requested_by_admin bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            status text NOT NULL DEFAULT 'queued',
            language text NOT NULL DEFAULT 'de',
            password_encrypted text,
            object_key text,
            filename text,
            size_bytes bigint,
            books integer NOT NULL DEFAULT 0,
            years integer NOT NULL DEFAULT 0,
            invoices integer NOT NULL DEFAULT 0,
            receipts_missing integer NOT NULL DEFAULT 0,
            error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            finished_at timestamptz,
            expires_at timestamptz,
            CONSTRAINT ck_finance_archive_export_status CHECK (status IN ('queued', 'running', 'done', 'failed', 'expired'))
        )
        """
    )
    op.execute("CREATE INDEX idx_finance_archive_export_tenant ON finance_archive_export (tenant_id, created_at DESC)")
    op.execute("CREATE INDEX idx_finance_archive_export_status ON finance_archive_export (status)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.finance_archive_export FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy-Ausdrücke
    op.execute("ALTER TABLE public.finance_archive_export ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS finance_archive_export")
    op.execute("DROP TRIGGER IF EXISTS user_role_system_key ON user_role")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_user_role_system_key()")
    op.execute("ALTER TABLE user_role DROP CONSTRAINT IF EXISTS ck_user_role_expiry_non_system")
    op.execute("ALTER TABLE user_role DROP COLUMN IF EXISTS role_system_key")
    op.execute("ALTER TABLE user_role DROP COLUMN IF EXISTS expires_at")
