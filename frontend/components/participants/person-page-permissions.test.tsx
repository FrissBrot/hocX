import { fireEvent, render, screen } from "@testing-library/react";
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

/** Karten «Person» und «Mitgliedschaft» lesen zuerst; «Bearbeiten» öffnet die Felder (Design Personenseite, 1.17) */
function openEditors() {
  for (const button of screen.getAllByRole("button", { name: "Bearbeiten" })) fireEvent.click(button);
}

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
  openEditors();
}

describe("Personenseite ohne «Benutzer & Rollen verwalten» (1.12.2, A-7/A-8/A-11)", () => {
  it("zeigt die Login-Adresse schreibgeschützt mit Hinweis statt eines Fehlers beim Speichern", () => {
    mount({ login_enabled: true, login_status: "active" });
    // 1.13.1: gesperrt als statischer Wert (nicht fokussierbar), Hinweis als Beschreibung
    expect(screen.queryByRole("textbox", { name: "E-Mail" })).toBeNull();
    const email = screen.getByRole("group", { name: "E-Mail" });
    expect(email).toHaveTextContent("anna@example.org");
    expect(email).toHaveAccessibleDescription(/Benutzer & Rollen verwalten/);
    expect(screen.getByRole("group", { name: "Austrittsdatum" })).toHaveAccessibleDescription(/Benutzer & Rollen verwalten/);
    expect(screen.getByTestId("person-email-no-permission").textContent).toContain("Benutzer & Rollen verwalten");
    expect((screen.getByRole("switch") as HTMLInputElement).disabled).toBe(true);
  });

  it("lässt die E-Mail einer Person ohne Login bearbeitbar", () => {
    mount({ login_enabled: false, login_status: "none" });
    expect((screen.getByRole("textbox", { name: "E-Mail" }) as HTMLInputElement).readOnly).toBe(false);
    expect(screen.queryByTestId("person-email-no-permission")).toBeNull();
  });

  it("zeigt eine Einladung als Stand statt «wird in Kürze verschickt»", () => {
    mount({ login_enabled: false, login_status: "invited" });
    // Ohne Zugangsrecht zeigt die Karte «Login & Rollen» nur den Stand, keine Einladungsdetails
    expect(screen.getAllByText("Eingeladen").length).toBeGreaterThan(0);
    expect(screen.queryByText(/in Kürze verschickt/)).toBeNull();
  });

  it("sagt ohne «Sitzungen ansehen», warum keine Vorlagen erscheinen", () => {
    mount({ login_enabled: false }, { templates: false });
    expect(screen.getByText("Vorlagen sind nur mit dem Recht «Sitzungen ansehen» sichtbar.")).toBeTruthy();
  });
});

describe("Personenseite mit Datenhoheit hitobito (1.13.1, gesperrte Felder)", () => {
  it("zeigt übernommene Felder als gesperrte Werte statt Eingabefelder, mit Hinweis als Beschreibung", () => {
    mount({
      external_source: "midata", external_url: null, joined_at: "2020-03-01",
      external_managed_fields: ["first_name", "last_name", "display_name", "email", "joined_at", "left_at"],
    } as Partial<ParticipantSummary>);
    for (const label of ["Vorname", "Nachname", "Anzeigename", "E-Mail", "Eintrittsdatum", "Austrittsdatum"]) {
      expect(screen.queryByRole("textbox", { name: label })).toBeNull();
      expect(screen.getByRole("group", { name: label })).toHaveAccessibleDescription(/Verwaltet über MiData/);
    }
    expect(screen.getByRole("group", { name: "Vorname" })).toHaveTextContent("Anna");
    expect(screen.getByRole("group", { name: "Eintrittsdatum" })).toHaveTextContent("01.03.2020");
    expect(screen.queryByRole("button", { name: /Aus Vor- und Nachname/ })).toBeNull();
  });
});
