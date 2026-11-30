// Profilseite «Mein Profil» (Design «hocX Benutzerprofil», 2026-11-29): vier Bereiche als eigene
// Routen. Früher ein Dialog mit Reitern über jeder Seite (profile-modal.tsx).

export const PROFILE_HREF = "/profile";

export type ProfileSection = "profile" | "notifications" | "security" | "data";

export const PROFILE_SECTIONS: { id: ProfileSection; href: string }[] = [
  { id: "profile", href: PROFILE_HREF },
  { id: "notifications", href: `${PROFILE_HREF}/notifications` },
  { id: "security", href: `${PROFILE_HREF}/security` },
  { id: "data", href: `${PROFILE_HREF}/data` },
];

export function profileSectionHref(section: ProfileSection): string {
  return PROFILE_SECTIONS.find((entry) => entry.id === section)?.href ?? PROFILE_HREF;
}

/** Bereich der Profilseite zu einem Pfad, sonst null (keine Profilseite). */
export function profileSectionFromPath(pathname: string): ProfileSection | null {
  if (pathname !== PROFILE_HREF && !pathname.startsWith(`${PROFILE_HREF}/`)) return null;
  return PROFILE_SECTIONS.find((entry) => entry.href === pathname)?.id ?? "profile";
}

/** Wert von ?profile= (Link im Fuss der Benachrichtigungs- und Sicherheitsmails) → Adresse des
 * Profilbereichs. Unbekannte Werte öffnen das Profil; nur feste Ziele, nie der Wert selbst. */
export function profileHrefFromLink(value: string): string {
  if (value === "security") return profileSectionHref("security");
  if (value === "notifications") return profileSectionHref("notifications");
  if (value === "data") return profileSectionHref("data");
  return PROFILE_HREF;
}
