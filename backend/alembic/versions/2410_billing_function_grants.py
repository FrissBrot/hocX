"""Verrechnung: Prüffunktionen für die App-Rolle ausführbar (Korrektur zu 2390_project_billing)

2390 entzog allen neuen Funktionen EXECUTE für PUBLIC. Die zurückgestellten Trigger der Verrechnung
(``hocx_billing_*_deferred``, ``hocx_billing_item_guard``) laufen mit den Rechten der aufrufenden Rolle und rufen
die Prüffunktionen ``hocx_billing_source_check`` und ``hocx_billing_invoice_check`` per PERFORM auf. Ohne EXECUTE
scheiterte für die Laufzeitrolle ``hocx_app`` jeder Commit, der einen Zeiteintrag, eine Position von Hand, eine
Leistung oder eine Rechnungszeile anlegt oder ändert («permission denied for function hocx_billing_source_check»,
in der App «time_db_conflict»). Die Tests liefen als Eigentümer und sahen es nicht; der E2E der Zeiterfassung (1.19
P7) fand es. Nur ``hocx_app`` bekommt das Recht (Connector, Assistent, Abgabebox und Foto-Dienst schreiben nicht).
Keine Datenänderung.

Revision ID: 2410_billing_function_grants
Revises: 2400_finance_method_back
Create Date: 2026-12-27
"""

from alembic import op

revision = "2410_billing_function_grants"
down_revision = "2400_finance_method_back"
branch_labels = None
depends_on = None

FUNCTIONS = (
    "hocx_billing_source_check(bigint, bigint, bigint)",
    "hocx_billing_invoice_check(bigint)",
)
ROLE = "hocx_app"


def _for_role(statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN {statement}; END IF; END $$"  # sql-ok: feste Rolle


def upgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(_for_role(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {ROLE}"))  # sql-ok: feste Funktionsnamen


def downgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(_for_role(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM {ROLE}"))  # sql-ok: feste Funktionsnamen
