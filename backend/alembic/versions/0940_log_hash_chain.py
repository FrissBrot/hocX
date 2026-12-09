"""Hash-Kette der Sicherheitsprotokolle (1.14, Register TM-06, Bedrohungsmodell D-03)

Seit 0143/0370 darf die Laufzeitrolle ``hocx_app`` in ``audit_log``, ``auth_event`` und
``security_incident_activity`` nur anfügen und lesen. Wer aber die Datenbank als Eigentümerin
erreicht (Backup, Superuser, übernommener Migrations-Container), konnte Einträge bisher unbemerkt
ändern oder löschen. Diese Migration macht solche Eingriffe nachweisbar («Abschnittsversiegelung»):

- Der Job ``log_chain_seal`` ruft alle 5 Minuten ``hocx_log_seal()`` (SECURITY DEFINER). Die Funktion
  ordnet noch unversiegelte Zeilen je Tabelle einem neuen Abschnitt zu (``seal_id``) und schreibt
  einen Eintrag in ``log_seal``: Bereich, Anzahl, Digest über die Zeilen-Hashes, Hash des
  vorherigen Siegels und eigener Siegel-Hash - eine Kette je Tabelle. Spät committete Zeilen landen
  im nächsten Abschnitt (gesucht wird nach ``seal_id IS NULL``, nicht nach ID-Bereichen).
- Zeilen-Hash = SHA-256 über die festen Felder (kanonisch als ``jsonb_build_array(...)::text``,
  Zeitstempel als Epoche) und die **Personen-Commitments** ``seal_parts``. Je Gruppe von
  Personenfeldern (Mandant, Konto, E-Mail/IP-Pseudonym ...) gibt es ein Commitment
  H(Gruppe, Salz, Werte) mit eigenem Zufallssalz (``seal_salts``). Vergessen (DEFINER-Funktionen)
  und ``ON DELETE SET NULL`` leeren die Felder; der Trigger ``trg_<tabelle>_seal_guard`` löscht dann
  das Salz der Gruppe. Das gespeicherte Commitment bleibt, die Kette bleibt gültig, und ohne Salz
  lässt sich der Eintrag der Person nicht mehr zuordnen. Ist das Salz vorhanden, prüft die
  Verifikation die Felder dagegen (Ändern statt Leeren fällt auf).
- ``audit_log``: fällt das Konto weg (``actor_user_id`` per FK NULL), leert derselbe Trigger auch
  E-Mail und IP-Hash (bisher nur über ``audit_log_forget_actors`` vor dem Löschen). Die Funktion
  ``audit_log_forget_actors`` nimmt wie die ``auth_event``-Variante nur noch gelöschte Konten an
  (Nebenbefund: vorher konnte eine übernommene Anwendung die Zuordnung lebender Konten tilgen).
- Löschen: Mandant vergessen (``hocx_auth_event_forget_tenant``), Fristablauf (``audit_log_purge``,
  ``hocx_auth_event_purge``) und mit dem Vorfall gelöschte Zeitleisten-Einträge
  (``security_incident_activity``, Trigger) hinterlassen für versiegelte Zeilen einen Grabstein
  (``log_chain_tombstone``: ID + Zeilen-Hash). Ein Abschnitt ohne verbleibende Zeilen gilt nach
  einer Fristlöschung als «gelöscht nach Frist» (``purged_at``), seine Grabsteine entfallen; das
  Siegel selbst bleibt in der Kette.
- Altbestand: vorhandene Zeilen (ID bis ``log_chain_state.legacy_max_id``) versiegelt der Job in
  Stapeln als Abschnitte der Art ``legacy`` - nicht diese Migration. Für sie ist nur der Stand ab
  dem Update nachweisbar.
- Restore: ``hocx_log_seal_restore`` setzt in der wiederhergestellten Datenbank je Tabelle ein
  Siegel der Art ``restore`` mit dem Kopf-Hash der bisherigen Live-Kette (app/backup/run_restore.py).
- ``hocx_log_verify(full)`` prüft Kette, Siegel, Digests, Personenfelder und Grabsteine (fortlaufend
  neue Abschnitte, wöchentlich alles) und hält das Ergebnis in ``log_chain_state`` fest;
  ``hocx_log_chain_status()`` liefert den Zustand für den Systemstatus.

Rechte: ``hocx_app`` darf ``log_seal`` und ``log_chain_state`` nur lesen und die Funktionen
ausführen; die Siegel-Spalten setzt nur ``hocx_log_seal`` (der Trigger leert sie bei jedem INSERT).
Schreibpfad: kein Lock, nur ein leichter BEFORE-INSERT-Trigger ohne Hash-Berechnung.

Revision ID: 0940_log_hash_chain
Revises: 0930_nonprofit_draft
Create Date: 2026-12-09
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "0940_log_hash_chain"
down_revision = "0930_nonprofit_draft"
branch_labels = None
depends_on = None

AUDIT_LOG_MIN_DAYS = 365
AUTH_EVENT_MIN_DAYS = 30
INCIDENT_MIN_DAYS = 90
BREACH_MIN_DAYS = 730

# Je Tabelle: Zeitspalte (Frist, Abschnittszeitraum), feste Felder in fester Reihenfolge und die
# Gruppen von Personenfeldern (gemeinsam geleert). Neue Spalten einer dieser Tabellen müssen hier
# eingeordnet werden (Test test_log_chain.py::test_all_columns_classified).
SPECS: dict[str, dict] = {
    "audit_log": {
        "time": "created_at",
        "fixed": ["id", "action", "entity_type", "entity_id", "details_json", "@created_at", "outcome"],
        "groups": [["tenant_id"], ["actor_user_id"], ["actor_email", "ip_hash"]],
    },
    "auth_event": {
        "time": "ts",
        "fixed": [
            "id", "event_id", "@ts", "event_type", "outcome", "actor_kind", "platform_admin_id", "src_net_hash", "src_ip_hash",
            "src_private", "session_id", "request_id", "risk_score", "risk_reasons", "enforcement", "policy_version", "endpoint",
            "host_kind", "user_agent_family", "src_country", "details",
        ],
        "groups": [["tenant_id"], ["actor_user_id", "subject_hash", "device_hash"]],
    },
    "security_incident_activity": {
        "time": "created_at",
        "fixed": ["id", "incident_id", "@created_at", "kind", "from_value", "to_value", "note"],
        "groups": [["admin_id"]],
    },
}
TABLES = tuple(SPECS)
# Kürzeste zulässige Frist je Tabelle (Untergrenzen der Purge-Funktionen) und erlaubte Grabstein-Gründe
MIN_DAYS = {"audit_log": AUDIT_LOG_MIN_DAYS, "auth_event": AUTH_EVENT_MIN_DAYS, "security_incident_activity": INCIDENT_MIN_DAYS}
TOMBSTONE_RULES = {
    "audit_log": "(g.reason = 'retention' AND g.row_at < now() - make_interval(days => {days}))",
    "auth_event": (
        "((g.reason = 'retention' AND g.row_at < now() - make_interval(days => {days})) OR "
        "(g.reason = 'tenant_forget' AND g.ref_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.tenant x WHERE x.id = g.ref_id)))"
    ),
    "security_incident_activity": (
        "(g.reason = 'incident_removed' AND g.ref_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM public.security_incident x WHERE x.id = g.ref_id))"
    ),
}
ZERO = "0" * 64

BASE_SQL = (
    """
    CREATE TABLE public.log_chain_state (
        table_name text PRIMARY KEY CHECK (table_name IN ('audit_log', 'auth_event', 'security_incident_activity')),
        legacy_max_id bigint NOT NULL DEFAULT 0,
        verified_seq bigint NOT NULL DEFAULT 0,
        verified_at timestamptz,
        full_verified_at timestamptz,
        ok boolean NOT NULL DEFAULT true,
        problems jsonb NOT NULL DEFAULT '[]'::jsonb,
        problem_at timestamptz,
        anchored_at timestamptz
    )
    """,
    "CREATE SEQUENCE public.log_seal_id_seq",
    """
    CREATE TABLE public.log_seal (
        id bigint PRIMARY KEY DEFAULT nextval('public.log_seal_id_seq'),
        table_name text NOT NULL CHECK (table_name IN ('audit_log', 'auth_event', 'security_incident_activity')),
        seq bigint NOT NULL CHECK (seq >= 1),
        kind text NOT NULL CHECK (kind IN ('regular', 'legacy', 'restore')),
        row_count integer NOT NULL CHECK (row_count >= 0),
        min_row_id bigint,
        max_row_id bigint,
        first_at timestamptz,
        last_at timestamptz,
        digest text NOT NULL,
        prev_hash text NOT NULL,
        seal_hash text NOT NULL,
        created_at timestamptz NOT NULL,
        info jsonb NOT NULL DEFAULT '{}'::jsonb,
        purged_at timestamptz,
        CONSTRAINT uq_log_seal_table_seq UNIQUE (table_name, seq)
    )
    """,
    "ALTER SEQUENCE public.log_seal_id_seq OWNED BY public.log_seal.id",
    """
    CREATE TABLE public.log_chain_tombstone (
        table_name text NOT NULL CHECK (table_name IN ('audit_log', 'auth_event', 'security_incident_activity')),
        row_id bigint NOT NULL,
        seal_id bigint NOT NULL REFERENCES public.log_seal(id),
        row_hash text NOT NULL,
        reason text NOT NULL CHECK (reason IN ('tenant_forget', 'retention', 'incident_removed')),
        -- Zeit der Zeile (Frist) bzw. gelöschter Mandant/Vorfall: die Prüfung verwirft Grabsteine, deren
        -- Grund nicht (mehr) stimmt - ein Grabstein ist kein Freibrief zum Löschen (Security-Review)
        row_at timestamptz NOT NULL,
        ref_id bigint,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (table_name, row_id)
    )
    """,
    "CREATE INDEX idx_log_chain_tombstone_seal ON public.log_chain_tombstone (seal_id)",
    # Gemeinsame Bausteine: kanonischer Hash (jsonb-Textform ist eindeutig: sortierte Schlüssel,
    # feste Leerzeichen, null für NULL), Zeitstempel unabhängig von der Zeitzone der Session.
    """
    CREATE FUNCTION public.hocx_log_h(p jsonb) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    SET search_path = pg_catalog
    AS $$ SELECT encode(sha256(convert_to(p::text, 'UTF8')), 'hex') $$
    """,
    """
    CREATE FUNCTION public.hocx_log_ts(p timestamptz) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    SET search_path = pg_catalog
    AS $$ SELECT extract(epoch FROM p)::text $$
    """,
    """
    CREATE FUNCTION public.hocx_log_digest(p_hashes text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    SET search_path = pg_catalog
    AS $$ SELECT encode(sha256(convert_to(coalesce(p_hashes, ''), 'UTF8')), 'hex') $$
    """,
    """
    CREATE FUNCTION public.hocx_log_seal_hash(
        p_table text, p_seq bigint, p_kind text, p_count integer, p_min bigint, p_max bigint, p_first timestamptz,
        p_last timestamptz, p_digest text, p_prev text, p_created timestamptz, p_info jsonb
    ) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    SET search_path = pg_catalog, public
    AS $$
        SELECT public.hocx_log_h(jsonb_build_array(
            'log_seal', p_table, p_seq, p_kind, p_count, p_min, p_max, public.hocx_log_ts(p_first), public.hocx_log_ts(p_last),
            p_digest, p_prev, public.hocx_log_ts(p_created), p_info
        ))
    $$
    """,
)


def _field(column: str) -> str:
    return f"public.hocx_log_ts(r.{column[1:]})" if column.startswith("@") else f"r.{column}"


def _table_sql(table: str, spec: dict) -> list[str]:
    """Funktionen und Trigger einer Tabelle (feste Bezeichner aus SPECS, keine Eingaben)."""
    groups = spec["groups"]
    time_column = spec["time"]
    parts = ", ".join(
        f"public.hocx_log_h(jsonb_build_array('{table}', {index}, p_salts[{index}], {', '.join(f'r.{c}' for c in columns)}))"
        for index, columns in enumerate(groups, start=1)
    )
    fixed = ", ".join(_field(column) for column in spec["fixed"])
    checks = " AND ".join(
        f"(CASE WHEN r.seal_salts[{index}] IS NULL THEN {' AND '.join(f'r.{c} IS NULL' for c in columns)} "
        f"ELSE r.seal_parts[{index}] = (public.hocx_log_parts_{table}(r, r.seal_salts))[{index}] END)"
        for index, columns in enumerate(groups, start=1)
    )
    salts = ", ".join(
        f"CASE WHEN {' AND '.join(f'x.{c} IS NULL' for c in columns)} THEN NULL ELSE gen_random_uuid()::text END" for columns in groups
    )
    group_guard = "\n".join(
        f"""
            IF ROW({', '.join(f'NEW.{c}' for c in columns)}) IS DISTINCT FROM ROW({', '.join(f'OLD.{c}' for c in columns)}) THEN
                IF {' OR '.join(f'NEW.{c} IS NOT NULL' for c in columns)} THEN
                    RAISE EXCEPTION 'Versiegelter Eintrag in {table}: Personenfelder dürfen nur geleert werden' USING ERRCODE = '42501';
                END IF;
                NEW.seal_salts[{index}] := NULL;
            END IF;"""
        for index, columns in enumerate(groups, start=1)
    )
    # audit_log: Konto weg (FK ON DELETE SET NULL) -> auch E-Mail und IP-Hash weg (wie carry_audit_log)
    account_gone = (
        """
            IF OLD.actor_user_id IS NOT NULL AND NEW.actor_user_id IS NULL THEN
                NEW.actor_email := NULL;
                NEW.ip_hash := NULL;
            END IF;"""
        if table == "audit_log" else ""
    )
    salt_guard = " OR ".join(
        f"(NEW.seal_salts[{index}] IS NOT NULL AND NEW.seal_salts[{index}] IS DISTINCT FROM OLD.seal_salts[{index}])"
        for index in range(1, len(groups) + 1)
    )
    return [
        f"ALTER TABLE public.{table} ADD COLUMN seal_id bigint, ADD COLUMN seal_salts text[], ADD COLUMN seal_parts text[]",
        # Unversiegelte Zeilen finden, ohne die Tabelle zu lesen (Teilindex bleibt klein)
        f"CREATE INDEX idx_{table}_unsealed ON public.{table} (id) WHERE seal_id IS NULL",
        # Die Versiegelung ändert jede Zeile einmal: Autovacuum früher anstossen
        f"ALTER TABLE public.{table} SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_analyze_scale_factor = 0.02)",
        f"""
        CREATE FUNCTION public.hocx_log_parts_{table}(r public.{table}, p_salts text[]) RETURNS text[]
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, public
        AS $$ SELECT ARRAY[{parts}] $$
        """,
        f"""
        CREATE FUNCTION public.hocx_log_hash_{table}(r public.{table}) RETURNS text
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, public
        AS $$ SELECT public.hocx_log_h(jsonb_build_array('{table}', {fixed}, to_jsonb(r.seal_parts))) $$
        """,
        f"""
        CREATE FUNCTION public.hocx_log_check_{table}(r public.{table}) RETURNS boolean
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, public
        AS $$ SELECT r.seal_parts IS NOT NULL AND cardinality(r.seal_parts) = {len(groups)} AND {checks} $$
        """,
        f"""
        CREATE FUNCTION public.hocx_log_guard_{table}() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                -- Siegel-Spalten setzt nur hocx_log_seal (auch übernommene Zeilen nach einem Restore)
                NEW.seal_id := NULL;
                NEW.seal_salts := NULL;
                NEW.seal_parts := NULL;
                RETURN NEW;
            END IF;{account_gone}
            IF OLD.seal_id IS NULL THEN
                RETURN NEW;
            END IF;
            IF NEW.seal_id IS DISTINCT FROM OLD.seal_id OR NEW.seal_parts IS DISTINCT FROM OLD.seal_parts THEN
                RAISE EXCEPTION 'Versiegelter Eintrag in {table}: Siegel ist unveränderlich' USING ERRCODE = '42501';
            END IF;
            IF {salt_guard} THEN
                RAISE EXCEPTION 'Versiegelter Eintrag in {table}: Salz darf nur entfernt werden' USING ERRCODE = '42501';
            END IF;{group_guard}
            RETURN NEW;
        END
        $$
        """,
        f"REVOKE ALL ON FUNCTION public.hocx_log_guard_{table}() FROM PUBLIC",
        f"CREATE TRIGGER trg_{table}_seal_guard BEFORE INSERT OR UPDATE ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.hocx_log_guard_{table}()",
        # Einen Abschnitt versiegeln (nur aus hocx_log_seal, darum ohne GRANT)
        f"""
        CREATE FUNCTION public.hocx_log_seal_section_{table}(p_kind text, p_ids bigint[]) RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            v_id bigint;
            v_count integer;
            v_seq bigint;
            v_prev text;
            v_digest text;
            v_min bigint;
            v_max bigint;
            v_first timestamptz;
            v_last timestamptz;
            v_at timestamptz;
        BEGIN
            IF p_ids IS NULL OR cardinality(p_ids) = 0 THEN
                RETURN 0;
            END IF;
            v_id := nextval('public.log_seal_id_seq');
            UPDATE public.{table} t SET seal_id = v_id, seal_salts = s.salts, seal_parts = public.hocx_log_parts_{table}(t, s.salts)
            FROM (SELECT x.id, ARRAY[{salts}]::text[] AS salts FROM public.{table} x WHERE x.id = ANY(p_ids) AND x.seal_id IS NULL) s
            WHERE t.id = s.id;
            GET DIAGNOSTICS v_count = ROW_COUNT;
            IF v_count = 0 THEN
                RETURN 0;
            END IF;
            SELECT public.hocx_log_digest(string_agg(public.hocx_log_hash_{table}(t), ',' ORDER BY t.id)), min(t.id), max(t.id),
                   min(t.{time_column}), max(t.{time_column})
            INTO v_digest, v_min, v_max, v_first, v_last
            FROM public.{table} t WHERE t.id = ANY(p_ids) AND t.seal_id = v_id;
            SELECT seq, seal_hash INTO v_seq, v_prev FROM public.log_seal WHERE table_name = '{table}' ORDER BY seq DESC LIMIT 1;
            v_seq := coalesce(v_seq, 0) + 1;
            v_prev := coalesce(v_prev, '{ZERO}');
            v_at := clock_timestamp();
            INSERT INTO public.log_seal (id, table_name, seq, kind, row_count, min_row_id, max_row_id, first_at, last_at, digest,
                                         prev_hash, created_at, info, seal_hash)
            VALUES (v_id, '{table}', v_seq, p_kind, v_count, v_min, v_max, v_first, v_last, v_digest, v_prev, v_at, '{{}}'::jsonb,
                    public.hocx_log_seal_hash('{table}', v_seq, p_kind, v_count, v_min, v_max, v_first, v_last, v_digest, v_prev, v_at, '{{}}'::jsonb));
            RETURN v_count;
        END
        $$
        """,
        f"REVOKE ALL ON FUNCTION public.hocx_log_seal_section_{table}(text, bigint[]) FROM PUBLIC",
        # Prüfung ab Siegel p_from_seq (das Siegel davor gilt als geprüft); full: auch Zeilen ohne Siegel
        f"""
        CREATE FUNCTION public.hocx_log_verify_{table}(p_from_seq bigint, p_full boolean) RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            s record;
            v_prev text;
            v_expect bigint := greatest(coalesce(p_from_seq, 1), 1);
            v_last bigint := 0;
            v_count bigint;
            v_bad bigint;
            v_digest text;
            v_orphans bigint;
            problems jsonb := '[]'::jsonb;
        BEGIN
            IF v_expect > 1 THEN
                SELECT seal_hash INTO v_prev FROM public.log_seal WHERE table_name = '{table}' AND seq = v_expect - 1;
                IF NOT FOUND THEN
                    problems := problems || jsonb_build_object('table', '{table}', 'seq', v_expect - 1, 'problem', 'missing_seal');
                END IF;
            ELSE
                v_prev := '{ZERO}';
            END IF;
            FOR s IN SELECT * FROM public.log_seal WHERE table_name = '{table}' AND seq >= v_expect ORDER BY seq LOOP
                IF s.seq <> v_expect THEN
                    problems := problems || jsonb_build_object('table', '{table}', 'seq', v_expect, 'problem', 'missing_seal');
                END IF;
                IF s.prev_hash IS DISTINCT FROM v_prev THEN
                    problems := problems || jsonb_build_object('table', '{table}', 'seq', s.seq, 'problem', 'chain_link');
                END IF;
                IF s.seal_hash IS DISTINCT FROM public.hocx_log_seal_hash(s.table_name, s.seq, s.kind, s.row_count, s.min_row_id,
                        s.max_row_id, s.first_at, s.last_at, s.digest, s.prev_hash, s.created_at, s.info) THEN
                    problems := problems || jsonb_build_object('table', '{table}', 'seq', s.seq, 'problem', 'seal_hash');
                END IF;
                IF s.purged_at IS NULL THEN
                    SELECT count(*), count(*) FILTER (WHERE NOT u.ok), public.hocx_log_digest(string_agg(u.h, ',' ORDER BY u.rid))
                    INTO v_count, v_bad, v_digest
                    FROM (
                        SELECT t.id AS rid, public.hocx_log_hash_{table}(t) AS h, coalesce(public.hocx_log_check_{table}(t), false) AS ok
                        FROM public.{table} t WHERE t.id BETWEEN s.min_row_id AND s.max_row_id AND t.seal_id = s.id
                        UNION ALL
                        SELECT g.row_id, g.row_hash, true FROM public.log_chain_tombstone g WHERE g.table_name = '{table}' AND g.seal_id = s.id
                    ) u;
                    IF v_count <> s.row_count THEN
                        problems := problems || jsonb_build_object('table', '{table}', 'seq', s.seq, 'problem', 'row_count');
                    ELSIF v_digest IS DISTINCT FROM s.digest THEN
                        problems := problems || jsonb_build_object('table', '{table}', 'seq', s.seq, 'problem', 'digest');
                    END IF;
                    SELECT count(*) INTO v_orphans FROM public.log_chain_tombstone g
                    WHERE g.table_name = '{table}' AND g.seal_id = s.id AND NOT {{tombstone_rule}};
                    IF v_orphans > 0 THEN
                        problems := problems || jsonb_build_object('table', '{table}', 'seq', s.seq, 'problem', 'tombstone_invalid');
                    END IF;
                    IF v_bad > 0 THEN
                        problems := problems || jsonb_build_object('table', '{table}', 'seq', s.seq, 'problem', 'person_fields');
                    END IF;
                    IF s.kind = 'restore' AND s.row_count <> 0 THEN
                        problems := problems || jsonb_build_object('table', '{table}', 'seq', s.seq, 'problem', 'restore_rows');
                    END IF;
                END IF;
                -- «gelöscht nach Frist» nur für Abschnitte, deren jüngste Zeile die Mindestfrist erreicht hat
                IF s.purged_at IS NOT NULL AND (s.kind = 'restore' OR s.last_at IS NULL OR s.last_at >= now() - make_interval(days => {{min_days}})) THEN
                    problems := problems || jsonb_build_object('table', '{table}', 'seq', s.seq, 'problem', 'purged_early');
                END IF;
                v_prev := s.seal_hash;
                v_expect := s.seq + 1;
                v_last := s.seq;
                EXIT WHEN jsonb_array_length(problems) >= 50;
            END LOOP;
            IF p_full THEN
                -- Zeilen bzw. Grabsteine mit einem Siegel, das es (für diese Tabelle) nicht gibt
                SELECT count(*) INTO v_orphans FROM public.{table} t
                WHERE t.seal_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM public.log_seal s2 WHERE s2.id = t.seal_id AND s2.table_name = '{table}' AND s2.purged_at IS NULL);
                IF v_orphans > 0 THEN
                    problems := problems || jsonb_build_object('table', '{table}', 'seq', null, 'problem', 'orphan_rows', 'count', v_orphans);
                END IF;
                SELECT count(*) INTO v_orphans FROM public.log_chain_tombstone g
                WHERE g.table_name = '{table}' AND NOT EXISTS (
                    SELECT 1 FROM public.log_seal s2 WHERE s2.id = g.seal_id AND s2.table_name = '{table}' AND s2.purged_at IS NULL);
                IF v_orphans > 0 THEN
                    problems := problems || jsonb_build_object('table', '{table}', 'seq', null, 'problem', 'orphan_tombstones', 'count', v_orphans);
                END IF;
            END IF;
            RETURN jsonb_build_object('last_seq', v_last, 'problems', problems);
        END
        $$
        """,
        f"REVOKE ALL ON FUNCTION public.hocx_log_verify_{table}(bigint, boolean) FROM PUBLIC",
    ]


def _table_sql_filled(table: str, spec: dict) -> list[str]:
    rule = TOMBSTONE_RULES[table].format(days=MIN_DAYS[table])
    return [statement.replace("{tombstone_rule}", rule).replace("{min_days}", str(MIN_DAYS[table])) for statement in _table_sql(table, spec)]


# Abschnitte ohne verbleibende Zeilen nach einer Fristlöschung: «gelöscht nach Frist», Grabsteine weg
COLLAPSE = """
CREATE FUNCTION public.hocx_log_collapse(p_table text, p_seal_ids bigint[], p_min_days integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_done bigint[];
BEGIN
    IF p_seal_ids IS NULL OR cardinality(p_seal_ids) = 0 THEN
        RETURN 0;
    END IF;
    SELECT array_agg(s.id) INTO v_done FROM public.log_seal s
    WHERE s.id = ANY(p_seal_ids) AND s.table_name = p_table AND s.purged_at IS NULL AND s.kind <> 'restore'
      AND s.last_at < now() - make_interval(days => p_min_days)
      AND CASE p_table
          WHEN 'audit_log' THEN NOT EXISTS (SELECT 1 FROM public.audit_log t WHERE t.id BETWEEN s.min_row_id AND s.max_row_id AND t.seal_id = s.id)
          WHEN 'auth_event' THEN NOT EXISTS (SELECT 1 FROM public.auth_event t WHERE t.id BETWEEN s.min_row_id AND s.max_row_id AND t.seal_id = s.id)
          ELSE NOT EXISTS (SELECT 1 FROM public.security_incident_activity t WHERE t.id BETWEEN s.min_row_id AND s.max_row_id AND t.seal_id = s.id)
      END;
    IF v_done IS NULL THEN
        RETURN 0;
    END IF;
    DELETE FROM public.log_chain_tombstone WHERE table_name = p_table AND seal_id = ANY(v_done);
    UPDATE public.log_seal SET purged_at = now() WHERE id = ANY(v_done);
    RETURN cardinality(v_done);
END
$$
"""

SEAL = """
CREATE FUNCTION public.hocx_log_seal(p_max_rows integer DEFAULT 50000, p_legacy_batch integer DEFAULT 5000) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    st record;
    v_ids bigint[];
    v_max integer := least(greatest(coalesce(p_max_rows, 50000), 1), 200000);
    v_batch integer := least(greatest(coalesce(p_legacy_batch, 5000), 0), 50000);
    v_regular integer;
    v_legacy integer;
    v_pending boolean;
    result jsonb := '{}'::jsonb;
BEGIN
    -- Ein Versiegler zur Zeit (Zeilen der Zustandstabelle; Schreiber der Protokolle warten nie)
    FOR st IN SELECT * FROM public.log_chain_state ORDER BY table_name FOR UPDATE LOOP
        v_regular := 0;
        v_legacy := 0;
        IF st.table_name = 'audit_log' THEN
            SELECT array_agg(id) INTO v_ids FROM (SELECT id FROM public.audit_log WHERE seal_id IS NULL AND id > st.legacy_max_id ORDER BY id LIMIT v_max) x;
            v_regular := public.hocx_log_seal_section_audit_log('regular', v_ids);
            SELECT array_agg(id) INTO v_ids FROM (SELECT id FROM public.audit_log WHERE seal_id IS NULL AND id <= st.legacy_max_id ORDER BY id LIMIT v_batch) x;
            v_legacy := public.hocx_log_seal_section_audit_log('legacy', v_ids);
            v_pending := EXISTS (SELECT 1 FROM public.audit_log WHERE seal_id IS NULL AND id <= st.legacy_max_id);
        ELSIF st.table_name = 'auth_event' THEN
            SELECT array_agg(id) INTO v_ids FROM (SELECT id FROM public.auth_event WHERE seal_id IS NULL AND id > st.legacy_max_id ORDER BY id LIMIT v_max) x;
            v_regular := public.hocx_log_seal_section_auth_event('regular', v_ids);
            SELECT array_agg(id) INTO v_ids FROM (SELECT id FROM public.auth_event WHERE seal_id IS NULL AND id <= st.legacy_max_id ORDER BY id LIMIT v_batch) x;
            v_legacy := public.hocx_log_seal_section_auth_event('legacy', v_ids);
            v_pending := EXISTS (SELECT 1 FROM public.auth_event WHERE seal_id IS NULL AND id <= st.legacy_max_id);
        ELSE
            SELECT array_agg(id) INTO v_ids FROM (SELECT id FROM public.security_incident_activity WHERE seal_id IS NULL AND id > st.legacy_max_id ORDER BY id LIMIT v_max) x;
            v_regular := public.hocx_log_seal_section_security_incident_activity('regular', v_ids);
            SELECT array_agg(id) INTO v_ids FROM (SELECT id FROM public.security_incident_activity WHERE seal_id IS NULL AND id <= st.legacy_max_id ORDER BY id LIMIT v_batch) x;
            v_legacy := public.hocx_log_seal_section_security_incident_activity('legacy', v_ids);
            v_pending := EXISTS (SELECT 1 FROM public.security_incident_activity WHERE seal_id IS NULL AND id <= st.legacy_max_id);
        END IF;
        result := result || jsonb_build_object(st.table_name, jsonb_build_object('regular', v_regular, 'legacy', v_legacy, 'legacy_pending', v_pending));
    END LOOP;
    RETURN result;
END
$$
"""

VERIFY = """
CREATE FUNCTION public.hocx_log_verify(p_full boolean DEFAULT false) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    st record;
    v_full boolean := coalesce(p_full, false);
    v_results jsonb := '{}'::jsonb;
    v_res jsonb;
    v_problems jsonb;
    v_all jsonb := '[]'::jsonb;
    v_was_ok boolean := true;
    v_checked jsonb := '{}'::jsonb;
BEGIN
    -- Erst alle Tabellen prüfen (ohne Sperre), dann den Zustand in einem Zug schreiben: eine lange
    -- volle Prüfung hält so keine Zeilensperre, auf die das Versiegeln warten müsste (Security-Review)
    FOR st IN SELECT * FROM public.log_chain_state ORDER BY table_name LOOP
        v_was_ok := v_was_ok AND st.ok;
        v_res := CASE st.table_name
            WHEN 'audit_log' THEN public.hocx_log_verify_audit_log(CASE WHEN v_full THEN 1 ELSE st.verified_seq + 1 END, v_full)
            WHEN 'auth_event' THEN public.hocx_log_verify_auth_event(CASE WHEN v_full THEN 1 ELSE st.verified_seq + 1 END, v_full)
            ELSE public.hocx_log_verify_security_incident_activity(CASE WHEN v_full THEN 1 ELSE st.verified_seq + 1 END, v_full)
        END;
        v_results := v_results || jsonb_build_object(st.table_name, v_res);
        v_all := v_all || (v_res -> 'problems');
        v_checked := v_checked || jsonb_build_object(st.table_name, v_res -> 'last_seq');
    END LOOP;
    FOR st IN SELECT * FROM public.log_chain_state ORDER BY table_name LOOP
        v_res := v_results -> st.table_name;
        v_problems := coalesce(v_res -> 'problems', '[]'::jsonb);
        -- Nur ein fehlerfreier Lauf rückt den geprüften Stand vor; «ok» setzt nur eine volle Prüfung zurück.
        -- Abweichungen zu einem Anker ausserhalb (Backup-Manifest) hebt keine Prüfung auf: die Kette
        -- kann in sich stimmig neu berechnet sein. Zurücksetzen nur hocx_log_chain_acknowledge.
        UPDATE public.log_chain_state SET
            verified_seq = CASE WHEN jsonb_array_length(v_problems) = 0 THEN greatest(verified_seq, (v_res ->> 'last_seq')::bigint) ELSE verified_seq END,
            verified_at = now(),
            full_verified_at = CASE WHEN v_full AND jsonb_array_length(v_problems) = 0 THEN now() ELSE full_verified_at END,
            ok = CASE WHEN jsonb_array_length(v_problems) > 0 THEN false
                      WHEN v_full AND NOT public.hocx_log_has_anchor_problem(problems) THEN true ELSE ok END,
            problems = CASE WHEN jsonb_array_length(v_problems) > 0
                                THEN v_problems || public.hocx_log_anchor_problems(problems)
                            WHEN v_full THEN public.hocx_log_anchor_problems(problems) ELSE problems END,
            problem_at = CASE WHEN jsonb_array_length(v_problems) > 0 THEN now() ELSE problem_at END
        WHERE table_name = st.table_name;
    END LOOP;
    RETURN jsonb_build_object('ok', jsonb_array_length(v_all) = 0, 'was_ok', v_was_ok, 'full', v_full,
                              'problems', v_all, 'checked', v_checked);
END
$$
"""

# Zustand für Systemstatus, Admin-Oberfläche und Anker (ohne Zeilendaten)
STATUS = """
CREATE FUNCTION public.hocx_log_chain_status() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    st record;
    v_head record;
    v_oldest timestamptz;
    v_legacy boolean;
    result jsonb := '{}'::jsonb;
BEGIN
    FOR st IN SELECT * FROM public.log_chain_state ORDER BY table_name LOOP
        SELECT seq, seal_hash, created_at INTO v_head FROM public.log_seal WHERE table_name = st.table_name ORDER BY seq DESC LIMIT 1;
        IF st.table_name = 'audit_log' THEN
            SELECT created_at INTO v_oldest FROM public.audit_log WHERE seal_id IS NULL AND id > st.legacy_max_id ORDER BY id LIMIT 1;
            v_legacy := EXISTS (SELECT 1 FROM public.audit_log WHERE seal_id IS NULL AND id <= st.legacy_max_id);
        ELSIF st.table_name = 'auth_event' THEN
            SELECT ts INTO v_oldest FROM public.auth_event WHERE seal_id IS NULL AND id > st.legacy_max_id ORDER BY id LIMIT 1;
            v_legacy := EXISTS (SELECT 1 FROM public.auth_event WHERE seal_id IS NULL AND id <= st.legacy_max_id);
        ELSE
            SELECT created_at INTO v_oldest FROM public.security_incident_activity WHERE seal_id IS NULL AND id > st.legacy_max_id ORDER BY id LIMIT 1;
            v_legacy := EXISTS (SELECT 1 FROM public.security_incident_activity WHERE seal_id IS NULL AND id <= st.legacy_max_id);
        END IF;
        result := result || jsonb_build_object(st.table_name, jsonb_build_object(
            'head_seq', coalesce(v_head.seq, 0), 'head_hash', v_head.seal_hash, 'head_at', v_head.created_at,
            'oldest_unsealed_at', v_oldest, 'legacy_pending', v_legacy, 'ok', st.ok, 'problems', st.problems,
            'problem_at', st.problem_at, 'verified_seq', st.verified_seq, 'verified_at', st.verified_at,
            'full_verified_at', st.full_verified_at, 'anchored_at', st.anchored_at));
        v_head := NULL;
        v_oldest := NULL;
    END LOOP;
    RETURN result;
END
$$
"""

# Abgleich mit einem Anker ausserhalb (Backup-Manifest) gescheitert: Zustand rot bis zur nächsten
# vollen Prüfung UND Abschluss des Vorfalls (Systemstatus). Nur feste Problemcodes.
REPORT = """
CREATE FUNCTION public.hocx_log_chain_report(p_table text, p_problem text, p_detail jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_problem NOT IN ('anchor_mismatch', 'anchor_missing') THEN
        RAISE EXCEPTION 'hocx_log_chain_report: unbekannter Problemcode' USING ERRCODE = '22023';
    END IF;
    -- Höchstens 50 Einträge (die Liste wächst sonst mit jedem Abgleich)
    UPDATE public.log_chain_state SET ok = false, problem_at = now(),
        problems = CASE WHEN jsonb_array_length(problems) >= 50 THEN problems ELSE (problems || jsonb_build_array(jsonb_build_object('table', p_table, 'seq', (p_detail ->> 'seq')::bigint,
                    'problem', p_problem, 'source', left(coalesce(p_detail ->> 'source', ''), 120)))) END
    WHERE table_name = p_table;
END
$$
"""

ANCHOR_HELPERS = (
    """
    CREATE FUNCTION public.hocx_log_anchor_problems(p jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path = pg_catalog
    AS $$
        SELECT coalesce(jsonb_agg(e), '[]'::jsonb) FROM jsonb_array_elements(coalesce(p, '[]'::jsonb)) e
        WHERE e ->> 'problem' IN ('anchor_mismatch', 'anchor_missing')
    $$
    """,
    """
    CREATE FUNCTION public.hocx_log_has_anchor_problem(p jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE
    SET search_path = pg_catalog, public
    AS $$ SELECT jsonb_array_length(public.hocx_log_anchor_problems(p)) > 0 $$
    """,
)

# Nach Klärung einer Abweichung (RUNBOOK «Hash-Kette»): nur die Eigentümerrolle (admin_cli über den
# Dienst migrate), mit Begründung im Audit-Log. Eine weiterhin gebrochene Kette meldet die nächste
# Prüfung sofort wieder.
ACKNOWLEDGE = """
CREATE FUNCTION public.hocx_log_chain_acknowledge(p_reason text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_reason IS NULL OR length(btrim(p_reason)) < 5 THEN
        RAISE EXCEPTION 'hocx_log_chain_acknowledge: Begründung fehlt' USING ERRCODE = '22023';
    END IF;
    INSERT INTO public.audit_log (actor_email, action, entity_type, details_json)
    SELECT 'admin_cli', 'platform.log_chain_acknowledged', 'log_chain',
           jsonb_build_object('reason', left(p_reason, 300), 'problems', coalesce(jsonb_agg(s.problems), '[]'::jsonb))
    FROM public.log_chain_state s WHERE NOT s.ok;
    UPDATE public.log_chain_state SET ok = true, problems = '[]'::jsonb, full_verified_at = NULL;
END
$$
"""

MARK_ANCHOR = """
CREATE FUNCTION public.hocx_log_chain_mark_anchor() RETURNS void
LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ UPDATE public.log_chain_state SET anchored_at = now() $$
"""

# Restore: Siegel mit Verweis auf den Kopf der bisherigen Live-Kette (idempotent je Auftrag). Nur
# die Eigentümerrolle (Restore läuft mit ihr), kein GRANT an hocx_app.
SEAL_RESTORE = """
CREATE FUNCTION public.hocx_log_seal_restore(p_live_heads jsonb, p_restore_job text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    st record;
    v_seq bigint;
    v_prev text;
    v_at timestamptz;
    v_info jsonb;
    v_digest text := public.hocx_log_digest(NULL);
    v_done integer := 0;
BEGIN
    IF p_restore_job IS NULL OR length(p_restore_job) > 64 THEN
        RAISE EXCEPTION 'hocx_log_seal_restore: Auftrag fehlt' USING ERRCODE = '22023';
    END IF;
    FOR st IN SELECT * FROM public.log_chain_state ORDER BY table_name FOR UPDATE LOOP
        IF EXISTS (SELECT 1 FROM public.log_seal WHERE table_name = st.table_name AND kind = 'restore' AND info ->> 'restore_job' = p_restore_job) THEN
            CONTINUE;
        END IF;
        SELECT seq, seal_hash INTO v_seq, v_prev FROM public.log_seal WHERE table_name = st.table_name ORDER BY seq DESC LIMIT 1;
        v_seq := coalesce(v_seq, 0) + 1;
        v_prev := coalesce(v_prev, repeat('0', 64));
        v_at := clock_timestamp();
        v_info := jsonb_build_object(
            'restore_job', p_restore_job,
            'live_head_seq', CASE WHEN jsonb_typeof(p_live_heads -> st.table_name -> 'seq') = 'number' THEN p_live_heads -> st.table_name -> 'seq' END,
            'live_head_hash', CASE WHEN (p_live_heads -> st.table_name ->> 'hash') ~ '^[0-9a-f]{64}$' THEN p_live_heads -> st.table_name ->> 'hash' END
        );
        INSERT INTO public.log_seal (table_name, seq, kind, row_count, digest, prev_hash, created_at, info, seal_hash)
        VALUES (st.table_name, v_seq, 'restore', 0, v_digest, v_prev, v_at, v_info,
                public.hocx_log_seal_hash(st.table_name, v_seq, 'restore', 0, NULL, NULL, NULL, NULL, v_digest, v_prev, v_at, v_info));
        v_done := v_done + 1;
    END LOOP;
    RETURN v_done;
END
$$
"""

# Mit dem Vorfall gelöschte Zeitleisten-Einträge (Fristablauf, Mandant gelöscht): Grabstein für
# versiegelte Zeilen. Nur wenn der Vorfall selbst weg ist (Kaskade) - ein direktes Löschen einzelner
# Einträge bleibt ohne Grabstein und fällt bei der Prüfung auf.
ACTIVITY_TOMBSTONE = """
CREATE FUNCTION public.hocx_log_activity_tombstone() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF OLD.seal_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.security_incident WHERE id = OLD.incident_id) THEN
        INSERT INTO public.log_chain_tombstone (table_name, row_id, seal_id, row_hash, reason, row_at, ref_id)
        VALUES ('security_incident_activity', OLD.id, OLD.seal_id, public.hocx_log_hash_security_incident_activity(OLD), 'incident_removed',
                OLD.created_at, OLD.incident_id)
        ON CONFLICT (table_name, row_id) DO NOTHING;
    END IF;
    RETURN OLD;
END
$$
"""


def _purge_sql(name: str, table: str, time_column: str, min_days: int, *, errcode: bool) -> str:
    """Fristlöschung mit Grabsteinen für versiegelte Zeilen; leere Abschnitte gelten als gelöscht."""
    code = " USING ERRCODE = '22023'" if errcode else ""
    return f"""
    CREATE OR REPLACE FUNCTION public.{name}(p_retention_days integer)
    RETURNS bigint
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $$
    DECLARE
        deleted bigint;
        v_cutoff timestamptz;
        v_seals bigint[];
    BEGIN
        IF p_retention_days IS NULL OR p_retention_days < {min_days} THEN
            RAISE EXCEPTION '{name}: Frist muss mindestens {min_days} Tage betragen'{code};
        END IF;
        v_cutoff := now() - make_interval(days => p_retention_days);
        -- Mit dem Versiegeln serialisieren (Grabstein und Löschen sehen dieselben Siegel)
        PERFORM 1 FROM public.log_chain_state WHERE table_name = '{table}' FOR UPDATE;
        WITH gone AS (
            INSERT INTO public.log_chain_tombstone (table_name, row_id, seal_id, row_hash, reason, row_at)
            SELECT '{table}', t.id, t.seal_id, public.hocx_log_hash_{table}(t), 'retention', t.{time_column}
            FROM public.{table} t WHERE t.{time_column} < v_cutoff AND t.seal_id IS NOT NULL
            ON CONFLICT (table_name, row_id) DO NOTHING
            RETURNING seal_id
        )
        SELECT array_agg(DISTINCT seal_id) INTO v_seals FROM gone;
        DELETE FROM public.{table} WHERE {time_column} < v_cutoff;
        GET DIAGNOSTICS deleted = ROW_COUNT;
        PERFORM public.hocx_log_collapse('{table}', v_seals, {min_days});
        RETURN deleted;
    END
    $$
    """


FORGET_ACTORS = """
CREATE OR REPLACE FUNCTION public.audit_log_forget_actors(p_user_ids bigint[])
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    changed bigint;
BEGIN
    -- Nur für gelöschte Konten (wie hocx_auth_event_forget_users): sonst könnte eine übernommene
    -- Anwendung die Zuordnung lebender Konten tilgen. E-Mail und IP-Hash leert beim Löschen des
    -- Kontos bereits der Trigger (FK SET NULL); das hier fängt nur Reste ab.
    IF p_user_ids IS NULL OR EXISTS (SELECT 1 FROM public.app_user WHERE id = ANY(p_user_ids)) THEN
        RAISE EXCEPTION 'audit_log_forget_actors: nur für gelöschte Konten' USING ERRCODE = '42501';
    END IF;
    UPDATE public.audit_log SET actor_email = NULL, ip_hash = NULL
    WHERE actor_user_id = ANY(p_user_ids) AND (actor_email IS NOT NULL OR ip_hash IS NOT NULL);
    GET DIAGNOSTICS changed = ROW_COUNT;
    RETURN changed;
END
$$
"""

AUDIT_FORGET_TENANT = """
CREATE OR REPLACE FUNCTION public.audit_log_forget_tenant(p_tenant_id bigint)
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    changed bigint;
BEGIN
    -- Nur für gelöschte Mandanten (wie hocx_auth_event_forget_tenant): Konto, E-Mail und IP-Hash der
    -- Konten leert beim Löschen bereits der Trigger (Konten fallen per Kaskade weg, FK SET NULL);
    -- eine übernommene Anwendung kann den Personenbezug lebender Mandanten nicht mehr tilgen.
    IF p_tenant_id IS NULL OR EXISTS (SELECT 1 FROM public.tenant WHERE id = p_tenant_id) THEN
        RAISE EXCEPTION 'audit_log_forget_tenant: nur für gelöschte Mandanten' USING ERRCODE = '42501';
    END IF;
    UPDATE public.audit_log SET actor_email = NULL, ip_hash = NULL, actor_user_id = NULL
    WHERE tenant_id = p_tenant_id AND actor_user_id IS NOT NULL;
    GET DIAGNOSTICS changed = ROW_COUNT;
    RETURN changed;
END
$$
"""

AUTH_FORGET_TENANT = """
CREATE OR REPLACE FUNCTION public.hocx_auth_event_forget_tenant(p_tenant_id bigint)
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    deleted bigint;
BEGIN
    IF p_tenant_id IS NULL OR EXISTS (SELECT 1 FROM public.tenant WHERE id = p_tenant_id) THEN
        RAISE EXCEPTION 'hocx_auth_event_forget_tenant: nur für gelöschte Mandanten' USING ERRCODE = '42501';
    END IF;
    -- Grabsteine: versiegelte Ereignisse bleiben als (ID, Hash) in der Kette nachweisbar
    -- Mit dem Versiegeln serialisieren: sonst könnte ein dazwischen committetes Siegel Zeilen ohne
    -- Grabstein löschen lassen (Security-Review)
    PERFORM 1 FROM public.log_chain_state WHERE table_name = 'auth_event' FOR UPDATE;
    INSERT INTO public.log_chain_tombstone (table_name, row_id, seal_id, row_hash, reason, row_at, ref_id)
    SELECT 'auth_event', e.id, e.seal_id, public.hocx_log_hash_auth_event(e), 'tenant_forget', e.ts, p_tenant_id
    FROM public.auth_event e WHERE e.tenant_id = p_tenant_id AND e.seal_id IS NOT NULL
    ON CONFLICT (table_name, row_id) DO NOTHING;
    DELETE FROM public.auth_event WHERE tenant_id = p_tenant_id;
    GET DIAGNOSTICS deleted = ROW_COUNT;
    RETURN deleted;
END
$$
"""

INCIDENT_PURGE = f"""
CREATE OR REPLACE FUNCTION public.hocx_security_incident_purge(p_retention_days integer, p_breach_retention_days integer)
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    deleted bigint;
    v_seals bigint[];
    breach_days integer := GREATEST({BREACH_MIN_DAYS}, COALESCE(p_breach_retention_days, {BREACH_MIN_DAYS}));
BEGIN
    IF p_retention_days IS NULL OR p_retention_days < {INCIDENT_MIN_DAYS} THEN
        RAISE EXCEPTION 'hocx_security_incident_purge: Frist muss mindestens {INCIDENT_MIN_DAYS} Tage betragen'
            USING ERRCODE = '22023';
    END IF;
    DELETE FROM public.security_incident
    WHERE updated_at < now() - make_interval(days => CASE WHEN privacy_breach THEN breach_days ELSE p_retention_days END)
      AND last_triggered_at < now() - make_interval(days => CASE WHEN privacy_breach THEN breach_days ELSE p_retention_days END)
      AND (NOT privacy_breach OR privacy_breach_marked_at < now() - make_interval(days => breach_days));
    GET DIAGNOSTICS deleted = ROW_COUNT;
    -- Zeitleisten-Einträge gingen per Kaskade mit (Grabsteine aus dem Trigger): leere Abschnitte schliessen
    SELECT array_agg(DISTINCT seal_id) INTO v_seals FROM public.log_chain_tombstone
    WHERE table_name = 'security_incident_activity' AND reason = 'incident_removed';
    PERFORM public.hocx_log_collapse('security_incident_activity', v_seals, {INCIDENT_MIN_DAYS});
    RETURN deleted;
END
$$
"""

APP_FUNCTIONS = (
    "hocx_log_seal(integer, integer)",
    "hocx_log_verify(boolean)",
    "hocx_log_chain_status()",
    "hocx_log_chain_mark_anchor()",
)
OWNER_ONLY_FUNCTIONS = (
    "hocx_log_collapse(text, bigint[], integer)",
    "hocx_log_seal_restore(jsonb, text)",
    "hocx_log_activity_tombstone()",
    "hocx_log_chain_acknowledge(text)",
    # Abgleich mit dem Backup-Anker läuft im backup-worker (Eigentümerrolle); hocx_app könnte sonst
    # den Zustand ohne Vorfall auf rot setzen und spätere Meldungen verschlucken (Security-Review)
    "hocx_log_chain_report(text, text, jsonb)",
    "hocx_log_anchor_problems(jsonb)",
    "hocx_log_has_anchor_problem(jsonb)",
)


def upgrade() -> None:
    for statement in BASE_SQL:
        op.execute(statement)
    for table, spec in SPECS.items():
        for statement in _table_sql_filled(table, spec):
            op.execute(statement)
        # Altbestand = alles, was beim Update schon da ist (der Job versiegelt es in Stapeln)
        op.execute(  # sql-ok: feste Tabellennamen aus SPECS
            f"INSERT INTO public.log_chain_state (table_name, legacy_max_id) SELECT '{table}', coalesce(max(id), 0) FROM public.{table}"
        )
    for statement in (*ANCHOR_HELPERS, COLLAPSE, SEAL, VERIFY, STATUS, REPORT, MARK_ANCHOR, ACKNOWLEDGE, SEAL_RESTORE, ACTIVITY_TOMBSTONE):
        op.execute(statement)
    op.execute(
        "CREATE TRIGGER trg_security_incident_activity_tombstone AFTER DELETE ON public.security_incident_activity "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_log_activity_tombstone()"
    )
    op.execute(_purge_sql("audit_log_purge", "audit_log", "created_at", AUDIT_LOG_MIN_DAYS, errcode=False))
    op.execute(_purge_sql("hocx_auth_event_purge", "auth_event", "ts", AUTH_EVENT_MIN_DAYS, errcode=True))
    op.execute(FORGET_ACTORS)
    op.execute(AUTH_FORGET_TENANT)
    op.execute(AUDIT_FORGET_TENANT)
    op.execute(INCIDENT_PURGE)
    for signature in (*APP_FUNCTIONS, *OWNER_ONLY_FUNCTIONS):
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Signaturen
    for signature in APP_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO hocx_app")  # sql-ok: feste Signaturen
    # Standardrechte (ALTER DEFAULT PRIVILEGES) gäben hocx_app arwd: ausdrücklich nur Lesen
    for table in ("log_seal", "log_chain_state", "log_chain_tombstone"):
        op.execute(f"REVOKE ALL ON public.{table} FROM PUBLIC, hocx_app")  # sql-ok: feste Tabellennamen
    op.execute("REVOKE ALL ON SEQUENCE public.log_seal_id_seq FROM PUBLIC, hocx_app")
    op.execute("GRANT SELECT ON public.log_seal, public.log_chain_state TO hocx_app")


def _migration(filename: str):
    """Frühere Migration als Modul laden (Dateiname beginnt mit einer Ziffer); sie ändert sich nicht mehr."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def downgrade() -> None:
    m0143 = _migration("0143_audit_log_security.py")
    m0370 = _migration("0370_security_log_append_only.py")
    m0162 = _migration("0162_audit_forget_tenant_actor.py")
    op.execute(m0162._FUNCTION.format(actor=", actor_user_id = NULL"))
    # Funktionen auf den Stand von 0370 (bzw. 0143 für forget_actors) zurück
    op.execute(m0370._audit_log_purge(m0370.AUDIT_LOG_MIN_DAYS))
    op.execute(m0143.FUNCTIONS[1])
    for statement in m0370.FUNCTIONS:
        op.execute(statement)
    op.execute("DROP TRIGGER IF EXISTS trg_security_incident_activity_tombstone ON public.security_incident_activity")
    for signature in (*APP_FUNCTIONS, *OWNER_ONLY_FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Signaturen
    for table in TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_seal_guard ON public.{table}")  # sql-ok: feste Tabellennamen
        for name, args in (
            ("hocx_log_verify_", "bigint, boolean"), ("hocx_log_seal_section_", "text, bigint[]"), ("hocx_log_guard_", ""),
            ("hocx_log_check_", f"public.{table}"), ("hocx_log_hash_", f"public.{table}"), ("hocx_log_parts_", f"public.{table}, text[]"),
        ):
            op.execute(f"DROP FUNCTION IF EXISTS public.{name}{table}({args})")  # sql-ok: feste Bezeichner
        op.execute(f"DROP INDEX IF EXISTS public.idx_{table}_unsealed")  # sql-ok: feste Bezeichner
        op.execute(f"ALTER TABLE public.{table} RESET (autovacuum_vacuum_scale_factor, autovacuum_analyze_scale_factor)")  # sql-ok: feste Bezeichner
        op.execute(f"ALTER TABLE public.{table} DROP COLUMN IF EXISTS seal_id, DROP COLUMN IF EXISTS seal_salts, DROP COLUMN IF EXISTS seal_parts")  # sql-ok: feste Bezeichner
    op.execute("DROP FUNCTION IF EXISTS public.hocx_log_seal_hash(text, bigint, text, integer, bigint, bigint, timestamptz, timestamptz, text, text, timestamptz, jsonb)")
    for name, args in (("hocx_log_digest", "text"), ("hocx_log_ts", "timestamptz"), ("hocx_log_h", "jsonb")):
        op.execute(f"DROP FUNCTION IF EXISTS public.{name}({args})")  # sql-ok: feste Bezeichner
    op.execute("DROP TABLE IF EXISTS public.log_chain_tombstone")
    op.execute("DROP TABLE IF EXISTS public.log_seal")
    op.execute("DROP TABLE IF EXISTS public.log_chain_state")
