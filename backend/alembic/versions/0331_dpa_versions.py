"""Auftragsbearbeitungsvertrag (AVV): Versionen und Annahmen je Verein (Privacy-Audit 2026-11-28, LEG-003)

- ``dpa_version`` (Plattformdaten, kein Mandantenbezug): Version, Gültig-ab, Titel, Text als
  Markdown (Abbild des versionierten Dokuments im Repo, ``source_ref`` nennt Pfad/Commit) und der
  SHA-256 des Texts. Erst mit ``published_at`` wird eine Version den Vereinen angeboten - so geht
  kein ungeprüfter Entwurf an Kunden. Eine veröffentlichte Version ist unveränderlich (Trigger):
  was ein Verein angenommen hat, lässt sich nachträglich nicht umschreiben.
- ``tenant_dpa_acceptance`` (Mandantendaten): je Verein und Version höchstens eine Annahme mit
  Zeitpunkt, annehmendem Konto (nur die ID; bei Kontolöschung NULL), Rolle zum Zeitpunkt der
  Annahme und dem Hash des angenommenen Texts. ``tenant_id NOT NULL``, ``ON DELETE CASCADE`` und
  RLS wie alle Mandantentabellen (0132): mit Mandantenbindung nur eigene Zeilen, ohne Bindung
  (Plattform-Admin) alle.
- Annahmen sind ein Nachweis: UPDATE ist per Trigger gesperrt (ausser dem Entfernen des Kontos
  durch ON DELETE SET NULL).

Revision ID: 0331_dpa_versions
Revises: 0330_reader_role_defaults
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0331_dpa_versions"
down_revision = "0330_reader_role_defaults"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE dpa_version (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            version text NOT NULL,
            valid_from date NOT NULL,
            title text NOT NULL,
            body_markdown text NOT NULL,
            source_ref text,
            content_sha256 text NOT NULL,
            published_at timestamptz,
            published_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            created_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_dpa_version_version UNIQUE (version),
            CONSTRAINT ck_dpa_version_version CHECK (version ~ '^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$'),
            CONSTRAINT ck_dpa_version_title CHECK (length(title) BETWEEN 1 AND 200),
            CONSTRAINT ck_dpa_version_body CHECK (length(body_markdown) BETWEEN 1 AND 200000),
            CONSTRAINT ck_dpa_version_source_ref CHECK (source_ref IS NULL OR length(source_ref) <= 300),
            CONSTRAINT ck_dpa_version_sha CHECK (content_sha256 ~ '^[0-9a-f]{64}$')
        )
        """
    )
    op.execute("CREATE INDEX idx_dpa_version_published ON dpa_version (valid_from DESC, published_at DESC) WHERE published_at IS NOT NULL")
    op.execute(
        """
        CREATE FUNCTION public.hocx_dpa_version_immutable() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        BEGIN
            IF OLD.published_at IS NOT NULL THEN
                IF TG_OP = 'DELETE' THEN
                    RAISE EXCEPTION 'Veröffentlichte AVV-Version ist unveränderlich' USING ERRCODE = 'check_violation';
                END IF;
                IF NEW.version IS DISTINCT FROM OLD.version OR NEW.valid_from IS DISTINCT FROM OLD.valid_from
                   OR NEW.title IS DISTINCT FROM OLD.title OR NEW.body_markdown IS DISTINCT FROM OLD.body_markdown
                   OR NEW.source_ref IS DISTINCT FROM OLD.source_ref OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
                   OR NEW.published_at IS DISTINCT FROM OLD.published_at THEN
                    RAISE EXCEPTION 'Veröffentlichte AVV-Version ist unveränderlich' USING ERRCODE = 'check_violation';
                END IF;
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_dpa_version_immutable BEFORE UPDATE OR DELETE ON dpa_version "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_dpa_version_immutable()"
    )

    op.execute(
        """
        CREATE TABLE tenant_dpa_acceptance (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            dpa_version_id bigint NOT NULL REFERENCES dpa_version(id) ON DELETE RESTRICT,
            accepted_at timestamptz NOT NULL DEFAULT now(),
            accepted_by_user_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
            accepted_role text NOT NULL,
            content_sha256 text NOT NULL,
            CONSTRAINT uq_tenant_dpa_acceptance UNIQUE (tenant_id, dpa_version_id),
            CONSTRAINT ck_tenant_dpa_acceptance_role CHECK (length(accepted_role) BETWEEN 1 AND 200),
            CONSTRAINT ck_tenant_dpa_acceptance_sha CHECK (content_sha256 ~ '^[0-9a-f]{64}$')
        )
        """
    )
    op.execute("CREATE INDEX idx_tenant_dpa_acceptance_version ON tenant_dpa_acceptance (dpa_version_id)")
    op.execute("CREATE INDEX idx_tenant_dpa_acceptance_user ON tenant_dpa_acceptance (accepted_by_user_id) WHERE accepted_by_user_id IS NOT NULL")
    op.execute(
        """
        CREATE FUNCTION public.hocx_dpa_acceptance_immutable() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        BEGIN
            -- Einzige erlaubte Änderung: das Konto fällt weg (ON DELETE SET NULL bei Kontolöschung)
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.dpa_version_id IS DISTINCT FROM OLD.dpa_version_id
               OR NEW.accepted_at IS DISTINCT FROM OLD.accepted_at OR NEW.accepted_role IS DISTINCT FROM OLD.accepted_role
               OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
               OR (NEW.accepted_by_user_id IS NOT NULL AND NEW.accepted_by_user_id IS DISTINCT FROM OLD.accepted_by_user_id) THEN
                RAISE EXCEPTION 'Annahme des AVV ist ein Nachweis und unveränderlich' USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_dpa_acceptance_immutable BEFORE UPDATE ON tenant_dpa_acceptance "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_dpa_acceptance_immutable()"
    )
    op.execute(f"CREATE POLICY tenant_isolation ON public.tenant_dpa_acceptance FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.tenant_dpa_acceptance ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tenant_dpa_acceptance")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_dpa_acceptance_immutable()")
    op.execute("DROP TABLE IF EXISTS dpa_version")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_dpa_version_immutable()")
