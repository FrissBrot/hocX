"""Persönlicher Auslagen-Link (1.20 K13 FU5)

Revision ID: 3050_expense_link
Revises: 3040_expense_claim
Create Date: 2026-12-28

Auslagen ohne Login (Entscheid E3 a, Bau-Prüfung ``release-1.20/fundament-BAU-PRUEFUNG.md`` §4/§11): die Kasse stellt
einer bestimmten Person (Mitglied, auch ohne Login) einen persönlichen Link aus. Über die öffentliche Seite ``/auslage``
reicht diese Person eigene Auslagen ein - als sie selbst (``requested_by``), mit denselben Regeln wie in der App (Beleg
je Position, Vier-Augen, Buchung erst bei der Freigabe). Kein anonymer Link.

* ``expense_link_token`` - Link je Person: nur der SHA-256-Hash des Tokens (256 Bit Zufall), Ablauf, Widerruf, zuletzt
  benutzt, ausgestellt von. ``tenant_id`` + RLS; externe Rollen ohne Rechte. Registriert in der Übersicht «Zugangslinks».
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "3050_expense_link"
down_revision = "3040_expense_claim"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
TABLE = "expense_link_token"


def _load(filename: str):
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M3030 = _load("3030_approval_request.py")
_OLD_CHECK = "IF NEW.decided_by = NEW.requester_user_id OR NEW.decided_by = NEW.submitted_by THEN"
# Vier-Augen auch gegen die Person, die den Link ausgestellt hat (Security-Review FU5 Fund 1): sie kennt das Token und
# könnte sonst im Namen der Person einreichen und selbst freigeben
GUARD = _M3030.GUARD.replace(_OLD_CHECK, _OLD_CHECK.replace(" THEN", " OR NEW.decided_by = NEW.excluded_decider_id THEN"))
_OLD_FIXED = "OR NEW.requester_user_id IS DISTINCT FROM OLD.requester_user_id"
GUARD = GUARD.replace(_OLD_FIXED, _OLD_FIXED + " OR NEW.excluded_decider_id IS DISTINCT FROM OLD.excluded_decider_id")
assert GUARD != _M3030.GUARD and GUARD.count("excluded_decider_id") == 3


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.expense_link_token (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            token_hash text NOT NULL UNIQUE,
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            last_used_at timestamptz,
            CONSTRAINT ck_expense_link_token_hash CHECK (token_hash ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_expense_link_token_expiry CHECK (expires_at > created_at)
        )
    """)
    # Anfrage: wer zusätzlich nie entscheiden darf (Aussteller des Links), fest ab dem Einreichen
    op.execute("ALTER TABLE public.approval_request ADD COLUMN excluded_decider_id bigint")
    op.execute("ALTER TABLE public.expense_claim ADD COLUMN via_link_id bigint REFERENCES expense_link_token(id) ON DELETE SET NULL")
    op.execute(GUARD)
    op.execute("CREATE INDEX idx_expense_link_token_user ON public.expense_link_token (tenant_id, user_id) WHERE revoked_at IS NULL")
    op.execute("CREATE INDEX idx_expense_link_token_created_by ON public.expense_link_token (created_by) WHERE created_by IS NOT NULL")
    op.execute(f"CREATE POLICY tenant_isolation ON public.{TABLE} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute(f"ALTER TABLE public.{TABLE} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{TABLE} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def downgrade() -> None:
    op.execute(_M3030.GUARD)
    op.execute("ALTER TABLE public.expense_claim DROP COLUMN IF EXISTS via_link_id")
    op.execute("ALTER TABLE public.approval_request DROP COLUMN IF EXISTS excluded_decider_id")
    op.execute("DROP TABLE IF EXISTS public.expense_link_token")
