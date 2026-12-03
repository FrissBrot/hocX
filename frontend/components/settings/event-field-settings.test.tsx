import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: apiFetch }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import { DEFAULT_EVENT_FIELD_CONFIG, publishEventFieldConfig } from "@/lib/hooks/use-event-field-config";

import { EventFieldSettings } from "./event-field-settings";

// Einstellungen › Termine (1.12): Spezialfelder mit eigenem Namen und Schalter «Sichtbar».

describe("EventFieldSettings", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
    publishEventFieldConfig(DEFAULT_EVENT_FIELD_CONFIG);
    apiFetch.mockImplementation((_url: string, init?: RequestInit) => Promise.resolve(JSON.parse(String(init?.body ?? "{}"))));
  });

  it("blendet ein Feld per Tastatur (Leertaste auf dem Schalter) aus und speichert", async () => {
    render(<EventFieldSettings />);
    const save = screen.getByRole("button", { name: "Speichern" });
    expect(save).toBeDisabled();
    expect(screen.getAllByText("Personen")).toHaveLength(3);
    expect(screen.getAllByText("Uhrzeit")).toHaveLength(2);

    const toggle = screen.getByRole("switch", { name: "Spezial 3 sichtbar" });
    expect(toggle).toBeChecked();
    toggle.focus();
    // Checkbox mit role=switch: Leertaste schaltet (jsdom löst sie als Klick aus)
    fireEvent.click(toggle);
    expect(toggle).not.toBeChecked();
    expect(screen.getByRole("status")).toHaveTextContent("Ungespeicherte Änderungen");

    fireEvent.change(screen.getByRole("textbox", { name: "Eigener Name für Spezial 1" }), { target: { value: "Leitung" } });
    fireEvent.submit(save.closest("form")!);
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Spezialfelder gespeichert", "success"));
    const [url, init] = apiFetch.mock.calls[0];
    expect(url).toBe("/api/event-field-config");
    expect(init.method).toBe("PUT");
    const body = JSON.parse(init.body);
    expect(body.spezial3_ids).toEqual({ label: "", hidden: true });
    expect(body.spezial1_ids).toEqual({ label: "Leitung", hidden: false });
  });
});
