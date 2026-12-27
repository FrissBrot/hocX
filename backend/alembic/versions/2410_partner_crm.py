"""Kundenakte (1.19 P5): Ansprechpersonen, Verlauf-Notizen, verworfene Vorschläge aus Rechnungen

Revision ID: 2410_partner_crm
Revises: 2400_finance_method_back
Create Date: 2026-12-27

* ``partner_contact`` - Ansprechpersonen eines Geschäftspartners (Dritte ohne Konto): Name, Funktion,
  E-Mail, Telefon, Hauptkontakt, archiviert, anonymisiert. Höchstens ein aktiver Hauptkontakt je Partner.
* ``partner_note`` - Verlauf der Kundenakte (Text, Verfasser, Zeitpunkt). Geht nie an den Assistenten
  oder den Claude-Zugriff (keine Rechte für externe Rollen).
* ``partner_suggestion_dismissal`` - «Nicht mehr vorschlagen» der Übernahme aus bisherigen Rechnungen
  (Entscheid E6 b); gespeichert wird nur ein Hash des gefalteten Namens + PLZ, kein Klartext.

Alle drei ``tenant_id NOT NULL`` mit RLS ``tenant_isolation`` und mandantengebundenem Fremdschlüssel auf
``business_partner``. Keine Datenänderung an Bestehendem (kein Deploy-Datentest nötig).
"""

from alembic import op

revision = "2410_partner_crm"
down_revision = "2400_finance_method_back"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
TABLES = ("partner_contact", "partner_note", "partner_suggestion_dismissal")


def _rls(table: str) -> None:
    op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy, feste Tabelle
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabelle
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def upgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(
        """
        CREATE TABLE public.partner_contact (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            partner_id bigint NOT NULL,
            first_name text,
            last_name text,
            function text,
            email text,
            phone text,
            is_primary boolean NOT NULL DEFAULT false,
            note text,
            archived_at timestamptz,
            anonymized_at timestamptz,
            lock_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_partner_contact_public_id UNIQUE (public_id),
            CONSTRAINT fk_partner_contact_partner FOREIGN KEY (tenant_id, partner_id)
                REFERENCES public.business_partner (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_partner_contact_name CHECK (anonymized_at IS NOT NULL OR first_name IS NOT NULL OR last_name IS NOT NULL),
            CONSTRAINT ck_partner_contact_lengths CHECK (
                coalesce(length(first_name), 0) <= 70 AND coalesce(length(last_name), 0) <= 70
                AND coalesce(length(function), 0) <= 100 AND coalesce(length(email), 0) <= 254
                AND coalesce(length(phone), 0) <= 40 AND coalesce(length(note), 0) <= 2000)
        )
        """
    )
    op.execute("CREATE INDEX idx_partner_contact_partner ON public.partner_contact (tenant_id, partner_id)")
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_contact_primary ON public.partner_contact (tenant_id, partner_id) "
        "WHERE is_primary AND archived_at IS NULL AND anonymized_at IS NULL"
    )
    for column in ("created_by", "updated_by"):
        op.execute(f"CREATE INDEX idx_partner_contact_{column} ON public.partner_contact ({column}) WHERE {column} IS NOT NULL")  # sql-ok: feste Spalten
    op.execute(
        "CREATE TRIGGER trg_partner_contact_updated_at BEFORE UPDATE ON public.partner_contact "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )

    op.execute(
        """
        CREATE TABLE public.partner_note (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            partner_id bigint NOT NULL,
            body text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_partner_note_public_id UNIQUE (public_id),
            CONSTRAINT fk_partner_note_partner FOREIGN KEY (tenant_id, partner_id)
                REFERENCES public.business_partner (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_partner_note_body CHECK (length(body) BETWEEN 1 AND 4000)
        )
        """
    )
    op.execute("CREATE INDEX idx_partner_note_partner ON public.partner_note (tenant_id, partner_id, created_at DESC)")
    op.execute("CREATE INDEX idx_partner_note_created_by ON public.partner_note (created_by) WHERE created_by IS NOT NULL")

    op.execute(
        """
        CREATE TABLE public.partner_suggestion_dismissal (
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            key_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT pk_partner_suggestion_dismissal PRIMARY KEY (tenant_id, key_hash),
            CONSTRAINT ck_partner_suggestion_dismissal_hash CHECK (key_hash ~ '^[0-9a-f]{64}$')
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_partner_suggestion_dismissal_created_by ON public.partner_suggestion_dismissal (created_by) "
        "WHERE created_by IS NOT NULL"
    )
    for table in TABLES:
        _rls(table)
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS public.{table}")  # sql-ok: feste Tabellen
