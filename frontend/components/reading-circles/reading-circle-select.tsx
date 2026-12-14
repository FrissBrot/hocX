"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { SearchableSelect } from "@/components/ui/searchable-select";
import { browserApiFetch } from "@/lib/api/client";
import type { CircleRead } from "@/types/api";

/** Lesekreise des Mandanten (inkl. archivierter, damit ein gesetzter archivierter Kreis seinen
 * Namen behält). `enabled=false`: nichts laden. null = lädt noch, [] nach einem Ladefehler. */
export function useReadingCircles(enabled: boolean): { circles: CircleRead[] | null; failed: boolean } {
  const [circles, setCircles] = useState<CircleRead[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    browserApiFetch<CircleRead[]>("/api/reading-circles?include_archived=true")
      .then((loaded) => { if (!cancelled) setCircles(loaded ?? []); })
      .catch(() => { if (!cancelled) { setCircles([]); setFailed(true); } });
    return () => { cancelled = true; };
  }, [enabled]);
  return { circles, failed };
}

type SelectProps = {
  circles: CircleRead[];
  value: string | null;
  onChange: (circleId: string | null) => void;
  disabled?: boolean;
  labelledBy?: string;
};

/** Auswahl «Kein Lesekreis (bisherige Regel)» + aktive Lesekreise; ein gesetzter archivierter
 * Kreis bleibt sichtbar (mit Zusatz), lässt sich aber nicht neu wählen. */
export function ReadingCircleSelect({ circles, value, onChange, disabled = false, labelledBy }: SelectProps) {
  const t = useTranslations("protocols.readingCircle");
  const options = circles.filter((circle) => !circle.archived || circle.id === value);
  return (
    <SearchableSelect
      options={options}
      getId={(circle) => circle.id}
      getLabel={(circle) => (circle.archived
        ? t("archivedOption", { name: circle.name })
        : circle.source ? t("fromListOption", { name: circle.name }) : circle.name)}
      isOptionSelectable={(circle) => !circle.archived}
      value={value}
      onChange={(circle) => onChange(circle ? circle.id : null)}
      nullLabel={t("none")}
      disabled={disabled}
      triggerProps={labelledBy ? { "aria-labelledby": labelledBy } : undefined}
    />
  );
}

/** Link auf die Verwaltung (nur mit reading_circles.manage). */
export function ReadingCircleManageLink() {
  const t = useTranslations("protocols.readingCircle");
  return (
    <a className="help-popover-link" href="/users/reading-circles">
      {t("manageLink")}
    </a>
  );
}
