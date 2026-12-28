"""Pendenzen aus früherem Termin übernehmen: Herkunft merken (1.20)

Revision ID: 3010_todo_takeover_origin
Revises: 2410_billing_function_grants
Create Date: 2026-12-28

Konzept «Todo-Übernahme bei ähnlichen Terminen» (Entscheid 7, 16.12.2026: Herkunft dauerhaft merken).
Drei nullbare Spalten an ``protocol_todo``, alle mandantengleich und ``ON DELETE SET NULL`` nur für die
eigene Spalte (Muster 2000_project_core):

- ``takeover_event_id``: der Termin, IN den die Pendenz übernommen wurde. Die Pendenz gehört damit zu
  diesem Termin, auch wenn sie eine eigene Frist trägt (``services/todo_event_link.py``).
- ``takeover_source_event_id``: der frühere Termin, AUS dem sie übernommen wurde (Anzeige «übernommen
  aus …»; Titel nur bei Sicht auf den Termin).
- ``takeover_source_todo_id``: die frühere Pendenz (Verweis statt Dateikopie, Schutz vor doppelter
  Übernahme). Teil-Unique-Index: dieselbe frühere Pendenz höchstens einmal in denselben Termin.

Keine Daten werden geändert (alle Werte leer), darum kein Deploy-Test mit Bestand nötig.
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision = "3010_todo_takeover_origin"
down_revision = "2410_billing_function_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE public.protocol_todo "
        "ADD COLUMN takeover_event_id bigint, "
        "ADD COLUMN takeover_source_event_id bigint, "
        "ADD COLUMN takeover_source_todo_id bigint"
    )
    op.execute(
        "ALTER TABLE public.protocol_todo ADD CONSTRAINT fk_protocol_todo_takeover_event "
        "FOREIGN KEY (tenant_id, takeover_event_id) REFERENCES public.event (tenant_id, id) "
        "ON DELETE SET NULL (takeover_event_id)"
    )
    op.execute(
        "ALTER TABLE public.protocol_todo ADD CONSTRAINT fk_protocol_todo_takeover_source_event "
        "FOREIGN KEY (tenant_id, takeover_source_event_id) REFERENCES public.event (tenant_id, id) "
        "ON DELETE SET NULL (takeover_source_event_id)"
    )
    op.execute(
        "ALTER TABLE public.protocol_todo ADD CONSTRAINT fk_protocol_todo_takeover_source_todo "
        "FOREIGN KEY (takeover_source_todo_id, tenant_id) REFERENCES public.protocol_todo (id, tenant_id) "
        "ON DELETE SET NULL (takeover_source_todo_id)"
    )
    op.execute(
        "CREATE INDEX idx_protocol_todo_takeover_event ON public.protocol_todo (takeover_event_id) "
        "WHERE takeover_event_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX idx_protocol_todo_takeover_source_event ON public.protocol_todo (takeover_source_event_id) "
        "WHERE takeover_source_event_id IS NOT NULL"
    )
    # Schutz vor doppelter Übernahme (Entscheid 7): dieselbe frühere Pendenz höchstens einmal je Termin
    op.execute(
        "CREATE UNIQUE INDEX uq_protocol_todo_takeover ON public.protocol_todo (takeover_event_id, takeover_source_todo_id) "
        "WHERE takeover_event_id IS NOT NULL AND takeover_source_todo_id IS NOT NULL AND parent_id IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS public.uq_protocol_todo_takeover")
    op.execute("DROP INDEX IF EXISTS public.idx_protocol_todo_takeover_source_event")
    op.execute("DROP INDEX IF EXISTS public.idx_protocol_todo_takeover_event")
    op.execute("ALTER TABLE public.protocol_todo DROP CONSTRAINT IF EXISTS fk_protocol_todo_takeover_source_todo")
    op.execute("ALTER TABLE public.protocol_todo DROP CONSTRAINT IF EXISTS fk_protocol_todo_takeover_source_event")
    op.execute("ALTER TABLE public.protocol_todo DROP CONSTRAINT IF EXISTS fk_protocol_todo_takeover_event")
    op.execute(
        "ALTER TABLE public.protocol_todo DROP COLUMN IF EXISTS takeover_source_todo_id, "
        "DROP COLUMN IF EXISTS takeover_source_event_id, DROP COLUMN IF EXISTS takeover_event_id"
    )
