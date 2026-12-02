import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const stepUpFetchMock = vi.fn();
const toastMock = vi.fn();
const confirmMock = vi.fn();

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { AdminSubprocessors, type AdminSubprocessorList } from "./admin-subprocessors";

const entry = {
  id: "s1", name: "Beispiel Hosting AG", purpose: "Betrieb der Server", country: "Schweiz", data_categories: "Alle Daten der Plattform",
  sort_order: 10, updated_at: "2026-11-28T10:00:00Z",
};
const filled: AdminSubprocessorList = { items: [entry], changed_at: "2026-11-28T10:00:00Z", notified_at: null, notice_pending: true };
const empty: AdminSubprocessorList = { items: [], changed_at: null, notified_at: null, notice_pending: false };

describe("AdminSubprocessors (Plattform-Admin › Rechtliches)", () => {
  beforeEach(() => {
    stepUpFetchMock.mockReset();
    browserApiFetchMock.mockReset();
    toastMock.mockReset();
    confirmMock.mockReset();
  });

  it("warnt bei leerer Liste (öffentliche Seite zeigt «wird ergänzt»)", () => {
    render(<AdminSubprocessors initialList={empty} />);

    expect(screen.getByRole("alert").textContent).toContain("Die Liste ist leer");
    // Leere Liste: nichts zu informieren
    expect(screen.getByRole("button", { name: "Organisationen informieren" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Eintrag hinzufügen" }).className).toBe("button-primary");
    expect(screen.getByText(/Die Liste wurde noch nie gepflegt\./)).toBeTruthy();
  });

  it("legt einen Eintrag über den Passkey an, ohne die Organisationen automatisch zu benachrichtigen", async () => {
    stepUpFetchMock.mockResolvedValue(filled);
    render(<AdminSubprocessors initialList={empty} />);

    fireEvent.click(screen.getByRole("button", { name: "Eintrag hinzufügen" }));
    const dialog = screen.getByRole("dialog", { name: "Beigezogenen Dienstleister hinzufügen" });
    expect(within(dialog).getByText(/Die Organisationen informierst du danach mit «Organisationen informieren»/)).toBeTruthy();
    const save = within(dialog).getByRole("button", { name: "Speichern" });
    expect(save).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Anbieter"), { target: { value: " Beispiel Hosting AG " } });
    fireEvent.change(within(dialog).getByLabelText("Zweck"), { target: { value: "Betrieb der Server" } });
    fireEvent.change(within(dialog).getByLabelText(/^Staat/), { target: { value: "Schweiz" } });
    fireEvent.change(within(dialog).getByLabelText("Datenkategorien"), { target: { value: "Alle Daten der Plattform" } });
    fireEvent.change(within(dialog).getByLabelText(/^Reihenfolge/), { target: { value: "1.5" } });
    expect(save).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText(/^Reihenfolge/), { target: { value: "10" } });
    fireEvent.click(save);

    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledTimes(1));
    const [purpose, path, init] = stepUpFetchMock.mock.calls[0];
    expect([purpose, path, init.method]).toEqual(["platform-settings", "/api/admin/subprocessors", "POST"]);
    expect(JSON.parse(init.body)).toEqual({
      name: "Beispiel Hosting AG", purpose: "Betrieb der Server", country: "Schweiz", data_categories: "Alle Daten der Plattform", sort_order: 10,
    });
    expect(await screen.findByRole("button", { name: "Beispiel Hosting AG" })).toBeTruthy();
  });

  it("löscht erst nach der Rückfrage", async () => {
    confirmMock.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    stepUpFetchMock.mockResolvedValue({ ...empty, changed_at: "2026-11-28T11:00:00Z" });
    render(<AdminSubprocessors initialList={filled} />);

    fireEvent.click(screen.getByRole("button", { name: "Beispiel Hosting AG löschen" }));
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(confirmMock.mock.calls[0][0]).toMatchObject({ title: "«Beispiel Hosting AG» aus der Liste löschen?", tone: "danger" });
    expect(stepUpFetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Beispiel Hosting AG löschen" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("platform-settings", "/api/admin/subprocessors/s1", { method: "DELETE", body: "" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Beispiel Hosting AG" })).toBeNull());
  });

  it("weist darauf hin, dass die Liste seit der letzten Information geändert wurde, mit «informieren» als Hauptaktion", () => {
    const { unmount } = render(<AdminSubprocessors initialList={filled} />);
    expect(screen.getByText("Organisationen noch nicht informiert")).toBeTruthy();
    expect(screen.getByText("Die Admins der Organisationen wurden über diese Liste noch nie informiert.")).toBeTruthy();
    unmount();

    render(<AdminSubprocessors initialList={{ ...filled, notified_at: "2026-11-20T09:00:00Z" }} />);
    expect(screen.getByText(/Die Liste wurde am 28.11.2026 geändert. .* zuletzt am 20.11.2026 informiert/)).toBeTruthy();
    // Eintrag seit der Information geändert: markiert
    expect(within(screen.getByRole("button", { name: "Beispiel Hosting AG" }).closest("tr")!).getByText("geändert 28.11.2026")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Organisationen informieren" }).className).toBe("button-primary");
    expect(screen.getByRole("button", { name: "Eintrag hinzufügen" }).className).toBe("button-secondary");
    expect(document.querySelectorAll(".button-primary")).toHaveLength(1);
  });

  it("verlinkt die öffentliche Seite, wenn sie erreichbar ist", () => {
    render(<AdminSubprocessors initialList={filled} publicUrl="https://website.example/subprocessors" />);
    expect(screen.getByRole("link", { name: "Öffentliche Seite" }).getAttribute("href")).toBe("https://website.example/subprocessors");
  });

  it("zeigt ohne ausstehende Änderung nur, wann zuletzt informiert wurde", () => {
    render(<AdminSubprocessors initialList={{ ...filled, notified_at: "2026-11-28T12:00:00Z", notice_pending: false }} />);

    expect(screen.getByText(/Organisationen zuletzt informiert:/)).toBeTruthy();
    expect(screen.queryByText(/noch nicht informiert/)).toBeNull();
  });

  it("«Organisationen informieren»: Vorschau des Empfängerkreises, optionales Datum und Text, Versand über den Passkey", async () => {
    browserApiFetchMock.mockResolvedValue({ tenants: 3, recipients: 5 });
    stepUpFetchMock.mockResolvedValue({ ...filled, notified_at: "2026-11-28T12:00:00Z", notice_pending: false, tenants: 3, recipients: 5 });
    render(<AdminSubprocessors initialList={filled} />);

    const open = screen.getByRole("button", { name: "Organisationen informieren" });
    open.focus();
    expect(document.activeElement).toBe(open);
    fireEvent.click(open);
    const dialog = screen.getByRole("dialog", { name: "Organisationen informieren" });
    const send = within(dialog).getByRole("button", { name: "Jetzt informieren" });
    expect(send).toBeDisabled(); // erst mit Vorschau
    expect(await within(dialog).findByText("5 Admins in 3 Organisationen erhalten die E-Mail.")).toBeTruthy();
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/subprocessors/notify-preview");
    const dateField = within(dialog).getByRole("textbox", { name: /Datum des Wechsels/ });
    fireEvent.change(dateField, { target: { value: "01.02.2027" } });
    fireEvent.blur(dateField);
    fireEvent.change(within(dialog).getByLabelText(/^Kurzer Text/), { target: { value: " Wechsel des Hosting-Anbieters " } });
    fireEvent.click(send);

    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("platform-settings", "/api/admin/subprocessors/notify", {
      method: "POST", body: JSON.stringify({ effective_date: "2027-02-01", message: "Wechsel des Hosting-Anbieters" }),
    }));
    await waitFor(() => expect(toastMock).toHaveBeenCalledWith("5 Admins in 3 Organisationen informiert.", "success"));
    expect(screen.queryByText(/noch nie informiert/)).toBeNull();
    expect(screen.queryByText("Organisationen noch nicht informiert")).toBeNull();
  });

  it("verschickt nichts, wenn es keine Empfänger gibt", async () => {
    browserApiFetchMock.mockResolvedValue({ tenants: 0, recipients: 0 });
    render(<AdminSubprocessors initialList={filled} />);

    fireEvent.click(screen.getByRole("button", { name: "Organisationen informieren" }));
    const dialog = screen.getByRole("dialog", { name: "Organisationen informieren" });
    expect(await within(dialog).findByText(/keine Empfänger/)).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Jetzt informieren" })).toBeDisabled();
    expect(stepUpFetchMock).not.toHaveBeenCalled();
  });

  it("zeigt vor dem Versand eine Vorschau des Hinweises mit den Änderungen, Datum und Text", async () => {
    browserApiFetchMock.mockResolvedValue({
      tenants: 2, recipients: 2, changes_basis: "timestamps",
      changes: [
        { status: "new", name: "Neumail", purpose: "E-Mail-Versand", country: "USA", data_categories: "E-Mail-Adressen" },
        { status: "removed", name: "Altmail", purpose: "Versand", country: "USA", data_categories: "" },
      ],
    });
    render(<AdminSubprocessors initialList={filled} publicUrl="https://www.example.ch/subprocessors" />);
    fireEvent.click(screen.getByRole("button", { name: "Organisationen informieren" }));
    const dialog = screen.getByRole("dialog", { name: "Organisationen informieren" });
    const preview = await within(dialog).findByRole("region", { name: "Vorschau des Hinweises" });
    expect(within(preview).getByRole("heading", { name: "Neue Liste der beigezogenen Dienstleister" })).toBeTruthy();
    expect(preview.textContent).toContain("Name der Organisation");
    expect(within(preview).getByText("Altmail").tagName).toBe("DEL");
    expect(within(preview).getByRole("button", { name: "Verstanden" })).toBeDisabled();
    expect(within(dialog).getByText(/seither entfernte nicht/)).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText(/^Kurzer Text/), { target: { value: "Wir wechseln den Mailversand" } });
    expect(preview.textContent).toContain("Wir wechseln den Mailversand");
  });
});
