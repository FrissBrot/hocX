import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const stepUpFetchMock = vi.fn();
const replaceMock = vi.fn();
const toastMock = vi.fn();
let search = "";

vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error { status = 500; },
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn().mockResolvedValue(true) }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/privacy-breaches",
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(search),
}));

import { AdminPrivacyBreaches } from "./admin-privacy-breaches";
import { joinDateTime, splitDateTime } from "@/lib/admin/privacy-breaches";

const BREACH_ID = "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const summary = {
  id: BREACH_ID, reference: "2026-001", title: "Export an falsche Adresse", status: "confirmed", discovered_at: "2026-11-28T08:00:00Z",
  deadline_at: "2026-11-30T08:00:00Z", operator_role: "processor", risk_level: "medium", authority_status: "open", tenants: 2,
  tenants_notified: 1, overdue: true, closed_at: null, updated_at: "2026-11-29T08:00:00Z",
};
const list = { items: [summary], total: 1, offset: 0, limit: 50, counts: { total: 3, open: 1, overdue: 1, this_year: 3 } };

describe("AdminPrivacyBreaches (Verzeichnis der Datenschutzverletzungen)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    stepUpFetchMock.mockReset();
    replaceMock.mockReset();
    search = "";
    window.history.replaceState(null, "", "/admin/privacy-breaches");
  });

  it("zeigt Kennzahlen für alle Einträge und öffnet einen Eintrag per Tastatur über die URL", async () => {
    browserApiFetchMock.mockResolvedValue(list);
    render(<AdminPrivacyBreaches />);
    const kpis = await screen.findByRole("region", { name: "Kennzahlen des Verzeichnisses" });
    expect(within(kpis).getByText("Einträge gesamt")).toBeTruthy();
    expect(screen.getByText("1 von 2 gemeldet")).toBeTruthy();
    expect(screen.getAllByText("Frist verpasst").length).toBeGreaterThan(0);

    const open = screen.getByRole("button", { name: "Eintrag 2026-001 öffnen" });
    open.focus();
    expect(document.activeElement).toBe(open);
    fireEvent.click(open);
    expect(replaceMock).toHaveBeenCalledWith(`/admin/privacy-breaches?breach=${BREACH_ID}`, { scroll: false });
  });

  it("legt einen Eintrag mit Passkey an (Zeitpunkt der Entdeckung mit Zeitzone)", async () => {
    browserApiFetchMock.mockResolvedValue(list);
    stepUpFetchMock.mockResolvedValue({ ...summary, id: BREACH_ID, reference: "2026-002" });
    render(<AdminPrivacyBreaches />);
    fireEvent.click(await screen.findByRole("button", { name: "Neuer Eintrag" }));
    const dialog = screen.getByRole("dialog", { name: "Neuer Eintrag" });
    fireEvent.change(within(dialog).getByLabelText(/^Kurzbezeichnung/), { target: { value: "Fehlversand" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Eintrag anlegen" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalled());
    const [purpose, path, init] = stepUpFetchMock.mock.calls[0];
    expect([purpose, path, init.method]).toEqual(["privacy-breach", "/api/admin/privacy-breaches", "POST"]);
    const body = JSON.parse(init.body);
    expect(body.title).toBe("Fehlversand");
    expect(body.discovered_at).toMatch(/Z$/);
    expect(body.detection_source).toBe("monitoring");
  });

  it("zeigt bei einem Filter einen eigenen leeren Zustand", async () => {
    search = "status=closed";
    browserApiFetchMock.mockResolvedValue({ ...list, items: [], total: 0 });
    render(<AdminPrivacyBreaches />);
    expect(await screen.findByText("Keine Einträge für diese Auswahl.")).toBeTruthy();
    expect(browserApiFetchMock.mock.calls[0][0]).toContain("status=closed");
  });
});

describe("Datum und Uhrzeit (Ortszeit ↔ ISO)", () => {
  it("geht hin und zurück ohne Verlust", () => {
    const iso = joinDateTime("2026-11-30", "14:05")!;
    expect(splitDateTime(iso)).toEqual({ date: "2026-11-30", time: "14:05" });
    expect(joinDateTime("", "10:00")).toBeNull();
    expect(splitDateTime(null)).toEqual({ date: "", time: "" });
  });
});
