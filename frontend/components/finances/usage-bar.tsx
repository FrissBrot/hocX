"use client";

import { useTranslations } from "next-intl";

// Design-Schliff 1.18: die Spalte «Ausnutzung» der Budget-Tabellen zeigt den vom Backend gelieferten
// Ausnutzungsgrad als schmalen Fortschrittsbalken mit Prozentwert. Rein visuell – gerechnet wird nichts
// im Client. `permille` ist der vom Server berechnete Promille-Wert (null = kein Budget), `overBudget`
// die Server-Flagge für Überschreitung (nur Aufwand).
export function UsageBar({ permille, overBudget = false }: { permille: number | null; overBudget?: boolean }) {
  const t = useTranslations("finances");
  if (permille === null) return <span className="muted">–</span>;
  const percent = Math.round(permille / 10);
  const width = Math.min(Math.max(percent, 0), 100);
  const state = overBudget ? " budget-usage-over" : percent >= 100 ? " budget-usage-full" : "";
  return (
    <span className={`budget-usage${state}`} role="img" aria-label={t("budget.schliff.usageAria", { percent })}>
      <span className="budget-usage-bar">
        <i style={{ width: `${width}%` }} />
      </span>
      <span>{`${percent}%`}</span>
    </span>
  );
}
