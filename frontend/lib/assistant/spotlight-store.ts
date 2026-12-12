import { useSyncExternalStore } from "react";

import type { HelpId } from "@/lib/help/help-map.generated";

/**
 * Hervorhebung eines Bedienelements nach «Hierhin» (Spotlight über data-help-id). Lebt ausserhalb der
 * App-Shell, weil diese bei jedem Seitenwechsel neu montiert wird; endet beim Neuladen.
 */
export type SpotlightRequest = { id: HelpId; title: string; hint: string };

let current: SpotlightRequest | null = null;
const listeners = new Set<() => void>();

export function requestSpotlight(request: { id: string; title: string; hint: string } | null): void {
  // Die Kennung prüft HelpSpotlight gegen die Landkarte (isHelpId), bevor sie im DOM gesucht wird
  current = request ? { id: request.id as HelpId, title: request.title, hint: request.hint } : null;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useSpotlightRequest(): SpotlightRequest | null {
  return useSyncExternalStore(subscribe, () => current, () => null);
}
