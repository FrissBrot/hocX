"""Trigramm-Index für die Teilwortsuche in Dateitexten (hocX 1.19, EN-03)

Teilwörter («weekend» in «Arbeitsweekend») suchten bisher alle Wörter des tsvector je Text ab
(globale Suche, ``unnest(search_vector)``) bzw. falteten jeden Text bei jeder Suche neu (Werkzeug
``file_text_search`` des Connectors/Assistenten, ``hocx_search_fold(plain_text) LIKE``) - beides ohne
Index. Neu:

- ``public.hocx_search_fold_imm(text)``: dieselbe Faltung wie ``hocx_search_fold`` (0204: ``lower`` +
  ``unaccent`` mit fest benanntem Wörterbuch ``public.unaccent``), als IMMUTABLE deklariert, damit sie
  in einem Index-Ausdruck stehen darf. ``hocx_search_fold`` bleibt STABLE (Trigger, Suchdokumente).
  Ändert sich das unaccent-Wörterbuch (Postgres-Update mit neuen Regeln), muss der Index neu gebaut
  werden (``REINDEX INDEX idx_document_extraction_text_trgm``) - wie bei jedem Ausdrucksindex über unaccent.
- GIN-Trigramm-Index ``idx_document_extraction_text_trgm`` auf ``hocx_search_fold_imm(plain_text)``
  (pg_trgm seit 0204). Er trägt ``LIKE '%teil%'`` ab drei Zeichen; ``hocx_document_text_hits``
  (unten) nutzt genau diesen Ausdruck. Kein zweites Feld mit einer Kopie des Texts.
- ``public.hocx_document_text_hits(...)`` (SECURITY DEFINER, fester ``search_path``): liefert nur
  ``stored_file.id`` der Text-Treffer (tsquery und/oder LIKE-Gruppen) im übergebenen Mandanten, neueste
  zuerst. Grund: unter RLS darf Postgres nicht-LEAKPROOF-Bedingungen (``@@``, ``LIKE``) nicht vor die
  Policy ziehen und nutzt dann weder den GIN- (1960) noch den Trigramm-Index (EXPLAIN als ``hocx_app``,
  ``hocx_connector``, ``hocx_assistant``: Seq Scan über alle Texte). Die Funktion gibt keine Inhalte
  zurück, nur IDs aus dem Mandanten, an den die Session gebunden ist (``hocx_rls_tenant()``; ungebunden
  = nichts); Rechte, Stufen und Kanal-Grenzen prüft der Aufrufer danach unter RLS
  (``StoredFileRepository.visible_file_ids``, Einzelprüfung). EXECUTE nur für ``hocx_app``,
  ``hocx_connector``, ``hocx_assistant``.

Kein ``CONCURRENTLY``: das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion
(alembic/env.py), ``CREATE INDEX CONCURRENTLY`` geht dort nicht. Dauer: der Index liest jeden Text
einmal (Grössenordnung wie der Bestand an extrahiertem Text, bei Vereinen meist Sekunden); während des
Baus warten Schreibzugriffe auf ``document_extraction`` (Dokument-Worker), Lesen geht weiter.
Daten ändert die Migration nicht; Mandantentrennung/RLS unverändert (Index auf bestehender Tabelle).

Revision ID: 2070_document_text_trigram
Revises: 2060_invoice_vat_followup
Create Date: 2026-12-23
"""

from alembic import op

revision = "2070_document_text_trigram"
down_revision = "2060_invoice_vat_followup"
branch_labels = None
depends_on = None

INDEX = "idx_document_extraction_text_trgm"
HITS_SIGNATURE = "public.hocx_document_text_hits(bigint, tsquery, text[], integer[], integer)"
CALLERS = ("hocx_app", "hocx_connector", "hocx_assistant")

# Höchstens so viele Muster und Treffer je Aufruf (app.services.document_text_search: MAX_TERMS x
# MAX_VARIANTS, Connector-Wörter; MATCH_CAP)
HITS_SQL = r"""
CREATE OR REPLACE FUNCTION public.hocx_document_text_hits(
    p_tenant_id bigint, p_tsquery tsquery, p_patterns text[], p_groups integer[], p_limit integer
) RETURNS SETOF bigint
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $fn$
DECLARE
    v_scope bigint := public.hocx_rls_tenant();
    v_count integer := coalesce(cardinality(p_patterns), 0);
    v_cond text := '';
    v_parts text;
    v_group integer;
    i integer;
BEGIN
    -- Nur der Mandant, an den die Session gebunden ist (ungebunden: -1 = nichts; Systemkontext: NULL)
    IF p_tenant_id IS NULL OR (v_scope IS NOT NULL AND v_scope <> p_tenant_id) THEN
        RETURN;
    END IF;
    IF p_limit IS NULL OR p_limit < 1 OR p_limit > 50000 THEN
        RAISE EXCEPTION 'hocx_document_text_hits: invalid limit';
    END IF;
    IF v_count > 40 OR v_count <> coalesce(cardinality(p_groups), 0) THEN
        RAISE EXCEPTION 'hocx_document_text_hits: invalid patterns';
    END IF;
    IF p_tsquery IS NULL AND v_count = 0 THEN
        RETURN;
    END IF;
    IF p_tsquery IS NOT NULL THEN
        v_cond := ' AND de.search_vector @@ $2';
    END IF;
    -- Je Gruppe eine der Schreibweisen (ODER), alle Gruppen (UND); im Text stehen nur Positionen
    -- ($3[i]), die Muster selbst bleiben gebunden
    FOR v_group IN SELECT DISTINCT g FROM unnest(p_groups) AS g WHERE g IS NOT NULL ORDER BY 1 LOOP
        v_parts := NULL;
        FOR i IN 1..v_count LOOP
            IF p_groups[i] = v_group THEN
                v_parts := concat_ws(' OR ', v_parts, format('public.hocx_search_fold_imm(de.plain_text) LIKE $3[%s]', i));
            END IF;
        END LOOP;
        v_cond := v_cond || ' AND (' || v_parts || ')';
    END LOOP;
    IF v_count > 0 THEN
        v_cond := v_cond || ' AND de.plain_text IS NOT NULL';
    END IF;
    RETURN QUERY EXECUTE
        'SELECT sf.id FROM public.document_extraction de '
        'JOIN public.document_file df ON df.document_version_id = de.document_version_id AND df.role = ''original'' '
        'JOIN public.document d ON d.current_version_id = df.document_version_id '
        'JOIN public.stored_file sf ON sf.id = df.stored_file_id '
        'WHERE d.tenant_id = $1 AND sf.tenant_id = $1 AND d.source_kind = ''upload'' '
        'AND sf.scan_status = ''clean'' AND sf.deleted_at IS NULL'
        || v_cond || ' ORDER BY sf.created_at DESC, sf.id DESC LIMIT $4'
        USING p_tenant_id, p_tsquery, p_patterns, p_limit;
END
$fn$
"""


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_search_fold_imm(p text) RETURNS text
            LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog, public
            AS $$ SELECT lower(public.unaccent('public.unaccent'::regdictionary, coalesce(p, ''))) $$
        """
    )
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDEX} ON public.document_extraction "  # sql-ok: fester Indexname aus dieser Migration
        "USING gin (public.hocx_search_fold_imm(plain_text) public.gin_trgm_ops) WHERE plain_text IS NOT NULL"
    )
    op.execute(HITS_SQL)
    # SECURITY DEFINER nie für PUBLIC (SECURITY-RULES 2.4), nur für die Laufzeitrollen der Suche
    op.execute(f"REVOKE ALL ON FUNCTION {HITS_SIGNATURE} FROM PUBLIC")  # sql-ok: feste Signatur
    for role in CALLERS:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "  # sql-ok: feste Rollennamen
            f"GRANT EXECUTE ON FUNCTION {HITS_SIGNATURE} TO {role}; END IF; END $$"
        )


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {HITS_SIGNATURE}")  # sql-ok: feste Signatur
    op.execute(f"DROP INDEX IF EXISTS public.{INDEX}")  # sql-ok: fester Indexname aus dieser Migration
    op.execute("DROP FUNCTION IF EXISTS public.hocx_search_fold_imm(text)")
