import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// Profil aus Listen (1.17, P3): Schalter «Im Profil zeigen», Funktions-Liste geschützt.
const fetchMock = vi.fn((url: string, _init?: RequestInit) => Promise.resolve(url.endsWith("/usages") ? [] : { ...aemtli }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: RequestInit) => fetchMock(url, init), browserApiBaseUrl: "", ApiError: class extends Error {} }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(() => Promise.resolve(true)) }));
vi.mock("@/contexts/participant-date-context", () => ({ useParticipantSelectable: () => () => true }));
vi.mock("@/components/documents/export-dialog", () => ({ DocumentExportDialog: () => null }));
vi.mock("@/lib/hooks/use-historical-list", () => ({
  useHistoricalList: () => ({ mode: "live", availableCycles: [], definition: null, entries: [], isLoading: false }),
}));

import type { StructuredListDefinition } from "@/types/api";

import { ListManager } from "./list-manager";

const aemtli = {
  id: "aemtli", tenant_id: "t", name: "Kommissionen", description: null, is_active: true, is_group_source: false, content_version: 1,
  created_at: "", updated_at: "", label_column_id: "c1", responsible_column_id: "c2", show_in_profile: false,
  columns: [
    { id: "c1", title: "Name", value_type: "text", sort_index: 10 },
    { id: "c2", title: "Leitung", value_type: "participants", sort_index: 20 },
    { id: "c3", title: "Ab", value_type: "date", sort_index: 30 },
  ],
} as StructuredListDefinition;

const functions = {
  ...aemtli, id: "funktionen", name: "Funktionen", system_key: "function", show_in_profile: true, profile_label: "Funktion",
  protected_column_ids: ["c1", "c2"], since_column_id: "c3",
} as StructuredListDefinition;

async function openEdit(list: StructuredListDefinition) {
  render(<ListManager initialLists={[list]} initialEntriesByList={{ [list.id]: [] }} availableParticipants={[]} availableEvents={[]} />);
  fireEvent.click(screen.getByRole("button", { name: "Aktionen" }));
  if (list.system_key) expect(screen.queryByRole("menuitem", { name: "Liste löschen" })).toBeNull();
  fireEvent.click(screen.getByRole("menuitem", { name: "Bearbeiten" }));
  return screen.findByRole("dialog", { name: "Liste bearbeiten" });
}

describe("Profil aus Listen", () => {
  beforeEach(() => {
    fetchMock.mockClear();
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      callback(0);
      return 0;
    });
  });

  it("schaltet «Im Profil zeigen» ein und sendet Bezeichnung und «Gültig seit»", async () => {
    const dialog = await openEdit(aemtli);
    const toggle = within(dialog).getByRole("switch", { name: "Im Profil zeigen" });
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    fireEvent.change(within(dialog).getByRole("textbox", { name: /Bezeichnung im Profil/ }), { target: { value: "Kommission" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Liste speichern" }));
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/lists/aemtli", expect.objectContaining({ method: "PATCH" })));
    const patch = fetchMock.mock.calls.find(([url, init]) => url === "/api/lists/aemtli" && init?.method === "PATCH")!;
    expect(JSON.parse(String(patch[1]!.body))).toMatchObject({ show_in_profile: true, profile_label: "Kommission", profile_person_columns: [], since_column_id: null });
  });

  it("zeigt die Funktions-Liste immer im Profil, Kernspalten ohne Typ-Menü und ohne Löschen", async () => {
    const dialog = await openEdit(functions);
    expect(within(dialog).getByRole("switch", { name: "Im Profil zeigen" })).toBeChecked();
    expect(within(dialog).getByRole("switch", { name: "Im Profil zeigen" })).toBeDisabled();
    expect(within(dialog).getByRole("switch", { name: "Aktiv" })).toBeDisabled();
    expect(within(dialog).queryByRole("button", { name: /Datentyp von Spalte 1/ })).toBeNull();
    expect(within(dialog).getByRole("button", { name: /Datentyp von Spalte 3/ })).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Weitere Aktionen für «Name»" }));
    expect(within(screen.getByRole("menu", { name: "Weitere Aktionen für «Name»" })).getByRole("menuitem", { name: "Spalte entfernen" })).toBeDisabled();
  });
});
