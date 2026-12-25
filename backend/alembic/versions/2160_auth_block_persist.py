"""Login-Sperren und Wiederholungs-Historie zusätzlich in der Datenbank (1.19).

Die Sperren des Anmeldeschutzes (Stufe 4 automatisch, Stufe 5 manuell, Netz-Fingerprint;
app/auth_security/blocks.py) lagen nur in Redis. Redis läuft im Release-Stack flüchtig (tmpfs,
``save ""``/``appendonly no``) - jeder Neustart bzw. Deploy hob alle Sperren auf und setzte die
Eskalation (Dauer je Wiederholung in 7 Tagen) zurück. Entscheid 25.12.2026: Redis bleibt flüchtig,
Sperren und Historie liegen zusätzlich hier. Redis bleibt der schnelle Lesepfad; fehlt dort der
Abgleich-Merker (Kaltstart, Redis-Neustart), lädt ``blocks.py`` die aktiven Sperren nach.

- ``auth_source_block``: je Pseudonym höchstens eine Sperre (aufgehoben = Zeile gelöscht; der Verlauf
  steht in ``auth_event`` ``block.set``/``block.clear``). Nur Pseudonyme (HMAC, 16 bzw. 24 Hex-Zeichen),
  nie eine Adresse. ``admin_id``/``incident_id`` bewusst ohne Fremdschlüssel: die Sperre gilt
  unabhängig davon, ob das Admin-Konto oder der Vorfall (Aufbewahrung) noch existiert, und das
  Setzen läuft in einer eigenen Session (eine noch nicht bestätigte Zeile der Anfrage wäre dort
  unsichtbar).
- ``auth_block_history``: Wiederholungszähler je gesperrtem Pseudonym, 7 Tage ab der letzten Sperre.

Plattformdaten ohne Mandant (rls_global_tables.json). RLS mit einer Policy nur für den
Systemkontext (``hocx_rls_tenant() IS NULL``): eine an einen Mandanten gebundene Session sieht
und schreibt nichts. hocx_app hat DML über die Default-Privilegien; Connector und Assistent
(hocx_connector/hocx_assistant) bekommen keine Rechte. Aufräumen im Job ``auth_security_maintenance``.

Revision ID: 2160_auth_block_persist
Revises: 2150_supplier_invoice_discount
Create Date: 2026-12-25
"""

from alembic import op

revision = "2160_auth_block_persist"
down_revision = "2150_supplier_invoice_discount"
branch_labels = None
depends_on = None

SYSTEM_ONLY = "((SELECT public.hocx_rls_tenant()) IS NULL)"
TABLES = ("auth_source_block", "auth_block_history")
SUBJECT_CHECK = "subject ~ '^[0-9a-f]{16}$' OR subject ~ '^[0-9a-f]{24}$'"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE auth_source_block (
            subject text PRIMARY KEY,
            scope text NOT NULL,
            stage smallint NOT NULL,
            manual boolean NOT NULL,
            reason text NOT NULL,
            minutes integer NOT NULL,
            repeat_count integer NOT NULL DEFAULT 0,
            admin_id bigint,
            incident_id bigint,
            created_at timestamptz NOT NULL,
            until timestamptz NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_auth_source_block_subject CHECK ({SUBJECT_CHECK}),
            CONSTRAINT ck_auth_source_block_scope CHECK (scope IN ('source', 'net', 'net_fp')),
            CONSTRAINT ck_auth_source_block_stage CHECK (stage IN (4, 5) AND manual = (stage = 5)),
            CONSTRAINT ck_auth_source_block_reason CHECK (length(reason) BETWEEN 1 AND 200),
            CONSTRAINT ck_auth_source_block_minutes CHECK (minutes BETWEEN 1 AND 43200),
            CONSTRAINT ck_auth_source_block_until CHECK (until > created_at)
        )
        """  # sql-ok: feste Prüfausdrücke aus diesem Modul
    )
    op.execute("CREATE INDEX idx_auth_source_block_until ON auth_source_block (until)")
    op.execute(
        f"""
        CREATE TABLE auth_block_history (
            subject text PRIMARY KEY,
            repeat_count integer NOT NULL,
            expires_at timestamptz NOT NULL,
            CONSTRAINT ck_auth_block_history_subject CHECK ({SUBJECT_CHECK}),
            CONSTRAINT ck_auth_block_history_repeat CHECK (repeat_count >= 1)
        )
        """  # sql-ok: feste Prüfausdrücke aus diesem Modul
    )
    op.execute("CREATE INDEX idx_auth_block_history_expires ON auth_block_history (expires_at)")
    for table in TABLES:
        op.execute(f"CREATE POLICY system_only ON public.{table} FOR ALL USING {SYSTEM_ONLY} WITH CHECK {SYSTEM_ONLY}")  # sql-ok: feste Bezeichner und Policy-Ausdrücke
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname
        # Nur die App (über Default-Privilegien); Connector/Assistent ausdrücklich nicht
        op.execute(
            "DO $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_connector') THEN "
            f"REVOKE ALL ON public.{table} FROM hocx_connector; END IF; "
            "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_assistant') THEN "
            f"REVOKE ALL ON public.{table} FROM hocx_assistant; END IF; END $$"
        )  # sql-ok: fester Tabellenname


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")  # sql-ok: feste Tabellennamen
