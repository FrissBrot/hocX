"""Zahler-Zuordnung und Beitragslauf-Routing (1.19 GP4)

Revision ID: 2020_partner_payer_link
Revises: 2010_time_tracking
Create Date: 2026-12-22

Bau-Prüfung ``release-1.19/geschaeftspartner-BAU-PRUEFUNG.md`` 2.1/2.5 (Migration 2, Teil Zahler) und
Entscheide 22.12.2026 (E1 c, E3 a, E4 a, Fristen):

* ``partner_payer_link`` - wer für ein Mitglied zahlt (z. B. Eltern für ihr Kind). ``tenant_id`` NOT NULL,
  RLS ``tenant_isolation``, REVOKE für Connector, Assistent, Abgabebox und Foto-Dienst (die Zuordnung
  Kind ↔ Zahler geht nie an eine KI). Mandantengleiche Fremdschlüssel auf ``app_user`` und
  ``business_partner``. Status ``suggested`` → ``confirmed`` | ``rejected``, ``confirmed`` → ``ended``
  (Übergänge im Trigger, Endzustände bleiben). Kein Link = Selbstzahler.
  - **Höchstens ein bestätigter Link je Mitglied** (Teil-Unique ``uq_partner_payer_link_confirmed``) und
    nie zweimal dieselbe offene Paarung (``uq_partner_payer_link_open``).
  - Bestätigen nur an einen aktiven, nicht anonymisierten Partner, der nicht der Mitglieds-Partner des
    Mitglieds selbst ist (Trigger, HX003).
  - Wird der Partner archiviert oder anonymisiert, endet ein bestätigter Link (``ended``, ``valid_to``
    heute) und ein Vorschlag wird abgelehnt - für jeden Weg, auch den Lösch-Trigger aus 1990.
  - Wird das Mitglied gelöscht, endet der Link ebenso und verliert den Personenbezug
    (``ON DELETE SET NULL (member_user_id)``); ``valid_to`` hält das Datum für die 12-Monats-Regel.
* ``dues_run_item.payer_partner_id`` - der in der Vorschau aufgelöste Zahler (eingefroren, geht in den
  Vorschau-Hash). Mandantengleicher FK auf ``business_partner`` ohne Löschaktion (NO ACTION): ein Partner,
  der in einem Lauf als Zahler steht, lässt sich nicht löschen - sonst ginge die Rechnung eines laufenden
  Ausstellens still an das Kind (Finanz-Prüfung GP4). ``hocx_dues_run_item_guard`` friert ihn zusammen mit
  ``invoice_id`` ein, sobald die Rechnung ausgestellt ist.

Kein Backfill: bestehende Lauf-Zeilen bleiben ohne Zahler (Selbstzahler), Rechnungen werden nicht
berührt (Qualitätsregel Finanzen 10). Neue Funktionen sind nicht für PUBLIC ausführbar (Lehre #561).
"""

from __future__ import annotations

from alembic import op

revision = "2020_partner_payer_link"
down_revision = "2010_time_tracking"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
FUNCTIONS = (
    "hocx_partner_payer_link_guard()",
    "hocx_partner_payer_member_deleted()",
    "hocx_partner_payer_partner_closed()",
)

# Status-Übergänge, Unveränderliches und Bestätigungsregel.
LINK_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_partner_payer_link_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_member bigint;
    v_status text;
    v_anonymized timestamptz;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.partner_id IS DISTINCT FROM OLD.partner_id
           OR NEW.source IS DISTINCT FROM OLD.source OR NEW.valid_from IS DISTINCT FROM OLD.valid_from THEN
            RAISE EXCEPTION 'partner_payer_link_immutable' USING ERRCODE = 'HX006';
        END IF;
        -- Personenbezug fällt nur weg, wenn das Mitglied nicht mehr existiert (FK-Aktion beim Löschen)
        IF NEW.member_user_id IS DISTINCT FROM OLD.member_user_id
           AND NOT (NEW.member_user_id IS NULL AND NOT EXISTS (SELECT 1 FROM app_user WHERE id = OLD.member_user_id)) THEN
            RAISE EXCEPTION 'partner_payer_link_immutable' USING ERRCODE = 'HX006';
        END IF;
        -- Endzustände sind Eingabe der Löschfrist: Datum und Bestätigung bleiben (nur ein fehlendes Ende
        -- darf nachgetragen werden, z. B. beim Löschen des Mitglieds)
        IF OLD.status IN ('ended', 'rejected') AND (
               (OLD.valid_to IS NOT NULL AND NEW.valid_to IS DISTINCT FROM OLD.valid_to)
            OR NEW.confirmed_at IS DISTINCT FROM OLD.confirmed_at OR NEW.confirmed_by IS DISTINCT FROM OLD.confirmed_by
        ) THEN
            RAISE EXCEPTION 'partner_payer_link_immutable' USING ERRCODE = 'HX006';
        END IF;
        IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
               (OLD.status = 'suggested' AND NEW.status IN ('confirmed', 'rejected'))
            OR (OLD.status = 'confirmed' AND NEW.status = 'ended')
        ) THEN
            RAISE EXCEPTION 'partner_payer_link_transition' USING ERRCODE = 'HX006';
        END IF;
    END IF;
    IF NEW.status = 'confirmed' AND (TG_OP = 'INSERT' OR OLD.status IS DISTINCT FROM 'confirmed') THEN
        -- FOR SHARE: ein gleichzeitiges Archivieren (FOR UPDATE im Dienst) wartet bzw. wird gesehen
        SELECT p.member_user_id, p.status, p.anonymized_at INTO v_member, v_status, v_anonymized
          FROM business_partner p WHERE p.id = NEW.partner_id AND p.tenant_id = NEW.tenant_id FOR SHARE;
        IF v_status IS DISTINCT FROM 'active' OR v_anonymized IS NOT NULL THEN
            RAISE EXCEPTION 'partner_payer_partner_unusable' USING ERRCODE = 'HX003';
        END IF;
        IF v_member IS NOT NULL AND v_member = NEW.member_user_id THEN
            RAISE EXCEPTION 'partner_payer_self' USING ERRCODE = 'HX003';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# Mitglied wird gelöscht: Zuordnungen enden (Datum bleibt für die 12-Monats-Regel), danach setzt die
# FK-Aktion member_user_id auf NULL.
MEMBER_DELETED = """
CREATE OR REPLACE FUNCTION public.hocx_partner_payer_member_deleted() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
        -- Mandant wird gelöscht (Kaskade): die Zuordnungen gehen mit; vorher löschen, sonst setzte die
        -- FK-Aktion member_user_id einer bestätigten Zuordnung auf NULL (ck_partner_payer_link_member)
        DELETE FROM partner_payer_link WHERE tenant_id = OLD.tenant_id AND member_user_id = OLD.id;
        RETURN OLD;
    END IF;
    UPDATE partner_payer_link
       SET status = CASE status WHEN 'confirmed' THEN 'ended' WHEN 'suggested' THEN 'rejected' ELSE status END,
           valid_to = COALESCE(valid_to, GREATEST(current_date, valid_from)),
           updated_at = now(), lock_version = lock_version + 1
     WHERE tenant_id = OLD.tenant_id AND member_user_id = OLD.id;
    RETURN OLD;
END
$$
"""

# Partner archiviert oder anonymisiert (jeder Weg): bestätigte Zuordnungen enden, Vorschläge entfallen.
PARTNER_CLOSED = """
CREATE OR REPLACE FUNCTION public.hocx_partner_payer_partner_closed() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF (NEW.status = 'archived' AND OLD.status IS DISTINCT FROM 'archived')
       OR (NEW.anonymized_at IS NOT NULL AND OLD.anonymized_at IS NULL) THEN
        UPDATE partner_payer_link
           SET status = CASE status WHEN 'confirmed' THEN 'ended' ELSE 'rejected' END,
               valid_to = GREATEST(current_date, valid_from),
               updated_at = now(), lock_version = lock_version + 1
         WHERE tenant_id = NEW.tenant_id AND partner_id = NEW.id AND status IN ('confirmed', 'suggested');
    END IF;
    RETURN NULL;
END
$$
"""

# hocx_dues_run_item_guard: Stand 1750 + eingefrorener Zahler, sobald die Rechnung ausgestellt ist.
_DUES_ITEM_GUARD_HEAD = """
CREATE OR REPLACE FUNCTION public.hocx_dues_run_item_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
    v_book bigint;
    v_year bigint;
    v_followup boolean;
BEGIN
    SELECT tenant_id, book_id, fiscal_year_id, is_followup
      INTO v_tenant, v_book, v_year, v_followup FROM dues_run WHERE id = NEW.run_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'dues_run_item_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF NEW.book_id IS DISTINCT FROM v_book
       OR NEW.fiscal_year_id IS DISTINCT FROM v_year
       OR NEW.is_followup IS DISTINCT FROM v_followup THEN
        RAISE EXCEPTION 'dues_run_item_denormalized_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.invoice_id IS NOT NULL AND NEW.invoice_id IS DISTINCT FROM OLD.invoice_id THEN
        RAISE EXCEPTION 'dues_run_item_invoice_frozen' USING ERRCODE = 'HX006';
    END IF;
"""
_DUES_ITEM_GUARD_PAYER = """
    IF TG_OP = 'UPDATE' AND OLD.invoice_id IS NOT NULL AND NEW.payer_partner_id IS DISTINCT FROM OLD.payer_partner_id THEN
        RAISE EXCEPTION 'dues_run_item_invoice_frozen' USING ERRCODE = 'HX006';
    END IF;
"""
_DUES_ITEM_GUARD_TAIL = """
    RETURN NEW;
END
$$
"""
DUES_ITEM_GUARD = _DUES_ITEM_GUARD_HEAD + _DUES_ITEM_GUARD_PAYER + _DUES_ITEM_GUARD_TAIL
DUES_ITEM_GUARD_1750 = _DUES_ITEM_GUARD_HEAD + _DUES_ITEM_GUARD_TAIL


def _rls(table: str) -> None:
    op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy, feste Tabelle
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabelle
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def _payer_link() -> None:
    op.execute(
        """
        CREATE TABLE public.partner_payer_link (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            member_user_id bigint,
            partner_id bigint NOT NULL,
            status text NOT NULL DEFAULT 'suggested',
            source text NOT NULL DEFAULT 'manual',
            valid_from date NOT NULL DEFAULT current_date,
            valid_to date,
            confirmed_at timestamptz,
            confirmed_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_partner_payer_link_public_id UNIQUE (public_id),
            CONSTRAINT fk_partner_payer_link_member FOREIGN KEY (tenant_id, member_user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (member_user_id),
            CONSTRAINT fk_partner_payer_link_partner FOREIGN KEY (tenant_id, partner_id)
                REFERENCES business_partner (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_partner_payer_link_status CHECK (status IN ('suggested', 'confirmed', 'rejected', 'ended')),
            CONSTRAINT ck_partner_payer_link_source CHECK (source IN ('manual', 'hitobito')),
            CONSTRAINT ck_partner_payer_link_period CHECK (valid_to IS NULL OR valid_to >= valid_from),
            CONSTRAINT ck_partner_payer_link_open CHECK (status NOT IN ('suggested', 'confirmed') OR valid_to IS NULL),
            CONSTRAINT ck_partner_payer_link_ended CHECK (status <> 'ended' OR valid_to IS NOT NULL),
            CONSTRAINT ck_partner_payer_link_confirmed CHECK (status NOT IN ('confirmed', 'ended') OR confirmed_at IS NOT NULL),
            CONSTRAINT ck_partner_payer_link_member CHECK (
                member_user_id IS NOT NULL OR (status IN ('ended', 'rejected') AND valid_to IS NOT NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_payer_link_confirmed ON public.partner_payer_link (tenant_id, member_user_id) "
        "WHERE status = 'confirmed'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_payer_link_open ON public.partner_payer_link (tenant_id, member_user_id, partner_id) "
        "WHERE status IN ('suggested', 'confirmed')"
    )
    op.execute("CREATE INDEX idx_partner_payer_link_member ON public.partner_payer_link (tenant_id, member_user_id)")
    op.execute("CREATE INDEX idx_partner_payer_link_partner ON public.partner_payer_link (tenant_id, partner_id)")
    for column in ("confirmed_by", "created_by", "updated_by"):
        op.execute(
            f"CREATE INDEX idx_partner_payer_link_{column} ON public.partner_payer_link ({column}) WHERE {column} IS NOT NULL"
        )  # sql-ok: feste Spaltennamen
    _rls("partner_payer_link")
    op.execute(LINK_GUARD)
    op.execute(
        "CREATE TRIGGER trg_partner_payer_link_guard BEFORE INSERT OR UPDATE ON public.partner_payer_link "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_partner_payer_link_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_partner_payer_link_updated_at BEFORE UPDATE ON public.partner_payer_link "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )
    op.execute(MEMBER_DELETED)
    op.execute(
        "CREATE TRIGGER trg_partner_payer_member_deleted BEFORE DELETE ON public.app_user "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_partner_payer_member_deleted()"
    )
    op.execute(PARTNER_CLOSED)
    op.execute(
        "CREATE TRIGGER trg_partner_payer_partner_closed AFTER UPDATE OF status, anonymized_at ON public.business_partner "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_partner_payer_partner_closed()"
    )


def _dues_run_item() -> None:
    op.execute("ALTER TABLE public.dues_run_item ADD COLUMN payer_partner_id bigint")
    op.execute(
        "ALTER TABLE public.dues_run_item ADD CONSTRAINT fk_dues_run_item_payer FOREIGN KEY (tenant_id, payer_partner_id) "
        "REFERENCES public.business_partner (tenant_id, id)"
    )
    op.execute(
        "CREATE INDEX idx_dues_run_item_payer ON public.dues_run_item (tenant_id, payer_partner_id) WHERE payer_partner_id IS NOT NULL"
    )
    op.execute(DUES_ITEM_GUARD)


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion: Constraints sofort prüfen.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _payer_link()
    _dues_run_item()
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(DUES_ITEM_GUARD_1750)
    op.execute("DROP INDEX IF EXISTS public.idx_dues_run_item_payer")
    op.execute("ALTER TABLE public.dues_run_item DROP CONSTRAINT IF EXISTS fk_dues_run_item_payer")
    op.execute("ALTER TABLE public.dues_run_item DROP COLUMN IF EXISTS payer_partner_id")
    op.execute("DROP TRIGGER IF EXISTS trg_partner_payer_partner_closed ON public.business_partner")
    op.execute("DROP TRIGGER IF EXISTS trg_partner_payer_member_deleted ON public.app_user")
    op.execute("DROP TABLE IF EXISTS public.partner_payer_link")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")
