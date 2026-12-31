"use client";

// Sammelstatus der Texterkennung (1.19, Design Nr. 85) in Abo & Nutzung › Speicher: wie viele Dateien
// schon gelesen sind, dazu durchsuchbar / kein Text / nicht lesbar. Nur Zahlen des eigenen Mandanten.
import { useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { StatTile } from "@/components/ui/stat-tile";
import { browserApiFetch } from "@/lib/api/client";
import { formatInteger } from "@/lib/utils/format";

export type TextRecognitionSummary = { searchable: number; no_text: number; unreadable: number; pending: number; read: number; total: number };

export function TextRecognitionCard() {
  const t = useTranslations("tenantSettings.storageTab.textRecognition");
  const locale = useLocale();
  const titleId = useId();
  const [data, setData] = useState<TextRecognitionSummary | null>(null);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<TextRecognitionSummary>("/api/storage/text-recognition")
      .then((result) => { if (!cancelled) setData(result); })
      .catch(() => { if (!cancelled) setData(null); });
    return () => { cancelled = true; };
  }, []);

  // Ohne Dateien oder ohne Antwort bleibt die Karte weg (nichts zu berichten)
  if (!data || data.total === 0) return null;
  const n = (value: number) => formatInteger(value, locale);
  const percent = Math.round((data.read / data.total) * 100);
  const running = data.pending > 0;

  return (
    <section className="card tenant-storage-card" aria-labelledby={titleId}>
      <div className="tenant-plan-head tenant-storage-head">
        <div className="tenant-plan-title">
          <span className="eyebrow">{t("eyebrow")}</span>
          <h2 id={titleId} className="tenant-charges-heading">{t("title")}</h2>
        </div>
        <Badge variant={running ? "info" : "success"} dot>{running ? t("running") : t("done")}</Badge>
      </div>
      <div className="tenant-text-ocr-progress">
        <strong>{t("progress", { read: n(data.read), total: n(data.total) })}</strong>
        <span className="muted num">{t("percent", { percent })}</span>
      </div>
      <div className="tenant-text-ocr-bar" role="img" aria-label={t("percent", { percent })}>
        <span style={{ width: `${percent}%` }} />
      </div>
      <p className="muted">{t("note")}</p>
      <div className="tenant-text-ocr-tiles">
        <StatTile label={t("searchable")} value={<span className="num">{n(data.searchable)}</span>} />
        <StatTile label={t("noText")} value={<span className="num">{n(data.no_text)}</span>} />
        <StatTile label={t("unreadable")} value={<span className="num">{n(data.unreadable)}</span>} />
      </div>
    </section>
  );
}
