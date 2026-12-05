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

  it("Bestätigung alle 2 Jahre: vorbelegtes Formular, Bestätigungen neu setzen, per Enter senden", async () => {
    const approved: NonprofitState = {
      ...base,
      status: "approved",
      approved_at: "2024-12-20T10:00:00Z",
      verified_at: "2024-12-20T10:00:00Z",
      eligible: true,
      expires_at: "2026-12-20T10:00:00Z",
      confirm_due: true,
      details: {
        legal_form: "association", purpose: "Turnen für Kinder", contribution: "Offene Trainings", areas: ["sport"],
        website_url: null, evidence: null, contact_name: "Anna", contact_role: "Präsidentin",
      },
    };
    fetchMock.mockImplementation(async (_path: string, init?: RequestInit) =>
      init?.method === "POST" ? { ...approved, confirm_due: false, reconfirmed_at: "2026-12-04T10:00:00Z", expires_at: "2028-12-04T10:00:00Z" } : approved,
    );
    render(<TenantNonprofitPanel />);
    const submit = await screen.findByRole("button", { name: "Angaben bestätigen" });
    expect(screen.getByText(/läuft am .* ab/)).toBeVisible();
    // Vorbelegt mit dem letzten Stand, die beiden Bestätigungen gelten je Zeitpunkt
    expect(screen.getByLabelText(/^Zweck der Organisation/)).toHaveValue("Turnen für Kinder");
    expect(screen.getByLabelText("Sport und Bewegung")).toBeChecked();
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/nicht gewinnorientiert/));
    fireEvent.click(screen.getByLabelText(/überwiegend ehrenamtlich/));
    expect(submit).toBeEnabled();
    fireEvent.submit(submit.closest("form") as HTMLFormElement);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/nonprofit/confirmation", expect.objectContaining({ method: "POST" })));
    expect(toast).toHaveBeenCalledWith(expect.stringMatching(/zwei Jahre bestätigt/), "success");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Angaben bestätigen" })).toBeNull());
  });

  it("nach Ablauf: Bestätigung wird zum Antrag auf Verlängerung, danach Hinweis «wird geprüft»", async () => {
    const expired: NonprofitState = {
      ...base,
      status: "approved",
      approved_at: "2024-12-01T10:00:00Z",
      verified_at: "2024-12-01T10:00:00Z",
      eligible: true,
      expires_at: "2026-12-01T10:00:00Z",
      confirm_due: true,
      expired: true,
      details: {
        legal_form: "association", purpose: "Turnen für Kinder", contribution: "Offene Trainings", areas: ["sport"],
        website_url: null, evidence: null, contact_name: "Anna", contact_role: "Präsidentin",
      },
    };
    fetchMock.mockImplementation(async (_path: string, init?: RequestInit) =>
      init?.method === "POST" ? { ...expired, renewal_requested_at: "2026-12-05T10:00:00Z" } : expired,
    );
    render(<TenantNonprofitPanel />);
    const submit = await screen.findByRole("button", { name: "Verlängerung beantragen" });
    expect(screen.getByText(/hocX prüft sie und verlängert die Zulassung/)).toBeVisible();
    fireEvent.click(screen.getByLabelText(/nicht gewinnorientiert/));
    fireEvent.click(screen.getByLabelText(/überwiegend ehrenamtlich/));
    fireEvent.submit(submit.closest("form") as HTMLFormElement);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/nonprofit/confirmation", expect.objectContaining({ method: "POST" })));
    expect(toast).toHaveBeenCalledWith(expect.stringMatching(/prüft euren Antrag auf Verlängerung/), "success");
    // Antrag offen: Hinweis statt Formular, Aktualisieren per Knopf (aria-expanded)
    expect(await screen.findByText(/Antrag auf Verlängerung vom .* wird von hocX geprüft/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Verlängerung beantragen" })).toBeNull();
    const update = screen.getByRole("button", { name: "Antrag aktualisieren" });
    expect(update).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(update);
    expect(await screen.findByRole("button", { name: "Verlängerung beantragen" })).toBeVisible();
  });

  it("nur lesen nach Entzug und Entzug mit der Verifizierung werden erklärt", async () => {
    fetchMock.mockResolvedValue({ ...base, revoked_at: "2026-10-01T10:00:00Z", revoked_reason: "verification_revoked", read_only_since: "2027-01-02T06:00:00Z" });
    render(<TenantNonprofitPanel />);
    expect(await screen.findByText(/zusammen mit der Verifizierung/)).toBeVisible();
    expect(screen.getByText(/nur noch lesbar \(Zulassung entzogen/)).toBeVisible();
    // Kein Self-Service: Hinweis, dass hocX umstellt
    expect(screen.getByText(/selbst buchen müsst ihr nichts/)).toBeVisible();
  });
});
