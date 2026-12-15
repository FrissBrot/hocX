"""Word-Import entfernen (hocX 1.17, Nutzerentscheid 15.12.2026)

Der Word-Import-Assistent für Alt-Protokolle (Warteschlange, Lernprofile, Analyse-Zwischenstände)
ist entfernt; ein Neubau folgt später. Diese Migration räumt die Daten auf, die nur ihm dienten:

- **Originaldateien bleiben erhalten.** Jede Datei, auf die ``word_import_document`` zeigt, wird ein
  Dokument der Ablage (eine ``gallery_image``-Zeile ohne Bezug, wie ein Upload auf der Seite
  «Dateien»), bekommt den Tag «Word-Import» und mindestens die Stufe «vertraulich» (2). Begründung:
  ohne Verweis wären die Dateien unsichtbar, blieben aber im Speicher und in Backups (der Job
  ``orphaned_file_cleanup`` sieht sie nicht als verwaist, weil ihr Dokument sie hält). Löschen wäre
  bei noch nicht importierten Dokumenten Datenverlust. «Vertraulich», weil die Dateien bisher an den
  Lesezugriff ihres Protokolls gebunden waren (Lesekreis, Stufe) bzw. nur Schreibenden in der
  Warteschlange erschienen; als Ablage-Dokument gälte sonst ``files.read`` und die Standardquelle
  des Claude-Connectors/Assistenten. Ab «vertraulich» sehen sie nur Personen mit dieser Clearance
  (mit MFA-Nachweis); Connector, Assistent, Partner und Links nie. Bewusste Restausweitung: Originale
  von Protokollen mit Lesekreis sehen danach alle mit ``files.read`` und dieser Clearance, nicht nur
  der Lesekreis (Anzahl als NOTICE im Deploy-Log). Herabstufen geht über den
  bestehenden Weg (Begründung, Step-up, Audit). Dieselbe Stufe erhalten die erzeugten Fassungen
  (PDF-Ansicht, Vorschau) ihres Dokuments.
- **Gelöscht:** ``word_import_document`` (Warteschlange und Analyse-Zwischenstände),
  ``word_import_profile`` (Lernprofile), ``word_import_suggestion_outcome`` (Lernsignale) und
  ``tenant.last_word_import_template_id``. Bereits importierte Protokolle sind normale Protokolle
  und bleiben unverändert (nur ihr Hinweis «Importiert aus …» entfällt).
- **Funktionen ohne Word-Import:** Dateikontext (``hocx_file_context``, Stand 1190), Suchtext der
  Fotos/Dateien (``hocx_photo_search_refresh``, Stand 1230) und Trigger auf ``protocol`` (Stand 1230)
  lesen ``word_import_document`` nicht mehr. Kontext und Suchtext der übernommenen Dateien werden neu
  berechnet.
- **Claude-Verbindungen:** die Dateiquelle ``word_import`` entfällt aus ``claude_connection.config``.
  Bleibt danach keine Quelle übrig, wird der Bereich «Dateien» der Verbindung entfernt (leere Quellen
  hiessen sonst «Standardquellen» - das wäre eine Erweiterung).

Upload-Verlauf: der Kanal ``word_import`` bleibt in ``upload_job`` erlaubt (alte Einträge).

Rückbau: stellt Tabellen, Spalte, Policies, Rechte, Trigger und Funktionen wieder her (leer). Die
Daten der gelöschten Tabellen kommen nicht zurück; die übernommenen Ablage-Dokumente bleiben.

Revision ID: 1650_remove_word_import
Revises: 1520_list_profile
Create Date: 2026-12-15
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "1650_remove_word_import"
down_revision = "1520_list_profile"
branch_labels = None
depends_on = None

TAG = "Word-Import"
CONFIDENTIAL = 2
TABLES = ("word_import_suggestion_outcome", "word_import_profile", "word_import_document")
SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv bzw. stehen in der Kette davor)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise RuntimeError(f"Funktion unerwartet: Anker fehlt oder mehrfach ({old[:60]})")
    return source.replace(old, new)


# --- Funktionen: Stand mit bzw. ohne Word-Import -------------------------------------------------

_CONTEXT_BRANCH = """        SELECT 2, 'protokoll', w.protocol_id FROM word_import_document w
         WHERE w.stored_file_id = p_file AND w.protocol_id IS NOT NULL
        UNION ALL
"""


def _context_sql(*, with_word_import: bool) -> str:
    sql = _load("1190_finance_receipt.py").CONTEXT_FUNCTION
    return sql if with_word_import else _replace_once(sql, _CONTEXT_BRANCH, "")


_SEARCH_LATERAL_START = "              LEFT JOIN LATERAL (\n                  SELECT w.display_name AS txt"
_SEARCH_COLUMNS = (("wi.txt, ", ""), ("wi.origin, ", ""), ("wi.d_from, ", ""), ("wi.d_to, ", ""))


def _search_refresh_sql(*, with_word_import: bool) -> str:
    sql = _load("1230_classified_search.py")._refresh_sql(restricted=True)
    if with_word_import:
        return sql
    start = sql.index(_SEARCH_LATERAL_START)
    end = sql.index(") wi ON true\n", start) + len(") wi ON true\n")
    if sql.count(_SEARCH_LATERAL_START) != 1:
        raise RuntimeError("Suchfunktion unerwartet: Word-Import-Abschnitt fehlt oder mehrfach")
    sql = sql[:start] + sql[end:]
    for old, new in _SEARCH_COLUMNS:
        sql = _replace_once(sql, old, new)
    if "word_import" in sql or "wi." in sql:
        raise RuntimeError("Suchfunktion enthält noch den Word-Import")
    return sql


_PROTOCOL_TRIGGER_WORD = " UNION SELECT w.stored_file_id FROM changed c JOIN word_import_document w ON w.protocol_id = c.id"


def _protocol_trigger_sql(*, with_word_import: bool) -> str:
    sql = _load("1230_classified_search.py")._trigger_sql("protocol", with_level=True)
    return sql if with_word_import else _replace_once(sql, _PROTOCOL_TRIGGER_WORD, "")


# --- Daten: Originaldateien übernehmen, Verbindungen bereinigen ---------------------------------

# Alle Dateien, auf die der Word-Import zeigt (mandantengleich, wie die Anwendung sie anlegte)
_ADOPTED = """
    SELECT DISTINCT w.stored_file_id
      FROM word_import_document w
      JOIN stored_file s ON s.id = w.stored_file_id AND s.tenant_id = w.tenant_id
"""

_ADOPT_STATEMENTS = (
    # Ablage-Eintrag ohne Bezug (wie POST /files/document-uploads); vorhandene Einträge bleiben
    f"""
    INSERT INTO gallery_image (tenant_id, stored_file_id, created_by, created_at)
    SELECT DISTINCT ON (w.stored_file_id) w.tenant_id, w.stored_file_id, w.created_by, s.created_at
      FROM word_import_document w
      JOIN stored_file s ON s.id = w.stored_file_id AND s.tenant_id = w.tenant_id
     WHERE NOT EXISTS (SELECT 1 FROM gallery_image g WHERE g.stored_file_id = w.stored_file_id)
     ORDER BY w.stored_file_id, w.id
    """,
    # Tag «Word-Import» (eigene Tags bleiben)
    f"""
    UPDATE stored_file s
       SET tags = s.tags || '["{TAG}"]'::jsonb
     WHERE s.id IN ({_ADOPTED})
       AND NOT (s.tags ? '{TAG}')
    """,
    # Mindestens «vertraulich»: Original und die erzeugten Fassungen seines Dokuments
    f"""
    UPDATE stored_file s
       SET classification = {CONFIDENTIAL}
     WHERE s.classification < {CONFIDENTIAL}
       AND (s.id IN ({_ADOPTED})
            OR s.id IN (SELECT f2.stored_file_id
                          FROM document_file f1
                          JOIN document_version v1 ON v1.id = f1.document_version_id
                          JOIN document_version v2 ON v2.document_id = v1.document_id
                          JOIN document_file f2 ON f2.document_version_id = v2.id
                         WHERE f1.role = 'original' AND f1.stored_file_id IN ({_ADOPTED})))
    """,
)

# Kontext und Suchtext aller übernommenen Dateien neu (auch solcher, die schon eine Ablage-Zeile hatten)
_REFRESH_ADOPTED = (
    f"""
    UPDATE stored_file s
       SET context_type = c.context_type, context_id = c.context_id
      FROM (SELECT x.stored_file_id AS id FROM ({_ADOPTED}) x) a
      CROSS JOIN LATERAL public.hocx_file_context(a.id) c
     WHERE s.id = a.id
       AND (s.context_type IS DISTINCT FROM c.context_type OR s.context_id IS DISTINCT FROM c.context_id)
    """,
    f"SELECT public.hocx_photo_search_refresh(ARRAY({_ADOPTED}))",
)

_SOURCES = "config -> 'files' -> 'sources'"
_REMAINING = f"(SELECT COALESCE(jsonb_agg(x), '[]'::jsonb) FROM jsonb_array_elements({_SOURCES}) x WHERE x <> '\"word_import\"'::jsonb)"
_CONNECTION_STATEMENTS = (
    # Nur «word_import» gewählt: Bereich «Dateien» entfernen (leer hiesse Standardquellen)
    f"""
    UPDATE claude_connection
       SET config = config - 'files'
     WHERE jsonb_typeof({_SOURCES}) = 'array'
       AND {_SOURCES} ? 'word_import'
       AND jsonb_array_length({_REMAINING}) = 0
    """,
    f"""
    UPDATE claude_connection
       SET config = jsonb_set(config, '{{files,sources}}', {_REMAINING})
     WHERE jsonb_typeof({_SOURCES}) = 'array'
       AND {_SOURCES} ? 'word_import'
    """,
)


# Originale von Protokollen mit Lesekreis: bisher nur für den Lesekreis lesbar, jetzt für alle mit
# files.read und Clearance «vertraulich» (Security-Review 1.17, niedrig). Anzahl im Deploy-Log.
_READING_CIRCLE_NOTICE = """
DO $$
DECLARE n bigint;
BEGIN
    SELECT count(DISTINCT w.stored_file_id) INTO n
      FROM word_import_document w JOIN protocol p ON p.id = w.protocol_id
     WHERE p.reading_circle_id IS NOT NULL;
    IF n > 0 THEN
        RAISE NOTICE '1650_remove_word_import: % Word-Original(e) zu Protokollen mit Lesekreis jetzt vertrauliche Ablage-Dokumente', n;
    END IF;
END $$
"""


def upgrade() -> None:
    op.execute(_READING_CIRCLE_NOTICE)  # sql-ok: feste SQL ohne Werte
    op.execute(_context_sql(with_word_import=False))
    op.execute(_search_refresh_sql(with_word_import=False))
    op.execute(_protocol_trigger_sql(with_word_import=False))
    for statement in _ADOPT_STATEMENTS:
        op.execute(statement)  # sql-ok: feste SQL ohne Werte
    for statement in _REFRESH_ADOPTED:
        op.execute(statement)  # sql-ok: feste SQL ohne Werte
    for statement in _CONNECTION_STATEMENTS:
        op.execute(statement)  # sql-ok: feste SQL ohne Werte
    for table in TABLES:
        op.execute(f"DROP TABLE public.{table}")  # sql-ok: feste Tabellennamen
    op.execute("DROP FUNCTION IF EXISTS public.hocx_photo_search_touch_word_import_document()")
    op.execute("ALTER TABLE public.tenant DROP COLUMN last_word_import_template_id")


# --- Rückbau: Schema wie vor 1650 (leer) ---------------------------------------------------------

_CREATE_TABLES = (
    """
    CREATE TABLE public.word_import_document (
        id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        tenant_id bigint NOT NULL REFERENCES public.tenant(id) ON DELETE CASCADE,
        template_id bigint NOT NULL REFERENCES public.template(id) ON DELETE RESTRICT,
        stored_file_id bigint NOT NULL REFERENCES public.stored_file(id) ON DELETE RESTRICT,
        original_filename text NOT NULL,
        display_name text NOT NULL,
        protocol_date date,
        status text DEFAULT 'eingelesen'::text NOT NULL,
        analysis_snapshot_json jsonb DEFAULT '{}'::jsonb NOT NULL,
        protocol_id bigint REFERENCES public.protocol(id) ON DELETE SET NULL,
        created_by bigint REFERENCES public.app_user(id) ON DELETE SET NULL,
        imported_by bigint REFERENCES public.app_user(id) ON DELETE SET NULL,
        imported_at timestamp with time zone,
        created_at timestamp with time zone DEFAULT now() NOT NULL,
        updated_at timestamp with time zone DEFAULT now() NOT NULL,
        review_draft_json jsonb DEFAULT '{}'::jsonb NOT NULL,
        public_id uuid DEFAULT public.uuidv7() NOT NULL,
        CONSTRAINT uq_word_import_document_public_id UNIQUE (public_id),
        CONSTRAINT ck_word_import_document_status CHECK (status = ANY (ARRAY['eingelesen'::text, 'importiert'::text]))
    )
    """,
    """
    CREATE TABLE public.word_import_profile (
        id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        tenant_id bigint NOT NULL REFERENCES public.tenant(id) ON DELETE CASCADE,
        template_id bigint REFERENCES public.template(id) ON DELETE SET NULL,
        mapping_config_json jsonb DEFAULT '{}'::jsonb NOT NULL,
        created_at timestamp with time zone DEFAULT now() NOT NULL,
        updated_at timestamp with time zone DEFAULT now() NOT NULL,
        public_id uuid DEFAULT public.uuidv7() NOT NULL,
        CONSTRAINT uq_word_import_profile_public_id UNIQUE (public_id),
        CONSTRAINT uq_word_import_profile_tenant_template UNIQUE (tenant_id, template_id)
    )
    """,
    """
    CREATE TABLE public.word_import_suggestion_outcome (
        id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        tenant_id bigint NOT NULL REFERENCES public.tenant(id) ON DELETE CASCADE,
        template_id bigint REFERENCES public.template(id) ON DELETE SET NULL,
        signal_type text NOT NULL,
        suggested_score double precision NOT NULL,
        was_accepted boolean NOT NULL,
        created_at timestamp with time zone DEFAULT now() NOT NULL,
        public_id uuid DEFAULT public.uuidv7() NOT NULL,
        CONSTRAINT uq_word_import_suggestion_outcome_public_id UNIQUE (public_id)
    )
    """,
)
_INDEXES = (
    "CREATE INDEX idx_word_import_document_created_by ON public.word_import_document (created_by)",
    "CREATE INDEX idx_word_import_document_imported_by ON public.word_import_document (imported_by)",
    "CREATE INDEX idx_word_import_document_protocol ON public.word_import_document (protocol_id)",
    "CREATE INDEX idx_word_import_document_stored_file ON public.word_import_document (stored_file_id)",
    "CREATE INDEX idx_word_import_document_template ON public.word_import_document (template_id)",
    "CREATE INDEX idx_word_import_document_tenant_template_status ON public.word_import_document (tenant_id, template_id, status)",
    "CREATE INDEX idx_word_import_profile_template ON public.word_import_profile (template_id)",
    "CREATE INDEX idx_word_import_profile_tenant ON public.word_import_profile (tenant_id)",
    "CREATE INDEX idx_word_import_suggestion_outcome_lookup ON public.word_import_suggestion_outcome (tenant_id, template_id, signal_type)",
    "CREATE INDEX idx_word_import_suggestion_outcome_template ON public.word_import_suggestion_outcome (template_id)",
)


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def downgrade() -> None:
    op.execute(
        "ALTER TABLE public.tenant ADD COLUMN last_word_import_template_id bigint "
        "CONSTRAINT fk_tenant_last_word_import_template_id REFERENCES public.template(id) ON DELETE SET NULL"
    )
    op.execute("CREATE INDEX idx_tenant_last_word_import_template ON public.tenant (last_word_import_template_id)")
    for statement in _CREATE_TABLES:
        op.execute(statement)  # sql-ok: feste DDL
    for statement in _INDEXES:
        op.execute(statement)  # sql-ok: feste DDL
    for table in TABLES:
        # RLS wie 0132 (tenant_isolation), Rechte wie die Basis (hocx_app)
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname
        op.execute(_if_role("hocx_app", f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.{table} TO hocx_app"))
        op.execute(_if_role("hocx_app", f"GRANT SELECT, USAGE ON SEQUENCE public.{table}_id_seq TO hocx_app"))
    # Claude-Connector las die Warteschlange (0371)
    op.execute(_if_role("hocx_connector", "GRANT SELECT ON TABLE public.word_import_document TO hocx_connector"))

    # Dateikontext (0189): Trigger auf der Verknüpfung
    op.execute(
        "CREATE TRIGGER trg_word_import_document_file_context AFTER INSERT OR UPDATE OF stored_file_id, protocol_id "
        "ON public.word_import_document FOR EACH ROW EXECUTE FUNCTION public.hocx_refresh_file_context('stored_file_id', NULL)"
    )
    op.execute(_context_sql(with_word_import=True))

    # Suchtext (0204/1230): Funktion, Trigger auf der Tabelle und auf protocol
    m0204 = _load("0204_photo_search.py")
    events = m0204.TRIGGERS["word_import_document"]
    op.execute(_search_refresh_sql(with_word_import=True))
    op.execute(m0204._trigger_function_sql("word_import_document", events))
    op.execute("REVOKE ALL ON FUNCTION public.hocx_photo_search_touch_word_import_document() FROM PUBLIC")
    for event in events:
        op.execute(
            f"CREATE TRIGGER {m0204._trigger_name('word_import_document', event)} AFTER {event} ON public.word_import_document "  # sql-ok: feste Bezeichner
            f"{m0204._REFERENCING[event]} FOR EACH STATEMENT EXECUTE FUNCTION public.hocx_photo_search_touch_word_import_document()"
        )
    op.execute(_protocol_trigger_sql(with_word_import=True))
