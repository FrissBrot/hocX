"""Hash-Kette: Prüfung in Stapeln mit gemerktem Fortschritt (Querreview 1.14, Fund 3)

Bis hier prüfte ``hocx_log_verify(true)`` alle Siegel aller drei Protokolle in EINER Anweisung. Die
Laufzeitrolle ``hocx_app`` hat ``statement_timeout = 30s`` (0001); gemessen rund 0,1 ms je Zeile, ab
etwa 250 000 Zeilen brach die volle Prüfung also jedes Mal ab. ``full_verified_at`` blieb leer, jeder
Tick versuchte wieder die volle Prüfung - und die inkrementelle Prüfung und der tägliche Anker liefen
dahinter nie mehr.

Neu:
- ``hocx_log_verify(p_full, p_max_rows)``: mit ``p_max_rows`` prüft ein Aufruf höchstens so viele
  Zeilen (mindestens einen ganzen Abschnitt; ein Abschnitt hat höchstens 50 000 Zeilen, siehe
  ``hocx_log_seal``) - beim vollen Durchgang insgesamt, inkrementell je Tabelle. Ohne ``p_max_rows`` wie bisher alles in einem Aufruf (Eigentümerrolle, Tests).
- Inkrementell: Fortschritt wie bisher in ``verified_seq`` (rückt nur ohne Abweichung vor).
- Voll: ein Durchgang hat je Tabelle einen Zeiger ``full_next_seq`` (NULL = in diesem Durchgang
  fertig bzw. kein Durchgang), Beginn ``full_started_at`` und die im Durchgang gefundenen
  Abweichungen ``full_problems``. Ein neuer Durchgang beginnt nur, wenn keiner läuft. Erst wenn
  eine Tabelle bis zum Kopf ohne Abweichung geprüft ist, gilt sie als voll geprüft
  (``full_verified_at`` = Beginn des Durchgangs) und «ok» wird zurückgesetzt; die Prüfung auf
  verwaiste Zeilen/Grabsteine läuft am Ende des Durchgangs. Der Übergang zwischen zwei Stapeln ist
  lückenlos: der nächste Stapel vergleicht den ``prev_hash`` mit dem gespeicherten Siegel davor.
- Gefundene Abweichungen stehen sofort im Zustand (rot), nicht erst am Ende des Durchgangs.
- ``hocx_log_chain_acknowledge`` setzt auch einen laufenden Durchgang zurück;
  ``hocx_log_chain_status`` liefert ``full_next_seq``/``full_started_at``.

Die Prüffunktionen je Tabelle entstehen aus denen von 0950 (dort fest, ändert sich nicht mehr) mit
genau geprüften Textersetzungen: zusätzlicher Parameter ``p_max_rows``, Abbruch nach dem Budget,
Rückgabe ``rows``/``next_seq``/``done``. Keine Datenänderung ausser den neuen Spalten.

Revision ID: 1010_log_chain_verify_batches
Revises: 0980_submission_access_mode
Create Date: 2026-12-10
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "1010_log_chain_verify_batches"
down_revision = "0980_submission_access_mode"
branch_labels = None
depends_on = None

MAX_PROBLEMS = 50


def _migration(filename: str):
    """Frühere Migration als Modul laden (Dateiname beginnt mit einer Ziffer); sie ändert sich nicht mehr."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _replace_once(source: str, old: str, new: str) -> str:
    count = source.count(old)
    if count != 1:
        raise RuntimeError(f"1010: erwartete genau eine Stelle «{old[:60]}», gefunden {count}")
    return source.replace(old, new)


def _verify_table_sql_0950(m0950, table: str) -> list[str]:
    """CREATE FUNCTION und REVOKE der Prüffunktion je Tabelle aus 0950 (unverändert)."""
    statements = m0950._table_sql_filled(table, m0950.SPECS[table])
    marker = f"CREATE FUNCTION public.hocx_log_verify_{table}("
    index = next(i for i, statement in enumerate(statements) if marker in statement)
    revoke = statements[index + 1]
    assert f"hocx_log_verify_{table}(bigint, boolean)" in revoke
    return [statements[index], revoke]


def _verify_table_sql(m0950, table: str) -> list[str]:
    create, _ = _verify_table_sql_0950(m0950, table)
    create = _replace_once(
        create, "(p_from_seq bigint, p_full boolean) RETURNS jsonb",
        "(p_from_seq bigint, p_full boolean, p_max_rows integer) RETURNS jsonb",
    )
    create = _replace_once(
        create, "problems jsonb := '[]'::jsonb;",
        "problems jsonb := '[]'::jsonb;\n            v_rows bigint := 0;\n            v_done boolean;",
    )
    # Budget: nach jedem ganzen Abschnitt zählen (ein Abschnitt wird nie geteilt)
    create = _replace_once(
        create, "EXIT WHEN jsonb_array_length(problems) >= 50;",
        "EXIT WHEN jsonb_array_length(problems) >= 50;\n"
        "                v_rows := v_rows + greatest(coalesce(s.row_count, 0), 1);\n"
        "                EXIT WHEN p_max_rows IS NOT NULL AND v_rows >= p_max_rows;",
    )
    # Verwaiste Zeilen/Grabsteine erst am Ende eines vollen Durchgangs (ganze Tabelle)
    create = _replace_once(
        create, "IF p_full THEN",
        f"v_done := NOT EXISTS (SELECT 1 FROM public.log_seal WHERE table_name = '{table}' AND seq >= v_expect);\n"
        "            IF p_full AND v_done THEN",
    )
    create = _replace_once(
        create, "RETURN jsonb_build_object('last_seq', v_last, 'problems', problems);",
        "RETURN jsonb_build_object('last_seq', v_last, 'problems', problems, 'rows', v_rows, 'next_seq', v_expect, 'done', v_done);",
    )
    return [create, f"REVOKE ALL ON FUNCTION public.hocx_log_verify_{table}(bigint, boolean, integer) FROM PUBLIC"]


VERIFY = f"""
CREATE FUNCTION public.hocx_log_verify(p_full boolean DEFAULT false, p_max_rows integer DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    st record;
    v_full boolean := coalesce(p_full, false);
    v_budget bigint := CASE WHEN p_max_rows IS NULL THEN NULL ELSE greatest(p_max_rows, 1) END;
    v_running boolean;
    v_from bigint;
    v_res jsonb;
    v_results jsonb := '{{}}'::jsonb;
    v_problems jsonb;
    v_pass jsonb;
    v_done boolean;
    v_all jsonb := '[]'::jsonb;
    v_was_ok boolean := true;
    v_checked jsonb := '{{}}'::jsonb;
    v_complete boolean := true;
BEGIN
    -- Voller Durchgang in Stapeln: weiter, solange eine Tabelle noch einen Zeiger hat; sonst (oder
    -- ohne Budget) beginnt ein neuer Durchgang bei Siegel 1 für alle Tabellen.
    v_running := v_full AND v_budget IS NOT NULL
        AND EXISTS (SELECT 1 FROM public.log_chain_state WHERE full_next_seq IS NOT NULL);
    -- Erst prüfen (ohne Sperre), dann den Zustand in einem Zug schreiben (wie 0950)
    FOR st IN SELECT * FROM public.log_chain_state ORDER BY table_name LOOP
        v_was_ok := v_was_ok AND st.ok;
        v_from := CASE WHEN NOT v_full THEN st.verified_seq + 1 WHEN v_running THEN st.full_next_seq ELSE 1 END;
        CONTINUE WHEN v_from IS NULL OR (v_budget IS NOT NULL AND v_budget <= 0);
        v_res := CASE st.table_name
            WHEN 'audit_log' THEN public.hocx_log_verify_audit_log(v_from, v_full, v_budget::integer)
            WHEN 'auth_event' THEN public.hocx_log_verify_auth_event(v_from, v_full, v_budget::integer)
            ELSE public.hocx_log_verify_security_incident_activity(v_from, v_full, v_budget::integer)
        END;
        -- Voll: ein gemeinsames Budget (der Zeiger rückt immer vor). Inkrementell: Budget je Tabelle -
        -- eine Abweichung in einer Tabelle (Stand rückt dort nicht vor) darf die Prüfung der anderen
        -- nicht verdrängen (Security-Review)
        IF v_budget IS NOT NULL AND v_full THEN
            v_budget := v_budget - coalesce((v_res ->> 'rows')::bigint, 0);
        END IF;
        v_results := v_results || jsonb_build_object(st.table_name, v_res);
        v_all := v_all || (v_res -> 'problems');
        v_checked := v_checked || jsonb_build_object(st.table_name, v_res -> 'last_seq');
    END LOOP;
    FOR st IN SELECT * FROM public.log_chain_state ORDER BY table_name LOOP
        v_res := v_results -> st.table_name;
        IF v_res IS NULL THEN
            -- Nicht geprüft: Budget aufgebraucht (kommt im nächsten Stapel) bzw. Tabelle in diesem
            -- Durchgang schon fertig. Beim Start eines Durchgangs bekommt sie trotzdem ihren Zeiger.
            IF v_full AND NOT v_running THEN
                UPDATE public.log_chain_state SET full_next_seq = 1, full_started_at = now(), full_problems = '[]'::jsonb
                WHERE table_name = st.table_name;
                v_complete := false;
            ELSIF NOT v_full OR st.full_next_seq IS NOT NULL THEN
                v_complete := false;
            END IF;
            CONTINUE;
        END IF;
        v_problems := coalesce(v_res -> 'problems', '[]'::jsonb);
        v_done := coalesce((v_res ->> 'done')::boolean, true);
        -- Inkrementell zählt eine Tabelle mit Abweichung als erledigt: ihr Stand rückt bis zur
        -- Klärung nicht vor, ein weiterer Stapel prüfte nur dieselben Abschnitte erneut
        IF NOT v_done AND (v_full OR jsonb_array_length(v_problems) = 0) THEN
            v_complete := false;
        END IF;
        IF v_full THEN
            v_pass := CASE WHEN v_running THEN st.full_problems ELSE '[]'::jsonb END || v_problems;
            IF jsonb_array_length(v_pass) > {MAX_PROBLEMS} THEN
                SELECT jsonb_agg(e ORDER BY n) INTO v_pass
                FROM jsonb_array_elements(v_pass) WITH ORDINALITY AS x(e, n) WHERE n <= {MAX_PROBLEMS};
            END IF;
            -- Nur ein bisher fehlerfreier Durchgang rückt den geprüften Stand vor; «ok» setzt nur ein
            -- fehlerfrei beendeter Durchgang zurück (Anker-Abweichungen bleiben, wie 0950).
            UPDATE public.log_chain_state SET
                full_next_seq = CASE WHEN v_done THEN NULL ELSE (v_res ->> 'next_seq')::bigint END,
                full_started_at = CASE WHEN v_running THEN coalesce(full_started_at, now()) ELSE now() END,
                full_problems = CASE WHEN v_done THEN '[]'::jsonb ELSE v_pass END,
                verified_seq = CASE WHEN jsonb_array_length(v_pass) = 0
                                    THEN greatest(verified_seq, (v_res ->> 'last_seq')::bigint) ELSE verified_seq END,
                verified_at = now(),
                full_verified_at = CASE WHEN v_done AND jsonb_array_length(v_pass) = 0
                                        THEN CASE WHEN v_running THEN coalesce(full_started_at, now()) ELSE now() END
                                        ELSE full_verified_at END,
                ok = CASE WHEN jsonb_array_length(v_problems) > 0 THEN false
                          WHEN v_done AND jsonb_array_length(v_pass) = 0 AND NOT public.hocx_log_has_anchor_problem(problems) THEN true
                          ELSE ok END,
                problems = CASE WHEN jsonb_array_length(v_problems) > 0 THEN v_pass || public.hocx_log_anchor_problems(problems)
                                WHEN v_done AND jsonb_array_length(v_pass) = 0 THEN public.hocx_log_anchor_problems(problems)
                                ELSE problems END,
                problem_at = CASE WHEN jsonb_array_length(v_problems) > 0 THEN now() ELSE problem_at END
            WHERE table_name = st.table_name;
        ELSE
            UPDATE public.log_chain_state SET
                verified_seq = CASE WHEN jsonb_array_length(v_problems) = 0
                                    THEN greatest(verified_seq, (v_res ->> 'last_seq')::bigint) ELSE verified_seq END,
                verified_at = now(),
                ok = CASE WHEN jsonb_array_length(v_problems) > 0 THEN false ELSE ok END,
                problems = CASE WHEN jsonb_array_length(v_problems) > 0
                                THEN v_problems || public.hocx_log_anchor_problems(problems) ELSE problems END,
                problem_at = CASE WHEN jsonb_array_length(v_problems) > 0 THEN now() ELSE problem_at END
            WHERE table_name = st.table_name;
        END IF;
    END LOOP;
    RETURN jsonb_build_object('ok', jsonb_array_length(v_all) = 0, 'was_ok', v_was_ok, 'full', v_full,
                              'problems', v_all, 'checked', v_checked, 'complete', v_complete);
END
$$
"""

STATE_COLUMNS = (
    "ALTER TABLE public.log_chain_state "
    "ADD COLUMN full_next_seq bigint CHECK (full_next_seq IS NULL OR full_next_seq >= 1), "
    "ADD COLUMN full_started_at timestamptz, "
    "ADD COLUMN full_problems jsonb NOT NULL DEFAULT '[]'::jsonb"
)


def _status_sql(m0950, *, batched: bool) -> str:
    sql = _replace_once(m0950.STATUS, "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")
    if batched:
        sql = _replace_once(
            sql, "'full_verified_at', st.full_verified_at,",
            "'full_verified_at', st.full_verified_at, 'full_next_seq', st.full_next_seq, 'full_started_at', st.full_started_at,",
        )
    return sql


def _acknowledge_sql(m0950, *, batched: bool) -> str:
    sql = _replace_once(m0950.ACKNOWLEDGE, "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")
    if batched:
        sql = _replace_once(
            sql, "full_verified_at = NULL;",
            "full_verified_at = NULL, full_next_seq = NULL, full_started_at = NULL, full_problems = '[]'::jsonb;",
        )
    return sql


def upgrade() -> None:
    m0950 = _migration("0950_log_hash_chain.py")
    op.execute(STATE_COLUMNS)
    op.execute("DROP FUNCTION public.hocx_log_verify(boolean)")
    for table in m0950.TABLES:
        op.execute(f"DROP FUNCTION public.hocx_log_verify_{table}(bigint, boolean)")  # sql-ok: feste Tabellennamen
        for statement in _verify_table_sql(m0950, table):
            op.execute(statement)
    op.execute(VERIFY)
    op.execute(_status_sql(m0950, batched=True))
    op.execute(_acknowledge_sql(m0950, batched=True))
    op.execute("REVOKE ALL ON FUNCTION public.hocx_log_verify(boolean, integer) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.hocx_log_verify(boolean, integer) TO hocx_app")


def downgrade() -> None:
    m0950 = _migration("0950_log_hash_chain.py")
    op.execute("DROP FUNCTION public.hocx_log_verify(boolean, integer)")
    for table in m0950.TABLES:
        op.execute(f"DROP FUNCTION public.hocx_log_verify_{table}(bigint, boolean, integer)")  # sql-ok: feste Tabellennamen
        for statement in _verify_table_sql_0950(m0950, table):
            op.execute(statement)
    op.execute(m0950.VERIFY)
    op.execute(_status_sql(m0950, batched=False))
    op.execute(_acknowledge_sql(m0950, batched=False))
    op.execute("REVOKE ALL ON FUNCTION public.hocx_log_verify(boolean) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.hocx_log_verify(boolean) TO hocx_app")
    op.execute("ALTER TABLE public.log_chain_state DROP COLUMN full_next_seq, DROP COLUMN full_started_at, DROP COLUMN full_problems")
