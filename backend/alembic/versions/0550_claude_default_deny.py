"""Claude-Zugriff 1.11: Standard «nichts» statt «alles» - bestehende Verbindungen ausdrücklich machen.

Bis 1.10 hiess in einer Verbindung «keine Auswahl» «alles» (keine Vorlage = alle Protokolle, kein
Album = alle Fotos, keine Tags = alle Termine usw.). Ab 1.11 gibt ein gewählter Bereich ohne Auswahl
nichts frei; «alle …» ist eine ausdrückliche Wahl (``all_templates``, ``all_photos``, ``all_todos``,
``all_events``, ``all_files`` in ``claude_connection.config``).

Damit bestehende Verbindungen nicht still eingeschränkt werden (Claude würde plötzlich nichts mehr
sehen), übersetzt diese Migration ihre Filter in die ausdrückliche Form, ohne die Wirkung zu ändern:
ein Bereich ohne Auswahl bekommt ``all_…: true``. Die Oberfläche zeigt solche Verbindungen danach als
«weit offen – jetzt eingrenzen». Dieselbe Regel in Python: ``config_schema.explicit_legacy``.

Downgrade entfernt die Schlüssel wieder (der alte Code kennt sie nicht, ``extra=forbid``); leer heisst
dort wieder «alles», die Wirkung bleibt gleich.

Revision ID: 0550_claude_default_deny
Revises: 0493_finance_tx_protocol_fk
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op

revision = "0550_claude_default_deny"
down_revision = "0493_finance_tx_protocol_fk"
branch_labels = None
depends_on = None

# Bereich, Schlüssel «alle», Bedingung «keine Auswahl» (bis 1.10 = alles)
_EMPTY = "COALESCE(jsonb_array_length(config -> '{area}' -> '{key}'), 0) = 0"
RULES = (
    ("protocols", "all_templates", (_EMPTY.format(area="protocols", key="template_ids"),)),
    ("photos", "all_photos", (_EMPTY.format(area="photos", key="album_ids"), _EMPTY.format(area="photos", key="file_ids"))),
    ("todos", "all_todos", (_EMPTY.format(area="todos", key="tags_any"),
                            "COALESCE((config -> 'todos' ->> 'only_mine')::boolean, false) = false")),
    ("events", "all_events", (_EMPTY.format(area="events", key="tags_any"),)),
    ("files", "all_files", (_EMPTY.format(area="files", key="file_ids"),)),
)


def upgrade() -> None:
    for area, flag, empty in RULES:
        conditions = " AND ".join(empty)
        op.execute(  # sql-ok: feste Bezeichner aus RULES, keine Werte
            f"""
            UPDATE claude_connection
            SET config = jsonb_set(config, '{{{area},{flag}}}', 'true'::jsonb)
            WHERE jsonb_typeof(config -> '{area}') = 'object'
              AND NOT (config -> '{area}' ? '{flag}')
              AND {conditions}
            """
        )


def downgrade() -> None:
    for area, flag, _empty in RULES:
        op.execute(  # sql-ok: feste Bezeichner aus RULES, keine Werte
            f"""
            UPDATE claude_connection
            SET config = config #- '{{{area},{flag}}}'
            WHERE jsonb_typeof(config -> '{area}') = 'object' AND (config -> '{area}' ? '{flag}')
            """
        )
