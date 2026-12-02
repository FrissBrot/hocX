import type { SessionInfo, SetupState, SetupStep, TenantSummary } from "@/types/api";

/** Testdaten für setup-wizard.test.tsx und mobile-setup.test.tsx. */
export function testStep(key: SetupStep["key"], overrides: Partial<SetupStep> = {}): SetupStep {
  return {
    key,
    group: key === "security" ? "safe" : key === "notify" || key === "work" ? "me" : "people",
    scope: key === "security" || key === "notify" || key === "work" ? "person" : "tenant",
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
    ...overrides,
  };
}

export function testState(steps: SetupStep[], overrides: Partial<SetupState> = {}): SetupState {
  const done = steps.filter((step) => step.status === "done").length;
  return {
    mode: "wizard",
    started_at: "2026-12-01T10:00:00Z",
    steps,
    progress: { done, total: steps.length, open: steps.length - done },
    next: [],
    card: { visible: true, hidden: false, reminder_due: false },
    welcome_pending: false,
    wizard_finished: false,
    can_manage: true,
    ...overrides,
  };
}

export const testTenant: TenantSummary = {
  id: "t1",
  name: "Pfadi Test",
  profile_image_path: null,
  profile_image_url: null,
  enabled_features: [],
};

export const testSession: SessionInfo = {
  authenticated: true,
  user: { id: "u1", first_name: "Lena", last_name: "Muster", display_name: "Lena Muster", email: "lena@example.org", preferred_language: "de" },
  current_tenant: testTenant,
  permissions: ["settings.manage", "access.manage", "participants.manage"],
  roles: [],
  bridge_redirect_url: null,
};
