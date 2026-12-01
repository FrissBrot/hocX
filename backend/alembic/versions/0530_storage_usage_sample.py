"""Tägliche Speichermessung je Mandant und Kategorie, Plattform-Summen und Speicher-Einstellungen (hocX 1.11).

- ``tenant_storage_sample``: ein Wert je Mandant, Tag und Kategorie (Fotos, Videos, Video-Kopien,
  Dateien, Protokoll-PDFs, Papierkorb, übrige; dieselbe Einteilung wie ``StorageService``).
  Mandantendaten: ``tenant_id NOT NULL`` + RLS im selben Change (SECURITY-RULES 2.1). Geschrieben
  vom Job ``storage_usage_sample`` im Systemkontext; die Vereinsseite «Abo & Nutzung» liest nur den
  eigenen Mandanten (Verlauf 12 Monate, Prognose).
- ``platform_storage_sample``: plattformweite Tageswerte (Summe Verbrauch, verkauftes Kontingent,
  Kapazität, Datenbank, Objektspeicher je Namensraum) ohne Mandantenbezug - getrennt von den
  Mandanten-Zeilen, damit die Plattform-Summen keine RLS brauchen.
- ``tenant_storage_month_source``: je Mandant und Monat (Erstellmonat heute vorhandener Dateien) die
  grössten Beiträge je Art (Termin, Album, Abgabe-Auftrag, Protokoll) und Summen (alle, Fotos,
  Cloud-Import) - vom Job vorberechnet, damit «Der Sprung im Juli kommt vor allem von …» ohne
  Live-Summe über alle Dateien auskommt. Nur IDs und Bytes, keine Titel oder Personendaten; RLS.
- ``platform_storage_settings``: genau eine Zeile (id = 1) mit den Werten aus dem Adminportal
  (Preis je TB und Monat bei externem S3, Faktor für den Überbuchungs-Hinweis, Reichweite in
  Tagen, ab der ein Hinweis erscheint). Preise stehen bewusst nicht im Code.

Revision ID: 0530_storage_usage_sample
Revises: 0491_privacy_breach_guard
Create Date: 2026-12-01
"""

from __future__ import annotations

from alembic import op

revision = "0530_storage_usage_sample"
down_revision = "0491_privacy_breach_guard"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
CATEGORIES = "('photos', 'videos', 'video_copies', 'files', 'protocols', 'trash', 'other')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE tenant_storage_sample (
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            day date NOT NULL,
            category text NOT NULL CHECK (category IN {CATEGORIES}),
            bytes bigint NOT NULL CHECK (bytes >= 0),
            computed_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, day, category)
        )
        """  # sql-ok: feste Kategorienliste aus dem Code
    )
    op.execute("CREATE INDEX idx_tenant_storage_sample_day ON tenant_storage_sample (day)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.tenant_storage_sample FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.tenant_storage_sample ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE TABLE tenant_storage_month_source (
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            month date NOT NULL,
            kind text NOT NULL CHECK (kind IN ('total', 'photos', 'cloud_import', 'event', 'album', 'assignment', 'protocol')),
            ref text NOT NULL DEFAULT '',
            bytes bigint NOT NULL CHECK (bytes >= 0),
            computed_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, month, kind, ref)
        )
        """
    )
    op.execute(f"CREATE POLICY tenant_isolation ON public.tenant_storage_month_source FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.tenant_storage_month_source ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE TABLE platform_storage_sample (
            day date NOT NULL,
            metric text NOT NULL,
            bytes bigint NOT NULL CHECK (bytes >= 0),
            computed_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (day, metric)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE platform_storage_settings (
            id integer PRIMARY KEY CHECK (id = 1),
            price_rp_per_tb_month integer CHECK (price_rp_per_tb_month IS NULL OR price_rp_per_tb_month BETWEEN 0 AND 100000000),
            oversell_factor numeric(5, 2) NOT NULL DEFAULT 1.5 CHECK (oversell_factor BETWEEN 0.5 AND 20),
            runway_warn_days integer NOT NULL DEFAULT 90 CHECK (runway_warn_days BETWEEN 7 AND 730),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("INSERT INTO platform_storage_settings (id) VALUES (1)")
    for table in ("tenant_storage_sample", "tenant_storage_month_source", "platform_storage_sample"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.{table} TO hocx_app")  # sql-ok: feste Tabellennamen
    op.execute("GRANT SELECT, UPDATE ON TABLE public.platform_storage_settings TO hocx_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS platform_storage_settings")
    op.execute("DROP TABLE IF EXISTS platform_storage_sample")
    op.execute("DROP TABLE IF EXISTS tenant_storage_month_source")
    op.execute("DROP TABLE IF EXISTS tenant_storage_sample")
