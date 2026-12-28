"""Ereignis-Outbox (1.20 K12 FU1)

Revision ID: 3000_domain_event_outbox
Revises: 2410_billing_function_grants
Create Date: 2026-12-28

Fundament «Ereignis-Outbox» (Bau-Prüfung ``release-1.20/fundament-BAU-PRUEFUNG.md`` §2, Strategie-Review §D, WF-03):
eine Fachänderung und das Ereignis darüber entstehen in derselben Transaktion; der Loop ``domain_event_dispatch``
verarbeitet sie danach mindestens einmal (``app/events``). Nur das Gerüst - noch keine fachlichen Ereignisse.

* ``domain_event`` - ein Ereignis (Typ/Version aus dem Katalog im Code, Ressource, Revision, Person, Korrelation,
  kleiner Payload). Unveränderlich (Trigger ``hocx_domain_event_guard``): nur INSERT und DELETE; einzige erlaubte
  Änderung ist das Wegfallen der Person per ``ON DELETE SET NULL``.
* ``domain_event_delivery`` - je Ereignis und Empfänger eine Zeile (``uq_domain_event_delivery``: Idempotenz), mit
  Status, Versuchen, nächstem Versuch und Lease (``locked_until`` + ``lease_id`` als Fencing). Der Trigger hält
  Mandant/Ereignis/Empfänger fest und den Mandanten gleich dem des Ereignisses.

Beide mit ``tenant_id`` NOT NULL und RLS ``tenant_isolation`` (fail-closed); externe Rollen ohne Rechte. Kein
Assistent-Zugang (technische Daten), kein Organisations-Export/-Klon (flüchtig wie ``notification``), Löschung über
``ON DELETE CASCADE``. Keine Änderung an bestehenden Daten.
"""

from alembic import op

revision = "3000_domain_event_outbox"
down_revision = "2410_billing_function_grants"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
_TABLES = ("domain_event", "domain_event_delivery")

GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_domain_event_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
    event_tenant bigint;
BEGIN
    IF TG_TABLE_NAME = 'domain_event' THEN
        IF TG_OP = 'UPDATE' THEN
            -- Einzige erlaubte Änderung: die handelnde Person fällt per ON DELETE SET NULL weg.
            IF NEW.actor_user_id IS NULL AND OLD.actor_user_id IS NOT NULL
               AND (to_jsonb(NEW) - 'actor_user_id') = (to_jsonb(OLD) - 'actor_user_id') THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Ereignisse sind unveränderlich' USING ERRCODE = 'P0001', HINT = 'HX030';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' AND (NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.event_id IS DISTINCT FROM OLD.event_id
                             OR NEW.consumer IS DISTINCT FROM OLD.consumer) THEN
        RAISE EXCEPTION 'Zustellung gehört fest zu Ereignis und Empfänger' USING ERRCODE = 'P0001', HINT = 'HX030';
    END IF;
    IF TG_OP = 'INSERT' THEN
        SELECT tenant_id INTO event_tenant FROM public.domain_event WHERE id = NEW.event_id;
        IF event_tenant IS DISTINCT FROM NEW.tenant_id THEN
            RAISE EXCEPTION 'Zustellung passt nicht zum Ereignis' USING ERRCODE = 'P0001', HINT = 'HX030';
        END IF;
    END IF;
    RETURN NEW;
END
$$;
"""  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.domain_event (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            event_type text NOT NULL,
            event_version integer NOT NULL DEFAULT 1,
            resource_type text NOT NULL,
            resource_id text NOT NULL,
            resource_revision integer,
            actor_user_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
            occurred_at timestamptz NOT NULL DEFAULT now(),
            correlation_id text,
            causation_id uuid,
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            CONSTRAINT ck_domain_event_type CHECK (event_type ~ '^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$'
                AND char_length(event_type) <= 80),
            CONSTRAINT ck_domain_event_version CHECK (event_version BETWEEN 1 AND 1000),
            CONSTRAINT ck_domain_event_resource CHECK (char_length(resource_type) BETWEEN 1 AND 60
                AND char_length(resource_id) BETWEEN 1 AND 80),
            CONSTRAINT ck_domain_event_revision CHECK (resource_revision IS NULL OR resource_revision >= 0),
            CONSTRAINT ck_domain_event_correlation CHECK (correlation_id IS NULL OR char_length(correlation_id) <= 100),
            CONSTRAINT ck_domain_event_payload CHECK (jsonb_typeof(payload) = 'object' AND pg_column_size(payload) <= 4096)
        )
    """)
    op.execute("CREATE INDEX idx_domain_event_tenant ON public.domain_event (tenant_id, occurred_at)")
    op.execute("CREATE INDEX idx_domain_event_resource ON public.domain_event (tenant_id, resource_type, resource_id)")
    op.execute("CREATE INDEX idx_domain_event_occurred ON public.domain_event (occurred_at)")
    op.execute("""
        CREATE TABLE public.domain_event_delivery (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            event_id bigint NOT NULL REFERENCES domain_event(id) ON DELETE CASCADE,
            consumer text NOT NULL,
            status text NOT NULL DEFAULT 'pending',
            attempts integer NOT NULL DEFAULT 0,
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            locked_until timestamptz,
            lease_id uuid,
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            done_at timestamptz,
            CONSTRAINT uq_domain_event_delivery UNIQUE (event_id, consumer),
            CONSTRAINT ck_domain_event_delivery_status CHECK (status IN ('pending', 'done', 'failed')),
            CONSTRAINT ck_domain_event_delivery_consumer CHECK (consumer ~ '^[a-z][a-z0-9_.]*$' AND char_length(consumer) <= 80),
            CONSTRAINT ck_domain_event_delivery_attempts CHECK (attempts >= 0),
            CONSTRAINT ck_domain_event_delivery_error CHECK (last_error IS NULL OR char_length(last_error) <= 500),
            CONSTRAINT ck_domain_event_delivery_done CHECK ((status = 'done') = (done_at IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX idx_domain_event_delivery_due ON public.domain_event_delivery (next_attempt_at) "
               "WHERE status = 'pending'")
    op.execute("CREATE INDEX idx_domain_event_delivery_tenant ON public.domain_event_delivery (tenant_id, status)")
    op.execute(GUARD)
    for table in _TABLES:
        op.execute(f"CREATE TRIGGER trg_{table}_guard BEFORE INSERT OR UPDATE ON public.{table} "
                   "FOR EACH ROW EXECUTE FUNCTION public.hocx_domain_event_guard()")  # sql-ok: feste Tabellennamen
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname
        for role in _EXTERNAL_ROLES:
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
            )  # sql-ok: feste Rollen- und Tabellennamen


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.domain_event_delivery")
    op.execute("DROP TABLE IF EXISTS public.domain_event")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_domain_event_guard()")
