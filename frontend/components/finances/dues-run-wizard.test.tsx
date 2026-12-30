import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: apiFetch,
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import type { DuesRunItem, DuesRunRead, DuesType } from "@/types/api";

import { DuesRunWizard } from "./dues-run-wizard";

function item(extra: Partial<DuesRunItem>): DuesRunItem {
  return {
    id: "it-1", member_name: "Anna Muster", dues_type_id: "t-1", dues_type_name: "Mitgliederbeitrag", amount_rappen: 8000, excluded: false,
    exclude_reason: null, delivery: "email", has_email: true, has_address: true, bill_to_name: "Anna Muster", bill_to_payer: false,
    invoice_id: null, invoice_number: null, invoice_status: null, ...extra,
  } as DuesRunItem;
}

const RUN = {
  id: "r-1", book_id: "b-1", title: "Mitgliederbeitrag 2027", status: "draft", fiscal_year_id: "fy-1", issue_date: null, due_date: null,
  is_followup: false, preview_hash: "h", issued_count: 0, total_count: 3, created_at: "2027-01-01T10:00:00Z", issued_at: null,
  preview: { count: 3, sum_rappen: 24000, email: 2, print: 1, without_address_email: 0, payer_routed: 1, excluded: 0 },
  items: [
    item({}),
    item({ id: "it-2", member_name: "Lena Beispiel", bill_to_name: "Familie Beispiel", bill_to_payer: true }),
    item({ id: "it-3", member_name: "Noah Muster", bill_to_name: "Eltern von Noah Muster", bill_to_payer: true, has_email: false, delivery: "print" }),
  ],
} as unknown as DuesRunRead;

const TYPES = [{ id: "t-1", name: "Mitgliederbeitrag", amount_rappen: 8000 }] as unknown as DuesType[];

describe("Beitragslauf: Prüfen mit «Rechnung an» (Mockup Nr. 56)", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    apiFetch.mockImplementation(async (path: string, init?: { method?: string }) => {
      if (path.includes("fiscal-years")) return [{ id: "fy-1", label: "2027", status: "open", is_current: true }];
      if (path.startsWith("/api/finance/payers")) return { items: [{ id: "s-1" }, { id: "s-2" }] };
      if (path.includes("/dues/runs") && init?.method === "POST") return RUN;
      return RUN;
    });
  });

  it("zeigt Umleitungen, filtert sie und sperrt den Hauptknopf bis zum Pflicht-Häkchen", async () => {
    render(<DuesRunWizard bk={(p) => p} currency="CHF" types={TYPES} onClose={vi.fn()} onFinished={vi.fn()} onPrint={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Mitgliederbeitrag 2027" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /Mitgliederbeitrag/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Weiter" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    await screen.findByText("Lena Beispiel");
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));

    const banner = await screen.findByTestId("dues-review-suggestions");
    expect(banner).toHaveTextContent("2 Zahler-Vorschläge sind noch nicht bestätigt");
    expect(screen.getByText("2 von 3 Rechnungen gehen an einen Zahler")).toBeTruthy();
    const table = screen.getByTestId("dues-review-table");
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(table).toHaveTextContent("keine E-Mail beim Zahler");
    expect(table).toHaveTextContent("selbst");

    fireEvent.click(screen.getByRole("switch", { name: "Nur umgeleitete" }));
    expect(within(table).getAllByRole("row")).toHaveLength(3);

    const next = screen.getByRole("button", { name: "Weiter zum Ausstellen" });
    expect(next).toBeDisabled();
    fireEvent.click(screen.getByTestId("dues-routed-check"));
    expect(next).toBeEnabled();
  });
});
