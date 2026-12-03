// Reine Hilfen für das Widget-Raster (12 Spalten) und «Anpassen». Ohne React, mit Vitest getestet.

import { DASHBOARD_SIZE_COLUMNS, type DashboardWidgetSize } from "@/lib/dashboard-catalog.generated";

import type { DashboardLayoutItem } from "./dashboard-types";

export const GRID_COLUMNS = 12;

/** Spaltenbreiten so, dass jede Zeile voll wird: passt das nächste Widget nicht mehr in die Zeile,
 * bekommt das letzte der Zeile den Rest (keine Lücken, Doc «Das Layout hat keine Lücken»). */
export function packSpans(sizes: DashboardWidgetSize[]): number[] {
  const spans = sizes.map((size) => DASHBOARD_SIZE_COLUMNS[size]);
  let row = 0;
  let last = -1;
  spans.forEach((span, index) => {
    if (row + span > GRID_COLUMNS && last >= 0) {
      spans[last] += GRID_COLUMNS - row;
      row = 0;
    }
    row += span;
    last = index;
    if (row === GRID_COLUMNS) row = 0;
  });
  if (row > 0 && last >= 0) spans[last] += GRID_COLUMNS - row;
  return spans;
}

/** Widget um `delta` Plätze verschieben (Grenzen werden eingehalten). */
export function moveWidget(layout: DashboardLayoutItem[], index: number, delta: number): DashboardLayoutItem[] {
  const target = index + delta;
  if (index < 0 || index >= layout.length || target < 0 || target >= layout.length) return layout;
  const next = layout.slice();
  const [item] = next.splice(index, 1);
  next.splice(target, 0, item);
  return next;
}

export function hideWidget(layout: DashboardLayoutItem[], id: string): DashboardLayoutItem[] {
  return layout.filter((item) => item.id !== id);
}

export function addWidget(layout: DashboardLayoutItem[], item: DashboardLayoutItem): DashboardLayoutItem[] {
  return layout.some((entry) => entry.id === item.id) ? layout : [...layout, item];
}

export function resizeWidget(layout: DashboardLayoutItem[], id: string, size: DashboardWidgetSize): DashboardLayoutItem[] {
  return layout.map((item) => (item.id === id ? { ...item, size } : item));
}

/** Grösse in Spalten nach Bildschirmbreite (wie das Raster in dashboard.css): Tablet halbe oder
 * ganze Breite, Smartphone immer eine Spalte. */
export function spanClass(span: number): string {
  return `dash-span-${Math.max(1, Math.min(GRID_COLUMNS, span))}`;
}
