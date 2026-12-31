import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { hiddenBlockCount } from "./hidden-block";
import { ListSnapshotStatus } from "./list-snapshot-status";
import type { ProtocolElement } from "@/types/api";

// Design 1.19 «Blöcke im Protokoll-Editor»: Stand der Liste im Blockkopf und Zähler der
// eingeklappten Kopfzeile ausgeblendeter Blöcke.

describe("ListSnapshotStatus", () => {
  it("zeigt «Liste geändert» mit «Daten aktualisieren»", () => {
    const onRefresh = vi.fn();
    render(<ListSnapshotStatus stale onRefresh={onRefresh} />);
    expect(screen.getByText("Liste geändert")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Daten aktualisieren/ }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Rückgängig" })).not.toBeInTheDocument();
  });

  it("zeigt nach dem Aktualisieren «Aktualisiert» mit «Rückgängig»", () => {
    const onUndo = vi.fn();
    render(<ListSnapshotStatus stale={false} canUndo onUndo={onUndo} />);
    expect(screen.getByText("Aktualisiert")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Rückgängig" }));
    expect(onUndo).toHaveBeenCalledTimes(1);
  });

  it("bleibt leer, wenn nichts zu tun ist", () => {
    const { container } = render(<ListSnapshotStatus stale={false} canUndo={false} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("hiddenBlockCount", () => {
  const t = (key: string, values?: Record<string, number>) => `${key}:${values?.count ?? ""}`;
  const block = (overrides: Partial<ProtocolElement["blocks"][number]>) => ({ element_type_code: "text", text_content: null, ...overrides }) as ProtocolElement["blocks"][number];

  it("zählt Absätze, Pendenzen und Listeneinträge", () => {
    expect(hiddenBlockCount(t, block({ text_content: "Eins\n\nZwei\n\n\nDrei" }), {}, 0, {})).toBe("editor.blocks.count.paragraphs:3");
    expect(hiddenBlockCount(t, block({ text_content: "" }), {}, 0, {})).toBeNull();
    expect(hiddenBlockCount(t, block({ element_type_code: "todo" }), {}, 2, {})).toBe("editor.blocks.count.todos:2");
    const listConfig = { linked_list_id: "l-1", list_snapshot: { entries: [{}, {}, {}] } };
    expect(hiddenBlockCount(t, block({ element_type_code: "form" }), listConfig, 0, {})).toBe("editor.blocks.count.entries:3");
    expect(hiddenBlockCount(t, block({ element_type_code: "form" }), { linked_list_id: "l-1" }, 0, { "l-1": [{} as never] })).toBe("editor.blocks.count.entries:1");
    expect(hiddenBlockCount(t, block({ element_type_code: "image" }), {}, 0, {})).toBeNull();
  });
});

vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));

import { browserApiFetch } from "@/lib/api/client";
import { ListSnapshotDiffDialog } from "./list-snapshot-diff-dialog";
import type { WholeListSnapshot } from "@/types/api";

describe("ListSnapshotDiffDialog", () => {
  const columns = [
    { id: "c1", title: "Ämtli", value_type: "text", sort_index: 0 },
    { id: "c2", title: "Gesucht ab", value_type: "text", sort_index: 1 },
  ] as WholeListSnapshot["columns"];
  const snap = (value: string): WholeListSnapshot => ({
    synced_version: 1, columns, label_column_id: "c1", responsible_column_id: null, previous: null,
    entries: [
      { id: "1", sort_index: 0, values: { c1: { text_value: "Lagerküche" }, c2: { text_value: value } } },
      { id: "2", sort_index: 1, values: { c1: { text_value: "Präsidium" }, c2: { text_value: "Sommer 2027" } } },
    ],
  });

  it("zeigt die Änderungen der Vorschau und übernimmt erst auf Knopfdruck", async () => {
    vi.mocked(browserApiFetch).mockResolvedValueOnce({ list_snapshot: snap("Juni 2027"), list_changed_at: "2026-10-30T17:20:00Z" });
    const onConfirm = vi.fn();
    render(<ListSnapshotDiffDialog blockId="b-1" title="Offene Ämtli" current={snap("Juli 2027")} onClose={vi.fn()} onConfirm={onConfirm} />);
    expect(screen.getByText("«Offene Ämtli» aktualisieren?")).toBeInTheDocument();
    expect(await screen.findByText("Geändert")).toBeInTheDocument();
    expect(screen.getByText("Juli 2027").tagName).toBe("DEL");
    expect(screen.getByText("Juni 2027")).toBeInTheDocument();
    expect(screen.getByText(/1 weiterer Eintrag bleibt gleich\./)).toBeInTheDocument();
    expect(browserApiFetch).toHaveBeenCalledWith("/api/protocol-element-blocks/b-1/list-snapshot/preview");
    fireEvent.click(screen.getByRole("button", { name: "Änderung übernehmen" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});
