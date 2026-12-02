import type { SetupState, SetupStep } from "@/types/api";

/** Schritt für Tests (Standardwerte wie aus dem Backend). */
export function makeStep(partial: Partial<SetupStep> & Pick<SetupStep, "key" | "group">): SetupStep {
  return {
    scope: "tenant",
    status: "open",
    source: null,
    detail: null,
    set_by: null,
    set_at: null,
    choice: {},
    feature: null,
    feature_state: "included",
    required: false,
    can_skip: true,
    can_mark_not_needed: true,
    blocked_by: [],
    blocked: false,
    permitted: true,
    missing_permissions: [],
    desktop_preferred: false,
    minutes: 1,
    derivable: true,
    ...partial,
  };
}

export function makeState(partial: Partial<SetupState> = {}): SetupState {
  const steps = partial.steps ?? [
    makeStep({ key: "profil", group: "org", status: "done", source: "derived" }),
    makeStep({ key: "avv", group: "org", can_mark_not_needed: false }),
    makeStep({ key: "members", group: "people", status: "skipped", source: "manual", set_by: "Lena", set_at: "2026-11-28T10:00:00Z" }),
    makeStep({ key: "photos", group: "files", status: "not_needed", source: "manual" }),
    makeStep({ key: "abgabebox", group: "modules", feature: "abgabebox", feature_state: "new" }),
    makeStep({ key: "domain", group: "modules", feature: "custom_domain", feature_state: "locked" }),
    makeStep({ key: "security", group: "safe", scope: "person" }),
  ];
  return {
    mode: "card",
    started_at: "2026-11-01T00:00:00Z",
    steps,
    progress: { done: 2, total: 6, open: 4 },
    next: ["abgabebox", "avv", "members"],
    card: { visible: true, hidden: false, reminder_due: false },
    welcome_pending: false,
    wizard_finished: false,
    can_manage: true,
    ...partial,
  };
}
