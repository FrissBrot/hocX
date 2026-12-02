import { fireEvent, render, screen } from "@testing-library/react";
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

import { MobileSetup } from "./mobile-setup";
import { testSession, testState, testStep, testTenant } from "@/components/setup/setup-test-data";

describe("MobileSetup (Einrichtung auf dem Handy)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    toastMock.mockReset();
    browserApiFetchMock.mockResolvedValue(undefined);
  });

  it("bietet bei Computer-Schritten den Link an die eigene E-Mail und «von Hand»", async () => {
    render(
      <MobileSetup
        data={{ initialState: testState([testStep("roles", { desktop_preferred: true }), testStep("notify")]), session: testSession, tenant: testTenant, dpa: null, requestedStep: null }}
      />
    );
    expect(screen.getByRole("link", { name: "Einrichtung schliessen" })).toHaveAttribute("href", "/");
    expect(screen.getByText("Am Computer einfacher")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Link an meine E-Mail" }));
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/desktop-link", { method: "POST", body: JSON.stringify({ step: "roles" }) });
    await vi.waitFor(() => expect(toastMock).toHaveBeenCalledWith("Link verschickt. Öffne ihn am Computer.", "success"));

    fireEvent.click(screen.getByRole("button", { name: "Ein paar von Hand" }));
    expect(screen.getByRole("button", { name: "Passt so" })).toBeTruthy();
  });

  it("öffnet beim Kalender-Schritt das Blatt «Kalender verbinden»", async () => {
    render(
      <MobileSetup data={{ initialState: testState([testStep("mobile", { group: "me", scope: "person" })]), session: testSession, tenant: testTenant, dpa: null, requestedStep: null }} />
    );
    fireEvent.click(screen.getByRole("button", { name: "Kalender verbinden" }));
    const dialog = await screen.findByRole("dialog", { name: "Kalender verbinden" });
    // Bottom-Sheet wie im Profil (Modal size="sheet")
    expect(dialog.closest(".modal-sheet") ?? dialog.querySelector(".modal-sheet") ?? document.querySelector(".modal-sheet")).toBeTruthy();
    const google = screen.getByRole("link", { name: /Google Kalender/ });
    expect(google).toHaveAttribute("href", "/profile/connections");
    expect(screen.getByRole("link", { name: /Abo-Link kopieren/ })).toBeTruthy();
  });
});
