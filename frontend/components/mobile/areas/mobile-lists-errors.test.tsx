import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";
import type { StructuredListDefinition, StructuredListEntry } from "@/types/api";

// Mobile Listen: die Fehlertexte der gebundenen und verwendeten Listen kommen übersetzt (wie auf dem
// Desktop in list-manager.tsx), nicht als deutscher Rohtext des Backends.
const { apiFetch, toast, confirm } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn(), confirm: vi.fn() }));
vi.mock("@/lib/api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api/client")>()), browserApiFetch: apiFetch }));
vi.mock("@/components/mobile/mobile-shell", () => ({ useOpenMore: () => vi.fn(), useMobileSession: () => null }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import { MobileLists } from "./mobile-lists";

const list = {
  id: "l1",
  name: "Ämtliliste",
  columns: [{ id: "c1", title: "Aufgabe", value_type: "text", sort_index: 10 }],
  label_column_id: null,
  responsible_column_id: null,
  is_active: true,
} as unknown as StructuredListDefinition;
const entry = { id: "e1", sort_index: 0, values: { c1: { text_value: "Kaffee" } } } as unknown as StructuredListEntry;

function renderOpen() {
  render(<MobileLists initialLists={[list]} initialEntriesByList={{ l1: [entry] }} participants={[]} events={[]} autoOpenId="l1" />);
}

describe("MobileLists: Fehlertexte", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
    confirm.mockReset();
    confirm.mockResolvedValue(true);
  });

  it("nennt beim Löschen einer verwendeten Liste die Fundstellen", async () => {
    apiFetch.mockRejectedValue(
      new ApiError("Liste ist noch mit einem Template-Baustein oder Protokoll verknüpft", "conflict", 409, {
        code: "list_in_use",
        usages: [{ kind: "protocol", name: "Vorstand", number: "P-7" }],
      })
    );
    renderOpen();
    fireEvent.click(screen.getByRole("button", { name: "Aktionen" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Liste löschen" }));
    });
    expect(toast).toHaveBeenCalledTimes(1);
    expect(toast.mock.calls[0][0]).toContain("P-7");
  });

  it("zeigt bei einer an Lesekreise gebundenen Liste die übersetzte Meldung", async () => {
    apiFetch.mockRejectedValue(new ApiError("roher Backend-Text", "auth", 403, { code: "circle_self_enrollment", message: "roher Backend-Text" }));
    renderOpen();
    fireEvent.click(screen.getByText("Kaffee"));
    // Das Eintrags-Blatt wird erst nachgeladen (mobile-list-sheets)
    const save = await screen.findByRole("button", { name: /Sichern/ });
    await act(async () => {
      fireEvent.click(save);
    });
    expect(toast).toHaveBeenCalledTimes(1);
    expect(toast.mock.calls[0][0]).toContain("Lesekreis");
    expect(toast.mock.calls[0][0]).not.toContain("roher Backend-Text");
  });
});
