import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { InvoiceReminder } from "@/types/api";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...a: unknown[]) => fetchMock(...a) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/lib/download", () => ({ getAndDownload: vi.fn(async () => undefined), postAndDownload: vi.fn(async () => undefined) }));

import { RemindersPanel, daysOverdue } from "./reminders-panel";

function row(id: string, patch: Partial<InvoiceReminder>): InvoiceReminder {
  return {
    id, invoice_id: `inv-${id}`, invoice_number: `R-${id}`, recipient_name: `Person ${id}`, amount_rappen: 12_000, open_rappen: 12_000,
    due_date: "2027-01-01", level: 1, status: "proposed", mode: "manual", created_at: "2027-02-01T08:00:00Z", kind: "reminder",
    blocked: false, fee_rappen: 0, block_reason: null, has_email: true, ...patch,
  };
}

const rows = [
  row("1", { recipient_name: "Familie Beispiel", kind: "dunning_first", level: 2, fee_rappen: 1000, open_rappen: 13_000 }),
  row("2", { recipient_name: "Beat Beispiel", has_email: false }),
  row("3", { recipient_name: "Carla Muster", blocked: true, block_reason: "Ratenzahlung vereinbart" }),
];

function renderPanel(list = rows) {
  fetchMock.mockImplementation(async (url: unknown, init?: { method?: string }) => {
    if (String(url).endsWith("/send") && init?.method === "POST") {
      return { sent: 1, skipped: 1, skipped_items: [{ invoice_number: "R-2", recipient_name: "Beat Beispiel", reason: "no_email" }] };
    }
    return { reminders: list, pending: list.length };
  });
  render(<RemindersPanel bk={(p) => p} money={(rp) => `CHF ${((rp ?? 0) / 100).toFixed(2)}`} canWrite />);
}

beforeEach(() => {
  fetchMock.mockReset();
});

describe("Erinnerungen je Mahnstufe (1.19 Design Nr. 111)", () => {
  it("zeigt Stufe, Gebühr, «ohne E-Mail» und Sperre; gesperrte Zeilen sind nicht wählbar", async () => {
    renderPanel();
    expect(await screen.findByText("Familie Beispiel")).toBeInTheDocument();
    expect(screen.getByText("1. Mahnung")).toBeInTheDocument();
    expect(screen.getByText("+ Gebühr CHF 10.00")).toBeInTheDocument();
    expect(screen.getByText("ohne E-Mail, geht per Post")).toBeInTheDocument();
    expect(screen.getByText("Mahnsperre: Ratenzahlung vereinbart")).toBeInTheDocument();
    expect(screen.getByLabelText("Rechnung R-3 auswählen")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Briefe drucken (1)" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Alle 2 senden" })).toBeEnabled();
    fireEvent.click(screen.getByLabelText("Alle auswählen"));
    expect(screen.getAllByRole("button", { name: "2 ausgewählte senden" }).length).toBeGreaterThan(0);
    expect(screen.getByLabelText("Rechnung R-3 auswählen")).not.toBeChecked();
  });

  it("fragt vor dem Versand nach und nennt danach die Übersprungenen mit Grund", async () => {
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "Alle 2 senden" }));
    const dialog = await screen.findByRole("dialog", { name: "2 Erinnerungen senden?" });
    expect(within(dialog).getByText("1 mit Mahngebühr")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "2 senden" }));
    expect(await screen.findByText("1 gesendet, 1 übersprungen")).toBeInTheDocument();
    expect(screen.getByText("Übersprungen: Beat Beispiel (ohne E-Mail).")).toBeInTheDocument();
    const sendCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/send"));
    expect(JSON.parse(sendCall?.[1]?.body ?? "{}").ids).toEqual(["1", "2"]);
  });

  it("leer: Hinweis und «Mahnstufen einstellen»", async () => {
    renderPanel([]);
    expect(await screen.findByText("Keine Erinnerungen bereit")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Mahnstufen einstellen" })).toHaveAttribute("href", "/finances/bank?settings=reminders");
  });

  it("Ladefehler zeigt LoadState", async () => {
    fetchMock.mockRejectedValue(Object.assign(new Error("Netzwerk"), { status: 500 }));
    render(<RemindersPanel bk={(p) => p} money={() => ""} canWrite />);
    await waitFor(() => expect(screen.getByRole("button", { name: /Erneut laden/ })).toBeInTheDocument());
  });

  it("Tage seit Fälligkeit", () => {
    expect(daysOverdue("2027-01-01", "2027-02-02")).toBe(32);
    expect(daysOverdue("2027-03-01", "2027-02-02")).toBe(0);
    expect(daysOverdue(null, "2027-02-02")).toBe(0);
  });
});
