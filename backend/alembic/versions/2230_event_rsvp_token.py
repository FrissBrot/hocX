"""An-/Abmelden per Link (1.19 Roadmap D1)

Revision ID: 2230_event_rsvp_token
Revises: 2220_submission_arrival_notify
Create Date: 2026-12-26

Konzept ``release-1.19/roadmap-D-KONZEPT.md`` Abschnitt 1 und Entscheide R1-R4 (26.12.2026):

* ``event_rsvp_token`` - persönlicher Link einer eingeladenen Person auf einen Termin
  (``/termin#token=…``). Gespeichert wird nur der SHA-256-Hash (``token_hash`` UNIQUE); der Klartext
  steht nur in der Mail. ``tenant_id`` NOT NULL, RLS ``tenant_isolation``, REVOKE für Connector,
  Assistent, Abgabebox und Foto-Dienst (Tokens gehen nie an eine KI oder einen anderen Dienst).
  Mandantengleiche Fremdschlüssel auf ``event`` und ``app_user`` mit CASCADE: wird der Termin oder
  die Person gelöscht, verschwinden die Links.
* ``event.rsvp_link_enabled`` - Schalter je Termin, Standard an (R1: alle Termine mit Anwesenheit);
  vertrauliche Termine erzwingt der Dienst aus (``event_rsvp_link_service.event_linkable``).
* ``event_attendance.rsvp_channel`` für Connector und Assistent lesbar (nur Spaltenrecht): die
  Werkzeuge zählen «davon per Link geantwortet» (Zahlen von hocX, keine Namen).

Kein Backfill: bestehende Termine erhalten den Standard (an); Links entstehen erst mit der nächsten
Erinnerung bzw. Einladung (D2/D3).
"""

from __future__ import annotations

from alembic import op

revision = "2230_event_rsvp_token"
down_revision = "2220_submission_arrival_notify"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
_COUNTING_ROLES = ("hocx_connector", "hocx_assistant")


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Rollennamen


def upgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.event ADD COLUMN rsvp_link_enabled boolean NOT NULL DEFAULT true")
    op.execute(
        """
        CREATE TABLE public.event_rsvp_token (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            event_id bigint NOT NULL,
            participant_id bigint NOT NULL,
            token_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            last_used_at timestamptz,
            CONSTRAINT uq_event_rsvp_token_hash UNIQUE (token_hash),
            CONSTRAINT fk_event_rsvp_token_event FOREIGN KEY (tenant_id, event_id)
                REFERENCES event (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_event_rsvp_token_participant FOREIGN KEY (tenant_id, participant_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_event_rsvp_token_hash CHECK (char_length(token_hash) = 64)
        )
        """
    )
    op.execute("CREATE INDEX idx_event_rsvp_token_tenant ON public.event_rsvp_token (tenant_id)")
    op.execute("CREATE INDEX idx_event_rsvp_token_event ON public.event_rsvp_token (event_id, participant_id)")
    op.execute("CREATE INDEX idx_event_rsvp_token_participant ON public.event_rsvp_token (tenant_id, participant_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.event_rsvp_token FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.event_rsvp_token ENABLE ROW LEVEL SECURITY")
    for role in _EXTERNAL_ROLES:
        op.execute(_if_role(role, f"REVOKE ALL ON public.event_rsvp_token FROM {role}"))  # sql-ok: feste Rollennamen
    for role in _COUNTING_ROLES:
        op.execute(_if_role(role, f"GRANT SELECT (rsvp_channel) ON TABLE public.event_attendance TO {role}"))  # sql-ok: feste Bezeichner
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    for role in _COUNTING_ROLES:
        op.execute(_if_role(role, f"REVOKE SELECT (rsvp_channel) ON TABLE public.event_attendance FROM {role}"))  # sql-ok: feste Bezeichner
    op.execute("DROP TABLE IF EXISTS public.event_rsvp_token")
    op.execute("ALTER TABLE public.event DROP COLUMN IF EXISTS rsvp_link_enabled")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
