import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ProtocolTodo } from "@/types/api";
import { FinishProtocolDialog, openTodoSummary, type TemplateChanges } from "./finish-protocol-dialog";

const api = vi.hoisted(() => ({ browserApiFetch: vi.fn(), renderDocument: vi.fn() }));
vi.mock("@/lib/api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api/client")>()), browserApiFetch: api.browserApiFetch }));
vi.mock("@/lib/documents/api", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/documents/api")>()), renderDocument: api.renderDocument }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

const changes: TemplateChanges = {
  template_id: "t1",
  template_name: "Vorstandssitzung",
  template_version: 3,
  can_apply: true,
  changes: [
    { key: "a1", kind: "added", element_id: "e1", title: "Proben", after_title: "Anwesenheit" },
    { key: "a2", kind: "added", element_id: "e2", title: "Website", after_title: "Anwesenheit" },
    { key: "r1", kind: "renamed", element_id: "e3", old_title: "Varia", new_title: "Verschiedenes" },
  ],
};

function todo(id: string, status: string, people: string[]): ProtocolTodo {
  return { id, todo_status_code: status, assigned_participant_id: people[0] ?? null, assigned_participant_ids: people } as unknown as ProtocolTodo;
}
const todos = [todo("1", "open", ["p1", "p2"]), todo("2", "in_progress", ["p2"]), todo("3", "done", ["p3"])];

function setup(overrides: Partial<Parameters<typeof FinishProtocolDialog>[0]> = {}) {
  const props = {
    open: true,
    protocolId: "proto-1",
    protocolTitle: "1. Vorstandssitzung",
    otherEditors: [] as string[],
    todos,
    onFinish: vi.fn().mockResolvedValue(true),
    onCancel: vi.fn(),
    onDone: vi.fn(),
    ...overrides,
  };
  render(<FinishProtocolDialog {...props} />);
  return props;
}

describe("FinishProtocolDialog (Design 1.17 «Protokoll abschliessen»)", () => {
  beforeEach(() => {
    api.browserApiFetch.mockReset().mockImplementation(async (path: string) => (path.endsWith("/template-changes") ? changes : {}));
    api.renderDocument.mockReset().mockResolvedValue({ content_url: "/api/stored-files/f1/content" });
  });

  it("counts open to-dos and their people", () => {
    expect(openTodoSummary(todos)).toEqual({ todos: 2, people: 2 });
  });

  it("shows three points, the undo footnote and the template changes collapsed with nothing chosen", async () => {
    setup({ otherEditors: ["Lea Huber"] });
    const dialog = screen.getByRole("dialog", { name: "Protokoll abschliessen?" });
    expect(within(dialog).getByText("Wird eingefroren")).toBeTruthy();
    expect(within(dialog).getByText("Danach lässt sich nichts mehr bearbeiten.")).toBeTruthy();
    expect(within(dialog).getByText("2 Personen bekommen eine E-Mail")).toBeTruthy();
    expect(within(dialog).getByText("Verantwortliche der 2 offenen Pendenzen.")).toBeTruthy();
    expect(within(dialog).getByText("Status zurücksetzen")).toBeTruthy();
    expect(within(dialog).getByRole("alert").textContent).toContain("Lea Huber ist gerade im Protokoll.");

    const summary = await within(dialog).findByRole("button", { name: /Vorlage «Vorstandssitzung» anpassen\?/ });
    expect(summary.getAttribute("aria-expanded")).toBe("false");
    expect(summary.textContent).toContain("3 Änderungen gelten nur in diesem Protokoll");
    expect(within(dialog).queryByRole("checkbox")).toBeNull();

    fireEvent.click(summary);
    expect(within(dialog).getByText("In die Vorlage «Vorstandssitzung» übernehmen")).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Zuklappen" })).toBe(document.activeElement);
    // Gruppiert statt wiederholt, nichts vorausgewählt
    const added = within(dialog).getByRole("group", { name: "Neu nach «Anwesenheit»" });
    expect(within(added).getByText("0 von 2")).toBeTruthy();
    expect(within(dialog).getAllByRole("checkbox").every((box) => !(box as HTMLInputElement).checked)).toBe(true);
    fireEvent.click(within(added).getByRole("button", { name: "Alle in «Neu nach «Anwesenheit»» wählen" }));
    expect(within(added).getByText("2 von 2")).toBeTruthy();
    expect(within(dialog).getByText("2 Änderungen in die Vorlage")).toBeTruthy();
    // Einzelne Gruppe ohne Alle/Keine
    const renamed = within(dialog).getByRole("group", { name: "Umbenannt" });
    expect(within(renamed).queryByRole("button")).toBeNull();
    expect(within(renamed).getByRole("checkbox", { name: "«Varia» → «Verschiedenes»" })).toBeTruthy();
  });

  it("applies the chosen changes, finishes and shows the progress until the PDF is ready", async () => {
    let resolvePdf: (value: { content_url: string }) => void = () => {};
    api.renderDocument.mockReturnValue(new Promise((resolve) => { resolvePdf = resolve; }));
    const props = setup();
    fireEvent.click(await screen.findByRole("button", { name: /Vorlage «Vorstandssitzung» anpassen\?/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: "«Varia» → «Verschiedenes»" }));
    fireEvent.click(screen.getByRole("button", { name: "Protokoll abschliessen" }));

    const dialog = await screen.findByRole("dialog", { name: "Protokoll wird abgeschlossen" });
    await waitFor(() => expect(props.onFinish).toHaveBeenCalledTimes(1));
    expect(api.browserApiFetch).toHaveBeenCalledWith("/api/protocols/proto-1/template-changes/apply", expect.objectContaining({
      method: "POST", body: JSON.stringify({ keys: ["r1"], expected_template_version: 3 }),
    }));
    expect(await within(dialog).findByText("Eingefroren")).toBeTruthy();
    expect(within(dialog).getByText("E-Mails an 2 Personen unterwegs")).toBeTruthy();
    expect(within(dialog).getByText("PDF wird erstellt …")).toBeTruthy();
    expect(within(dialog).getByText("Du kannst das Fenster offen lassen – das dauert meist wenige Sekunden.")).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Wird abgeschlossen …" })).toHaveProperty("disabled", true);
    expect(api.renderDocument).toHaveBeenCalledWith({ protocol_id: "proto-1", document_type: "protocol" });

    resolvePdf({ content_url: "/api/stored-files/f1/content" });
    const done = await screen.findByRole("dialog", { name: "Protokoll abgeschlossen" });
    expect(within(done).getByText("Protokoll abgeschlossen. 1 Änderung in die Vorlage übernommen.")).toBeTruthy();
    expect(within(done).getByText("PDF erstellt")).toBeTruthy();
    expect(within(done).getByRole("button", { name: "PDF öffnen" })).toBeTruthy();
    const finished = within(done).getByRole("button", { name: "Fertig" });
    // Fokus setzt ein Effekt nach dem Phasenwechsel - unter Last erst nach dem Rendern des Titels
    await waitFor(() => expect(document.activeElement).toBe(finished));
    fireEvent.click(finished);
    expect(props.onDone).toHaveBeenCalledTimes(1);
  });

  it("keeps going when the PDF cannot be followed and skips mails without open to-dos", async () => {
    api.renderDocument.mockRejectedValue(new Error("forbidden"));
    setup({ todos: [] });
    expect(screen.getByText("Keine E-Mails")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Protokoll abschliessen" }));
    const done = await screen.findByRole("dialog", { name: "Protokoll abgeschlossen" });
    expect(within(done).getByText("Keine E-Mails – keine offenen Pendenzen")).toBeTruthy();
    expect(within(done).getByText("PDF wird im Hintergrund erstellt und beim Protokoll abgelegt")).toBeTruthy();
    expect(within(done).queryByRole("button", { name: "PDF öffnen" })).toBeNull();
  });

  it("returns to the question when finishing fails, and only shows a note without template permission", async () => {
    api.browserApiFetch.mockImplementation(async () => ({ ...changes, can_apply: false }));
    const props = setup({ onFinish: vi.fn().mockResolvedValue(false) });
    expect(await screen.findByText("3 Änderungen gelten nur in diesem Protokoll. Für die Vorlage fehlt dir das Recht, sie zu bearbeiten.")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Protokoll abschliessen" }));
    await waitFor(() => expect(props.onFinish).toHaveBeenCalled());
    expect(await screen.findByRole("dialog", { name: "Protokoll abschliessen?" })).toBeTruthy();
    expect(api.renderDocument).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(props.onCancel).toHaveBeenCalled();
  });
});
