import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
      if (init?.method === "POST") return { ...base, status: "pending", applications: [{ status: "pending", requested_at: "2026-12-04T10:00:00Z", legal_form: "association", purpose: "x", contribution: "y", areas: [], website_url: null, evidence: null, contact_name: "A", contact_role: "B" }] };
      return base;
    });
    render(<TenantNonprofitPanel />);
    // Die Seite zeigt nur Stand und Abos (Tabelle); der Antrag öffnet im Popup
    expect(screen.queryByRole("button", { name: "Antrag einreichen" })).toBeNull();
    expect(await screen.findByRole("columnheader", { name: "Preis" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Antrag stellen" }));
    expect(await screen.findByRole("dialog")).toBeVisible();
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
    expect(await screen.findAllByText("In Prüfung")).not.toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Antrag einreichen" })).toBeNull();
  });

  it("ungültige Website sperrt den Antrag", async () => {
    fetchMock.mockResolvedValue(base);
    render(<TenantNonprofitPanel />);
    fireEvent.click(await screen.findByRole("button", { name: "Antrag stellen" }));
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
    fireEvent.click(screen.getByRole("button", { name: "Neuen Antrag stellen" }));
    expect(await screen.findByRole("button", { name: "Antrag einreichen" })).toBeVisible();
  });

  it("offener Antrag: zurückziehen nach Rückfrage", async () => {
    const pending = {
      ...base,
      status: "pending",
      applications: [{
        status: "pending", requested_at: "2026-12-01T10:00:00Z", legal_form: "association", purpose: "Turnen für Kinder",
        contribution: "Offene Trainings", areas: ["sport"], website_url: null, evidence: "J+S 123", contact_name: "Anna", contact_role: "Präsidentin",
      }],
    };
    fetchMock.mockImplementation(async (_path: string, init?: RequestInit) => (init?.method === "DELETE" ? base : pending));
    confirm.mockResolvedValue(true);
    render(<TenantNonprofitPanel />);
    // Während der Prüfung: eingereichte Angaben sichtbar
    expect(await screen.findByText("Turnen für Kinder")).toBeVisible();
    expect(screen.getByText("Anna (Präsidentin)")).toBeVisible();
    expect(screen.getByText("J+S 123")).toBeVisible();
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
    expect(await screen.findByText(/läuft am .* ab/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Angaben bestätigen" }));
    const submit = within(await screen.findByRole("dialog")).getByRole("button", { name: "Angaben bestätigen" });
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
    expect(await screen.findByText(/hocX prüft sie und verlängert die Zulassung/)).toBeVisible();
    fireEvent.click(await screen.findByRole("button", { name: "Verlängerung beantragen" }));
    const submit = within(await screen.findByRole("dialog")).getByRole("button", { name: "Verlängerung beantragen" });
    fireEvent.click(screen.getByLabelText(/nicht gewinnorientiert/));
    fireEvent.click(screen.getByLabelText(/überwiegend ehrenamtlich/));
    fireEvent.submit(submit.closest("form") as HTMLFormElement);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/nonprofit/confirmation", expect.objectContaining({ method: "POST" })));
    expect(toast).toHaveBeenCalledWith(expect.stringMatching(/prüft euren Antrag auf Verlängerung/), "success");
    // Antrag offen: Zeile im Stand statt Formular, Aktualisieren über den Knopf (öffnet das Popup)
    expect(await screen.findByText("Verlängerung beantragt, in Prüfung")).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Antrag aktualisieren" }));
    expect(await screen.findByRole("button", { name: "Verlängerung beantragen" })).toBeVisible();
  });

  it("nur lesen nach Entzug und Entzug mit der Verifizierung werden erklärt", async () => {
    fetchMock.mockResolvedValue({ ...base, revoked_at: "2026-10-01T10:00:00Z", revoked_reason: "verification_revoked", read_only_since: "2027-01-02T06:00:00Z" });
    const { unmount } = render(<TenantNonprofitPanel />);
    // Höchstens ein Hinweis: «nur lesbar» geht vor; der Entzug steht als Zeile im Stand
    expect(await screen.findByText(/nur noch lesbar \(Zulassung entzogen/)).toBeVisible();
    expect(screen.queryByText(/zusammen mit der Verifizierung/)).toBeNull();
    expect(screen.getByText("Zulassung entzogen")).toBeVisible();
    unmount();
    fetchMock.mockResolvedValue({ ...base, revoked_at: "2026-10-01T10:00:00Z", revoked_reason: "verification_revoked" });
    render(<TenantNonprofitPanel />);
    expect(await screen.findByText(/zusammen mit der Verifizierung/)).toBeVisible();
    // Kein Self-Service: Hinweis, dass hocX umstellt
    expect(screen.getByText(/selbst buchen müsst ihr nichts/)).toBeVisible();
  });

  it("Entwurf: speichert ca. 1 s nach der letzten Eingabe und beim Schliessen, ohne Bestätigungen", async () => {
    const saved = { ...base, draft: { legal_form: "association", purpose: "Turnen", contribution: "", areas: [], website_url: "", evidence: "", contact_name: "", contact_role: "", updated_at: "2026-12-09T10:00:00Z", updated_by: "Anna" } };
    fetchMock.mockImplementation(async (_path: string, init?: RequestInit) => (init?.method === "PUT" ? saved : base));
    render(<TenantNonprofitPanel />);
    fireEvent.click(await screen.findByRole("button", { name: "Antrag stellen" }));
    vi.useFakeTimers();
    try {
      fireEvent.change(screen.getByLabelText(/^Zweck der Organisation/), { target: { value: "Tur" } });
      fireEvent.change(screen.getByLabelText(/^Zweck der Organisation/), { target: { value: "Turnen" } });
      fireEvent.click(screen.getByLabelText(/nicht gewinnorientiert/));
      await act(async () => { await vi.advanceTimersByTimeAsync(900); });
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
      await act(async () => { await vi.advanceTimersByTimeAsync(200); });
    } finally {
      vi.useRealTimers();
    }
    const puts = fetchMock.mock.calls.filter(([, init]) => init?.method === "PUT");
    expect(puts).toHaveLength(1);
    expect(puts[0][0]).toBe("/api/nonprofit/draft");
    const body = JSON.parse(puts[0][1].body as string);
    expect(body).toMatchObject({ purpose: "Turnen", legal_form: "association" });
    expect(body).not.toHaveProperty("confirms_no_profit");
    expect(body).not.toHaveProperty("confirms_volunteer_led");

    // Schliessen speichert wartende Eingaben sofort
    fireEvent.change(screen.getByLabelText(/^Kontaktperson/), { target: { value: "Anna" } });
    fireEvent.click(screen.getByRole("button", { name: "Schliessen" }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "PUT")).toHaveLength(2));
    // Entwurf auf der Seite: wer/wann, fehlende Pflichtangaben, Weiter bearbeiten
    expect(await screen.findByText(/Zuletzt bearbeitet von Anna am/)).toBeVisible();
    expect(screen.getByText(/Es fehlen noch: Beitrag zur Gesellschaft, Kontaktperson, Funktion/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Antrag stellen" })).toBeNull();
  });

  it("Entwurf: vorbelegt im Popup, Verwerfen nach Rückfrage", async () => {
    const draft = { legal_form: "foundation", purpose: "Aus dem Entwurf", contribution: "x", areas: ["sport"], website_url: "", evidence: "", contact_name: "A", contact_role: "B", updated_at: "2026-12-09T10:00:00Z", updated_by: null };
    fetchMock.mockImplementation(async (_path: string, init?: RequestInit) => (init?.method === "DELETE" ? base : { ...base, draft }));
    confirm.mockResolvedValue(true);
    render(<TenantNonprofitPanel />);
    expect(await screen.findByText(/Alle Pflichtangaben sind ausgefüllt/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Weiter bearbeiten" }));
    expect(await screen.findByLabelText(/^Zweck der Organisation/)).toHaveValue("Aus dem Entwurf");
    expect(screen.getByLabelText("Sport und Bewegung")).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Schliessen" }));
    fireEvent.click(await screen.findByRole("button", { name: "Entwurf verwerfen" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/nonprofit/draft", { method: "DELETE" }));
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" }));
    await waitFor(() => expect(screen.queryByText("Entwurf verwerfen")).toBeNull());
  });

  it("Stand als Zeilen mit Datum, höchstens ein Hinweis, Abos als Tabelle", async () => {
    fetchMock.mockResolvedValue({
      ...base, status: "approved", approved_at: "2024-12-02T10:00:00Z", verified_at: "2024-12-02T10:00:00Z", eligible: true,
      expires_at: "2026-12-20T10:00:00Z", confirm_due: true, expired: false,
    });
    render(<TenantNonprofitPanel />);
    expect(await screen.findByText("Als Nonprofit zugelassen und verifiziert")).toBeVisible();
    expect(screen.getByText("Zulassung gültig bis")).toBeVisible();
    expect(screen.getAllByRole("table")).toHaveLength(2);
    expect(screen.getAllByText(/läuft am/)).toHaveLength(1);
    expect(screen.getByRole("cell", { name: /NP Basis/ })).toBeVisible();
  });
});
