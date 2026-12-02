"""Verzeichnis der Datenschutzverletzungen im Plattform-Admin (DSV Art. 15, DSGVO Art. 33 Abs. 5)

Ersetzt die Vorlage aus RUNBOOK 28.6 (Verzeichnis ausserhalb der Anwendung). Eine Zeile je
Verletzung bzw. Verdacht, auch wenn sich der Verdacht nicht bestätigt. Keine Personendaten der
Betroffenen: nur Kategorien und Zahlen.

- ``privacy_breach`` (Plattformdaten, kein Mandantenbezug): Nummer ``JJJJ-NNN``, Zeitpunkte
  (Entdeckung = Beginn der Fristen, Eintritt von/bis), Quelle, Art und Schutzrichtungen, Rolle des
  Betreibers (Auftragsbearbeiter für Vereinsdaten / Verantwortlicher für eigene Daten),
  Datenkategorien, Zahlen, Ursache, Risiko mit Begründung, Massnahmen, Meldung an die Behörde und
  Information der Betroffenen (je Stand + Datum oder Grund für den Verzicht), Belege, Status,
  Abschluss. Lesen und Schreiben nur Owner-Admins (Route), jede Änderung im Audit-Log.
- ``privacy_breach_tenant``: betroffene Vereine. ``tenant_id`` wird bei der Löschung eines Vereins
  NULL, der Name bleibt als Abbild (``tenant_name``) - das Verzeichnis muss die Löschung überdauern.
  Je Verein Zeitpunkt der Meldung (Frist 48 h ab Entdeckung laut AVV Ziffer 9.3). RLS wie alle
  Tabellen mit ``tenant_id``: Plattform-Admin ohne Mandantenbindung sieht alle Zeilen, ein Verein
  nie fremde (gelesen wird die Tabelle nur im Plattform-Admin).
- Aufbewahrung: mindestens 2 Jahre ab der Meldung (DSV Art. 15 Abs. 4); festgelegt sind 5 Jahre ab
  Abschluss bzw. letzter Meldung (Job ``privacy_breach_retention``, services/privacy_breach_service.py).

Revision ID: 0431_privacy_breach
Revises: 0430_legal_notice_ack
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0431_privacy_breach"
down_revision = "0430_legal_notice_ack"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE privacy_breach (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            reference text NOT NULL,
            title text NOT NULL,
            status text NOT NULL DEFAULT 'suspected',
            discovered_at timestamptz NOT NULL,
            occurred_from timestamptz,
            occurred_until timestamptz,
            detection_source text NOT NULL DEFAULT 'other',
            detection_note text,
            nature text,
            breach_types text[] NOT NULL DEFAULT '{}',
            operator_role text NOT NULL DEFAULT 'processor',
            data_categories text[] NOT NULL DEFAULT '{}',
            sensitive_data text NOT NULL DEFAULT 'unknown',
            persons_estimate integer,
            records_estimate integer,
            cause text,
            risk_level text NOT NULL DEFAULT 'unknown',
            risk_assessment text,
            immediate_measures text,
            preventive_measures text,
            authority_status text NOT NULL DEFAULT 'open',
            authority_name text,
            authority_notified_at timestamptz,
            authority_note text,
            subjects_status text NOT NULL DEFAULT 'open',
            subjects_notified_at timestamptz,
            subjects_note text,
            evidence_ref text,
            responsible text,
            closed_at timestamptz,
            created_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_privacy_breach_reference UNIQUE (reference),
            CONSTRAINT ck_privacy_breach_reference CHECK (reference ~ '^[0-9]{4}-[0-9]{3,5}$'),
            CONSTRAINT ck_privacy_breach_title CHECK (length(title) BETWEEN 1 AND 200),
            CONSTRAINT ck_privacy_breach_status CHECK (status IN ('suspected', 'confirmed', 'contained', 'closed', 'dismissed')),
            CONSTRAINT ck_privacy_breach_closed CHECK ((status IN ('closed', 'dismissed')) = (closed_at IS NOT NULL)),
            CONSTRAINT ck_privacy_breach_period CHECK (occurred_until IS NULL OR occurred_from IS NULL OR occurred_until >= occurred_from),
            CONSTRAINT ck_privacy_breach_source CHECK (detection_source IN (
                'monitoring', 'security_incident', 'tenant', 'data_subject', 'subprocessor', 'third_party', 'internal', 'other')),
            CONSTRAINT ck_privacy_breach_types CHECK (breach_types <@ ARRAY['confidentiality', 'integrity', 'availability']::text[]),
            CONSTRAINT ck_privacy_breach_role CHECK (operator_role IN ('processor', 'controller', 'both')),
            CONSTRAINT ck_privacy_breach_categories CHECK (data_categories <@ ARRAY[
                'master_data', 'contact', 'protocol_content', 'financial', 'photos_location', 'submissions',
                'credentials', 'operator_customer', 'other']::text[]),
            CONSTRAINT ck_privacy_breach_sensitive CHECK (sensitive_data IN ('yes', 'no', 'unknown')),
            CONSTRAINT ck_privacy_breach_counts CHECK (coalesce(persons_estimate, 0) >= 0 AND coalesce(records_estimate, 0) >= 0),
            CONSTRAINT ck_privacy_breach_risk CHECK (risk_level IN ('unknown', 'none', 'low', 'medium', 'high')),
            CONSTRAINT ck_privacy_breach_authority CHECK (authority_status IN ('open', 'not_required', 'notified')),
            CONSTRAINT ck_privacy_breach_authority_at CHECK ((authority_status = 'notified') = (authority_notified_at IS NOT NULL)),
            CONSTRAINT ck_privacy_breach_subjects CHECK (subjects_status IN ('open', 'not_required', 'tenant', 'notified')),
            CONSTRAINT ck_privacy_breach_subjects_at CHECK ((subjects_status = 'notified') = (subjects_notified_at IS NOT NULL)),
            CONSTRAINT ck_privacy_breach_text CHECK (
                length(coalesce(detection_note, '')) <= 2000 AND length(coalesce(nature, '')) <= 5000
                AND length(coalesce(cause, '')) <= 5000 AND length(coalesce(risk_assessment, '')) <= 5000
                AND length(coalesce(immediate_measures, '')) <= 5000 AND length(coalesce(preventive_measures, '')) <= 5000
                AND length(coalesce(authority_name, '')) <= 200 AND length(coalesce(authority_note, '')) <= 2000
                AND length(coalesce(subjects_note, '')) <= 2000 AND length(coalesce(evidence_ref, '')) <= 2000
                AND length(coalesce(responsible, '')) <= 200)
        )
        """
    )
    op.execute("CREATE INDEX idx_privacy_breach_discovered ON privacy_breach (discovered_at DESC, id DESC)")
    op.execute(
        """
        CREATE TABLE privacy_breach_tenant (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            breach_id bigint NOT NULL REFERENCES privacy_breach(id) ON DELETE CASCADE,
            tenant_id bigint REFERENCES tenant(id) ON DELETE SET NULL,
            tenant_name text NOT NULL,
            persons_estimate integer,
            notified_at timestamptz,
            notified_recipients integer,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_privacy_breach_tenant UNIQUE (breach_id, tenant_id),
            CONSTRAINT ck_privacy_breach_tenant_name CHECK (length(tenant_name) BETWEEN 1 AND 300),
            CONSTRAINT ck_privacy_breach_tenant_persons CHECK (coalesce(persons_estimate, 0) >= 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_privacy_breach_tenant_tenant ON privacy_breach_tenant (tenant_id) WHERE tenant_id IS NOT NULL")
    op.execute(f"CREATE POLICY tenant_isolation ON public.privacy_breach_tenant FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.privacy_breach_tenant ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS privacy_breach_tenant")
    op.execute("DROP TABLE IF EXISTS privacy_breach")
