"""Anfrage mit Entscheid (1.20 K12 FU2)

Revision ID: 3090_approval_request
Revises: 3080_platform_admin_db_role
Create Date: 2026-12-28

Gemeinsames Objekt «Anfrage mit Entscheid» (Bau-Prüfung ``release-1.20/fundament-BAU-PRUEFUNG.md`` §3, Entscheide
28.12.2026): jemand fragt an, eine andere Person entscheidet. Fachmodule (zuerst Auslagen, FU4) bleiben Eigentümer ihrer
Daten; die Anfrage hält nur Gegenstand (Art, ID, Fassung, Hash), Status, Entscheid und Verlauf.

* ``approval_request`` - eine Anfrage je Gegenstand (``uq_approval_request_subject``); eine geänderte Fassung erhöht
  ``revision`` und setzt den Hash neu. Status ``open`` → ``approved`` | ``rejected`` | ``changes_requested`` |
  ``withdrawn``; ``changes_requested`` → ``open`` (neue Fassung) | ``withdrawn``. Der Trigger
  ``hocx_approval_request_guard`` erzwingt die Übergänge, hält Gegenstand und Antragsteller fest, macht Endzustände
  unveränderlich und verlangt bei ``approved``/``rejected`` eine entscheidende Person, die **nicht** die anfragende ist
  (Vier-Augen auch in der Datenbank).
* ``approval_request_entry`` - Verlauf, nur anfügen (einzige Änderung: die Person fällt per ``ON DELETE SET NULL`` weg).

Beide mit ``tenant_id`` und RLS ``tenant_isolation``; externe Rollen ohne Rechte (die Assistent-Sicht kommt mit FU3).
"""

from alembic import op

revision = "3090_approval_request"
down_revision = "3080_platform_admin_db_role"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
_TABLES = ("approval_request", "approval_request_entry")
STATUSES = ("open", "approved", "rejected", "changes_requested", "withdrawn")
ACTIONS = ("submitted", "resubmitted", "approved", "rejected", "changes_requested", "withdrawn", "reminded")

GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_approval_request_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
    v_ok boolean;
    -- Spalten, die sich ohne neue Fassung ändern dürfen (Erinnerung, Zähler, Personen-Verweis fällt weg)
    v_volatile text[] := ARRAY['reminded_at', 'reminder_count', 'updated_at', 'lock_version', 'requested_by'];
    -- zusätzlich beim Entscheid bzw. bei der Rückfrage
    v_decision text[] := ARRAY['status', 'reason', 'decided_by', 'decided_at'];
    -- zusätzlich bei einer neuen Fassung
    v_content text[] := ARRAY['revision', 'subject_hash', 'title', 'amount_rappen', 'currency', 'submitted_at', 'submitted_by',
                              'status', 'reason'];
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'open' OR NEW.revision <> 1 OR NEW.decided_by IS NOT NULL OR NEW.decided_at IS NOT NULL
           OR NEW.requester_user_id IS DISTINCT FROM NEW.requested_by OR NEW.submitted_by IS DISTINCT FROM NEW.requested_by THEN
            RAISE EXCEPTION 'Anfrage beginnt offen in Fassung 1 durch die anfragende Person' USING ERRCODE = 'P0001', HINT = 'HX031';
        END IF;
        RETURN NEW;
    END IF;
    -- Gegenstand und Herkunft bleiben fest; die Kopie requester_user_id (ohne Fremdschlüssel) bleibt auch nach dem
    -- Löschen des Kontos und trägt die Vier-Augen-Prüfung
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.public_id IS DISTINCT FROM OLD.public_id
       OR NEW.kind IS DISTINCT FROM OLD.kind OR NEW.subject_type IS DISTINCT FROM OLD.subject_type
       OR NEW.subject_id IS DISTINCT FROM OLD.subject_id OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.requester_user_id IS DISTINCT FROM OLD.requester_user_id OR NEW.requester_label IS DISTINCT FROM OLD.requester_label
       OR (NEW.requested_by IS DISTINCT FROM OLD.requested_by AND NEW.requested_by IS NOT NULL) THEN
        RAISE EXCEPTION 'Gegenstand und Antragsteller einer Anfrage sind fest' USING ERRCODE = 'P0001', HINT = 'HX031';
    END IF;
    IF OLD.status IN ('approved', 'rejected', 'withdrawn') THEN
        -- Endzustand: nur noch Wegfall von Personen-Verweisen
        IF (to_jsonb(NEW) - 'requested_by' - 'decided_by') = (to_jsonb(OLD) - 'requested_by' - 'decided_by')
           AND (NEW.decided_by IS NOT DISTINCT FROM OLD.decided_by OR NEW.decided_by IS NULL) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Entschiedene Anfragen sind unveränderlich' USING ERRCODE = 'P0001', HINT = 'HX031';
    END IF;
    IF NEW.status = OLD.status AND NEW.revision = OLD.revision THEN
        -- gleiche Fassung, gleicher Status: Inhalt und Hash fest (TOCTOU), nur Erinnerung/Zähler
        v_ok := (to_jsonb(NEW) - v_volatile) = (to_jsonb(OLD) - v_volatile);
    ELSIF OLD.status = 'open' AND NEW.status IN ('approved', 'rejected', 'changes_requested', 'withdrawn')
          AND NEW.revision = OLD.revision THEN
        v_ok := (to_jsonb(NEW) - v_volatile - v_decision) = (to_jsonb(OLD) - v_volatile - v_decision);
    ELSIF OLD.status = 'changes_requested' AND NEW.status = 'withdrawn' AND NEW.revision = OLD.revision THEN
        v_ok := (to_jsonb(NEW) - v_volatile - v_decision) = (to_jsonb(OLD) - v_volatile - v_decision);
    ELSIF OLD.status IN ('open', 'changes_requested') AND NEW.status = 'open' AND NEW.revision = OLD.revision + 1 THEN
        -- neue Fassung: nur durch die anfragende Person (Vier-Augen: Inhalt und Freigabe nie aus derselben Hand)
        v_ok := (to_jsonb(NEW) - v_volatile - v_content) = (to_jsonb(OLD) - v_volatile - v_content)
                AND NEW.submitted_by IS NOT DISTINCT FROM NEW.requester_user_id;
    ELSE
        v_ok := false;
    END IF;
    IF NOT v_ok THEN
        RAISE EXCEPTION 'Ungültige Änderung der Anfrage' USING ERRCODE = 'P0001', HINT = 'HX031';
    END IF;
    IF NEW.status IN ('approved', 'rejected') THEN
        IF NEW.decided_by IS NULL OR NEW.decided_at IS NULL THEN
            RAISE EXCEPTION 'Entscheid ohne entscheidende Person' USING ERRCODE = 'P0001', HINT = 'HX031';
        END IF;
        IF NEW.decided_by = NEW.requester_user_id OR NEW.decided_by = NEW.submitted_by THEN
            RAISE EXCEPTION 'Vier-Augen: die anfragende Person entscheidet nicht selbst' USING ERRCODE = 'P0001', HINT = 'HX032';
        END IF;
    ELSIF NEW.decided_by IS NOT NULL OR NEW.decided_at IS NOT NULL THEN
        RAISE EXCEPTION 'Entscheid nur bei freigegeben oder zurückgewiesen' USING ERRCODE = 'P0001', HINT = 'HX031';
    END IF;
    RETURN NEW;
END
$$;
"""  # sql-ok: feste Bezeichner

ENTRY_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_approval_request_entry_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.actor_user_id IS NULL AND OLD.actor_user_id IS NOT NULL
           AND (to_jsonb(NEW) - 'actor_user_id') = (to_jsonb(OLD) - 'actor_user_id') THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Der Verlauf einer Anfrage ist unveränderlich' USING ERRCODE = 'P0001', HINT = 'HX031';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.approval_request r WHERE r.id = NEW.request_id AND r.tenant_id = NEW.tenant_id) THEN
        RAISE EXCEPTION 'Verlauf passt nicht zur Anfrage' USING ERRCODE = 'P0001', HINT = 'HX031';
    END IF;
    RETURN NEW;
END
$$;
"""  # sql-ok: feste Bezeichner


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE public.approval_request (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            kind text NOT NULL,
            subject_type text NOT NULL,
            subject_id bigint NOT NULL,
            revision integer NOT NULL DEFAULT 1,
            subject_hash text NOT NULL,
            title text NOT NULL,
            amount_rappen bigint,
            currency text NOT NULL DEFAULT 'CHF',
            requested_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            requester_user_id bigint,
            submitted_by bigint,
            requester_label text,
            status text NOT NULL DEFAULT 'open',
            reason text,
            decided_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            decided_at timestamptz,
            submitted_at timestamptz NOT NULL DEFAULT now(),
            reminded_at timestamptz,
            reminder_count integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_approval_request_subject UNIQUE (tenant_id, kind, subject_type, subject_id),
            CONSTRAINT ck_approval_request_kind CHECK (kind ~ '^[a-z][a-z0-9_]*$' AND char_length(kind) <= 40
                AND subject_type ~ '^[a-z][a-z0-9_]*$' AND char_length(subject_type) <= 40),
            CONSTRAINT ck_approval_request_status CHECK (status IN ({_in(STATUSES)})),
            CONSTRAINT ck_approval_request_revision CHECK (revision >= 1),
            CONSTRAINT ck_approval_request_hash CHECK (subject_hash ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_approval_request_texts CHECK (char_length(title) BETWEEN 1 AND 200
                AND (requester_label IS NULL OR char_length(requester_label) <= 120)
                AND (reason IS NULL OR char_length(reason) <= 2000)),
            CONSTRAINT ck_approval_request_amount CHECK (amount_rappen IS NULL OR amount_rappen BETWEEN 0 AND 10000000000000),
            CONSTRAINT ck_approval_request_currency CHECK (currency ~ '^[A-Z]{{3}}$'),
            CONSTRAINT ck_approval_request_reminders CHECK (reminder_count >= 0),
            CONSTRAINT ck_approval_request_requester CHECK (requester_user_id IS NOT NULL OR requester_label IS NOT NULL),
            CONSTRAINT ck_approval_request_decision CHECK ((status IN ('approved', 'rejected')) = (decided_at IS NOT NULL))
        )
    """)  # sql-ok: feste Werte aus dieser Migration
    op.execute("CREATE INDEX idx_approval_request_open ON public.approval_request (tenant_id, kind, submitted_at) "
               "WHERE status = 'open'")
    op.execute("CREATE INDEX idx_approval_request_requester ON public.approval_request (requested_by, created_at) "
               "WHERE requested_by IS NOT NULL")
    op.execute("CREATE INDEX idx_approval_request_decided_by ON public.approval_request (decided_by) WHERE decided_by IS NOT NULL")
    op.execute(f"""
        CREATE TABLE public.approval_request_entry (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            request_id bigint NOT NULL REFERENCES approval_request(id) ON DELETE CASCADE,
            action text NOT NULL,
            revision integer NOT NULL,
            actor_user_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
            reason text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_approval_request_entry_action CHECK (action IN ({_in(ACTIONS)})),
            CONSTRAINT ck_approval_request_entry_reason CHECK (reason IS NULL OR char_length(reason) <= 2000)
        )
    """)  # sql-ok: feste Werte aus dieser Migration
    op.execute("CREATE INDEX idx_approval_request_entry_request ON public.approval_request_entry (request_id, created_at, id)")
    op.execute("CREATE INDEX idx_approval_request_entry_tenant ON public.approval_request_entry (tenant_id)")
    op.execute("CREATE INDEX idx_approval_request_entry_actor ON public.approval_request_entry (actor_user_id) "
               "WHERE actor_user_id IS NOT NULL")
    op.execute(GUARD)
    op.execute(ENTRY_GUARD)
    op.execute("CREATE TRIGGER trg_approval_request_guard BEFORE INSERT OR UPDATE ON public.approval_request "
               "FOR EACH ROW EXECUTE FUNCTION public.hocx_approval_request_guard()")
    op.execute("CREATE TRIGGER trg_approval_request_entry_guard BEFORE INSERT OR UPDATE ON public.approval_request_entry "
               "FOR EACH ROW EXECUTE FUNCTION public.hocx_approval_request_entry_guard()")
    for table in _TABLES:
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname
        for role in _EXTERNAL_ROLES:
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
            )  # sql-ok: feste Rollen- und Tabellennamen


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.approval_request_entry")
    op.execute("DROP TABLE IF EXISTS public.approval_request")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_approval_request_entry_guard()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_approval_request_guard()")
