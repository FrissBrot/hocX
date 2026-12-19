"""Kassenübergabe-Assistent: eingefrorener Übergabe-/Prüf-Snapshot (hocX 1.18, Finanz-Grossausbau Paket 6).

Beim Wechsel des Kassiers (oder zur Prüfung durch den Revisor) hält dieses Paket den **Stand je
Geldkonto zum Stichtag** fest und lässt ihn von **beiden Seiten** (übergebend/übernehmend) bestätigen.
Der Saldo-Snapshot wird **unabhängig** aus den einfachen Buchungen (``finance_transaction``, Rappen-
Ganzzahlen) gerechnet und **eingefroren**: nach der Bestätigung ist die Übergabe unveränderlich (kein
nachträglicher Drift). Das funktioniert buch- und methodenübergreifend (Kassenbuch UND doppisches
Buch), weil der Saldo je Geldkonto in beiden Methoden über ``finance_transaction`` entsteht (der
Spiegel-Trigger bucht ihn, Journal-Geldzeilen erzeugen ebenfalls einfache Buchungen; vgl.
``ledger_service.verify``).

Neu:

- ``cash_handover``: eine Übergabe zu einem Buch und Stichtag (mehrere je Buch/Stichtag erlaubt,
  z. B. eine neue nach einer abgebrochenen). ``tenant_id`` NOT NULL + RLS
  ``tenant_isolation`` + Entzug der eingeschränkten Rollen (Connector/Assistent/Abgabebox/Foto-Dienst,
  Regel ``no-claude-in-prod``). ``status`` offen→bestätigt (oder abgebrochen). Beide Bestätigungen
  stehen als Akteur (``*_confirmed_by`` = ``app_user``) + Zeitstempel in der Zeile; den Akteur setzt
  **der Server** (nicht der Client) → fälschungssicher. ``outgoing_name``/``incoming_name`` frieren den
  Anzeigenamen ein, auch wenn die Person später gelöscht wird (FK SET NULL).
- ``cash_handover_line``: der eingefrorene Saldo (Rappen, bigint, kann negativ sein) je Geldkonto zum
  Stichtag, mit eingefrorenem Kontonamen und Währung. ``tenant_id``/``book_id`` denormalisiert (wie
  ``ledger_line``/``budget_line``). Je Übergabe höchstens eine Zeile je Geldkonto
  (``uq_cash_handover_line_account``).

Guards (alle BEFORE-Trigger, RETURNS trigger → nicht direkt aufrufbar, darum kein
``REVOKE EXECUTE … FROM PUBLIC`` nötig; Muster 1880/``test_tenant_rls``):

- ``hocx_cash_handover_guard`` (BEFORE INSERT/UPDATE): Buch und alle Personen-/Akteur-Bezüge gehören
  zum selben Mandanten (HX024/HX025, Defense-in-depth; die Route löst alles mandanten-scoped auf).
- ``hocx_cash_handover_line_guard`` (BEFORE INSERT/UPDATE): leitet ``tenant_id``/``book_id`` aus der
  Übergabe ab (kein Verlass auf den Client) und erzwingt dasselbe Buch wie das Geldkonto (HX026).
- ``hocx_cash_handover_frozen_guard`` (BEFORE UPDATE/DELETE): eine bestätigte oder abgebrochene
  Übergabe ist unveränderlich (HX027). Kaskaden-sicher (Mandant gelöscht → erlaubt), Muster
  ``hocx_ledger_entry_guard`` (0860).
- ``hocx_cash_handover_line_frozen_guard`` (BEFORE UPDATE/DELETE): Snapshot-Zeilen werden nie geändert
  (UPDATE immer HX028); gelöscht nur, solange die Übergabe offen ist (Neuberechnung) oder bei Kaskade.

Additiv: nur neue, leere Tabellen und neue Funktionen/Trigger, keine Änderung an Bestandsdaten, kein
Backfill. Rundlauf (up → down → up) im Deploy-nahen Test geprüft
(backend/tests/test_migration_1920_cash_handover.py, Muster 1880).

Revision ID: 1920_cash_handover
Revises: 1910_cross_book_transfer
Create Date: 2026-12-19
"""

from alembic import op

revision = "1920_cash_handover"
down_revision = "1910_cross_book_transfer"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_RESTRICTED_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")

# BEFORE-Trigger der Übergabe: Buch (HX024) und die genannten Parteien (übergebend/übernehmend,
# HX025) gehören zum selben Mandanten (keine Cross-Tenant-Bezüge). Nichts aus der Client-Angabe
# übernommen, nur streng geprüft (wie hocx_project_budget_guard, HX020/HX022). Die reinen
# Akteur-Spalten (``created_by``/``updated_by``/``*_confirmed_by``) sind wie anderswo FKs auf
# ``app_user`` ohne Mandantenprüfung im Guard; den bestätigenden Akteur bindet der Server über die
# mandantengebundene Sitzung (RLS), nicht der Guard.
CASH_HANDOVER_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_cash_handover_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_book_tenant bigint;
    v_person_tenant bigint;
    v_ref bigint;
BEGIN
    SELECT tenant_id INTO v_book_tenant FROM public.finance_book WHERE id = NEW.book_id;
    IF v_book_tenant IS NULL THEN
        RAISE EXCEPTION 'Buch % nicht gefunden', NEW.book_id;
    END IF;
    IF v_book_tenant <> NEW.tenant_id THEN
        RAISE EXCEPTION 'HX024: Buch gehört zu einem anderen Mandanten';
    END IF;
    FOREACH v_ref IN ARRAY ARRAY[NEW.outgoing_person_id, NEW.incoming_person_id] LOOP
        IF v_ref IS NOT NULL THEN
            SELECT tenant_id INTO v_person_tenant FROM public.app_user WHERE id = v_ref;
            IF v_person_tenant IS NULL OR v_person_tenant <> NEW.tenant_id THEN
                RAISE EXCEPTION 'HX025: Person gehört zu einem anderen Mandanten';
            END IF;
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$;
"""

# BEFORE-Trigger der Zeile: tenant_id/book_id aus der Übergabe ableiten (kein Verlass auf den Client),
# dasselbe Buch wie das Geldkonto (HX026).
CASH_HANDOVER_LINE_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_cash_handover_line_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_tenant bigint;
    v_book bigint;
    v_acct_book bigint;
BEGIN
    SELECT tenant_id, book_id INTO v_tenant, v_book FROM public.cash_handover WHERE id = NEW.handover_id;
    IF v_tenant IS NULL THEN
        RAISE EXCEPTION 'Kassenübergabe % nicht gefunden', NEW.handover_id;
    END IF;
    NEW.tenant_id := v_tenant;
    NEW.book_id := v_book;
    SELECT book_id INTO v_acct_book FROM public.finance_account WHERE id = NEW.finance_account_id;
    IF v_acct_book IS NULL THEN
        RAISE EXCEPTION 'Geldkonto % nicht gefunden', NEW.finance_account_id;
    END IF;
    IF v_acct_book <> v_book THEN
        RAISE EXCEPTION 'HX026: Geldkonto liegt in einem anderen Buch';
    END IF;
    RETURN NEW;
END;
$$;
"""

# BEFORE-Trigger: eine bestätigte oder abgebrochene Übergabe ist unveränderlich (HX027). Der Übergang
# offen→bestätigt/abgebrochen ist erlaubt, weil OLD.status dann noch 'open' ist. Kaskaden-sicher:
# ist der Mandant gerade gelöscht (ON DELETE CASCADE), wird die Zeile ohne Prüfung gelöscht.
#
# SPALTEN-GENAU (Muster hocx_finance_asset_guard, 1900): geschützt sind nur die eingefrorenen
# Inhaltsspalten (Buch, Stichtag, Status, Bemerkung, eingefrorene Namen, Bestätigungs-Zeitstempel).
# Das Nullen der reinen Personen-/Akteur-FK (``*_person_id``, ``*_confirmed_by``, ``created_by``,
# ``updated_by``) durch ON DELETE SET NULL beim Löschen einer Person (Recht auf Vergessen) muss
# durchgehen - sonst blockierte die eingefrorene Übergabe die Personenlöschung. Der Beleg bleibt
# wahr: der eingefrorene Name und der Bestätigungszeitpunkt bleiben, nur die Identität des gelöschten
# Kontos entfällt.
CASH_HANDOVER_FROZEN_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_cash_handover_frozen_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        -- Mandanten-Kaskade: erlaubt; sonst ist eine bestätigte/abgebrochene Übergabe unlöschbar.
        IF NOT EXISTS (SELECT 1 FROM public.tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;
        END IF;
        IF OLD.status IN ('confirmed', 'cancelled') THEN
            RAISE EXCEPTION 'HX027: Eine bestätigte oder abgebrochene Kassenübergabe ist unveränderlich';
        END IF;
        RETURN OLD;
    END IF;
    -- UPDATE: nur Änderungen an den eingefrorenen Inhaltsspalten ablehnen (FK-Null-Setzungen zulassen).
    IF OLD.status IN ('confirmed', 'cancelled') AND (
           NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.as_of_date IS DISTINCT FROM OLD.as_of_date
        OR NEW.status IS DISTINCT FROM OLD.status
        OR NEW.note IS DISTINCT FROM OLD.note
        OR NEW.outgoing_name IS DISTINCT FROM OLD.outgoing_name
        OR NEW.incoming_name IS DISTINCT FROM OLD.incoming_name
        OR NEW.outgoing_confirmed_at IS DISTINCT FROM OLD.outgoing_confirmed_at
        OR NEW.incoming_confirmed_at IS DISTINCT FROM OLD.incoming_confirmed_at
        OR NEW.confirmed_at IS DISTINCT FROM OLD.confirmed_at
    ) THEN
        RAISE EXCEPTION 'HX027: Eine bestätigte oder abgebrochene Kassenübergabe ist unveränderlich';
    END IF;
    RETURN NEW;
END;
$$;
"""

# BEFORE-Trigger der Zeile: Snapshot-Zeilen werden nie geändert (UPDATE immer HX028). Gelöscht werden
# sie nur, solange die Übergabe offen ist (Neuberechnung ersetzt sie) oder bei Kaskade (Mandant/
# Übergabe gelöscht).
CASH_HANDOVER_LINE_FROZEN_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_cash_handover_line_frozen_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_status text;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'HX028: Eine Snapshot-Zeile der Kassenübergabe ist unveränderlich';
    END IF;
    -- TG_OP = 'DELETE'
    IF NOT EXISTS (SELECT 1 FROM public.tenant WHERE id = OLD.tenant_id) THEN
        RETURN OLD;
    END IF;
    SELECT status INTO v_status FROM public.cash_handover WHERE id = OLD.handover_id;
    -- Übergabe gerade gelöscht (Kaskade) oder noch offen (Neuberechnung): erlaubt.
    IF v_status IS NULL OR v_status = 'open' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'HX028: Eine Snapshot-Zeile der Kassenübergabe ist unveränderlich';
END;
$$;
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.cash_handover (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            as_of_date date NOT NULL,
            status text NOT NULL DEFAULT 'open',
            outgoing_person_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
            incoming_person_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
            outgoing_name text,
            incoming_name text,
            note text,
            outgoing_confirmed_at timestamptz,
            outgoing_confirmed_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            incoming_confirmed_at timestamptz,
            incoming_confirmed_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            confirmed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_cash_handover_public_id UNIQUE (public_id),
            CONSTRAINT ck_cash_handover_status CHECK (status IN ('open', 'confirmed', 'cancelled')),
            CONSTRAINT ck_cash_handover_note CHECK (note IS NULL OR char_length(note) <= 2000),
            CONSTRAINT ck_cash_handover_out_name CHECK (outgoing_name IS NULL OR char_length(outgoing_name) <= 200),
            CONSTRAINT ck_cash_handover_in_name CHECK (incoming_name IS NULL OR char_length(incoming_name) <= 200),
            -- Ein bestätigender Akteur bedingt einen Zeitstempel. Umgekehrt darf der Akteur fehlen,
            -- obwohl der Zeitstempel gesetzt ist: wird die Person gelöscht (Recht auf Vergessen,
            -- FK ON DELETE SET NULL), bleibt der Zeitpunkt der Bestätigung erhalten, die Identität
            -- des Akteurs entfällt.
            CONSTRAINT ck_cash_handover_out_confirm CHECK (outgoing_confirmed_by IS NULL OR outgoing_confirmed_at IS NOT NULL),
            CONSTRAINT ck_cash_handover_in_confirm CHECK (incoming_confirmed_by IS NULL OR incoming_confirmed_at IS NOT NULL),
            -- confirmed_at nur im Status 'confirmed'; bestätigt verlangt beide Seiten.
            CONSTRAINT ck_cash_handover_confirmed_at CHECK (confirmed_at IS NULL OR status = 'confirmed'),
            CONSTRAINT ck_cash_handover_confirmed CHECK (
                status <> 'confirmed'
                OR (outgoing_confirmed_at IS NOT NULL AND incoming_confirmed_at IS NOT NULL AND confirmed_at IS NOT NULL)
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_cash_handover_tenant ON public.cash_handover (tenant_id)")
    op.execute("CREATE INDEX idx_cash_handover_book ON public.cash_handover (book_id, as_of_date)")
    op.execute("CREATE INDEX idx_cash_handover_created_by ON public.cash_handover (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_cash_handover_updated_by ON public.cash_handover (updated_by) WHERE updated_by IS NOT NULL")

    op.execute(
        """
        CREATE TABLE public.cash_handover_line (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            handover_id bigint NOT NULL REFERENCES cash_handover(id) ON DELETE CASCADE,
            finance_account_id bigint NOT NULL REFERENCES finance_account(id) ON DELETE CASCADE,
            balance_rappen bigint NOT NULL,
            account_name text NOT NULL,
            currency text NOT NULL DEFAULT 'CHF',
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_cash_handover_line_public_id UNIQUE (public_id),
            CONSTRAINT uq_cash_handover_line_account UNIQUE (handover_id, finance_account_id),
            CONSTRAINT ck_cash_handover_line_name CHECK (char_length(account_name) <= 200)
        )
        """
    )
    op.execute("CREATE INDEX idx_cash_handover_line_tenant ON public.cash_handover_line (tenant_id)")
    op.execute("CREATE INDEX idx_cash_handover_line_handover ON public.cash_handover_line (handover_id)")
    op.execute("CREATE INDEX idx_cash_handover_line_account ON public.cash_handover_line (finance_account_id)")

    for table in ("cash_handover", "cash_handover_line"):
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabellennamen
        for role in _RESTRICTED_ROLES:
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
            )  # sql-ok: feste Rollen- und Tabellennamen

    op.execute(CASH_HANDOVER_GUARD)
    op.execute(
        "CREATE TRIGGER trg_cash_handover_guard BEFORE INSERT OR UPDATE ON public.cash_handover "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_cash_handover_guard()"
    )
    op.execute(CASH_HANDOVER_FROZEN_GUARD)
    # Name mit vorangestelltem 'z', damit der Frozen-Guard nach dem Basis-Guard läuft (BEFORE-Trigger
    # feuern alphabetisch nach Triggername); so prüft der Basis-Guard zuerst Mandant/Buch.
    op.execute(
        "CREATE TRIGGER trg_cash_handover_zfrozen BEFORE UPDATE OR DELETE ON public.cash_handover "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_cash_handover_frozen_guard()"
    )
    op.execute(CASH_HANDOVER_LINE_GUARD)
    op.execute(
        "CREATE TRIGGER trg_cash_handover_line_guard BEFORE INSERT OR UPDATE ON public.cash_handover_line "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_cash_handover_line_guard()"
    )
    op.execute(CASH_HANDOVER_LINE_FROZEN_GUARD)
    op.execute(
        "CREATE TRIGGER trg_cash_handover_line_zfrozen BEFORE UPDATE OR DELETE ON public.cash_handover_line "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_cash_handover_line_frozen_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_cash_handover_line_zfrozen ON public.cash_handover_line")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_cash_handover_line_frozen_guard()")
    op.execute("DROP TRIGGER IF EXISTS trg_cash_handover_line_guard ON public.cash_handover_line")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_cash_handover_line_guard()")
    op.execute("DROP TRIGGER IF EXISTS trg_cash_handover_zfrozen ON public.cash_handover")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_cash_handover_frozen_guard()")
    op.execute("DROP TRIGGER IF EXISTS trg_cash_handover_guard ON public.cash_handover")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_cash_handover_guard()")
    op.execute("DROP TABLE IF EXISTS public.cash_handover_line")
    op.execute("DROP TABLE IF EXISTS public.cash_handover")
