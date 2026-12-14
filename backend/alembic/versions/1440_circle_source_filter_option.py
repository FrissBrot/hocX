"""Lesekreis-Filter über Auswahl-Option und Ja/Nein (1.17, Listen L3)

Ein Kreis aus einer Personenspalte (``circle_source.kind = 'list_column'``, 1160) filtert bisher nur
über den **Text** einer Textspalte (``filter_value``). Seit 1.17 (1400) gibt es Auswahl- und
Ja/Nein-Spalten:

- ``filter_option_id``: bindet den Filter an die **ID** einer Option der Auswahl-Spalte, nicht an
  ihren Text - sonst verlöre ein Kreis beim Umbenennen der Option still alle Mitglieder.
- ``filter_bool``: Filter auf eine Ja/Nein-Spalte (true = nur «Ja», false = nur «Nein»).
- ``ck_circle_source_filter`` neu: höchstens eine Filterart; ohne Filterspalte keine. Bestehende
  Text-Filter bleiben unverändert (keine Datenänderung beim Upgrade).

Fällt die gebundene Option weg (Spalten-Dialog, ``option_moves``), hängt der Dienst die Bindung
mit um (Ziel-Option) oder lässt sie stehen: der Kreis gilt dann als «Quelle fehlt» und behält
seine letzten Mitglieder (``circle_source_service.options_changed``) - nie stilles Leeren.

Keine neue Tabelle: die Spalten erben RLS und Grants von ``circle_source``.
Rückbau: Quellen mit Options- oder Ja/Nein-Filter werden zu «Quelle fehlt» (Liste und Spalten
leer, Kreise behalten ihre Mitglieder, nichts wird weiter), dann Spalten und CHECK zurück.

Revision ID: 1440_circle_source_filter_option
Revises: 1430_publication_context_guard
Create Date: 2026-12-14
"""

from alembic import op

revision = "1440_circle_source_filter_option"
down_revision = "1430_publication_context_guard"
branch_labels = None
depends_on = None

_OLD_FILTER_CHECK = (
    "(filter_column_id IS NULL AND filter_value IS NULL)"
    " OR (filter_column_id IS NOT NULL AND filter_value IS NOT NULL AND char_length(filter_value) BETWEEN 1 AND 200)"
)
_NEW_FILTER_CHECK = (
    "(filter_column_id IS NULL AND filter_value IS NULL AND filter_option_id IS NULL AND filter_bool IS NULL)"
    " OR (filter_column_id IS NOT NULL AND num_nonnulls(filter_value, filter_option_id, filter_bool) = 1"
    "  AND (filter_value IS NULL OR char_length(filter_value) BETWEEN 1 AND 200)"
    "  AND (filter_option_id IS NULL OR filter_option_id ~ '^[A-Za-z0-9_-]{4,32}$'))"
)


def upgrade() -> None:
    op.execute("ALTER TABLE circle_source ADD COLUMN filter_option_id text")
    op.execute("ALTER TABLE circle_source ADD COLUMN filter_bool boolean")
    op.execute("ALTER TABLE circle_source DROP CONSTRAINT ck_circle_source_filter")
    op.execute(f"ALTER TABLE circle_source ADD CONSTRAINT ck_circle_source_filter CHECK ({_NEW_FILTER_CHECK})")  # sql-ok: feste Bedingung


def downgrade() -> None:
    op.execute("ALTER TABLE circle_source DROP CONSTRAINT IF EXISTS ck_circle_source_filter")
    # Ohne die neuen Spalten wäre der Filter weg und der Kreis würde weiter: «Quelle fehlt» statt
    # dessen (Kreise behalten ihre letzten Mitglieder, der Abgleich lässt solche Quellen aus)
    op.execute(
        "UPDATE circle_source SET list_definition_id = NULL, person_column_id = NULL, label_column_id = NULL,"
        " filter_column_id = NULL, filter_value = NULL, filter_option_id = NULL, filter_bool = NULL"
        " WHERE filter_option_id IS NOT NULL OR filter_bool IS NOT NULL"
    )
    op.execute("ALTER TABLE circle_source DROP COLUMN IF EXISTS filter_bool")
    op.execute("ALTER TABLE circle_source DROP COLUMN IF EXISTS filter_option_id")
    op.execute(f"ALTER TABLE circle_source ADD CONSTRAINT ck_circle_source_filter CHECK ({_OLD_FILTER_CHECK})")  # sql-ok: feste Bedingung
