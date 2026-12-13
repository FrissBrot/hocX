"""Klassifizierung - Veröffentlichen (CMS-Schnittstelle, hocX 1.16, Paket K9)

Plan ``2026-12-10-klassifizierung-lesekreise-PRUEFUNG.md`` §2.3/§7: ``published_at``/``published_by``
sind der bewusste Schritt «veröffentlichen» und zugleich die ganze Schnittstelle für ein späteres
hocX CMS (Kanal ``public`` in ``services/content_access.py``: Stufe 0 UND veröffentlicht).

1. Spalten ``published_at timestamptz`` und ``published_by bigint`` (app_user, ON DELETE SET NULL)
   auf den Inhaltsarten mit eigener Stufe: ``protocol``, ``stored_file``, ``event``, ``photo_album``,
   ``submission_assignment``. Nicht auf ``template`` (Standardstufe, eine Einstellung) und
   ``document_export`` (veröffentlicht wird seine Datei, ``stored_file``).
2. Trigger ``hocx_publication_guard`` (BEFORE INSERT/UPDATE): liegt die wirksame Stufe
   (``GREATEST(classification, classification_min)``) über «öffentlich», sind ``published_at`` und
   ``published_by`` leer. Hochstufen - auch über die Mindeststufe aus dem Inhalt - zieht also immer
   zurück; ein späteres Senken veröffentlicht nie still wieder.
3. Teilindizes für die künftigen Listen des CMS (``tenant_id, published_at``) und für das Löschen
   von Konten (``published_by``), beide nur über veröffentlichte Zeilen (anfangs leer).

Bestand: nichts ist veröffentlicht (alle Spalten NULL). RLS: die Tabellen haben ihre Policies schon;
Spaltenrechte der Rollen mit Spaltenliste (Abgabebox, Foto-Worker) bekommen die neuen Spalten nicht.

Revision ID: 1250_classification_publish
Revises: 1300_track_changes_default_off
Create Date: 2026-12-13
"""

from alembic import op

revision = "1250_classification_publish"
down_revision = "1300_track_changes_default_off"
branch_labels = None
depends_on = None

PUBLISHABLE_TABLES = ("protocol", "stored_file", "event", "photo_album", "submission_assignment")

GUARD_FUNCTION = """
CREATE FUNCTION public.hocx_publication_guard() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
BEGIN
    -- Veröffentlicht nur bei wirksamer Stufe «öffentlich» (0); sonst zurückziehen (fail-closed)
    IF NEW.published_at IS NOT NULL OR NEW.published_by IS NOT NULL THEN
        IF GREATEST(NEW.classification, NEW.classification_min) > 0 OR NEW.published_at IS NULL THEN
            NEW.published_at := NULL;
            NEW.published_by := NULL;
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    for table in PUBLISHABLE_TABLES:
        op.execute(
            f"ALTER TABLE public.{table} "  # sql-ok: feste Tabellennamen
            "ADD COLUMN published_at timestamptz, "
            "ADD COLUMN published_by bigint REFERENCES public.app_user(id) ON DELETE SET NULL"
        )
    op.execute(GUARD_FUNCTION)
    op.execute("REVOKE ALL ON FUNCTION public.hocx_publication_guard() FROM PUBLIC")
    for table in PUBLISHABLE_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{table}_publication_guard "  # sql-ok: feste Tabellennamen
            "BEFORE INSERT OR UPDATE OF classification, classification_min, published_at, published_by "
            f"ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.hocx_publication_guard()"
        )
        op.execute(
            f"CREATE INDEX idx_{table}_published ON public.{table} (tenant_id, published_at) "  # sql-ok: feste Tabellennamen
            "WHERE published_at IS NOT NULL"
        )
        op.execute(
            f"CREATE INDEX idx_{table}_published_by ON public.{table} (published_by) "  # sql-ok: feste Tabellennamen
            "WHERE published_by IS NOT NULL"
        )


def downgrade() -> None:
    for table in PUBLISHABLE_TABLES:
        op.execute(f"DROP TRIGGER trg_{table}_publication_guard ON public.{table}")  # sql-ok: feste Tabellennamen
    op.execute("DROP FUNCTION public.hocx_publication_guard()")
    for table in PUBLISHABLE_TABLES:
        op.execute(f"DROP INDEX public.idx_{table}_published_by")  # sql-ok: feste Tabellennamen
        op.execute(f"DROP INDEX public.idx_{table}_published")  # sql-ok: feste Tabellennamen
        op.execute(f"ALTER TABLE public.{table} DROP COLUMN published_by, DROP COLUMN published_at")  # sql-ok: feste Tabellennamen
