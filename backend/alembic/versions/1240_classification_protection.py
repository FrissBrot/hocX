"""Klassifizierung - Schutz vertraulich (hocX 1.16, Paket K8)

1. **Echtheitsprüfung ohne Angaben ab «vertraulich»** (Register K7-O1, Plan §3 «Dokumentprüfung»):
   ``document_registry.classification`` hält die Stufe beim Erzeugen fest (Backfill aus Export und
   Protokoll). Die View ``document_verification_public`` trägt neu ``confidential`` - Maximum aus
   dieser Stufe und der aktuellen Stufe von Export und Protokoll -, und beide Prüffunktionen
   (``verify_document``, ``verify_document_pages``) liefern dann nur «echt» bzw. die Zuordnung:
   kein Titel, Status, Datum, keine Version und kein Hinweis auf neuere Versionen. Die Abgabebox
   (Rolle ``hocx_abgabebox``) bekommt wie bisher nur EXECUTE.
2. **Eigene Stufe der Pendenzen-Busse** (``todo_fine.classification``): beim Erzeugen die Stufe der
   Pendenz (Trigger ``BEFORE INSERT``), beim Löschen der Pendenz deren letzte Stufe (Trigger
   ``BEFORE DELETE`` auf ``protocol_todo``; lässt sich das Protokoll dabei nicht mehr auflösen -
   Löschen des ganzen Protokolls -, gilt «vertraulich»). Backfill: Bussen mit Pendenz deren Stufe,
   ohne Pendenz «vertraulich» (wie bisher zur Laufzeit, fail-closed). So behält eine Busse ihre
   Stufe nach dem Löschen der Pendenz (K7, offener Punkt 3).
3. **RLS-Härtung Claude-Connector** (Plan 2.6, «Option Härtung»): RESTRICTIVE-Policy auf
   ``stored_file`` - die Rolle ``hocx_connector`` liest nur Dateien, deren eigene Stufe höchstens
   «intern» ist (die App-Filter ``stored_file_within``/``emit`` bleiben die eigentliche Regel; die
   Policy hält die Grenze bei einem vergessenen Filter). Bewusst NICHT auf Elterntabellen
   (Protokoll, Auftrag, Album, Export): die Filter prüfen dort «kein Zusammenhang über intern»
   (NOT EXISTS) - eine unsichtbare Elternzeile machte sie durchlässig statt strenger.

Revision ID: 1240_classification_protection
Revises: 1230_classified_search
Create Date: 2026-12-13
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "1240_classification_protection"
down_revision = "1230_classified_search"
branch_labels = None
depends_on = None

ABGABEBOX_ROLE = "hocx_abgabebox"
CONNECTOR_ROLE = "hocx_connector"
CONNECTOR_POLICY = "stored_file_classification_connector"
# Stufen (permissions/catalog.json): 1 intern, 2 vertraulich
INTERNAL, CONFIDENTIAL = 1, 2


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv, ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# ── 1. Echtheitsprüfung ─────────────────────────────────────────────────────────────────────

_CONFIDENTIAL_COLUMN = f"""
    (GREATEST(
        r.classification,
        COALESCE((SELECT GREATEST(e.classification, e.classification_min) FROM public.document_export e
                  WHERE e.public_id = r.public_id AND e.tenant_id = r.tenant_id), 0),
        COALESCE((SELECT GREATEST(p.classification, p.classification_min) FROM public.protocol p
                  WHERE p.public_id = r.source_public_id AND p.tenant_id = r.tenant_id), 0)
    ) >= {CONFIDENTIAL}) AS confidential"""

# Feld nur zeigen, wenn nicht vertraulich (sonst NULL)
_OPEN = "CASE WHEN NOT v.confidential THEN {col} END"

FUNCTION_DOCUMENT = """
CREATE FUNCTION public.verify_document(p_sha256 text)
RETURNS TABLE (
    document_id uuid,
    document_type text,
    title text,
    status_code text,
    version_label text,
    created_at timestamptz,
    is_superseded boolean,
    latest_version_label text,
    tenant_name text,
    tenant_public_id uuid,
    tenant_has_logo boolean,
    organization_verified boolean,
    import_unverified boolean,
    title_overridden boolean,
    verify_domain text,
    confidential boolean
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    -- Vertraulich (K8): nur «echt» und wer es ausgestellt hat - kein Titel, Status, Datum, keine Version
    SELECT v.document_id, v.document_type,
           {title}, {status}, {version}, {created}, {superseded}, {latest},
           v.tenant_name, v.tenant_public_id, v.tenant_has_logo, v.organization_verified,
           v.import_unverified, {overridden}, v.verify_domain, v.confidential
    FROM public.document_verification_public v
    WHERE p_sha256 ~ '^[0-9a-f]{{64}}$' AND v.sha256 = p_sha256
    LIMIT 1
$$
""".format(
    title=_OPEN.format(col="v.title"), status=_OPEN.format(col="v.status_code"), version=_OPEN.format(col="v.version_label"),
    created=_OPEN.format(col="v.created_at"), superseded=_OPEN.format(col="v.is_superseded"),
    latest=_OPEN.format(col="v.latest_version_label"), overridden=_OPEN.format(col="v.title_overridden"),
)

_SHOWN = "CASE WHEN v.tenant_name IS NOT NULL AND NOT v.confidential THEN {col} END"

FUNCTION_PAGES = """
CREATE FUNCTION public.verify_document_pages(p_document_id uuid, p_fingerprints text[])
RETURNS TABLE (
    document_id uuid,
    document_type text,
    title text,
    status_code text,
    version_label text,
    created_at timestamptz,
    is_superseded boolean,
    latest_version_label text,
    tenant_name text,
    tenant_public_id uuid,
    tenant_has_logo boolean,
    organization_verified boolean,
    import_unverified boolean,
    title_overridden boolean,
    verify_domain text,
    page_count integer,
    page_matches boolean[],
    confidential boolean
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    -- Wie 0185, zusätzlich vertraulich (K8): nur Zuordnung und Seitenvergleich
    SELECT v.document_id, v.document_type,
           {title}, {status}, {version}, {created}, {superseded}, {latest},
           v.tenant_name, v.tenant_public_id, v.tenant_has_logo, v.organization_verified,
           CASE WHEN v.tenant_name IS NOT NULL THEN v.import_unverified END,
           {overridden},
           v.verify_domain,
           cardinality(r.page_fingerprints),
           CASE WHEN r.page_fingerprints IS NOT NULL THEN ARRAY(
               SELECT COALESCE(r.page_fingerprints[i] = p_fingerprints[i], false)
               FROM generate_subscripts(r.page_fingerprints, 1) AS i
               ORDER BY i
           ) END,
           v.confidential
    FROM public.document_registry r
    JOIN public.document_verification_public v ON v.document_id = r.public_id
    WHERE r.public_id = p_document_id
      AND cardinality(COALESCE(p_fingerprints, ARRAY[]::text[])) <= 150
    LIMIT 1
$$
""".format(
    title=_SHOWN.format(col="v.title"), status=_SHOWN.format(col="v.status_code"), version=_SHOWN.format(col="v.version_label"),
    created=_SHOWN.format(col="v.created_at"), superseded=_SHOWN.format(col="v.is_superseded"),
    latest=_SHOWN.format(col="v.latest_version_label"), overridden=_SHOWN.format(col="v.title_overridden"),
)


def _grant() -> None:
    for signature in ("verify_document(text)", "verify_document_pages(uuid, text[])"):
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Bezeichner
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {ABGABEBOX_ROLE}")  # sql-ok: feste Bezeichner


def _upgrade_verify() -> None:
    m0126 = _load("0126_verify_domain.py")
    op.execute(
        "ALTER TABLE document_registry ADD COLUMN classification smallint NOT NULL DEFAULT 1 "
        "CONSTRAINT ck_document_registry_classification CHECK (classification BETWEEN 0 AND 2)"
    )
    # Backfill: Stufe von Export (gleiche Dokument-ID) und Protokoll, mindestens die bisherige
    op.execute("""
        UPDATE document_registry r SET classification = GREATEST(
            r.classification,
            COALESCE((SELECT GREATEST(e.classification, e.classification_min) FROM document_export e
                      WHERE e.public_id = r.public_id AND e.tenant_id = r.tenant_id), 0),
            COALESCE((SELECT GREATEST(p.classification, p.classification_min) FROM protocol p
                      WHERE p.public_id = r.source_public_id AND p.tenant_id = r.tenant_id), 0)
        )
        WHERE EXISTS (SELECT 1 FROM document_export e WHERE e.public_id = r.public_id
                      AND GREATEST(e.classification, e.classification_min) > r.classification)
           OR EXISTS (SELECT 1 FROM protocol p WHERE p.public_id = r.source_public_id AND p.tenant_id = r.tenant_id
                      AND GREATEST(p.classification, p.classification_min) > r.classification)
    """)
    op.execute("DROP FUNCTION public.verify_document_pages(uuid, text[])")
    op.execute("DROP FUNCTION public.verify_document(text)")
    # Spalte am Ende anhängen (CREATE OR REPLACE VIEW darf nur hinten erweitern)
    view = m0126.VIEW.rstrip()
    anchor = "FROM public.document_registry r\nJOIN public.tenant t ON t.id = r.tenant_id"
    if view.count(anchor) != 1:
        raise RuntimeError("View document_verification_public unerwartet")
    op.execute(view.replace(anchor, f",{_CONFIDENTIAL_COLUMN}\n{anchor}"))
    op.execute(FUNCTION_DOCUMENT)
    op.execute(FUNCTION_PAGES)
    _grant()


def _downgrade_verify() -> None:
    m0126 = _load("0126_verify_domain.py")
    m0185 = _load("0185_document_page_fingerprints.py")
    op.execute("DROP FUNCTION public.verify_document_pages(uuid, text[])")
    op.execute("DROP FUNCTION public.verify_document(text)")
    op.execute("DROP VIEW public.document_verification_public")
    op.execute(m0126.VIEW)
    op.execute("REVOKE ALL ON public.document_verification_public FROM PUBLIC")
    op.execute(m0126.FUNCTION)
    op.execute(m0185.FUNCTION)
    _grant()
    op.execute("ALTER TABLE document_registry DROP COLUMN classification")


# ── 2. Stufe der Pendenzen-Busse ─────────────────────────────────────────────────────────────

TODO_LEVEL_FUNCTION = f"""
CREATE FUNCTION public.hocx_todo_classification(p_block_id bigint, p_assignment_id bigint)
RETURNS smallint
LANGUAGE sql
STABLE
SET search_path = pg_catalog, public
AS $$
    -- Stufe einer Pendenz wie notification_classification.todo_levels: Maximum aus Protokoll (über
    -- Block/Element) und Abgabe-Auftrag, mindestens «intern». Lässt sich ein gesetzter Bezug nicht
    -- mehr auflösen (Protokoll wird gerade gelöscht), «vertraulich» (fail-closed).
    SELECT GREATEST(
        {INTERNAL}::smallint,
        CASE WHEN p_block_id IS NULL THEN {INTERNAL}::smallint ELSE COALESCE((
            SELECT GREATEST(p.classification, p.classification_min)::smallint
            FROM protocol_element_block b
            JOIN protocol_element e ON e.id = b.protocol_element_id
            JOIN protocol p ON p.id = e.protocol_id
            WHERE b.id = p_block_id), {CONFIDENTIAL}::smallint) END,
        CASE WHEN p_assignment_id IS NULL THEN {INTERNAL}::smallint ELSE COALESCE((
            SELECT GREATEST(a.classification, a.classification_min)::smallint
            FROM submission_assignment a WHERE a.id = p_assignment_id), {CONFIDENTIAL}::smallint) END
    )
$$
"""

FINE_INSERT_TRIGGER = """
CREATE FUNCTION public.hocx_todo_fine_classification() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_level smallint;
BEGIN
    IF NEW.protocol_todo_id IS NOT NULL THEN
        SELECT public.hocx_todo_classification(t.protocol_element_block_id, t.submission_assignment_id)
          INTO v_level FROM protocol_todo t WHERE t.id = NEW.protocol_todo_id;
        NEW.classification := GREATEST(NEW.classification, COALESCE(v_level, 2::smallint));
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER trg_todo_fine_classification BEFORE INSERT ON todo_fine
    FOR EACH ROW EXECUTE FUNCTION public.hocx_todo_fine_classification();
"""

TODO_DELETE_TRIGGER = """
CREATE FUNCTION public.hocx_protocol_todo_keep_fine_level() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_level smallint := public.hocx_todo_classification(OLD.protocol_element_block_id, OLD.submission_assignment_id);
BEGIN
    UPDATE todo_fine SET classification = v_level
    WHERE protocol_todo_id = OLD.id AND classification < v_level;
    RETURN OLD;
END
$$;
CREATE TRIGGER trg_protocol_todo_keep_fine_level BEFORE DELETE ON protocol_todo
    FOR EACH ROW EXECUTE FUNCTION public.hocx_protocol_todo_keep_fine_level();
"""


def _upgrade_fines() -> None:
    op.execute(
        "ALTER TABLE todo_fine ADD COLUMN classification smallint NOT NULL DEFAULT 1 "
        "CONSTRAINT ck_todo_fine_classification CHECK (classification BETWEEN 0 AND 2)"
    )
    op.execute(TODO_LEVEL_FUNCTION)
    # Backfill: mit Pendenz deren Stufe, ohne Pendenz «vertraulich» (wie bisher zur Laufzeit)
    op.execute(f"""
        UPDATE todo_fine f SET classification = COALESCE(
            (SELECT public.hocx_todo_classification(t.protocol_element_block_id, t.submission_assignment_id)
             FROM protocol_todo t WHERE t.id = f.protocol_todo_id),
            {CONFIDENTIAL})
        WHERE f.protocol_todo_id IS NULL
           OR EXISTS (SELECT 1 FROM protocol_todo t WHERE t.id = f.protocol_todo_id
                      AND public.hocx_todo_classification(t.protocol_element_block_id, t.submission_assignment_id) > {INTERNAL})
    """)  # sql-ok: feste Stufen-Konstanten
    op.execute(FINE_INSERT_TRIGGER)
    op.execute(TODO_DELETE_TRIGGER)


def _downgrade_fines() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_protocol_todo_keep_fine_level ON protocol_todo")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_protocol_todo_keep_fine_level()")
    op.execute("DROP TRIGGER IF EXISTS trg_todo_fine_classification ON todo_fine")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_todo_fine_classification()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_todo_classification(bigint, bigint)")
    op.execute("ALTER TABLE todo_fine DROP COLUMN classification")


# ── 3. RLS-Härtung Connector ─────────────────────────────────────────────────────────────────


def upgrade() -> None:
    _upgrade_verify()
    _upgrade_fines()
    op.execute(
        f"CREATE POLICY {CONNECTOR_POLICY} ON public.stored_file AS RESTRICTIVE FOR SELECT TO {CONNECTOR_ROLE} "  # sql-ok: feste Bezeichner
        f"USING (GREATEST(classification, classification_min) <= {INTERNAL})"
    )


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {CONNECTOR_POLICY} ON public.stored_file")  # sql-ok: feste Bezeichner
    _downgrade_fines()
    _downgrade_verify()
