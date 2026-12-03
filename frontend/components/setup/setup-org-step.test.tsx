import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const toastMock = vi.fn();

vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(async () => true) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }) }));
vi.mock("@/components/settings/tenant-domains-manager", () => ({ useTenantDomains: () => ({ domains: [] }) }));

import { SetupWizard } from "./setup-wizard";
import { testSession, testState, testStep, testTenant } from "./setup-test-data";

// Design-Sichtprüfung 1.12: Schritt «Organisation» hat nur noch eine Hauptaktion. «Speichern und
// weiter» speichert die Stammdaten (keine Daten gehen verloren) und schliesst den Schritt ab.

const OPTIONS = { country: "CH", subdivisions: [{ code: "CH-BE", short: "BE", name: "Bern", level: 1 }] };

function renderProfilStep() {
  const after = testState([testStep("profil", { group: "org", status: "done" }), testStep("roles")]);
  browserApiFetchMock.mockImplementation((path: string, init?: RequestInit) => {
    if (path.startsWith("/api/integrations/openholidays/options")) return Promise.resolve(OPTIONS);
    if (path === "/api/tenants/t1" && init?.method === "PATCH") return Promise.resolve({ ...testTenant, name: "Pfadi Neu" });
    if (path === "/api/setup") return Promise.resolve(after);
    return Promise.resolve(undefined);
  });
  return render(
    <SetupWizard
      data={{
        initialState: testState([testStep("profil", { group: "org" }), testStep("roles")]),
        session: testSession,
        tenant: testTenant,
        dpa: null,
        requestedStep: null,
      }}
    />
  );
}

function patchCalls() {
  return browserApiFetchMock.mock.calls.filter(([path, init]) => path === "/api/tenants/t1" && init?.method === "PATCH");
}

describe("Einrichtung, Schritt «Organisation»", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    toastMock.mockReset();
  });

  it("hat keinen eigenen «Speichern»-Knopf, nur «Speichern und weiter» mit Hinweis in der Fusszeile", async () => {
    renderProfilStep();
    expect(await screen.findByRole("heading", { level: 1, name: "Organisation" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Speichern" })).toBeNull();
    expect(screen.getAllByRole("button", { name: "Speichern und weiter" })).toHaveLength(1);
    expect(screen.getByText("Alles lässt sich später ändern.")).toBeTruthy();
  });

  it("«Speichern und weiter» speichert den geänderten Namen und schliesst den Schritt ab", async () => {
    renderProfilStep();
    const name = await screen.findByDisplayValue("Pfadi Test");
    fireEvent.change(name, { target: { value: "Pfadi Neu" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern und weiter" }));

    await waitFor(() => expect(patchCalls()).toHaveLength(1));
    const body = patchCalls()[0][1].body as FormData;
    expect(body.get("name")).toBe("Pfadi Neu");
    await waitFor(() =>
      expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/steps/profil", { method: "PUT", body: JSON.stringify({ status: "done" }) })
    );
    // erst gespeichert, dann abgeschlossen
    const order = browserApiFetchMock.mock.calls.map(([path]) => path);
    expect(order.indexOf("/api/tenants/t1")).toBeLessThan(order.indexOf("/api/setup/steps/profil"));
    expect(await screen.findByRole("heading", { level: 1, name: "Rollen" })).toBeTruthy();
  });

  it("Enter im Namensfeld speichert ebenfalls und geht weiter (Tastatur)", async () => {
    renderProfilStep();
    const name = await screen.findByDisplayValue("Pfadi Test");
    fireEvent.change(name, { target: { value: "Pfadi Neu" } });
    fireEvent.submit(name.closest("form")!);

    await waitFor(() => expect(patchCalls()).toHaveLength(1));
    await waitFor(() =>
      expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/steps/profil", { method: "PUT", body: JSON.stringify({ status: "done" }) })
    );
  });

  it("ohne Änderung geht es weiter, ohne die Organisation neu zu speichern", async () => {
    renderProfilStep();
    await screen.findByDisplayValue("Pfadi Test");
    fireEvent.click(screen.getByRole("button", { name: "Speichern und weiter" }));
    await waitFor(() =>
      expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/steps/profil", { method: "PUT", body: JSON.stringify({ status: "done" }) })
    );
    expect(patchCalls()).toHaveLength(0);
  });

  it("bleibt beim Schritt, wenn das Speichern fehlschlägt (nichts geht verloren)", async () => {
    renderProfilStep();
    browserApiFetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path.startsWith("/api/integrations/openholidays/options")) return Promise.resolve(OPTIONS);
      if (path === "/api/tenants/t1" && init?.method === "PATCH") return Promise.reject(new Error("Netzwerkfehler"));
      return Promise.resolve(undefined);
    });
    const name = await screen.findByDisplayValue("Pfadi Test");
    fireEvent.change(name, { target: { value: "Pfadi Neu" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern und weiter" }));

    await waitFor(() => expect(toastMock).toHaveBeenCalledWith("Netzwerkfehler", "error"));
    expect(browserApiFetchMock).not.toHaveBeenCalledWith("/api/setup/steps/profil", expect.anything());
    expect(screen.getByDisplayValue("Pfadi Neu")).toBeTruthy();
  });

  it("sperrt «Speichern und weiter», solange der Name leer ist", async () => {
    renderProfilStep();
    const name = await screen.findByDisplayValue("Pfadi Test");
    fireEvent.change(name, { target: { value: "  " } });
    const footer = screen.getByRole("button", { name: "Speichern und weiter" }).closest(".setup-step-footer") as HTMLElement;
    await waitFor(() => expect(within(footer).getByRole("button", { name: "Speichern und weiter" })).toBeDisabled());
  });
});
