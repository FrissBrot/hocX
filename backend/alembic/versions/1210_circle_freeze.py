"""Lesekreis beim Abschluss einfrieren (1.16, Paket L2; Konzept 2026-12-12 §1.5, Entscheid 4).

Beim Abschluss eines Protokolls, dessen Lesekreis eine Quelle (Liste, Paket L1) hat, legt hocX eine
**eingefrorene Kopie** des Kreises an (``circle.frozen_from_id``/``frozen_at``/``member_hash`` aus
1160) und setzt ``protocol.reading_circle_id`` darauf. Die Leseregel bleibt unverändert. Regeln:
``services/circle_freeze.py``.

Schema:

- ``circle_member.frozen``: Person gehört **fest** zum eingefrorenen Stand (beim Abschluss aus der
  Liste oder nachträglich zugelassen). Die übrigen Zeilen einer Kopie (Rollen, von Hand gesetzte
  Personen) spiegeln den Ursprungskreis und bleiben lebend (Entscheid 4 a). Nur Personenzeilen ohne
  Quelle.
- ``uq_circle_tenant_name`` gilt nur noch für nicht eingefrorene Kreise: eine Kopie trägt den Namen
  ihres Ursprungs (die Oberfläche zeigt «Stand vom …»).
- ``idx_circle_frozen_hash``: Wiederverwendung gleicher Stände (Ursprung + Hash der festen Personen).

Bestand: keine Datenänderung - kein Protokoll wird eingefroren, kein Kreis ändert seine Sicht.
Rückbau: Kopien behalten ihre Mitglieder (Zugriff unverändert), bekommen aber einen eindeutigen
Namen «<Name> (<id>)», damit der volle eindeutige Namensindex wieder greift; ``frozen`` entfällt.

Revision ID: 1210_circle_freeze
Revises: 1200_event_attendance
Create Date: 2026-12-13
"""

from alembic import op

revision = "1210_circle_freeze"
down_revision = "1200_event_attendance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE circle_member ADD COLUMN frozen boolean NOT NULL DEFAULT false")
    op.execute(
        "ALTER TABLE circle_member ADD CONSTRAINT ck_circle_member_frozen "
        "CHECK (NOT frozen OR (kind = 'user' AND source_id IS NULL))"
    )
    op.execute("DROP INDEX IF EXISTS uq_circle_tenant_name")
    op.execute("CREATE UNIQUE INDEX uq_circle_tenant_name ON circle (tenant_id, lower(btrim(name))) WHERE frozen_from_id IS NULL")
    op.execute("CREATE INDEX idx_circle_frozen_hash ON circle (frozen_from_id, member_hash) WHERE frozen_from_id IS NOT NULL")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_circle_frozen_hash")
    # Kopien bleiben (Protokolle behalten ihren Leserkreis), Namen eindeutig machen
    op.execute(
        "UPDATE circle SET name = left(btrim(name), 100) || ' (' || id || ')' WHERE frozen_from_id IS NOT NULL"
    )
    op.execute("DROP INDEX IF EXISTS uq_circle_tenant_name")
    op.execute("CREATE UNIQUE INDEX uq_circle_tenant_name ON circle (tenant_id, lower(btrim(name)))")
    op.execute("ALTER TABLE circle_member DROP CONSTRAINT IF EXISTS ck_circle_member_frozen")
    op.execute("ALTER TABLE circle_member DROP COLUMN IF EXISTS frozen")
