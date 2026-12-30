import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => fetchMock(...args) }));

import { AdminAssistantFeedback } from "./admin-assistant-feedback";

const reasons = { wrong: 3, incomplete: 2, nothing_found: 0, slow: 0 };

describe("AdminAssistantFeedback (Design Nr. 119)", () => {
  beforeEach(() => fetchMock.mockReset());

  it("zeigt Zahlen je Pfad mit Total und lädt den gewählten Zeitraum", async () => {
    fetchMock.mockResolvedValue({ days: 30, up: 48, down: 5, rows: [{ path: "data.todos", outcome: "answered", stage: "standard", questions: 412, up: 48, down: 5, reasons }] });
    render(<AdminAssistantFeedback />);
    expect(fetchMock).toHaveBeenCalledWith("/api/admin/assistant/feedback?days=30");
    expect((await screen.findAllByText("data.todos")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Falsch: 3 · Unvollständig: 2").length).toBeGreaterThan(0);
    expect(screen.getByText("Total")).toBeInTheDocument();
    expect(screen.getByText("48 hilfreich")).toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole("tab", { name: /7/ })); });
    await waitFor(() => expect(fetchMock).toHaveBeenLastCalledWith("/api/admin/assistant/feedback?days=7"));
  });

  it("leer: «Noch keine Daten»", async () => {
    fetchMock.mockResolvedValue({ days: 30, up: 0, down: 0, rows: [] });
    render(<AdminAssistantFeedback />);
    expect(await screen.findByText("Noch keine Daten")).toBeInTheDocument();
  });

  it("Fehler: Hinweis und «Nochmals» lädt neu", async () => {
    fetchMock.mockRejectedValueOnce(new Error("x")).mockResolvedValue({ days: 30, up: 0, down: 0, rows: [] });
    render(<AdminAssistantFeedback />);
    fireEvent.click(await screen.findByRole("button", { name: "Nochmals" }));
    expect(await screen.findByText("Noch keine Daten")).toBeInTheDocument();
  });
});
