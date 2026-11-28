"""Revision je Protokoll für den Live-Abgleich (Collaboration-Audit F-03, Option B, 1.7).

Jede bestätigte Änderung am Inhalt eines Protokolls erhöht ``protocol_revision.revision`` um genau
1 je Transaktion. Clients merken sich die zuletzt gesehene Revision; Snapshot, periodische
Meldung und Lücken in den Revisionen der Live-Ereignisse lösen ein Nachladen aus.

Zwei Wege erhöhen die Revision:
- Routen mit Live-Ereignis vermerken die Änderung (``collab_events.note_change``); ein
  ``before_commit``-Hook erhöht dann am Ende der Transaktion und kennt die exakte Revision für
  das Ereignis.
- Für alle übrigen Schreibwege (Hintergrundjobs, Abgabebox, Vorlagenabgleich ...) ein
  zurückgestellter Constraint-Trigger (``DEFERRABLE INITIALLY DEFERRED``) auf den Inhalts-
  tabellen. Er läuft beim Commit, also nach allen Zeilensperren der Transaktion (keine neue
  Sperrreihenfolge mitten in der Transaktion), und erhöht nur, wenn diese Transaktion das
  Protokoll noch nicht erhöht hat (``last_xact``).

SECURITY DEFINER: der Trigger läuft auch für die Abgabebox-Rolle (Pendenzen-Status über
``sync_todo_status_on_submission_file``), die auf diese Tabelle kein Recht hat. Er liest nur die
Protokoll-ID der geänderten Zeile und schreibt nur den Zähler dieses Protokolls.

Revision ID: 0283_protocol_revision
Revises: 0282a_alembic_version_select
Create Date: 2026-11-27
"""

from alembic import op

revision = "0283_protocol_revision"
down_revision = "0282a_alembic_version_select"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# (Tabelle, Ausdruck für die Protokoll-ID aus der Zeile r) - r ist NEW bzw. OLD
_TABLES = {
    "protocol_element": "r.protocol_id",
    "protocol_element_block": "(SELECT e.protocol_id FROM protocol_element e WHERE e.id = r.protocol_element_id)",
    "protocol_text": (
        "(SELECT e.protocol_id FROM protocol_element_block b JOIN protocol_element e ON e.id = b.protocol_element_id"
        " WHERE b.id = r.protocol_element_block_id)"
    ),
    "protocol_todo": (
        "(SELECT e.protocol_id FROM protocol_element_block b JOIN protocol_element e ON e.id = b.protocol_element_id"
        " WHERE b.id = r.protocol_element_block_id)"
    ),
    "protocol_image": (
        "(SELECT e.protocol_id FROM protocol_element_block b JOIN protocol_element e ON e.id = b.protocol_element_id"
        " WHERE b.id = r.protocol_element_block_id)"
    ),
    "agenda_item": "r.protocol_id",
}


def _row_function(table: str, expression: str) -> str:
    return f"""
        CREATE FUNCTION public.{table}_bump_protocol_revision() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE
          r {table}%ROWTYPE;
          v_protocol_id bigint;
        BEGIN
          IF TG_OP <> 'DELETE' THEN
            r := NEW;
            v_protocol_id := {expression};
            PERFORM public.protocol_revision_bump_deferred(v_protocol_id);
          END IF;
          IF TG_OP <> 'INSERT' THEN
            r := OLD;
            v_protocol_id := {expression};
            PERFORM public.protocol_revision_bump_deferred(v_protocol_id);
          END IF;
          RETURN NULL;
        END
        $$
    """


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE protocol_revision (
            protocol_id bigint PRIMARY KEY REFERENCES protocol(id) ON DELETE CASCADE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            revision bigint NOT NULL DEFAULT 0,
            last_xact xid8,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_protocol_revision_positive CHECK (revision >= 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_protocol_revision_tenant ON protocol_revision (tenant_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.protocol_revision FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy-Ausdrücke
    op.execute("ALTER TABLE public.protocol_revision ENABLE ROW LEVEL SECURITY")

    # Höchstens +1 je Transaktion und Protokoll; unbekannte/gelöschte Protokolle: nichts.
    op.execute(
        """
        CREATE FUNCTION public.protocol_revision_bump_deferred(p_protocol_id bigint) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        BEGIN
          IF p_protocol_id IS NULL THEN
            RETURN;
          END IF;
          INSERT INTO protocol_revision (protocol_id, tenant_id, revision, last_xact)
          SELECT p.id, p.tenant_id, 1, pg_current_xact_id() FROM protocol p WHERE p.id = p_protocol_id
          ON CONFLICT (protocol_id) DO UPDATE
            SET revision = protocol_revision.revision + 1, last_xact = EXCLUDED.last_xact, updated_at = now()
            WHERE protocol_revision.last_xact IS DISTINCT FROM EXCLUDED.last_xact;
        END
        $$
        """
    )
    for table, expression in _TABLES.items():
        op.execute(_row_function(table, expression))
        op.execute(
            f"""
            CREATE CONSTRAINT TRIGGER trg_{table}_protocol_revision
            AFTER INSERT OR UPDATE OR DELETE ON public.{table}
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION public.{table}_bump_protocol_revision()
            """  # sql-ok: feste Tabellennamen aus dem Code
        )

    # Protokoll selbst: nur sichtbare Inhalte (Titel, Status, Notizen, Nachverfolgen, Datum, Termin,
    # Reihenfolge), nicht z. B. Versionszähler oder Todo-Snapshot beim Abschliessen allein.
    op.execute(
        """
        CREATE FUNCTION public.protocol_bump_protocol_revision() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        BEGIN
          IF (OLD.title, OLD.status, OLD.session_notes, OLD.track_changes_enabled, OLD.protocol_date, OLD.event_id,
              OLD.agenda_order_customized)
             IS DISTINCT FROM
             (NEW.title, NEW.status, NEW.session_notes, NEW.track_changes_enabled, NEW.protocol_date, NEW.event_id,
              NEW.agenda_order_customized) THEN
            PERFORM public.protocol_revision_bump_deferred(NEW.id);
          END IF;
          RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_protocol_protocol_revision
        AFTER UPDATE ON public.protocol
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.protocol_bump_protocol_revision()
        """
    )

    # Explizite Erhöhung aus der Anwendung (before_commit): immer +1, liefert die neue Revision.
    op.execute(
        """
        CREATE FUNCTION public.protocol_revision_bump(p_protocol_id bigint) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE
          v_revision bigint;
        BEGIN
          -- Security-Review 1.7 (H1): SECURITY DEFINER umgeht die RLS. Ist die Sitzung an einen
          -- Mandanten gebunden (app.tenant_id, hocx_rls_tenant()), zählt die Funktion nur dessen
          -- Protokolle hoch; für ein fremdes liefert sie NULL und ändert nichts. Ohne Bindung
          -- (Hintergrundjobs, Wartung) wie bisher jedes Protokoll.
          INSERT INTO protocol_revision (protocol_id, tenant_id, revision, last_xact)
          SELECT p.id, p.tenant_id, 1, pg_current_xact_id() FROM protocol p
          WHERE p.id = p_protocol_id
            AND (public.hocx_rls_tenant() IS NULL OR p.tenant_id = public.hocx_rls_tenant())
          ON CONFLICT (protocol_id) DO UPDATE
            SET revision = protocol_revision.revision + 1, last_xact = EXCLUDED.last_xact, updated_at = now()
          RETURNING revision INTO v_revision;
          RETURN v_revision;
        END
        $$
        """
    )
    # SECURITY DEFINER-Funktionen nicht für jeden ausführbar: nur die Laufzeitrolle der App ruft
    # protocol_revision_bump direkt auf; die Trigger-Funktionen laufen über die Trigger.
    op.execute("REVOKE ALL ON FUNCTION public.protocol_revision_bump(bigint) FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION public.protocol_revision_bump_deferred(bigint) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.protocol_revision_bump(bigint) TO hocx_app")
    # Auch die Trigger-Funktionen (SECURITY DEFINER) nicht für PUBLIC: PostgreSQL prüft EXECUTE beim
    # Anlegen des Triggers (oben, als Eigentümer), nicht beim Auslösen - die Trigger laufen also
    # weiter für jede schreibende Rolle (auch die Abgabebox), ein direkter Aufruf ist aber niemandem
    # ausser dem Eigentümer möglich (Security-Review 1.7, H1).
    for table in (*_TABLES, "protocol"):
        op.execute(f"REVOKE ALL ON FUNCTION public.{table}_bump_protocol_revision() FROM PUBLIC")  # sql-ok: feste Tabellennamen

def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_protocol_protocol_revision ON public.protocol")
    op.execute("DROP FUNCTION IF EXISTS public.protocol_bump_protocol_revision()")
    for table in _TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_protocol_revision ON public.{table}")  # sql-ok: feste Tabellennamen
        op.execute(f"DROP FUNCTION IF EXISTS public.{table}_bump_protocol_revision()")  # sql-ok: feste Tabellennamen
    op.execute("DROP FUNCTION IF EXISTS public.protocol_revision_bump(bigint)")
    op.execute("DROP FUNCTION IF EXISTS public.protocol_revision_bump_deferred(bigint)")
    op.execute("DROP TABLE IF EXISTS protocol_revision")
