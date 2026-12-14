"""Kontaktdaten der Personen (hocX 1.17, P1; Konzept personen-listen-KONZEPT-v2, Abschnitt 4).

Schema:

- ``person_contact`` (1:1 zur Person, ``tenant_id`` NOT NULL, RLS ``tenant_isolation``): Geburtsdatum,
  Telefon (Mobile und weitere Nummer, gespeichert als E.164 ``+41791234567``), Adresse (Zusatz,
  Strasse und Nr., PLZ, Ort, Land als ISO-Code), ``updated_at/by``. Fremdschlüssel über
  ``(tenant_id, user_id)`` auf ``app_user`` mit ``ON DELETE CASCADE``: Löschen der Person löscht ihre
  Kontaktdaten.
- ``person_contact_change`` (Verlauf mit alten Werten, RLS ``tenant_isolation``): je Änderung eines
  Felds alter und neuer Wert, wer (``actor_id``, ``SET NULL``), über welchen Weg (``source``), wann.
  Fällt mit der Person (CASCADE).
- ``app_user.nickname`` (Übername, bis 60 Zeichen): für alle Mitglieder sichtbar, steht beim Namen
  und wird von der Namensmaskierung des Connectors gelesen (darum auf ``app_user``, Abweichung im
  Konzept begründet). Sein Verlauf steht in ``person_contact_change``.
- ``tenant_retention_policy.contact_history_months``: Aufbewahrung des Verlaufs; NULL = unbegrenzt
  (ab Werk, Entscheid R5). Der Job ``contact_history_purge`` löscht ältere Verlaufszeilen nur, wenn ein
  Wert gesetzt ist; der letzte Stand bleibt.

Kein GRANT für ``hocx_connector``, ``hocx_abgabebox`` und ``hocx_photo_worker`` auf die beiden neuen
Tabellen (Standardrechte gibt es nur für ``hocx_app``; ``tests/test_person_contact.py`` prüft das).
Keine Datenmigration: es gibt keinen Bestand.

Revision ID: 1500_person_contact
Revises: 1440_circle_source_filter_option
Create Date: 2026-12-14
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op

revision = "1500_person_contact"
down_revision = "1440_circle_source_filter_option"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

FIELDS = ("nickname", "birthdate", "phone_mobile", "phone_other", "address_extra", "street", "zip", "town", "country")
SOURCES = ("self", "manual", "import", "hitobito", "retention")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.execute("ALTER TABLE public.app_user ADD COLUMN nickname text, "
               "ADD CONSTRAINT ck_app_user_nickname CHECK (nickname IS NULL OR char_length(nickname) BETWEEN 1 AND 60)")
    op.execute(
        "ALTER TABLE public.tenant_retention_policy ADD COLUMN contact_history_months smallint, "
        "ADD CONSTRAINT ck_tenant_retention_contact_history CHECK (contact_history_months IS NULL OR contact_history_months BETWEEN 1 AND 600)"
    )
    op.execute(
        r"""
        CREATE TABLE person_contact (
            user_id bigint PRIMARY KEY,
            tenant_id bigint NOT NULL,
            birthdate date,
            phone_mobile text,
            phone_other text,
            address_extra text,
            street text,
            zip text,
            town text,
            country text,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT fk_person_contact_user FOREIGN KEY (tenant_id, user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_person_contact_birthdate CHECK (birthdate IS NULL OR birthdate >= DATE '1900-01-01'),
            CONSTRAINT ck_person_contact_phone_mobile CHECK (phone_mobile IS NULL OR phone_mobile ~ '^\+[1-9][0-9]{6,14}$'),
            CONSTRAINT ck_person_contact_phone_other CHECK (phone_other IS NULL OR phone_other ~ '^\+[1-9][0-9]{6,14}$'),
            CONSTRAINT ck_person_contact_country CHECK (country IS NULL OR country ~ '^[A-Z]{2}$'),
            CONSTRAINT ck_person_contact_lengths CHECK (
                char_length(coalesce(address_extra, '')) <= 200 AND char_length(coalesce(street, '')) <= 200
                AND char_length(coalesce(zip, '')) <= 20 AND char_length(coalesce(town, '')) <= 100
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_person_contact_tenant ON person_contact (tenant_id)")
    op.execute(
        f"""
        CREATE TABLE person_contact_change (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL,
            user_id bigint NOT NULL,
            field text NOT NULL,
            old_value text,
            new_value text,
            actor_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
            source text NOT NULL,
            changed_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_person_contact_change_user FOREIGN KEY (tenant_id, user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_person_contact_change_field CHECK (field IN ({_in(FIELDS)})),
            CONSTRAINT ck_person_contact_change_source CHECK (source IN ({_in(SOURCES)})),
            CONSTRAINT ck_person_contact_change_values CHECK (
                char_length(coalesce(old_value, '')) <= 200 AND char_length(coalesce(new_value, '')) <= 200
            )
        )
        """  # sql-ok: feste Literale aus dieser Migration
    )
    op.execute("CREATE INDEX idx_person_contact_change_user ON person_contact_change (tenant_id, user_id, changed_at)")
    op.execute("CREATE INDEX idx_person_contact_change_age ON person_contact_change (tenant_id, changed_at)")
    op.execute("CREATE INDEX idx_person_contact_change_actor ON person_contact_change (actor_id) WHERE actor_id IS NOT NULL")
    op.execute("CREATE INDEX idx_person_contact_updated_by ON person_contact (updated_by) WHERE updated_by IS NOT NULL")
    for table in ("person_contact", "person_contact_change"):
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Namen
        # Ausdrücklich: Connector, Abgabebox und Foto-Dienst lesen Kontaktdaten nie (auch falls ein
        # früherer Stand Standardrechte vergeben hätte)
        for role in ("hocx_connector", "hocx_abgabebox", "hocx_photo_worker"):
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
            )  # sql-ok: feste Rollen- und Tabellennamen


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.person_contact_change")
    op.execute("DROP TABLE IF EXISTS public.person_contact")
    op.execute("ALTER TABLE public.tenant_retention_policy DROP CONSTRAINT IF EXISTS ck_tenant_retention_contact_history, "
               "DROP COLUMN IF EXISTS contact_history_months")
    op.execute("ALTER TABLE public.app_user DROP CONSTRAINT IF EXISTS ck_app_user_nickname, DROP COLUMN IF EXISTS nickname")
