"""Unterauftragsbearbeiter 1.11: jede Mitteilung an die Vereine mit Momentaufnahme der Liste

Bisher wusste hocX nach «Vereine informieren» nur den Zeitpunkt (``subprocessor_list_state``),
nicht, WAS sich geändert hatte: gelöschte Einträge waren weg, geänderte Felder nicht mehr
erkennbar. Das Popup und die Mail zur Mitteilung zeigen ab 1.11 die Änderungen seit der letzten
Mitteilung («n neu, n geändert, n entfällt»).

``subprocessor_notice`` (Plattformdaten ohne Mandantenbezug und ohne Personendaten, wie
``subprocessor``): eine Zeile je Mitteilung mit

- ``snapshot``: die Liste zum Zeitpunkt der Mitteilung (öffentliche ID, Name, Zweck, Staat,
  Datenkategorien). Gelöschte Einträge bleiben darin erhalten, die Liste selbst kann weiter hart
  löschen (die öffentliche Seite zeigt nur den aktuellen Stand).
- ``changes``: der Unterschied zur vorherigen Mitteilung, beim Versand berechnet und danach
  unverändert - Popup und Mail zeigen genau, was den Vereinen mitgeteilt wurde.
- ``basis``: woraus die Änderungen stammen: ``snapshot`` (Vergleich mit der Momentaufnahme der
  vorherigen Mitteilung), ``timestamps`` (erste Mitteilung nach dem Update: neu/geändert aus
  ``created_at``/``updated_at`` gegen ``notified_at``, entfallene nicht bekannt) oder ``initial``
  (die Vereine wurden noch nie informiert: alle Einträge sind für sie neu).
- Die Benachrichtigungen verweisen über ``payload.notice_id`` (öffentliche ID) auf die Zeile; sie
  werden nach 90 Tagen gelöscht, die Mitteilung bleibt als Nachweis (``hocx_app`` darf nur lesen
  und anfügen, kein UPDATE/DELETE).

Revision ID: 0545_subprocessor_notice
Revises: 0493_finance_tx_protocol_fk
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op

revision = "0545_subprocessor_notice"
down_revision = "0493_finance_tx_protocol_fk"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE subprocessor_notice (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            sent_at timestamptz NOT NULL DEFAULT now(),
            sent_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            effective_date date,
            message text,
            basis text NOT NULL,
            snapshot jsonb NOT NULL DEFAULT '[]'::jsonb,
            changes jsonb NOT NULL DEFAULT '[]'::jsonb,
            CONSTRAINT ck_subprocessor_notice_basis CHECK (basis IN ('snapshot', 'timestamps', 'initial')),
            CONSTRAINT ck_subprocessor_notice_message CHECK (message IS NULL OR length(message) <= 500),
            CONSTRAINT ck_subprocessor_notice_snapshot CHECK (jsonb_typeof(snapshot) = 'array'),
            CONSTRAINT ck_subprocessor_notice_changes CHECK (jsonb_typeof(changes) = 'array')
        )
        """
    )
    op.execute("CREATE INDEX idx_subprocessor_notice_sent ON subprocessor_notice (sent_at DESC, id DESC)")
    # Nachweis: versandte Mitteilungen sind für die Laufzeitrolle nur lesbar und anfügbar
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON subprocessor_notice FROM hocx_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS subprocessor_notice")
