import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CycleConfigSummary } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: api,
  ApiError: class ApiError extends Error {
    constructor(message: string, public kind?: string, public status?: number, public detail?: unknown) {
      super(message);
    }
  },
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
const confirm = vi.hoisted(() => vi.fn().mockResolvedValue(true));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));

import { CycleConfigManager, sortCycleConfigs } from "./cycle-config-manager";

const cfg = (id: string, name: string, isPrimary: boolean, month = 7, day = 31): CycleConfigSummary => ({
  id, tenant_id: "t", name, reset_month: month, reset_day: day, name_pattern: null, is_primary: isPrimary,
});

describe("Seite Jahreszyklus", () => {
  beforeEach(() => {
    api.mockReset();
    toast.mockReset();
  });

  it("zeigt den Hauptzyklus zuerst mit Badge und wechselt ihn per Tastatur", async () => {
    const scharjahr = cfg("a", "Scharjahr", true);
    const kalender = cfg("b", "Kalenderjahr", false, 12, 31);
    render(<CycleConfigManager initialConfigs={[kalender, scharjahr]} />);
    const cards = document.querySelectorAll(".responsibility-card");
    expect(cards[0].textContent).toContain("Scharjahr");
    expect(within(cards[0] as HTMLElement).getByText("Hauptzyklus")).toBeTruthy();
    // Nur der Nicht-Hauptzyklus hat die Aktion
    const make = screen.getAllByRole("button", { name: "Als Hauptzyklus festlegen" });
    expect(make).toHaveLength(1);
    api.mockResolvedValueOnce({ ...kalender, is_primary: true });
    make[0].focus();
    expect(document.activeElement).toBe(make[0]);
    fireEvent.click(make[0]);
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/cycle-configs/b/primary", { method: "POST" }));
    await waitFor(() => expect(document.querySelectorAll(".responsibility-card")[0].textContent).toContain("Kalenderjahr"));
    expect(toast).toHaveBeenCalledWith(expect.stringContaining("Kalenderjahr"), "success");
  });

  it("sperrt das Löschen des Hauptzyklus, solange es andere gibt", async () => {
    render(<CycleConfigManager initialConfigs={[cfg("a", "Scharjahr", true), cfg("b", "Kalenderjahr", false)]} />);
    const firstCard = document.querySelectorAll(".responsibility-card")[0] as HTMLElement;
    fireEvent.click(within(firstCard).getByRole("button", { name: "Löschen" }));
    expect(await screen.findByText(/Lege zuerst einen anderen als Hauptzyklus fest/)).toBeTruthy();
    expect(api).not.toHaveBeenCalled();
  });

  it("legt einen Jahreszyklus aus einer Vorlage an (Pfeiltasten-Gruppe, Saison 30.6.)", async () => {
    render(<CycleConfigManager initialConfigs={[]} />);
    fireEvent.click(screen.getByRole("button", { name: /Neuer Jahreszyklus/ }));
    const radios = screen.getAllByRole("radio");
    expect(radios.map((radio) => radio.closest("label")?.textContent)).toEqual([
      expect.stringContaining("Kalenderjahr"),
      expect.stringContaining("Scharjahr"),
      expect.stringContaining("Saison"),
      expect.stringContaining("Geschäftsjahr"),
      expect.stringContaining("Eigener"),
    ]);
    // Native Radio-Gruppe: ein gemeinsamer Name, genau eine Option gewählt
    expect(new Set(radios.map((radio) => radio.getAttribute("name"))).size).toBe(1);
    fireEvent.click(radios[2]);
    expect(screen.getAllByRole("textbox")[0]).toHaveValue("Saison");
    // Erster Jahreszyklus: kein Häkchen, wird automatisch Hauptzyklus
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByText(/automatisch der Hauptzyklus/)).toBeTruthy();
    api.mockResolvedValueOnce(cfg("n", "Saison", true, 6, 30));
    fireEvent.click(screen.getByRole("button", { name: "Jahreszyklus erstellen" }));
    await waitFor(() => expect(api).toHaveBeenCalled());
    const [url, init] = api.mock.calls[0];
    expect(url).toBe("/api/cycle-configs");
    expect(JSON.parse(init.body)).toEqual({ name: "Saison", name_pattern: "Saison [cy]/[cy_end]", reset_month: 6, reset_day: 30 });
  });

  it("GV-Jahr zeigt freie Stichtag-Felder, weitere Jahreszyklen bieten «Als Hauptzyklus»", async () => {
    render(<CycleConfigManager initialConfigs={[cfg("a", "Scharjahr", true)]} />);
    fireEvent.click(screen.getByRole("button", { name: /Neuer Jahreszyklus/ }));
    expect(screen.queryByLabelText("Stichtag: Tag")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: /Geschäftsjahr/ }));
    fireEvent.change(screen.getByLabelText("Stichtag: Monat"), { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("Stichtag: Tag"), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /Als Hauptzyklus festlegen/ }));
    api.mockResolvedValueOnce(cfg("n", "Geschäftsjahr", true, 4, 30));
    fireEvent.click(screen.getByRole("button", { name: "Jahreszyklus erstellen" }));
    await waitFor(() => expect(api).toHaveBeenCalled());
    expect(JSON.parse(api.mock.calls[0][1].body)).toMatchObject({ reset_month: 4, reset_day: 30, is_primary: true });
    // Der bisherige Hauptzyklus verliert die Markierung
    await waitFor(() => expect(document.querySelectorAll(".responsibility-card")[0].textContent).toContain("Geschäftsjahr"));
    expect(screen.getAllByText("Hauptzyklus")).toHaveLength(1);
  });

  describe("aktuelles Zyklusjahr auf der Karte", () => {
    afterEach(() => vi.useRealTimers());

    // Stichtag 15.7.: Zyklus beginnt am 16.7. Am 20.7.2026 gilt also 2026/2027 (wie get_cycle_year im Backend).
    it("beachtet den Stichtag-Tag, nicht nur den Monat", () => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(new Date("2026-07-20T10:00:00+02:00"));
      render(<CycleConfigManager initialConfigs={[cfg("a", "Scharjahr", true, 7, 15)]} />);
      expect(document.querySelector(".cycle-meta-current")?.textContent).toBe("2026/2027");
    });

    it("am Stichtag selbst gilt noch der alte Zyklus, am Tag danach der neue", () => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(new Date("2026-07-15T12:00:00+02:00"));
      const { unmount } = render(<CycleConfigManager initialConfigs={[cfg("a", "Scharjahr", true, 7, 15)]} />);
      expect(document.querySelector(".cycle-meta-current")?.textContent).toBe("2025/2026");
      unmount();
      vi.setSystemTime(new Date("2026-07-16T12:00:00+02:00"));
      render(<CycleConfigManager initialConfigs={[cfg("a", "Scharjahr", true, 7, 15)]} />);
      expect(document.querySelector(".cycle-meta-current")?.textContent).toBe("2026/2027");
    });
  });

  it("sortiert Hauptzyklus zuerst, dann nach Name", () => {
    expect(sortCycleConfigs([cfg("1", "B", false), cfg("2", "C", true), cfg("3", "A", false)]).map((c) => c.name)).toEqual(["C", "A", "B"]);
  });
});
