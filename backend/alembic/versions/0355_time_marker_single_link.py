"""Aktivitäten: ein Foto gehört zu den kürzesten passenden Aktivitäten (hocX 1.8).

Wunsch des Users (2026-11-29): Fotos müssen nicht mehr bestätigt werden. Die Zuordnung zu
Aktivitäten (Zeitmarker, 0300) passiert immer automatisch: unter allen Markern, die den wirksamen
Aufnahmezeitpunkt enthalten (Regel aus 0300, Korrektur vor EXIF, nie das Uploaddatum), gelten nur
die mit dem **kleinsten Zeitrahmen** (``ends_at - starts_at``). Übergeordnete Aktivitäten («Hauptlager»)
zählen nicht, solange eine kürzere passt. **Parallele Programme** (gleich kurze Aktivitäten, z. B.
vier Gruppen 09:00-11:00) ergeben eine Zuordnung zu **allen** gleich kurzen; die Oberfläche zeigt sie
als eine Zeile (gemeinsamer Teil der Titel, ``frontend/lib/photos/time-markers.ts``).

Wie bei Terminen (``gallery_image.event_id``/``event_auto_linked``) lässt sich die Zuordnung in der
Mehrfachauswahl fest auf **eine** Aktivität setzen (``manual``): sie ersetzt alle automatischen
Zuordnungen des Fotos und übersteht jede Neuberechnung, bis sie zurückgegeben wird oder ihr Marker
wegfällt.

Schema ``photo_time_marker_link``:

- Primärschlüssel bleibt ``(tenant_id, stored_file_id, marker_id)`` (mehrere Zeilen je Foto nur bei
  Gleichstand der Dauer, das stellen die Relink-Funktionen sicher).
- ``state`` nur noch ``auto`` oder ``manual`` (vorher ``auto``/``confirmed``/``rejected``).
  ``decided_by``/``decided_at`` bleiben für die feste Zuordnung (wer, wann).
- ``uq_photo_time_marker_link_manual``: höchstens eine feste Zuordnung je Foto; neben einer festen
  löschen die Funktionen jede automatische (``manual`` exklusiv).
- Index je Marker ohne Bedingung (der alte schloss ``rejected`` aus).
- Trigger ``trg_time_marker_link_refill``: fällt eine Zuordnung weg (Marker gelöscht, Verbindung mit
  Aktivitäten getrennt, feste Zuordnung zurückgegeben), bekommt das Foto sofort die nächstkürzeren
  passenden Aktivitäten (z. B. wieder das Lager).

Bestand (alles neu nach der Regel):

- ``rejected``: entfällt. Die Regel entscheidet neu (eine früher abgelehnte kann wieder gelten, wenn
  sie die kürzeste ist; Entscheid des Users).
- ``confirmed`` zu einer Aktivität, die die Aufnahmezeit ohnehin enthält: entfällt (die Regel
  bestimmt; eine Bestätigung des Lagers soll die kleinere Aktivität nicht verdrängen).
- ``confirmed`` **gegen** die Aufnahmezeit (Aktivität enthält sie nicht, z. B. falsche Kamerauhr):
  das war ein bewusster Entscheid, den die Regel nie trifft → feste Zuordnung (``manual``); bei
  mehreren die kürzeste (Gleichstand: späterer Beginn, dann kleinere ID).
- Danach werden alle Fotos der Mandanten mit Aktivitäten neu berechnet.

Fotosuche und Fotozähler brauchen keine eigene Änderung: ``hocx_photo_search_refresh`` (0300) nimmt
alle nicht abgelehnten Zuordnungen, Zähler und Galerie-Filter zählen Zuordnungen je Marker - ein
parallel zugeordnetes Foto zählt bei jeder der parallelen Aktivitäten.

Revision ID: 0355_time_marker_single_link
Revises: 0350_calendar_tags_caldav
Create Date: 2026-11-29
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "0355_time_marker_single_link"
down_revision = "0350_calendar_tags_caldav"
branch_labels = None
depends_on = None


def _load_migration(filename: str):
    """Frühere Migration als Modul laden (lief produktiv, ändert sich nicht mehr, SECURITY-RULES 2.5)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M0300 = _load_migration("0300_connections_time_markers.py")
# Die Regel «Marker enthält den Aufnahmezeitpunkt» bleibt genau die aus 0300 (eine Quelle).
_MATCH = _M0300._MATCH
_ELIGIBLE = _M0300._ELIGIBLE
# Nur für die Wahl einer einzigen festen Zuordnung aus mehreren Bestätigungen (Bestand):
# kürzeste zuerst, dann späterer Beginn, dann kleinere ID
_ORDER = "(m.ends_at - m.starts_at) ASC, m.starts_at DESC, m.id ASC"
_MOMENT_ANY = "coalesce(sf.capture_corrected_at, sf.exif_taken_at)"

# Ziel je Foto ohne feste Zuordnung: alle passenden Marker mit der kleinsten Dauer (parallele
# Programme gleich lang → alle). Fotos eines schon gelöschten Mandanten (Kaskaden beim Löschen eines
# Vereins in beliebiger Reihenfolge) bekommen nichts (Security-Review 0355).
_BEST = f"""        WITH best AS (
            SELECT c.tenant_id, c.file_id, c.marker_id FROM (
                SELECT sf.tenant_id, sf.id AS file_id, m.id AS marker_id,
                       rank() OVER (PARTITION BY sf.id ORDER BY (m.ends_at - m.starts_at)) AS r
                  FROM stored_file sf JOIN time_marker m ON {_MATCH}
                 WHERE sf.id = ANY(p_ids) AND {_ELIGIBLE}
                   AND EXISTS (SELECT 1 FROM tenant t WHERE t.id = sf.tenant_id)
                   AND NOT EXISTS (SELECT 1 FROM photo_time_marker_link x
                                    WHERE x.tenant_id = sf.tenant_id AND x.stored_file_id = sf.id AND x.state = 'manual')
            ) c WHERE c.r = 1
        )
"""  # sql-ok: feste Bausteine aus 0300

MATCH_FUNCTIONS_SQL = f"""
CREATE OR REPLACE FUNCTION public.hocx_time_marker_relink_files(p_ids bigint[]) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        removed integer;
        changed integer;
    BEGIN
        IF p_ids IS NULL OR cardinality(p_ids) = 0 THEN
            RETURN 0;
        END IF;
        -- Schnellweg: Mandanten ohne Zeitmarker (die meisten Uploads)
        IF NOT EXISTS (SELECT 1 FROM stored_file sf JOIN time_marker m ON m.tenant_id = sf.tenant_id WHERE sf.id = ANY(p_ids))
           AND NOT EXISTS (SELECT 1 FROM photo_time_marker_link l WHERE l.stored_file_id = ANY(p_ids)) THEN
            RETURN 0;
        END IF;
        -- Fotos sperren (feste Reihenfolge): gleichzeitige Neuberechnung und «Fest zuordnen» desselben
        -- Fotos laufen nacheinander, sonst bliebe eine automatische Zeile neben einer festen
        -- (Security-Review 0355). NO KEY UPDATE blockiert keine Fremdschlüssel-Prüfungen.
        PERFORM 1 FROM stored_file WHERE id = ANY(p_ids) ORDER BY id FOR NO KEY UPDATE;
        -- Automatische Zuordnungen, die nicht (mehr) zu den kürzesten passenden gehören, oder
        -- neben einer festen Zuordnung stehen: weg
{_BEST}        DELETE FROM photo_time_marker_link l
         WHERE l.state = 'auto' AND l.stored_file_id = ANY(p_ids)
           AND NOT EXISTS (SELECT 1 FROM best b
                            WHERE b.tenant_id = l.tenant_id AND b.file_id = l.stored_file_id AND b.marker_id = l.marker_id);
        GET DIAGNOSTICS removed = ROW_COUNT;
        -- Die kürzesten passenden ergänzen (eine feste Zuordnung bleibt allein)
{_BEST}        INSERT INTO photo_time_marker_link (tenant_id, stored_file_id, marker_id, state)
        SELECT b.tenant_id, b.file_id, b.marker_id, 'auto' FROM best b
        ON CONFLICT (tenant_id, stored_file_id, marker_id) DO NOTHING;
        GET DIAGNOSTICS changed = ROW_COUNT;
        RETURN removed + changed;
    END;
    $$;

CREATE OR REPLACE FUNCTION public.hocx_time_marker_relink_markers(p_ids uuid[]) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        released integer;
    BEGIN
        IF p_ids IS NULL OR cardinality(p_ids) = 0 THEN
            RETURN 0;
        END IF;
        -- Gelöschte Marker (Tombstone aus dem Abgleich): auch feste Zuordnungen lösen; der
        -- Lösch-Trigger ordnet diese Fotos sofort neu zu
        DELETE FROM photo_time_marker_link l
         USING time_marker m
         WHERE m.id = l.marker_id AND m.tenant_id = l.tenant_id AND m.id = ANY(p_ids) AND m.deleted_at IS NOT NULL;
        GET DIAGNOSTICS released = ROW_COUNT;
        -- Betroffen sind die Fotos des alten Zeitraums (heute diesem Marker zugeordnet) und die des
        -- neuen (ein kleinerer Marker kann einen grösseren verdrängen). Vorfilter mit einem Tag Rand
        -- für ganztägige Marker, keine Vollneuberechnung.
        RETURN released + public.hocx_time_marker_relink_files(ARRAY(
            SELECT l.stored_file_id FROM photo_time_marker_link l WHERE l.marker_id = ANY(p_ids)
            UNION
            SELECT sf.id
              FROM time_marker m
              JOIN stored_file sf ON sf.tenant_id = m.tenant_id
               AND {_MOMENT_ANY} >= m.starts_at - interval '1 day'
               AND {_MOMENT_ANY} < m.ends_at + interval '1 day'
             WHERE m.id = ANY(p_ids) AND m.deleted_at IS NULL
        ));
    END;
    $$;

CREATE OR REPLACE FUNCTION public.hocx_time_marker_link_refill() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $$
    BEGIN
        PERFORM public.hocx_time_marker_relink_files(ARRAY(SELECT DISTINCT o.stored_file_id FROM ot o));
        RETURN NULL;
    END;
    $$;
"""  # sql-ok: nur feste SQL-Bausteine dieses Moduls und aus 0300

_REFILL_TRIGGER = (
    "CREATE TRIGGER trg_time_marker_link_refill AFTER DELETE ON public.photo_time_marker_link "
    "REFERENCING OLD TABLE AS ot FOR EACH STATEMENT EXECUTE FUNCTION public.hocx_time_marker_link_refill()"
)

# Bestätigungen gegen die Aufnahmezeit werden feste Zuordnungen (eine je Foto, kleinste zuerst)
_KEEP_CONFIRMED_SQL = f"""
CREATE TEMP TABLE hocx_0355_keep ON COMMIT DROP AS
SELECT DISTINCT ON (l.tenant_id, l.stored_file_id) l.tenant_id, l.stored_file_id, l.marker_id
  FROM photo_time_marker_link l
  JOIN time_marker m ON m.id = l.marker_id AND m.tenant_id = l.tenant_id
  JOIN stored_file sf ON sf.id = l.stored_file_id AND sf.tenant_id = l.tenant_id
 WHERE l.state = 'confirmed' AND m.deleted_at IS NULL
   AND NOT coalesce(({_ELIGIBLE} AND {_MATCH}), false)
 ORDER BY l.tenant_id, l.stored_file_id, {_ORDER}
"""  # sql-ok: feste Bausteine


def upgrade() -> None:
    # Bestand vorbereiten: nur Bestätigungen gegen die Aufnahmezeit bleiben (als feste Zuordnung)
    op.execute("DROP TABLE IF EXISTS hocx_0355_keep")
    op.execute(_KEEP_CONFIRMED_SQL)
    op.execute(
        "DELETE FROM photo_time_marker_link l WHERE NOT EXISTS (SELECT 1 FROM hocx_0355_keep k "
        "WHERE k.tenant_id = l.tenant_id AND k.stored_file_id = l.stored_file_id AND k.marker_id = l.marker_id)"
    )
    op.execute("ALTER TABLE photo_time_marker_link DROP CONSTRAINT ck_photo_time_marker_link_state")
    op.execute("UPDATE photo_time_marker_link SET state = 'manual'")
    op.execute(
        "ALTER TABLE photo_time_marker_link ADD CONSTRAINT ck_photo_time_marker_link_state CHECK (state IN ('auto', 'manual'))"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_photo_time_marker_link_manual ON photo_time_marker_link (tenant_id, stored_file_id) "
        "WHERE state = 'manual'"
    )
    op.execute("DROP INDEX IF EXISTS idx_photo_time_marker_link_marker")
    op.execute("CREATE INDEX idx_photo_time_marker_link_marker ON photo_time_marker_link (tenant_id, marker_id)")
    op.execute("DROP TABLE IF EXISTS hocx_0355_keep")

    op.execute(MATCH_FUNCTIONS_SQL)
    op.execute(_REFILL_TRIGGER)
    op.execute("REVOKE ALL ON FUNCTION public.hocx_time_marker_link_refill() FROM PUBLIC")
    for function in ("hocx_time_marker_relink_files(bigint[])", "hocx_time_marker_relink_markers(uuid[])"):
        op.execute(f"REVOKE ALL ON FUNCTION public.{function} FROM PUBLIC")  # sql-ok: feste Signaturen

    # Alle Fotos der Mandanten mit Aktivitäten neu nach der Regel (Foto-Zuordnung wie 0300 nur mit
    # bekannter Aufnahmezeit; ohne Zeitpunkt kann keine Aktivität passen)
    op.execute(
        f"""
        SELECT public.hocx_time_marker_relink_files(ARRAY(
            SELECT sf.id FROM stored_file sf
             WHERE {_MOMENT_ANY} IS NOT NULL
               AND EXISTS (SELECT 1 FROM time_marker m WHERE m.tenant_id = sf.tenant_id AND m.deleted_at IS NULL)
        ))
        """  # sql-ok: feste Bausteine
    )


def downgrade() -> None:
    """Zurück auf n:m (0300). Feste Zuordnungen werden «bestätigt», danach rechnet die alte Regel
    alle Treffer wieder hinzu."""
    op.execute("DROP TRIGGER IF EXISTS trg_time_marker_link_refill ON public.photo_time_marker_link")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_time_marker_link_refill()")
    op.execute("ALTER TABLE photo_time_marker_link DROP CONSTRAINT ck_photo_time_marker_link_state")
    op.execute("UPDATE photo_time_marker_link SET state = 'confirmed' WHERE state = 'manual'")
    op.execute(
        "ALTER TABLE photo_time_marker_link ADD CONSTRAINT ck_photo_time_marker_link_state "
        "CHECK (state IN ('auto', 'confirmed', 'rejected'))"
    )
    op.execute("DROP INDEX IF EXISTS uq_photo_time_marker_link_manual")
    op.execute("DROP INDEX IF EXISTS idx_photo_time_marker_link_marker")
    op.execute("CREATE INDEX idx_photo_time_marker_link_marker ON photo_time_marker_link (tenant_id, marker_id) WHERE state <> 'rejected'")
    op.execute(_M0300.MATCH_FUNCTIONS_SQL)
    for function in ("hocx_time_marker_relink_files(bigint[])", "hocx_time_marker_relink_markers(uuid[])"):
        op.execute(f"REVOKE ALL ON FUNCTION public.{function} FROM PUBLIC")  # sql-ok: feste Signaturen
    op.execute(
        f"""
        SELECT public.hocx_time_marker_relink_files(ARRAY(
            SELECT sf.id FROM stored_file sf
             WHERE {_MOMENT_ANY} IS NOT NULL
               AND EXISTS (SELECT 1 FROM time_marker m WHERE m.tenant_id = sf.tenant_id AND m.deleted_at IS NULL)
        ))
        """  # sql-ok: feste Bausteine
    )
