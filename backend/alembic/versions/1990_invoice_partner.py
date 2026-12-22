"""Rechnung an Geschäftspartner (1.19 GP3)

Revision ID: 1990_invoice_partner
Revises: 1980_document_image_crop
Create Date: 2026-12-22

Bau-Prüfung ``release-1.19/geschaeftspartner-BAU-PRUEFUNG.md`` 2.1/2.5 (Migration 2, Teil Rechnung) und
``projekt-modul-BAU-PRUEFUNG.md`` (Entscheide 22.12.2026: Projekt-Spalten in denselben Guard-Umbau):

* ``invoice.partner_id`` - Empfänger ist ein Geschäftspartner (dritter Empfängerweg neben Mitglied und
  eingetippter Dritt-Adresse). Mandantengleicher FK auf ``business_partner (tenant_id, id)`` ohne
  Löschaktion (NO ACTION): ein Partner mit Rechnungen lässt sich nicht löschen, nur archivieren bzw.
  anonymisieren. NO ACTION statt RESTRICT, damit das Löschen eines ganzen Mandanten (Kaskade über
  ``tenant_id``) am Ende der Anweisung geprüft wird und nicht an der Reihenfolge scheitert.
* ``invoice.subject_user_id`` - «betrifft Mitglied» (z. B. das Kind, wenn Eltern zahlen; gesetzt ab GP4),
  mandantengleicher FK auf ``app_user``, ``ON DELETE SET NULL (subject_user_id)``. Nur zusammen mit
  ``partner_id`` (CHECK).
* ``invoice.dues_run_id`` - Beitragslauf, der die Rechnung ausgestellt hat (Rest C); mandantengleicher FK
  auf ``dues_run (tenant_id, id)`` (neuer UNIQUE ``uq_dues_run_tenant_id``). Kein Backfill (Qualitätsregel
  Finanzen 10: ausgestellte Rechnungen bleiben unverändert; die Verknüpfung bestehender Läufe steht
  weiterhin in ``dues_run_item.invoice_id``).
* ``invoice.project_id`` / ``invoice_line.project_id`` - Projekt-Modul (P3/P8). Die Tabelle ``project``
  gibt es in diesem Stand noch nicht: die Spalten kommen ohne FK, der mandantengleiche FK folgt mit P3.
  Kein Schreibweg setzt sie vorher.
* ``ck_invoice_one_recipient``: nie Mitglied und Geschäftspartner zugleich - genau ein Empfängerweg
  (Mitglied | Partner | Dritt-Adresse, wenn beide leer).
* ``hocx_invoice_guard`` (HX006): zusätzlich ``partner_id``, ``subject_user_id``, ``dues_run_id``,
  ``project_id`` nach dem Ausstellen eingefroren. Einzige neue Ausnahme: ``recipient_user_id`` bzw.
  ``subject_user_id`` darf auf NULL fallen, wenn die verknüpfte Person **nicht mehr existiert**
  (Fremdschlüssel-Aktion beim Löschen eines Mitglieds, ``pg_trigger_depth() > 1``) und die Rechnung erledigt
  ist (bezahlt, storniert, gutgeschrieben). Bisher liess der Guard das Löschen eines Mitglieds mit jeder
  ausgestellten Rechnung scheitern; offene sperren weiterhin; der Snapshot bleibt die rechtlich massgebliche
  Wahrheit und unverändert. Die Aufbewahrungs-Ausnahme aus 1790 bleibt.
* ``hocx_invoice_partner_check`` (HX003): eine Rechnung darf nur an einen nicht anonymisierten Partner
  gehen (Verteidigung in der Tiefe; der Dienst prüft zusätzlich «aktiv»).
* ``hocx_business_partner_member_deleted`` (BEFORE DELETE auf ``app_user``): ein Mitglieds-Partner MIT
  Rechnungen wird beim Löschen des Mitglieds nicht mehr per Kaskade gelöscht (das scheiterte sonst am
  FK der Rechnung), sondern anonymisiert (Verknüpfung zum Mitglied weg, Personendaten leer, archiviert,
  Verknüpfungen zu externen Quellen entfernt). Entwürfe an diesen Partner werden mit gelöscht (nur
  Personendaten, keine Buchung). Ohne ausgestellte Rechnungen bleibt die Kaskade. Das Audit schreibt der
  Löschpfad (``participant_service``) vorher.

Bestehende Rechnungen bleiben unverändert gültig (neue Spalten NULL, Snapshots/Beträge unberührt;
Deploy-Test vergleicht einen Hash über alle Rechnungen vorher/nachher). Neue Funktionen sind nicht für
PUBLIC ausführbar (REVOKE EXECUTE, Lehre #561).
"""

from __future__ import annotations

from alembic import op

revision = "1990_invoice_partner"
down_revision = "1980_document_image_crop"
branch_labels = None
depends_on = None

FUNCTIONS = ("hocx_invoice_partner_check()", "hocx_business_partner_member_deleted()")

# Unveränderlichkeit nach dem Ausstellen (HX006), Stand 1790 + GP3-Spalten + Ausnahme «Person gelöscht».
INVOICE_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;  -- Mandant wird gelöscht (Kaskade)
        END IF;
        IF OLD.status <> 'draft'
           AND COALESCE(current_setting('app.finance_retention_tenant', true), '') <> OLD.tenant_id::text THEN
            RAISE EXCEPTION 'invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
        RETURN OLD;
    END IF;
    -- UPDATE
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION 'invoice_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF OLD.status <> 'draft' THEN
        IF NEW.book_id IS DISTINCT FROM OLD.book_id
           OR NEW.number IS DISTINCT FROM OLD.number
           OR NEW.recipient_snapshot IS DISTINCT FROM OLD.recipient_snapshot
           OR NEW.creditor_snapshot IS DISTINCT FROM OLD.creditor_snapshot
           OR NEW.currency IS DISTINCT FROM OLD.currency
           OR NEW.total_rappen IS DISTINCT FROM OLD.total_rappen
           OR NEW.reference IS DISTINCT FROM OLD.reference
           OR NEW.reference_type IS DISTINCT FROM OLD.reference_type
           OR NEW.message IS DISTINCT FROM OLD.message
           OR NEW.issue_date IS DISTINCT FROM OLD.issue_date
           OR NEW.due_date IS DISTINCT FROM OLD.due_date
           OR NEW.event_id IS DISTINCT FROM OLD.event_id
           OR NEW.partner_id IS DISTINCT FROM OLD.partner_id
           OR NEW.dues_run_id IS DISTINCT FROM OLD.dues_run_id
           OR NEW.project_id IS DISTINCT FROM OLD.project_id THEN
            RAISE EXCEPTION 'invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
        -- Personenverweise: nur das Wegfallen nach dem Löschen der Person ist erlaubt - und nur aus der
        -- Fremdschlüssel-Aktion heraus (pg_trigger_depth > 1), nie per direktem UPDATE einer Sitzung, und
        -- nur für erledigte Rechnungen: eine offene Rechnung sperrt das Löschen der Person weiterhin.
        IF NEW.recipient_user_id IS DISTINCT FROM OLD.recipient_user_id
           AND NOT (NEW.recipient_user_id IS NULL AND pg_trigger_depth() > 1 AND OLD.status IN ('paid', 'cancelled', 'credited')
                    AND NOT EXISTS (SELECT 1 FROM app_user WHERE id = OLD.recipient_user_id)) THEN
            RAISE EXCEPTION 'invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
        IF NEW.subject_user_id IS DISTINCT FROM OLD.subject_user_id
           AND NOT (NEW.subject_user_id IS NULL AND pg_trigger_depth() > 1 AND OLD.status IN ('paid', 'cancelled', 'credited')
                    AND NOT EXISTS (SELECT 1 FROM app_user WHERE id = OLD.subject_user_id)) THEN
            RAISE EXCEPTION 'invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# Stand 1790 (für den Rückbau).
INVOICE_GUARD_1790 = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;  -- Mandant wird gelöscht (Kaskade)
        END IF;
        IF OLD.status <> 'draft'
           AND COALESCE(current_setting('app.finance_retention_tenant', true), '') <> OLD.tenant_id::text THEN
            RAISE EXCEPTION 'invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
        RETURN OLD;
    END IF;
    -- UPDATE
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION 'invoice_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF OLD.status <> 'draft' THEN
        IF NEW.book_id IS DISTINCT FROM OLD.book_id
           OR NEW.number IS DISTINCT FROM OLD.number
           OR NEW.recipient_snapshot IS DISTINCT FROM OLD.recipient_snapshot
           OR NEW.creditor_snapshot IS DISTINCT FROM OLD.creditor_snapshot
           OR NEW.currency IS DISTINCT FROM OLD.currency
           OR NEW.total_rappen IS DISTINCT FROM OLD.total_rappen
           OR NEW.reference IS DISTINCT FROM OLD.reference
           OR NEW.reference_type IS DISTINCT FROM OLD.reference_type
           OR NEW.message IS DISTINCT FROM OLD.message
           OR NEW.issue_date IS DISTINCT FROM OLD.issue_date
           OR NEW.due_date IS DISTINCT FROM OLD.due_date
           OR NEW.event_id IS DISTINCT FROM OLD.event_id
           OR NEW.recipient_user_id IS DISTINCT FROM OLD.recipient_user_id THEN
            RAISE EXCEPTION 'invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# Rechnung nur an einen nicht anonymisierten Partner (beim Setzen/Wechseln). Läuft im Kontext der
# schreibenden Sitzung (RLS): der Partner muss im selben Mandanten sichtbar sein - das sichert der
# zusammengesetzte FK ohnehin.
INVOICE_PARTNER_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_partner_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.partner_id IS NOT NULL
       AND (TG_OP = 'INSERT' OR NEW.partner_id IS DISTINCT FROM OLD.partner_id)
       AND EXISTS (SELECT 1 FROM business_partner p WHERE p.id = NEW.partner_id AND p.anonymized_at IS NOT NULL) THEN
        RAISE EXCEPTION 'invoice_partner_anonymized' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Mitglied wird gelöscht: sein Partner-Datensatz mit Rechnungen wird anonymisiert statt kaskadiert.
# Feldliste wie ck_business_partner_anonymized (1960): Personendaten, IBAN, Notiz leer, archiviert.
_OWN_FIELDS = ("name", "first_name", "last_name", "address_extra", "street", "building_number", "postal_code",
               "town", "country", "email", "language", "iban", "note")
_CLEAR = ", ".join(f"{field} = NULL" for field in _OWN_FIELDS)
MEMBER_DELETED = f"""
CREATE OR REPLACE FUNCTION public.hocx_business_partner_member_deleted() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
        RETURN OLD;  -- Mandant wird gelöscht (Kaskade)
    END IF;
    -- Entwürfe an diesen Partner tragen nur Personendaten, keine Buchung: mit dem Mitglied löschen.
    DELETE FROM invoice i
     USING business_partner p
     WHERE i.partner_id = p.id AND i.status = 'draft' AND p.tenant_id = OLD.tenant_id AND p.member_user_id = OLD.id;
    DELETE FROM business_partner_external_link l
     USING business_partner p
     WHERE l.partner_id = p.id AND p.tenant_id = OLD.tenant_id AND p.member_user_id = OLD.id
       AND EXISTS (SELECT 1 FROM invoice i WHERE i.tenant_id = p.tenant_id AND i.partner_id = p.id);
    UPDATE business_partner p
       SET member_user_id = NULL, {_CLEAR},
           status = 'archived', archived_at = COALESCE(p.archived_at, now()), anonymized_at = now(),
           lock_version = p.lock_version + 1
     WHERE p.tenant_id = OLD.tenant_id AND p.member_user_id = OLD.id
       AND EXISTS (SELECT 1 FROM invoice i WHERE i.tenant_id = p.tenant_id AND i.partner_id = p.id);
    RETURN OLD;
END
$$
"""


def _columns() -> None:
    op.execute("ALTER TABLE public.invoice ADD COLUMN partner_id bigint")
    op.execute("ALTER TABLE public.invoice ADD COLUMN subject_user_id bigint")
    op.execute("ALTER TABLE public.invoice ADD COLUMN dues_run_id bigint")
    op.execute("ALTER TABLE public.invoice ADD COLUMN project_id bigint")
    op.execute("ALTER TABLE public.invoice_line ADD COLUMN project_id bigint")
    op.execute("ALTER TABLE public.dues_run ADD CONSTRAINT uq_dues_run_tenant_id UNIQUE (tenant_id, id)")
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT fk_invoice_partner FOREIGN KEY (tenant_id, partner_id) "
        "REFERENCES public.business_partner (tenant_id, id)"
    )
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT fk_invoice_subject_user FOREIGN KEY (tenant_id, subject_user_id) "
        "REFERENCES public.app_user (tenant_id, id) ON DELETE SET NULL (subject_user_id)"
    )
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT fk_invoice_dues_run FOREIGN KEY (tenant_id, dues_run_id) "
        "REFERENCES public.dues_run (tenant_id, id)"
    )
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_one_recipient "
        "CHECK (recipient_user_id IS NULL OR partner_id IS NULL)"
    )
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_subject_with_partner "
        "CHECK (subject_user_id IS NULL OR partner_id IS NOT NULL)"
    )
    op.execute("CREATE INDEX idx_invoice_partner ON public.invoice (tenant_id, partner_id) WHERE partner_id IS NOT NULL")
    op.execute("CREATE INDEX idx_invoice_subject_user ON public.invoice (tenant_id, subject_user_id) WHERE subject_user_id IS NOT NULL")
    op.execute("CREATE INDEX idx_invoice_dues_run ON public.invoice (tenant_id, dues_run_id) WHERE dues_run_id IS NOT NULL")
    op.execute("CREATE INDEX idx_invoice_project ON public.invoice (tenant_id, project_id) WHERE project_id IS NOT NULL")
    op.execute("CREATE INDEX idx_invoice_line_project ON public.invoice_line (tenant_id, project_id) WHERE project_id IS NOT NULL")


def _triggers() -> None:
    op.execute(INVOICE_GUARD)
    op.execute(INVOICE_PARTNER_CHECK)
    op.execute(
        "CREATE TRIGGER trg_invoice_partner_check BEFORE INSERT OR UPDATE OF partner_id ON public.invoice "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_partner_check()"
    )
    op.execute(MEMBER_DELETED)
    op.execute(
        "CREATE TRIGGER trg_business_partner_member_deleted BEFORE DELETE ON public.app_user "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_business_partner_member_deleted()"
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion: Constraints sofort prüfen.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _columns()
    _triggers()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP TRIGGER IF EXISTS trg_business_partner_member_deleted ON public.app_user")
    op.execute("DROP TRIGGER IF EXISTS trg_invoice_partner_check ON public.invoice")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute(INVOICE_GUARD_1790)
    op.execute("DROP INDEX IF EXISTS public.idx_invoice_line_project")
    for index in ("idx_invoice_project", "idx_invoice_dues_run", "idx_invoice_subject_user", "idx_invoice_partner"):
        op.execute(f"DROP INDEX IF EXISTS public.{index}")  # sql-ok: feste Indexnamen
    for constraint in ("ck_invoice_subject_with_partner", "ck_invoice_one_recipient", "fk_invoice_dues_run",
                       "fk_invoice_subject_user", "fk_invoice_partner"):
        op.execute(f"ALTER TABLE public.invoice DROP CONSTRAINT IF EXISTS {constraint}")  # sql-ok: feste Namen
    op.execute("ALTER TABLE public.dues_run DROP CONSTRAINT IF EXISTS uq_dues_run_tenant_id")
    op.execute("ALTER TABLE public.invoice_line DROP COLUMN IF EXISTS project_id")
    for column in ("project_id", "dues_run_id", "subject_user_id", "partner_id"):
        op.execute(f"ALTER TABLE public.invoice DROP COLUMN IF EXISTS {column}")  # sql-ok: feste Spaltennamen
