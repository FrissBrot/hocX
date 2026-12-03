"use client";

import { useCallback, useState } from "react";
import { useTranslations } from "next-intl";

import { AblageSubHeader } from "./ablage-sub-header";
import { TrashContent, type TrashArea } from "./trash-modal";

/** Papierkorb als eigene Seite je Bereich (/photos/trash, /files/trash; Design 53288f050355). */
export function TrashPageView({ area }: { area: TrashArea }) {
  const t = useTranslations("files.ablage");
  const [count, setCount] = useState<number | null>(null);
  const onCount = useCallback((value: number) => setCount(value), []);
  return (
    <div className="grid ablage-trash-page">
      <AblageSubHeader
        area={area}
        title={t("trashTitle")}
        count={count}
        description={t(area === "photos" ? "trashDescriptionPhotos" : "trashDescriptionFiles")}
      />
      <section className="section-card">
        <TrashContent area={area} onCount={onCount} />
      </section>
    </div>
  );
}
