import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("@/lib/api/client", () => ({ ApiError: class ApiError extends Error {}, browserApiFetch: vi.fn().mockResolvedValue({ enabled: true }) }));

import type { ParticipantSummary } from "@/types/api";
import { PersonPage, type PersonPermissions } from "./person-page";

const base = {
  id: "p-1", tenant_id: "t-1", first_name: "Anna", last_name: "Muster", display_name: "Anna Muster", email: "anna@example.org",
  is_active: true, joined_at: null, left_at: null, created_at: "", updated_at: "", roles: [],
} as ParticipantSummary;

function mount(person: Partial<ParticipantSummary>, permissions: Partial<PersonPermissions> = {}) {
  render(
    <PersonPage
      initialPerson={{ ...base, ...person }}
      templates={[]}
      initialTemplateIds={[]}
      roles={[]}
      tariffs={[]}
      initialInvite={null}
      initialMfa={null}
      permissions={{ access: false, financeRead: false, financeManage: false, dataExport: false, ...permissions }}
      actorPermissions={[]}
      enabledFeatures={[]}
      ownUserId={null}
      tenantRequiresMfa={false}
    />
  );
}

describe("Personenseite ohne «Benutzer & Rollen verwalten» (1.12.2, A-7/A-8/A-11)", () => {
  it("zeigt die Login-Adresse schreibgeschützt mit Hinweis statt eines Fehlers beim Speichern", () => {
    mount({ login_enabled: true, login_status: "active" });
    expect((screen.getByLabelText("E-Mail") as HTMLInputElement).readOnly).toBe(true);
    expect(screen.getByTestId("person-email-no-permission").textContent).toContain("Benutzer & Rollen verwalten");
    expect((screen.getByRole("switch") as HTMLInputElement).disabled).toBe(true);
  });

  it("lässt die E-Mail einer Person ohne Login bearbeitbar", () => {
    mount({ login_enabled: false, login_status: "none" });
    expect((screen.getByLabelText("E-Mail") as HTMLInputElement).readOnly).toBe(false);
    expect(screen.queryByTestId("person-email-no-permission")).toBeNull();
  });

  it("zeigt eine Einladung neutral statt «wird in Kürze verschickt»", () => {
    mount({ login_enabled: false, login_status: "invited" });
    expect(screen.getByText("Eingeladen. Die Einladung ist noch nicht angenommen.")).toBeTruthy();
    expect(screen.queryByText(/in Kürze verschickt/)).toBeNull();
  });

  it("sagt ohne «Sitzungen ansehen», warum keine Vorlagen erscheinen", () => {
    mount({ login_enabled: false }, { templates: false });
    expect(screen.getByText("Vorlagen sind nur mit dem Recht «Sitzungen ansehen» sichtbar.")).toBeTruthy();
  });
});
