import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ProtocolAgendaItem } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {
    constructor(message: string, public kind: string, public status?: number, public detail?: unknown) {
      super(message);
    }
  },
  browserApiFetch: (url: string, init?: unknown) => api(url, init),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
const confirm = vi.hoisted(() => vi.fn());
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("@/components/ui/rich-text-editor", () => ({
  RichTextEditor: ({ value, onChange, readOnly }: { value: string; onChange: (value: string) => void; readOnly?: boolean }) =>
    <textarea aria-label="Text-Editor" value={value} readOnly={readOnly} onChange={(event) => onChange(event.target.value)} />,
}));
// Seit Editor 1a lädt der Abschnitt den Editor nach (rich-text-editor-lazy)
vi.mock("@/components/ui/rich-text-editor-lazy", () => ({
  LazyRichTextEditor: ({ value, onChange, readOnly }: { value: string; onChange: (value: string) => void; readOnly?: boolean }) =>
    <textarea aria-label="Text-Editor" value={value} readOnly={readOnly} onChange={(event) => onChange(event.target.value)} />,
}));

import { ApiError } from "@/lib/api/client";
import { AgendaItemsSection } from "./agenda-items-section";

const item: ProtocolAgendaItem = { id: "a-1", title: "Neue Kasse", body: "", protocol_element_id: "el-1", postponed_count: 1, can_edit: true };

beforeEach(() => {
  vi.useFakeTimers();
  api.mockReset();
  confirm.mockReset().mockResolvedValue(true);
  api.mockResolvedValue({ title: "Neue Kasse kaufen", body: "Offerte liegt vor" });
});
afterEach(() => vi.useRealTimers());

it("saves title and text together after a short pause, without creator", async () => {
  const changed = vi.fn();
  render(<AgendaItemsSection items={[item]} isReadOnly={false} onChanged={changed} onRemoved={vi.fn()} onPostpone={vi.fn()} />);
  expect(screen.getByText("1 × vertagt")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Titel des Anliegens"), { target: { value: "Neue Kasse kaufen" } });
  fireEvent.change(screen.getByLabelText("Text-Editor"), { target: { value: "Offerte liegt vor" } });
  expect(api).not.toHaveBeenCalled();
  await act(async () => { await vi.advanceTimersByTimeAsync(900); });
  expect(api).toHaveBeenCalledOnce();
  expect(api.mock.calls[0][0]).toBe("/api/agenda-items/a-1");
  expect(JSON.parse((api.mock.calls[0][1] as { body: string }).body)).toEqual({
    title: "Neue Kasse kaufen",
    body: "Offerte liegt vor",
    // Collaboration 1.7: Stand, von dem die Eingabe ausging
    expected: { title: "Neue Kasse", body: "" },
  });
  expect(changed).toHaveBeenCalledWith(expect.objectContaining({ id: "a-1", title: "Neue Kasse kaufen" }));
});

it("is read-only without actions in a closed protocol and renders nothing when empty", () => {
  const { container, rerender } = render(<AgendaItemsSection items={[]} isReadOnly={false} onChanged={vi.fn()} onRemoved={vi.fn()} onPostpone={vi.fn()} />);
  expect(container.innerHTML).toBe("");
  rerender(<AgendaItemsSection items={[{ ...item, can_edit: false }]} isReadOnly={false} heading="Weitere Anliegen" onChanged={vi.fn()} onRemoved={vi.fn()} onPostpone={vi.fn()} />);
  expect(screen.getByText("Weitere Anliegen")).toBeTruthy();
  expect((screen.getByLabelText("Titel des Anliegens") as HTMLInputElement).readOnly).toBe(true);
  expect(screen.queryByLabelText("Aktionen für das Anliegen")).toBeNull();
});

// Collaboration 1.7 (Produktentscheid 1): dasselbe Feld inzwischen von jemand anderem geändert.
function titleConflict() {
  return new ApiError("Inzwischen von jemand anderem geändert", "conflict", 409, {
    code: "version_conflict", fields: ["title"], current: { title: "Kasse ersetzen", body: "" }, changed_by: "Andrea",
  });
}

async function typeTitle(changed = vi.fn()) {
  render(<AgendaItemsSection items={[item]} isReadOnly={false} onChanged={changed} onRemoved={vi.fn()} onPostpone={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Titel des Anliegens"), { target: { value: "Neue Kasse kaufen" } });
  await act(async () => { await vi.advanceTimersByTimeAsync(900); });
  return changed;
}

it("asks which version applies when someone else changed the same field, and «Meine übernehmen» saves on top of theirs", async () => {
  api.mockReset().mockRejectedValueOnce(titleConflict()).mockResolvedValueOnce({ title: "Neue Kasse kaufen", body: "" });
  const changed = await typeTitle();
  expect(confirm).toHaveBeenCalledOnce();
  const question = confirm.mock.calls[0][0] as { message: string; confirmLabel: string; cancelLabel: string };
  expect(question.message).toContain("Andrea hat dieses Anliegen inzwischen auch geändert");
  expect(question.message).toContain("Fassung von Andrea: Kasse ersetzen");
  expect(question.message).toContain("Deine Fassung: Neue Kasse kaufen");
  expect(question.confirmLabel).toBe("Meine übernehmen");
  expect(question.cancelLabel).toBe("Fassung von Andrea behalten");
  expect(JSON.parse((api.mock.calls[1][1] as { body: string }).body)).toEqual({ title: "Neue Kasse kaufen", expected: { title: "Kasse ersetzen" } });
  expect(changed).toHaveBeenLastCalledWith(expect.objectContaining({ title: "Neue Kasse kaufen" }));
});

it("«Fassung behalten» shows the other version and saves nothing more", async () => {
  api.mockReset().mockRejectedValueOnce(titleConflict());
  confirm.mockResolvedValue(false);
  const changed = await typeTitle();
  expect(api).toHaveBeenCalledOnce();
  expect(changed).toHaveBeenLastCalledWith(expect.objectContaining({ title: "Kasse ersetzen" }));
  expect((screen.getByLabelText("Titel des Anliegens") as HTMLInputElement).value).toBe("Kasse ersetzen");
});
