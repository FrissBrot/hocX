import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const showToastMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
  ApiError: class ApiError extends Error {},
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));

import { ProtocolClassificationDialog } from "./protocol-classification-dialog";

const INFO = {
  classification: 2, classification_min: 1, level: 2, reasons: ["fines"], projected_minimum: 2,
  exception_active: false, final: false, can_raise: true, can_lower: true,
};

// Protokoll im gemeinsamen Dialog «Stufe ändern» (1.19, Design Nr. 102): Auswahlkarten, Senken im selben
// Dialog mit Pflicht-Begründung, Hinweise zum Inhalt über den Karten
describe("ProtocolClassificationDialog", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
  });

  it("senkt mit Begründung im selben Dialog", async () => {
    browserApiFetchMock.mockImplementation((_url: string, init?: { method?: string }) =>
      Promise.resolve(init?.method === "PUT" ? { ...INFO, classification: 1, level: 1 } : INFO));
    const onLevel = vi.fn();
    const onClose = vi.fn();
    render(<ProtocolClassificationDialog protocolId="p-1" editable onClose={onClose} onLevel={onLevel} />);
    expect(await screen.findByText(/Enthält Bussen: beim Abschliessen/)).toBeInTheDocument();
    const radios = screen.getAllByRole("radio");
    expect(radios).toHaveLength(2);
    expect(radios[1]).toBeChecked();
    expect(screen.getByText("aktuell")).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Stufe speichern" });
    expect(save).toBeDisabled();

    fireEvent.click(radios[0]);
    expect(save).toBeDisabled();
    expect(browserApiFetchMock).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Bussen sind erledigt" } });
    expect(save).toBeEnabled();
    fireEvent.click(save);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const [url, init] = browserApiFetchMock.mock.calls[1];
    expect(url).toBe("/api/protocols/p-1/classification");
    expect(JSON.parse(init.body)).toEqual({ classification: 1, reason: "Bussen sind erledigt" });
    expect(init.stepUpDescription).toBeTruthy();
    expect(onLevel).toHaveBeenLastCalledWith(1);
  });

  it("stuft ohne Begründung hoch", async () => {
    browserApiFetchMock.mockImplementation((_url: string, init?: { method?: string }) =>
      Promise.resolve(init?.method === "PUT" ? { ...INFO, level: 2 } : { ...INFO, classification: 1, level: 1, reasons: [] }));
    const onClose = vi.fn();
    render(<ProtocolClassificationDialog protocolId="p-1" editable onClose={onClose} onLevel={vi.fn()} />);
    const radios = await screen.findAllByRole("radio");
    fireEvent.click(radios[1]);
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stufe speichern" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(JSON.parse(browserApiFetchMock.mock.calls[1][1].body)).toEqual({ classification: 2, reason: null });
  });

  it("sperrt die tiefere Karte mit Grund, wenn Senken nicht erlaubt ist", async () => {
    browserApiFetchMock.mockResolvedValue({ ...INFO, classification_min: 2, can_lower: false });
    render(<ProtocolClassificationDialog protocolId="p-1" editable onClose={vi.fn()} onLevel={vi.fn()} />);
    const internal = await screen.findByRole("radio", { name: "Intern" });
    expect(internal).toBeDisabled();
    expect(screen.getAllByText(/Mindeststufe aus dem Inhalt/).length).toBeGreaterThan(0);
  });

  it("zeigt ohne Recht nur die Stufe und «Schliessen»", async () => {
    browserApiFetchMock.mockResolvedValue(INFO);
    render(<ProtocolClassificationDialog protocolId="p-1" editable={false} onClose={vi.fn()} onLevel={vi.fn()} />);
    const radios = await screen.findAllByRole("radio");
    expect(radios.every((radio) => (radio as HTMLInputElement).disabled)).toBe(true);
    expect(screen.queryByRole("button", { name: "Stufe speichern" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Schliessen" }).length).toBeGreaterThan(0);
  });
});
