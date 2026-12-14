"""Protokoll-Volltextsuche und Lesewege der Assistenten-Werkzeuge (hocX 1.17, Paket W)

1. **Suchindex ``protocol_search_doc``** (Werkzeug ``protocol_search``): eine Zeile je
   exportsichtbarem Textbaustein eines Protokolls (Text, Aufzählung, statischer Text/Anzeige) mit
   Fundstelle (Protokoll, Traktandum, Block, Reihenfolge), Rohtext (``body``) und gefaltetem Suchtext
   (``haystack`` = ``hocx_search_fold`` aus 0204, Trigramm-Index). Leseregeln (Status, Lesekreis,
   Klassifizierung, Filter der Verbindung) stehen bewusst **nicht** im Index: die Suche verbindet
   jede Zeile mit dem Protokoll und wendet dieselbe Regel wie ``protocols_list`` an
   (``claude_access.sources.protocols._base``). Ein Stufen- oder Statuswechsel braucht darum keinen
   Neuaufbau.

   Gepflegt durch Statement-Trigger (Übergangstabellen) auf ``protocol_text``,
   ``protocol_element_block`` und ``protocol_element`` - also bei jedem Speichern im Editor, beim
   Abschliessen, Import und Vorlagen-Abgleich, nie auf einem Lese-Weg. ``hocx_protocol_search_refresh``
   baut die betroffenen Protokolle neu (schreibt nur geänderte Zeilen). Wie 0204 ``SECURITY DEFINER``
   mit festem ``search_path`` (auch andere Rollen schreiben Protokolle), ``EXECUTE`` nur für den
   Eigentümer. ``hocx_app`` darf den Index nur lesen (Schreiben nur über die Trigger).

   RLS: ``tenant_isolation`` (``tenant_id`` NOT NULL). ``hocx_connector`` (Connector-Prozess und
   Werkzeug-Phase des Assistenten, 1590) bekommt ``SELECT`` und eine RESTRICTIVE-Policy: nur Zeilen
   aus Protokollen bis «intern» (zweite Linie neben ``clearance``/``emit``; die Tabelle steht in keinem
   NOT-EXISTS-Filter, die Policy macht nur strenger).

2. **Anwesenheits-Zahlen** (Werkzeug ``attendance_stats``): ``hocx_connector`` liest von
   ``event_attendance`` nur die Spalten für Zahlen (Rückmeldung, festgestellte Anwesenheit; keine
   Namen, keine erfassenden Personen).
   RESTRICTIVE-Policy: nur Zeilen von Terminen bis «intern». ``event_attendance_reason``
   (Abmeldegründe) bleibt ohne Recht (Sicherheitsseite MT-D-ABSENCE-REASONS).

Revision ID: 1610_protocol_search_doc
Revises: 1605_assistant_cost_cap
Create Date: 2026-12-14
"""

from alembic import op

revision = "1610_protocol_search_doc"
down_revision = "1605_assistant_cost_cap"
branch_labels = None
depends_on = None

CONNECTOR = "hocx_connector"
SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
# Stufe «intern» (permissions/catalog.json, classification.channels.connector/assistant)
INTERNAL = 1
DOC_POLICY = "protocol_search_doc_connector_level"
ATTENDANCE_POLICY = "event_attendance_connector_level"
# Bausteine mit Fliesstext (element-types/registry.json); alle übrigen tragen keine eigenen Texte
# oder sind für Claude ausgeschlossen (Bussen, Finanzen, Diagramme, Personenlisten)
TEXT_CODES = "('text', 'bullet_list', 'static_text', 'display')"
BACKFILL_BATCH = 500
# documents/providers/protocol.py SESSION_NOTES_SECTION
SESSION_NOTES = "sitzungsnotizen"
# Spalten von event_attendance, die die Zahlen brauchen (keine Namen, keine erfassenden Personen)
ATTENDANCE_COLUMNS = "id, tenant_id, event_id, expected, rsvp, status, no_longer_invited"

FUNCTIONS_SQL = f"""
CREATE FUNCTION public.hocx_protocol_search_refresh(p_protocol_ids bigint[]) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $$
    BEGIN
        IF p_protocol_ids IS NULL OR cardinality(p_protocol_ids) = 0 THEN
            RETURN;
        END IF;
        WITH src AS (
            SELECT p.tenant_id, p.id AS protocol_id, e.id AS protocol_element_id, b.id AS protocol_element_block_id,
                   e.sort_index AS element_sort, COALESCE(b.render_order, b.sort_index) AS block_sort,
                   COALESCE(NULLIF(e.element_title_snapshot, ''), e.section_name_snapshot) AS element_title,
                   NULLIF(COALESCE(b.block_title_snapshot, b.display_title_snapshot, b.title_snapshot), '') AS block_title,
                   body.value AS body,
                   public.hocx_search_fold(concat_ws(' ', e.element_title_snapshot, e.section_name_snapshot,
                                                     b.block_title_snapshot, b.display_title_snapshot, b.title_snapshot,
                                                     body.value)) AS haystack
            FROM public.protocol p
            JOIN public.protocol_element e ON e.protocol_id = p.id
            JOIN public.protocol_element_block b ON b.protocol_element_id = e.id
            JOIN public.element_type et ON et.id = b.element_type_id AND et.code IN {TEXT_CODES}
            CROSS JOIN LATERAL (
                SELECT CASE et.code
                    WHEN 'text' THEN (SELECT t.content FROM public.protocol_text t WHERE t.protocol_element_block_id = b.id)
                    WHEN 'bullet_list' THEN (
                        SELECT string_agg(item, E'\\n') FROM jsonb_array_elements_text(
                            CASE WHEN jsonb_typeof(b.configuration_snapshot_json -> 'bullet_items') = 'array'
                                 THEN b.configuration_snapshot_json -> 'bullet_items' ELSE '[]'::jsonb END) AS item)
                    ELSE b.description_snapshot
                END AS value
            ) body
            WHERE p.id = ANY (p_protocol_ids)
              AND e.is_visible_snapshot AND e.export_visible_snapshot
              AND b.export_visible_snapshot
              AND COALESCE(b.configuration_snapshot_json ->> 'manually_hidden', 'false') <> 'true'
              AND btrim(COALESCE(body.value, '')) <> ''
              -- Wie der Renderer (element_blocks): der Abschnitt «Sitzungsnotizen» erscheint nie
              AND lower(btrim(regexp_replace(COALESCE(e.section_name_snapshot, ''), '\\s*\\(.*\\)$', ''))) <> '{SESSION_NOTES}'
              AND lower(btrim(regexp_replace(COALESCE(e.element_title_snapshot, ''), '\\s*\\(.*\\)$', ''))) <> '{SESSION_NOTES}'
        ), removed AS (
            DELETE FROM public.protocol_search_doc d
            WHERE d.protocol_id = ANY (p_protocol_ids)
              AND NOT EXISTS (SELECT 1 FROM src WHERE src.protocol_element_block_id = d.protocol_element_block_id)
        )
        INSERT INTO public.protocol_search_doc AS d (tenant_id, protocol_id, protocol_element_id, protocol_element_block_id,
                                                     element_sort, block_sort, element_title, block_title, body, haystack)
        SELECT tenant_id, protocol_id, protocol_element_id, protocol_element_block_id, element_sort, block_sort,
               element_title, block_title, body, haystack
        FROM src
        ON CONFLICT (protocol_element_block_id) DO UPDATE SET
            protocol_element_id = EXCLUDED.protocol_element_id, element_sort = EXCLUDED.element_sort,
            block_sort = EXCLUDED.block_sort, element_title = EXCLUDED.element_title, block_title = EXCLUDED.block_title,
            body = EXCLUDED.body, haystack = EXCLUDED.haystack, updated_at = now()
        WHERE (d.protocol_element_id, d.element_sort, d.block_sort, d.element_title, d.block_title, d.body)
              IS DISTINCT FROM (EXCLUDED.protocol_element_id, EXCLUDED.element_sort, EXCLUDED.block_sort,
                                EXCLUDED.element_title, EXCLUDED.block_title, EXCLUDED.body);
    END;
    $$;
"""  # sql-ok: nur feste Bezeichner und Konstanten aus diesem Modul

# Betroffene Protokolle je Quelltabelle (Übergangstabelle ``x``)
_PROTOCOLS_OF = {
    "protocol_text": "SELECT e.protocol_id FROM {t} x JOIN protocol_element_block b ON b.id = x.protocol_element_block_id "
                     "JOIN protocol_element e ON e.id = b.protocol_element_id",
    "protocol_element_block": "SELECT e.protocol_id FROM {t} x JOIN protocol_element e ON e.id = x.protocol_element_id",
    "protocol_element": "SELECT x.protocol_id FROM {t} x",
}
_REFERENCING = {
    "INSERT": "REFERENCING NEW TABLE AS nt",
    "UPDATE": "REFERENCING NEW TABLE AS nt",
    "DELETE": "REFERENCING OLD TABLE AS ot",
}
_TRANSITION = {"INSERT": "nt", "UPDATE": "nt", "DELETE": "ot"}


def _function_name(table: str) -> str:
    return f"hocx_protocol_search_touch_{table}"


def _trigger_name(event: str) -> str:
    return f"trg_protocol_search_{event.lower()}"


def _trigger_function_sql(table: str) -> str:
    branches = "\n".join(
        f"""        {'IF' if index == 0 else 'ELSIF'} TG_OP = '{event}' THEN
            PERFORM public.hocx_protocol_search_refresh(ARRAY(SELECT DISTINCT y.id FROM ({_PROTOCOLS_OF[table].format(t=alias)}) AS y(id) WHERE y.id IS NOT NULL));"""
        for index, (event, alias) in enumerate(_TRANSITION.items())
    )
    return f"""
CREATE FUNCTION public.{_function_name(table)}() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $$
    BEGIN
{branches}
        END IF;
        RETURN NULL;
    END;
    $$;
"""  # sql-ok: nur feste Tabellennamen und SQL-Bausteine aus diesem Modul


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE protocol_search_doc (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            protocol_id bigint NOT NULL REFERENCES protocol(id) ON DELETE CASCADE,
            protocol_element_id bigint NOT NULL REFERENCES protocol_element(id) ON DELETE CASCADE,
            protocol_element_block_id bigint NOT NULL UNIQUE REFERENCES protocol_element_block(id) ON DELETE CASCADE,
            element_sort integer NOT NULL DEFAULT 0,
            block_sort integer NOT NULL DEFAULT 0,
            element_title text,
            block_title text,
            body text NOT NULL DEFAULT '',
            haystack text NOT NULL DEFAULT '',
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX idx_protocol_search_doc_tenant_protocol ON protocol_search_doc (tenant_id, protocol_id)")
    op.execute("CREATE INDEX idx_protocol_search_doc_protocol ON protocol_search_doc (protocol_id, element_sort, block_sort)")
    op.execute("CREATE INDEX idx_protocol_search_doc_haystack ON protocol_search_doc USING gin (haystack gin_trgm_ops)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.protocol_search_doc FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.protocol_search_doc ENABLE ROW LEVEL SECURITY")

    op.execute(FUNCTIONS_SQL)
    # SECURITY DEFINER umgeht RLS: niemand ausser dem Eigentümer ruft die Funktionen direkt auf
    op.execute("REVOKE ALL ON FUNCTION public.hocx_protocol_search_refresh(bigint[]) FROM PUBLIC")
    for table in _PROTOCOLS_OF:
        op.execute(_trigger_function_sql(table))
        op.execute(f"REVOKE ALL ON FUNCTION public.{_function_name(table)}() FROM PUBLIC")  # sql-ok: fester Funktionsname
        for event in _REFERENCING:
            op.execute(
                f"CREATE TRIGGER {_trigger_name(event)} AFTER {event} ON public.{table} "  # sql-ok: feste Bezeichner
                f"{_REFERENCING[event]} FOR EACH STATEMENT EXECUTE FUNCTION public.{_function_name(table)}()"
            )

    # Lesewege der Werkzeug-Rolle (Connector und Werkzeug-Phase des Assistenten), je mit Obergrenze «intern»
    op.execute(_if_role(CONNECTOR, f"GRANT SELECT ON TABLE public.protocol_search_doc TO {CONNECTOR}"))
    op.execute(_if_role(CONNECTOR, f"GRANT SELECT ({ATTENDANCE_COLUMNS}) ON TABLE public.event_attendance TO {CONNECTOR}"))
    # Nur die Trigger (DEFINER, Eigentümer) schreiben den Index; die App liest ihn nur
    op.execute(_if_role("hocx_app", "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE public.protocol_search_doc FROM hocx_app"))
    op.execute(_if_role("hocx_app", "GRANT SELECT ON TABLE public.protocol_search_doc TO hocx_app"))
    op.execute(_if_role(
        CONNECTOR,
        f"CREATE POLICY {DOC_POLICY} ON public.protocol_search_doc AS RESTRICTIVE FOR SELECT TO {CONNECTOR} "
        f"USING (EXISTS (SELECT 1 FROM public.protocol p WHERE p.id = protocol_search_doc.protocol_id "
        f"AND GREATEST(p.classification, p.classification_min) <= {INTERNAL}))",
    ))
    op.execute(_if_role(
        CONNECTOR,
        f"CREATE POLICY {ATTENDANCE_POLICY} ON public.event_attendance AS RESTRICTIVE FOR SELECT TO {CONNECTOR} "
        f"USING (EXISTS (SELECT 1 FROM public.event e WHERE e.id = event_attendance.event_id AND e.tenant_id = event_attendance.tenant_id "
        f"AND GREATEST(e.classification, e.classification_min) <= {INTERNAL}))",
    ))

    # Bestand indexieren, in Portionen
    bind = op.get_bind()
    last_id = 0
    while True:
        ids = [row[0] for row in bind.exec_driver_sql(
            "SELECT id FROM protocol WHERE id > %(last)s ORDER BY id LIMIT %(n)s", {"last": last_id, "n": BACKFILL_BATCH},
        ).all()]
        if not ids:
            break
        bind.exec_driver_sql("SELECT public.hocx_protocol_search_refresh(%(ids)s::bigint[])", {"ids": ids})
        last_id = ids[-1]


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {ATTENDANCE_POLICY} ON public.event_attendance")  # sql-ok: feste Bezeichner
    op.execute(_if_role(CONNECTOR, f"REVOKE SELECT ({ATTENDANCE_COLUMNS}) ON TABLE public.event_attendance FROM {CONNECTOR}"))
    for table in _PROTOCOLS_OF:
        for event in _REFERENCING:
            op.execute(f"DROP TRIGGER IF EXISTS {_trigger_name(event)} ON public.{table}")  # sql-ok: feste Bezeichner
        op.execute(f"DROP FUNCTION IF EXISTS public.{_function_name(table)}()")  # sql-ok: fester Funktionsname
    op.execute("DROP FUNCTION IF EXISTS public.hocx_protocol_search_refresh(bigint[])")
    op.execute("DROP TABLE IF EXISTS protocol_search_doc")
