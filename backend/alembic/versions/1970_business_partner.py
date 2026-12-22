"""Geschäftspartner-Stammsatz (1.19 GP1)

Revision ID: 1970_business_partner
Revises: 1960_document_text_search
Create Date: 2026-12-22

Bau-Prüfung ``release-1.19/geschaeftspartner-BAU-PRUEFUNG.md`` Abschnitt 2.1/2.3, Entscheide 22.12.2026
(E2 b, E5 c). Reine Neuanlage, keine Finanztabelle berührt (Rechnung an Partner folgt mit GP3):

* ``business_partner`` (mandantenweit, nicht je Buch; ``tenant_id`` NOT NULL, RLS ``tenant_isolation``,
  REVOKE für die externen Rollen). ``UNIQUE (tenant_id, id)`` ist Ziel der mandantengleichen
  Fremdschlüssel von GP3 (``invoice.partner_id``), GP6 (Lieferantenrechnung) und dem Projekt-Modul
  (``project.partner_id``).
  - Mitglieds-Partner (``member_user_id``, mandantengleicher FK auf ``app_user``, eindeutig je Mandant)
    tragen **keine** eigenen Namen/Adressen/E-Mail/Sprache (CHECK ``ck_business_partner_member_no_own_data``):
    gelesen wird aus ``app_user``/``person_contact`` - ein Adressstamm (F2). Wird das Mitglied
    gelöscht, fällt sein Partner-Datensatz mit (CASCADE; ab GP3 verhindert ein RESTRICT von
    ``invoice.partner_id`` das Löschen, dann wird anonymisiert).
  - Partnernummer ``number`` fortlaufend je Mandant (Trigger ``hocx_business_partner_number`` unter
    ``PARTNER_NUMBER_LOCK_NAMESPACE`` je Mandant; ein Import mit eigener Nummer behält sie).
  - IBAN nur mit Rolle ``creditor`` oder ``supplier`` (zurückgestellter Constraint-Trigger, weil die
    Rollen in einer eigenen Tabelle stehen).
  - Anonymisiert (``anonymized_at``): alle Personendaten leer, Status archiviert (CHECK).
* ``business_partner_role`` (``debtor`` | ``creditor`` | ``customer`` | ``supplier``; PK Partner + Rolle;
  eigene ``tenant_id`` + RLS, mandantengleicher FK auf den Partner).
* ``business_partner_external_link`` (Verknüpfung zu hitobito, GP5): eindeutig je Mandant, Verbindung,
  Art und externer ID; mandantengleiche FKs auf Partner und Verbindung.

Rechte ``partners.read``/``partners.manage`` (Entscheid E2 b): Standardrollen Kassier (beide) und
Präsident (lesen); ``admin`` hat ohnehin alle. Privatadressen verlangen zusätzlich
``participants.contact_details`` (Dienst, nicht DB). Abo-Feature ``business_partners`` nur im Katalog
(wie ``invoicing``, 1740): welche Pläne es bekommen, pflegt der Plattform-Admin.

Connector, Assistent, Abgabebox und Foto-Dienst haben keine Rechte (REVOKE); neue Funktionen sind nicht
für PUBLIC ausführbar (REVOKE EXECUTE, Lehre #561).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "1970_business_partner"
down_revision = "1960_document_text_search"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Advisory-Lock-Namensraum (core/lock_ids.py PARTNER_NUMBER_LOCK_NAMESPACE); hier als Literal wie 1740.
PARTNER_NUMBER_LOCK = 909101960

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
TABLES = ("business_partner", "business_partner_role", "business_partner_external_link")
FUNCTIONS = (
    "hocx_business_partner_number()",
    "hocx_business_partner_guard()",
    "hocx_business_partner_iban_check()",
)

PERMISSIONS = ("partners.read", "partners.manage")
_FEATURE = ("business_partners", "Geschäftspartner", "Stammsatz für Debitoren, Kreditoren, Kunden und Lieferanten")


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv, ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M1200 = _load("1200_event_attendance.py")
_M1620 = _load("1620_assistant_a2.py")

# Standardrollen wie permissions/catalog.json (system_roles): Stand 1620 plus die Partner-Rechte.
_NEW_FOR_ROLE: dict[str, tuple[str, ...]] = {"kassier": ("partners.read", "partners.manage"), "president": ("partners.read",)}
PREVIOUS_SYSTEM_ROLES: dict[str, tuple[str, ...]] = dict(_M1620.SYSTEM_ROLES)
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    role: (*keys, *_NEW_FOR_ROLE.get(role, ())) for role, keys in PREVIOUS_SYSTEM_ROLES.items()
}


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


# --- Trigger-Funktionen ------------------------------------------------------------------------

# Partnernummer fortlaufend je Mandant (unter Advisory-Lock, keine Doppelung bei Gleichzeitigkeit).
PARTNER_NUMBER = f"""
CREATE OR REPLACE FUNCTION public.hocx_business_partner_number() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.number IS NULL THEN
        PERFORM pg_advisory_xact_lock({PARTNER_NUMBER_LOCK}, NEW.tenant_id::integer);
        SELECT COALESCE(max(number), 0) + 1 INTO NEW.number FROM business_partner WHERE tenant_id = NEW.tenant_id;
    END IF;
    RETURN NEW;
END
$$
"""

# Mandant und Nummer sind fest; ein anonymisierter Partner bleibt anonymisiert.
PARTNER_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_business_partner_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.number IS DISTINCT FROM OLD.number THEN
        RAISE EXCEPTION 'business_partner_immutable' USING ERRCODE = 'HX006';
    END IF;
    IF OLD.anonymized_at IS NOT NULL AND NEW.anonymized_at IS DISTINCT FROM OLD.anonymized_at THEN
        RAISE EXCEPTION 'business_partner_anonymized' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$
"""

# IBAN nur bei Rolle Kreditor/Lieferant. Zurückgestellt (Ende der Transaktion), weil Partner und
# Rollen nacheinander geschrieben werden. Feuert auf dem Partner (IBAN gesetzt/geändert) und auf der
# Rolle (Rolle entfernt oder geändert). Läuft im Kontext der schreibenden Sitzung (RLS): ohne Mandant
# sähe EXISTS nichts - ohne Mandant scheitert aber schon das Schreiben selbst (fail closed, 0900).
PARTNER_IBAN_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_business_partner_iban_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_partner bigint;
BEGIN
    IF TG_TABLE_NAME = 'business_partner' THEN
        v_partner := NEW.id;
    ELSE
        v_partner := OLD.partner_id;
    END IF;
    IF EXISTS (
        SELECT 1 FROM business_partner p
         WHERE p.id = v_partner AND p.iban IS NOT NULL
           AND NOT EXISTS (
               SELECT 1 FROM business_partner_role r
                WHERE r.partner_id = p.id AND r.role IN ('creditor', 'supplier')
           )
    ) THEN
        RAISE EXCEPTION 'business_partner_iban_needs_creditor' USING ERRCODE = 'HX003';
    END IF;
    RETURN NULL;
END
$$
"""


# --- Tabellen ----------------------------------------------------------------------------------

def _rls(table: str) -> None:
    op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy, feste Tabelle
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabelle
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


# Personendaten eines Partners (leer bei Mitglieds-Partnern und nach dem Anonymisieren)
_OWN_FIELDS = ("name", "first_name", "last_name", "address_extra", "street", "building_number", "postal_code",
               "town", "country", "email", "language")
_ALL_EMPTY = " AND ".join(f"{field} IS NULL" for field in _OWN_FIELDS)


def _business_partner() -> None:
    op.execute(
        f"""
        CREATE TABLE public.business_partner (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            number integer NOT NULL,
            kind text NOT NULL,
            member_user_id bigint,
            name text,
            first_name text,
            last_name text,
            address_extra text,
            street text,
            building_number text,
            postal_code text,
            town text,
            country text,
            email text,
            language text,
            iban text,
            note text,
            source text NOT NULL DEFAULT 'manual',
            status text NOT NULL DEFAULT 'active',
            archived_at timestamptz,
            anonymized_at timestamptz,
            lock_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_business_partner_public_id UNIQUE (public_id),
            CONSTRAINT uq_business_partner_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT uq_business_partner_number UNIQUE (tenant_id, number),
            CONSTRAINT fk_business_partner_member FOREIGN KEY (tenant_id, member_user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_business_partner_number CHECK (number BETWEEN 1 AND 999999999),
            CONSTRAINT ck_business_partner_kind CHECK (kind IN ('person', 'organization')),
            CONSTRAINT ck_business_partner_source CHECK (source IN ('manual', 'hitobito', 'invoice_history')),
            CONSTRAINT ck_business_partner_status CHECK (status IN ('active', 'archived')),
            CONSTRAINT ck_business_partner_archived CHECK ((status = 'archived') = (archived_at IS NOT NULL)),
            CONSTRAINT ck_business_partner_member_no_own_data CHECK (
                member_user_id IS NULL OR (kind = 'person' AND {_ALL_EMPTY})
            ),
            CONSTRAINT ck_business_partner_name CHECK (
                anonymized_at IS NOT NULL OR member_user_id IS NOT NULL
                OR (kind = 'organization' AND name IS NOT NULL AND first_name IS NULL AND last_name IS NULL)
                OR (kind = 'person' AND name IS NULL AND (first_name IS NOT NULL OR last_name IS NOT NULL))
            ),
            CONSTRAINT ck_business_partner_anonymized CHECK (
                anonymized_at IS NULL OR (
                    status = 'archived' AND member_user_id IS NULL AND iban IS NULL AND note IS NULL AND {_ALL_EMPTY}
                )
            ),
            CONSTRAINT ck_business_partner_country CHECK (country IS NULL OR country ~ '^[A-Z]{{2}}$'),
            CONSTRAINT ck_business_partner_language CHECK (language IS NULL OR language IN ('de', 'fr', 'it', 'en')),
            CONSTRAINT ck_business_partner_iban CHECK (iban IS NULL OR iban ~ '^[A-Z]{{2}}[0-9]{{2}}[A-Z0-9]{{11,30}}$'),
            CONSTRAINT ck_business_partner_lengths CHECK (
                char_length(coalesce(name, '')) <= 70 AND char_length(coalesce(first_name, '')) <= 70
                AND char_length(coalesce(last_name, '')) <= 70 AND char_length(coalesce(address_extra, '')) <= 70
                AND char_length(coalesce(street, '')) <= 70 AND char_length(coalesce(building_number, '')) <= 16
                AND char_length(coalesce(postal_code, '')) <= 16 AND char_length(coalesce(town, '')) <= 35
                AND char_length(coalesce(email, '')) <= 254 AND char_length(coalesce(note, '')) <= 2000
            )
        )
        """  # sql-ok: feste Spaltenliste aus dieser Migration
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_business_partner_member ON public.business_partner (tenant_id, member_user_id) "
        "WHERE member_user_id IS NOT NULL"
    )
    op.execute("CREATE INDEX idx_business_partner_tenant ON public.business_partner (tenant_id, status, number)")
    op.execute("CREATE INDEX idx_business_partner_created_by ON public.business_partner (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_business_partner_updated_by ON public.business_partner (updated_by) WHERE updated_by IS NOT NULL")
    _rls("business_partner")
    op.execute(PARTNER_NUMBER)
    op.execute(
        "CREATE TRIGGER trg_business_partner_number BEFORE INSERT ON public.business_partner "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_business_partner_number()"
    )
    op.execute(PARTNER_GUARD)
    op.execute(
        "CREATE TRIGGER trg_business_partner_guard BEFORE UPDATE ON public.business_partner "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_business_partner_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_business_partner_updated_at BEFORE UPDATE ON public.business_partner "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )


def _business_partner_role() -> None:
    op.execute(
        """
        CREATE TABLE public.business_partner_role (
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            partner_id bigint NOT NULL,
            role text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT pk_business_partner_role PRIMARY KEY (partner_id, role),
            CONSTRAINT fk_business_partner_role_partner FOREIGN KEY (tenant_id, partner_id)
                REFERENCES business_partner (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_business_partner_role CHECK (role IN ('debtor', 'creditor', 'customer', 'supplier'))
        )
        """
    )
    op.execute("CREATE INDEX idx_business_partner_role_tenant ON public.business_partner_role (tenant_id, role)")
    op.execute("CREATE INDEX idx_business_partner_role_created_by ON public.business_partner_role (created_by) WHERE created_by IS NOT NULL")
    _rls("business_partner_role")


def _business_partner_external_link() -> None:
    op.execute(
        """
        CREATE TABLE public.business_partner_external_link (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            partner_id bigint NOT NULL,
            connection_id uuid NOT NULL,
            external_kind text NOT NULL,
            external_id text NOT NULL,
            last_seen_on date,
            applied_values jsonb NOT NULL DEFAULT '{}'::jsonb,
            state text NOT NULL DEFAULT 'linked',
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_business_partner_external_link UNIQUE (tenant_id, connection_id, external_kind, external_id),
            CONSTRAINT fk_business_partner_external_link_partner FOREIGN KEY (tenant_id, partner_id)
                REFERENCES business_partner (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_business_partner_external_link_connection FOREIGN KEY (tenant_id, connection_id)
                REFERENCES integration_connection (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_business_partner_external_link_kind CHECK (external_kind IN ('person', 'household')),
            CONSTRAINT ck_business_partner_external_link_state CHECK (state IN ('linked', 'missing', 'ignored')),
            CONSTRAINT ck_business_partner_external_link_id CHECK (char_length(external_id) BETWEEN 1 AND 200),
            CONSTRAINT ck_business_partner_external_link_values CHECK (jsonb_typeof(applied_values) = 'object')
        )
        """
    )
    op.execute("CREATE INDEX idx_business_partner_external_link_partner ON public.business_partner_external_link (partner_id)")
    _rls("business_partner_external_link")
    op.execute(
        "CREATE TRIGGER trg_business_partner_external_link_updated_at BEFORE UPDATE ON public.business_partner_external_link "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )


def _iban_check() -> None:
    op.execute(PARTNER_IBAN_CHECK)
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_business_partner_iban AFTER INSERT OR UPDATE OF iban ON public.business_partner "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_business_partner_iban_check()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_business_partner_role_iban AFTER DELETE OR UPDATE ON public.business_partner_role "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_business_partner_iban_check()"
    )


def _revoke_functions() -> None:
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen


def _rights_and_feature() -> None:
    code, name, description = _FEATURE
    op.execute(
        f"INSERT INTO feature (code, name, description) VALUES ({_quote(code)}, {_quote(name)}, {_quote(description)}) "  # sql-ok: Literale aus dieser Migration
        "ON CONFLICT (code) DO NOTHING"
    )
    for key in PERMISSIONS:
        op.execute(f"INSERT INTO permission (key) VALUES ({_quote(key)}) ON CONFLICT DO NOTHING")  # sql-ok: Literal aus dieser Migration
    # Bestehende Standardrollen aller Mandanten (eigene Rollen vergibt der Admin selbst)
    for role, keys in _NEW_FOR_ROLE.items():
        for key in keys:
            op.execute(
                "INSERT INTO public.tenant_role_permission (role_id, permission_key) "
                f"SELECT r.id, {_quote(key)} FROM public.tenant_role r WHERE r.system_key = {_quote(role)} "  # sql-ok: Literale aus dieser Migration
                "ON CONFLICT DO NOTHING"
            )
    op.execute(_M1200._seed_function(SYSTEM_ROLES))


def upgrade() -> None:
    # Reine Neuanlage. SET CONSTRAINTS sauber, weil das Deploy mehrere Migrationen in EINER
    # Transaktion fährt.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _business_partner()
    _business_partner_role()
    _business_partner_external_link()
    _iban_check()
    _revoke_functions()
    _rights_and_feature()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(_M1200._seed_function(PREVIOUS_SYSTEM_ROLES))
    for key in PERMISSIONS:
        op.execute(f"DELETE FROM tenant_role_permission WHERE permission_key = {_quote(key)}")  # sql-ok: Literal aus dieser Migration
        op.execute(f"DELETE FROM permission WHERE key = {_quote(key)}")  # sql-ok: Literal aus dieser Migration
    for table, column in (("tenant_feature", "feature_code"), ("plan_feature", "feature_code"), ("feature", "code")):
        op.execute(f"DELETE FROM {table} WHERE {column} = {_quote(_FEATURE[0])}")  # sql-ok: feste Bezeichner und Literal
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS public.{table}")  # sql-ok: feste Tabellennamen
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")
