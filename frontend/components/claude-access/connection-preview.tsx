"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { previewClaudeConfig } from "@/lib/claude-access/api";
import type { ClaudeConnectionConfig, ClaudePreview } from "@/lib/claude-access/types";
import { formatInteger } from "@/lib/utils/format";

/**
 * «Was Claude sehen würde»: dieselbe Policy wie beim Abruf, nur im Zählmodus (Plan Abschnitt 6),
 * plus ein Beispielprotokoll nach der Maskierung.
 */
// Bereiche von 1.10 mit einer einfachen Zahl (Reihenfolge wie in der Zusammenfassung)
const EXTRA_AREAS = ["files", "submissions", "todos", "events"] as const;

export function ConnectionPreview({ config }: { config: ClaudeConnectionConfig }) {
  const t = useTranslations("claudeAccess.preview");
  const locale = useLocale();
  const [preview, setPreview] = useState<ClaudePreview | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(true);
  const key = JSON.stringify(config);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setFailed(false);
    previewClaudeConfig(JSON.parse(key) as ClaudeConnectionConfig)
      .then((loaded) => {
        if (!cancelled) setPreview(loaded);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [key]);

  const protocols = preview?.counts.protocols ?? 0;
  const photos = preview?.counts.photos ?? 0;

  return (
    <section className="claude-preview" aria-labelledby="claude-preview-title" aria-busy={loading}>
      <h4 id="claude-preview-title" className="claude-preview-title">{t("title")}</h4>
      {loading ? <p className="muted" role="status">{t("loading")}</p> : null}
      {failed ? <StatusBanner tone="error" message={t("failed")} /> : null}
      {!loading && preview ? (
        <>
          <ul className="claude-preview-counts">
            {config.protocols ? <li>{t("protocols", { count: protocols, formatted: formatInteger(protocols, locale) })}</li> : null}
            {config.photos ? (
              <li>
                {t("photos", { count: photos, formatted: formatInteger(photos, locale) })}{" "}
                <span className="muted">{config.photos.allow_originals ? t("photosOriginals") : t("photosReduced")}</span>
              </li>
            ) : null}
            {EXTRA_AREAS.filter((area) => config[area]).map((area) => {
              const count = preview.counts[area] ?? 0;
              return <li key={area}>{t(area, { count, formatted: formatInteger(count, locale) })}</li>;
            })}
          </ul>
          {preview.sample?.markdown ? (
            <figure className="claude-preview-sample">
              <figcaption className="field-label">{t("sample", { title: preview.sample.title })}</figcaption>
              <pre className="claude-preview-markdown" tabIndex={0} aria-label={t("sample", { title: preview.sample.title })}>
                {preview.sample.markdown}
              </pre>
            </figure>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
