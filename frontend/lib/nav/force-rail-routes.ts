// Routen, auf denen die App-Navigation immer eine Symbolschiene ist (useForceNavRail). Das Inline-Skript
// im Root-Layout (app/layout.tsx) liest dieses Muster, damit die Schiene schon vor der Hydrierung steht
// und nichts springt; nach der Hydrierung übernimmt useForceNavRail in der Seite.
// Bewusst ein Modul ohne "use client": das Root-Layout ist eine Server Component.

/** Eigenständiges Document Studio (Designer einer Vorlage). */
export const FORCE_NAV_RAIL_PATH_PATTERN = "^/documents/templates/[^/]+/?$";

export function isForceNavRailPath(pathname: string): boolean {
  return new RegExp(FORCE_NAV_RAIL_PATH_PATTERN).test(pathname);
}
