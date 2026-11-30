import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => () => undefined }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => () => Promise.resolve(true) }));
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { AdminEmailLog } from "./admin-email-log";
import type { NotificationLogPage } from "@/types/api";

const PAGE: NotificationLogPage = {
  total: 2,
  items: [
    {
      id: "n1", created_at: "2026-11-17T20:00:00Z", deliver_after: "2026-11-17T20:00:00Z", sent_at: "2026-11-17T20:01:00Z",
      tenant_name: "Alpha Team", recipient_name: "Anna Muster", recipient_email: "anna@example.com", kind: "todo.due_soon",
      status: "sent", skip_reason: null, attempts: 2, last_error: null,
    },
    {
      id: "n2", created_at: "2026-11-17T20:00:00Z", deliver_after: "2026-11-17T20:00:00Z", sent_at: null,
      tenant_name: "Beta Gruppe", recipient_name: "Ben Muster", recipient_email: "ben@example.com", kind: "todo.overdue",
      status: "skipped", skip_reason: "obsolete", attempts: 0, last_error: null,
    },
  ],
};

describe("AdminEmailLog", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue(PAGE);
  });

  it("zeigt Empfänger, Art und Ergebnis und filtert nach Status", async () => {
    render(<AdminEmailLog />);
    expect(await screen.findByText("Anna Muster")).toBeInTheDocument();
    expect(screen.getByText("anna@example.com")).toBeInTheDocument();
    expect(screen.getByText("Erinnerung: bald fällig", { selector: "td" })).toBeInTheDocument();
    expect(screen.getByText("2 Versuche")).toBeInTheDocument();
    expect(screen.getByText(/überholt/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Übersprungen" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenLastCalledWith(expect.stringContaining("status=skipped")));
  });

  it("zeigt Kennzahlen je Ergebnis und filtert nach Art über den Code", async () => {
    browserApiFetchMock.mockResolvedValue({ ...PAGE, counts: { sent: 2418, pending: 4, failed: 3, skipped: 128 } });
    render(<AdminEmailLog />);
    const tiles = await screen.findByRole("region", { name: "Kennzahlen des Versands" });
    expect(within(tiles).getByText("Fehlgeschlagen").parentElement).toHaveTextContent("3");
    expect(within(tiles).getByText("Gesendet").parentElement).toHaveTextContent(/2.418/);

    fireEvent.change(screen.getByLabelText("Art"), { target: { value: "todo.due_soon" } });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenLastCalledWith(expect.stringContaining("kind=todo.due_soon")));
  });

  it("unterscheidet den leeren Zustand mit und ohne Filter", async () => {
    browserApiFetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<AdminEmailLog />);
    expect(await screen.findByText("Keine E-Mails gefunden.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Kennzahlen des Versands" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Fehlgeschlagen" }));
    expect(await screen.findByText("Keine E-Mails für diese Auswahl.")).toBeInTheDocument();
  });
});
