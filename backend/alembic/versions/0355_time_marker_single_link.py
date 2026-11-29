"""Aktivitäten: ein Foto gehört genau einer Aktivität, der kleinsten passenden (hocX 1.8).

Wunsch des Users (2026-11-29): Fotos müssen nicht mehr bestätigt werden. Die Zuordnung zu
Aktivitäten (Zeitmarker, 0300) passiert immer automatisch und ergibt **genau eine** Aktivität je
Foto: unter allen Markern, die den wirksamen Aufnahmezeitpunkt enthalten (Regel aus 0300, Korrektur
vor EXIF, nie das Uploaddatum), die mit dem **kleinsten Zeitrahmen** (``ends_at - starts_at``).
Gleichstand: späterer Beginn, dann kleinere Marker-ID (nur für ein festes Ergebnis).

Wie bei Terminen (``gallery_image.event_id``/``event_auto_linked``) lässt sich die Zuordnung in der
Mehrfachauswahl fest setzen oder an die Regel zurückgeben; eine feste Zuordnung (``manual``)
übersteht jede Neuberechnung, bis sie zurückgegeben wird oder ihr Marker wegfällt.

Schema ``photo_time_marker_link``:

- Primärschlüssel ``(tenant_id, stored_file_id)`` statt ``(tenant_id, stored_file_id, marker_id)``:
  höchstens eine Zuordnung je Foto, von der Datenbank erzwungen.
- ``state`` nur noch ``auto`` oder ``manual`` (vorher ``auto``/``confirmed``/``rejected``).
  ``decided_by``/``decided_at`` bleiben für die feste Zuordnung (wer, wann).
- Index je Marker ohne Bedingung (der alte schloss ``rejected`` aus).
- Trigger ``trg_time_marker_link_refill``: fällt eine Zuordnung weg (Marker gelöscht, Verbindung mit
  Aktivitäten getrennt, feste Zuordnung zurückgegeben), bekommt das Foto sofort die nächstkleinere
  passende Aktivität (z. B. wieder das Lager).

Bestand (alles neu nach der Regel):

- ``rejected``: entfällt. Abgelehnt hiess «nicht diese von mehreren»; mit genau einer Zuordnung
  entscheidet die Regel (die abgelehnte kann wieder gewählt werden, wenn sie die kleinste ist).
- ``confirmed`` zu einer Aktivität, die die Aufnahmezeit ohnehin enthält: entfällt (die Regel
  bestimmt; eine Bestätigung des Lagers soll die kleinere Aktivität nicht verdrängen).
- ``confirmed`` **gegen** die Aufnahmezeit (Aktivität enthält sie nicht, z. B. falsche Kamerauhr):
  das war ein bewusster Entscheid, den die Regel nie trifft → wird zur festen Zuordnung
  (``manual``); bei mehreren die kleinste nach derselben Regel.
- Danach werden alle Fotos der Mandanten mit Aktivitäten neu berechnet.

Fotosuche und Fotozähler brauchen keine eigene Änderung: ``hocx_photo_search_refresh`` (0300) nimmt
alle nicht abgelehnten Zuordnungen, Zähler und Galerie-Filter zählen Zuordnungen je Marker - beides
ergibt jetzt «nur Fotos mit dieser Aktivität als Zuordnung».

Revision ID: 0355_time_marker_single_link
Revises: 0338_claude_access
Create Date: 2026-11-29
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "0355_time_marker_single_link"
down_revision = "0338_claude_access"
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
# Kleinster Zeitrahmen zuerst; Gleichstand: späterer Beginn, dann kleinere ID (fest, dokumentiert)
_ORDER = "(m.ends_at - m.starts_at) ASC, m.starts_at DESC, m.id ASC"
_MOMENT_ANY = "coalesce(sf.capture_corrected_at, sf.exif_taken_at)"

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
        -- Automatische Zuordnung ohne jeden passenden Marker mehr: weg (feste bleiben)
        DELETE FROM photo_time_marker_link l
         WHERE l.state = 'auto' AND l.stored_file_id = ANY(p_ids)
           AND NOT EXISTS (SELECT 1 FROM stored_file sf JOIN time_marker m ON m.tenant_id = sf.tenant_id
                            WHERE sf.id = l.stored_file_id AND sf.tenant_id = l.tenant_id AND {_ELIGIBLE} AND {_MATCH});
        GET DIAGNOSTICS removed = ROW_COUNT;
        -- Genau eine Aktivität je Foto: die kleinste passende. Eine feste Zuordnung bleibt.
        INSERT INTO photo_time_marker_link AS l (tenant_id, stored_file_id, marker_id, state)
        SELECT sf.tenant_id, sf.id, best.id, 'auto'
          FROM stored_file sf
          CROSS JOIN LATERAL (
              SELECT m.id FROM time_marker m WHERE {_MATCH} ORDER BY {_ORDER} LIMIT 1
          ) best
         WHERE sf.id = ANY(p_ids) AND {_ELIGIBLE}
           -- Löschen eines Vereins: die Kaskaden tenant → Link/Datei/Marker laufen in beliebiger
           -- Reihenfolge; für einen schon gelöschten Mandanten nichts neu anlegen (sonst FK-Fehler)
           AND EXISTS (SELECT 1 FROM tenant t WHERE t.id = sf.tenant_id)
        ON CONFLICT (tenant_id, stored_file_id) DO UPDATE
           SET marker_id = EXCLUDED.marker_id, created_at = now()
         WHERE l.state = 'auto' AND l.marker_id IS DISTINCT FROM EXCLUDED.marker_id;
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
    op.execute("ALTER TABLE photo_time_marker_link DROP CONSTRAINT photo_time_marker_link_pkey")
    op.execute("ALTER TABLE photo_time_marker_link ADD CONSTRAINT photo_time_marker_link_pkey PRIMARY KEY (tenant_id, stored_file_id)")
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
    op.execute("ALTER TABLE photo_time_marker_link DROP CONSTRAINT photo_time_marker_link_pkey")
    op.execute(
        "ALTER TABLE photo_time_marker_link ADD CONSTRAINT photo_time_marker_link_pkey PRIMARY KEY (tenant_id, stored_file_id, marker_id)"
    )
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
