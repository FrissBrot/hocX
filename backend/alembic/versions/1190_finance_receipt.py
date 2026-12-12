"""Belegablage an Buchungen (1.16)

Einfache Belegablage ohne OCR (Entscheid 12.12.2026): eine oder mehrere Dateien (Quittung als PDF
oder Bild) hängen an einer Buchung. Die Datei selbst ist eine gewöhnliche ``stored_file`` aus der
gemeinsamen Upload-Pipeline (Grössenlimit, Magic-Bytes, ClamAV, Kontingent); diese Migration legt
nur die Verknüpfung an und gibt den Dateien einen eigenen Kontext.

- ``finance_receipt`` (``tenant_id`` NOT NULL, RLS ``tenant_isolation``): Buchung, Datei, wer und
  wann. Löschen der Buchung (bzw. des Kontos, des Mandanten) entfernt die Verknüpfung per Kaskade;
  die Datei räumt die Anwendung im selben Schritt ab (``FileEraser``), sonst der Job
  ``orphaned_file_cleanup``. Eine Datei hängt an höchstens einer Buchung (UNIQUE ``stored_file_id``).
- Mandant passt immer: Trigger ``trg_finance_receipt_tenant`` prüft, dass Buchung (über ihr Konto)
  und Datei zum Mandanten der Zeile gehören (Buchungen haben keine eigene ``tenant_id``).
- Dateikontext ``finanzen`` (``stored_file.context_type``, 0189): ``hocx_file_context`` kennt die
  Verknüpfung mit höchster Priorität, der Trigger auf ``finance_receipt`` setzt ihn beim Anlegen.
  Belege erscheinen dadurch nie in Ablage, Fotos oder Kontext-Freigaben; gelesen werden sie nur
  über die Kasse (``finances.read``, ``access_service``).
- Der Claude-Connector bekommt keine Rechte (Finanzen liegen ausserhalb seiner Allowlist).

Später (gespeicherter Finanzplan F1 «Kategorien/Belege/Budget»): die Belegtabelle wird dort
erweitert (z. B. Belegnummer, OCR-Felder), nicht ersetzt.

Bestand: keine Daten; der Kontext bestehender Dateien ändert sich nicht.

Revision ID: 1190_finance_receipt
Revises: 1180_abgabebox_classification
Create Date: 2026-12-12
"""

from alembic import op

revision = "1190_finance_receipt"
down_revision = "1180_abgabebox_classification"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# hocx_file_context wie 0189, zusätzlich mit Priorität 0 der Beleg einer Buchung
CONTEXT_FUNCTION = """
CREATE OR REPLACE FUNCTION public.hocx_file_context(p_file bigint, OUT context_type text, OUT context_id bigint)
LANGUAGE sql STABLE
SET search_path = public, pg_temp
AS $$
    SELECT c.t, c.i FROM (
        SELECT 0 AS prio, 'finanzen'::text AS t, r.transaction_id AS i
          FROM finance_receipt r
         WHERE r.stored_file_id = p_file
        UNION ALL
        SELECT 1, 'abgabe', u.assignment_id
          FROM submission_upload_file f JOIN submission_upload u ON u.id = f.upload_id
         WHERE f.stored_file_id = p_file
        UNION ALL
        SELECT 1, 'abgabe', g.submission_assignment_id FROM gallery_image g
         WHERE g.stored_file_id = p_file AND g.submission_assignment_id IS NOT NULL
        UNION ALL
        SELECT 2, 'protokoll', e.protocol_id
          FROM protocol_image pi
          JOIN protocol_element_block b ON b.id = pi.protocol_element_block_id
          JOIN protocol_element e ON e.id = b.protocol_element_id
         WHERE pi.stored_file_id = p_file
        UNION ALL
        SELECT 2, 'protokoll', d.protocol_id FROM document_export d
         WHERE d.stored_file_id = p_file AND d.protocol_id IS NOT NULL
        UNION ALL
        SELECT 2, 'protokoll', w.protocol_id FROM word_import_document w
         WHERE w.stored_file_id = p_file AND w.protocol_id IS NOT NULL
        UNION ALL
        SELECT 3, 'album', NULL::bigint FROM gallery_image g
         WHERE g.stored_file_id = p_file OR g.live_video_stored_file_id = p_file
        UNION ALL
        SELECT 4, 'ablage', NULL::bigint
    ) c
    ORDER BY c.prio, c.i NULLS LAST
    LIMIT 1
$$
"""

# Stand 0189 (für den Rückbau)
CONTEXT_FUNCTION_0189 = CONTEXT_FUNCTION.replace(
    """        SELECT 0 AS prio, 'finanzen'::text AS t, r.transaction_id AS i
          FROM finance_receipt r
         WHERE r.stored_file_id = p_file
        UNION ALL
        SELECT 1, 'abgabe', u.assignment_id
""",
    """        SELECT 1 AS prio, 'abgabe'::text AS t, u.assignment_id AS i
""",
)

TENANT_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_receipt_tenant() RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
    -- Buchung (über ihr Konto) und Datei gehören zum Mandanten der Zeile; RLS des Schreibenden gilt
    -- (SECURITY INVOKER): eine fremde Zeile ist unsichtbar und scheitert hier ebenfalls.
    IF NOT EXISTS (
        SELECT 1 FROM finance_transaction t JOIN finance_account a ON a.id = t.account_id
         WHERE t.id = NEW.transaction_id AND a.tenant_id = NEW.tenant_id
    ) OR NOT EXISTS (
        SELECT 1 FROM stored_file s WHERE s.id = NEW.stored_file_id AND s.tenant_id = NEW.tenant_id
    ) THEN
        RAISE EXCEPTION 'finance_receipt: Buchung und Datei müssen zum Mandanten gehören'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE finance_receipt (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            transaction_id bigint NOT NULL REFERENCES finance_transaction(id) ON DELETE CASCADE,
            stored_file_id bigint NOT NULL REFERENCES stored_file(id) ON DELETE CASCADE,
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_finance_receipt_public_id UNIQUE (public_id),
            CONSTRAINT uq_finance_receipt_stored_file UNIQUE (stored_file_id)
        )
        """
    )
    op.execute("CREATE INDEX idx_finance_receipt_transaction ON finance_receipt (transaction_id, created_at)")
    op.execute("CREATE INDEX idx_finance_receipt_tenant ON finance_receipt (tenant_id)")
    op.execute("CREATE INDEX idx_finance_receipt_created_by ON finance_receipt (created_by) WHERE created_by IS NOT NULL")
    op.execute(f"CREATE POLICY tenant_isolation ON public.finance_receipt FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.finance_receipt ENABLE ROW LEVEL SECURITY")
    op.execute(TENANT_GUARD)
    op.execute(
        "CREATE TRIGGER trg_finance_receipt_tenant BEFORE INSERT OR UPDATE OF tenant_id, transaction_id, stored_file_id "
        "ON public.finance_receipt FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_receipt_tenant()"
    )

    # Dateikontext «finanzen» (0189): Prüfung erweitern, Funktion ersetzen, Trigger auf der Verknüpfung
    op.execute("ALTER TABLE public.stored_file DROP CONSTRAINT ck_stored_file_context_type")
    op.execute(
        "ALTER TABLE public.stored_file ADD CONSTRAINT ck_stored_file_context_type "
        "CHECK (context_type IN ('protokoll', 'abgabe', 'album', 'ablage', 'finanzen')) NOT VALID"
    )
    op.execute("ALTER TABLE public.stored_file VALIDATE CONSTRAINT ck_stored_file_context_type")
    op.execute(CONTEXT_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_finance_receipt_file_context AFTER INSERT OR UPDATE OF stored_file_id, transaction_id "
        "ON public.finance_receipt FOR EACH ROW EXECUTE FUNCTION public.hocx_refresh_file_context('stored_file_id', NULL)"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_finance_receipt_file_context ON public.finance_receipt")
    op.execute(CONTEXT_FUNCTION_0189)
    # Dateien, die nur Beleg waren, fallen auf ihren übrigen Kontext zurück (meist «ablage»)
    op.execute(
        "UPDATE public.stored_file s SET context_type = c.context_type, context_id = c.context_id "
        "FROM public.stored_file s2 CROSS JOIN LATERAL public.hocx_file_context(s2.id) c "
        "WHERE s.id = s2.id AND s2.context_type = 'finanzen'"
    )
    op.execute("ALTER TABLE public.stored_file DROP CONSTRAINT ck_stored_file_context_type")
    op.execute(
        "ALTER TABLE public.stored_file ADD CONSTRAINT ck_stored_file_context_type "
        "CHECK (context_type IN ('protokoll', 'abgabe', 'album', 'ablage'))"
    )
    op.execute("DROP TABLE IF EXISTS public.finance_receipt")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_receipt_tenant()")
