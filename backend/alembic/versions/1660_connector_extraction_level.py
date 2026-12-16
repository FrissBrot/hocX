"""Connector extraction level (K8-O1, hocX 1.17)

Zusätzliche Datenbank-Grenze für den Claude-Connector bei einer weiteren Dateitabelle: der
extrahierte Text einer Datei (``document_extraction.plain_text`` / ``content``) ist der eigentliche
Inhalt, den die Werkzeuge ``file_get_text``/``file_text_search``/``submission_file_get`` lesen. Die
eigene Stufe der Datei begrenzt bisher nur ``stored_file`` (1240) - der Text einer Datei über «intern»
war für die Rollen ``hocx_connector``/``hocx_assistant`` ohne eigene Datenbankgrenze lesbar (die
App-Filter ``source.get_file`` bleiben die eigentliche Regel; hier kommt die gleiche Grenze wie bei
``stored_file`` als zweite Linie dazu).

Die Stufe sitzt auf der Originaldatei (``document_file`` mit ``role = 'original'`` am selben
``document_version``). Zwei RESTRICTIVE-Policies FOR SELECT, parallel zu ``stored_file`` (1240/1620):
der Connector liest höchstens «intern», die Werkzeug-Phase des Assistenten höchstens bis zur Stufe
ihrer Sitzung (``hocx_assistant_max_level()``). Keine Schwächung der Mandantentrennung: die Policies
schränken nur zusätzlich ein, die bestehende mandantenbezogene RLS (über ``document_version``) bleibt.

Revision ID: 1660_connector_extraction_level
Revises: 1640_package_request
Create Date: 2026-12-16
"""

from alembic import op

revision = "1660_connector_extraction_level"
down_revision = "1640_package_request"
branch_labels = None
depends_on = None

INTERNAL = 1
CONNECTOR = "hocx_connector"
ASSISTANT = "hocx_assistant"
CONNECTOR_POLICY = "document_extraction_classification_connector"
ASSISTANT_POLICY = "document_extraction_classification_assistant"
# Stufe der Originaldatei der Fassung (dieselbe Quelle wie file_get_text: role = 'original')
_ORIGINAL_FILE = (
    "EXISTS (SELECT 1 FROM public.document_file df JOIN public.stored_file sf ON sf.id = df.stored_file_id "
    "WHERE df.document_version_id = document_extraction.document_version_id AND df.role = 'original' "
    "AND GREATEST(sf.classification, sf.classification_min) <= {cap})"
)


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute(_if_role(CONNECTOR, (  # sql-ok: feste Bezeichner, Stufe als Literal
        f"CREATE POLICY {CONNECTOR_POLICY} ON public.document_extraction AS RESTRICTIVE FOR SELECT TO {CONNECTOR} "
        f"USING ({_ORIGINAL_FILE.format(cap=INTERNAL)})"
    )))
    op.execute(_if_role(ASSISTANT, (  # sql-ok: feste Bezeichner, Stufe aus der Sitzungsfunktion
        f"CREATE POLICY {ASSISTANT_POLICY} ON public.document_extraction AS RESTRICTIVE FOR SELECT TO {ASSISTANT} "
        f"USING ({_ORIGINAL_FILE.format(cap='(SELECT public.hocx_assistant_max_level())')})"
    )))


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {ASSISTANT_POLICY} ON public.document_extraction")  # sql-ok: feste Bezeichner
    op.execute(f"DROP POLICY IF EXISTS {CONNECTOR_POLICY} ON public.document_extraction")  # sql-ok: feste Bezeichner
