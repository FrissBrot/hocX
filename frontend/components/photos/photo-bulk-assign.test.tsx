import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const showToastMock = vi.fn();
const confirmMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/components/mobile/mobile-data", () => ({
  fetchAllPages: () => Promise.resolve([{ id: "ev-1", title: "Lagerfeuer", event_date: "2026-07-01" }]),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { PhotoBulkAssign } from "./photo-bulk-assign";

function renderAssign() {
  const onDone = vi.fn();
  const chunked = vi.fn(async (_label: string, run: (ids: string[]) => Promise<unknown>) => ({ results: [await run(["f1", "f2"])], failedChunks: 0 }));
  render(<PhotoBulkAssign selectedCount={2} busy={false} setBusy={() => {}} chunked={chunked as never} onDone={onDone} />);
  return { onDone, chunked };
}

async function chooseTarget(label: string) {
  fireEvent.click(screen.getByRole("button", { name: "Zuordnen" }));
  const trigger = await screen.findByRole("button", { name: /Ziel wählen/ });
  // Tastatur: Pfeil runter öffnet die Auswahl wie ein natives Select
  fireEvent.keyDown(trigger, { key: "ArrowDown" });
  fireEvent.click(await screen.findByRole("option", { name: label }));
}

describe("Sammelaktion «Zuordnen» (Upload-Verlauf)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
    confirmMock.mockReset();
    browserApiFetchMock.mockImplementation((url: string) => {
      if (url === "/api/files/albums") return Promise.resolve([{ id: "al-1", name: "Sommer", is_shared: false }]);
      if (url === "/api/cycle-configs") return Promise.resolve([{ id: "cy-1", name: "Pfadijahr" }]);
      if (url === "/api/submission-assignments") return Promise.resolve([{ id: "as-1", title: "Lager" }]);
      if (url === "/api/submission-assignments/as-1/elements") return Promise.resolve([{ element_ref: "manual", label: "Fotos" }]);
      if (url === "/api/files/bulk-assign-target") return Promise.resolve({ updated_ids: ["f1", "f2"], not_found_ids: [] });
      return Promise.resolve(null);
    });
  });

  it("zeigt Alben, Zyklen, Abgabe-Elemente und Termine gruppiert in einer Auswahl", async () => {
    renderAssign();
    fireEvent.click(screen.getByRole("button", { name: "Zuordnen" }));
    fireEvent.click(await screen.findByRole("button", { name: /Ziel wählen/ }));
    const labels = (await screen.findAllByRole("option")).map((option) => option.textContent);
    expect(labels).toEqual(["Ziel wählen…✓", "Album · Sommer", "Zyklus · Pfadijahr", "Abgabe · Lager – Fotos", "Termin · Lagerfeuer (01.07.2026)"]);
  });

  it("ordnet einem Zyklus über die neue Sammelroute zu", async () => {
    const { onDone } = renderAssign();
    await chooseTarget("Zyklus · Pfadijahr");
    fireEvent.click(screen.getAllByRole("button", { name: "Zuordnen" }).at(-1)!);
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    const call = browserApiFetchMock.mock.calls.find(([url]) => url === "/api/files/bulk-assign-target");
    expect(JSON.parse(call![1].body)).toEqual({ file_ids: ["f1", "f2"], cycle_config_id: "cy-1" });
    expect(showToastMock).toHaveBeenCalledWith("2 Fotos zugeordnet: Zyklus · Pfadijahr", "success");
  });

  it("ordnet einem Abgabe-Element mit Abgabe und Element-Referenz zu", async () => {
    renderAssign();
    await chooseTarget("Abgabe · Lager – Fotos");
    fireEvent.click(screen.getAllByRole("button", { name: "Zuordnen" }).at(-1)!);
    await waitFor(() => expect(browserApiFetchMock.mock.calls.some(([url]) => url === "/api/files/bulk-assign-target")).toBe(true));
    const call = browserApiFetchMock.mock.calls.find(([url]) => url === "/api/files/bulk-assign-target");
    expect(JSON.parse(call![1].body)).toEqual({ file_ids: ["f1", "f2"], submission_assignment_id: "as-1", submission_element_ref: "manual" });
  });

  it("nutzt für Termine die bestehende Sammelroute", async () => {
    browserApiFetchMock.mockImplementationOnce(() => Promise.resolve([])); // Alben
    renderAssign();
    await chooseTarget("Termin · Lagerfeuer (01.07.2026)");
    fireEvent.click(screen.getAllByRole("button", { name: "Zuordnen" }).at(-1)!);
    await waitFor(() => expect(browserApiFetchMock.mock.calls.some(([url]) => url === "/api/files/bulk-event-link")).toBe(true));
    const call = browserApiFetchMock.mock.calls.find(([url]) => url === "/api/files/bulk-event-link");
    expect(JSON.parse(call![1].body)).toEqual({ file_ids: ["f1", "f2"], mode: "set", event_id: "ev-1" });
  });
});
