import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const toast = vi.fn();
const confirm = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (path: string, init?: RequestInit) => fetchMock(path, init) }));

import { TenantNonprofitPanel, type NonprofitState } from "./tenant-nonprofit-panel";

// hocX Nonprofit: Reiter «Nonprofit» unter Abo & Nutzung - Antrag, Status, Ablehnungsgrund und
// Nonprofit-Abos aus dem Katalog; Formular per Tastatur bedienbar.

const base: NonprofitState = {
  status: "none",
  approved_at: null,
  revoked_at: null,
  verified_at: null,
  eligible: false,
  current_plan_code: "starter",
  applications: [],
  plans: [
    { code: "np", name: "NP Basis", description: null, price_monthly_rp: 500, price_yearly_rp: 6000, included_user_limit: 15, included_storage_bytes: 25 * 1024 ** 3, current: false },
  ],
  legal_forms: ["association", "foundation", "cooperative", "group", "other"],
  areas: ["youth", "sport"],
};

beforeEach(() => {
  toast.mockReset();
  confirm.mockReset();
  fetchMock.mockReset();
});

describe("TenantNonprofitPanel", () => {
  it("lässt den Antrag erst mit allen Pflichtangaben zu und sendet ihn per Enter (Formular-Submit)", async () => {
    fetchMock.mockImplementation(async (_path: string, init?: RequestInit) => {
      if (init?.method === "POST") return { ...base, status: "pending", applications: [{ status: "pending", requested_at: "2026-12-04T10:00:00Z" }] };
      return base;
    });
    render(<TenantNonprofitPanel />);
    const submit = await screen.findByRole("button", { name: "Antrag einreichen" });
    expect(submit).toBeDisabled();
    expect(screen.getByText("NP Basis")).toBeVisible();
    expect(screen.getByText(/Buchbar nach der Genehmigung/)).toBeVisible();
    // Alle Felder sind echte, fokussierbare Formularelemente (Tab-Reihenfolge = DOM-Reihenfolge)
    for (const label of [/^Zweck der Organisation/, /^Beitrag zur Gesellschaft/, /^Kontaktperson/, /^Funktion/]) {
      const field = screen.getByLabelText(label);
      field.focus();
      expect(field).toHaveFocus();
    }

    fireEvent.change(screen.getByLabelText(/^Zweck der Organisation/), { target: { value: "Turnen für Kinder" } });
    fireEvent.change(screen.getByLabelText(/^Beitrag zur Gesellschaft/), { target: { value: "Offene Trainings" } });
    fireEvent.change(screen.getByLabelText(/^Kontaktperson/), { target: { value: "Anna" } });
    fireEvent.change(screen.getByLabelText(/^Funktion/), { target: { value: "Präsidentin" } });
    // Checkboxen: native <input type="checkbox"> (Leertaste löst click aus)
    fireEvent.click(screen.getByLabelText("Kinder und Jugend"));
    fireEvent.click(screen.getByLabelText(/nicht gewinnorientiert/));
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/überwiegend ehrenamtlich/));
    expect(submit).toBeEnabled();

    // Enter in einem Feld sendet das Formular (type="submit")
    fireEvent.submit(submit.closest("form") as HTMLFormElement);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/nonprofit/application", expect.objectContaining({ method: "POST" })));
    const body = JSON.parse(fetchMock.mock.calls.find(([, init]) => init?.method === "POST")?.[1].body as string);
    expect(body).toMatchObject({ legal_form: "association", areas: ["youth"], confirms_no_profit: true, confirms_volunteer_led: true, website_url: null });
    expect(await screen.findByText("In Prüfung")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Antrag einreichen" })).toBeNull();
  });

  it("ungültige Website sperrt den Antrag", async () => {
    fetchMock.mockResolvedValue(base);
    render(<TenantNonprofitPanel />);
    await screen.findByRole("button", { name: "Antrag einreichen" });
    const fields: [RegExp, string][] = [
      [/^Zweck der Organisation/, "x"],
      [/^Beitrag zur Gesellschaft/, "y"],
      [/^Kontaktperson/, "A"],
      [/^Funktion/, "B"],
      [/^Website/, "javascript:alert(1)"],
    ];
    for (const [label, value] of fields) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    fireEvent.click(screen.getByLabelText(/nicht gewinnorientiert/));
    fireEvent.click(screen.getByLabelText(/überwiegend ehrenamtlich/));
    expect(screen.getByRole("button", { name: "Antrag einreichen" })).toBeDisabled();
  });

  it("zeigt den Ablehnungsgrund und erlaubt einen neuen Antrag", async () => {
    fetchMock.mockResolvedValue({
      ...base,
      status: "rejected",
      applications: [{ status: "rejected", decision_note: "Bezahlte Geschäftsführung.", requested_at: "2026-11-01T10:00:00Z" }],
    });
    render(<TenantNonprofitPanel />);
    expect(await screen.findByText(/Bezahlte Geschäftsführung/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Antrag einreichen" })).toBeVisible();
  });

  it("offener Antrag: zurückziehen nach Rückfrage", async () => {
    const pending = { ...base, status: "pending", applications: [{ status: "pending", requested_at: "2026-12-01T10:00:00Z" }] };
    fetchMock.mockImplementation(async (_path: string, init?: RequestInit) => (init?.method === "DELETE" ? base : pending));
    confirm.mockResolvedValue(true);
    render(<TenantNonprofitPanel />);
    fireEvent.click(await screen.findByRole("button", { name: "Antrag zurückziehen" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/nonprofit/application", { method: "DELETE" }));
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" }));
  });

  it("zugelassen: Abos buchbar, Hinweis bei fehlender Verifizierung", async () => {
    fetchMock.mockResolvedValue({ ...base, status: "approved", approved_at: "2026-12-02T10:00:00Z", verified_at: null, eligible: false });
    render(<TenantNonprofitPanel />);
    expect(await screen.findByText(/Verifizierung eurer Organisation ist aufgehoben/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Antrag einreichen" })).toBeNull();
  });
});
