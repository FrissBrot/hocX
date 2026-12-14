import { createRef } from "react";
import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { clearOfflineStore, flushPendingOfflineWrites } from "@/lib/offline-store";
import type { ProtocolSummary } from "@/types/api";

const apiFetch = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (...args: unknown[]) => apiFetch(...args) };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

import { SessionPanel, type SessionPanelHandle } from "./session-panel";

// Markierung → Notizen (1.16): markierter Text im Protokoll wird beim Öffnen der Notizen
// (Strg+Alt+N, Knopf «Notizen») eine neue Zeile am Ende der Sitzungsnotizen.

function outbox(): Array<{ key: string; body: string }> {
  flushPendingOfflineWrites();
  return JSON.parse(localStorage.getItem("hocx-offline-outbox-v1") ?? "[]");
}

function setup(sessionNotes: string, { readOnly = false } = {}) {
  const ref = createRef<SessionPanelHandle>();
  const protocol = { id: "p-1", session_notes: sessionNotes } as unknown as ProtocolSummary;
  render(
    <>
      <textarea aria-label="Feld" defaultValue={"Bitte Mittag\nreservieren für Skiweekend"} />
      <SessionPanel ref={ref} protocol={protocol} participants={[]} active={null} onClose={vi.fn()} readOnly={readOnly} />
    </>
  );
  const field = screen.getByRole("textbox", { name: "Feld" }) as HTMLTextAreaElement;
  const notes = screen.getByPlaceholderText(/Notizen zur Sitzung/) as HTMLTextAreaElement;
  return { ref, field, notes };
}

beforeEach(() => {
  clearOfflineStore();
  localStorage.clear();
  apiFetch.mockReset();
  Object.defineProperty(navigator, "onLine", { configurable: true, value: false });
});

describe("Markierung → Notizen", () => {
  it("appends the selection as a new line without overwriting and saves it the usual way", () => {
    const { ref, field, notes } = setup("Erste Notiz");
    field.focus();
    field.setSelectionRange(6, 39);
    act(() => ref.current?.appendSelectionToNotes());
    // Zeilenumbruch der Markierung wird zum Leerzeichen
    expect(notes.value).toBe("Erste Notiz\nMittag reservieren für Skiweekend");
    // Derselbe Speicherweg wie beim Tippen: Outbox-Eintrag mit erwartetem Serverstand
    const entry = outbox().find((item) => item.key === "protocol-notes:p-1");
    expect(JSON.parse(entry?.body ?? "{}")).toEqual({ session_notes: "Erste Notiz\nMittag reservieren für Skiweekend", expected_session_notes: "Erste Notiz" });
  });

  it("does not append the same selection twice when the notes are opened again", () => {
    const { ref, field, notes } = setup("");
    field.focus();
    field.setSelectionRange(0, 5);
    act(() => ref.current?.appendSelectionToNotes());
    act(() => ref.current?.appendSelectionToNotes());
    expect(notes.value).toBe("Bitte");
    // Eine neue Markierung kommt wieder dazu
    field.setSelectionRange(6, 12);
    act(() => ref.current?.appendSelectionToNotes());
    expect(notes.value).toBe("Bitte\nMittag");
  });

  it("does nothing without a selection or in a closed protocol", () => {
    const { ref, field, notes } = setup("Bleibt");
    field.focus();
    field.setSelectionRange(3, 3);
    act(() => ref.current?.appendSelectionToNotes());
    expect(notes.value).toBe("Bleibt");
    expect(outbox()).toEqual([]);
  });

  it("leaves read-only notes untouched", () => {
    const { ref, field, notes } = setup("Abgeschlossen", { readOnly: true });
    field.focus();
    field.setSelectionRange(0, 5);
    act(() => ref.current?.appendSelectionToNotes());
    expect(notes.value).toBe("Abgeschlossen");
  });
});
