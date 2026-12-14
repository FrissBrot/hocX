"""Veröffentlichung folgt dem Zusammenhang (hocX 1.17, K9-O1)

Plan ``release-1.17/termin-matrix-k9o1-PRUEFUNG.md`` §3, Entscheide 14.12.2026: Durchsetzung in der
Datenbank (sofort) plus nächtlicher Prüf-Job (``publication_consistency``). Der Trigger
``hocx_publication_guard`` (Migration 1250) schaut nur auf die eigene Zeile; neu zieht die Datenbank
auch über Zusammenhänge zurück, mit Audit-Eintrag (``automatic``/``trigger``):

1. **Bild/Datei steigt** über «öffentlich» (``stored_file``, AFTER UPDATE der Stufe): abgeschlossene,
   veröffentlichte Protokolle, die das Bild enthalten, werden zurückgezogen
   (``protocol.unpublished``, Grund ``image_level``). Offene Protokolle bleiben wie bisher dem
   Statuswechsel überlassen (``publication.withdraw_for_content``) - sonst zöge schon der Upload
   eines internen Bildes still zurück.
2. **Bild kommt in ein Protokoll** (``protocol_image``, AFTER INSERT/UPDATE): liegt das Bild über
   «öffentlich», wird das abgeschlossene, veröffentlichte Protokoll zurückgezogen; liegt das
   Protokoll über «öffentlich», verliert ein veröffentlichtes Bild seine Veröffentlichung.
3. **Datei folgt Zusammenhang** - steigt ein Protokoll, ein Abgabe-Auftrag oder ein Dokument-Export
   über «öffentlich», verlieren veröffentlichte Dateien darin ``published_at``/``published_by``
   (``file.unpublished``, Grund ``context_level``): Protokollbilder, Ablage-Dateien und Exporte des
   Protokolls, Abgabe-Dateien und Abgabe-Alben des Auftrags, die Datei des Exports. Ein späteres
   Senken veröffentlicht nie still wieder.
4. **Album steigt** über «intern» (K5-Album-Standard: ab «vertraulich» gilt die Stufe für die Bilder):
   veröffentlichte Bilder im Album werden zurückgezogen. «Intern» ist die Vorgabe der automatischen
   Alben und kein Zusammenhang, der eine einzeln veröffentlichte Datei verbirgt. Ebenso, wenn ein
   veröffentlichtes Bild in ein Album über «intern» kommt (``photo_album_item``).

Alle Funktionen: SECURITY DEFINER mit festem ``search_path`` (Abgabebox und Foto-Worker schreiben
``stored_file`` mit Spaltenrechten, die ``protocol``/``audit_log`` nicht umfassen), jede Änderung
nur im Mandanten der auslösenden Zeile, nichts wird zurückgemeldet (kein Existenz-Orakel). Keine
Rekursion: die Trigger feuern nur auf Spalten der Stufe bzw. der Verknüpfung, das Zurückziehen
schreibt nur ``published_*``. Bestand: keine Datenänderung (den Bestand prüft der Job).

Revision ID: 1430_publication_context_guard
Revises: 1350_document_language_merge
Create Date: 2026-12-14
"""

from alembic import op

revision = "1430_publication_context_guard"
down_revision = "1350_document_language_merge"
branch_labels = None
depends_on = None

# Stufen (permissions/catalog.json): 0 öffentlich, 1 intern; Protokollstatus wie FINAL_PROTOCOL_STATUS
PUBLIC, INTERNAL = 0, 1
FINAL_STATUS = "abgeschlossen"

WITHDRAW_PROTOCOLS = f"""
CREATE FUNCTION public.hocx_publication_withdraw_protocols(p_tenant bigint, p_protocols bigint[], p_reason text)
RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
BEGIN
    -- Nur abgeschlossene Protokolle (offene prüft der Statuswechsel), nur im Mandanten
    WITH withdrawn AS (
        UPDATE public.protocol p SET published_at = NULL, published_by = NULL
        WHERE p.tenant_id = p_tenant AND p.id = ANY(p_protocols)
          AND p.published_at IS NOT NULL AND p.status = '{FINAL_STATUS}'
        RETURNING p.id, p.public_id
    )
    INSERT INTO public.audit_log (tenant_id, action, entity_type, entity_id, details_json)
    SELECT p_tenant, 'protocol.unpublished', 'protocol', w.id,
           jsonb_build_object('reason', p_reason, 'automatic', true, 'trigger', true, 'ref', w.public_id::text)
    FROM withdrawn w;
END
$$
"""

WITHDRAW_FILES = """
CREATE FUNCTION public.hocx_publication_withdraw_files(p_tenant bigint, p_files bigint[], p_context text)
RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
BEGIN
    WITH withdrawn AS (
        UPDATE public.stored_file f SET published_at = NULL, published_by = NULL
        WHERE f.tenant_id = p_tenant AND f.id = ANY(p_files) AND f.published_at IS NOT NULL
        RETURNING f.id, f.public_id
    )
    INSERT INTO public.audit_log (tenant_id, action, entity_type, entity_id, details_json)
    SELECT p_tenant, 'file.unpublished', 'stored_file', w.id,
           jsonb_build_object('reason', 'context_level', 'context', p_context, 'automatic', true, 'trigger', true,
                              'ref', w.public_id::text)
    FROM withdrawn w;
END
$$
"""

# Protokolle, die eine Datei als Bild enthalten
_PROTOCOLS_OF_FILE = """
    SELECT e.protocol_id FROM public.protocol_image i
    JOIN public.protocol_element_block b ON b.id = i.protocol_element_block_id
    JOIN public.protocol_element e ON e.id = b.protocol_element_id
    WHERE i.stored_file_id = {file}
"""

ON_STORED_FILE = f"""
CREATE FUNCTION public.hocx_publication_context_file() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    PERFORM public.hocx_publication_withdraw_protocols(
        NEW.tenant_id, ARRAY({_PROTOCOLS_OF_FILE.format(file="NEW.id")}), 'image_level');
    RETURN NULL;
END
$$
"""

ON_PROTOCOL_IMAGE = f"""
CREATE FUNCTION public.hocx_publication_context_image() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_protocol record;
    v_file record;
BEGIN
    SELECT p.id, p.tenant_id, GREATEST(p.classification, p.classification_min) AS level INTO v_protocol
    FROM public.protocol_element_block b
    JOIN public.protocol_element e ON e.id = b.protocol_element_id
    JOIN public.protocol p ON p.id = e.protocol_id
    WHERE b.id = NEW.protocol_element_block_id;
    SELECT f.id, f.tenant_id, GREATEST(f.classification, f.classification_min) AS level INTO v_file
    FROM public.stored_file f WHERE f.id = NEW.stored_file_id;
    IF v_protocol.id IS NULL OR v_file.id IS NULL OR v_protocol.tenant_id <> v_file.tenant_id THEN
        RETURN NULL;
    END IF;
    IF v_file.level > {PUBLIC} THEN
        PERFORM public.hocx_publication_withdraw_protocols(v_protocol.tenant_id, ARRAY[v_protocol.id], 'image_level');
    END IF;
    IF v_protocol.level > {PUBLIC} THEN
        PERFORM public.hocx_publication_withdraw_files(v_file.tenant_id, ARRAY[v_file.id], 'protocol');
    END IF;
    RETURN NULL;
END
$$
"""

ON_PROTOCOL = """
CREATE FUNCTION public.hocx_publication_context_protocol() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    -- Bilder, Ablage-Dateien (Dokument des Protokolls) und Export-Dateien des Protokolls
    PERFORM public.hocx_publication_withdraw_files(NEW.tenant_id, ARRAY(
        SELECT i.stored_file_id FROM public.protocol_image i
        JOIN public.protocol_element_block b ON b.id = i.protocol_element_block_id
        JOIN public.protocol_element e ON e.id = b.protocol_element_id
        WHERE e.protocol_id = NEW.id
        UNION
        SELECT df.stored_file_id FROM public.document d
        JOIN public.document_version v ON v.document_id = d.id
        JOIN public.document_file df ON df.document_version_id = v.id
        WHERE d.protocol_id = NEW.id AND d.tenant_id = NEW.tenant_id
        UNION
        SELECT x.stored_file_id FROM public.document_export x
        WHERE x.protocol_id = NEW.id AND x.tenant_id = NEW.tenant_id AND x.stored_file_id IS NOT NULL
    ), 'protocol');
    RETURN NULL;
END
$$
"""

ON_ASSIGNMENT = """
CREATE FUNCTION public.hocx_publication_context_assignment() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    PERFORM public.hocx_publication_withdraw_files(NEW.tenant_id, ARRAY(
        SELECT uf.stored_file_id FROM public.submission_upload_file uf
        JOIN public.submission_upload u ON u.id = uf.upload_id
        WHERE u.assignment_id = NEW.id
    ), 'submission_assignment');
    -- Abgabe-Alben folgen ihrem Auftrag (entity_id bleibt leer: Album-ID ist eine UUID)
    WITH withdrawn AS (
        UPDATE public.photo_album a SET published_at = NULL, published_by = NULL
        WHERE a.tenant_id = NEW.tenant_id AND a.submission_assignment_id = NEW.id AND a.published_at IS NOT NULL
        RETURNING a.id
    )
    INSERT INTO public.audit_log (tenant_id, action, entity_type, details_json)
    SELECT NEW.tenant_id, 'album.unpublished', 'photo_album',
           jsonb_build_object('reason', 'context_level', 'context', 'submission_assignment', 'automatic', true,
                              'trigger', true, 'ref', w.id::text)
    FROM withdrawn w;
    RETURN NULL;
END
$$
"""

ON_EXPORT = """
CREATE FUNCTION public.hocx_publication_context_export() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF NEW.stored_file_id IS NOT NULL THEN
        PERFORM public.hocx_publication_withdraw_files(NEW.tenant_id, ARRAY[NEW.stored_file_id], 'export');
    END IF;
    RETURN NULL;
END
$$
"""

ON_ALBUM = """
CREATE FUNCTION public.hocx_publication_context_album() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    -- Album-Einträge zeigen auf stored_file.public_id oder submission_upload_file.public_id;
    -- nur Dateien des Album-Mandanten (Partner-Fotos geteilter Alben bleiben unberührt)
    PERFORM public.hocx_publication_withdraw_files(NEW.tenant_id, ARRAY(
        SELECT f.id FROM public.photo_album_item it
        JOIN public.stored_file f ON f.public_id = it.file_id
        WHERE it.album_id = NEW.id AND f.tenant_id = NEW.tenant_id
        UNION
        SELECT uf.stored_file_id FROM public.photo_album_item it
        JOIN public.submission_upload_file uf ON uf.public_id = it.file_id
        WHERE it.album_id = NEW.id
    ), 'album');
    RETURN NULL;
END
$$
"""

ON_ALBUM_ITEM = f"""
CREATE FUNCTION public.hocx_publication_context_album_item() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_album record;
BEGIN
    SELECT a.id, a.tenant_id INTO v_album FROM public.photo_album a
    WHERE a.id = NEW.album_id AND GREATEST(a.classification, a.classification_min) > {INTERNAL};
    IF v_album.id IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM public.hocx_publication_withdraw_files(v_album.tenant_id, ARRAY(
        SELECT f.id FROM public.stored_file f WHERE f.public_id = NEW.file_id AND f.tenant_id = v_album.tenant_id
        UNION
        SELECT uf.stored_file_id FROM public.submission_upload_file uf WHERE uf.public_id = NEW.file_id
    ), 'album');
    RETURN NULL;
END
$$
"""

_RISES = (
    "GREATEST(NEW.classification, NEW.classification_min) > {floor} "
    "AND GREATEST(NEW.classification, NEW.classification_min) > GREATEST(OLD.classification, OLD.classification_min)"
)

# (Trigger, Tabelle, Ereignis, WHEN, Funktion)
TRIGGERS = (
    ("trg_stored_file_publication_context", "stored_file", "UPDATE OF classification, classification_min",
     _RISES.format(floor=PUBLIC), "hocx_publication_context_file"),
    ("trg_protocol_image_publication_context", "protocol_image", "INSERT OR UPDATE OF stored_file_id, protocol_element_block_id",
     None, "hocx_publication_context_image"),
    ("trg_protocol_publication_context", "protocol", "UPDATE OF classification, classification_min",
     _RISES.format(floor=PUBLIC), "hocx_publication_context_protocol"),
    ("trg_submission_assignment_publication_context", "submission_assignment", "UPDATE OF classification, classification_min",
     _RISES.format(floor=PUBLIC), "hocx_publication_context_assignment"),
    ("trg_document_export_publication_context", "document_export", "UPDATE OF classification, classification_min",
     _RISES.format(floor=PUBLIC), "hocx_publication_context_export"),
    ("trg_photo_album_publication_context", "photo_album", "UPDATE OF classification, classification_min",
     _RISES.format(floor=INTERNAL), "hocx_publication_context_album"),
    ("trg_photo_album_item_publication_context", "photo_album_item", "INSERT OR UPDATE OF album_id, file_id",
     None, "hocx_publication_context_album_item"),
)

FUNCTIONS = (
    ("hocx_publication_withdraw_protocols(bigint, bigint[], text)", WITHDRAW_PROTOCOLS),
    ("hocx_publication_withdraw_files(bigint, bigint[], text)", WITHDRAW_FILES),
    ("hocx_publication_context_file()", ON_STORED_FILE),
    ("hocx_publication_context_image()", ON_PROTOCOL_IMAGE),
    ("hocx_publication_context_protocol()", ON_PROTOCOL),
    ("hocx_publication_context_assignment()", ON_ASSIGNMENT),
    ("hocx_publication_context_export()", ON_EXPORT),
    ("hocx_publication_context_album()", ON_ALBUM),
    ("hocx_publication_context_album_item()", ON_ALBUM_ITEM),
)


def upgrade() -> None:
    for signature, body in FUNCTIONS:
        op.execute(body)
        # Nur über die Trigger (Eigentümerrolle); keine Rolle ruft die Funktionen direkt auf
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Bezeichner
    for name, table, events, when, function in TRIGGERS:
        condition = f" WHEN ({when})" if when else ""
        op.execute(
            f"CREATE TRIGGER {name} AFTER {events} ON public.{table} FOR EACH ROW{condition} "  # sql-ok: feste Bezeichner
            f"EXECUTE FUNCTION public.{function}()"
        )


def downgrade() -> None:
    for name, table, _events, _when, _function in TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON public.{table}")  # sql-ok: feste Bezeichner
    for signature, _body in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Bezeichner
