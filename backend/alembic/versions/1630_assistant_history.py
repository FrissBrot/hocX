"""KI-Assistent Verlauf (hocX 1.17, Paket 5 «Verlauf»)

Plan: audit-reports/plans/release-1.17/ki-assistent-A2-B-PRUEFUNG.md Abschnitt 3 «Verlauf», Paketschnitt
Zeile 5, Entscheide Nutzer 14.12.2026 Punkt 7: Standard «aus» (Unterhaltung nur im offenen Fenster), die
Organisation kann 7 oder 30 Tage wählen, die Plattform setzt eine Obergrenze. Nur die Person selbst sieht
ihren Verlauf; er steht im persönlichen Datenexport, nicht im Export der Organisation.

1. **Einstellungen** («aus» als Standard):
   - ``assistant_tenant.history_days`` (0 / 7 / 30, Standard 0 = kein Verlauf; Recht settings.manage).
   - ``assistant_platform.history_max_days`` (0 / 7 / 30, Standard 30): Obergrenze der Plattform
     («Organisationen können kürzer wählen, nie länger»). Wirksam ist das Minimum.
2. **``assistant_conversation``** (Organisation, Person, Beginn, letzte Frage) und
   **``assistant_message``** (Frage und Antwort als gezeigter Stand: Text mit wieder eingesetzten
   Klarwerten, Quellen-Chips, Zahlen-Karte; Objekt-Kennungen und Werkzeugnamen für die erneute
   Prüfung beim Öffnen; Verweis auf die Zählzeile). **Nie gespeichert:** rohe Werkzeugergebnisse,
   pseudonymisierte Fassungen, Suchbegriffe, die Bestätigung «vertraulich».
   - ``tenant_id`` NOT NULL + RLS ``tenant_isolation`` (SECURITY-RULES §2.1); die Person steht in jeder
     Abfrage (``app/assistant/history.py``). Die Nachricht hängt mit (Unterhaltung, Mandant, Person) an
     ihrer Unterhaltung: eine Nachricht kann nie in der Unterhaltung einer anderen Person liegen.
   - Person gelöscht / Organisation gelöscht -> Kaskade. Löschen nach Ablauf und nach Verkürzen der
     Frist: Job ``assistant_cleanup`` (und sofort beim Speichern der Einstellung).
   - Nur ``hocx_app`` hat Rechte (Standardrechte neuer Tabellen); die Werkzeug-Rollen ``hocx_connector``
     und ``hocx_assistant`` erhalten keine - der Assistent liest seinen eigenen Verlauf nie über Werkzeuge.

Revision ID: 1630_assistant_history
Revises: 1650_remove_word_import
Create Date: 2026-12-15
"""

from alembic import op

revision = "1630_assistant_history"
down_revision = "1650_remove_word_import"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
TENANT_TABLES = ("assistant_conversation", "assistant_message")


def upgrade() -> None:
    op.execute(
        "ALTER TABLE assistant_tenant ADD COLUMN history_days smallint NOT NULL DEFAULT 0, "
        "ADD CONSTRAINT ck_assistant_tenant_history_days CHECK (history_days IN (0, 7, 30))"
    )
    op.execute(
        "ALTER TABLE assistant_platform ADD COLUMN history_max_days smallint NOT NULL DEFAULT 30, "
        "ADD CONSTRAINT ck_assistant_platform_history_max_days CHECK (history_max_days IN (0, 7, 30))"
    )
    op.execute(
        """
        CREATE TABLE assistant_conversation (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            user_id bigint NOT NULL,
            started_at timestamptz NOT NULL DEFAULT now(),
            last_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_assistant_conversation_public_id UNIQUE (public_id),
            CONSTRAINT uq_assistant_conversation_owner UNIQUE (id, tenant_id, user_id),
            CONSTRAINT fk_assistant_conversation_user FOREIGN KEY (tenant_id, user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX idx_assistant_conversation_owner ON assistant_conversation (tenant_id, user_id, last_at DESC)")
    op.execute("CREATE INDEX idx_assistant_conversation_last_at ON assistant_conversation (last_at)")
    op.execute(
        """
        CREATE TABLE assistant_message (
            id bigserial PRIMARY KEY,
            conversation_id bigint NOT NULL,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            user_id bigint NOT NULL,
            at timestamptz NOT NULL DEFAULT now(),
            kind text NOT NULL,
            question text NOT NULL,
            answer jsonb NOT NULL,
            confidential boolean NOT NULL DEFAULT false,
            objects jsonb NOT NULL DEFAULT '[]'::jsonb,
            tools text[] NOT NULL DEFAULT '{}'::text[],
            question_id bigint REFERENCES assistant_question(id) ON DELETE SET NULL,
            CONSTRAINT fk_assistant_message_conversation FOREIGN KEY (conversation_id, tenant_id, user_id)
                REFERENCES assistant_conversation (id, tenant_id, user_id) ON DELETE CASCADE,
            CONSTRAINT fk_assistant_message_user FOREIGN KEY (tenant_id, user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_assistant_message_kind CHECK (kind ~ '^[a-z_]{1,32}$'),
            CONSTRAINT ck_assistant_message_question CHECK (length(question) BETWEEN 1 AND 4000),
            CONSTRAINT ck_assistant_message_answer CHECK (jsonb_typeof(answer) = 'object'),
            CONSTRAINT ck_assistant_message_objects CHECK (jsonb_typeof(objects) = 'array' AND jsonb_array_length(objects) <= 500),
            CONSTRAINT ck_assistant_message_tools CHECK (cardinality(tools) <= 50)
        )
        """
    )
    op.execute("CREATE INDEX idx_assistant_message_conversation ON assistant_message (conversation_id, at)")
    op.execute("CREATE INDEX idx_assistant_message_owner ON assistant_message (tenant_id, user_id)")
    op.execute("CREATE INDEX idx_assistant_message_at ON assistant_message (at)")
    op.execute("CREATE INDEX idx_assistant_message_question ON assistant_message (question_id) WHERE question_id IS NOT NULL")
    for table in TENANT_TABLES:
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Bezeichner und Policy-Ausdrücke
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS assistant_message")
    op.execute("DROP TABLE IF EXISTS assistant_conversation")
    op.execute("ALTER TABLE assistant_platform DROP CONSTRAINT IF EXISTS ck_assistant_platform_history_max_days, "
               "DROP COLUMN IF EXISTS history_max_days")
    op.execute("ALTER TABLE assistant_tenant DROP CONSTRAINT IF EXISTS ck_assistant_tenant_history_days, DROP COLUMN IF EXISTS history_days")
