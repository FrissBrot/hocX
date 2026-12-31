import { fireEvent, render as rtlRender, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { FileOverviewItem } from "@/types/api";
import { ConfirmProvider } from "@/contexts/confirm-context";

const browserApiFetchMock = vi.fn();
const showToastMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

vi.mock("@/contexts/toast-context", () => ({
  useToast: () => showToastMock,
}));

import { countFrequentTags, FileDetailModal } from "./file-detail-modal";

// Rückfragen (Papierkorb) laufen über useConfirm
function render(ui: ReactElement) {
  return rtlRender(<ConfirmProvider>{ui}</ConfirmProvider>);
}

function makeItem(overrides: Partial<FileOverviewItem> = {}): FileOverviewItem {
  return {
    id: "file-1",
    original_name: "programm.zip",
    mime_type: "application/zip",
    file_size_bytes: 17408,
    created_at: "2026-10-01T10:00:00Z",
    source: "gallery_upload",
    is_image: false,
    content_url: "/api/stored-files/file-1/content",
    thumbnail_url: null,
    tags_url: "/api/stored-files/file-1/tags",
    metadata_url: "/api/stored-files/file-1/metadata",
    ref_label: "",
    ref_date: null,
    ref_end_date: null,
    ref_href: null,
    tags: ["Lager"],
    origin_tag: "Direkt hochgeladen",
    sharpness_score: null,
    exposure_score: null,
    face_quality_score: null,
    face_analyzed_at: null,
    width: null,
    height: null,
    group_date: null,
    context_label: null,
    live_video_url: null,
    albums: [],
    document: null,
    is_best: null,
    ...overrides,
  } as FileOverviewItem;
}

const noop = () => {};

describe("FileDetailModal v2", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
  });

  it("benennt die Datei inline um, die Endung bleibt", async () => {
    browserApiFetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/name")) return { original_name: JSON.parse(String(init?.body)).name };
      return null;
    });
    const onRenamed = vi.fn();
    render(<FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} canManage onRenamed={onRenamed} />);

    fireEvent.click(screen.getByRole("button", { name: /programm\.zip/ }));
    const input = screen.getByLabelText("Dateiname") as HTMLInputElement;
    expect(input.value).toBe("programm");
    fireEvent.change(input, { target: { value: "Programm 2026" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() => expect(onRenamed).toHaveBeenCalledWith("Programm 2026.zip"));
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/stored-files/file-1/name", { method: "PATCH", body: JSON.stringify({ name: "Programm 2026.zip" }) });
    expect(showToastMock).toHaveBeenCalledWith("Datei umbenannt.", "success");
  });

  it("Esc bricht das Umbenennen ab, ohne das Popup zu schliessen", async () => {
    browserApiFetchMock.mockResolvedValue(null);
    const onClose = vi.fn();
    render(<FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={onClose} onNavigate={noop} onTagsSaved={noop} canManage />);
    fireEvent.click(screen.getByRole("button", { name: /programm\.zip/ }));
    fireEvent.keyDown(screen.getByLabelText("Dateiname"), { key: "Escape" });
    await waitFor(() => expect(screen.queryByLabelText("Dateiname")).not.toBeInTheDocument());
    expect(onClose).not.toHaveBeenCalled();
  });

  it("ohne Recht kein Umbenennen und kein Papierkorb, sondern ein Hinweis", () => {
    browserApiFetchMock.mockResolvedValue(null);
    render(<FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} />);
    expect(screen.queryByRole("button", { name: /programm\.zip/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /In den Papierkorb/ })).not.toBeInTheDocument();
    expect(screen.getByText("Nur Lesen")).toBeInTheDocument();
  });

  it("ohne Recht keine Tag-Bearbeitung (Nachtlauf 2026-11-22: PATCH /tags lehnte mit 403 ab)", () => {
    browserApiFetchMock.mockResolvedValue(null);
    render(<FileDetailModal item={makeItem({ tags: [] })} tagSuggestions={["Lager"]} frequentTags={["Lager", "Bericht"]} onClose={noop} onNavigate={noop} onTagsSaved={noop} />);
    expect(screen.queryByPlaceholderText("Tag hinzufügen…")).not.toBeInTheDocument();
    expect(screen.queryByText("Häufig:")).not.toBeInTheDocument();
  });

  it("legt nach Bestätigung im Fuss in den Papierkorb und stellt wieder her", async () => {
    browserApiFetchMock.mockImplementation(async (url: string) => {
      if (url === "/api/files/trash" || url === "/api/files/trash/restore") return { file_ids: ["file-1"], errors: [] };
      return null;
    });
    const onTrashed = vi.fn();
    render(
      <FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} canManage onTrashed={onTrashed}
        onStep={noop} position={{ index: 0, total: 2 }} />
    );

    // Rückfrage als eigener Dialog (Design Nr. 101 «Papierkorb bestätigen»)
    fireEvent.click(screen.getByRole("button", { name: /In den Papierkorb/ }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("«programm.zip» bleibt 30 Tage im Papierkorb und lässt sich bis dahin wiederherstellen.")).toBeInTheDocument();
    expect(browserApiFetchMock).not.toHaveBeenCalledWith("/api/files/trash", expect.anything());
    fireEvent.click(within(dialog).getByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /In den Papierkorb/ }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "In den Papierkorb" }));
    expect(await screen.findByText("Liegt im Papierkorb")).toBeInTheDocument();
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/files/trash", { method: "POST", body: JSON.stringify({ file_ids: ["file-1"] }) });
    expect(screen.getByRole("button", { name: "Nächste Datei →" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Wiederherstellen" }));
    await waitFor(() => expect(screen.queryByText("Liegt im Papierkorb")).not.toBeInTheDocument());
    expect(onTrashed).not.toHaveBeenCalled();
  });

  it("blättert nach dem Löschen weiter und meldet die Datei als entfernt", async () => {
    browserApiFetchMock.mockImplementation(async (url: string) => (url === "/api/files/trash" ? { file_ids: ["file-1"], errors: [] } : null));
    const onStep = vi.fn();
    const onTrashed = vi.fn();
    render(
      <FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} canManage onTrashed={onTrashed}
        onStep={onStep} position={{ index: 0, total: 2 }} />
    );
    fireEvent.click(screen.getByRole("button", { name: /In den Papierkorb/ }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "In den Papierkorb" }));
    fireEvent.click(await screen.findByRole("button", { name: "Nächste Datei →" }));
    await waitFor(() => expect(onStep).toHaveBeenCalledWith(1));
    expect(onTrashed).toHaveBeenCalledWith(expect.objectContaining({ id: "file-1" }));
  });

  it("fügt Schnell-Tags hinzu und speichert vor dem Blättern", async () => {
    browserApiFetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
      url.endsWith("/tags") ? JSON.parse(String(init?.body)).tags : null,
    );
    const onTagsSaved = vi.fn();
    const onStep = vi.fn();
    render(
      <FileDetailModal item={makeItem()} tagSuggestions={[]} frequentTags={["Lager", "Bericht"]} onClose={noop} onNavigate={noop}
        onTagsSaved={onTagsSaved} onStep={onStep} position={{ index: 0, total: 2 }} canManage />
    );
    expect(screen.getByText("Häufig:")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Bericht" }));
    fireEvent.keyDown(window, { key: "ArrowRight" });
    await waitFor(() => expect(onStep).toHaveBeenCalledWith(1));
    expect(onTagsSaved).toHaveBeenCalledWith(["Lager", "Bericht"]);
  });

  it("bietet beim Tippen eines neuen Tags «neu erstellen» an", () => {
    browserApiFetchMock.mockResolvedValue(null);
    render(<FileDetailModal item={makeItem({ tags: [] })} tagSuggestions={["Lager"]} onClose={noop} onNavigate={noop} onTagsSaved={noop} canManage />);
    const field = screen.getByPlaceholderText("Tag hinzufügen…");
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: "Neu" } });
    expect(screen.getByRole("button", { name: "«Neu» neu erstellen" })).toBeInTheDocument();
  });
});

describe("countFrequentTags", () => {
  it("zählt nur mehrfach verwendete Tags, häufigste zuerst", () => {
    const items = [makeItem({ tags: ["A", "B"] }), makeItem({ tags: ["B", "C"] }), makeItem({ tags: ["B", "A"] }), makeItem({ tags: ["D"] })];
    expect(countFrequentTags(items)).toEqual(["B", "A"]);
  });
});

// Datei-Detail 1.19 (Design Nr. 101): Stufe mit Textknopf, «Link teilen» bei vertraulich gesperrt,
// Hinweis «Nur Lesen», Verknüpfungen mit Projekt
describe("FileDetailModal 1.19", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
  });

  it("zeigt «Stufe ändern» als eigenen Knopf neben der Stufe und öffnet den gemeinsamen Dialog", async () => {
    browserApiFetchMock.mockResolvedValue(null);
    render(<FileDetailModal item={makeItem({ classification: 1 })} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} canManage />);
    fireEvent.click(screen.getByRole("button", { name: "Stufe ändern" }));
    expect(await screen.findByRole("radio", { name: "Vertraulich" })).toBeInTheDocument();
    expect(screen.getAllByText("programm.zip").length).toBeGreaterThan(1);
  });

  it("sperrt «Link teilen» bei vertraulichen Dateien mit Grund", () => {
    browserApiFetchMock.mockResolvedValue(null);
    const onShare = vi.fn();
    render(<FileDetailModal item={makeItem({ classification: 2 })} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} canManage onShare={onShare} />);
    const share = screen.getByRole("button", { name: /Link teilen/ });
    expect(share).toHaveAttribute("aria-disabled", "true");
    expect(share).toHaveAccessibleDescription("Vertrauliche Dateien lassen sich nicht über Links teilen.");
    fireEvent.click(share);
    expect(onShare).not.toHaveBeenCalled();
    expect(screen.getByText(/Vertraulich: nur mit zweitem Faktor sichtbar/)).toBeInTheDocument();
  });

  it("ohne Schreibrecht: kein «Stufe ändern», Hinweis «Nur Lesen»", () => {
    browserApiFetchMock.mockResolvedValue(null);
    render(<FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} />);
    expect(screen.queryByRole("button", { name: "Stufe ändern" })).not.toBeInTheDocument();
    expect(screen.getByText(/^Nur Lesen\./)).toBeInTheDocument();
  });

  it("listet Verknüpfungen: Bezug, Element und das sichtbare Projekt", async () => {
    browserApiFetchMock.mockImplementation(async (url: string) =>
      url.endsWith("/metadata") ? { uploaded_by_name: "Timo Test", project: { id: "p", number: 7, title: "Sommerlager 2027" } } : null);
    const onNavigate = vi.fn();
    render(
      <FileDetailModal
        item={makeItem({ source: "submission_upload", ref_label: "Lagerabgabe", ref_href: "/submission-assignments/a", element_label: "Elternabend", element_date: "2026-10-03" })}
        tagSuggestions={[]}
        onClose={noop}
        onNavigate={onNavigate}
        onTagsSaved={noop}
      />,
    );
    expect(await screen.findByText("Sommerlager 2027")).toBeInTheDocument();
    expect(screen.getByText("Projekt · Nr. 7")).toBeInTheDocument();
    expect(screen.getByText("Element · 03.10.2026")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Lagerabgabe" }));
    expect(onNavigate).toHaveBeenCalledWith("/submission-assignments/a");
  });
});

// Datei-Detail 1.19 (Design Nr. 101/110/85): Zustände ohne Vorschau, Virenprüfung, Texterkennung
describe("FileDetailModal 1.19 Zustände", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue(null);
  });

  it("ohne Vorschau (ZIP): Platzhalter und primär «Herunterladen»", () => {
    render(<FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} />);
    expect(screen.getByText("Keine Vorschau für diesen Dateityp")).toBeInTheDocument();
    const download = screen.getByRole("link", { name: "Herunterladen" });
    expect(download).toHaveClass("button-primary");
    expect(download).toHaveAttribute("href", "/api/stored-files/file-1/content");
    expect(screen.queryByRole("link", { name: "Öffnen" })).not.toBeInTheDocument();
  });

  it("Bild: primär «Öffnen» im neuen Tab, «Herunterladen» direkt ohne Auswahl", () => {
    render(<FileDetailModal item={makeItem({ original_name: "skizze.jpg", mime_type: "image/jpeg" })} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} />);
    expect(screen.getByRole("link", { name: "Öffnen" })).toHaveAttribute("target", "_blank");
    expect(screen.getByRole("link", { name: "Herunterladen" })).toHaveClass("button-secondary");
  });

  it("Virenprüfung läuft: Vorschau wartet, Download gesperrt", () => {
    render(<FileDetailModal item={makeItem({ original_name: "skizze.jpg", mime_type: "image/jpeg", scan_status: "pending" })} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} />);
    expect(screen.getByText("Virenprüfung läuft")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Herunterladen" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Öffnen" })).toBeDisabled();
  });

  it("Bedrohung gefunden: alles gesperrt, kein Teilen", () => {
    render(<FileDetailModal item={makeItem({ scan_status: "infected" })} tagSuggestions={[]} onClose={noop} onNavigate={noop} onTagsSaved={noop} onShare={noop} />);
    expect(screen.getByText("Datei gesperrt")).toBeInTheDocument();
    expect(screen.getByText("Virenprüfung fehlgeschlagen. Die Datei ist für alle gesperrt.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Link teilen/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Herunterladen" })).toBeDisabled();
  });
});
