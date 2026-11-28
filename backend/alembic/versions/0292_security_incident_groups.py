"""Sicherheitsbereich 1.7: mehrere Regeln pro Vorfall und Vorfall-Aktionen.

Bündelung (Plan 2026-11-23 Abschnitt 1.7, User-Entscheid 2026-11-27 F3 a): Regeln, die dieselbe
Quelle oder dasselbe Konto betreffen, landen in **einem** offenen Vorfall. Schlüssel dafür ist
``group_key`` (app/auth_security/incidents.py::group_key_for):

- ``net:<pseudonym>``     Password Spraying, viele Fehlversuche aus einem Netz, mandantenübergreifend
- ``account:<pseudonym>`` Konto unter Beschuss
- ``admin:<id>``          Admin-MFA-Fehler und Admin-Anmeldung von neuem Gerät
- ``tenant:<id>``         viele Konten eines Mandanten
- ``key:<rule_key>``      plattformweite Regeln (Stuffing, Sperren, Limiter) bleiben je Regel einzeln

``rules`` hält alle Regeln eines Vorfalls; ``rule``/``rule_key`` bleiben die erste (Titel, Fenster).
Der Partial-Unique-Index wechselt von ``rule_key`` auf ``group_key``.

Bestand: offene Vorfälle mit gleichem Gruppenschlüssel werden in den ältesten zusammengeführt (Zeitleiste,
Notizen und Sperren wandern mit, Zeitleisten-Eintrag «zusammengeführt» mit der alten Nummer), sonst
scheiterte der neue Unique-Index. Abgeschlossene Vorfälle bleiben, wie sie sind.

Neue Zeitleisten-Arten: ``merged``, ``rule_added`` (weitere Regel gebündelt) und die Vorfall-Aktionen
``tenant_notified``, ``device_revoked``, ``sessions_revoked``, ``self_confirmed``.

Revision ID: 0292_security_incident_groups
Revises: 0291_backup_local_schedule_probe
Create Date: 2026-11-27
"""

from __future__ import annotations

from alembic import op

revision = "0292_security_incident_groups"
down_revision = "0291_backup_local_schedule_probe"
branch_labels = None
depends_on = None

OLD_KINDS = "'triggered', 'retriggered', 'cleared', 'escalated', 'status', 'assigned', 'note', 'block'"
NEW_KINDS = OLD_KINDS + ", 'merged', 'rule_added', 'tenant_notified', 'device_revoked', 'sessions_revoked', 'self_confirmed'"

GROUP_EXPR = """
    CASE
        WHEN rule IN ('spraying', 'network', 'cross_tenant') AND subject ~ '^[0-9a-f]{4,64}$' THEN 'net:' || subject
        WHEN rule = 'account_attack' AND subject ~ '^[0-9a-f]{4,64}$' THEN 'account:' || subject
        WHEN rule IN ('admin_mfa', 'admin_new_device') AND subject ~ '^[0-9]{1,18}$' THEN 'admin:' || subject
        WHEN rule = 'tenant' AND subject ~ '^[0-9]{1,18}$' THEN 'tenant:' || subject
        ELSE 'key:' || rule_key
    END
"""


# Offene Vorfälle derselben Gruppe in den ältesten zusammenführen (eigene Konstante, damit der Test
# tests/test_security_incident_actions_17.py denselben Ablauf gegen einen Bestand prüfen kann).
MERGE_STATEMENTS = (
    """
        CREATE TEMP TABLE _incident_merge ON COMMIT DROP AS
        SELECT d.id AS dup_id, k.keep_id
          FROM security_incident d
          JOIN (SELECT group_key, min(id) AS keep_id FROM security_incident
                 WHERE status IN ('new', 'in_progress') GROUP BY group_key HAVING count(*) > 1) k
            ON k.group_key = d.group_key
         WHERE d.status IN ('new', 'in_progress') AND d.id <> k.keep_id
        """,
    """
        UPDATE security_incident k SET
            rules = (SELECT array_agg(DISTINCT r ORDER BY r) FROM (
                        SELECT unnest(k.rules) AS r
                        UNION SELECT unnest(d.rules) FROM security_incident d JOIN _incident_merge m ON m.dup_id = d.id WHERE m.keep_id = k.id) x),
            severity = CASE WHEN k.severity = 'critical' OR EXISTS (
                        SELECT 1 FROM security_incident d JOIN _incident_merge m ON m.dup_id = d.id WHERE m.keep_id = k.id AND d.severity = 'critical')
                       THEN 'critical' ELSE k.severity END,
            status = CASE WHEN k.status = 'in_progress' OR EXISTS (
                        SELECT 1 FROM security_incident d JOIN _incident_merge m ON m.dup_id = d.id WHERE m.keep_id = k.id AND d.status = 'in_progress')
                       THEN 'in_progress' ELSE k.status END,
            first_seen_at = LEAST(k.first_seen_at, (SELECT min(d.first_seen_at) FROM security_incident d JOIN _incident_merge m ON m.dup_id = d.id WHERE m.keep_id = k.id)),
            last_triggered_at = GREATEST(k.last_triggered_at, (SELECT max(d.last_triggered_at) FROM security_incident d JOIN _incident_merge m ON m.dup_id = d.id WHERE m.keep_id = k.id)),
            trigger_count = k.trigger_count + (SELECT sum(d.trigger_count) FROM security_incident d JOIN _incident_merge m ON m.dup_id = d.id WHERE m.keep_id = k.id),
            active = k.active OR EXISTS (SELECT 1 FROM security_incident d JOIN _incident_merge m ON m.dup_id = d.id WHERE m.keep_id = k.id AND d.active),
            assignee_admin_id = COALESCE(k.assignee_admin_id, (SELECT d.assignee_admin_id FROM security_incident d JOIN _incident_merge m ON m.dup_id = d.id
                                                               WHERE m.keep_id = k.id AND d.assignee_admin_id IS NOT NULL ORDER BY d.id LIMIT 1)),
            acknowledged_at = LEAST(k.acknowledged_at, (SELECT min(d.acknowledged_at) FROM security_incident d JOIN _incident_merge m ON m.dup_id = d.id WHERE m.keep_id = k.id)),
            updated_at = now()
         WHERE k.id IN (SELECT keep_id FROM _incident_merge)
        """,
    "UPDATE security_incident_activity a SET incident_id = m.keep_id FROM _incident_merge m WHERE a.incident_id = m.dup_id",
    "INSERT INTO security_incident_activity (incident_id, kind, from_value, to_value) "
    "SELECT m.keep_id, 'merged', 'INC-' || CASE WHEN m.dup_id < 10000 THEN lpad(m.dup_id::text, 4, '0') ELSE m.dup_id::text END, d.rule FROM _incident_merge m JOIN security_incident d ON d.id = m.dup_id",
    "DELETE FROM security_incident WHERE id IN (SELECT dup_id FROM _incident_merge)",
    "DROP TABLE _incident_merge",
)


def upgrade() -> None:
    op.execute("ALTER TABLE security_incident ADD COLUMN group_key text")
    op.execute("ALTER TABLE security_incident ADD COLUMN rules text[]")
    op.execute(f"UPDATE security_incident SET group_key = {GROUP_EXPR}, rules = ARRAY[rule]")  # sql-ok: fester Ausdruck aus dieser Migration

    op.execute("ALTER TABLE security_incident_activity DROP CONSTRAINT ck_security_incident_activity_kind")
    op.execute(f"ALTER TABLE security_incident_activity ADD CONSTRAINT ck_security_incident_activity_kind CHECK (kind IN ({NEW_KINDS}))")  # sql-ok: feste Liste
    # Offene Duplikate je Gruppe in den ältesten offenen Vorfall zusammenführen
    for statement in MERGE_STATEMENTS:
        op.execute(statement)

    op.execute("ALTER TABLE security_incident ALTER COLUMN group_key SET NOT NULL")
    op.execute("ALTER TABLE security_incident ALTER COLUMN rules SET NOT NULL")
    op.execute(
        "ALTER TABLE security_incident ADD CONSTRAINT ck_security_incident_group_key CHECK (length(group_key) <= 220 AND cardinality(rules) >= 1)"
    )
    op.execute("DROP INDEX IF EXISTS uq_security_incident_open_key")
    op.execute(
        "CREATE UNIQUE INDEX uq_security_incident_open_group ON security_incident (group_key) WHERE status IN ('new', 'in_progress')"
    )
    op.execute("CREATE INDEX idx_security_incident_group_closed ON security_incident (group_key, closed_at DESC)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_security_incident_group_closed")
    op.execute("DROP INDEX IF EXISTS uq_security_incident_open_group")
    # Vor 0292 nur ein offener Vorfall je Regelschlüssel: gebündelte Vorfälle behalten die erste Regel
    op.execute(
        "CREATE UNIQUE INDEX uq_security_incident_open_key ON security_incident (rule_key) WHERE status IN ('new', 'in_progress')"
    )
    op.execute(f"DELETE FROM security_incident_activity WHERE kind NOT IN ({OLD_KINDS})")  # sql-ok: feste Liste
    op.execute("ALTER TABLE security_incident_activity DROP CONSTRAINT ck_security_incident_activity_kind")
    op.execute(f"ALTER TABLE security_incident_activity ADD CONSTRAINT ck_security_incident_activity_kind CHECK (kind IN ({OLD_KINDS}))")  # sql-ok: feste Liste
    op.execute("ALTER TABLE security_incident DROP CONSTRAINT ck_security_incident_group_key")
    op.execute("ALTER TABLE security_incident DROP COLUMN rules")
    op.execute("ALTER TABLE security_incident DROP COLUMN group_key")
