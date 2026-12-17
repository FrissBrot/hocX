import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import studio from "@/lib/documents/test/studio-catalog.generated.json";

import { TemplateLibrary } from "./template-library";

const api = vi.hoisted(() => ({
  studioApi: {
    listTemplates: vi.fn(),
    catalog: vi.fn(),
    brands: vi.fn(),
    duplicateTemplate: vi.fn(),
    createTemplate: vi.fn(),
    updateTemplate: vi.fn(),
    setAssignment: vi.fn(),
    deleteTemplate: vi.fn(),
    archive: vi.fn(),
    archiveUnused: vi.fn(),
    thumbnailUrl: vi.fn(() => "/thumb.png"),
    listExamples: vi.fn(),
    importExample: vi.fn(),
    exampleThumbnailUrl: vi.fn(() => "/example.png"),
  },
}));
const { toast, confirm, push } = vi.hoisted(() => ({ toast: vi.fn(), confirm: vi.fn(), push: vi.fn() }));

vi.mock("@/lib/documents/api", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/documents/api")>()), ...api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const published = { id: "rev", revision_no: 1, status: "published", lock_version: 1, brand_mode: "follow", schema_version: 1, note: null, created_at: "", updated_at: "", published_at: "", created_by_name: null, template_id: null, brand_id: null };

function template(id: string, overrides: Record<string, unknown> = {}) {
  return { id, name: id, description: null, document_type: "todos", variant: null, category: "tasks", origin: "tenant", system_key: null, source_system_key: null, status: "active", editable: true, is_default: false, brand_id: null, published_revision: published, draft_revision: null, created_at: "", updated_at: "", ...overrides };
}

const capabilities = { export: true, view_templates: true, edit_templates: true, publish_templates: true, manage_brand: true, finance_data: true, personal_data: true };
const brands = [{ id: "b1", name: "Verein", is_default: true, archived: false, revision: 2 }, { id: "b2", name: "Jubiläum", is_default: false, archived: false, revision: 1 }];

describe("TemplateLibrary", () => {
  beforeEach(() => {
    [toast, confirm, push, ...Object.values(api.studioApi)].forEach((fn) => fn.mockReset());
    api.studioApi.thumbnailUrl.mockReturnValue("/thumb.png");
    api.studioApi.exampleThumbnailUrl.mockReturnValue("/example.png");
    api.studioApi.catalog.mockResolvedValue(studio.catalog);
    api.studioApi.brands.mockResolvedValue(brands);
    api.studioApi.listExamples.mockResolvedValue([
      { key: "fokus", document_type: "protocol", design: "fokus" },
      { key: "fokus-todos", document_type: "todos", design: "fokus" },
    ]);
    api.studioApi.listTemplates.mockResolvedValue([
      template("sys-todos", { name: "todos_standard", origin: "system", system_key: "todos_standard", editable: false, is_default: true }),
      template("sys-protocol", { name: "protocol_standard", document_type: "protocol", category: "protocols", origin: "system", system_key: "protocol_standard", editable: false, is_default: true }),
      template("Vereinsliste", { document_type: "members", category: "people", export_count: 4 }),
      template("Pendenzen Vorstand", { origin: "copy", source_system_key: "todos_standard", draft_revision: { ...published, status: "draft" }, update_revision_no: 3 }),
      template("Hock", { document_type: "protocol", category: "protocols", catalog_key: "fokus", used_in: [{ id: "s1", name: "Vorstand" }, { id: "s2", name: "Jahresversammlung" }] }),
    ]);
  });

  it("lists only the club's own templates, grouped into meeting and other documents", async () => {
    render(<TemplateLibrary capabilities={capabilities} />);
    const session = await screen.findByRole("region", { name: "Sitzung" });
    expect(within(session).getByText("Hock")).toBeInTheDocument();
    expect(within(session).getByText("Protokoll · 2 Protokollvorlagen")).toBeInTheDocument();
    expect(within(session).getByText("Aus Katalog · Fokus")).toBeInTheDocument();
    const other = screen.getByRole("region", { name: "Weitere Dokumente" });
    expect(within(other).getByText("Vereinsliste")).toBeInTheDocument();
    expect(within(other).getByText("Mitgliederliste · 4 Exporte")).toBeInTheDocument();
    expect(within(other).getByText("Aus Katalog · Pendenzenliste")).toBeInTheDocument();
    expect(within(other).getByText("Update v3")).toBeInTheDocument();
    expect(within(other).getByText("Entwurf")).toBeInTheDocument();
    // Mitgelieferte Vorlagen stehen nur im Katalog
    expect(screen.queryByRole("heading", { name: "Pendenzenliste", level: 3 })).not.toBeInTheDocument();
    // Lücke: Einladung und Traktandenliste fehlen, der Export nutzt dann den Katalog-Standard
    expect(within(session).getByRole("button", { name: /Aus Katalog hinzufügen/ })).toBeInTheDocument();
  });

  it("filters by search text", async () => {
    render(<TemplateLibrary capabilities={capabilities} />);
    await screen.findByText("Vereinsliste");
    fireEvent.change(screen.getByPlaceholderText("Vorlagen durchsuchen"), { target: { value: "vorstand" } });
    expect(screen.queryByText("Vereinsliste")).not.toBeInTheDocument();
    expect(screen.getByText("Pendenzen Vorstand")).toBeInTheDocument();
  });

  it("adds exactly one template from the catalogue", async () => {
    api.studioApi.duplicateTemplate.mockResolvedValue({ id: "copy-1" });
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Katalog durchsuchen" }));
    const dialog = await screen.findByRole("dialog", { name: "Katalog" });
    fireEvent.click(within(dialog).getByRole("button", { name: /^Pendenzenliste/ }));
    // Schon übernommen (Kopie vorhanden): bewusst nochmals hinzufügen
    fireEvent.click(within(dialog).getByRole("button", { name: "«Pendenzenliste» hinzufügen" }));
    await waitFor(() => expect(api.studioApi.duplicateTemplate).toHaveBeenCalledWith("sys-todos", "Pendenzenliste"));
    expect(toast).toHaveBeenCalledWith("«Pendenzenliste» übernommen – nur diese eine Vorlage", "success");
  });

  it("creates a template from a catalogue design in the organisation's own brand by default (1.13)", async () => {
    api.studioApi.importExample.mockResolvedValue({ id: "new-template" });
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Neue Vorlage" }));
    const dialog = await screen.findByRole("dialog", { name: "Neue Vorlage" });
    fireEvent.click(within(dialog).getByRole("radio", { name: /Protokoll Fokus/ }));
    expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveValue("Protokoll Fokus");
    // Voreinstellung: das Standard-Erscheinungsbild der Organisation, nicht das Beispiel-CD
    expect(within(dialog).getByLabelText("Erscheinungsbild")).toHaveValue("b1");
    fireEvent.click(within(dialog).getByRole("button", { name: "Mit Fokus starten" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/documents/templates/new-template"));
    expect(api.studioApi.importExample).toHaveBeenCalledWith("fokus", "Protokoll Fokus", false, "b1");
    expect(api.studioApi.updateTemplate).not.toHaveBeenCalled();
  });

  it("still takes the design's own sample brand on request", async () => {
    api.studioApi.importExample.mockResolvedValue({ id: "new-template" });
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Neue Vorlage" }));
    const dialog = await screen.findByRole("dialog", { name: "Neue Vorlage" });
    fireEvent.click(within(dialog).getByRole("radio", { name: /Protokoll Fokus/ }));
    fireEvent.change(within(dialog).getByLabelText("Erscheinungsbild"), { target: { value: "design" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Mit Fokus starten" }));
    await waitFor(() => expect(api.studioApi.importExample).toHaveBeenCalledWith("fokus", "Protokoll Fokus", true, null));
  });

  it("offers the designs for the other document types and names them after their design", async () => {
    api.studioApi.importExample.mockResolvedValue({ id: "new-todos" });
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Neue Vorlage" }));
    const dialog = await screen.findByRole("dialog", { name: "Neue Vorlage" });
    fireEvent.click(within(within(dialog).getByRole("tablist", { name: "Dokumenttyp" })).getByRole("tab", { name: "Pendenzenliste" }));
    fireEvent.click(within(dialog).getByRole("radio", { name: /Pendenzenliste Fokus/ }));
    expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveValue("Pendenzenliste Fokus");
    fireEvent.click(within(dialog).getByRole("button", { name: "Mit Fokus starten" }));
    await waitFor(() => expect(api.studioApi.importExample).toHaveBeenCalledWith("fokus-todos", "Pendenzenliste Fokus", false, "b1"));
  });

  it("creates a template from a catalogue design with an existing brand instead", async () => {
    api.studioApi.importExample.mockResolvedValue({ id: "new-template" });
    api.studioApi.updateTemplate.mockResolvedValue({});
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Neue Vorlage" }));
    const dialog = await screen.findByRole("dialog", { name: "Neue Vorlage" });
    fireEvent.click(within(dialog).getByRole("radio", { name: /Protokoll Fokus/ }));
    fireEvent.change(within(dialog).getByLabelText("Erscheinungsbild"), { target: { value: "b2" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Mit Fokus starten" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/documents/templates/new-template"));
    // Das gewählte Profil geht direkt mit dem Import (kein zweiter Aufruf)
    expect(api.studioApi.importExample).toHaveBeenCalledWith("fokus", "Protokoll Fokus", false, "b2");
    expect(api.studioApi.updateTemplate).not.toHaveBeenCalled();
  });

  it("adopts a catalogue design in the organisation's brand from the catalogue", async () => {
    api.studioApi.importExample.mockResolvedValue({ id: "new-template" });
    render(<TemplateLibrary capabilities={{ ...capabilities, manage_brand: false }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Katalog durchsuchen" }));
    const dialog = await screen.findByRole("dialog", { name: "Katalog" });
    fireEvent.click(within(dialog).getByRole("button", { name: "«Protokoll Fokus» hinzufügen" }));
    await waitFor(() => expect(api.studioApi.importExample).toHaveBeenCalledWith("fokus", "Protokoll Fokus", false, null));
    expect(toast).toHaveBeenCalledWith("«Protokoll Fokus» übernommen – nur diese eine Vorlage", "success");
  });

  it("preselects the first catalogue design even if the catalogue arrives after opening", async () => {
    let resolveDesigns: (value: unknown) => void = () => undefined;
    api.studioApi.listExamples.mockReturnValue(new Promise((resolve) => { resolveDesigns = resolve; }));
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Neue Vorlage" }));
    const dialog = await screen.findByRole("dialog", { name: "Neue Vorlage" });
    await act(async () => resolveDesigns([{ key: "fokus", document_type: "protocol", design: "fokus" }]));
    expect(await within(dialog).findByRole("radio", { name: /Protokoll Fokus/ })).toHaveAttribute("aria-checked", "true");
    expect(within(dialog).getByText("Fokus · Protokoll · Erscheinungsbild «Verein»")).toBeInTheDocument();
    expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveValue("Protokoll Fokus");
  });

  it("creates a blank template with another brand profile", async () => {
    api.studioApi.createTemplate.mockResolvedValue({ id: "blank-1" });
    api.studioApi.updateTemplate.mockResolvedValue({});
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Neue Vorlage" }));
    const dialog = await screen.findByRole("dialog", { name: "Neue Vorlage" });
    fireEvent.click(within(dialog).getByRole("tab", { name: "Mitgliederliste" }));
    // Ohne Design für den Typ ist «Leere Vorlage» vorgewählt
    expect(within(dialog).getByRole("radio", { name: /^Leere Vorlage/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.change(within(dialog).getByLabelText("Erscheinungsbild"), { target: { value: "b2" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Leer starten" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/documents/templates/blank-1"));
    expect(api.studioApi.createTemplate).toHaveBeenCalledWith({ name: "Mitgliederliste", document_type: "members", from_template_id: null });
    expect(api.studioApi.updateTemplate).toHaveBeenCalledWith("blank-1", { brand_id: "b2" });
  });

  it("shows the gallery with a blank card first and moves the choice with the arrow keys (D3)", async () => {
    api.studioApi.createTemplate.mockResolvedValue({ id: "blank-2" });
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Neue Vorlage" }));
    const dialog = await screen.findByRole("dialog", { name: "Neue Vorlage" });
    const gallery = within(dialog).getByRole("radiogroup", { name: "Design" });
    const cards = within(gallery).getAllByRole("radio");
    expect(cards[0]).toHaveAccessibleName(/^Leere Vorlage/);
    // Das erste Design ist vorgewählt und einziger Tab-Halt
    const fokus = within(gallery).getByRole("radio", { name: /Protokoll Fokus/ });
    expect(fokus).toHaveAttribute("aria-checked", "true");
    expect(fokus).toHaveAttribute("tabindex", "0");
    expect(cards[0]).toHaveAttribute("tabindex", "-1");
    fokus.focus();
    fireEvent.keyDown(fokus, { key: "Home" });
    expect(cards[0]).toHaveAttribute("aria-checked", "true");
    expect(cards[0]).toHaveFocus();
    expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveValue("Protokoll");
    fireEvent.click(within(dialog).getByRole("button", { name: "Leer starten" }));
    await waitFor(() => expect(api.studioApi.createTemplate).toHaveBeenCalledWith({ name: "Protokoll", document_type: "protocol", from_template_id: null }));
  });

  it("copies an own template from «more options»", async () => {
    api.studioApi.createTemplate.mockResolvedValue({ id: "copy-2" });
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Neue Vorlage" }));
    const dialog = await screen.findByRole("dialog", { name: "Neue Vorlage" });
    fireEvent.click(within(dialog).getByText(/^Weitere Möglichkeiten/));
    fireEvent.click(within(within(dialog).getByRole("radiogroup", { name: "Kopie einer eigenen Vorlage" })).getByRole("radio", { name: "Hock" }));
    // Keine Karte der Galerie bleibt gewählt
    expect(within(within(dialog).getByRole("radiogroup", { name: "Design" })).queryByRole("radio", { checked: true })).toBeNull();
    expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveValue("Hock (Kopie)");
    fireEvent.click(within(dialog).getByRole("button", { name: "Mit der Kopie starten" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/documents/templates/copy-2"));
    expect(api.studioApi.createTemplate).toHaveBeenCalledWith({ name: "Hock (Kopie)", document_type: "protocol", from_template_id: "Hock" });
  });

  it("archives unused templates from the cleanup hint", async () => {
    api.studioApi.listTemplates.mockResolvedValue([template("Alt A", { cleanup_candidate: true }), template("Alt B", { cleanup_candidate: true }), template("Aktiv")]);
    api.studioApi.archiveUnused.mockResolvedValue({ archived: 1 });
    render(<TemplateLibrary capabilities={capabilities} />);
    expect(await screen.findByText("2 Vorlagen werden nicht verwendet")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Aufräumen" }));
    const dialog = await screen.findByRole("dialog", { name: "Nicht verwendete Vorlagen archivieren" });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Alt B/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "1 archivieren" }));
    await waitFor(() => expect(api.studioApi.archiveUnused).toHaveBeenCalledWith(["Alt A"]));
    expect(toast).toHaveBeenCalledWith("1 Vorlage archiviert", "success");
  });

  it("sets the default template through an assignment", async () => {
    api.studioApi.setAssignment.mockResolvedValue(null);
    render(<TemplateLibrary capabilities={capabilities} />);
    fireEvent.click(await screen.findByRole("button", { name: "Aktionen für «Pendenzen Vorstand»" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Als Standard festlegen" }));
    await waitFor(() => expect(api.studioApi.setAssignment).toHaveBeenCalledWith({ document_type: "todos", template_id: "Pendenzen Vorstand" }));
    expect(toast).toHaveBeenCalledWith("Standardvorlage festgelegt.", "success");
  });

  it("deletes only after a danger confirmation", async () => {
    confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    api.studioApi.deleteTemplate.mockResolvedValue(null);
    render(<TemplateLibrary capabilities={capabilities} />);
    const openMenu = async () => fireEvent.click(await screen.findByRole("button", { name: "Aktionen für «Vereinsliste»" }));
    await openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Löschen" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" })));
    expect(api.studioApi.deleteTemplate).not.toHaveBeenCalled();
    await openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Löschen" }));
    await waitFor(() => expect(api.studioApi.deleteTemplate).toHaveBeenCalledWith("Vereinsliste"));
  });

  it("hides editing actions for readers", async () => {
    api.studioApi.listTemplates.mockResolvedValue([template("Vereinsliste", { document_type: "members", category: "people", editable: false })]);
    render(<TemplateLibrary capabilities={{ ...capabilities, edit_templates: false, publish_templates: false }} />);
    expect(screen.queryByRole("button", { name: "Neue Vorlage" })).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Aktionen für «Vereinsliste»" }));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Vorschau"]);
  });

  // «Archivierte zeigen» an und gleich wieder aus: die späte Antwort der Liste mit Archivierten
  // darf die Liste ohne sie nicht ersetzen.
  it("ignores a late template list after the archive switch was turned off again", async () => {
    let resolveArchived: (items: unknown[]) => void = () => undefined;
    api.studioApi.listTemplates.mockImplementation(({ includeArchived }: { includeArchived?: boolean }) =>
      includeArchived
        ? new Promise((resolve) => { resolveArchived = resolve; })
        : Promise.resolve([template("Aktive Vorlage", { document_type: "members", category: "people" })])
    );
    render(<TemplateLibrary capabilities={capabilities} />);
    expect(await screen.findByText("Aktive Vorlage")).toBeInTheDocument();
    const toggle = screen.getByRole("checkbox", { name: /Archivierte/ });
    fireEvent.click(toggle);
    fireEvent.click(toggle);
    await waitFor(() => expect(api.studioApi.listTemplates).toHaveBeenCalledTimes(3));
    await act(async () => { resolveArchived([template("Alte Vorlage", { document_type: "members", category: "people", status: "archived" })]); });
    expect(screen.queryByText("Alte Vorlage")).not.toBeInTheDocument();
    expect(screen.getByText("Aktive Vorlage")).toBeInTheDocument();
  });
});
