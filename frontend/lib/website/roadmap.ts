import type { WebsiteIconName } from "@/components/website/website-icon";

import generated from "./roadmap.generated.json";
import { localized, type LocalizedText, type WebsiteRelease } from "./releases";

// Öffentliche Roadmap (/roadmap): Quelle website/content/roadmap.json, geprüft und erzeugt von
// scripts/sync-roadmap.py (ohne interne Zielversionen). «Kürzlich erschienen» kommt aus den
// Release-Zusammenfassungen (releases.ts). Hier nur Typen, Auswahl der Sprache und Sichtbarkeit.

export type RoadmapColumn = "now" | "next" | "later";
export type RoadmapProgress = "design" | "development" | "testing";
export type RoadmapItem = {
  id: string;
  area: string;
  icon: WebsiteIconName;
  title: LocalizedText;
  text: LocalizedText;
  progress?: RoadmapProgress;
};
export type RoadmapData = {
  published: boolean;
  updated: string;
  contact_email: string;
  areas: string[];
  columns: Record<RoadmapColumn, RoadmapItem[]>;
};

export const ROADMAP = generated as RoadmapData;
export const ROADMAP_COLUMNS: readonly RoadmapColumn[] = ["now", "next", "later"];

// Entwurf nur auf ausdrücklich bekannten Entwicklungs- und Testumgebungen zeigen (fail-closed:
// unbekannte oder fehlende Werte gelten wie die Produktion)
const PREVIEW_ENVIRONMENTS = new Set(["development", "test"]);

/** Freigegeben oder als Vorschau auf Entwicklung/Test (Freigabe durch den Nutzer). */
export function roadmapVisible(data: RoadmapData, environment: string): boolean {
  return data.published || PREVIEW_ENVIRONMENTS.has(environment);
}

export type RoadmapCard = { id: string; area: string; icon: WebsiteIconName; title: string; text: string; progress?: RoadmapProgress };

export function localizeRoadmap(data: RoadmapData, locale: string): Record<RoadmapColumn, RoadmapCard[]> {
  const pick = (item: RoadmapItem): RoadmapCard => ({
    id: item.id,
    area: item.area,
    icon: item.icon,
    title: localized(item.title, locale),
    text: localized(item.text, locale),
    ...(item.progress ? { progress: item.progress } : {}),
  });
  return { now: data.columns.now.map(pick), next: data.columns.next.map(pick), later: data.columns.later.map(pick) };
}

/** Die letzten Versionen mit ihren ersten Neuerungen für «Kürzlich erschienen». */
export function recentReleases(releases: readonly WebsiteRelease[], count: number, itemsPerRelease: number): WebsiteRelease[] {
  return releases.slice(0, count).map((release) => ({ ...release, items: release.items.slice(0, itemsPerRelease) }));
}
