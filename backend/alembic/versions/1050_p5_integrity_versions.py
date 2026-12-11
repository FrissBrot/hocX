"""P5 (1.15): Datenmodell-Härtung, Plattform-Admin-Katalog und Versionsspalten.

- Album-Einträge (``photo_album_item.file_id``) zeigen nur noch auf vorhandene Dateien. Die Spalte
  verweist wahlweise auf ``stored_file.public_id`` oder ``submission_upload_file.public_id``, ein
  gewöhnlicher Fremdschlüssel geht deshalb nicht. Stattdessen wie ein Fremdschlüssel:
  verwaiste Einträge werden einmalig entfernt (kein Knopf), ein Trigger prüft beim Einfügen und
  Umhängen, dass die Datei existiert (sperrt sie FOR KEY SHARE wie eine FK-Prüfung), und das
  Löschen einer Datei entfernt ihre Album-Einträge (wie ON DELETE CASCADE).
- Höchstens ein Plan ist «empfohlen» (``plan.is_featured``): Bestand auf einen Plan bereinigt
  (kleinste Sortierung, dann Code), danach Ausschluss-Constraint (DEFERRABLE, damit Speichern und
  Katalog-Import die Markierung innerhalb einer Transaktion umhängen können).
- Datenbankfunktionen für Abgabebox und Fotoalben geben nichts mehr über fremde Organisationen preis:
  ``upload_path_referenced`` beantwortet nur noch Quarantäne-Pfade und nur für die Abgabebox,
  ``hocx_rls_album_owner`` liefert den Besitzer nur, wenn es die eigene Organisation ist (für die
  Policies gleichwertig). Einreichungen der Abgabebox dürfen nur auf Termine und Listeneinträge der
  Organisation des Links zeigen (WITH CHECK).
- Spalten für P3b (Entscheide E1, E12): ``agenda_item.origin`` (Herkunft eines Anliegens: vorab
  eingereicht oder im Editor erfasst; Bestand gilt als vorab eingereicht, also unverändertes
  Verhalten beim Löschen eines Protokolls), ``event.lock_version`` und
  ``finance_transaction.lock_version`` (Versionsprüfung bei gleichzeitigem Bearbeiten).

Revision ID: 1050_p5_integrity_versions
Revises: 1040_fines_switch
Create Date: 2026-12-11
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision = "1050_p5_integrity_versions"
down_revision = "1040_fines_switch"
branch_labels = None
depends_on = None

# Gleiche Bedingung wie 0133 (Einreichung gehört zu einer Abgabe des Links)
_ABGABEBOX_UPLOAD_SCOPE = "EXISTS (SELECT 1 FROM public.submission_assignment p WHERE p.id = submission_upload.assignment_id)"
# Ziel der Einreichung: Termin bzw. Listeneintrag muss für die Abgabebox sichtbar sein (RLS: Organisation des Links)
_ABGABEBOX_UPLOAD_TARGET = (
    "(submission_upload.event_id IS NULL OR EXISTS (SELECT 1 FROM public.event e WHERE e.id = submission_upload.event_id))"
    " AND (submission_upload.list_entry_id IS NULL"
    " OR EXISTS (SELECT 1 FROM public.list_entry le WHERE le.id = submission_upload.list_entry_id))"
)

_ALBUM_OWNER_OLD = """
    CREATE OR REPLACE FUNCTION public.hocx_rls_album_owner(p_album_id uuid) RETURNS bigint
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$ SELECT tenant_id FROM photo_album WHERE id = p_album_id $$
"""
# Nur die eigene Organisation: für «Besitzer = aktueller Mandant» in den Policies gleichwertig,
# beantwortet aber keine Frage nach fremden Alben mehr.
_ALBUM_OWNER_NEW = """
    CREATE OR REPLACE FUNCTION public.hocx_rls_album_owner(p_album_id uuid) RETURNS bigint
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$ SELECT a.tenant_id FROM public.photo_album a WHERE a.id = p_album_id AND a.tenant_id = public.hocx_rls_tenant() $$
"""

_UPLOAD_PATH_OLD = """
    CREATE OR REPLACE FUNCTION public.upload_path_referenced(p_path text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
      SELECT EXISTS(SELECT 1 FROM public.stored_file WHERE storage_path=p_path)
    $$
"""
# Nur für das Quarantäne-Aufräumen der Abgabebox (abgabebox-backend/app/storage.py): Pfade ausserhalb
# von quarantine/ sind nie «referenziert» im Sinne dieser Frage.
_UPLOAD_PATH_NEW = """
    CREATE OR REPLACE FUNCTION public.upload_path_referenced(p_path text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
      SELECT starts_with(p_path, 'quarantine/')
             AND EXISTS(SELECT 1 FROM public.stored_file WHERE storage_path = p_path)
    $$
"""

_ITEM_FILE_EXISTS = """
    CREATE FUNCTION public.hocx_album_item_file_exists() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
        IF TG_OP = 'UPDATE' AND NEW.file_id = OLD.file_id THEN
            RETURN NEW;
        END IF;
        -- Wie eine FK-Prüfung: die Datei sperren, damit ein paralleles Löschen wartet bzw. hier scheitert
        PERFORM 1 FROM public.stored_file WHERE public_id = NEW.file_id FOR KEY SHARE;
        IF NOT FOUND THEN
            PERFORM 1 FROM public.submission_upload_file WHERE public_id = NEW.file_id FOR KEY SHARE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'photo_album_item verweist auf keine vorhandene Datei'
                    USING ERRCODE = 'foreign_key_violation', CONSTRAINT = 'fk_photo_album_item_file';
            END IF;
        END IF;
        RETURN NEW;
    END
    $$
"""

_ITEM_DROP_FOR_DELETED = """
    CREATE FUNCTION public.hocx_album_item_drop_deleted_files() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
        DELETE FROM public.photo_album_item i USING deleted_files d WHERE i.file_id = d.public_id;
        RETURN NULL;
    END
    $$
"""

_FILE_TABLES = ("stored_file", "submission_upload_file")


def upgrade() -> None:
    # --- Album-Einträge nur auf vorhandene Dateien -------------------------------------------
    op.execute(
        "DELETE FROM public.photo_album_item i "
        "WHERE NOT EXISTS (SELECT 1 FROM public.stored_file sf WHERE sf.public_id = i.file_id) "
        "AND NOT EXISTS (SELECT 1 FROM public.submission_upload_file su WHERE su.public_id = i.file_id)"
    )
    op.execute(_ITEM_FILE_EXISTS)
    op.execute(_ITEM_DROP_FOR_DELETED)
    for signature in ("hocx_album_item_file_exists()", "hocx_album_item_drop_deleted_files()"):
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Signatur
    op.execute(
        "CREATE TRIGGER trg_photo_album_item_file_exists BEFORE INSERT OR UPDATE OF file_id ON public.photo_album_item "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_album_item_file_exists()"
    )
    for table in _FILE_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{table}_drop_album_items AFTER DELETE ON public.{table} "  # sql-ok: feste Tabellennamen
            "REFERENCING OLD TABLE AS deleted_files FOR EACH STATEMENT "
            "EXECUTE FUNCTION public.hocx_album_item_drop_deleted_files()"
        )

    # --- Höchstens ein empfohlener Plan ---------------------------------------------------------
    op.execute(
        "UPDATE public.plan SET is_featured = false WHERE is_featured AND code <> "
        "(SELECT code FROM public.plan WHERE is_featured ORDER BY sort_order, code LIMIT 1)"
    )
    op.execute(
        "ALTER TABLE public.plan ADD CONSTRAINT ex_plan_single_featured "
        "EXCLUDE USING btree (is_featured WITH =) WHERE (is_featured) DEFERRABLE INITIALLY IMMEDIATE"
    )

    # --- Keine Auskunft über fremde Organisationen aus Hilfsfunktionen -----------------------
    op.execute(_UPLOAD_PATH_NEW)
    op.execute("REVOKE EXECUTE ON FUNCTION public.upload_path_referenced(text) FROM hocx_app")
    op.execute(_ALBUM_OWNER_NEW)
    # Keine Policy der Abgabebox nutzt die Funktion
    op.execute("REVOKE EXECUTE ON FUNCTION public.hocx_rls_album_owner(uuid) FROM hocx_abgabebox")
    op.execute("DROP POLICY tenant_isolation_abgabebox ON public.submission_upload")
    op.execute(
        "CREATE POLICY tenant_isolation_abgabebox ON public.submission_upload FOR ALL TO hocx_abgabebox "
        f"USING ({_ABGABEBOX_UPLOAD_SCOPE}) WITH CHECK ({_ABGABEBOX_UPLOAD_SCOPE} AND {_ABGABEBOX_UPLOAD_TARGET})"  # sql-ok: feste Policy-Ausdrücke
    )

    # --- Spalten für P3b (E1, E12) -----------------------------------------------------------
    op.execute(
        "ALTER TABLE public.agenda_item ADD COLUMN origin text NOT NULL DEFAULT 'submitted' "
        "CONSTRAINT ck_agenda_item_origin CHECK (origin IN ('submitted', 'editor'))"
    )
    op.execute("ALTER TABLE public.event ADD COLUMN lock_version integer NOT NULL DEFAULT 1")
    op.execute("ALTER TABLE public.finance_transaction ADD COLUMN lock_version integer NOT NULL DEFAULT 1")


def downgrade() -> None:
    op.execute("ALTER TABLE public.finance_transaction DROP COLUMN lock_version")
    op.execute("ALTER TABLE public.event DROP COLUMN lock_version")
    op.execute("ALTER TABLE public.agenda_item DROP COLUMN origin")

    op.execute("DROP POLICY tenant_isolation_abgabebox ON public.submission_upload")
    op.execute(
        "CREATE POLICY tenant_isolation_abgabebox ON public.submission_upload FOR ALL TO hocx_abgabebox "
        f"USING ({_ABGABEBOX_UPLOAD_SCOPE}) WITH CHECK ({_ABGABEBOX_UPLOAD_SCOPE})"  # sql-ok: feste Policy-Ausdrücke
    )
    op.execute(_ALBUM_OWNER_OLD)
    op.execute("GRANT EXECUTE ON FUNCTION public.hocx_rls_album_owner(uuid) TO hocx_abgabebox")
    op.execute(_UPLOAD_PATH_OLD)
    op.execute("GRANT EXECUTE ON FUNCTION public.upload_path_referenced(text) TO hocx_app")

    op.execute("ALTER TABLE public.plan DROP CONSTRAINT ex_plan_single_featured")

    for table in _FILE_TABLES:
        op.execute(f"DROP TRIGGER trg_{table}_drop_album_items ON public.{table}")  # sql-ok: feste Tabellennamen
    op.execute("DROP TRIGGER trg_photo_album_item_file_exists ON public.photo_album_item")
    op.execute("DROP FUNCTION public.hocx_album_item_drop_deleted_files()")
    op.execute("DROP FUNCTION public.hocx_album_item_file_exists()")
