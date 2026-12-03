import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AblageAddButton, importHref } from "./ablage-add-button";

const browserApiFetchMock = vi.fn();
const pushMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock }),
}));

// Hinzufügen-Menü der Ablage (Design 53288f050355): Hauptknopf lädt vom Gerät, der Pfeil öffnet
// alle anderen Wege - Tastaturvertrag des Menüknopfs (Pfeil runter öffnet, Escape schliesst).
describe("AblageAddButton", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    pushMock.mockReset();
    browserApiFetchMock.mockResolvedValue([{ key: "microsoft", tiers: [], default_tier: "", info: {} }, { key: "dropbox", tiers: [], default_tier: "", info: {} }]);
  });

  it("Hauptknopf öffnet die Auswahl vom Gerät", () => {
    const onPickLocal = vi.fn();
    render(<AblageAddButton area="photos" onPickLocal={onPickLocal} canImport />);
    fireEvent.click(screen.getByRole("button", { name: "Fotos hinzufügen" }));
    expect(onPickLocal).toHaveBeenCalled();
    expect(browserApiFetchMock).not.toHaveBeenCalled();
  });

  it("Pfeil runter öffnet das Menü mit Gerät, Ordner, eingerichteten Cloud-Diensten und Verlauf; Escape schliesst", async () => {
    render(<AblageAddButton area="files" onPickLocal={vi.fn()} canImport historyHref="/files/uploads" />);
    const more = screen.getByRole("button", { name: "Weitere Wege zum Hinzufügen" });
    expect(more).toHaveAttribute("aria-haspopup", "menu");
    more.focus();
    await act(async () => {
      fireEvent.keyDown(more, { key: "ArrowDown" });
    });
    const menu = screen.getByRole("menu", { name: "Hinzufügen" });
    expect(more).toHaveAttribute("aria-expanded", "true");
    const items = screen.getAllByRole("menuitem").map((item) => item.textContent);
    expect(items).toEqual([
      expect.stringContaining("Dateien auswählen"),
      expect.stringContaining("Ganzen Ordner hochladen"),
      expect.stringContaining("OneDrive & SharePoint"),
      expect.stringContaining("Dropbox"),
      expect.stringContaining("ZIP-Archiv oder Google Takeout"),
      "Laufende und bisherige Importe im Verlauf",
    ]);
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/cloud-import/providers");
    fireEvent.click(screen.getByRole("menuitem", { name: /Dropbox/ }));
    expect(pushMock).toHaveBeenCalledWith("/files/import?source=dropbox");
    expect(menu).not.toBeInTheDocument();

    await act(async () => {
      fireEvent.keyDown(more, { key: "ArrowDown" });
    });
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("ohne Import-Recht nur die Auswahl vom Gerät, keine Anfrage an den Import", async () => {
    const onPickLocal = vi.fn();
    render(<AblageAddButton area="photos" onPickLocal={onPickLocal} canImport={false} />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Weitere Wege zum Hinzufügen" }));
    });
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([expect.stringContaining("Fotos und Videos auswählen")]);
    fireEvent.click(screen.getByRole("menuitem"));
    expect(onPickLocal).toHaveBeenCalled();
    expect(browserApiFetchMock).not.toHaveBeenCalled();
  });

  it("Import-Link merkt sich die Herkunft Fotos", () => {
    expect(importHref("google_photos", "photos")).toBe("/files/import?source=google_photos&from=photos");
    expect(importHref("folder", "files")).toBe("/files/import?source=folder");
  });
});
