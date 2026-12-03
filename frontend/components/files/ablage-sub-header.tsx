"use client";

import type { Route } from "next";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { formatInteger } from "@/lib/utils/format";

// Kopf der Unterseiten «Verlauf» und «Papierkorb» von Fotos und Dateien (Design 53288f050355):
// Titel mit Zähler, ein Satz Beschreibung, rechts «‹ Fotos» bzw. «‹ Dateien» zurück.
export function AblageSubHeader({
  area,
  title,
  count,
  description,
}: {
  area: "photos" | "files";
  title: string;
  /** null: unbekannt (lädt) oder ohne Gesamtzahl (Verlauf mit «Mehr laden»). */
  count: number | null;
  description: string;
}) {
  const t = useTranslations("files.ablage");
  const locale = useLocale();
  return (
    <div className="page-header">
      <div>
        <div className="ablage-title-row">
          <h1 className="page-title">{title}</h1>
          {count !== null ? <span className="ablage-count">{formatInteger(count, locale)}</span> : null}
        </div>
        <p className="muted">{description}</p>
      </div>
      <div className="table-toolbar-actions">
        <Link className="button-secondary ablage-back" href={`/${area}` as Route}>
          {t(area === "photos" ? "backToPhotos" : "backToFiles")}
        </Link>
      </div>
    </div>
  );
}
