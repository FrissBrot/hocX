// Profilseite «Mein Profil» (Design «hocX Benutzerprofil», 2026-11-29): Bereiche als eigene
// Routen. Früher ein Dialog mit Reitern über jeder Seite (profile-modal.tsx).
// 1.9.1: Bereich «Verbindungen» (/profile/connections) ersetzt die frühere Seite «Verknüpfungen»
// (/connections, next.config.mjs leitet dauerhaft weiter).

export const PROFILE_HREF = "/profile";
/** 1.11: «Angaben» als eigener Bildschirm auf dem Smartphone (/profile ist dort der Einstieg mit
 * allen Bereichen). Am Computer zeigt die Adresse dasselbe wie /profile. */
export const PROFILE_ACCOUNT_HREF = `${PROFILE_HREF}/account`;

export type ProfileSection = "profile" | "notifications" | "security" | "connections" | "data" | "setup";

export const PROFILE_SECTIONS: { id: ProfileSection; href: string }[] = [
  { id: "profile", href: PROFILE_HREF },
  { id: "notifications", href: `${PROFILE_HREF}/notifications` },
  { id: "security", href: `${PROFILE_HREF}/security` },
  { id: "connections", href: `${PROFILE_HREF}/connections` },
  { id: "data", href: `${PROFILE_HREF}/data` },
  // 1.11: persönliche Einrichtungsschritte (nur Konten ohne settings.manage, profile-view.tsx)
  { id: "setup", href: `${PROFILE_HREF}/setup` },
];

export function profileSectionHref(section: ProfileSection): string {
  return PROFILE_SECTIONS.find((entry) => entry.id === section)?.href ?? PROFILE_HREF;
}

/** Bereich der Profilseite zu einem Pfad (auch Unterseiten eines Bereichs), sonst null (keine Profilseite). */
export function profileSectionFromPath(pathname: string): ProfileSection | null {
  if (pathname !== PROFILE_HREF && !pathname.startsWith(`${PROFILE_HREF}/`)) return null;
  const match = PROFILE_SECTIONS.find(
    (entry) => entry.href !== PROFILE_HREF && (pathname === entry.href || pathname.startsWith(`${entry.href}/`)),
  );
  return match?.id ?? "profile";
}

/** Wert von ?profile= (Link im Fuss der Benachrichtigungs- und Sicherheitsmails) → Adresse des
 * Profilbereichs. Unbekannte Werte öffnen das Profil; nur feste Ziele, nie der Wert selbst. */
export function profileHrefFromLink(value: string): string {
  if (value === "security") return profileSectionHref("security");
  if (value === "notifications") return profileSectionHref("notifications");
  if (value === "data") return profileSectionHref("data");
  if (value === "connections") return profileSectionHref("connections");
  if (value === "setup") return profileSectionHref("setup");
  return PROFILE_HREF;
}
