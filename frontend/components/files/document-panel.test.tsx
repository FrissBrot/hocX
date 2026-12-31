import { fireEvent, render as rtlRender, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DocumentDetail, FileOverviewItem } from "@/types/api";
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

import { FileDetailModal } from "./file-detail-modal";
import { FilesTable } from "./files-table";

// Rückfragen (Papierkorb) laufen über useConfirm
function render(ui: ReactElement) {
  return rtlRender(<ConfirmProvider>{ui}</ConfirmProvider>);
}

const DOC_ID = "doc-1";

function makeItem(overrides: Partial<FileOverviewItem> = {}): FileOverviewItem {
  return {
    id: "file-1",
    original_name: "bericht.docx",
    mime_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    file_size_bytes: 2048,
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
    tags: [],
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
    document: {
      id: DOC_ID,
      status: "ready",
      pdf_status: "done",
      extraction_status: "ready",
      pdf_url: `/api/documents/${DOC_ID}/versions/v2/files/pdf`,
      pdf_download_url: `/api/documents/${DOC_ID}/versions/v2/files/pdf?download=1`,
      version_count: 2,
      current_version_number: 2,
      current_version_label: "v0.1",
      detail_url: `/api/documents/${DOC_ID}`,
    },
    ...overrides,
  } as FileOverviewItem;
}

function makeDetail(overrides: Partial<DocumentDetail> = {}): DocumentDetail {
  const file = (version: string, role: string, name: string, mime: string) => ({
    name,
    mime_type: mime,
    size_bytes: 100,
    url: `/api/documents/${DOC_ID}/versions/${version}/files/${role}`,
    download_url: `/api/documents/${DOC_ID}/versions/${version}/files/${role}?download=1`,
  });
  const docx = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  return {
    id: DOC_ID,
    display_name: "bericht.docx",
    source_kind: "upload",
    status: "ready",
    created_at: "2026-10-01T10:00:00Z",
    updated_at: "2026-10-02T10:00:00Z",
    current_version_id: "v2",
    can_reprocess: false,
    versions: [
      {
        id: "v2", version_number: 2, label: "v0.1", created_at: "2026-10-02T10:00:00Z", is_current: true,
        original: file("v2", "original", "bericht.docx", docx), pdf: file("v2", "pdf", "bericht.pdf", "application/pdf"),
        preview: file("v2", "preview", "bericht-vorschau.png", "image/png"),
        pdf_job: { status: "done", result: "converted", attempts: 1 }, extract_job: { status: "done", result: "extracted", attempts: 1 },
        extraction: {
          status: "ready", parser: "docx", parser_version: "1", schema_version: 1, page_count: null, char_count: 20,
          ocr_applied: false, warnings: [], error: null, text_url: `/api/documents/${DOC_ID}/versions/v2/text`,
        },
      },
      {
        id: "v1", version_number: 1, label: null, created_at: "2026-10-01T10:00:00Z", is_current: false,
        original: file("v1", "original", "bericht.docx", docx), pdf: file("v1", "pdf", "bericht.pdf", "application/pdf"),
        pdf_job: { status: "done", result: "converted", attempts: 1 }, extract_job: { status: "done", result: "extracted", attempts: 1 },
        extraction: null,
      },
    ],
    ...overrides,
  };
}

describe("Dokumente im Dateien-Tab", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
  });

  it("zeigt einen Eintrag mit PDF-Link, Versionskennung und ohne Status bei fertigen Dokumenten", () => {
    render(<FilesTable items={[makeItem()]} onOpenDetail={() => {}} onNavigate={() => {}} onShare={() => {}} actionsFor={() => []} />);
    const link = screen.getByRole("link", { name: "PDF öffnen" }) as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe(`/api/documents/${DOC_ID}/versions/v2/files/pdf`);
    expect(screen.getByText("v0.1")).toBeInTheDocument();
    expect(screen.queryByText("In Verarbeitung")).not.toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(2); // Kopfzeile + genau ein Dokument
  });

  it("zeigt den Verarbeitungsstatus, solange noch kein PDF da ist", () => {
    const item = makeItem({
      document: { ...makeItem().document!, status: "processing", pdf_status: "queued", pdf_url: null, pdf_download_url: null, version_count: 1 },
    });
    render(<FilesTable items={[item]} onOpenDetail={() => {}} onNavigate={() => {}} onShare={() => {}} actionsFor={() => []} />);
    expect(screen.getByText("In Verarbeitung")).toBeInTheDocument();
    expect((screen.getByRole("link", { name: "Download" }) as HTMLAnchorElement).getAttribute("href")).toBe("/api/stored-files/file-1/content");
  });

  // 1.12.2: Protokoll-PDF einer anderen Sicht (z. B. mit allen Bussen) - der Leser bekam
  // «Verarbeitung fehlgeschlagen» und eine endlos ladende Vorschau
  it("erklärt ein Protokoll-PDF einer anderen Sicht statt «fehlgeschlagen» und «Lädt…»", async () => {
    browserApiFetchMock.mockImplementation(async (url: string) =>
      url === `/api/documents/${DOC_ID}` ? makeDetail({ source_kind: "protocol_export", status: "ready", versions: [], current_version_id: null, view_restricted: true }) : null
    );
    const item = makeItem({
      original_name: "Protokoll R-1.pdf",
      document: { ...makeItem().document!, view_restricted: true, pdf_url: null, pdf_download_url: null, preview_url: null },
    });
    render(<FileDetailModal item={item} tagSuggestions={[]} onClose={() => {}} onNavigate={() => {}} onTagsSaved={() => {}} />);

    expect(await screen.findByTestId("document-view-restricted")).toHaveTextContent("Dieses PDF enthält Angaben, die deine Rolle nicht sehen darf");
    expect(screen.getAllByText("Nicht in deiner Ansicht").length).toBeGreaterThan(0);
    expect(screen.queryByText("Verarbeitung fehlgeschlagen")).not.toBeInTheDocument();
    expect(screen.queryByText("Lädt…")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /herunterladen/ })).not.toBeInTheDocument();
  });

  it("zeigt in der Liste «Nicht in deiner Ansicht» statt eines Fehlerstatus", () => {
    const item = makeItem({ document: { ...makeItem().document!, status: "failed", view_restricted: true, pdf_url: null, pdf_download_url: null } });
    render(<FilesTable items={[item]} onOpenDetail={() => {}} onNavigate={() => {}} onShare={() => {}} actionsFor={() => []} />);
    expect(screen.getByText("Nicht in deiner Ansicht")).toBeInTheDocument();
    expect(screen.queryByText("Verarbeitung fehlgeschlagen")).not.toBeInTheDocument();
  });

  it("zeigt im Detaildialog die Vorschau der ersten PDF-Seite, den Original-Download und den extrahierten Text", async () => {
    browserApiFetchMock.mockImplementation(async (url: string) => {
      if (url === `/api/documents/${DOC_ID}`) return makeDetail();
      if (url.endsWith("/text?format=plain")) return { format: "plain", status: "ready", text: "Jahresbericht\n\nInhalt", content: null };
      return null;
    });
    render(
      <FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={() => {}} onNavigate={() => {}} onTagsSaved={() => {}} />
    );

    const preview = (await screen.findByAltText("PDF-Vorschau von bericht.pdf")) as HTMLImageElement;
    expect(preview.getAttribute("src")).toBe(`/api/documents/${DOC_ID}/versions/v2/files/preview`);
    // Ein Klick auf die Vorschau öffnet das vollständige PDF im eigenen Tab.
    expect(preview.closest("a")?.getAttribute("href")).toBe(`/api/documents/${DOC_ID}/versions/v2/files/pdf`);
    // Fuss (Design Nr. 110): primär «Öffnen», «Herunterladen» mit Auswahl PDF/Original, kein «In neuem Tab»
    expect((screen.getByRole("link", { name: "Öffnen" }) as HTMLAnchorElement).getAttribute("href")).toBe(`/api/documents/${DOC_ID}/versions/v2/files/pdf`);
    expect(screen.queryByRole("link", { name: "In neuem Tab" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Originaldatei herunterladen/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Herunterladen" }));
    const menu = await screen.findByRole("menu");
    expect(within(menu).getByRole("menuitem", { name: "PDF · 100 B" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "Original (Word-Dokument · DOCX · 100 B)" })).toBeInTheDocument();
    expect(screen.getByText("Version 2 von 2")).toBeInTheDocument();
    expect(screen.getByText("Word-Dokument · 100 B", { exact: false })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Erkannter Text" }));
    await waitFor(() => expect(screen.getByLabelText("Erkannter Text")).toHaveTextContent("Jahresbericht"));
  });

  it("zeigt im Verlauf alle Versionen und eine ältere Version links an", async () => {
    browserApiFetchMock.mockImplementation(async (url: string) => (url === `/api/documents/${DOC_ID}` ? makeDetail() : null));
    render(
      <FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={() => {}} onNavigate={() => {}} onTagsSaved={() => {}} />
    );
    await screen.findByAltText("PDF-Vorschau von bericht.pdf");
    fireEvent.click(screen.getByRole("tab", { name: /Verlauf/ }));
    expect(screen.getByText("Aktuell")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Version 1/ }));
    expect(await screen.findByText("Ältere Version 1 wird angezeigt")).toBeInTheDocument();
    expect(screen.getByText("Version 1 von 2")).toBeInTheDocument();
    // Ohne Vorschaubild: Fläche «PDF öffnen» mit dem PDF der gewählten Version
    expect(screen.getAllByRole("link", { name: /PDF öffnen/ })[0].getAttribute("href")).toBe(`/api/documents/${DOC_ID}/versions/v1/files/pdf`);
    fireEvent.click(screen.getByRole("button", { name: "Zur aktuellen" }));
    await waitFor(() => expect(screen.queryByText(/Ältere Version/)).not.toBeInTheDocument());
  });

  it("zeigt Verarbeitungsschritte, solange die PDF-Ansicht erstellt wird", async () => {
    const detail = makeDetail({ status: "processing", versions: [{ ...makeDetail().versions[0], pdf: null, preview: null, extraction: null,
      pdf_job: { status: "running", result: null, attempts: 1 }, extract_job: { status: "queued", result: null, attempts: 0 } }] });
    browserApiFetchMock.mockImplementation(async (url: string) => (url === `/api/documents/${DOC_ID}` ? detail : null));
    render(
      <FileDetailModal item={makeItem({ scan_status: "clean" })} tagSuggestions={[]} onClose={() => {}} onNavigate={() => {}} onTagsSaved={() => {}} />
    );
    expect(await screen.findByText("Die PDF-Ansicht wird gerade erstellt …")).toBeInTheDocument();
    // PDF wird erstellt (Design Nr. 110): Original schon herunterladbar, Hauptknopf wartet
    expect(screen.getByRole("link", { name: "Original herunterladen" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "PDF wird erstellt …" })).toBeDisabled();
    expect(screen.getByText("Das PDF wird erstellt. Das Original kannst du schon herunterladen.")).toBeInTheDocument();
    // Texterkennung wartet: Reiter offen mit Hinweis (Design Nr. 101 «Text wird erkannt»)
    fireEvent.click(screen.getByRole("tab", { name: "Erkannter Text" }));
    expect(await screen.findByText("Text wird erkannt …")).toBeInTheDocument();
  });

  it("bietet erneute Verarbeitung nur an, wenn sie erlaubt und nötig ist", async () => {
    browserApiFetchMock.mockImplementation(async (url: string) => {
      if (url === `/api/documents/${DOC_ID}`) return makeDetail({ status: "partial", can_reprocess: true });
      return { requeued: 1 };
    });
    render(
      <FileDetailModal item={makeItem()} tagSuggestions={[]} onClose={() => {}} onNavigate={() => {}} onTagsSaved={() => {}} />
    );
    fireEvent.click(await screen.findByRole("button", { name: "Erneut verarbeiten" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(`/api/documents/${DOC_ID}/reprocess`, { method: "POST" }));
    expect(showToastMock).toHaveBeenCalledWith("Verarbeitung wurde neu gestartet.", "success");
  });
});

describe("FileDetailModal: Element der Abgabe und Blättern", () => {
  beforeEach(() => browserApiFetchMock.mockReset().mockResolvedValue(null));

  it("zeigt bei einer Abgabe-Datei das Element samt Datum", async () => {
    render(
      <FileDetailModal
        item={makeItem({ document: null, source: "submission_upload", ref_label: "Gliähwurm Berichte", element_label: "Scharanlass", element_date: "2026-10-25" })}
        tagSuggestions={[]} onClose={() => {}} onNavigate={() => {}} onTagsSaved={() => {}} canManage
      />
    );
    // Verknüpfungen (1.19): Element mit Datum als Zeile
    expect(await screen.findByText("Element · 25.10.2026")).toBeInTheDocument();
    expect(screen.getByText("Gehört zu einer Abgabe – dort entfernen.")).toBeInTheDocument();
    expect(screen.getByText("Scharanlass")).toBeInTheDocument();
  });

  it("blättert mit Pfeiltasten und Knöpfen, aber nicht beim Tippen", async () => {
    const onStep = vi.fn();
    render(
      <FileDetailModal item={makeItem({ document: null })} tagSuggestions={[]} onClose={() => {}} onNavigate={() => {}} onTagsSaved={() => {}}
        onStep={onStep} position={{ index: 1, total: 3 }} canManage />
    );
    expect(screen.getByText("2 von 3")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    await waitFor(() => expect(onStep).toHaveBeenCalledWith(1));
    fireEvent.click(screen.getByRole("button", { name: "Vorherige Datei (←)" }));
    await waitFor(() => expect(onStep).toHaveBeenCalledWith(-1));
    onStep.mockClear();
    const tagField = screen.getByPlaceholderText("Tag hinzufügen…");
    fireEvent.keyDown(tagField, { key: "ArrowLeft" });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onStep).not.toHaveBeenCalled();
  });

  it("kein Weiter auf der letzten Datei", async () => {
    const onStep = vi.fn();
    render(
      <FileDetailModal item={makeItem({ document: null })} tagSuggestions={[]} onClose={() => {}} onNavigate={() => {}} onTagsSaved={() => {}}
        onStep={onStep} position={{ index: 2, total: 3 }} />
    );
    expect(screen.getByRole("button", { name: "Nächste Datei (→)" })).toBeDisabled();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onStep).not.toHaveBeenCalled();
  });
});

describe("useDocumentDetail", () => {
  it("verwirft eine verspätete Antwort für ein vorher gewähltes Dokument", async () => {
    const { renderHook } = await import("@testing-library/react");
    const { useDocumentDetail } = await import("./document-panel");
    let resolveFirst: (value: unknown) => void = () => undefined;
    browserApiFetchMock.mockImplementation((url: string) =>
      url === "/api/documents/alt"
        ? new Promise((resolve) => {
            resolveFirst = resolve;
          })
        : Promise.resolve({ id: "neu", status: "ready", versions: [] }),
    );
    const { result, rerender } = renderHook(({ url }) => useDocumentDetail({ detail_url: url } as never), {
      initialProps: { url: "/api/documents/alt" },
    });
    rerender({ url: "/api/documents/neu" });
    await waitFor(() => expect(result.current.detail?.id).toBe("neu"));
    const { act } = await import("@testing-library/react");
    await act(async () => {
      resolveFirst({ id: "alt", status: "ready", versions: [] });
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/documents/alt");
    expect(result.current.detail?.id).toBe("neu");
  });
});

describe("Texterkennung-Status in der Liste (Design Nr. 85)", () => {
  it("zeigt je Datei den Zustand und bei «nicht lesbar» den Grund", () => {
    const base = makeItem().document!;
    const items = [
      makeItem({ id: "a", document: { ...base, extraction_status: "ready" } }),
      makeItem({ id: "b", document: { ...base, extraction_status: "running" } }),
      makeItem({ id: "c", document: { ...base, extraction_status: "ocr_required", extraction_reason: "too_many_pages_for_ocr" } }),
      makeItem({ id: "d", document: null }),
    ];
    render(<FilesTable items={items} onOpenDetail={() => {}} onNavigate={() => {}} actionsFor={() => []} />);
    expect(screen.getByRole("columnheader", { name: "Text" })).toBeInTheDocument();
    expect(screen.getByText("durchsuchbar")).toBeInTheDocument();
    expect(screen.getByText("wird gelesen")).toBeInTheDocument();
    expect(screen.getByText("nicht lesbar")).toBeInTheDocument();
    expect(screen.getByText("zu viele Seiten")).toBeInTheDocument();
    expect(screen.getByText("nicht vorgesehen")).toBeInTheDocument();
  });
});
