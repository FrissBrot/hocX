"""Neues Recht «Alle Pendenzen sehen» (``todos.read_all``, hocX 1.14).

Pendenzen ohne Protokoll (frei erstellt, Aufgabenpakete, Abgaben) sah bisher jede Person mit
«Sitzungen ansehen». Ab 1.14 sieht sie ohne dieses Recht nur, wer sie trägt (Haupt- oder
Mitverantwortung), wer sie erstellt hat oder wer ihre Quelle verwaltet (automatisch erzeugte
Pendenzen aus Abgaben bzw. Aufgabenpaketen); Pendenzen aus Protokollen folgen weiter dem Protokoll
(app/services/todo_visibility.py).

Nutzerentscheid 5.12.2026: beim Update bekommt das Recht NUR die Standardrolle ``admin`` - die hat
immer alle Rechte ohne Einzelzeilen (``effective_permissions``), darum genügt der Katalogeintrag.
Keine andere Standardrolle und keine selbst erstellte Rolle bekommt es automatisch;
``hocx_seed_tenant_roles`` bleibt unverändert. Ein Admin kann es einer Rolle gezielt geben.

Revision ID: 0940_todos_read_all
Revises: 0930_nonprofit_draft
Create Date: 2026-12-09
"""

from alembic import op

revision = "0940_todos_read_all"
down_revision = "0930_nonprofit_draft"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("INSERT INTO permission (key) VALUES ('todos.read_all') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM tenant_role_permission WHERE permission_key = 'todos.read_all'")
    op.execute("DELETE FROM permission WHERE key = 'todos.read_all'")
