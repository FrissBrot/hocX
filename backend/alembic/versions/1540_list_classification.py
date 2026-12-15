"""Klassifizierung der Listen (hocX 1.18, P5)

Plan: audit-reports/plans/release-1.18/personen-abschlusscheck-BAU-PRUEFUNG.md (P5, Entscheide Nutzer
15.12.2026 Punkt 12); Konzept release-1.17/personen-listen-KONZEPT-v2.md (P5).

1. ``list_definition`` bekommt die Spalten der Klassifizierung (``ClassificationMixin``, wie 1020):
   ``classification`` (gewählt, Standard 1 «intern», CHECK 1..2 - Listen kennen nur «intern» und
   «vertraulich») und ``classification_min`` (Standard 0, CHECK 0..2). **Bestand bleibt «intern»**,
   keine Datenänderung (Entscheid 12); den Hinweis «Prüfen, ob vertraulich» rechnet die App aus den
   Spaltentiteln, ohne Spalte und ohne Knopf.
2. **RESTRICTIVE-Policies** (Muster 1180/1220/1620) auf ``list_definition``, ``list_entry``,
   ``list_column`` und ``list_assignment``, nur SELECT:
   - ``hocx_abgabebox`` (Abgabe-Links, Kanal share) und ``hocx_connector`` (Claude-Connector): nur
     Listen bis «intern» - eine vertrauliche Liste erreichen sie nie.
   - ``hocx_assistant`` (Werkzeug-Phase des KI-Assistenten): bis ``hocx_assistant_max_level()``,
     also «vertraulich» nur für eine bestätigte Frage (1620).
   Einträge, Spalten und Zuweisungen prüfen über ihre Liste (EXISTS über den Primärschlüssel; die
   Unterabfrage läuft selbst unter RLS der Rolle). ``list_assignment`` hat für die drei Rollen heute
   keinen GRANT (1520) - die Policy hält die Grenze, falls ein späterer GRANT dazukommt.

Revision ID: 1540_list_classification
Revises: 1700_accounting_chart
Create Date: 2026-12-15
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision = "1540_list_classification"
down_revision = "1700_accounting_chart"
branch_labels = None
depends_on = None

INTERNAL = 1
ASSISTANT_LEVEL = "(SELECT public.hocx_assistant_max_level())"
# Rolle -> (Kürzel im Policy-Namen, Höchststufe als SQL)
ROLES: dict[str, tuple[str, str]] = {
    "hocx_abgabebox": ("abgabebox", str(INTERNAL)),
    "hocx_connector": ("connector", str(INTERNAL)),
    "hocx_assistant": ("assistant", ASSISTANT_LEVEL),
}
_LIST_LEVEL = "GREATEST(d.classification, d.classification_min)"
# Tabelle -> Bedingung (``{max}`` = Höchststufe der Rolle)
CONDITIONS: dict[str, str] = {
    "list_definition": "GREATEST(classification, classification_min) <= {max}",
    "list_entry": (
        "EXISTS (SELECT 1 FROM public.list_definition d WHERE d.id = list_entry.list_definition_id "
        f"AND {_LIST_LEVEL} <= {{max}})"
    ),
    "list_column": (
        "EXISTS (SELECT 1 FROM public.list_definition d WHERE d.id = list_column.list_definition_id "
        f"AND {_LIST_LEVEL} <= {{max}})"
    ),
    "list_assignment": (
        "EXISTS (SELECT 1 FROM public.list_definition d WHERE d.id = list_assignment.list_definition_id "
        f"AND {_LIST_LEVEL} <= {{max}})"
    ),
}


def policy_name(table: str, role_short: str) -> str:
    return f"{table}_classification_{role_short}"


def _if_role(role: str, statement: str) -> str:
    # Rollen gelten clusterweit; in einer Test-DB ohne Rolle (z. B. hocx_assistant vor 1620 in einem
    # anderen Cluster) entfällt die Policy still - die Rollentests prüfen sie
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute(
        "ALTER TABLE public.list_definition "
        "ADD COLUMN classification smallint NOT NULL DEFAULT 1, "
        "ADD COLUMN classification_min smallint NOT NULL DEFAULT 0, "
        "ADD CONSTRAINT ck_list_definition_classification CHECK (classification BETWEEN 1 AND 2), "
        "ADD CONSTRAINT ck_list_definition_classification_min CHECK (classification_min BETWEEN 0 AND 2)"
    )
    for table, condition in CONDITIONS.items():
        for role, (short, level) in ROLES.items():
            statement = (
                f"CREATE POLICY {policy_name(table, short)} ON public.{table} AS RESTRICTIVE FOR SELECT TO {role} "
                f"USING ({condition.format(max=level)})"
            )
            op.execute(_if_role(role, statement))  # sql-ok: feste Bezeichner


def downgrade() -> None:
    for table in CONDITIONS:
        for _role, (short, _level) in ROLES.items():
            op.execute(f"DROP POLICY IF EXISTS {policy_name(table, short)} ON public.{table}")  # sql-ok: feste Bezeichner
    op.execute(
        "ALTER TABLE public.list_definition "
        "DROP CONSTRAINT IF EXISTS ck_list_definition_classification, "
        "DROP CONSTRAINT IF EXISTS ck_list_definition_classification_min, "
        "DROP COLUMN IF EXISTS classification, DROP COLUMN IF EXISTS classification_min"
    )
