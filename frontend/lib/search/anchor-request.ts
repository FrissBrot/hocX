import { useSyncExternalStore } from "react";

/**
 * Sprung der globalen Suche (Ctrl+K) zu einer einzelnen Einstellung: Ziel ist ein Element mit
 * `data-search-anchor="<anchor>"` auf der Seite `path`. Die Anfrage lebt ausserhalb der App-Shell
 * (die bei jedem Seitenwechsel neu montiert wird) und wird von SearchAnchorTarget ausgeführt,
 * sobald die Seite `path` offen ist. `opener` ist ein Knopf (`data-search-opener`), der das Ziel
 * erst sichtbar macht (Dialog «Einstellungen», Reiter ohne eigene Adresse).
 */
export type AnchorRequest = { path: string; anchor: string; opener?: string };

let current: AnchorRequest | null = null;
const listeners = new Set<() => void>();

export function requestSearchAnchor(request: AnchorRequest | null): void {
  current = request;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useAnchorRequest(): AnchorRequest | null {
  return useSyncExternalStore(subscribe, () => current, () => null);
}

/** Pfad und Sprungmarke aus einem Treffer-Link (`/tenant-settings?tab=x#iban`). */
export function splitAnchorHref(href: string): { path: string; anchor: string | null } {
  const [beforeHash, hash] = href.split("#", 2);
  const path = beforeHash.split("?", 1)[0] || "/";
  return { path, anchor: hash ? decodeURIComponent(hash) : null };
}
