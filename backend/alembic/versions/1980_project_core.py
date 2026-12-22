"""Projekt-Kern (1.19 P1)

Revision ID: 1980_project_core
Revises: 1970_business_partner
Create Date: 2026-12-22

Bau-Prüfung ``release-1.19/projekt-modul-BAU-PRUEFUNG.md`` Abschnitte 2.1/2.2/2.5, Zeile P1, Entscheide
22.12.2026. Kein Geld: Migration B (Buchung, Rechnung) folgt mit P3/GP3, Zeit mit P6.

* ``project_type`` (Projektart je Mandant; ``tenant_id`` NOT NULL, RLS ``tenant_isolation``, REVOKE für die
  externen Rollen). Fünf mitgelieferte Arten mit ``system_key`` (Lager, Anlass, Projekt allgemein,
  Kundenauftrag, Internes Projekt; Name übersetzt die Oberfläche, solange ``name`` leer ist) - für
  bestehende Mandanten hier, für neue über ``trg_tenant_seed_project_types``.
* ``project``: Nummer fortlaufend je Mandant (Trigger ``hocx_project_number`` unter
  ``PROJECT_NUMBER_LOCK_NAMESPACE`` je Mandant, Muster ``hocx_business_partner_number``; ein Import mit eigener
  Nummer behält sie), Mandant und Nummer fest (``hocx_project_guard``, HX006). ``UNIQUE (tenant_id, id)`` ist
  Ziel aller ``project_id``-Fremdschlüssel. ``partner_id`` ist ein echter mandantengleicher Fremdschlüssel auf
  ``business_partner`` (GP1); wird der Partner gelöscht (nur ohne Verweise, der Dienst zählt Projekte), fällt
  nur die Spalte (``SET NULL (partner_id)``). Leitung und Stellvertretung ebenso
  mandantengleich (``SET NULL``); der Kreis ohne ``SET NULL`` - fiele er weg, sähen plötzlich alle das Projekt
  (ein verwendeter Kreis lässt sich nur archivieren, ``reading_circle_service.delete_circle``).
  Budget-Felder sind einfache Zielwerte (kein Finanzbuchen).
* Typisierte Verknüpfungen (2.2, Migration A): ``project_id`` an ``event``, ``protocol``, ``template``,
  ``protocol_todo``, ``submission_assignment``, ``photo_album`` und ``stored_file`` (nur Kontext ``ablage``,
  CHECK), jeweils ``FOREIGN KEY (tenant_id, project_id) REFERENCES project (tenant_id, id) ON DELETE SET NULL
  (project_id)`` und Teilindex. Die Tabellen haben ihre RLS schon; keine Datenänderung.

Rechte ``projects.read``/``projects.manage`` (neuer Bereich «Projekte»): Standardrollen Präsident und
Schreiber (beide); ``admin`` hat ohnehin alle. Abo-Feature ``projects`` (neues Modul ``projects``) nur im
Katalog wie ``business_partners`` (1970): welche Pläne es bekommen, pflegt der Plattform-Admin.

Connector, Assistent, Abgabebox und Foto-Dienst haben auf den neuen Tabellen keine Rechte (REVOKE); neue
Funktionen sind nicht für PUBLIC ausführbar (REVOKE EXECUTE, Lehre #561).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "1980_project_core"
down_revision = "1970_business_partner"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Advisory-Lock-Namensraum (core/lock_ids.py PROJECT_NUMBER_LOCK_NAMESPACE); hier als Literal wie 1740/1970.
PROJECT_NUMBER_LOCK = 909101990

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
TABLES = ("project_type", "project")
FUNCTIONS = (
    "hocx_project_number()",
    "hocx_project_guard()",
    "hocx_seed_project_types(bigint)",
    "hocx_tenant_seed_project_types_trigger()",
)
# Typisierte Verknüpfungen (Bau-Prüfung 2.2, Migration A)
LINK_TABLES = ("event", "protocol", "template", "protocol_todo", "submission_assignment", "photo_album", "stored_file")

PERMISSIONS = ("projects.read", "projects.manage")
_FEATURE = ("projects", "Projekte", "Projekte und Anlässe mit Projektart, Leitung und verknüpften Terminen, Pendenzen und Protokollen")

TAB_KEYS = ("overview", "todos", "events", "protocols", "files", "photos", "submissions", "time", "finances", "history")
# (system_key, Begriff, Zeit an)
SYSTEM_TYPES = (
    ("camp", "event", False),
    ("event", "event", False),
    ("general", "project", False),
    ("customer_order", "order", True),
    ("internal", "project", False),
)


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv bzw. ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M1200 = _load("1200_event_attendance.py")
_MPARTNER = _load("1970_business_partner.py")

# Standardrollen wie permissions/catalog.json (system_roles): Stand Geschäftspartner plus die Projekt-Rechte.
_NEW_FOR_ROLE: dict[str, tuple[str, ...]] = {
    "president": ("projects.read", "projects.manage"),
    "writer": ("projects.read", "projects.manage"),
}
PREVIOUS_SYSTEM_ROLES: dict[str, tuple[str, ...]] = dict(_MPARTNER.SYSTEM_ROLES)
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    role: (*keys, *_NEW_FOR_ROLE.get(role, ())) for role, keys in PREVIOUS_SYSTEM_ROLES.items()
}


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


_TAB_ARRAY = "ARRAY[" + ", ".join(_quote(tab) for tab in TAB_KEYS) + "]::text[]"


# --- Trigger-Funktionen ------------------------------------------------------------------------

# Projektnummer fortlaufend je Mandant (unter Advisory-Lock: keine Doppelung bei Gleichzeitigkeit, keine
# Lücke durch einen parallelen Rollback).
PROJECT_NUMBER = f"""
CREATE OR REPLACE FUNCTION public.hocx_project_number() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.number IS NULL THEN
        PERFORM pg_advisory_xact_lock({PROJECT_NUMBER_LOCK}, NEW.tenant_id::integer);
        SELECT COALESCE(max(number), 0) + 1 INTO NEW.number FROM project WHERE tenant_id = NEW.tenant_id;
    END IF;
    RETURN NEW;
END
$$
"""

# Mandant und Nummer sind fest.
PROJECT_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_project_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.number IS DISTINCT FROM OLD.number THEN
        RAISE EXCEPTION 'project_immutable' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$
"""

_TYPE_VALUES = ", ".join(f"({_quote(key)}, {_quote(term)}, {str(time).lower()}, {index})" for index, (key, term, time) in enumerate(SYSTEM_TYPES))

# Mitgelieferte Projektarten eines Mandanten (idempotent; kein SECURITY DEFINER, fester search_path)
SEED_TYPES = f"""
CREATE OR REPLACE FUNCTION public.hocx_seed_project_types(p_tenant_id bigint) RETURNS void
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    INSERT INTO project_type (tenant_id, system_key, term, tabs, time_enabled, sort_index)
    SELECT p_tenant_id, v.key, v.term, {_TAB_ARRAY}, v.time_enabled, v.sort_index
      FROM (VALUES {_TYPE_VALUES}) AS v(key, term, time_enabled, sort_index)
    ON CONFLICT (tenant_id, system_key) DO NOTHING;
END
$$
"""

SEED_TYPES_TRIGGER = """
CREATE OR REPLACE FUNCTION public.hocx_tenant_seed_project_types_trigger() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    PERFORM public.hocx_seed_project_types(NEW.id);
    RETURN NEW;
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


def _project_type() -> None:
    op.execute(
        f"""
        CREATE TABLE public.project_type (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            system_key text,
            name text,
            term text NOT NULL DEFAULT 'project',
            tabs text[] NOT NULL DEFAULT {_TAB_ARRAY},
            time_enabled boolean NOT NULL DEFAULT false,
            approval_required boolean NOT NULL DEFAULT false,
            project_required_for_time boolean NOT NULL DEFAULT false,
            default_circle_id bigint,
            sort_index integer NOT NULL DEFAULT 0,
            archived_at timestamptz,
            lock_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_project_type_public_id UNIQUE (public_id),
            CONSTRAINT uq_project_type_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT uq_project_type_system_key UNIQUE (tenant_id, system_key),
            CONSTRAINT fk_project_type_circle FOREIGN KEY (tenant_id, default_circle_id)
                REFERENCES circle (tenant_id, id) ON DELETE SET NULL (default_circle_id),
            CONSTRAINT ck_project_type_system_key CHECK (
                system_key IS NULL OR system_key IN ('camp', 'event', 'general', 'customer_order', 'internal')
            ),
            CONSTRAINT ck_project_type_name CHECK (
                (name IS NOT NULL OR system_key IS NOT NULL) AND char_length(coalesce(name, '')) <= 100
            ),
            CONSTRAINT ck_project_type_term CHECK (term IN ('event', 'project', 'order', 'mandate')),
            CONSTRAINT ck_project_type_tabs CHECK (tabs <@ {_TAB_ARRAY} AND cardinality(tabs) >= 1),
            CONSTRAINT ck_project_type_sort CHECK (sort_index BETWEEN 0 AND 10000)
        )
        """  # sql-ok: feste Spaltenliste und Literale aus dieser Migration
    )
    op.execute("CREATE INDEX idx_project_type_tenant ON public.project_type (tenant_id, sort_index)")
    op.execute("CREATE INDEX idx_project_type_circle ON public.project_type (default_circle_id) WHERE default_circle_id IS NOT NULL")
    op.execute("CREATE INDEX idx_project_type_created_by ON public.project_type (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_project_type_updated_by ON public.project_type (updated_by) WHERE updated_by IS NOT NULL")
    _rls("project_type")
    op.execute(
        "CREATE TRIGGER trg_project_type_updated_at BEFORE UPDATE ON public.project_type "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )


def _project() -> None:
    op.execute(
        """
        CREATE TABLE public.project (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            number integer NOT NULL,
            title text NOT NULL,
            project_type_id bigint NOT NULL,
            status text NOT NULL DEFAULT 'planned',
            start_date date,
            end_date date,
            leader_user_id bigint,
            deputy_user_id bigint,
            partner_id bigint,
            location text,
            description text,
            tags text[] NOT NULL DEFAULT '{}'::text[],
            circle_id bigint,
            classification smallint NOT NULL DEFAULT 1,
            classification_min smallint NOT NULL DEFAULT 0,
            billing_mode text NOT NULL DEFAULT 'none',
            budget_minutes integer,
            budget_rappen bigint,
            closed_at timestamptz,
            closed_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            closed_reason text,
            reopened_at timestamptz,
            reopened_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            reopened_reason text,
            archived_at timestamptz,
            lock_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_project_public_id UNIQUE (public_id),
            CONSTRAINT uq_project_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT uq_project_number UNIQUE (tenant_id, number),
            CONSTRAINT fk_project_type FOREIGN KEY (tenant_id, project_type_id)
                REFERENCES project_type (tenant_id, id),
            CONSTRAINT fk_project_partner FOREIGN KEY (tenant_id, partner_id)
                REFERENCES business_partner (tenant_id, id) ON DELETE SET NULL (partner_id),
            CONSTRAINT fk_project_leader FOREIGN KEY (tenant_id, leader_user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (leader_user_id),
            CONSTRAINT fk_project_deputy FOREIGN KEY (tenant_id, deputy_user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (deputy_user_id),
            CONSTRAINT fk_project_circle FOREIGN KEY (tenant_id, circle_id)
                REFERENCES circle (tenant_id, id),
            CONSTRAINT ck_project_number CHECK (number BETWEEN 1 AND 999999999),
            CONSTRAINT ck_project_status CHECK (status IN ('planned', 'active', 'paused', 'closed', 'cancelled')),
            CONSTRAINT ck_project_ended CHECK ((status IN ('closed', 'cancelled')) = (closed_at IS NOT NULL)),
            CONSTRAINT ck_project_archived CHECK (archived_at IS NULL OR status IN ('closed', 'cancelled')),
            CONSTRAINT ck_project_dates CHECK (start_date IS NULL OR end_date IS NULL OR end_date >= start_date),
            CONSTRAINT ck_project_billing_mode CHECK (billing_mode IN ('none', 'effort')),
            CONSTRAINT ck_project_budget CHECK (
                (budget_minutes IS NULL OR budget_minutes BETWEEN 0 AND 100000000)
                AND (budget_rappen IS NULL OR budget_rappen BETWEEN 0 AND 99999999999999)
            ),
            CONSTRAINT ck_project_classification CHECK (classification BETWEEN 0 AND 2),
            CONSTRAINT ck_project_classification_min CHECK (classification_min BETWEEN 0 AND 2),
            CONSTRAINT ck_project_tags CHECK (cardinality(tags) <= 20),
            CONSTRAINT ck_project_lengths CHECK (
                char_length(title) BETWEEN 1 AND 200 AND char_length(coalesce(location, '')) <= 200
                AND char_length(coalesce(description, '')) <= 4000
                AND char_length(coalesce(closed_reason, '')) <= 1000 AND char_length(coalesce(reopened_reason, '')) <= 1000
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_project_tenant_status ON public.project (tenant_id, status, number)")
    for column in ("project_type_id", "partner_id", "leader_user_id", "deputy_user_id", "circle_id",
                   "closed_by", "reopened_by", "created_by", "updated_by"):
        op.execute(
            f"CREATE INDEX idx_project_{column} ON public.project ({column}) WHERE {column} IS NOT NULL"
        )  # sql-ok: feste Spaltennamen aus dieser Migration
    _rls("project")
    op.execute(PROJECT_NUMBER)
    op.execute(
        "CREATE TRIGGER trg_project_number BEFORE INSERT ON public.project "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_project_number()"
    )
    op.execute(PROJECT_GUARD)
    op.execute(
        "CREATE TRIGGER trg_project_guard BEFORE UPDATE ON public.project "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_project_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_project_updated_at BEFORE UPDATE ON public.project "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )


def _links() -> None:
    """``project_id`` an den sieben Tabellen (alle bisher ohne Wert: kein Validieren grosser Bestände)."""
    for table in LINK_TABLES:
        op.execute(f"ALTER TABLE public.{table} ADD COLUMN project_id bigint")  # sql-ok: feste Tabellennamen
        op.execute(
            f"ALTER TABLE public.{table} ADD CONSTRAINT fk_{table}_project FOREIGN KEY (tenant_id, project_id) "
            f"REFERENCES public.project (tenant_id, id) ON DELETE SET NULL (project_id)"
        )  # sql-ok: feste Tabellennamen
        op.execute(
            f"CREATE INDEX idx_{table}_project ON public.{table} (project_id) WHERE project_id IS NOT NULL"
        )  # sql-ok: feste Tabellennamen
    # Dateien an Protokoll/Abgabe erben das Projekt über ihr Elternobjekt (2.2): nur die Ablage trägt es selbst
    op.execute(
        "ALTER TABLE public.stored_file ADD CONSTRAINT ck_stored_file_project_context "
        "CHECK (project_id IS NULL OR context_type = 'ablage')"
    )


def _seed_types() -> None:
    op.execute(SEED_TYPES)
    op.execute(SEED_TYPES_TRIGGER)
    op.execute(
        "CREATE TRIGGER trg_tenant_seed_project_types AFTER INSERT ON public.tenant "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_tenant_seed_project_types_trigger()"
    )
    # Bestand: die mitgelieferten Arten für alle Mandanten (Migration läuft als Eigentümer, ohne RLS-Bindung)
    op.execute("SELECT public.hocx_seed_project_types(id) FROM public.tenant")


def _revoke_functions() -> None:
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen
    # Die Seed-Funktion ruft der Mandanten-Trigger als normale Funktion auf (Rechte der einfügenden Rolle):
    # die App-Rolle legt Mandanten an (Plattform-Admin, Klon, Import) und braucht EXECUTE.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_app') THEN "
        "GRANT EXECUTE ON FUNCTION public.hocx_seed_project_types(bigint) TO hocx_app; END IF; END $$"
    )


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
    # Neuanlage plus leere Spalten. SET CONSTRAINTS sauber, weil das Deploy mehrere Migrationen in EINER
    # Transaktion fährt (ALTER TABLE auf Tabellen mit zurückgestellten Triggern).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _project_type()
    _project()
    _links()
    _seed_types()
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
    op.execute("DROP TRIGGER IF EXISTS trg_tenant_seed_project_types ON public.tenant")
    op.execute("ALTER TABLE public.stored_file DROP CONSTRAINT IF EXISTS ck_stored_file_project_context")
    for table in LINK_TABLES:
        op.execute(f"ALTER TABLE public.{table} DROP COLUMN IF EXISTS project_id")  # sql-ok: feste Tabellennamen
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS public.{table}")  # sql-ok: feste Tabellennamen
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")
