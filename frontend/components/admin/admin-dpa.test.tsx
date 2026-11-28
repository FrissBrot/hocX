import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const stepUpFetchMock = vi.fn();
const toastMock = vi.fn();
const confirmMock = vi.fn();

vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { AdminDpa, type AdminDpaAcceptances, type AdminDpaVersion } from "./admin-dpa";

const draft: AdminDpaVersion = {
  id: "d1", version: "1.0", valid_from: "2027-01-01", title: "AVV Entwurf", source_ref: null, content_sha256: "a".repeat(64),
  published_at: null, created_at: "2026-11-28T10:00:00Z", is_current: false, acceptance_count: 0,
};
const acceptances: AdminDpaAcceptances = {
  items: [
    { tenant_id: "t1", tenant_name: "Pfadi Muster", version: "0.9", accepted_at: "2026-06-01T08:00:00Z", accepted_role: "admin", is_current: false },
    { tenant_id: "t2", tenant_name: "Turnverein", version: null, accepted_at: null, accepted_role: null, is_current: false },
  ],
  total: 2, offset: 0, limit: 50, counts: { tenants: 2, accepted_any: 1, accepted_current: 0 }, current_version: null,
};

describe("AdminDpa (Plattform-Admin › Rechtliches)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    stepUpFetchMock.mockReset();
    toastMock.mockReset();
    confirmMock.mockReset();
  });

  it("warnt, solange nichts veröffentlicht ist, und zeigt Entwürfe und den Stand je Verein", () => {
    render(<AdminDpa initialVersions={[draft]} initialAcceptances={acceptances} />);

    expect(screen.getByText(/keine Version veröffentlicht/)).toBeTruthy();
    expect(screen.getByText("Entwurf")).toBeTruthy();
    expect(within(screen.getByText("Pfadi Muster").closest("tr")!).getByText("Ältere Version")).toBeTruthy();
    expect(within(screen.getByText("Turnverein").closest("tr")!).getByText("Nicht angenommen")).toBeTruthy();
  });

  it("legt einen Entwurf nur mit gültiger Version über den Passkey an", async () => {
    stepUpFetchMock.mockResolvedValue({});
    browserApiFetchMock.mockResolvedValue([draft]);
    render(<AdminDpa initialVersions={[]} initialAcceptances={acceptances} />);

    fireEvent.click(screen.getByRole("button", { name: "Neuer Entwurf" }));
    const dialog = screen.getByRole("dialog", { name: "Neuer Entwurf" });
    const save = within(dialog).getByRole("button", { name: "Entwurf speichern" });
    expect(save).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText(/^Version/), { target: { value: "1.0 beta" } });
    fireEvent.change(within(dialog).getByLabelText("Titel"), { target: { value: "AVV Entwurf" } });
    fireEvent.change(within(dialog).getByLabelText(/^Vertragstext/), { target: { value: "# AVV" } });
    const validFrom = within(dialog).getByLabelText("Gültig ab");
    fireEvent.change(validFrom, { target: { value: "01.01.2027" } });
    fireEvent.blur(validFrom);
    expect(save).toBeDisabled(); // Leerzeichen in der Version
    fireEvent.change(within(dialog).getByLabelText(/^Version/), { target: { value: "1.0" } });
    await waitFor(() => expect(save).not.toBeDisabled());
    fireEvent.click(save);

    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledTimes(1));
    const [purpose, path, init] = stepUpFetchMock.mock.calls[0];
    expect([purpose, path, init.method]).toEqual(["platform-settings", "/api/admin/dpa/versions", "POST"]);
    expect(JSON.parse(init.body)).toEqual({ valid_from: "2027-01-01", title: "AVV Entwurf", body_markdown: "# AVV", source_ref: null, version: "1.0" });
  });

  it("veröffentlicht erst nach der Rückfrage (nicht umkehrbar)", async () => {
    confirmMock.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    stepUpFetchMock.mockResolvedValue({});
    browserApiFetchMock.mockImplementation((path: string) => Promise.resolve(path.includes("acceptances") ? acceptances : [{ ...draft, published_at: "2026-11-28T11:00:00Z", is_current: true }]));
    render(<AdminDpa initialVersions={[draft]} initialAcceptances={acceptances} />);

    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Version 1.0" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Veröffentlichen" }));
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(confirmMock.mock.calls[0][0].message).toContain("juristisch geprüft");
    expect(stepUpFetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Version 1.0" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Veröffentlichen" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("platform-settings", "/api/admin/dpa/versions/d1/publish", { method: "POST", body: "" }));
    expect(await screen.findByText("Aktuell")).toBeTruthy();
  });

  it("filtert die Annahmen serverseitig", async () => {
    browserApiFetchMock.mockResolvedValue({ ...acceptances, items: [acceptances.items[1]], total: 1 });
    render(<AdminDpa initialVersions={[draft]} initialAcceptances={acceptances} />);

    fireEvent.click(screen.getByRole("tab", { name: "Keine Annahme" }));

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/dpa/acceptances?status=none&offset=0&limit=50"));
    await waitFor(() => expect(screen.queryByText("Pfadi Muster")).toBeNull());
  });
});
