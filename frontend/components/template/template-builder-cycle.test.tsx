import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CycleConfigSummary } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }) }));

import { TemplateBuilder } from "./template-builder";

const cfg = (id: string, name: string, isPrimary: boolean): CycleConfigSummary => ({
  id, tenant_id: "t", name, reset_month: 7, reset_day: 31, is_primary: isPrimary,
});

async function createWith(configs: CycleConfigSummary[]) {
  api.mockResolvedValueOnce({ id: "tpl", name: "Höck", status: "active", version: 1 });
  render(<TemplateBuilder initialTemplates={[]} availableCycleConfigs={configs} />);
  fireEvent.click(screen.getByRole("button", { name: "+ Vorlage" }));
  fireEvent.change(screen.getByPlaceholderText("Name der Vorlage"), { target: { value: "Höck" } });
}

describe("Neue Protokollvorlage: Hauptzyklus", () => {
  beforeEach(() => api.mockReset());

  it("verwendet bei nur einem Jahreszyklus diesen still (keine Auswahl)", async () => {
    await createWith([cfg("only", "Scharjahr", true)]);
    expect(screen.queryByText("Jahreszyklus")).toBeNull();
    fireEvent.submit(screen.getByPlaceholderText("Name der Vorlage").closest("form")!);
    await waitFor(() => expect(api).toHaveBeenCalled());
    expect(JSON.parse(api.mock.calls[0][1].body).cycle_config_id).toBe("only");
  });

  it("wählt bei mehreren Jahreszyklen den Hauptzyklus vor und zeigt die Auswahl", async () => {
    await createWith([cfg("a", "Kalenderjahr", false), cfg("p", "Scharjahr", true)]);
    expect(screen.getByText("Jahreszyklus")).toBeTruthy();
    fireEvent.submit(screen.getByPlaceholderText("Name der Vorlage").closest("form")!);
    await waitFor(() => expect(api).toHaveBeenCalled());
    expect(JSON.parse(api.mock.calls[0][1].body).cycle_config_id).toBe("p");
  });

  it("legt mit einem Startpunkt die Vorlage über das Preset an (Hauptzyklus mitgegeben)", async () => {
    await createWith([cfg("a", "Kalenderjahr", false), cfg("p", "Scharjahr", true)]);
    fireEvent.change(screen.getByDisplayValue("Leer beginnen"), { target: { value: "vorstand" } });
    fireEvent.submit(screen.getByPlaceholderText("Vorstandssitzung").closest("form")!);
    await waitFor(() => expect(api).toHaveBeenCalled());
    expect(api.mock.calls[0][0]).toBe("/api/templates/presets/vorstand");
    expect(JSON.parse(api.mock.calls[0][1].body)).toEqual({ name: "Höck", cycle_config_id: "p" });
  });
});
