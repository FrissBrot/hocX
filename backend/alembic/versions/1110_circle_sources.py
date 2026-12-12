"""Kreise aus Listen (1.16, Paket L1 «Kreis-Quelle»).

Ein Kreis kann neben Rollen und direkt gesetzten Personen höchstens **eine Quelle** haben: eine
Personenspalte einer Liste (optional gefiltert, «ein Kreis ← Personenspalte») oder eine Gruppenliste
(«je Eintrag ein Kreis», Name aus einer Bezeichnungsspalte). Die Mitglieder aus der Quelle werden
**materialisiert**: abgeleitete Zeilen in ``circle_member`` (``source_id`` gesetzt). Leseregel
(``protocol_read_scope.py``, ``circle_ids_for_user``), Connector, Gruppenwahl der Pendenzen und
Anwesenheit lesen weiter nur ``circle_member`` und bleiben unverändert. Abgleich und Regeln:
``services/circle_source_service.py``.

Schema:

- ``circle_source`` (``tenant_id`` NOT NULL, RLS ``tenant_isolation``): ``kind``
  (``list_column`` | ``list_entries``; ``matrix`` folgt in 1.17), Liste, Personenspalte, für
  ``list_entries`` die Bezeichnungsspalte, optional Filter (Spalte + Wert). Liste über den
  zusammengesetzten Fremdschlüssel ``(tenant_id, list_definition_id)`` (dafür
  ``uq_list_definition_tenant_id``); ohne ON DELETE-Aktion: eine gebundene Liste oder Spalte lässt
  sich nicht löschen (der Dienst antwortet vorher mit 409), nie stilles «kein Kreis».
  ``list_definition_id`` NULL = «Quelle fehlt» (nur nach einem Import ohne die Liste): der Kreis
  behält die letzten Mitglieder, es wird nichts mehr nachgeführt. Spalten haben keine eigene
  ``tenant_id``; der Dienst prüft sie gegen die Liste.
- ``circle``: ``source_id`` (NULL = von Hand), ``source_entry_id`` (Gruppenliste: der Eintrag;
  ein gelöschter Eintrag setzt NULL, der Dienst archiviert den Kreis vorher), für Paket L2
  ``frozen_from_id``, ``frozen_at``, ``member_hash``.
- ``circle_member.source_id``: abgeleitete Zeile (nur Personen); fällt mit der Quelle weg. Der
  eindeutige Index ``(circle_id, user_id)`` bleibt: ein von Hand gesetzter Eintrag hat Vorrang.
- Kein neues Recht (Binden: ``reading_circles.manage``), kein neues GRANT für den Connector (er
  liest weiter nur ``circle``/``circle_member``).

Bestand: keine Datenänderung - kein Kreis bekommt eine Quelle, kein Protokoll wird eingefroren.
Rückbau: abgeleitete Zeilen löschen, eingefrorene Kreise (L2) - Protokolle zurück auf den
Ursprungskreis - entfernen, Spalten und Tabelle entfernen.

Revision ID: 1110_circle_sources
Revises: 1100_protocol_classification
Create Date: 2026-12-12
"""

from __future__ import annotations

from alembic import op

revision = "1110_circle_sources"
down_revision = "1100_protocol_classification"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    # Ziel des mandantengleichen Fremdschlüssels (wie uq_app_user_tenant_id in 0156)
    op.execute("ALTER TABLE list_definition ADD CONSTRAINT uq_list_definition_tenant_id UNIQUE (tenant_id, id)")
    op.execute(
        """
        CREATE TABLE circle_source (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            kind text NOT NULL,
            list_definition_id bigint,
            person_column_id bigint REFERENCES list_column(id),
            label_column_id bigint REFERENCES list_column(id),
            filter_column_id bigint REFERENCES list_column(id),
            filter_value text,
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            last_synced_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_circle_source_public_id UNIQUE (public_id),
            CONSTRAINT uq_circle_source_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT fk_circle_source_list FOREIGN KEY (tenant_id, list_definition_id)
                REFERENCES list_definition (tenant_id, id),
            CONSTRAINT ck_circle_source_kind CHECK (kind IN ('list_column', 'list_entries')),
            CONSTRAINT ck_circle_source_columns CHECK (
                (list_definition_id IS NOT NULL AND person_column_id IS NOT NULL
                    AND (kind <> 'list_entries' OR label_column_id IS NOT NULL))
                OR (list_definition_id IS NULL AND person_column_id IS NULL AND label_column_id IS NULL AND filter_column_id IS NULL)
            ),
            CONSTRAINT ck_circle_source_filter CHECK (
                (filter_column_id IS NULL AND filter_value IS NULL)
                OR (filter_column_id IS NOT NULL AND filter_value IS NOT NULL AND char_length(filter_value) BETWEEN 1 AND 200)
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_circle_source_tenant ON circle_source (tenant_id)")
    op.execute("CREATE INDEX idx_circle_source_list ON circle_source (list_definition_id) WHERE list_definition_id IS NOT NULL")
    for column in ("person_column_id", "label_column_id", "filter_column_id"):
        op.execute(f"CREATE INDEX idx_circle_source_{column} ON circle_source ({column}) WHERE {column} IS NOT NULL")  # sql-ok: feste Spaltennamen
    op.execute(f"CREATE POLICY tenant_isolation ON public.circle_source FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.circle_source ENABLE ROW LEVEL SECURITY")

    op.execute("ALTER TABLE circle ADD COLUMN source_id bigint")
    op.execute("ALTER TABLE circle ADD COLUMN source_entry_id bigint REFERENCES list_entry(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE circle ADD COLUMN frozen_from_id bigint")
    op.execute("ALTER TABLE circle ADD COLUMN frozen_at timestamptz")
    op.execute("ALTER TABLE circle ADD COLUMN member_hash text")
    # Lösen der Quelle: nur source_id leeren (tenant_id bleibt, PostgreSQL 15+)
    op.execute(
        "ALTER TABLE circle ADD CONSTRAINT fk_circle_source FOREIGN KEY (tenant_id, source_id) "
        "REFERENCES circle_source (tenant_id, id) ON DELETE SET NULL (source_id)"
    )
    op.execute(
        "ALTER TABLE circle ADD CONSTRAINT fk_circle_frozen_from FOREIGN KEY (tenant_id, frozen_from_id) "
        "REFERENCES circle (tenant_id, id)"
    )
    op.execute("ALTER TABLE circle ADD CONSTRAINT ck_circle_source_entry CHECK (source_entry_id IS NULL OR source_id IS NOT NULL)")
    op.execute("ALTER TABLE circle ADD CONSTRAINT ck_circle_frozen CHECK ((frozen_from_id IS NULL) = (frozen_at IS NULL))")
    op.execute("CREATE INDEX idx_circle_source ON circle (source_id) WHERE source_id IS NOT NULL")
    op.execute("CREATE UNIQUE INDEX uq_circle_source_entry ON circle (source_id, source_entry_id) WHERE source_entry_id IS NOT NULL")
    op.execute("CREATE INDEX idx_circle_source_entry ON circle (source_entry_id) WHERE source_entry_id IS NOT NULL")
    op.execute("CREATE INDEX idx_circle_frozen_from ON circle (frozen_from_id) WHERE frozen_from_id IS NOT NULL")

    op.execute("ALTER TABLE circle_member ADD COLUMN source_id bigint")
    op.execute(
        "ALTER TABLE circle_member ADD CONSTRAINT fk_circle_member_source FOREIGN KEY (tenant_id, source_id) "
        "REFERENCES circle_source (tenant_id, id) ON DELETE CASCADE"
    )
    op.execute("ALTER TABLE circle_member ADD CONSTRAINT ck_circle_member_source CHECK (source_id IS NULL OR kind = 'user')")
    op.execute("CREATE INDEX idx_circle_member_source ON circle_member (source_id) WHERE source_id IS NOT NULL")


def downgrade() -> None:
    # Abgeleitete Mitglieder weg; eingefrorene Kreise (L2): Protokolle zurück auf den Ursprungskreis
    op.execute("DELETE FROM circle_member WHERE source_id IS NOT NULL")
    op.execute(
        "UPDATE protocol p SET reading_circle_id = c.frozen_from_id FROM circle c "
        "WHERE p.reading_circle_id = c.id AND p.tenant_id = c.tenant_id AND c.frozen_from_id IS NOT NULL"
    )
    op.execute(
        "UPDATE template t SET default_reading_circle_id = c.frozen_from_id FROM circle c "
        "WHERE t.default_reading_circle_id = c.id AND t.tenant_id = c.tenant_id AND c.frozen_from_id IS NOT NULL"
    )
    op.execute("DELETE FROM circle WHERE frozen_from_id IS NOT NULL")
    op.execute("DROP INDEX IF EXISTS idx_circle_member_source")
    op.execute("ALTER TABLE circle_member DROP CONSTRAINT IF EXISTS ck_circle_member_source")
    op.execute("ALTER TABLE circle_member DROP CONSTRAINT IF EXISTS fk_circle_member_source")
    op.execute("ALTER TABLE circle_member DROP COLUMN IF EXISTS source_id")
    for index in ("idx_circle_frozen_from", "idx_circle_source_entry", "uq_circle_source_entry", "idx_circle_source"):
        op.execute(f"DROP INDEX IF EXISTS {index}")  # sql-ok: feste Indexnamen
    for constraint in ("ck_circle_frozen", "ck_circle_source_entry", "fk_circle_frozen_from", "fk_circle_source"):
        op.execute(f"ALTER TABLE circle DROP CONSTRAINT IF EXISTS {constraint}")  # sql-ok: feste Namen
    for column in ("member_hash", "frozen_at", "frozen_from_id", "source_entry_id", "source_id"):
        op.execute(f"ALTER TABLE circle DROP COLUMN IF EXISTS {column}")  # sql-ok: feste Spaltennamen
    op.execute("DROP TABLE IF EXISTS circle_source")
    op.execute("ALTER TABLE list_definition DROP CONSTRAINT IF EXISTS uq_list_definition_tenant_id")
