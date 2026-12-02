import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ChartCycleSelection } from "./chart-cycle-selection";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: api }));

const one = [{ id: "cycle-1", name: "Scharjahr", is_primary: true }];
const two = [...one, { id: "cycle-2", name: "Kalenderjahr", is_primary: false }];

describe("Zykluswahl für Diagramme", () => {
  beforeEach(() => api.mockReset());

  it("zeigt gespeicherte relative Auswahl und übernimmt den vorherigen Zyklus", async () => {
    api.mockResolvedValue(two);
    const onChange = vi.fn();
    render(<ChartCycleSelection config={{ cycle_config_id: "cycle-1", cycle_offset: -2 }} onChange={onChange} />);
    await waitFor(() => expect(screen.getByText("Scharjahr")).toBeTruthy());
    const selected = screen.getAllByRole("button").filter((button) => button.getAttribute("aria-pressed") === "true");
    expect(selected).toHaveLength(1);
    expect(selected[0].textContent).toContain("2");
    fireEvent.click(screen.getByRole("button", { name: /Vorheriger Zyklus/ }));
    expect(onChange).toHaveBeenCalledWith({ cycle_config_id: "cycle-1", cycle_offset: -1 });
  });

  it("zeigt ohne Zyklusfilter keine relative Auswahl", () => {
    api.mockResolvedValue(two);
    render(<ChartCycleSelection config={{}} onChange={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Aktueller Zyklus" })).toBeNull();
  });

  it("bietet bei nur einem Jahreszyklus keine Auswahl, nur ein Häkchen (per Tastatur)", async () => {
    api.mockResolvedValue(one);
    const onChange = vi.fn();
    render(<ChartCycleSelection config={{}} onChange={onChange} />);
    const checkbox = await screen.findByRole("checkbox", { name: /Scharjahr/ });
    expect(screen.queryByRole("combobox")).toBeNull();
    checkbox.focus();
    expect(document.activeElement).toBe(checkbox);
    fireEvent.click(checkbox);
    expect(onChange).toHaveBeenCalledWith({ cycle_config_id: "cycle-1", cycle_offset: 0 });
  });
});
