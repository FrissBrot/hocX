import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const toastMock = vi.fn();

vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }) }));

import { SetupWizard } from "./setup-wizard";
import { testSession, testState, testStep, testTenant } from "./setup-test-data";
import type { SetupState } from "@/types/api";

function renderWizard(state: SetupState, requestedStep: "roles" | null = null) {
  return render(<SetupWizard data={{ initialState: state, session: testSession, tenant: testTenant, dpa: null, requestedStep }} />);
}

describe("SetupWizard (Einrichtungs-Assistent am Computer)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    toastMock.mockReset();
  });

  it("beginnt mit dem Willkommen und führt zum ersten offenen Schritt", async () => {
    browserApiFetchMock.mockResolvedValue(undefined);
    renderWizard(testState([testStep("roles"), testStep("notify")], { welcome_pending: true }));

    expect(screen.getByRole("heading", { name: "Richten wir Pfadi Test ein" })).toBeTruthy();
    const start = screen.getByRole("button", { name: "Los geht's" });
    expect(document.activeElement).toBe(start);
    fireEvent.click(start);

    const title = await screen.findByRole("heading", { level: 1, name: "Rollen" });
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/welcome-seen", { method: "POST" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    const rail = screen.getByRole("navigation", { name: "Schritte der Einrichtung" });
    expect(within(rail).getByRole("button", { name: /Rollen/ })).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("progressbar", { name: "0 von 2 Schritten erledigt" })).toBeTruthy();
  });

  it("überspringt einen Schritt und geht zum nächsten offenen", async () => {
    const after = testState([testStep("roles", { status: "skipped" }), testStep("notify")]);
    browserApiFetchMock.mockImplementation((path: string) => Promise.resolve(path === "/api/setup" ? after : undefined));
    renderWizard(testState([testStep("roles"), testStep("notify")]));

    fireEvent.click(await screen.findByRole("button", { name: "Überspringen" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Benachrichtigungen" })).toBeTruthy();
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/steps/roles", { method: "PUT", body: JSON.stringify({ status: "skipped" }) });
  });

  it("bietet bei einem Pflichtschritt kein Überspringen an", () => {
    renderWizard(testState([testStep("security", { required: true, can_skip: false })]));
    expect(screen.getByRole("heading", { level: 1, name: "Zweiter Faktor" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Überspringen" })).toBeNull();
    expect(screen.getByText("Erforderlich")).toBeTruthy();
  });

  it("sendet das Schrittformular mit Enter (Hauptaktion ist der Submit-Button) und schliesst ab", async () => {
    const after = testState([testStep("roles", { status: "done" })]);
    browserApiFetchMock.mockImplementation((path: string) => Promise.resolve(path === "/api/setup" ? after : undefined));
    renderWizard(testState([testStep("roles")]));

    const next = screen.getByRole("button", { name: "Passt so" });
    expect(next).toHaveAttribute("type", "submit");
    fireEvent.submit(next.closest("form")!);

    expect(await screen.findByRole("heading", { name: "Geschafft!" })).toBeTruthy();
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/steps/roles", { method: "PUT", body: JSON.stringify({ status: "done" }) });
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/finish", { method: "POST" });
  });

  it("zeigt ohne Recht einen Hinweis statt des Formulars und lässt weitergehen", () => {
    renderWizard(testState([testStep("members", { permitted: false, missing_permissions: ["participants.manage"] })]));
    expect(screen.getByText(/fehlt dir ein Recht: Teilnehmende verwalten/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Überspringen" })).toBeNull();
    expect(screen.getByRole("button", { name: "Weiter" })).toBeTruthy();
  });

  it("öffnet «Später fortsetzen» als Dialog, Escape schliesst ihn", async () => {
    browserApiFetchMock.mockResolvedValue(undefined);
    renderWizard(testState([testStep("roles")]));
    fireEvent.click(screen.getByRole("button", { name: "Später fortsetzen" }));
    const dialog = await screen.findByRole("dialog", { name: "Später fortsetzen" });
    expect(within(dialog).getByRole("link", { name: "Zur Startseite" })).toHaveAttribute("href", "/");
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("zeigt Schritte ausserhalb des Abos gesperrt und erklärt sie", async () => {
    renderWizard(testState([testStep("roles"), testStep("finance", { group: "modules", feature: "finance", feature_state: "locked" })]));
    const rail = screen.getByRole("navigation", { name: "Schritte der Einrichtung" });
    expect(within(rail).getByText("Nicht in eurem Abo")).toBeTruthy();
    fireEvent.click(within(rail).getByRole("button", { name: /Kasse/ }));
    expect(await screen.findByRole("dialog", { name: "Nicht in eurem Abo: Kasse" })).toBeTruthy();
  });
});
