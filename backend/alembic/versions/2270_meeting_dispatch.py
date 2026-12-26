"""Einladung und Protokoll versenden (1.19, Roadmap D3)

- ``meeting_dispatch``: ein Versand (Einladung zu einem Termin bzw. Protokoll) mit Schnappschuss von
  Betreff/Text (≤ 4000 Zeichen), Optionen (Traktanden, Kalenderdatei, Knöpfe, PDF), Testversand,
  Anzahl. Wer, wann - nie die Adressen.
- ``meeting_dispatch_recipient``: je Person Status (queued|sent|failed|skipped) und Grund, Verweis auf
  die Benachrichtigung der Warteschlange (Versand, Wiederholung, Sperrgründe dort).
Beide mit ``tenant_id`` und RLS (Policy tenant_isolation). Connector/Assistent lesen nur die Spalten
«wann, welche Art, an wie viele» von ``meeting_dispatch`` (nie Betreff, Text, Empfänger); Abgabebox und
Foto-Worker nichts.

Revision ID: 2270_meeting_dispatch
Revises: 2260_supplier_invoice_vat_date
Create Date: 2026-12-26
"""

from alembic import op

revision = "2270_meeting_dispatch"
down_revision = "2260_supplier_invoice_vat_date"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")


def _rls(table: str) -> None:
    op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy, feste Tabelle
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabelle
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.meeting_dispatch (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            kind text NOT NULL,
            event_id bigint,
            protocol_id bigint REFERENCES protocol(id) ON DELETE CASCADE,
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            subject text NOT NULL,
            body text NOT NULL DEFAULT '',
            options jsonb NOT NULL DEFAULT '{}'::jsonb,
            is_test boolean NOT NULL DEFAULT false,
            draft boolean NOT NULL DEFAULT false,
            recipient_count integer NOT NULL DEFAULT 0,
            CONSTRAINT uq_meeting_dispatch_public_id UNIQUE (public_id),
            CONSTRAINT uq_meeting_dispatch_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT fk_meeting_dispatch_event FOREIGN KEY (tenant_id, event_id) REFERENCES event(tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_meeting_dispatch_kind CHECK (
                (kind = 'invitation' AND event_id IS NOT NULL) OR (kind = 'protocol' AND protocol_id IS NOT NULL)
            ),
            CONSTRAINT ck_meeting_dispatch_subject CHECK (char_length(subject) BETWEEN 1 AND 200),
            CONSTRAINT ck_meeting_dispatch_body CHECK (char_length(body) <= 4000),
            CONSTRAINT ck_meeting_dispatch_options CHECK (jsonb_typeof(options) = 'object'),
            CONSTRAINT ck_meeting_dispatch_count CHECK (recipient_count >= 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_meeting_dispatch_event ON public.meeting_dispatch (tenant_id, event_id, created_at DESC)")
    op.execute("CREATE INDEX idx_meeting_dispatch_protocol ON public.meeting_dispatch (tenant_id, protocol_id, created_at DESC)")
    op.execute(
        """
        CREATE TABLE public.meeting_dispatch_recipient (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            dispatch_id bigint NOT NULL,
            participant_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            status text NOT NULL DEFAULT 'queued',
            reason text,
            notification_id bigint,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_meeting_dispatch_recipient_dispatch FOREIGN KEY (tenant_id, dispatch_id)
                REFERENCES meeting_dispatch(tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT uq_meeting_dispatch_recipient UNIQUE (dispatch_id, participant_id),
            CONSTRAINT ck_meeting_dispatch_recipient_status CHECK (status IN ('queued', 'sent', 'failed', 'skipped')),
            CONSTRAINT ck_meeting_dispatch_recipient_reason CHECK (reason IS NULL OR char_length(reason) <= 40)
        )
        """
    )
    op.execute("CREATE INDEX idx_meeting_dispatch_recipient_notification ON public.meeting_dispatch_recipient (notification_id) WHERE notification_id IS NOT NULL")
    _rls("meeting_dispatch")
    _rls("meeting_dispatch_recipient")
    # Assistent/Connector (nur lesend): wann und an wie viele - nie Betreff, Text oder Empfänger
    for role in ("hocx_connector", "hocx_assistant"):
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"GRANT SELECT (id, tenant_id, kind, event_id, protocol_id, created_at, recipient_count, is_test, draft) "
            f"ON public.meeting_dispatch TO {role}; END IF; END $$"
        )  # sql-ok: feste Rollen-, Spalten- und Tabellennamen


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.meeting_dispatch_recipient")
    op.execute("DROP TABLE IF EXISTS public.meeting_dispatch")
