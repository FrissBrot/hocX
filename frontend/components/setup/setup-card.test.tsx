import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import { SetupCard } from "./setup-card";
import { makeState } from "./setup-fixtures.test-helpers";
import type { SetupState } from "@/types/api";

function renderCard(state: SetupState) {
  return render(
    <ToastProvider>
      <ConfirmProvider>
        <SetupCard initialState={state} />
      </ConfirmProvider>
    </ToastProvider>,
  );
}

describe("SetupCard", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue(null);
  });

  it("zeigt Ring mit Zugangsnamen und die nächsten Schritte, «Neu im Abo» zuerst", () => {
    renderCard(makeState());
    expect(screen.getByRole("img", { name: "2 von 6 Schritten erledigt" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Einrichtung abschliessen" })).toBeInTheDocument();
    const links = screen.getAllByRole("link", { name: /^Jetzt erledigen:/ });
    expect(links).toHaveLength(3);
    // Kartenmodus: direkt zur Seite der Funktion
    expect(links[0]).toHaveAttribute("href", "/submission-assignments");
    expect(screen.getByText("Neu in eurem Abo")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Alle 6 Schritte ansehen" })).toHaveAttribute("href", "/tenant-settings/setup");
  });

  it("führt im Assistenten-Modus in den Assistenten", () => {
    renderCard(makeState({ mode: "wizard" }));
    expect(screen.getAllByRole("link", { name: /^Jetzt erledigen:/ })[1]).toHaveAttribute("href", "/setup?step=avv");
  });

  it("Mitglieder sehen ihren Titel und den Link ins Profil", () => {
    renderCard(makeState({ can_manage: false, next: ["security"], progress: { done: 0, total: 1, open: 1 } }));
    expect(screen.getByRole("heading", { name: "Noch 1 Schritt für dich" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Den Schritt ansehen" })).toHaveAttribute("href", "/profile/setup");
  });

  it("bleibt weg, wenn das Backend sie nicht sichtbar meldet", () => {
    const { container } = renderCard(makeState({ card: { visible: false, hidden: true, reminder_due: false } }));
    expect(container).toBeEmptyDOMElement();
  });

  it("blendet nach Bestätigung per Tastatur aus", async () => {
    renderCard(makeState());
    // Kompakt wie im Design: «×» oben rechts
    const hide = screen.getByRole("button", { name: "Karte ausblenden" });
    hide.focus();
    fireEvent.click(hide);
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Karte ausblenden?");
    fireEvent.click(screen.getByRole("button", { name: "Ausblenden" }));
    await waitFor(() =>
      expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/card", { method: "POST", body: JSON.stringify({ hidden: true }) }),
    );
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Einrichtung abschliessen" })).not.toBeInTheDocument());
  });

  it("erinnert nach 14 Tagen einmal und merkt sich das", async () => {
    renderCard(makeState({ card: { visible: true, hidden: true, reminder_due: true } }));
    expect(screen.getByRole("heading", { name: "Einrichtung noch offen" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Verstanden" }));
    await waitFor(() =>
      expect(browserApiFetchMock).toHaveBeenCalledWith("/api/setup/card", {
        method: "POST",
        body: JSON.stringify({ hidden: true, reminder_shown: true }),
      }),
    );
  });
});
