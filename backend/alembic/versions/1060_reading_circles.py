"""Lesekreise (Kreise) - hocX 1.15, Paket K2.

Ein **Kreis** ist eine benannte Gruppe aus Rollen und Personen eines Mandanten (z. B. «Vorstand»,
«TK»). Das Objekt ist bewusst neutral benannt (Entscheid Q2 vom 11.12.2026): Lesen ist die erste
Verwendung (Lesekreis eines Protokolls); die Anwesenheit je Termin wird denselben Kreis später als
Einladungskreis nutzen, mit eigener Zuordnung am Termin. Die Mitgliederart (``kind``) ist
erweiterbar (später z. B. «Teilnehmende der Sitzungsvorlage», «Listen-Personenspalte»); in 1.15
gibt es nur ``role`` und ``user``.

Schema:

- ``circle`` (``tenant_id`` NOT NULL, RLS ``tenant_isolation``): Name, Beschreibung,
  ``archived_at`` (archivierte Kreise wirken weiter, sind aber nicht mehr wählbar).
- ``circle_member`` (eigene ``tenant_id``, RLS): genau ein Ziel je Art (CHECK); zusammengesetzte
  Fremdschlüssel über ``tenant_id`` auf ``circle``, ``tenant_role`` und ``app_user`` - kein Mitglied
  und kein Kreis aus einem fremden Mandanten, auch nicht über eine erratene ID.
- ``template.default_reading_circle_id``: Standard-Lesekreis der Sitzungsvorlage.
- ``protocol.reading_circle_id``: Lesekreis des Protokolls. **NULL = bisherige Regel** (Entscheid
  F4 B); gesetzt = für Leser ohne «Entwürfe ansehen» allein massgebend, und nur abgeschlossene
  Protokolle (der Kreis sieht keine Entwürfe, F5 A). Regel: ``services/protocol_read_scope.py``.
- Beide Verweise ohne ON DELETE-Aktion (NO ACTION): ein verwendeter Kreis lässt sich nicht löschen,
  nur archivieren - ein Löschen setzte sonst Protokolle stillschweigend auf die (weitere) alte Regel
  zurück. Beim Löschen des Mandanten fallen alle Zeilen in derselben Anweisung weg.
- Trigger ``trg_protocol_default_reading_circle``: ein neues Protokoll übernimmt den Standardkreis
  seiner Vorlage, wenn es selbst keinen mitbringt - für jeden Weg, der Protokolle anlegt (Editor,
  Word-Import, Folgeprotokoll), damit keiner den Kreis vergisst und das Protokoll weiter sichtbar
  wäre als vorgesehen.
- Neues Recht ``reading_circles.manage`` (Kreise anlegen und Mitglieder pflegen, MFA-pflichtig).
  Standard nur ``admin`` (hat alle Rechte, keine Zeilen); ``hocx_seed_tenant_roles`` bleibt.
- ``hocx_connector`` liest beide Tabellen (Kreis-Mitgliedschaft der Person bei jedem Aufruf: der
  Connector darf nie mehr sehen als die Person).

Bestand: kein Protokoll und keine Vorlage bekommt einen Kreis (keine Sichtänderung beim Update).

Revision ID: 1060_reading_circles
Revises: 1050_p5_integrity_versions
Create Date: 2026-12-11
"""

from __future__ import annotations

from alembic import op

revision = "1060_reading_circles"
down_revision = "1050_p5_integrity_versions"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
CONNECTOR = "hocx_connector"


def _if_role(role: str, statement: str) -> str:
    return (
        f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "  # sql-ok: feste Rollennamen
        f"{statement}; END IF; END $$"
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE circle (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            name text NOT NULL,
            description text,
            archived_at timestamptz,
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_circle_public_id UNIQUE (public_id),
            CONSTRAINT uq_circle_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT ck_circle_name CHECK (char_length(btrim(name)) BETWEEN 1 AND 120),
            CONSTRAINT ck_circle_description CHECK (description IS NULL OR char_length(description) <= 1000)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_circle_tenant_name ON circle (tenant_id, lower(btrim(name)))")
    op.execute(
        """
        CREATE TABLE circle_member (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL,
            circle_id bigint NOT NULL,
            kind text NOT NULL,
            role_id bigint,
            user_id bigint,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_circle_member_circle FOREIGN KEY (tenant_id, circle_id)
                REFERENCES circle (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_circle_member_role FOREIGN KEY (tenant_id, role_id)
                REFERENCES tenant_role (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_circle_member_user FOREIGN KEY (tenant_id, user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_circle_member_kind CHECK (
                (kind = 'role' AND role_id IS NOT NULL AND user_id IS NULL)
                OR (kind = 'user' AND user_id IS NOT NULL AND role_id IS NULL)
            )
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_circle_member_role ON circle_member (circle_id, role_id) WHERE role_id IS NOT NULL")
    op.execute("CREATE UNIQUE INDEX uq_circle_member_user ON circle_member (circle_id, user_id) WHERE user_id IS NOT NULL")
    op.execute("CREATE INDEX idx_circle_member_tenant ON circle_member (tenant_id)")
    op.execute("CREATE INDEX idx_circle_member_role ON circle_member (role_id) WHERE role_id IS NOT NULL")
    op.execute("CREATE INDEX idx_circle_member_user ON circle_member (user_id) WHERE user_id IS NOT NULL")
    for table in ("circle", "circle_member"):
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Namen
        op.execute(_if_role(CONNECTOR, f"GRANT SELECT ON TABLE public.{table} TO {CONNECTOR}"))

    # Verwendung «lesen»: Standard der Vorlage, Kreis des Protokolls (beide ohne Rewrite: NULL)
    op.execute("ALTER TABLE template ADD COLUMN default_reading_circle_id bigint")
    op.execute(
        "ALTER TABLE template ADD CONSTRAINT fk_template_default_reading_circle "
        "FOREIGN KEY (tenant_id, default_reading_circle_id) REFERENCES circle (tenant_id, id)"
    )
    op.execute("CREATE INDEX idx_template_default_reading_circle ON template (default_reading_circle_id) WHERE default_reading_circle_id IS NOT NULL")
    op.execute("ALTER TABLE protocol ADD COLUMN reading_circle_id bigint")
    op.execute(
        "ALTER TABLE protocol ADD CONSTRAINT fk_protocol_reading_circle "
        "FOREIGN KEY (tenant_id, reading_circle_id) REFERENCES circle (tenant_id, id)"
    )
    op.execute("CREATE INDEX idx_protocol_reading_circle ON protocol (reading_circle_id) WHERE reading_circle_id IS NOT NULL")

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_protocol_default_reading_circle() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        BEGIN
            IF NEW.reading_circle_id IS NULL THEN
                SELECT t.default_reading_circle_id INTO NEW.reading_circle_id
                  FROM template t
                 WHERE t.id = NEW.template_id AND t.tenant_id = NEW.tenant_id;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_protocol_default_reading_circle BEFORE INSERT ON public.protocol "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_protocol_default_reading_circle()"
    )

    op.execute("INSERT INTO permission (key) VALUES ('reading_circles.manage') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM tenant_role_permission WHERE permission_key = 'reading_circles.manage'")
    op.execute("DELETE FROM permission WHERE key = 'reading_circles.manage'")
    op.execute("DROP TRIGGER IF EXISTS trg_protocol_default_reading_circle ON public.protocol")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_protocol_default_reading_circle()")
    op.execute("ALTER TABLE protocol DROP COLUMN IF EXISTS reading_circle_id")
    op.execute("ALTER TABLE template DROP COLUMN IF EXISTS default_reading_circle_id")
    op.execute("DROP TABLE IF EXISTS circle_member")
    op.execute("DROP TABLE IF EXISTS circle")
