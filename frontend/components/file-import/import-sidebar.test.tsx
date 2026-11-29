import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { CloudNode, CloudSelection, ImportJob } from "@/lib/files/file-import";

import { ImportSidebar } from "./import-sidebar";

const job: ImportJob = {
  id: "j1", source: "microsoft", status: "draft", type_filter: "all", include_gps: true, folder_tags: false, albums_enabled: false, takeout: false,
  rules: [], total_items: 0, total_bytes: 0, archives: 0, error: null, is_owner: true, requested_by_name: "Anna",
  created_at: "2026-11-22T10:00:00Z", started_at: null, finished_at: null, last_progress_at: null, counts: {}, codes: {}, processed_bytes: 0, albums: [],
  connection: { provider: "microsoft", status: "active", account_label: "anna@verein.test", account_kind: null, tier: "basic", tiers: ["basic"] },
};

function node(ref: string, name: string, extra: Partial<CloudNode> = {}): CloudNode {
  return { ref, name, kind: "folder", size: null, modified_at: null, child_count: null, available: true, requires_tier: null, selectable: true, label_key: null, file_kind: null, ...extra };
}

const noop = () => {};

describe("ImportSidebar", () => {
  it("zeigt vor dem Verbinden Quelle, Zusage und den Hinweis zur Auswahl", () => {
    render(<ImportSidebar source="microsoft" job={null} selection={new Map()} canEditSelection={false} onRemoveSelection={noop} history={[]} currentId={null} onOpen={noop} />);
    const aside = screen.getByRole("complementary", { name: "Dein Import" });
    expect(within(aside).getByText("Microsoft OneDrive / SharePoint")).toBeTruthy();
    expect(within(aside).getByText("noch nicht verbunden")).toBeTruthy();
    expect(within(aside).getByText("Nach dem Verbinden wählst du hier Ordner oder Dateien.")).toBeTruthy();
    expect(within(aside).getByRole("heading", { name: "Was hocX mit deinem Konto macht" })).toBeTruthy();
    expect(within(aside).getByText("Noch keine Importe.")).toBeTruthy();
    // Umfang: noch unbekannt, Grenze steht in Worten da
    expect(within(aside).getByRole("meter", { name: "Umfang" })).toHaveAttribute("aria-valuenow", "0");
    expect(within(aside).getByText(/Höchstens 50.000 Dateien und 100 GB pro Import/)).toBeTruthy();
  });

  it("listet die Auswahl mit Pfad und entfernt Einträge per Schaltfläche", () => {
    const selection: CloudSelection = new Map([
      ["a", { node: node("a", "Sommerlager 2025"), trail: ["Mein OneDrive", "Fotos"] }],
      ["b", { node: node("b", "Statuten.pdf", { kind: "file", size: 2048, file_kind: "document" }), trail: [] }],
    ]);
    const onRemove = vi.fn();
    render(<ImportSidebar source="microsoft" job={job} selection={selection} canEditSelection onRemoveSelection={onRemove} history={null} currentId="j1" onOpen={noop} />);
    expect(screen.getByText("anna@verein.test")).toBeTruthy();
    expect(screen.getByText("Mein OneDrive / Fotos")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Sommerlager 2025 entfernen" }));
    expect(onRemove).toHaveBeenCalledWith("a");
    // Verlauf nur bei Quellenwahl und Bericht
    expect(screen.queryByRole("heading", { name: "Bisherige Importe" })).toBeNull();
  });

  it("bietet ohne Bearbeitungsrecht kein Entfernen an", () => {
    const selection: CloudSelection = new Map([["a", { node: node("a", "Fotos"), trail: [] }]]);
    render(<ImportSidebar source="microsoft" job={job} selection={selection} canEditSelection={false} onRemoveSelection={noop} history={null} currentId="j1" onOpen={noop} />);
    expect(screen.queryByRole("button", { name: "Fotos entfernen" })).toBeNull();
  });

  it("zeigt Umfang und Konto-Zusage passend zur Quelle", () => {
    render(
      <ImportSidebar
        source="zip"
        job={{ ...job, source: "zip", connection: null, status: "ready", total_items: 25_000, total_bytes: 1024 ** 3, archives: 2 }}
        selection={new Map()}
        canEditSelection={false}
        onRemoveSelection={noop}
        history={null}
        currentId="j1"
        onOpen={noop}
      />,
    );
    expect(screen.getByText("von diesem Gerät")).toBeTruthy();
    expect(screen.getByText("2 ZIP-Archive")).toBeTruthy();
    expect(screen.getByRole("meter", { name: "Umfang" })).toHaveAttribute("aria-valuenow", "50");
    // Zusage zum Cloud-Konto nur bei Cloud-Quellen
    expect(screen.queryByRole("heading", { name: "Was hocX mit deinem Konto macht" })).toBeNull();
  });

  it("öffnet bisherige Importe, blendet leere Abbrüche aus und klappt lange Listen auf", () => {
    const history: ImportJob[] = [
      { ...job, id: "leer", status: "cancelled" },
      ...Array.from({ length: 7 }, (_, index) => ({ ...job, id: `h${index}`, source: "zip" as const, connection: null, status: "done" as const, total_items: index + 1, started_at: "2026-11-20T09:00:00Z" })),
    ];
    const onOpen = vi.fn();
    render(<ImportSidebar source="zip" job={null} selection={new Map()} canEditSelection={false} onRemoveSelection={noop} history={history} currentId="h1" onOpen={onOpen} />);
    const list = screen.getByRole("heading", { name: "Bisherige Importe" }).parentElement!;
    expect(within(list).getAllByRole("listitem")).toHaveLength(5);
    const current = within(list).getByRole("button", { name: /ZIP-Archiv · 2 Dateien/ });
    expect(current).toHaveAttribute("aria-current", "true");
    fireEvent.click(within(list).getByRole("button", { name: /ZIP-Archiv · 1 Datei(?!en)/ }));
    expect(onOpen).toHaveBeenCalledWith("h0");
    const more = within(list).getByRole("button", { name: "Alle 7 anzeigen" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(more);
    expect(within(list).getAllByRole("listitem")).toHaveLength(7);
    expect(within(list).getByRole("button", { name: "Weniger anzeigen" })).toHaveAttribute("aria-expanded", "true");
  });
});
