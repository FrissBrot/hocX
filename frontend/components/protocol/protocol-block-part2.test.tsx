import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));

import { browserApiFetch } from "@/lib/api/client";
import { EVENT_FIELDS } from "@/components/template/element-editor/table-block-editor";
import { blockKind } from "@/lib/protocol/block-kind";
import { EVENT_LINK_FIELDS, eventLinkFields, matchesAgendaTitle } from "@/lib/protocol/event-link-fields";
import { AddBlockMenu } from "./protocol-block-actions";
import { ProtocolBlockLinkDialog } from "./protocol-block-link-dialog";
import { ProtocolBlockSettings } from "./protocol-block-settings";
import type { EventSummary, ProtocolElement, StructuredListDefinition } from "@/types/api";

// Blöcke im Protokoll-Editor, Teil 2: «Termin verknüpfen», «Liste anzeigen», «+» zwischen Blöcken,
// Standard-Person der Pendenzen.

type Block = ProtocolElement["blocks"][number];

function block(overrides: Partial<Block> = {}): Block {
  return {
    id: "b-1", protocol_element_id: "e-1", element_type_id: 4, render_type_id: 2, element_type_code: "form",
    title_snapshot: "Auftritt", block_title_snapshot: "Auftritt", is_editable_snapshot: true, allows_multiple_values_snapshot: false,
    sort_index: 10, is_required_snapshot: false, is_visible_snapshot: true, export_visible_snapshot: true,
    configuration_snapshot_json: { event_link: true, repeat_source_type: "event", repeat_source_id: 7, event_fields: [{ field: "location", label: "", enabled: true }] },
    text_content: null, display_compiled_text: null, display_snapshot_json: null, origin: "protocol", config_customized: false,
    ...overrides,
  } as Block;
}

const event = (id: string, title: string, extra: Partial<EventSummary> = {}) =>
  ({ id, title, event_date: "2027-03-14", start_time: "10:00:00", location: "Dorfplatz", tag: "Auftritt", ...extra }) as EventSummary;

beforeEach(() => vi.mocked(browserApiFetch).mockReset());

describe("block-kind", () => {
  it("erkennt verknüpfte Termine und Listen-Blöcke und kennt dieselben Felder wie der Baustein-Editor", () => {
    expect(blockKind(block())).toBe("event_link");
    expect(blockKind(block({ configuration_snapshot_json: { linked_list_id: 3, rows: [] } }))).toBe("list");
    expect(blockKind(block({ configuration_snapshot_json: { linked_list_id: 3, rows: [{ id: "r" }] } }))).toBe("form");
    expect(blockKind(block({ configuration_snapshot_json: { repeat_source_type: "event", repeat_source_id: 1 } }))).toBe("form");
    expect([...EVENT_LINK_FIELDS]).toEqual([...EVENT_FIELDS]);
    const fields = eventLinkFields([{ field: "location", label: "Ort" }, { field: "bogus" }]);
    expect(fields[0]).toEqual({ field: "location", label: "Ort", enabled: true });
    expect(fields).toHaveLength(EVENT_LINK_FIELDS.length);
    expect(matchesAgendaTitle("Auftritt am Frühlingsmarkt", { title: "Konzert", tag: "Auftritt" })).toBe(true);
    expect(matchesAgendaTitle("Varia", { title: "Probe" })).toBe(false);
  });
});

describe("AddBlockMenu zwischen Blöcken", () => {
  it("bietet alle sechs Arten an und lässt sich von aussen öffnen (Taste «/»)", async () => {
    const onAdd = vi.fn();
    render(<AddBlockMenu between open elementTitle="Varia" templateHref={null} onAdd={onAdd} />);
    expect(await screen.findByRole("menuitem", { name: /Termin verknüpfen/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /Liste anzeigen/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: /Liste anzeigen/ }));
    expect(onAdd).toHaveBeenCalledWith("list");
  });
});

describe("Termin verknüpfen", () => {
  it("zeigt passende Termine zuerst und verknüpft in zwei Schritten mit den gewählten Feldern", async () => {
    vi.mocked(browserApiFetch).mockResolvedValue([event("e-2", "Probe Gesamtchor", { tag: "Probe" }), event("e-1", "Auftritt am Frühlingsmarkt")]);
    const onLinkEvent = vi.fn().mockResolvedValue(true);
    const onClose = vi.fn();
    render(<ProtocolBlockLinkDialog mode="event" elementId="el-1" agendaTitle="Frühlingsmarkt" onClose={onClose} onLinkEvent={onLinkEvent} />);
    expect(await screen.findByText("Passend zum Traktandum")).toBeInTheDocument();
    expect(browserApiFetch).toHaveBeenCalledWith("/api/protocol-elements/el-1/linkable-events?");
    const options = screen.getAllByRole("button", { name: /Frühlingsmarkt|Probe/ });
    expect(options[0]).toHaveTextContent("Auftritt am Frühlingsmarkt");
    fireEvent.click(options[0]);
    expect(screen.getByText("Welche Felder im Protokoll stehen")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Verknüpfen" }));
    await waitFor(() => expect(onLinkEvent).toHaveBeenCalled());
    const [chosen, fields] = onLinkEvent.mock.calls[0];
    expect(chosen.id).toBe("e-1");
    expect(fields.map((entry: { field: string }) => entry.field)).toEqual(["event_date", "start_time", "end_time", "leadership_ids", "location"]);
    expect(onClose).toHaveBeenCalled();
  });

  it("wählt beim Wechseln nur den Termin (ohne Schritt 2)", async () => {
    vi.mocked(browserApiFetch).mockResolvedValue([event("e-3", "Konzert")]);
    const onLinkEvent = vi.fn().mockResolvedValue(true);
    render(<ProtocolBlockLinkDialog mode="event" pickOnly elementId="el-1" agendaTitle="Varia" onClose={vi.fn()} onLinkEvent={onLinkEvent} />);
    fireEvent.click(await screen.findByRole("button", { name: /Konzert/ }));
    await waitFor(() => expect(onLinkEvent).toHaveBeenCalledWith(expect.objectContaining({ id: "e-3" }), null));
  });
});

describe("Liste anzeigen", () => {
  it("wählt eine Liste", async () => {
    const lists = [{ id: "l-1", name: "Helferliste", columns: [{ id: "c1", title: "Aufgabe" }], responsible_column_id: "c2", is_active: true }] as unknown as StructuredListDefinition[];
    const onPickList = vi.fn().mockResolvedValue(true);
    render(<ProtocolBlockLinkDialog mode="list" lists={lists} onClose={vi.fn()} onPickList={onPickList} />);
    fireEvent.click(screen.getByRole("button", { name: /Helferliste/ }));
    await waitFor(() => expect(onPickList).toHaveBeenCalledWith("l-1"));
  });
});

describe("Einstellungen Teil 2", () => {
  it("Termin: Bearbeitbar-Schalter und Feld abwählen speichern sofort", async () => {
    const onSave = vi.fn().mockResolvedValue(true);
    render(
      <ProtocolBlockSettings block={block()} templateHref={null} onClose={vi.fn()} onSave={onSave} onReset={vi.fn()}
        linkedEvent={event("e-1", "Auftritt am Frühlingsmarkt")} onChangeEvent={vi.fn()} />
    );
    expect(screen.getByText(/Auftritt am Frühlingsmarkt/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Felder im Protokoll bearbeitbar" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ editable: false }));
    fireEvent.click(screen.getAllByRole("checkbox", { name: /Standort|Ort/ })[0]);
    await waitFor(() => expect(onSave).toHaveBeenLastCalledWith({ event_fields: [] }));
  });

  it("Pendenzen: Standard-Person zeigt «Niemand» als Vorgabe", () => {
    render(
      <ProtocolBlockSettings
        block={block({ element_type_code: "todo", configuration_snapshot_json: { title_as_subtitle: true } })}
        templateHref={null} onClose={vi.fn()} onSave={vi.fn()} onReset={vi.fn()}
        participants={[{ id: "p-1", display_name: "Lea Huber" } as never]}
      />
    );
    expect(screen.getByText("Standardmässig zuweisen an")).toBeInTheDocument();
    expect(screen.getByText("Niemand")).toBeInTheDocument();
  });
});
