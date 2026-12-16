import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const showToastMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));

import { ProtocolClassificationDialog } from "./protocol-classification-dialog";

const INFO = {
  classification: 2, classification_min: 1, level: 2, reasons: ["fines"], projected_minimum: 2,
  exception_active: false, final: false, can_raise: true, can_lower: true,
};

// «Klassifizierung» und «Stufe senken» (1.17, Design «Popups im Editor»): Optionskarten, Senken als
// eigener Schritt mit Begründung
describe("ProtocolClassificationDialog", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
  });

  it("zeigt die Stufen als Optionskarten und senkt erst nach dem eigenen Schritt mit Begründung", async () => {
    browserApiFetchMock.mockImplementation((_url: string, init?: { method?: string }) =>
      Promise.resolve(init?.method === "PUT" ? { ...INFO, classification: 1, level: 1 } : INFO));
    const onLevel = vi.fn();
    const onClose = vi.fn();
    render(<ProtocolClassificationDialog protocolId="p-1" editable onClose={onClose} onLevel={onLevel} />);
    expect(await screen.findByText(/Enthält Bussen: beim Abschliessen/)).toBeInTheDocument();
    const radios = screen.getAllByRole("radio");
    expect(radios).toHaveLength(2);
    expect(radios[1]).toBeChecked();
    expect(screen.getByRole("button", { name: "Speichern" })).toBeDisabled();

    fireEvent.click(radios[0]);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    // Eigener Schritt «Stufe senken»: ohne Begründung gesperrt, roter Knopf
    expect(await screen.findByRole("dialog", { name: "Stufe senken" })).toBeInTheDocument();
    const lower = screen.getByRole("button", { name: "Stufe senken" });
    expect(lower).toBeDisabled();
    expect(lower).toHaveClass("button-danger");
    expect(browserApiFetchMock).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Bussen sind erledigt" } });
    fireEvent.click(lower);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const [url, init] = browserApiFetchMock.mock.calls[1];
    expect(url).toBe("/api/protocols/p-1/classification");
    expect(JSON.parse(init.body)).toEqual({ classification: 1, reason: "Bussen sind erledigt" });
    expect(onLevel).toHaveBeenLastCalledWith(1);
  });

  it("stuft ohne Zwischenschritt hoch", async () => {
    browserApiFetchMock.mockImplementation((_url: string, init?: { method?: string }) =>
      Promise.resolve(init?.method === "PUT" ? { ...INFO, level: 2 } : { ...INFO, classification: 1, level: 1, reasons: [] }));
    const onClose = vi.fn();
    render(<ProtocolClassificationDialog protocolId="p-1" editable onClose={onClose} onLevel={vi.fn()} />);
    const radios = await screen.findAllByRole("radio");
    fireEvent.click(radios[1]);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(JSON.parse(browserApiFetchMock.mock.calls[1][1].body)).toEqual({ classification: 2, reason: null });
  });
});
