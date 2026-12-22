"""Zeiterfassung (1.19 P6)

Revision ID: 2010_time_tracking
Revises: 2000_project_core
Create Date: 2026-12-22

Bau-Prüfung ``release-1.19/projekt-modul-BAU-PRUEFUNG.md`` Abschnitte 2.1 (Zeit), 2.5, Zeile P6, Entscheide
22.12.2026 (2: Viertelstunde je Eintrag, je Organisation auf 6 Minuten umstellbar; 8: keine internen
Kostensätze - es gibt nur den Verrechnungssatz je Tätigkeit). Nur Backend; die Oberfläche folgt mit P7, die
Verrechnung (Status ``billed``) mit P8.

* ``time_settings``: eine Zeile je Mandant (Rundungseinheit 15 oder 6 Minuten). Fehlt sie, gilt 15.
* ``activity_type`` (Tätigkeit): Name, Standard «verrechenbar», **Grundsatz** in Rappen je Stunde.
* ``activity_rate``: Satz-Historie und Übersteuerung (gültig ab; ohne Bezug = neuer Grundsatz, sonst je
  Projekt ODER je Geschäftspartner). Der Dienst wählt den spezifischsten gültigen Satz.
* ``time_entry``: Person (mit Namens-Snapshot, ``SET NULL`` beim Löschen), ``entered_by`` (Erfassung für
  Personen ohne Login), Datum, Minuten (Ganzzahl) und **gerundete Minuten mit Rundungseinheit als Snapshot**
  (CHECK: Vielfaches der Einheit, Abstand < Einheit), Projekt (Pflicht, ``RESTRICT``), Tätigkeit,
  verrechenbar, **Satz-Snapshot** in Rappen, Status ``draft → submitted → approved/rejected → billed``.
  Optional von/bis/Pause (CHECK: Minuten = bis − von − Pause).
* ``time_period_lock``: Monatssperre je Mandant.

Guard ``hocx_time_entry_guard`` (HX006 unveränderlich, HX001 gesperrter Monat):
* Mandant fest. Löschen nur im Entwurf/eingereicht/zurückgewiesen (die Mandanten-Kaskade bleibt möglich).
* Freigegeben: Inhalt nur mit neuer Korrekturmarke (``corrected_at`` + Begründung); Status nur → verrechnet.
* Verrechnet: Inhalt fest, Status nur zurück → freigegeben (Storno, P8).
* Gesperrter Monat (alt ODER neu): nichts anlegen, ändern oder löschen - ausser dem reinen Statuswechsel
  freigegeben ↔ verrechnet (Verrechnen nach dem Monatsabschluss ist normal).
* Personen-Verweise dürfen nur auf NULL fallen (Löschen der Person), nie umgehängt werden; Entscheid- und
  Korrekturspalten (eingereicht, entschieden, Begründungen, verrechnet am) ändern sich nach der Freigabe nur mit
  ihrem Übergang.
* Der Namens-Snapshot gehört zum Inhalt: nach Freigabe bleibt er (Stundennachweis/Aufbewahrung), auch wenn die
  Person gelöscht wird.

Rechte (Bereich «Projekte», Feature ``time_tracking`` im Modul ``projects``, verlangt ``projects``):
``time.track`` (eigene Zeit; impliziert ``projects.read``), ``time.approve`` (Freigabe nur in Projekten, die man
leitet oder stellvertritt), ``time.read_all`` (alle Zeiten sichtbarer Projekte, MFA), ``time.manage``
(Tätigkeiten, Sätze, Rundung, Monatssperre, MFA). Standardrollen: Präsident alle vier, Schreiber
``time.track``/``time.approve``. Connector, Assistent, Abgabebox und Foto-Dienst ohne Rechte (REVOKE); neue
Funktionen nicht für PUBLIC ausführbar.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2010_time_tracking"
down_revision = "2000_project_core"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
TABLES = ("time_settings", "activity_type", "activity_rate", "time_entry", "time_period_lock")
FUNCTIONS = ("hocx_time_entry_guard()",)

PERMISSIONS = ("time.track", "time.approve", "time.read_all", "time.manage")
_FEATURE = ("time_tracking", "Zeiterfassung", "Zeiterfassung auf Projekten mit Tätigkeiten, Sätzen, Freigabe und Monatssperre")

MAX_RATE_RAPPEN = 100_000_000  # 1 Mio. CHF je Stunde (Plausibilitätsgrenze, Dienst identisch)


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv bzw. ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M1200 = _load("1200_event_attendance.py")
_MPROJECT = _load("2000_project_core.py")

# Standardrollen wie permissions/catalog.json (system_roles): Stand Projekt-Kern plus die Zeit-Rechte.
_NEW_FOR_ROLE: dict[str, tuple[str, ...]] = {
    "president": ("time.track", "time.approve", "time.read_all", "time.manage"),
    "writer": ("time.track", "time.approve"),
}
PREVIOUS_SYSTEM_ROLES: dict[str, tuple[str, ...]] = dict(_MPROJECT.SYSTEM_ROLES)
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    role: (*keys, *_NEW_FOR_ROLE.get(role, ())) for role, keys in PREVIOUS_SYSTEM_ROLES.items()
}


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


# --- Guard -------------------------------------------------------------------------------------

# Inhalt eines Zeiteintrags (alles, was Menge, Betrag oder Zuordnung bestimmt).
_CONTENT = (
    "project_id", "activity_type_id", "work_date", "start_time", "end_time", "break_minutes", "minutes",
    "rounded_minutes", "rounding_unit", "billable", "rate_rappen", "description", "person_name",
)
_CONTENT_CHANGED = " OR ".join(f"NEW.{column} IS DISTINCT FROM OLD.{column}" for column in _CONTENT)

TIME_ENTRY_GUARD = f"""
CREATE OR REPLACE FUNCTION public.hocx_time_entry_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_content boolean;
    v_locked boolean;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;  -- Mandant wird gelöscht (Kaskade)
        END IF;
        IF OLD.status IN ('approved', 'billed') THEN
            RAISE EXCEPTION 'time_entry_immutable' USING ERRCODE = 'HX006';
        END IF;
        IF EXISTS (SELECT 1 FROM time_period_lock l WHERE l.tenant_id = OLD.tenant_id
                   AND l.month = date_trunc('month', OLD.work_date)::date) THEN
            RAISE EXCEPTION 'time_period_locked' USING ERRCODE = 'HX001';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF EXISTS (SELECT 1 FROM time_period_lock l WHERE l.tenant_id = NEW.tenant_id
                   AND l.month = date_trunc('month', NEW.work_date)::date) THEN
            RAISE EXCEPTION 'time_period_locked' USING ERRCODE = 'HX001';
        END IF;
        RETURN NEW;
    END IF;
    -- UPDATE
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.public_id IS DISTINCT FROM OLD.public_id THEN
        RAISE EXCEPTION 'time_entry_immutable' USING ERRCODE = 'HX006';
    END IF;
    -- Personen-Verweise fallen nur weg (Person gelöscht), nie umhängen ausserhalb des Entwurfs
    IF OLD.status <> 'draft' AND (
        (NEW.person_user_id IS DISTINCT FROM OLD.person_user_id AND NEW.person_user_id IS NOT NULL)
        OR (NEW.entered_by IS DISTINCT FROM OLD.entered_by AND NEW.entered_by IS NOT NULL)) THEN
        RAISE EXCEPTION 'time_entry_immutable' USING ERRCODE = 'HX006';
    END IF;
    -- Entscheid- und Korrekturspalten nach der Freigabe: nur zusammen mit ihrem Übergang (Personen-Verweise nur → NULL)
    IF OLD.status IN ('approved', 'billed') AND (
        NEW.submitted_at IS DISTINCT FROM OLD.submitted_at
        OR NEW.reject_reason IS DISTINCT FROM OLD.reject_reason
        OR (NEW.submitted_by IS DISTINCT FROM OLD.submitted_by AND NEW.submitted_by IS NOT NULL)
        OR (NEW.decided_by IS DISTINCT FROM OLD.decided_by AND NEW.decided_by IS NOT NULL)
        OR (NEW.corrected_at IS NOT DISTINCT FROM OLD.corrected_at AND (
            NEW.correction_reason IS DISTINCT FROM OLD.correction_reason
            OR (NEW.corrected_by IS DISTINCT FROM OLD.corrected_by AND NEW.corrected_by IS NOT NULL)))
        OR (NEW.billed_at IS DISTINCT FROM OLD.billed_at AND NEW.status = OLD.status)) THEN
        RAISE EXCEPTION 'time_entry_immutable' USING ERRCODE = 'HX006';
    END IF;
    v_content := {_CONTENT_CHANGED};
    v_locked := EXISTS (SELECT 1 FROM time_period_lock l WHERE l.tenant_id = OLD.tenant_id
                        AND l.month IN (date_trunc('month', OLD.work_date)::date, date_trunc('month', NEW.work_date)::date));
    -- Im gesperrten Monat: Status gleich (z. B. Person gelöscht → SET NULL) oder freigegeben ↔ verrechnet
    IF v_locked AND (v_content OR NOT (
            NEW.status = OLD.status
            OR (OLD.status = 'approved' AND NEW.status = 'billed')
            OR (OLD.status = 'billed' AND NEW.status = 'approved'))
            OR NEW.corrected_at IS DISTINCT FROM OLD.corrected_at
            OR NEW.decided_at IS DISTINCT FROM OLD.decided_at) THEN
        RAISE EXCEPTION 'time_period_locked' USING ERRCODE = 'HX001';
    END IF;
    IF OLD.status = 'billed' THEN
        IF v_content OR NEW.status NOT IN ('billed', 'approved') OR NEW.corrected_at IS DISTINCT FROM OLD.corrected_at
           OR NEW.decided_at IS DISTINCT FROM OLD.decided_at THEN
            RAISE EXCEPTION 'time_entry_immutable' USING ERRCODE = 'HX006';
        END IF;
    ELSIF OLD.status = 'approved' THEN
        IF NEW.status NOT IN ('approved', 'billed') OR NEW.decided_at IS DISTINCT FROM OLD.decided_at THEN
            RAISE EXCEPTION 'time_entry_immutable' USING ERRCODE = 'HX006';
        END IF;
        -- Korrektur nur mit neuer Korrekturmarke und Begründung
        IF v_content AND (NEW.corrected_at IS NOT DISTINCT FROM OLD.corrected_at OR NEW.correction_reason IS NULL
                          OR NEW.status <> 'approved') THEN
            RAISE EXCEPTION 'time_entry_immutable' USING ERRCODE = 'HX006';
        END IF;
    ELSIF NEW.status = 'billed' THEN
        -- Verrechnet wird nur Freigegebenes
        RAISE EXCEPTION 'time_entry_immutable' USING ERRCODE = 'HX006';
    END IF;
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


def _updated_at(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table}_updated_at BEFORE UPDATE ON public.{table} "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )  # sql-ok: feste Tabellennamen


def _index_fk(table: str, columns: tuple[str, ...]) -> None:
    for column in columns:
        op.execute(
            f"CREATE INDEX idx_{table}_{column} ON public.{table} ({column}) WHERE {column} IS NOT NULL"
        )  # sql-ok: feste Tabellen- und Spaltennamen aus dieser Migration


def _time_settings() -> None:
    op.execute(
        """
        CREATE TABLE public.time_settings (
            tenant_id bigint PRIMARY KEY REFERENCES tenant(id) ON DELETE CASCADE,
            rounding_unit smallint NOT NULL DEFAULT 15,
            lock_version integer NOT NULL DEFAULT 1,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT ck_time_settings_rounding_unit CHECK (rounding_unit IN (6, 15))
        )
        """
    )
    _index_fk("time_settings", ("updated_by",))
    _rls("time_settings")
    _updated_at("time_settings")


def _activity_type() -> None:
    op.execute(
        f"""
        CREATE TABLE public.activity_type (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            name text NOT NULL,
            billable_default boolean NOT NULL DEFAULT true,
            rate_rappen bigint NOT NULL DEFAULT 0,
            sort_index integer NOT NULL DEFAULT 0,
            archived_at timestamptz,
            lock_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_activity_type_public_id UNIQUE (public_id),
            CONSTRAINT uq_activity_type_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT ck_activity_type_name CHECK (char_length(name) BETWEEN 1 AND 100),
            CONSTRAINT ck_activity_type_rate CHECK (rate_rappen BETWEEN 0 AND {MAX_RATE_RAPPEN}),
            CONSTRAINT ck_activity_type_sort CHECK (sort_index BETWEEN 0 AND 10000)
        )
        """  # sql-ok: Grenze ist eine Konstante dieser Migration
    )
    op.execute("CREATE UNIQUE INDEX uq_activity_type_name ON public.activity_type (tenant_id, lower(name))")
    op.execute("CREATE INDEX idx_activity_type_tenant ON public.activity_type (tenant_id, sort_index)")
    _index_fk("activity_type", ("created_by", "updated_by"))
    _rls("activity_type")
    _updated_at("activity_type")


def _activity_rate() -> None:
    op.execute(
        f"""
        CREATE TABLE public.activity_rate (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            activity_type_id bigint NOT NULL,
            project_id bigint,
            partner_id bigint,
            valid_from date NOT NULL,
            rate_rappen bigint NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_activity_rate_public_id UNIQUE (public_id),
            CONSTRAINT uq_activity_rate_scope UNIQUE NULLS NOT DISTINCT (tenant_id, activity_type_id, project_id, partner_id, valid_from),
            CONSTRAINT fk_activity_rate_activity FOREIGN KEY (tenant_id, activity_type_id)
                REFERENCES activity_type (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_activity_rate_project FOREIGN KEY (tenant_id, project_id)
                REFERENCES project (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_activity_rate_partner FOREIGN KEY (tenant_id, partner_id)
                REFERENCES business_partner (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_activity_rate_one_scope CHECK (project_id IS NULL OR partner_id IS NULL),
            CONSTRAINT ck_activity_rate_rate CHECK (rate_rappen BETWEEN 0 AND {MAX_RATE_RAPPEN}),
            CONSTRAINT ck_activity_rate_valid_from CHECK (valid_from BETWEEN DATE '2000-01-01' AND DATE '2199-12-31')
        )
        """  # sql-ok: Grenze ist eine Konstante dieser Migration
    )
    op.execute("CREATE INDEX idx_activity_rate_lookup ON public.activity_rate (tenant_id, activity_type_id, valid_from)")
    _index_fk("activity_rate", ("activity_type_id", "project_id", "partner_id", "created_by"))
    _rls("activity_rate")


def _time_entry() -> None:
    op.execute(
        f"""
        CREATE TABLE public.time_entry (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            person_user_id bigint,
            person_name text NOT NULL,
            entered_by bigint,
            project_id bigint NOT NULL,
            activity_type_id bigint NOT NULL,
            work_date date NOT NULL,
            start_time time,
            end_time time,
            break_minutes integer,
            minutes integer NOT NULL,
            rounding_unit smallint NOT NULL,
            rounded_minutes integer NOT NULL,
            billable boolean NOT NULL DEFAULT true,
            rate_rappen bigint NOT NULL DEFAULT 0,
            description text,
            status text NOT NULL DEFAULT 'draft',
            submitted_at timestamptz,
            submitted_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            decided_at timestamptz,
            decided_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            reject_reason text,
            corrected_at timestamptz,
            corrected_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            correction_reason text,
            billed_at timestamptz,
            lock_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_time_entry_public_id UNIQUE (public_id),
            CONSTRAINT uq_time_entry_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT fk_time_entry_person FOREIGN KEY (tenant_id, person_user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (person_user_id),
            CONSTRAINT fk_time_entry_entered_by FOREIGN KEY (tenant_id, entered_by)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (entered_by),
            CONSTRAINT fk_time_entry_project FOREIGN KEY (tenant_id, project_id)
                REFERENCES project (tenant_id, id),
            CONSTRAINT fk_time_entry_activity FOREIGN KEY (tenant_id, activity_type_id)
                REFERENCES activity_type (tenant_id, id),
            CONSTRAINT ck_time_entry_status CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'billed')),
            CONSTRAINT ck_time_entry_minutes CHECK (minutes BETWEEN 1 AND 1440),
            CONSTRAINT ck_time_entry_rounding CHECK (
                rounding_unit IN (6, 15) AND rounded_minutes BETWEEN 0 AND 1440
                AND rounded_minutes % rounding_unit = 0 AND abs(rounded_minutes - minutes) < rounding_unit
            ),
            CONSTRAINT ck_time_entry_rate CHECK (rate_rappen BETWEEN 0 AND {MAX_RATE_RAPPEN}),
            CONSTRAINT ck_time_entry_work_date CHECK (work_date BETWEEN DATE '2000-01-01' AND DATE '2199-12-31'),
            CONSTRAINT ck_time_entry_span CHECK (
                (start_time IS NULL AND end_time IS NULL AND break_minutes IS NULL)
                OR (start_time IS NOT NULL AND end_time IS NOT NULL AND end_time > start_time
                    AND coalesce(break_minutes, 0) >= 0
                    AND minutes = (EXTRACT(EPOCH FROM (end_time - start_time))::integer / 60) - coalesce(break_minutes, 0))
            ),
            CONSTRAINT ck_time_entry_decided CHECK (status NOT IN ('approved', 'billed') OR decided_at IS NOT NULL),
            CONSTRAINT ck_time_entry_rejected CHECK ((status = 'rejected') = (reject_reason IS NOT NULL)),
            CONSTRAINT ck_time_entry_billed CHECK ((status = 'billed') = (billed_at IS NOT NULL)),
            CONSTRAINT ck_time_entry_corrected CHECK ((corrected_at IS NULL) = (correction_reason IS NULL)),
            CONSTRAINT ck_time_entry_lengths CHECK (
                char_length(person_name) BETWEEN 1 AND 200 AND char_length(coalesce(description, '')) <= 2000
                AND char_length(coalesce(reject_reason, '')) <= 1000 AND char_length(coalesce(correction_reason, '')) <= 1000
            )
        )
        """  # sql-ok: Grenze ist eine Konstante dieser Migration
    )
    op.execute("CREATE INDEX idx_time_entry_project_date ON public.time_entry (tenant_id, project_id, work_date)")
    op.execute("CREATE INDEX idx_time_entry_person_date ON public.time_entry (tenant_id, person_user_id, work_date)")
    op.execute("CREATE INDEX idx_time_entry_tenant_date ON public.time_entry (tenant_id, work_date)")
    _index_fk("time_entry", ("person_user_id", "entered_by", "activity_type_id", "submitted_by", "decided_by", "corrected_by"))
    _rls("time_entry")
    op.execute(TIME_ENTRY_GUARD)
    op.execute(
        "CREATE TRIGGER trg_time_entry_guard BEFORE INSERT OR UPDATE OR DELETE ON public.time_entry "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_time_entry_guard()"
    )
    _updated_at("time_entry")


def _time_period_lock() -> None:
    op.execute(
        """
        CREATE TABLE public.time_period_lock (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            month date NOT NULL,
            locked_at timestamptz NOT NULL DEFAULT now(),
            locked_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_time_period_lock UNIQUE (tenant_id, month),
            CONSTRAINT ck_time_period_lock_month CHECK (
                month = date_trunc('month', month)::date AND month BETWEEN DATE '2000-01-01' AND DATE '2199-12-01'
            )
        )
        """
    )
    _index_fk("time_period_lock", ("locked_by",))
    _rls("time_period_lock")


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
    # Nur Neuanlage. SET CONSTRAINTS sauber, weil das Deploy mehrere Migrationen in EINER Transaktion fährt.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _time_settings()
    _activity_type()
    _activity_rate()
    _time_period_lock()
    _time_entry()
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
    for table in ("time_entry", "time_period_lock", "activity_rate", "activity_type", "time_settings"):
        op.execute(f"DROP TABLE IF EXISTS public.{table}")  # sql-ok: feste Tabellennamen
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")
