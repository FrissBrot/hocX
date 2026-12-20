"""Abschluss-Check: Entscheide je Protokoll, Zähler und Modus je Regel (1.18, D1/D2)

Prüfung vor dem Abschliessen eines Protokolls (Konzept 2026-12-15 §1-11, Bauauftrag D1/D2,
``app/services/close_check``). Drei kleine Tabellen:

1. **``protocol_check_decision``** (Mandantendaten): ein ignorierter oder übernommener Hinweis je
   Protokoll mit stabilem Schlüssel (``finding_key`` aus Regel und Block/Objekt) und Inhalts-Hash
   (``content_hash``). Gleicher Schlüssel und gleicher Hash: der Hinweis erscheint nur noch in der
   eingeklappten Zeile «n ignoriert»; anderer Hash = wesentliche Änderung, der Hinweis erscheint
   wieder (Entscheid §11). Wer/wann bleibt sichtbar (``decided_by`` SET NULL, wenn die Person gelöscht
   wird). Dauerhaft, für alle Bearbeitenden, mit dem Protokoll gelöscht (CASCADE).
   RLS ``tenant_isolation``. ``tenant_id`` setzt ein Trigger aus dem Protokoll - unter RLS sieht die
   Laufzeitrolle ein fremdes Protokoll nicht, der Eintrag scheitert dann an NOT NULL. Kein Recht für
   Connector, Assistent oder Abgabebox (keine Default-Rechte, keine Freigabe hier).
2. **``close_check_rule_stat``** (Plattform, ohne Inhalt, ohne Mandant): Zähler je Tag, Regel, Quelle
   (``local``/``ai``/``both``) und Ergebnis (``shown``/``accepted``/``ignored``/``shadow``).
   ``hocx_app`` darf nur lesen; geschrieben wird ausschliesslich über die Funktion
   ``hocx_close_check_count`` (SECURITY DEFINER, fester Upsert, nur Regel-Codes, keine Inhalte).
3. **``close_check_rule_state``** (Plattform): Modus je Regel (``shadow``/``active``/``quiet``/``off``),
   Grund (``auto`` = Job ``close_check_rule_review``, ``console`` = Plattform-Konsole) und Zeitpunkt.
   Ohne Zeile gilt der Modus ab Werk aus ``rules.py``.

Revision ID: 1690_close_check
Revises: 1660_connector_extraction_level
Create Date: 2026-12-15
"""

from alembic import op

revision = "1690_close_check"
down_revision = "1660_connector_extraction_level"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE protocol_check_decision (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            protocol_id bigint NOT NULL REFERENCES protocol(id) ON DELETE CASCADE,
            finding_key text NOT NULL,
            content_hash text NOT NULL,
            decision text NOT NULL,
            decided_by bigint,
            decided_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_protocol_check_decision_key UNIQUE (protocol_id, finding_key),
            CONSTRAINT fk_protocol_check_decision_user FOREIGN KEY (tenant_id, decided_by)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (decided_by),
            CONSTRAINT ck_protocol_check_decision_decision CHECK (decision IN ('ignored', 'accepted')),
            CONSTRAINT ck_protocol_check_decision_key CHECK (finding_key ~ '^[a-z_]{1,48}:[0-9a-z:-]{1,160}$'),
            CONSTRAINT ck_protocol_check_decision_hash CHECK (content_hash ~ '^[0-9a-f]{32}$')
        )
        """
    )
    op.execute("CREATE INDEX idx_protocol_check_decision_tenant ON protocol_check_decision (tenant_id)")
    op.execute("CREATE INDEX idx_protocol_check_decision_user ON protocol_check_decision (decided_by) WHERE decided_by IS NOT NULL")
    op.execute(
        """
        CREATE FUNCTION public.hocx_protocol_check_decision_tenant() RETURNS trigger
            LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp
            AS $$
            BEGIN
                -- Mandant immer aus dem Protokoll (unter RLS: fremdes Protokoll unsichtbar -> NULL -> Fehler)
                NEW.tenant_id := (SELECT p.tenant_id FROM public.protocol p WHERE p.id = NEW.protocol_id);
                RETURN NEW;
            END;
            $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_protocol_check_decision_tenant BEFORE INSERT OR UPDATE OF protocol_id, tenant_id "
        "ON public.protocol_check_decision FOR EACH ROW EXECUTE FUNCTION public.hocx_protocol_check_decision_tenant()"
    )
    op.execute(f"CREATE POLICY tenant_isolation ON public.protocol_check_decision FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.protocol_check_decision ENABLE ROW LEVEL SECURITY")

    op.execute(
        """
        CREATE TABLE close_check_rule_stat (
            day date NOT NULL,
            rule text NOT NULL,
            source text NOT NULL,
            outcome text NOT NULL,
            count bigint NOT NULL DEFAULT 0,
            PRIMARY KEY (day, rule, source, outcome),
            CONSTRAINT ck_close_check_rule_stat_rule CHECK (rule ~ '^[a-z_]{1,48}$'),
            CONSTRAINT ck_close_check_rule_stat_source CHECK (source IN ('local', 'ai', 'both')),
            CONSTRAINT ck_close_check_rule_stat_outcome CHECK (outcome IN ('shown', 'accepted', 'ignored', 'shadow')),
            CONSTRAINT ck_close_check_rule_stat_count CHECK (count >= 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_close_check_rule_stat_rule ON close_check_rule_stat (rule, day)")
    op.execute(
        """
        CREATE FUNCTION public.hocx_close_check_count(p_rules text[], p_source text, p_outcome text) RETURNS void
            LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
            AS $$
                INSERT INTO public.close_check_rule_stat AS s (day, rule, source, outcome, count)
                SELECT (now() AT TIME ZONE 'Europe/Zurich')::date, r, p_source, p_outcome, count(*)
                  FROM unnest(p_rules[1:500]) AS r
                 WHERE r ~ '^[a-z_]{1,48}$'
                 GROUP BY r
                ON CONFLICT (day, rule, source, outcome) DO UPDATE SET count = s.count + EXCLUDED.count
            $$
        """
    )
    # SECURITY DEFINER: nur die Laufzeitrolle darf zählen, und nur über diese Funktion
    op.execute("REVOKE ALL ON FUNCTION public.hocx_close_check_count(text[], text, text) FROM PUBLIC")
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_app') THEN "
        "GRANT EXECUTE ON FUNCTION public.hocx_close_check_count(text[], text, text) TO hocx_app; "
        "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.close_check_rule_stat FROM hocx_app; END IF; END $$"
    )

    op.execute(
        """
        CREATE TABLE close_check_rule_state (
            rule text PRIMARY KEY,
            mode text NOT NULL,
            mode_reason text NOT NULL,
            changed_at timestamptz NOT NULL DEFAULT now(),
            -- Zahlen der letzten Auswertung durch den Job (Fälle = übernommen + ignoriert)
            review_cases integer,
            review_ignored integer,
            reviewed_at timestamptz,
            CONSTRAINT ck_close_check_rule_state_rule CHECK (rule ~ '^[a-z_]{1,48}$'),
            CONSTRAINT ck_close_check_rule_state_mode CHECK (mode IN ('shadow', 'active', 'quiet', 'off')),
            CONSTRAINT ck_close_check_rule_state_reason CHECK (mode_reason IN ('auto', 'console'))
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS close_check_rule_state")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_close_check_count(text[], text, text)")
    op.execute("DROP TABLE IF EXISTS close_check_rule_stat")
    op.execute("DROP TABLE IF EXISTS protocol_check_decision")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_protocol_check_decision_tenant()")
