"""Änderungsverlauf je Protokoll (Collaboration 1.7, Entscheid «zuletzt geändert von X»).

Nur Metadaten, keine Inhalte: wer (``actor_user_id``), wann, welches Traktandum bzw. welcher Block,
welche Art der Änderung und die Protokoll-Revision als Verweis. Geschrieben von
``collab_events`` im selben Commit wie die Änderung.

Aufbewahrung: 365 Tage (Lösch-Job ``protocol_change_log_cleanup``), höchstens so lange wie das
Protokoll (ON DELETE CASCADE). Begründung: «zuletzt geändert von» braucht nur den jüngsten Eintrag
je Block; ein Jahr deckt den Zyklus eines Vereins (Jahresversammlung, Revision) ab, ohne
Arbeitsprofile von Mitgliedern unbegrenzt aufzubewahren (DSG Art. 6 Abs. 4).

Personenbezug: ``actor_user_id`` ON DELETE SET NULL - beim Löschen eines Kontos bleibt nur «eine
gelöschte Person». Block/Traktandum ON DELETE SET NULL: der Eintrag bleibt als Protokollverlauf.

Revision ID: 0284_protocol_change_log
Revises: 0283_protocol_revision
Create Date: 2026-11-27
"""

from alembic import op

revision = "0284_protocol_change_log"
down_revision = "0283_protocol_revision"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

KINDS = (
    "text", "config", "attendance", "matrix_cells", "todos", "images", "agenda_items",
    "element_added", "element_renamed", "element_visibility", "element_order", "element_deleted",
    "block_added", "block_deleted", "element_updated", "protocol_updated", "status", "notes", "track_changes", "template_sync", "list_snapshot",
)


def upgrade() -> None:
    kinds = ", ".join(f"'{kind}'" for kind in KINDS)
    op.execute(
        f"""
        CREATE TABLE protocol_change_log (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            protocol_id bigint NOT NULL REFERENCES protocol(id) ON DELETE CASCADE,
            revision bigint NOT NULL,
            protocol_element_id bigint REFERENCES protocol_element(id) ON DELETE SET NULL,
            protocol_element_block_id bigint REFERENCES protocol_element_block(id) ON DELETE SET NULL,
            kind text NOT NULL,
            actor_user_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_protocol_change_log_kind CHECK (kind IN ({kinds}))
        )
        """  # sql-ok: feste Werteliste aus dem Code
    )
    op.execute("CREATE INDEX idx_protocol_change_log_protocol ON protocol_change_log (protocol_id, revision DESC)")
    op.execute(
        "CREATE INDEX idx_protocol_change_log_block ON protocol_change_log (protocol_element_block_id, created_at DESC)"
        " WHERE protocol_element_block_id IS NOT NULL"
    )
    op.execute("CREATE INDEX idx_protocol_change_log_element ON protocol_change_log (protocol_element_id) WHERE protocol_element_id IS NOT NULL")
    op.execute("CREATE INDEX idx_protocol_change_log_actor ON protocol_change_log (actor_user_id) WHERE actor_user_id IS NOT NULL")
    op.execute("CREATE INDEX idx_protocol_change_log_tenant_created ON protocol_change_log (tenant_id, created_at)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.protocol_change_log FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy-Ausdrücke
    op.execute("ALTER TABLE public.protocol_change_log ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS protocol_change_log")
