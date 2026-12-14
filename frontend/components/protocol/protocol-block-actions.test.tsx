import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AddBlockMenu, BlockOriginBadge } from "./protocol-block-actions";
import { ProtocolBlockSettings } from "./protocol-block-settings";
import type { ProtocolElement } from "@/types/api";

type Block = ProtocolElement["blocks"][number];

function block(overrides: Partial<Block> = {}): Block {
  return {
    id: "b-1",
    protocol_element_id: "e-1",
    element_type_id: 1,
    render_type_id: 2,
    element_type_code: "todo",
    title_snapshot: "Nächste Termine",
    block_title_snapshot: null,
    is_editable_snapshot: true,
    allows_multiple_values_snapshot: false,
    sort_index: 10,
    is_required_snapshot: false,
    is_visible_snapshot: true,
    export_visible_snapshot: true,
    configuration_snapshot_json: { title_as_subtitle: true },
    text_content: null,
    display_compiled_text: null,
    display_snapshot_json: null,
    origin: "template",
    config_customized: false,
    ...overrides,
  } as Block;
}

describe("AddBlockMenu", () => {
  it("öffnet per Tastatur, filtert mit der Suche und legt mit Enter den ersten Treffer an", async () => {
    const onAdd = vi.fn();
    render(<AddBlockMenu elementTitle="Varia" templateHref="/templates/t-1" onAdd={onAdd} />);
    fireEvent.click(screen.getByRole("button", { name: "Block hinzufügen in «Varia»" }));
    const search = await screen.findByRole("textbox", { name: "Blocktyp suchen" });
    expect(screen.getByRole("menuitem", { name: /Pendenzen/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Vorlage öffnen" })).toHaveAttribute("href", "/templates/t-1");
    fireEvent.change(search, { target: { value: "terminliste" } });
    expect(screen.queryByRole("menuitem", { name: /Pendenzen/ })).not.toBeInTheDocument();
    fireEvent.keyDown(search, { key: "Enter" });
    expect(onAdd).toHaveBeenCalledWith("event_list");
  });
});

describe("BlockOriginBadge", () => {
  it("kennzeichnet Blöcke aus dem Protokoll und angepasste Vorlagen-Blöcke", () => {
    const { rerender } = render(<BlockOriginBadge origin="protocol" />);
    expect(screen.getByText("nur in diesem Protokoll")).toBeInTheDocument();
    rerender(<BlockOriginBadge origin="template" customized />);
    expect(screen.getByText("aus der Vorlage · angepasst")).toBeInTheDocument();
    rerender(<BlockOriginBadge origin="template" />);
    expect(screen.queryByText(/angepasst/)).not.toBeInTheDocument();
  });
});

describe("ProtocolBlockSettings", () => {
  it("speichert sofort und bietet bei angepassten Vorlagen-Blöcken «Auf Vorlage zurücksetzen»", async () => {
    const onSave = vi.fn().mockResolvedValue(true);
    const onReset = vi.fn().mockResolvedValue(undefined);
    render(
      <ProtocolBlockSettings
        block={block({ config_customized: true })}
        templateHref={null}
        onClose={() => undefined}
        onSave={onSave}
        onReset={onReset}
      />,
    );
    expect(screen.getByText("Aus der Vorlage. Änderungen hier gelten nur für dieses Protokoll.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Im PDF ausgeben" }));
    expect(onSave).toHaveBeenCalledWith({ export_visible: false });
    const tag = screen.getByRole("textbox", { name: /Fälligkeit: nur Termine mit Tag/ });
    fireEvent.change(tag, { target: { value: "Sitzung" } });
    fireEvent.blur(tag);
    expect(onSave).toHaveBeenCalledWith({ todo_due_tag_filter: "Sitzung" });
    fireEvent.click(screen.getByRole("button", { name: "Auf Vorlage zurücksetzen" }));
    await waitFor(() => expect(onReset).toHaveBeenCalled());
  });

  it("zeigt bei Typen ohne Editor-Einstellungen nur den Weg in die Vorlage und die Ausgabe", () => {
    render(
      <ProtocolBlockSettings
        block={block({ element_type_code: "attendance" })}
        templateHref="/templates/t-1"
        onClose={() => undefined}
        onSave={vi.fn()}
        onReset={vi.fn()}
      />,
    );
    expect(screen.getByRole("link", { name: "In der Vorlage ändern" })).toHaveAttribute("href", "/templates/t-1");
    expect(screen.queryByRole("textbox", { name: /^Titel/ })).not.toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Im PDF ausgeben" })).toBeInTheDocument();
  });

  it("liegt als Seitenbereich ohne Abdunkelung rechts, schliesst mit Escape und bietet nach einem Fehler «Nochmals»", async () => {
    const onSave = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const onClose = vi.fn();
    render(
      <ProtocolBlockSettings block={block({ origin: "protocol" })} templateHref={null} onClose={onClose} onSave={onSave} onReset={vi.fn()} />,
    );
    const panel = screen.getByRole("dialog", { name: /Einstellungen/ });
    expect(panel).toHaveAttribute("aria-modal", "false");
    expect(document.querySelector(".modal-backdrop")).toBeNull();
    expect(screen.getByText("Nur in diesem Protokoll. Beim Abschliessen kann er in die Vorlage übernommen werden.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Titel im PDF als Untertitel" }));
    fireEvent.click(await screen.findByRole("button", { name: "Nochmals" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(2));
    expect(onSave).toHaveBeenLastCalledWith({ title_as_subtitle: false });
    expect(await screen.findByText("Gespeichert")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });

  it("Terminliste: Zeitraum als Segmente und Spalten als Chips speichern sofort", () => {
    const onSave = vi.fn().mockResolvedValue(true);
    render(
      <ProtocolBlockSettings
        block={block({ element_type_code: "event_list", configuration_snapshot_json: { event_filter: { range: { mode: "future" } } } })}
        templateHref={null}
        onClose={() => undefined}
        onSave={onSave}
        onReset={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("radio", { name: "Vergangene" }));
    expect(onSave).toHaveBeenCalledWith({ event_filter: { range: { mode: "past" } } });
    const location = screen.getByRole("button", { name: "Standort" });
    expect(location).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(location);
    expect(onSave).toHaveBeenCalledWith({ event_display: { event_show_location: true } });
    expect(screen.getByRole("button", { name: "Datum" })).toHaveAttribute("aria-pressed", "true");
  });
});
