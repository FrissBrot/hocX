import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import { SetupOverview } from "./setup-overview";
import { makeState } from "./setup-fixtures.test-helpers";
import type { SetupState } from "@/types/api";

function renderOverview(state: SetupState, props: { personal?: boolean } = {}) {
  return render(
    <ToastProvider>
      <ConfirmProvider>
        <SetupOverview initialState={state} {...props} />
      </ConfirmProvider>
    </ToastProvider>,
  );
}

function rowOf(key: string): HTMLElement {
  return document.querySelector(`tr[data-step="${key}"]`) as HTMLElement;
}

describe("SetupOverview", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockImplementation((path: string) => Promise.resolve(path === "/api/setup" ? makeState() : null));
  });

  it("filtert nach Offen, Erledigt und Nicht nötig", async () => {
    renderOverview(makeState());
    expect(rowOf("profil")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Offen/ }));
    expect(rowOf("profil")).toBeNull();
    expect(rowOf("members")).toBeTruthy(); // übersprungen zählt als offen
    fireEvent.click(screen.getByRole("tab", { name: /Nicht nötig/ }));
    expect(rowOf("photos")).toBeTruthy();
    expect(rowOf("avv")).toBeNull();
  });

  it("zeigt gesperrte Module getrennt und ohne Aktionen", () => {
    renderOverview(makeState());
    const locked = rowOf("domain");
    expect(within(locked).getByText("Nicht in eurem Abo")).toBeInTheDocument();
    expect(within(locked).queryByRole("button")).toBeNull();
    expect(within(locked).queryByRole("link")).toBeNull();
  });

  it("AVV lässt sich nicht als «nicht nötig» markieren", () => {
    renderOverview(makeState());
    expect(within(rowOf("avv")).queryByRole("button", { name: /Nicht nötig/ })).toBeNull();
    expect(within(rowOf("avv")).getByText("Wichtig")).toBeInTheDocument();
  });

  it("markiert per Tastatur mit Bestätigung als «nicht nötig»", async () => {
    renderOverview(makeState());
    const button = within(rowOf("members")).getByRole("button", { name: "Nicht nötig: Mitglieder" });
    // Tastatur: echter <button> im Tab-Fluss, Enter löst click aus
    button.focus();
    expect(button).toHaveFocus();
    fireEvent.click(button);
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("«Mitglieder» als nicht nötig markieren?");
    fireEvent.click(within(dialog).getByRole("button", { name: "Nicht nötig" }));
    await waitFor(() =>
      expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/steps/members", { method: "PUT", body: JSON.stringify({ status: "not_needed" }) }),
    );
  });

  it("«Doch erledigen» setzt den Schritt wieder auf offen", async () => {
    renderOverview(makeState());
    fireEvent.click(within(rowOf("photos")).getByRole("button", { name: "Doch erledigen: Fotos" }));
    await waitFor(() =>
      expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/steps/photos", { method: "PUT", body: JSON.stringify({ status: "open" }) }),
    );
  });

  it("blendet den Bereich nach Rückfrage aus und übersetzt die AVV-Sperre", async () => {
    browserApiFetchMock.mockImplementation((path: string) =>
      path === "/api/setup/mode" ? Promise.reject(Object.assign(new Error("x"), { detail: { code: "dpa_required" } })) : Promise.resolve(null),
    );
    renderOverview(makeState({ mode: "wizard" }));
    fireEvent.click(screen.getByRole("button", { name: "Diesen Bereich ausblenden" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Diesen Bereich ausblenden" }));
    expect(await screen.findByText(/Bitte zuerst den Auftragsbearbeitungsvertrag annehmen/)).toBeInTheDocument();
  });

  it("zeigt im Profil nur die persönlichen Schritte", () => {
    renderOverview(makeState(), { personal: true });
    expect(rowOf("security")).toBeTruthy();
    expect(rowOf("profil")).toBeNull();
  });
});
