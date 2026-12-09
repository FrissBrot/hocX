"""Sammelpendenz: Eltern/Kind-Pendenzen (hocX 1.14, Plan Pendenzen neu, Abschnitt A).

Eine Pendenz für mehrere Personen kann auf zwei Arten erledigt werden:

- ``completion_mode = 'shared'`` (bisher, Standard): eine Pendenz für alle; erledigt eine Person sie,
  ist sie für alle erledigt (Mehrfachzuweisung über ``protocol_todo_assignee``). Alle bestehenden
  Pendenzen bleiben unverändert «gemeinsam».
- ``completion_mode = 'individual'`` («Sammelpendenz»): die Eltern-Pendenz trägt Aufgabe, Fälligkeit,
  Tags und Notizen für alle, aber selbst keine verantwortliche Person; je Person gibt es eine
  Kind-Pendenz (``parent_id``), die die Person selbst erledigt. Kinder liegen im selben
  Protokollblock wie die Eltern-Pendenz (gleiche Sichtbarkeit und Freigabe wie Protokoll-Pendenzen,
  Meldungen erst beim Protokollabschluss), erscheinen aber nicht als eigene Zeilen im Protokoll.

Datenbank-Regeln:
- ``parent_id`` zeigt über (parent_id, tenant_id) -> (id, tenant_id) nur auf eine Pendenz desselben
  Mandanten (zusammengesetzter Fremdschlüssel; RLS-Policy der Tabelle gilt unverändert).
  Löschen der Eltern-Pendenz löscht die Kinder mit.
- Eine Kind-Pendenz ist nie selbst Sammelpendenz (Check-Constraint).
- Die Reihenfolge im Protokollblock (bisher UNIQUE (protocol_element_block_id, sort_index)) gilt nur
  noch für sichtbare Zeilen (``parent_id IS NULL``); Kinder übernehmen die Sortierung der Eltern.
- Status der Eltern-Pendenz folgt den Kindern (Trigger ``trg_protocol_todo_collective_status``): alle
  erledigt/abgebrochen -> erledigt (abgebrochen, wenn keines erledigt ist), sonst «in Arbeit», sobald
  eines begonnen oder erledigt ist, sonst offen. So stimmt der Status auch, wenn ein Kind über einen
  anderen Weg (CalDAV, Abgabebox-Trigger) schliesst.

Revision ID: 0960_todo_collective
Revises: 0950_log_hash_chain
Create Date: 2026-12-09
"""

from alembic import op

revision = "0960_todo_collective"
down_revision = "0950_log_hash_chain"
branch_labels = None
depends_on = None


_SYNC_FUNCTION = """
CREATE OR REPLACE FUNCTION public.protocol_todo_collective_status() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public
AS $$
DECLARE
    v_parent BIGINT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_parent := OLD.parent_id;
    ELSE
        v_parent := NEW.parent_id;
    END IF;
    -- Kind in eine andere Eltern-Pendenz verschoben (kommt nicht vor) oder aus ihr gelöst:
    -- auch die bisherige Eltern-Pendenz nachführen.
    IF TG_OP = 'UPDATE' AND OLD.parent_id IS NOT NULL AND OLD.parent_id IS DISTINCT FROM NEW.parent_id THEN
        PERFORM public.protocol_todo_collective_resync(OLD.parent_id);
    END IF;
    IF v_parent IS NOT NULL THEN
        PERFORM public.protocol_todo_collective_resync(v_parent);
    END IF;
    RETURN NULL;
END;
$$;
"""

_RESYNC_FUNCTION = """
CREATE OR REPLACE FUNCTION public.protocol_todo_collective_resync(p_parent BIGINT) RETURNS void
    LANGUAGE plpgsql SET search_path = pg_catalog, public
AS $$
DECLARE
    v_total INTEGER;
    v_closed INTEGER;
    v_done INTEGER;
    v_started INTEGER;
    v_code TEXT;
BEGIN
    SELECT count(*),
           count(*) FILTER (WHERE s.code IN ('done', 'cancelled')),
           count(*) FILTER (WHERE s.code = 'done'),
           count(*) FILTER (WHERE s.code IN ('in_progress', 'done'))
      INTO v_total, v_closed, v_done, v_started
      FROM protocol_todo c
      JOIN todo_status s ON s.id = c.todo_status_id
     WHERE c.parent_id = p_parent AND NOT c.pending_delete;
    IF v_total = 0 THEN
        -- Ohne (aktive) Kinder bleibt der Status, wie er ist
        RETURN;
    END IF;
    IF v_closed = v_total THEN
        v_code := CASE WHEN v_done > 0 THEN 'done' ELSE 'cancelled' END;
    ELSIF v_started > 0 THEN
        v_code := 'in_progress';
    ELSE
        v_code := 'open';
    END IF;
    UPDATE protocol_todo p
       SET todo_status_id = s.id,
           completed_at = CASE
               WHEN v_code IN ('done', 'cancelled') THEN COALESCE(p.completed_at, now())
               ELSE NULL
           END
      FROM todo_status s
     WHERE p.id = p_parent
       AND s.code = v_code
       AND (p.todo_status_id IS DISTINCT FROM s.id
            OR (v_code IN ('done', 'cancelled')) <> (p.completed_at IS NOT NULL));
END;
$$;
"""


def upgrade() -> None:
    op.execute(
        "ALTER TABLE public.protocol_todo "
        "ADD COLUMN parent_id BIGINT, "
        "ADD COLUMN completion_mode TEXT NOT NULL DEFAULT 'shared'"
    )
    op.execute(
        "ALTER TABLE public.protocol_todo ADD CONSTRAINT ck_protocol_todo_completion_mode "
        "CHECK (completion_mode IN ('shared', 'individual'))"
    )
    op.execute(
        "ALTER TABLE public.protocol_todo ADD CONSTRAINT ck_protocol_todo_child_not_collective "
        "CHECK (parent_id IS NULL OR completion_mode = 'shared')"
    )
    # Ziel des zusammengesetzten Fremdschlüssels (Kind und Eltern-Pendenz im selben Mandanten)
    op.execute("ALTER TABLE public.protocol_todo ADD CONSTRAINT uq_protocol_todo_id_tenant UNIQUE (id, tenant_id)")
    op.execute(
        "ALTER TABLE public.protocol_todo ADD CONSTRAINT fk_protocol_todo_parent "
        "FOREIGN KEY (parent_id, tenant_id) REFERENCES public.protocol_todo (id, tenant_id) ON DELETE CASCADE"
    )
    op.execute("CREATE INDEX idx_protocol_todo_parent ON public.protocol_todo (parent_id) WHERE parent_id IS NOT NULL")
    # Reihenfolge im Block nur für die sichtbaren Zeilen (Kinder teilen die Position der Eltern)
    op.execute(
        "ALTER TABLE public.protocol_todo DROP CONSTRAINT IF EXISTS protocol_todo_protocol_element_block_id_sort_index_key"
    )
    op.execute("ALTER TABLE public.protocol_todo DROP CONSTRAINT IF EXISTS uq_protocol_todo_block_sort")
    op.execute(
        "CREATE UNIQUE INDEX uq_protocol_todo_block_sort ON public.protocol_todo (protocol_element_block_id, sort_index) "
        "WHERE parent_id IS NULL"
    )
    op.execute(_RESYNC_FUNCTION)
    op.execute(_SYNC_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_protocol_todo_collective_status "
        "AFTER INSERT OR DELETE OR UPDATE OF todo_status_id, parent_id, pending_delete ON public.protocol_todo "
        "FOR EACH ROW EXECUTE FUNCTION public.protocol_todo_collective_status()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_protocol_todo_collective_status ON public.protocol_todo")
    op.execute("DROP FUNCTION IF EXISTS public.protocol_todo_collective_status()")
    op.execute("DROP FUNCTION IF EXISTS public.protocol_todo_collective_resync(BIGINT)")
    # Sammelpendenzen zurück in gemeinsame Pendenzen: Personen der Kinder als Mitverantwortliche,
    # die erste als Hauptverantwortliche; danach die Kinder entfernen.
    op.execute(
        """
        INSERT INTO protocol_todo_assignee (protocol_todo_id, participant_id, sort_index)
        SELECT c.parent_id, c.assigned_participant_id, (row_number() OVER (PARTITION BY c.parent_id ORDER BY c.sort_index, c.id)) - 1
          FROM protocol_todo c
         WHERE c.parent_id IS NOT NULL AND c.assigned_participant_id IS NOT NULL
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        UPDATE protocol_todo p
           SET assigned_participant_id = a.participant_id
          FROM protocol_todo_assignee a
         WHERE a.protocol_todo_id = p.id AND a.sort_index = 0
           AND p.completion_mode = 'individual' AND p.assigned_participant_id IS NULL
        """
    )
    op.execute("DELETE FROM protocol_todo WHERE parent_id IS NOT NULL")
    # Zurückgestellte Trigger der Datenänderung jetzt auslösen: sonst scheitert das ALTER TABLE
    # unten in derselben Transaktion («pending trigger events», vgl. 1.13.1/0790)
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP INDEX IF EXISTS uq_protocol_todo_block_sort")
    op.execute(
        "ALTER TABLE public.protocol_todo ADD CONSTRAINT protocol_todo_protocol_element_block_id_sort_index_key "
        "UNIQUE (protocol_element_block_id, sort_index)"
    )
    op.execute("DROP INDEX IF EXISTS idx_protocol_todo_parent")
    op.execute("ALTER TABLE public.protocol_todo DROP CONSTRAINT IF EXISTS fk_protocol_todo_parent")
    op.execute("ALTER TABLE public.protocol_todo DROP CONSTRAINT IF EXISTS uq_protocol_todo_id_tenant")
    op.execute("ALTER TABLE public.protocol_todo DROP CONSTRAINT IF EXISTS ck_protocol_todo_child_not_collective")
    op.execute("ALTER TABLE public.protocol_todo DROP CONSTRAINT IF EXISTS ck_protocol_todo_completion_mode")
    op.execute("ALTER TABLE public.protocol_todo DROP COLUMN IF EXISTS completion_mode, DROP COLUMN IF EXISTS parent_id")
