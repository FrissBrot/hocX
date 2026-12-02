import type { SetupMode, SetupStep, SetupStepKey, SetupStepStatus } from "@/types/api";

/** Einstellungen › Einrichtung (Vereinsschritte, Team) und Mein Profil › Einrichtung (persönlich). */
export const SETUP_SETTINGS_HREF = "/tenant-settings/setup";
export const SETUP_PROFILE_HREF = "/profile/setup";
/** Vollbild-Assistent (app/setup), Schritt über ?step=<key>. */
export const SETUP_WIZARD_HREF = "/setup";

/**
 * Wo ein Schritt ausserhalb des Assistenten erledigt wird. Im Modus «wizard» führt «Jetzt
 * erledigen» in den Assistenten; im Kartenmodus (Bestandsvereine, Plan §6: kein Assistent) direkt
 * auf die Seite der Funktion. Nur feste Ziele, nie Werte aus der API.
 */
export const SETUP_STEP_PAGES: Record<SetupStepKey, string> = {
  profil: "/tenant-settings",
  brand: "/documents/brand",
  avv: "/tenant-settings/privacy?dpa=review",
  members: "/participants",
  roles: "/users/roles",
  invite: "/participants",
  cycle: "/cycles",
  template: "/templates",
  events: "/events",
  packages: "/task-packages",
  files: "/files",
  photos: "/photos",
  finance: "/finances",
  abgabebox: "/submission-assignments",
  domain: "/tenant-settings/domains",
  claude: "/tenant-settings/claude",
  security: "/profile/security",
  mobile: "/profile/connections",
  mprofile: "/profile",
  work: "/protocols",
  kasse: "/finances",
  notify: "/profile/notifications",
};

export function setupStepHref(key: SetupStepKey, mode: SetupMode): string {
  if (mode === "wizard") return `${SETUP_WIZARD_HREF}?step=${encodeURIComponent(key)}`;
  return SETUP_STEP_PAGES[key] ?? SETUP_SETTINGS_HREF;
}

/** Offen im Sinne der Karte und des Filters «Offen»: noch nicht erledigt (auch übersprungen). */
export function isOpenStatus(status: SetupStepStatus): boolean {
  return status === "open" || status === "skipped";
}

/** Schritte, die zählen (gebuchte Module), offen zuerst «Neu im Abo», dann der AVV. */
export function openStepsInOrder(steps: SetupStep[]): SetupStep[] {
  const weight = (step: SetupStep) => (step.feature_state === "new" ? 2 : 0) + (step.key === "avv" ? 1 : 0);
  return steps
    .filter((step) => step.feature_state !== "locked" && isOpenStatus(step.status))
    .map((step, index) => ({ step, index }))
    .sort((a, b) => weight(b.step) - weight(a.step) || a.index - b.index)
    .map(({ step }) => step);
}

/** Fehlercode aus `detail.code` des Backends (setup/service.py: {code, message}). */
export function setupErrorCode(error: unknown): string | null {
  const detail = (error as { detail?: unknown } | null)?.detail;
  if (detail && typeof detail === "object" && "code" in detail && typeof (detail as { code: unknown }).code === "string") {
    return (detail as { code: string }).code;
  }
  return null;
}
