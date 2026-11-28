import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import { AdminVerificationRequests, type VerificationCounts } from "./admin-identity-verification";

function renderPage(counts: VerificationCounts | null) {
  return render(
    <ToastProvider>
      <ConfirmProvider>
        <AdminVerificationRequests initialRequests={[]} initialCounts={counts} />
      </ConfirmProvider>
    </ToastProvider>,
  );
}

describe("AdminVerificationRequests: Zähler an den Filtern", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
  });

  it("zeigt die Zähler je Status und führt sie beim Filterwechsel nach", async () => {
    browserApiFetchMock.mockImplementation((path: string) =>
      Promise.resolve(path.endsWith("/counts") ? { pending: 1, approved: 3, rejected: 1, withdrawn: 0, all: 5 } : []),
    );
    renderPage({ pending: 2, approved: 2, rejected: 1, withdrawn: 0, all: 5 });
    expect(screen.getByRole("tab", { name: /Offen/ })).toHaveTextContent("2");
    expect(screen.getByRole("tab", { name: /Zurückgezogen/ })).toHaveTextContent("0");

    fireEvent.click(screen.getByRole("tab", { name: /Bestätigt/ }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/identity-verification-requests?status=approved"));
    await waitFor(() => expect(screen.getByRole("tab", { name: /Bestätigt/ })).toHaveTextContent("3"));
    expect(screen.getByRole("tab", { name: /Offen/ })).toHaveTextContent("1");
  });

  it("bleibt ohne Zähler benutzbar, wenn der Zähler-Abruf scheitert", async () => {
    browserApiFetchMock.mockImplementation((path: string) => (path.endsWith("/counts") ? Promise.reject(new Error("x")) : Promise.resolve([])));
    renderPage(null);
    fireEvent.click(screen.getByRole("tab", { name: "Alle" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/identity-verification-requests/counts"));
    expect(screen.getByRole("tab", { name: "Alle" })).toHaveAttribute("aria-selected", "true");
  });
});
