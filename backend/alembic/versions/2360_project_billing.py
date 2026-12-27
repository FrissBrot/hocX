"""Verrechnung und Nachkalkulation (1.19 P8)

Revision ID: 2360_project_billing
Revises: 2350_submission_display_date
Create Date: 2026-12-27

Bau-Prüfung ``release-1.19/projekt-modul-BAU-PRUEFUNG.md`` 2.1 «Verrechnung», Zeile P8 und Entscheide vom 22.12.2026
(2: Viertelstunde je Eintrag, je Organisation 6 Minuten - der Eintrag trägt die gerundeten Minuten seit P6 als Snapshot;
3: eine Rechnungszeile je Tätigkeit und Satz, Stundennachweis als Beilage; 4: Material, Spesen, Pauschalen als
Position von Hand; 5: nur «nach Aufwand»; 8: Nachkalkulation ohne interne Kostensätze).

* ``project_charge``: Position von Hand am Projekt (Material, Spesen, Pauschale): Menge in Hundertsteln, Einzelpreis
  und Betrag in Rappen (CHECK Betrag = Menge × Preis kaufmännisch gerundet, wie ``invoice_math.line_amount_rappen``),
  optional MWST-Code, «verrechenbar», ``billed_at`` (gesetzt genau, solange eine aktive Verrechnung besteht). Guard
  ``hocx_project_charge_guard`` (HX006): verrechnet = Inhalt fest, nicht löschbar; Mandant, Projekt fest.
* ``billing_item``: eine Zeile je verrechneter Leistung (Zeiteintrag ODER Position), Rechnung, Projekt, Schlüssel der
  Rechnungszeile (``line_key``), eingefrorene Menge (Hundertstel) und Satz/Preis, bei Zeit die gerundeten Minuten und
  die Tätigkeit. **Teil-Unique je Quelle für aktive Zeilen** (``released_at IS NULL``): die Datenbank verhindert die
  doppelte Verrechnung, auch bei gleichzeitigen Entwürfen. Guard ``hocx_billing_item_guard`` (HX006): nur Freigabe
  (``released_at`` einmal setzen) und das Wegfallen der Rechnung (Aufbewahrung, ``ON DELETE SET NULL``) ändern eine
  Zeile; löschen nur im Entwurf.
* ``invoice.timesheet_mode`` (Beilage Stundennachweis: keine, mit oder ohne Personen).
* ``invoice_line.billing_key``/``billing_source``: Herkunftsmarke der erzeugten Zeile. ``invoice_service._replace_lines``
  übernimmt diese Zeilen bei jedem Speichern mit Menge und Satz aus ``billing_item``.
* **Invarianten als zurückgestellte Constraint-Trigger** (HX016 ``billing_inconsistent``), geprüft am Ende jeder
  Transaktion: je erzeugter Rechnungszeile Menge = Summe der Mengen ihrer Leistungen, ein Satz, Betrag = Menge × Satz
  (gleiche Rundung), Quelle gleich, Position genau eine Leistung; keine Leistung ohne Zeile; aktiv genau dann, wenn
  die Rechnung nicht storniert ist; Projekt der Leistung = Projekt der Rechnung = Projekt der Quelle. Je Quelle:
  Zeiteintrag «verrechnet» bzw. Position ``billed_at`` genau dann, wenn eine aktive Leistung besteht, und deren
  Snapshot (Minuten, Satz, Tätigkeit bzw. Menge, Preis) gleich der Quelle. Ein Entwurf mit Leistungen lässt sich nur
  über den Dienst löschen (Leistungen zuerst freigeben).
* Recht ``billing.manage`` (Bereich Projekte, Feature ``project_billing`` - verlangt ``projects`` und ``invoicing``):
  Positionen von Hand, Leistungen wählen und Entwurf erzeugen. Ausstellen bleibt ``finances.manage``. Standardrollen
  Präsident und Kassier.
* Sicht ``v_assistant_project_billing`` (Eigentümer ``hocx_app``, nur ``hocx_assistant``): Summen je Projekt
  (Minuten nach Stand, offene Beträge, Beträge in Entwürfen/verrechnet) ohne Personen, Texte oder Sätze.

Connector, Abgabebox und Foto-Dienst ohne Rechte (REVOKE). Neue Funktionen nicht für PUBLIC ausführbar. Keine
Datenänderung an Bestandsdaten.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2360_project_billing"
down_revision = "2350_submission_display_date"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
APP_ROLE = "hocx_app"
ASSISTANT_ROLE = "hocx_assistant"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")

PERMISSION = "billing.manage"
_FEATURE = ("project_billing", "Projekt-Verrechnung",
            "Zeit und Positionen von Hand aus Projekten als Rechnungsentwurf verrechnen, Nachkalkulation")
VIEW = "v_assistant_project_billing"

FUNCTIONS = (
    "hocx_project_charge_guard()",
    "hocx_billing_item_guard()",
    "hocx_billing_invoice_check(bigint)",
    "hocx_billing_source_check(bigint, bigint, bigint)",
    "hocx_billing_item_deferred()",
    "hocx_billing_line_deferred()",
    "hocx_billing_invoice_deferred()",
    "hocx_billing_time_deferred()",
    "hocx_billing_charge_deferred()",
    "hocx_invoice_billing_delete()",
)

MAX_QUANTITY_HUNDREDTHS = 100_000_000  # 1'000'000.00 Einheiten
MAX_UNIT_RAPPEN = 100_000_000  # 1 Mio. CHF je Einheit (wie der Satz-Höchstwert der Zeiterfassung)


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv bzw. ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M1200 = _load("1200_event_attendance.py")
_MROLES = _load("2030_kassier_reader_rights.py")

NEW_FOR_ROLE: dict[str, tuple[str, ...]] = {"president": (PERMISSION,), "kassier": (PERMISSION,)}
PREVIOUS_SYSTEM_ROLES: dict[str, tuple[str, ...]] = dict(_MROLES.SYSTEM_ROLES)
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    role: (*keys, *(key for key in NEW_FOR_ROLE.get(role, ()) if key not in keys)) for role, keys in PREVIOUS_SYSTEM_ROLES.items()
}


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def _rls(table: str) -> None:
    op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy, feste Tabelle
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabelle
    for role in _EXTERNAL_ROLES:
        op.execute(_if_role(role, f"REVOKE ALL ON public.{table} FROM {role}"))  # sql-ok: feste Rollen- und Tabellennamen


def _index_fk(table: str, columns: tuple[str, ...]) -> None:
    for column in columns:
        op.execute(
            f"CREATE INDEX idx_{table}_{column} ON public.{table} ({column}) WHERE {column} IS NOT NULL"
        )  # sql-ok: feste Tabellen- und Spaltennamen aus dieser Migration


# --- Positionen von Hand ------------------------------------------------------------------------

_CHARGE_CONTENT = ("kind", "charge_date", "description", "quantity_hundredths", "unit", "unit_rappen", "amount_rappen",
                   "vat_code", "billable")
_CHARGE_CHANGED = " OR ".join(f"NEW.{column} IS DISTINCT FROM OLD.{column}" for column in _CHARGE_CONTENT)

PROJECT_CHARGE_GUARD = f"""
CREATE OR REPLACE FUNCTION public.hocx_project_charge_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;  -- Mandant wird gelöscht (Kaskade)
        END IF;
        IF OLD.billed_at IS NOT NULL THEN
            RAISE EXCEPTION 'project_charge_billed' USING ERRCODE = 'HX006';
        END IF;
        RETURN OLD;
    END IF;
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.public_id IS DISTINCT FROM OLD.public_id
       OR NEW.project_id IS DISTINCT FROM OLD.project_id THEN
        RAISE EXCEPTION 'project_charge_immutable' USING ERRCODE = 'HX006';
    END IF;
    -- Verrechnet (oder gerade verrechnet bzw. freigegeben): Inhalt fest
    IF (OLD.billed_at IS NOT NULL OR NEW.billed_at IS NOT NULL) AND ({_CHARGE_CHANGED}) THEN
        RAISE EXCEPTION 'project_charge_billed' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$
"""


def _project_charge() -> None:
    op.execute(
        f"""
        CREATE TABLE public.project_charge (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            project_id bigint NOT NULL,
            kind text NOT NULL,
            charge_date date NOT NULL,
            description text NOT NULL,
            quantity_hundredths bigint NOT NULL,
            unit text NOT NULL,
            unit_rappen bigint NOT NULL,
            amount_rappen bigint NOT NULL,
            vat_code text,
            billable boolean NOT NULL DEFAULT true,
            billed_at timestamptz,
            lock_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_project_charge_public_id UNIQUE (public_id),
            CONSTRAINT uq_project_charge_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT fk_project_charge_project FOREIGN KEY (tenant_id, project_id) REFERENCES project (tenant_id, id),
            CONSTRAINT ck_project_charge_kind CHECK (kind IN ('material', 'expense', 'flat')),
            CONSTRAINT ck_project_charge_unit CHECK (unit IN ('piece', 'meter', 'kilometer', 'hour', 'day', 'flat')),
            CONSTRAINT ck_project_charge_quantity CHECK (quantity_hundredths BETWEEN 1 AND {MAX_QUANTITY_HUNDREDTHS}),
            CONSTRAINT ck_project_charge_unit_rappen CHECK (unit_rappen BETWEEN 0 AND {MAX_UNIT_RAPPEN}),
            CONSTRAINT ck_project_charge_amount CHECK (amount_rappen = (quantity_hundredths * unit_rappen + 50) / 100),
            CONSTRAINT ck_project_charge_description CHECK (char_length(description) BETWEEN 1 AND 200),
            CONSTRAINT ck_project_charge_vat_code CHECK (vat_code IS NULL OR vat_code ~ '^[a-z0-9_]{{1,32}}$'),
            CONSTRAINT ck_project_charge_billed CHECK (billed_at IS NULL OR billable),
            CONSTRAINT ck_project_charge_date CHECK (charge_date BETWEEN DATE '2000-01-01' AND DATE '2199-12-31')
        )
        """  # sql-ok: Grenzen sind Konstanten dieser Migration
    )
    op.execute("CREATE INDEX idx_project_charge_project ON public.project_charge (tenant_id, project_id, charge_date)")
    _index_fk("project_charge", ("created_by", "updated_by"))
    _rls("project_charge")
    op.execute(PROJECT_CHARGE_GUARD)
    op.execute(
        "CREATE TRIGGER trg_project_charge_guard BEFORE UPDATE OR DELETE ON public.project_charge "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_project_charge_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_project_charge_updated_at BEFORE UPDATE ON public.project_charge "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )


# --- Verrechnete Leistungen ---------------------------------------------------------------------

BILLING_ITEM_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_billing_item_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_status text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;  -- Mandant wird gelöscht (Kaskade)
        END IF;
        SELECT status INTO v_status FROM invoice WHERE id = OLD.invoice_id;
        -- nur im Entwurf (Zeile entfernen / Entwurf löschen über den Dienst)
        IF v_status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'billing_item_immutable' USING ERRCODE = 'HX006';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.released_at IS NOT NULL THEN
            RAISE EXCEPTION 'billing_item_immutable' USING ERRCODE = 'HX006';
        END IF;
        SELECT status INTO v_status FROM invoice WHERE id = NEW.invoice_id AND tenant_id = NEW.tenant_id;
        IF v_status IS DISTINCT FROM 'draft' THEN
            -- neue Leistungen nur an einen Entwurf desselben Mandanten
            RAISE EXCEPTION 'billing_item_immutable' USING ERRCODE = 'HX006';
        END IF;
        RETURN NEW;
    END IF;
    -- UPDATE: nur Freigabe (einmal) und das Wegfallen der Rechnung (Aufbewahrung, FK SET NULL)
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.project_id IS DISTINCT FROM OLD.project_id OR NEW.line_key IS DISTINCT FROM OLD.line_key
       OR NEW.source IS DISTINCT FROM OLD.source OR NEW.time_entry_id IS DISTINCT FROM OLD.time_entry_id
       OR NEW.charge_id IS DISTINCT FROM OLD.charge_id OR NEW.activity_type_id IS DISTINCT FROM OLD.activity_type_id
       OR NEW.minutes IS DISTINCT FROM OLD.minutes OR NEW.quantity_hundredths IS DISTINCT FROM OLD.quantity_hundredths
       OR NEW.unit_rappen IS DISTINCT FROM OLD.unit_rappen OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR (NEW.created_by IS DISTINCT FROM OLD.created_by AND NEW.created_by IS NOT NULL)
       OR (NEW.invoice_id IS DISTINCT FROM OLD.invoice_id AND NEW.invoice_id IS NOT NULL)
       OR (OLD.released_at IS NOT NULL AND NEW.released_at IS DISTINCT FROM OLD.released_at)
       OR (NEW.released_reason IS DISTINCT FROM OLD.released_reason AND OLD.released_at IS NOT NULL) THEN
        RAISE EXCEPTION 'billing_item_immutable' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$
"""


def _billing_item() -> None:
    op.execute(
        """
        CREATE TABLE public.billing_item (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            invoice_id bigint REFERENCES invoice(id) ON DELETE SET NULL,
            project_id bigint NOT NULL,
            line_key uuid NOT NULL,
            source text NOT NULL,
            time_entry_id bigint,
            charge_id bigint,
            activity_type_id bigint,
            minutes integer,
            quantity_hundredths bigint NOT NULL,
            unit_rappen bigint NOT NULL,
            released_at timestamptz,
            released_reason text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT fk_billing_item_project FOREIGN KEY (tenant_id, project_id) REFERENCES project (tenant_id, id),
            CONSTRAINT fk_billing_item_time_entry FOREIGN KEY (tenant_id, time_entry_id) REFERENCES time_entry (tenant_id, id),
            CONSTRAINT fk_billing_item_charge FOREIGN KEY (tenant_id, charge_id) REFERENCES project_charge (tenant_id, id),
            CONSTRAINT fk_billing_item_activity FOREIGN KEY (tenant_id, activity_type_id) REFERENCES activity_type (tenant_id, id),
            CONSTRAINT ck_billing_item_source CHECK (
                (source = 'time' AND time_entry_id IS NOT NULL AND charge_id IS NULL AND activity_type_id IS NOT NULL
                 AND minutes BETWEEN 3 AND 1440 AND minutes % 3 = 0 AND quantity_hundredths * 3 = minutes::bigint * 5)
                OR (source = 'charge' AND charge_id IS NOT NULL AND time_entry_id IS NULL AND activity_type_id IS NULL
                    AND minutes IS NULL)
            ),
            CONSTRAINT ck_billing_item_quantity CHECK (quantity_hundredths > 0),
            CONSTRAINT ck_billing_item_unit CHECK (unit_rappen >= 0),
            CONSTRAINT ck_billing_item_released CHECK (
                (released_at IS NULL AND released_reason IS NULL)
                OR (released_at IS NOT NULL AND released_reason IN ('cancelled'))
            )
        )
        """
    )
    # Die doppelte Verrechnung verhindert die Datenbank: je Quelle höchstens eine aktive Leistung
    op.execute(
        "CREATE UNIQUE INDEX uq_billing_item_time_active ON public.billing_item (tenant_id, time_entry_id) "
        "WHERE released_at IS NULL AND time_entry_id IS NOT NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_billing_item_charge_active ON public.billing_item (tenant_id, charge_id) "
        "WHERE released_at IS NULL AND charge_id IS NOT NULL"
    )
    op.execute("CREATE INDEX idx_billing_item_invoice ON public.billing_item (invoice_id, line_key) WHERE invoice_id IS NOT NULL")
    op.execute("CREATE INDEX idx_billing_item_project ON public.billing_item (tenant_id, project_id)")
    _index_fk("billing_item", ("time_entry_id", "charge_id", "activity_type_id", "created_by"))
    _rls("billing_item")
    op.execute(BILLING_ITEM_GUARD)
    op.execute(
        "CREATE TRIGGER trg_billing_item_guard BEFORE INSERT OR UPDATE OR DELETE ON public.billing_item "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_billing_item_guard()"
    )


def _invoice_line() -> None:
    op.execute("ALTER TABLE public.invoice_line ADD COLUMN billing_key uuid, ADD COLUMN billing_source text")
    op.execute(
        "ALTER TABLE public.invoice_line ADD CONSTRAINT ck_invoice_line_billing CHECK ("
        "(billing_key IS NULL AND billing_source IS NULL) OR (billing_key IS NOT NULL AND billing_source IN ('time', 'charge')))"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_invoice_line_billing_key ON public.invoice_line (invoice_id, billing_key) WHERE billing_key IS NOT NULL"
    )
    # Beilage «Stundennachweis» (Entscheid 3): NULL = keine, full = mit Personen, no_persons = ohne Namen
    op.execute(
        "ALTER TABLE public.invoice ADD COLUMN timesheet_mode text, ADD CONSTRAINT ck_invoice_timesheet_mode "
        "CHECK (timesheet_mode IS NULL OR timesheet_mode IN ('full', 'no_persons'))"
    )


# --- Invarianten (zurückgestellt) ---------------------------------------------------------------

BILLING_INVOICE_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_billing_invoice_check(p_invoice bigint) RETURNS void
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_inv record;
    r record;
BEGIN
    IF p_invoice IS NULL THEN
        RETURN;
    END IF;
    SELECT id, tenant_id, status, project_id INTO v_inv FROM invoice WHERE id = p_invoice;
    IF NOT FOUND OR NOT EXISTS (SELECT 1 FROM tenant WHERE id = v_inv.tenant_id) THEN
        RETURN;  -- Rechnung gelöscht (Entwurf, Aufbewahrung) oder Mandant gelöscht
    END IF;
    FOR r IN
        SELECT l.billing_key, l.billing_source, l.quantity, l.unit_rappen, l.amount_rappen, l.tenant_id,
               count(b.id) AS n,
               count(b.id) FILTER (WHERE b.source <> l.billing_source OR b.unit_rappen <> l.unit_rappen
                                   OR b.project_id IS DISTINCT FROM v_inv.project_id OR b.tenant_id <> v_inv.tenant_id) AS bad,
               COALESCE(sum(b.quantity_hundredths), 0)::bigint AS q
          FROM invoice_line l
          LEFT JOIN billing_item b ON b.invoice_id = l.invoice_id AND b.line_key = l.billing_key
         WHERE l.invoice_id = p_invoice AND l.billing_key IS NOT NULL
         GROUP BY l.id
    LOOP
        IF r.n = 0 OR r.bad > 0 OR (r.billing_source = 'charge' AND r.n <> 1) OR r.tenant_id <> v_inv.tenant_id
           OR r.q::numeric <> r.quantity * 100
           OR r.amount_rappen <> (r.q * r.unit_rappen + 50) / 100 THEN
            RAISE EXCEPTION 'billing_inconsistent' USING ERRCODE = 'HX016';
        END IF;
    END LOOP;
    -- keine Leistung ohne ihre Rechnungszeile
    IF EXISTS (SELECT 1 FROM billing_item b WHERE b.invoice_id = p_invoice AND NOT EXISTS (
                   SELECT 1 FROM invoice_line l WHERE l.invoice_id = p_invoice AND l.billing_key = b.line_key)) THEN
        RAISE EXCEPTION 'billing_inconsistent' USING ERRCODE = 'HX016';
    END IF;
    -- aktiv genau dann, wenn die Rechnung nicht storniert ist (Storno gibt frei, Gutschrift nicht)
    IF EXISTS (SELECT 1 FROM billing_item b WHERE b.invoice_id = p_invoice
                  AND (b.released_at IS NULL) = (v_inv.status = 'cancelled')) THEN
        RAISE EXCEPTION 'billing_inconsistent' USING ERRCODE = 'HX016';
    END IF;
END
$$
"""

BILLING_SOURCE_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_billing_source_check(p_tenant bigint, p_time bigint, p_charge bigint) RETURNS void
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    e record;
    c record;
    n integer;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = p_tenant) THEN
        RETURN;
    END IF;
    IF p_time IS NOT NULL THEN
        SELECT id, status, billable, project_id, rounded_minutes, rate_rappen, activity_type_id INTO e
          FROM time_entry WHERE tenant_id = p_tenant AND id = p_time;
        IF FOUND THEN
            SELECT count(*) INTO n FROM billing_item b
             WHERE b.tenant_id = p_tenant AND b.time_entry_id = p_time AND b.released_at IS NULL;
            IF (e.status = 'billed') <> (n = 1) THEN
                RAISE EXCEPTION 'billing_inconsistent' USING ERRCODE = 'HX016';
            END IF;
            IF n = 1 AND (NOT e.billable OR EXISTS (
                    SELECT 1 FROM billing_item b WHERE b.tenant_id = p_tenant AND b.time_entry_id = p_time AND b.released_at IS NULL
                       AND (b.project_id <> e.project_id OR b.minutes <> e.rounded_minutes OR b.unit_rappen <> e.rate_rappen
                            OR b.activity_type_id <> e.activity_type_id))) THEN
                RAISE EXCEPTION 'billing_inconsistent' USING ERRCODE = 'HX016';
            END IF;
        END IF;
    END IF;
    IF p_charge IS NOT NULL THEN
        SELECT id, billed_at, billable, project_id, quantity_hundredths, unit_rappen INTO c
          FROM project_charge WHERE tenant_id = p_tenant AND id = p_charge;
        IF FOUND THEN
            SELECT count(*) INTO n FROM billing_item b
             WHERE b.tenant_id = p_tenant AND b.charge_id = p_charge AND b.released_at IS NULL;
            IF (c.billed_at IS NOT NULL) <> (n = 1) THEN
                RAISE EXCEPTION 'billing_inconsistent' USING ERRCODE = 'HX016';
            END IF;
            IF n = 1 AND (NOT c.billable OR EXISTS (
                    SELECT 1 FROM billing_item b WHERE b.tenant_id = p_tenant AND b.charge_id = p_charge AND b.released_at IS NULL
                       AND (b.project_id <> c.project_id OR b.quantity_hundredths <> c.quantity_hundredths
                            OR b.unit_rappen <> c.unit_rappen))) THEN
                RAISE EXCEPTION 'billing_inconsistent' USING ERRCODE = 'HX016';
            END IF;
        END IF;
    END IF;
END
$$
"""

BILLING_ITEM_DEFERRED = """
CREATE OR REPLACE FUNCTION public.hocx_billing_item_deferred() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM public.hocx_billing_invoice_check(OLD.invoice_id);
        PERFORM public.hocx_billing_source_check(OLD.tenant_id, OLD.time_entry_id, OLD.charge_id);
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM public.hocx_billing_invoice_check(NEW.invoice_id);
        PERFORM public.hocx_billing_source_check(NEW.tenant_id, NEW.time_entry_id, NEW.charge_id);
    END IF;
    RETURN NULL;
END
$$
"""

BILLING_LINE_DEFERRED = """
CREATE OR REPLACE FUNCTION public.hocx_billing_line_deferred() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.billing_key IS NOT NULL THEN
        PERFORM public.hocx_billing_invoice_check(OLD.invoice_id);
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') AND NEW.billing_key IS NOT NULL THEN
        PERFORM public.hocx_billing_invoice_check(NEW.invoice_id);
    END IF;
    RETURN NULL;
END
$$
"""

BILLING_INVOICE_DEFERRED = """
CREATE OR REPLACE FUNCTION public.hocx_billing_invoice_deferred() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM billing_item b WHERE b.invoice_id = NEW.id) THEN
        PERFORM public.hocx_billing_invoice_check(NEW.id);
    END IF;
    RETURN NULL;
END
$$
"""

BILLING_TIME_DEFERRED = """
CREATE OR REPLACE FUNCTION public.hocx_billing_time_deferred() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    PERFORM public.hocx_billing_source_check(NEW.tenant_id, NEW.id, NULL);
    RETURN NULL;
END
$$
"""

BILLING_CHARGE_DEFERRED = """
CREATE OR REPLACE FUNCTION public.hocx_billing_charge_deferred() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    PERFORM public.hocx_billing_source_check(NEW.tenant_id, NULL, NEW.id);
    RETURN NULL;
END
$$
"""

# Ein Entwurf mit Leistungen lässt sich nur löschen, wenn der Dienst die Leistungen vorher freigegeben hat (sonst
# blieben die Zeiteinträge «verrechnet» ohne Rechnung). Ausgestellte Rechnungen löscht nur die Aufbewahrung (10 Jahre):
# dort bleibt die Leistung verrechnet (billing_item.invoice_id fällt auf NULL).
INVOICE_BILLING_DELETE = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_billing_delete() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF OLD.status = 'draft' AND EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id)
       AND EXISTS (SELECT 1 FROM billing_item b WHERE b.invoice_id = OLD.id) THEN
        RAISE EXCEPTION 'billing_items_present' USING ERRCODE = 'HX006';
    END IF;
    RETURN OLD;
END
$$
"""


def _invariants() -> None:
    for statement in (BILLING_INVOICE_CHECK, BILLING_SOURCE_CHECK, BILLING_ITEM_DEFERRED, BILLING_LINE_DEFERRED,
                      BILLING_INVOICE_DEFERRED, BILLING_TIME_DEFERRED, BILLING_CHARGE_DEFERRED, INVOICE_BILLING_DELETE):
        op.execute(statement)
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_billing_item_check AFTER INSERT OR UPDATE OR DELETE ON public.billing_item "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_billing_item_deferred()"
    )
    # Nur Zeilen mit Herkunftsmarke reihen ein Ereignis ein (Beitragslauf & Co. bleiben unbelastet)
    for event, when in (("INSERT", "NEW.billing_key IS NOT NULL"), ("UPDATE", "NEW.billing_key IS NOT NULL OR OLD.billing_key IS NOT NULL"),
                        ("DELETE", "OLD.billing_key IS NOT NULL")):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER trg_invoice_line_billing_check_{event.lower()} AFTER {event} ON public.invoice_line "
            f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN ({when}) EXECUTE FUNCTION public.hocx_billing_line_deferred()"
        )  # sql-ok: feste Ereignisse und Bedingungen
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_invoice_billing_check AFTER UPDATE OF status, project_id ON public.invoice "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_billing_invoice_deferred()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_time_entry_billing_check AFTER INSERT OR UPDATE ON public.time_entry "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_billing_time_deferred()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_project_charge_billing_check AFTER INSERT OR UPDATE ON public.project_charge "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_billing_charge_deferred()"
    )
    op.execute(
        "CREATE TRIGGER trg_invoice_billing_delete BEFORE DELETE ON public.invoice "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_billing_delete()"
    )


# --- Sicht für den Assistenten ------------------------------------------------------------------

# Summen je Projekt ohne Personen, Texte und Sätze. Offener Betrag je Position (Tätigkeit, Satz) gerundet wie die
# Rechnungszeile (Minuten × Satz / 60, kaufmännisch), dann summiert (= project_billing_math.open_amount_rappen).
BILLING_VIEW = f"""
CREATE VIEW public.{VIEW} AS
SELECT p.id AS project_id,
       p.budget_minutes,
       t.minutes_recorded, t.minutes_waiting, t.minutes_open, t.minutes_not_billable, t.minutes_zero,
       COALESCE(b.minutes_in_draft, 0)::bigint AS minutes_in_draft,
       COALESCE(b.minutes_billed, 0)::bigint AS minutes_billed,
       COALESCE(o.open_rappen, 0)::bigint AS open_time_rappen,
       COALESCE(c.charges_open, 0)::bigint AS charges_open,
       COALESCE(c.charges_open_rappen, 0)::bigint AS charges_open_rappen,
       COALESCE(l.in_draft_rappen, 0)::bigint AS in_draft_rappen,
       COALESCE(l.billed_rappen, 0)::bigint AS billed_rappen
  FROM public.project p
  CROSS JOIN LATERAL (
        SELECT COALESCE(sum(e.minutes) FILTER (WHERE e.status <> 'rejected'), 0)::bigint AS minutes_recorded,
               COALESCE(sum(e.rounded_minutes) FILTER (WHERE e.billable AND e.status IN ('draft', 'submitted')), 0)::bigint AS minutes_waiting,
               COALESCE(sum(e.rounded_minutes) FILTER (WHERE e.billable AND e.status = 'approved'), 0)::bigint AS minutes_open,
               COALESCE(sum(e.minutes) FILTER (WHERE NOT e.billable AND e.status <> 'rejected'), 0)::bigint AS minutes_not_billable,
               count(*) FILTER (WHERE e.billable AND e.status = 'approved' AND e.rounded_minutes = 0)::bigint AS minutes_zero
          FROM public.time_entry e WHERE e.tenant_id = p.tenant_id AND e.project_id = p.id
  ) t
  LEFT JOIN LATERAL (
        SELECT sum((g.m * g.rate_rappen + 30) / 60) AS open_rappen
          FROM (SELECT e.activity_type_id, e.rate_rappen, sum(e.rounded_minutes)::bigint AS m
                  FROM public.time_entry e
                 WHERE e.tenant_id = p.tenant_id AND e.project_id = p.id AND e.billable AND e.status = 'approved'
                 GROUP BY e.activity_type_id, e.rate_rappen) g
  ) o ON true
  LEFT JOIN LATERAL (
        SELECT sum(bi.minutes) FILTER (WHERE i.status = 'draft') AS minutes_in_draft,
               sum(bi.minutes) FILTER (WHERE i.id IS NULL OR i.status <> 'draft') AS minutes_billed
          FROM public.billing_item bi LEFT JOIN public.invoice i ON i.id = bi.invoice_id
         WHERE bi.tenant_id = p.tenant_id AND bi.project_id = p.id AND bi.released_at IS NULL AND bi.source = 'time'
  ) b ON true
  LEFT JOIN LATERAL (
        SELECT count(*) AS charges_open, sum(pc.amount_rappen) AS charges_open_rappen
          FROM public.project_charge pc
         WHERE pc.tenant_id = p.tenant_id AND pc.project_id = p.id AND pc.billable AND pc.billed_at IS NULL
  ) c ON true
  LEFT JOIN LATERAL (
        SELECT sum(il.amount_rappen) FILTER (WHERE i.status = 'draft') AS in_draft_rappen,
               sum(il.amount_rappen) FILTER (WHERE i.status NOT IN ('draft', 'cancelled')) AS billed_rappen
          FROM public.invoice i JOIN public.invoice_line il ON il.invoice_id = i.id AND il.billing_key IS NOT NULL
         WHERE i.tenant_id = p.tenant_id AND i.project_id = p.id
  ) l ON true
 WHERE p.tenant_id = public.hocx_rls_tenant()
   AND GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level()
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _view() -> None:
    op.execute(BILLING_VIEW)
    op.execute(_if_role(APP_ROLE, f"ALTER VIEW public.{VIEW} OWNER TO {APP_ROLE}"))  # sql-ok: feste Namen
    op.execute(_if_role(ASSISTANT_ROLE, f"GRANT SELECT ON public.{VIEW} TO {ASSISTANT_ROLE}"))  # sql-ok: feste Namen


def _revoke_functions() -> None:
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen


def _rights_and_feature() -> None:
    code, name, description = _FEATURE
    op.execute(
        f"INSERT INTO feature (code, name, description) VALUES ({_quote(code)}, {_quote(name)}, {_quote(description)}) "  # sql-ok: Literale aus dieser Migration
        "ON CONFLICT (code) DO NOTHING"
    )
    op.execute(f"INSERT INTO permission (key) VALUES ({_quote(PERMISSION)}) ON CONFLICT DO NOTHING")  # sql-ok: Literal aus dieser Migration
    for role, keys in NEW_FOR_ROLE.items():
        for key in keys:
            op.execute(
                "INSERT INTO public.tenant_role_permission (role_id, permission_key) "
                f"SELECT r.id, {_quote(key)} FROM public.tenant_role r WHERE r.system_key = {_quote(role)} "  # sql-ok: Literale aus dieser Migration
                "ON CONFLICT DO NOTHING"
            )
    op.execute(_M1200._seed_function(SYSTEM_ROLES))


def upgrade() -> None:
    # Nur Neuanlage und neue Spalten. SET CONSTRAINTS sauber, weil das Deploy mehrere Migrationen in EINER Transaktion fährt.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _project_charge()
    _billing_item()
    _invoice_line()
    _invariants()
    _view()
    _revoke_functions()
    _rights_and_feature()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(_M1200._seed_function(PREVIOUS_SYSTEM_ROLES))
    op.execute(f"DELETE FROM tenant_role_permission WHERE permission_key = {_quote(PERMISSION)}")  # sql-ok: Literal aus dieser Migration
    op.execute(f"DELETE FROM permission WHERE key = {_quote(PERMISSION)}")  # sql-ok: Literal aus dieser Migration
    for table, column in (("tenant_feature", "feature_code"), ("plan_feature", "feature_code"), ("feature", "code")):
        op.execute(f"DELETE FROM {table} WHERE {column} = {_quote(_FEATURE[0])}")  # sql-ok: feste Bezeichner und Literal
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: feste Sicht
    op.execute("DROP TRIGGER IF EXISTS trg_invoice_billing_delete ON public.invoice")
    op.execute("DROP TRIGGER IF EXISTS trg_invoice_billing_check ON public.invoice")
    for event in ("insert", "update", "delete"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_invoice_line_billing_check_{event} ON public.invoice_line")  # sql-ok: feste Namen
    op.execute("DROP TRIGGER IF EXISTS trg_time_entry_billing_check ON public.time_entry")
    # Verrechnete Zeit ohne Rechnungsbezug gibt es vor 2360 nicht: zurück auf «freigegeben»
    op.execute("ALTER TABLE public.time_entry DISABLE TRIGGER trg_time_entry_guard")
    op.execute("UPDATE public.time_entry SET status = 'approved', billed_at = NULL WHERE status = 'billed'")
    op.execute("ALTER TABLE public.time_entry ENABLE TRIGGER trg_time_entry_guard")
    op.execute("DROP TABLE IF EXISTS public.billing_item")
    op.execute("DROP TABLE IF EXISTS public.project_charge")
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT IF EXISTS ck_invoice_timesheet_mode, DROP COLUMN IF EXISTS timesheet_mode")
    op.execute("DROP INDEX IF EXISTS public.uq_invoice_line_billing_key")
    op.execute("ALTER TABLE public.invoice_line DROP CONSTRAINT IF EXISTS ck_invoice_line_billing")
    op.execute("ALTER TABLE public.invoice_line DROP COLUMN IF EXISTS billing_source, DROP COLUMN IF EXISTS billing_key")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")
