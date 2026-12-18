"""Nachtrags-Beschluesse summiert + manuelles Budget uebernehmen (hocX 1.18, Finanz-Grossausbau 2b).

Verfeinert Paket 2 (1860) gemaess Nutzer-Entscheiden 18.12. (Poll 3):

1. **Nachtrags-Beschluss (summiert):** Mehrere Finanzbeschluesse je Konto/Jahr sind erlaubt; das
   beschlossene Budget eines Kontos ist die **Summe aller seiner Beschluesse** (Nachtragskredit). Die
   einzelne Budgetzeile je Konto (``uq_budget_line_account`` bleibt) ist jetzt eine **Projektion**:
   ``amount_rappen`` = Summe aller Beschluesse fuer (Buch, Geschaeftsjahr, Konto), ``decision_id`` =
   kleinste (stabile) Beschluss-Id dieser Menge. Gepflegt wird sie **vollstaendig durch den Trigger**
   ``trg_finance_decision_budget_sync`` auf ``finance_decision`` (AFTER INSERT/UPDATE/DELETE), damit die
   Summe auf **jedem** Weg stimmt - ueber den Dienst, ueber das Protokoll-Element (FK-CASCADE) oder beim
   Loeschen eines ganzen Protokolls. Die Datenbank ist damit die einzige Quelle der Invariante
   (Qualitaetsregel Finanzen: Invariante als DB-Logik + unabhaengige Nachrechnung im Test).
2. **Beschluss uebernimmt manuelles Budget (mit Hinweis):** Statt eine Ablehnung zu werfen, stellt der
   erste Beschluss eine bestehende **manuelle** Budgetzeile desselben Kontos auf ``source = decision``
   um (der Trigger setzt ``decision_id`` + Summe). Dass das geschehen ist, haelt die neue Spalte
   ``finance_decision.replaced_manual_budget`` fest (gesetzt vom Dienst), damit die Oberflaeche einen
   deutlichen Hinweis zeigen kann - keine stille Datenaenderung.

Loesch-Semantik: ``budget_line.decision_id`` bleibt ``ON DELETE CASCADE`` (wie 1860). Faellt der als
``decision_id`` eingetragene (kleinste) Beschluss weg, raeumt die FK-CASCADE die Projektionszeile ab;
der AFTER-Trigger legt sie - wenn weitere Beschluesse bleiben - sofort mit neuer kleinster Id und
reduzierter Summe wieder an und entfernt sie endgueltig erst, wenn der **letzte** Beschluss des Kontos
weg ist. (Bewusst CASCADE statt SET NULL: die RI-Trigger laufen vor benutzerdefinierten AFTER-Triggern,
ein SET NULL wuerde den ``decision_id``-Marker verlieren, bevor der Trigger entscheiden kann, ob die
Zeile eine abgeleitete oder eine manuelle ist.) Zieht ein Beschluss auf ein anderes Konto um (UPDATE
``ledger_account_id``), rechnet der Trigger altes und neues Konto neu; die verwaiste Projektionszeile
des alten Kontos (``decision_id`` noch gesetzt, aber kein Beschluss mehr dort) wird dann entfernt.

Es gibt in 1860 **keine** DB-Eindeutigkeit ``ein Beschluss je Konto/Jahr``; die alte Beschraenkung
steckte allein im Dienst (Ablehnungen ``account_has_decision``/``account_has_manual_budget``), die
Paket 2b entfernt. ``uq_budget_line_account`` (eine Zeile je Konto) bleibt bewusst bestehen - die Zeile
traegt jetzt die Summe, nicht mehr einen einzelnen Beschluss.

Kein Backfill noetig: 1860 liess nur einen Beschluss je Konto zu, also ist jede vorhandene
Beschluss-Zeile bereits identisch mit ihrer Summe. Rein strukturell/additiv (Spalte + FK-Aktion +
Trigger), daher ohne Datenaenderung an Bestandszeilen; der Deploy-nahe Rundlauf (up -> down -> up) ist
in ``backend/tests/test_migration_1870_finance_decision_supplement.py`` geprueft (Muster 1850/1860,
exakt auf 1870, nicht gegen den globalen Head).

Revision ID: 1870_finance_decision_supplement
Revises: 1860_finance_decision
Create Date: 2026-12-18
"""

from alembic import op

revision = "1870_finance_decision_supplement"
down_revision = "1860_finance_decision"
branch_labels = None
depends_on = None

# Rechnet die (einzige) Budgetzeile eines Kontos als Projektion der Finanzbeschluesse neu: Summe aller
# Beschluesse fuer (Buch, Jahr, Konto) und kleinste Beschluss-Id als stabiler Rueckverweis. Legt die
# Zeile an, wenn noch keine da ist; stellt eine vormals manuelle Zeile auf die Beschluss-Summe um;
# entfernt die abgeleitete Zeile, sobald kein Beschluss mehr auf dem Konto liegt (manuelle Zeilen - ohne
# decision_id - bleiben unberuehrt). tenant_id/book_id fuellt der BEFORE-Guard hocx_budget_line_guard aus
# dem Budget; HX010/HX011/HX012 bleiben erzwungen. SECURITY DEFINER + fester search_path wie die
# uebrigen Finanz-Guards.
RECOMPUTE_FUNCTION = """
CREATE OR REPLACE FUNCTION public.hocx_finance_decision_recompute_line(
    p_tenant bigint, p_book bigint, p_year bigint, p_account bigint
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_budget_id bigint;
    v_sum bigint;
    v_count integer;
    v_min_decision bigint;
    v_line_id bigint;
    v_line_amount bigint;
    v_line_decision bigint;
BEGIN
    SELECT id INTO v_budget_id FROM public.budget WHERE book_id = p_book AND fiscal_year_id = p_year;
    IF v_budget_id IS NULL THEN
        -- Ohne Budget keine Zeile; der Dienst legt das Budget vor dem ersten Beschluss an.
        RETURN;
    END IF;
    SELECT COALESCE(SUM(amount_rappen), 0), COUNT(*), MIN(id)
      INTO v_sum, v_count, v_min_decision
      FROM public.finance_decision
     WHERE book_id = p_book AND fiscal_year_id = p_year AND ledger_account_id = p_account;
    SELECT id, amount_rappen, decision_id INTO v_line_id, v_line_amount, v_line_decision
      FROM public.budget_line
     WHERE budget_id = v_budget_id AND ledger_account_id = p_account;
    IF v_count = 0 THEN
        -- Kein Beschluss mehr auf diesem Konto. Eine abgeleitete Zeile, deren Beschluss gerade geloescht
        -- wurde, hat die FK-CASCADE bereits entfernt (dann v_line_id NULL). Bleibt hier dennoch eine Zeile
        -- mit gesetztem decision_id stehen (z. B. weil der Beschluss auf ein anderes Konto umgezogen ist),
        -- raeumen wir sie als verwaist weg; eine echte manuelle Zeile (decision_id NULL) bleibt unberuehrt.
        IF v_line_id IS NOT NULL AND v_line_decision IS NOT NULL THEN
            DELETE FROM public.budget_line WHERE id = v_line_id;
        END IF;
        RETURN;
    END IF;
    IF v_line_id IS NULL THEN
        INSERT INTO public.budget_line (tenant_id, book_id, budget_id, ledger_account_id, amount_rappen, decision_id)
        VALUES (p_tenant, p_book, v_budget_id, p_account, v_sum, v_min_decision);
    ELSIF v_line_amount IS DISTINCT FROM v_sum OR v_line_decision IS DISTINCT FROM v_min_decision THEN
        -- Bestehende Zeile (auch eine vormals manuelle) auf die Beschluss-Summe umstellen.
        UPDATE public.budget_line
           SET amount_rappen = v_sum, decision_id = v_min_decision,
               lock_version = lock_version + 1, updated_at = now()
         WHERE id = v_line_id;
    END IF;
END;
$$;
"""

# AFTER-Trigger auf finance_decision: rechnet die betroffene(n) Budgetzeile(n) neu. Bei UPDATE koennen
# zwei Konten betroffen sein (Konto gewechselt) - beide Seiten werden neu gerechnet.
SYNC_FUNCTION = """
CREATE OR REPLACE FUNCTION public.hocx_finance_decision_budget_sync() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'UPDATE') THEN
        PERFORM public.hocx_finance_decision_recompute_line(
            OLD.tenant_id, OLD.book_id, OLD.fiscal_year_id, OLD.ledger_account_id);
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM public.hocx_finance_decision_recompute_line(
            NEW.tenant_id, NEW.book_id, NEW.fiscal_year_id, NEW.ledger_account_id);
    END IF;
    RETURN NULL;
END;
$$;
"""


def upgrade() -> None:
    # 1. Hinweis-Spalte: dieser Beschluss hat beim Anlegen ein manuelles Budget uebernommen.
    op.execute(
        "ALTER TABLE public.finance_decision "
        "ADD COLUMN replaced_manual_budget boolean NOT NULL DEFAULT false"
    )

    # 2. Summen-Trigger: einzige Quelle der Invariante (budget_line = Summe der Beschluesse). Die
    #    FK-Aktion von budget_line.decision_id bleibt CASCADE (1860).
    op.execute(RECOMPUTE_FUNCTION)
    # recompute_line ist SECURITY DEFINER und direkt aufrufbar (RETURNS void): EXECUTE von PUBLIC
    # entziehen, damit keine mandantenfremde Rolle (z. B. hocx_geo, Test test_geo_import_role_has_no_
    # access_to_tenant_data) sie aufrufen und darueber Budgetzeilen schreiben kann. Der Trigger
    # hocx_finance_decision_budget_sync (SECURITY DEFINER) laeuft als Eigentuemer und behaelt EXECUTE.
    op.execute("REVOKE EXECUTE ON FUNCTION public.hocx_finance_decision_recompute_line(bigint, bigint, bigint, bigint) FROM PUBLIC")
    op.execute(SYNC_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_finance_decision_budget_sync "
        "AFTER INSERT OR UPDATE OR DELETE ON public.finance_decision "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_decision_budget_sync()"
    )


def downgrade() -> None:
    # Trigger und Funktionen weg; die summierten Zeilen bleiben unveraendert bestehen (kein Datenverlust
    # beim Downgrade). Danach steht wieder die 1860-Semantik: eine Zeile je Konto mit decision_id auf den
    # kleinsten Beschluss. Liegen mehrere Beschluesse auf einem Konto (Nachtraege, erst ab 1870 moeglich),
    # bleibt die Zeile als Summe erhalten; ein spaeteres Loeschen des eingetragenen Beschlusses nimmt sie
    # dann - wie in 1860 - per CASCADE mit (definiertes Verhalten; der Rueckbau selbst aendert nichts). Die
    # FK-Aktion war unveraendert CASCADE, daher hier nichts an der Fremdschluessel-Regel zurueckzubauen.
    op.execute("DROP TRIGGER IF EXISTS trg_finance_decision_budget_sync ON public.finance_decision")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_decision_budget_sync()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_decision_recompute_line(bigint, bigint, bigint, bigint)")

    op.execute("ALTER TABLE public.finance_decision DROP COLUMN IF EXISTS replaced_manual_budget")
