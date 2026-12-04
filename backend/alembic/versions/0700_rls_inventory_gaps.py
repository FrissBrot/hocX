"""RLS-Lücken aus dem Katalog-Inventar schliessen (Security-Audit 2026-11-28, A-05/A-06; 1.12.1)

Der neue Inventartest (tests/test_rls_inventory.py) liest alle Tabellen aus pg_catalog und verlangt
für jede: tenant_id mit RLS-Policy, Untertabelle mit Policy über die Elterntabelle oder einen
begründeten Eintrag in backend/rls_global_tables.json. Er fand ohne zweites Netz:

- audit_log und tenant_charge (tenant_id, bisher ohne RLS): Lesen jetzt nur eigener Mandant bzw.
  ohne Mandantenkontext. Schreiben in Fehlerpfaden darf nie scheitern (Begründung aus 0132) - das
  bleibt gewahrt: INSERT ist für audit_log offen (WITH CHECK true, das Backend schreibt ohne
  RETURNING), für tenant_charge auf den eigenen Mandanten begrenzt (entsteht nur im Plattform-
  bzw. eigenen Kontext).
- tenant_trust (kein tenant_id, zwei Mandanten-Spalten): nur Paare mit dem gebundenen Mandanten.
- tenant (die Mandantenzeile selbst): Lesen bleibt offen - Album-Einladungen suchen fremde
  Mandanten per ID, Partner sehen Namen (tenant_trust_service, photo_album_share_service);
  ändern und löschen nur die eigene Zeile bzw. ohne Mandantenkontext (Plattform, Jobs); anlegen
  bleibt offen.
- document_studio_legacy_ref (Archiv aus 0118, nur für den Downgrade): keine Rechte mehr für die
  Laufzeitrollen.

Policies ohne TO-Klausel (PUBLIC): betreffen hocx_app, hocx_abgabebox, hocx_photo_worker und
hocx_connector gleich; alle haben EXECUTE auf hocx_rls_tenant() (0132, 0371). Ohne gebundenen
Mandanten (Plattform-Admin, Jobs, Abgabebox) bleibt alles wie bisher.

Revision ID: 0700_rls_inventory_gaps
Revises: 0680_mfa_reset_pending
Create Date: 2026-12-04
"""

from alembic import op

revision = "0700_rls_inventory_gaps"
down_revision = "0680_mfa_reset_pending"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
UNSCOPED = f"{SCOPE} IS NULL"
OWN = f"({UNSCOPED} OR tenant_id = {SCOPE})"

# Tabelle -> [(Policy, Befehl, USING, WITH CHECK)]
POLICIES: dict[str, list[tuple[str, str, str | None, str | None]]] = {
    "audit_log": [
        ("tenant_isolation_read", "SELECT", OWN, None),
        ("audit_insert", "INSERT", None, "true"),
    ],
    "tenant_charge": [
        ("tenant_isolation", "ALL", OWN, OWN),
    ],
    "tenant_trust": [
        (
            "tenant_isolation",
            "ALL",
            f"({UNSCOPED} OR {SCOPE} IN (tenant_low_id, tenant_high_id))",
            f"({UNSCOPED} OR {SCOPE} IN (tenant_low_id, tenant_high_id))",
        ),
    ],
    "tenant": [
        ("tenant_read", "SELECT", "true", None),
        # Anlegen bleibt offen (Registrierung, Import, Kopie können aus einem gebundenen Kontext laufen)
        ("tenant_insert", "INSERT", None, "true"),
        ("tenant_update", "UPDATE", f"({UNSCOPED} OR id = {SCOPE})", f"({UNSCOPED} OR id = {SCOPE})"),
        ("tenant_delete", "DELETE", f"({UNSCOPED} OR id = {SCOPE})", None),
    ],
}

RUNTIME_ROLES = ("hocx_app", "hocx_abgabebox", "hocx_photo_worker", "hocx_connector")


def _create(table: str, name: str, command: str, using: str | None, check: str | None) -> None:
    clause = f"CREATE POLICY {name} ON public.{table} FOR {command}"
    if using is not None:
        clause += f" USING ({using})"
    if check is not None:
        clause += f" WITH CHECK ({check})"
    op.execute(clause)


def upgrade() -> None:
    for table, policies in POLICIES.items():
        for name, command, using, check in policies:
            _create(table, name, command, using, check)
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    for role in RUNTIME_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.document_studio_legacy_ref FROM {role}; END IF; END $$"
        )


def downgrade() -> None:
    for table, policies in POLICIES.items():
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
        for name, _command, _using, _check in policies:
            op.execute(f"DROP POLICY IF EXISTS {name} ON public.{table}")
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_app') THEN "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON public.document_studio_legacy_ref TO hocx_app; END IF; END $$"
    )
