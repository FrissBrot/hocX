import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RevisionsModal } from "./revisions-modal";

const api = vi.hoisted(() => ({ studioApi: { revisions: vi.fn(), compare: vi.fn(), restoreRevision: vi.fn() } }));
const { toast, confirm } = vi.hoisted(() => ({ toast: vi.fn(), confirm: vi.fn() }));

vi.mock("@/lib/documents/api", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/documents/api")>()), ...api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));

function revision(id: string, revision_no: number, status: string) {
  return { id, revision_no, status, lock_version: 1, brand_mode: "follow", schema_version: 1, note: null, created_at: "", updated_at: "2026-11-01T10:00:00Z", published_at: null, created_by_name: null, template_id: null, brand_id: null };
}

const template = { id: "tpl", name: "Protokoll", editable: true } as never;

describe("RevisionsModal", () => {
  beforeEach(() => {
    [toast, confirm, ...Object.values(api.studioApi)].forEach((fn) => fn.mockReset());
    api.studioApi.revisions.mockResolvedValue([revision("r1", 1, "superseded"), revision("r2", 2, "published")]);
  });

  // Der Strukturvergleich (template_service.compare_revisions) meldet jedes geänderte Feld eines
  // Knotens. Datenblöcke tragen «appearance» und «block_appearance» (Bausteine einzeln gestalten):
  // ohne Übersetzung zeigte der Vergleich den rohen Schlüssel documentStudio.revisions.field.…
  it("names changed appearance fields of a data block in the comparison", async () => {
    api.studioApi.compare.mockResolvedValue({
      nodes: [{ change: "modified", node_id: "n1", type: "data_block", name: "", area: "body", fields: ["appearance", "block_appearance"] }],
      settings: [],
      masters: [],
    });
    render(<RevisionsModal template={template} onClose={() => undefined} onRestored={() => undefined} />);

    fireEvent.click(await screen.findByRole("checkbox", { name: /Revision 1/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Revision 2/ }));

    const differences = await screen.findByRole("region", { name: "Unterschiede" });
    await waitFor(() => expect(differences.textContent).toContain("Fachkomponente"));
    expect(differences.textContent).not.toContain("documentStudio.");
    expect(differences.textContent).not.toMatch(/\bblock_appearance\b|\bappearance\b/);
  });

  // Studio P3 (Zustand 14): Alt-/Neuwerte und beim Verschieben der neue Nachfolger
  it("shows old and new values and where a moved element went", async () => {
    api.studioApi.compare.mockResolvedValue({
      nodes: [
        { change: "modified", node_id: "logo", type: "image", name: "Logo", area: "title_page", fields: ["style"], values: [{ field: "style", path: "style.width", old: "32mm", new: "44mm" }] },
        { change: "added", node_id: "kpi", type: "text", name: "Kennzahlen", area: "body" },
        { change: "moved", node_id: "todos", type: "text", name: "Pendenzen", area: "body", before: { node_id: "events", type: "text", name: "Terminliste" } },
      ],
      settings: ["page"],
      setting_values: [{ area: "page", field: "orientation", path: "orientation", old: "portrait", new: "landscape" }],
      masters: [],
    });
    render(<RevisionsModal template={template} onClose={() => undefined} onRestored={() => undefined} />);
    fireEvent.click(await screen.findByRole("checkbox", { name: /Revision 1/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Revision 2/ }));

    const differences = await screen.findByRole("region", { name: "Unterschiede" });
    await waitFor(() => expect(differences.textContent).toContain("Titelseite › Logo"));
    expect(differences.textContent).toContain("32mm → 44mm");
    expect(differences.textContent).toContain("Inhalt › Kennzahlen");
    expect(differences.textContent).toContain("jetzt vor «Terminliste»");
    expect(differences.textContent).toContain("Ausrichtung Hochformat → Querformat");
    expect(differences.textContent).not.toContain("documentStudio.");
  });

  // Wählt man das Paar um, bevor der erste Vergleich antwortet, darf dessen späte Antwort nicht
  // unter den neu gewählten Revisionen erscheinen.
  it("drops the comparison of a pair that is no longer selected", async () => {
    api.studioApi.revisions.mockResolvedValue([revision("r1", 1, "superseded"), revision("r2", 2, "superseded"), revision("r3", 3, "published")]);
    let resolveFirst: (value: unknown) => void = () => undefined;
    const diffOf = (name: string) => ({ nodes: [{ change: "added", node_id: name, type: "text", name, area: "body" }], settings: [], masters: [] });
    api.studioApi.compare.mockImplementation((_template: string, first: string) =>
      first === "r1" ? new Promise((resolve) => { resolveFirst = resolve; }) : Promise.resolve(diffOf("Zweites Paar"))
    );
    render(<RevisionsModal template={template} onClose={() => undefined} onRestored={() => undefined} />);
    fireEvent.click(await screen.findByRole("checkbox", { name: /Revision 1/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Revision 2/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Revision 3/ }));
    const differences = await screen.findByRole("region", { name: "Unterschiede" });
    await waitFor(() => expect(differences.textContent).toContain("Zweites Paar"));
    resolveFirst(diffOf("Erstes Paar"));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.getByRole("region", { name: "Unterschiede" }).textContent).not.toContain("Erstes Paar");
  });
});
