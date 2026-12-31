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

const published: AdminDpaVersion = {
  ...draft, id: "p1", version: "0.9", valid_from: "2026-01-01", title: "AVV", published_at: "2025-12-20T10:00:00Z", is_current: true, acceptance_count: 1,
  content_sha256: "c90d" + "0".repeat(56) + "3381",
};
const acceptedCounts: AdminDpaAcceptances = { ...acceptances, counts: { tenants: 2, accepted_any: 1, accepted_current: 1 }, current_version: "0.9" };

describe("AdminDpa (Plattform-Admin › Rechtliches)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    stepUpFetchMock.mockReset();
    toastMock.mockReset();
    confirmMock.mockReset();
  });

  it("warnt, solange nichts veröffentlicht ist, und bietet den Entwurf direkt zum Veröffentlichen an", () => {
    render(<AdminDpa initialVersions={[draft]} initialAcceptances={acceptances} />);

    expect(screen.getByText("Es ist keine Version veröffentlicht")).toBeTruthy();
    expect(screen.getByText(/Der Entwurf 1.0 ist bereit/)).toBeTruthy();
    expect(screen.getAllByText("Entwurf").length).toBeGreaterThan(0);
    // Hauptaktion ist dann «Veröffentlichen», «Neuer Entwurf» tritt zurück (eine Primäraktion)
    expect(screen.getByRole("button", { name: "Neuer Entwurf" }).className).toBe("button-secondary");
    expect(document.querySelectorAll(".button-primary")).toHaveLength(1);
    expect(screen.getByText(/sobald eine Version veröffentlicht ist/)).toBeTruthy();
  });

  it("nennt Veröffentlichungs- und Anlagedatum als Schweizer Kalendertag (23:30 UTC = Folgetag)", () => {
    const late: AdminDpaVersion = { ...published, published_at: "2026-12-31T23:30:00Z" };
    const lateDraft: AdminDpaVersion = { ...draft, created_at: "2026-12-31T23:30:00Z" };
    render(<AdminDpa initialVersions={[late, lateDraft]} initialAcceptances={acceptedCounts} />);

    expect(screen.getByText("veröffentlicht 01.01.2027")).toBeTruthy();
    expect(screen.getByText("angelegt 01.01.2027")).toBeTruthy();
  });

  it("zeigt die aktuelle Version im Statusband mit Kennzahlen und den Stand je Organisation", async () => {
    browserApiFetchMock.mockResolvedValue({ ...acceptedCounts, items: [acceptedCounts.items[1]], total: 1 });
    const onStatusChange = vi.fn();
    render(<AdminDpa initialVersions={[published, draft]} initialAcceptances={acceptedCounts} onStatusChange={onStatusChange} />);

    const band = screen.getByRole("region", { name: "AVV 0.9" });
    expect(within(band).getByText(/Prüfsumme sha256 c90d…3381/)).toBeTruthy();
    expect(within(band).getByText("1 von 2 (50 %)")).toBeTruthy();
    expect(within(screen.getByText("Pfadi Muster").closest("tr")!).getByText("Ältere Version")).toBeTruthy();
    expect(within(screen.getByText("Turnverein").closest("tr")!).getByText("Nicht angenommen")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Pfadi Muster" }).getAttribute("href")).toBe("/admin/tenants/t1");

    // Kachel im Band filtert die Annahmen (Knopf mit aria-pressed)
    fireEvent.click(within(band).getByRole("button", { name: /Noch nicht angenommen/ }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/dpa/acceptances?status=none&offset=0&limit=50"));
    expect(onStatusChange).toHaveBeenCalledWith("none");
    expect(within(band).getByRole("button", { name: /Noch nicht angenommen/ }).getAttribute("aria-pressed")).toBe("true");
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
    expect(within(dialog).getByText(/Länge: 5 von 200’000 Zeichen|Länge: 5 von 200.000 Zeichen|Länge: 5 von 200'000 Zeichen/)).toBeTruthy();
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
    expect(JSON.parse(init.body)).toEqual({ valid_from: "2027-01-01", title: "AVV Entwurf", body_markdown: "# AVV", source_ref: null, change_summary: null, version: "1.0" });
  });

  it("veröffentlicht erst im Bestätigungsdialog (nicht umkehrbar, mit Passkey)", async () => {
    stepUpFetchMock.mockResolvedValue({});
    browserApiFetchMock.mockImplementation((path: string) => Promise.resolve(
      path.includes("notify-preview") ? { tenants: 2, recipients: 3 }
        : path.includes("acceptances") ? acceptances : [{ ...draft, published_at: "2026-11-28T11:00:00Z", is_current: true }],
    ));
    render(<AdminDpa initialVersions={[draft]} initialAcceptances={acceptances} />);

    const row = screen.getByRole("button", { name: "Version 1.0" }).closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: "Veröffentlichen" }));
    let dialog = screen.getByRole("dialog", { name: "Version 1.0 veröffentlichen?" });
    expect(within(dialog).getByText("Das lässt sich nicht rückgängig machen")).toBeTruthy();
    expect(within(dialog).getByText(/juristisch geprüft/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Abbrechen" }));
    expect(stepUpFetchMock).not.toHaveBeenCalled();

    fireEvent.click(within(row).getByRole("button", { name: "Veröffentlichen" }));
    dialog = screen.getByRole("dialog", { name: "Version 1.0 veröffentlichen?" });
    // 1.10: Mail an die Vereins-Admins ist standardmässig an, der Empfängerkreis steht dabei
    expect(within(dialog).getByRole("switch", { name: "Organisationen per E-Mail informieren" })).toBeChecked();
    expect(await within(dialog).findByText(/2 Organisationen, 3 Konten/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Unwiderruflich veröffentlichen" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("platform-settings", "/api/admin/dpa/versions/d1/publish", { method: "POST", body: JSON.stringify({ notify: true }) }));
    expect((await screen.findAllByText("Aktuell")).length).toBeGreaterThan(0);
  });

  it("löscht einen Entwurf erst nach der Rückfrage", async () => {
    confirmMock.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    stepUpFetchMock.mockResolvedValue(undefined);
    browserApiFetchMock.mockResolvedValue([]);
    render(<AdminDpa initialVersions={[draft]} initialAcceptances={acceptances} />);

    fireEvent.click(screen.getByRole("button", { name: "Entwurf 1.0 löschen" }));
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(confirmMock.mock.calls[0][0]).toMatchObject({ title: "Entwurf 1.0 löschen?", tone: "danger" });
    expect(stepUpFetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Entwurf 1.0 löschen" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("platform-settings", "/api/admin/dpa/versions/d1", { method: "DELETE", body: "" }));
  });

  it("zeigt eine veröffentlichte Version unveränderlich und legt daraus einen neuen Entwurf an", async () => {
    browserApiFetchMock.mockResolvedValue({ ...published, body_markdown: "# AVV 0.9", source_ref: "docs/legal/avv.md" });
    render(<AdminDpa initialVersions={[published]} initialAcceptances={acceptedCounts} />);

    fireEvent.click(screen.getByRole("button", { name: "Version 0.9" }));
    const dialog = await screen.findByRole("dialog", { name: "Version 0.9" });
    expect(within(dialog).getByText("# AVV 0.9")).toBeTruthy();
    expect(within(dialog).getByText(published.content_sha256)).toBeTruthy();
    expect(within(dialog).queryByRole("textbox")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Neue Version daraus" }));

    const form = screen.getByRole("dialog", { name: "Neuer Entwurf" });
    expect((within(form).getByLabelText(/^Vertragstext/) as HTMLTextAreaElement).value).toBe("# AVV 0.9");
    expect((within(form).getByLabelText(/^Version/) as HTMLInputElement).value).toBe("");
    expect((within(form).getByLabelText(/^Quelle/) as HTMLInputElement).value).toBe("docs/legal/avv.md");
  });

  it("filtert die Annahmen serverseitig", async () => {
    browserApiFetchMock.mockResolvedValue({ ...acceptedCounts, items: [acceptedCounts.items[1]], total: 1 });
    render(<AdminDpa initialVersions={[published]} initialAcceptances={acceptedCounts} />);

    fireEvent.click(screen.getByRole("tab", { name: /Keine Annahme/ }));

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/dpa/acceptances?status=none&offset=0&limit=50"));
    await waitFor(() => expect(screen.queryByText("Pfadi Muster")).toBeNull());
  });
});
