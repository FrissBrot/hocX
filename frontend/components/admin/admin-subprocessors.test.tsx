import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const stepUpFetchMock = vi.fn();
const toastMock = vi.fn();
const confirmMock = vi.fn();

vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { AdminSubprocessors, type AdminSubprocessorList } from "./admin-subprocessors";

const entry = {
  id: "s1", name: "Beispiel Hosting AG", purpose: "Betrieb der Server", country: "Schweiz", data_categories: "Alle Daten der Plattform",
  sort_order: 10, updated_at: "2026-11-28T10:00:00Z",
};
const filled: AdminSubprocessorList = { items: [entry], changed_at: "2026-11-28T10:00:00Z" };

describe("AdminSubprocessors (Plattform-Admin › Rechtliches)", () => {
  beforeEach(() => {
    stepUpFetchMock.mockReset();
    toastMock.mockReset();
    confirmMock.mockReset();
  });

  it("warnt bei leerer Liste (öffentliche Seite zeigt «wird ergänzt»)", () => {
    render(<AdminSubprocessors initialList={{ items: [], changed_at: null }} />);

    expect(screen.getByRole("alert").textContent).toContain("Die Liste ist leer");
    expect(screen.getByText("Die Liste wurde noch nie gepflegt.")).toBeTruthy();
  });

  it("legt einen Eintrag über den Passkey an und weist auf die Benachrichtigung hin", async () => {
    stepUpFetchMock.mockResolvedValue(filled);
    render(<AdminSubprocessors initialList={{ items: [], changed_at: null }} />);

    fireEvent.click(screen.getByRole("button", { name: "Eintrag hinzufügen" }));
    const dialog = screen.getByRole("dialog", { name: "Unterauftragsbearbeiter hinzufügen" });
    expect(within(dialog).getByText(/Speichern benachrichtigt die Vereins-Admins/)).toBeTruthy();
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
    stepUpFetchMock.mockResolvedValue({ items: [], changed_at: "2026-11-28T11:00:00Z" });
    render(<AdminSubprocessors initialList={filled} />);

    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Beispiel Hosting AG" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Löschen" }));
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(stepUpFetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Beispiel Hosting AG" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Löschen" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("platform-settings", "/api/admin/subprocessors/s1", { method: "DELETE", body: "" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Beispiel Hosting AG" })).toBeNull());
  });
});
