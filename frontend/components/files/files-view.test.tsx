import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FileOverviewItem } from "@/types/api";

const browserApiFetchMock = vi.fn();
const routerPushMock = vi.fn();
const showToastMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

vi.mock("@/contexts/toast-context", () => ({
  useToast: () => showToastMock,
}));

vi.mock("@/contexts/confirm-context", () => ({
  useConfirm: () => vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: routerPushMock }),
}));

class FakeIntersectionObserver implements IntersectionObserver {
  static instances: FakeIntersectionObserver[] = [];
  readonly root = null;
  readonly rootMargin = "";
  readonly thresholds: ReadonlyArray<number> = [];

  constructor(private callback: IntersectionObserverCallback) {
    FakeIntersectionObserver.instances.push(this);
  }
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }
}

import { FilesView } from "./files-view";

function makeItem(overrides: Partial<FileOverviewItem> = {}): FileOverviewItem {
  const id = overrides.id ?? `file-${Math.random().toString(36).slice(2)}`;
  return {
    id,
    original_name: "bericht.pdf",
    mime_type: "application/pdf",
    file_size_bytes: 12_345,
    created_at: "2026-08-01T10:00:00Z",
    source: "gallery_upload",
    is_image: false,
    content_url: `/api/stored-files/${id}/content`,
    thumbnail_url: null,
    tags_url: `/api/stored-files/${id}/tags`,
    metadata_url: `/api/stored-files/${id}/metadata`,
    ref_label: "1. Hock",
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
    group_date: "2026-08-01",
    context_label: "1. Hock",
    albums: [],
    is_best: null,
    ...overrides,
  };
}

describe("FilesView (Dateien)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    routerPushMock.mockReset();
    showToastMock.mockReset();
    FakeIntersectionObserver.instances = [];
    vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver);
    browserApiFetchMock.mockResolvedValue([]);
    // Die Tabellen-Tests prüfen die Listenansicht (Standard ist «Kacheln»)
    window.localStorage.setItem("hocx.files.view", "list");
  });

  afterEach(() => {
    window.localStorage.removeItem("hocx.files.view");
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders each file as a table row with name/source badge/size", () => {
    const item = makeItem({ id: "a1", original_name: "1. Hock vom 14.10.2026.docx", source: "gallery_upload" });
    render(<FilesView initialItems={[item]} />);

    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("1. Hock vom 14.10.2026.docx")).toBeInTheDocument();
    expect(screen.getByText("Upload", { selector: ".badge" })).toBeInTheDocument();
  });

  it("offers a Download link pointing at the file's content URL", () => {
    const item = makeItem({ id: "a1" });
    render(<FilesView initialItems={[item]} />);

    const link = screen.getByRole("link", { name: "Download" }) as HTMLAnchorElement;
    expect(link.getAttribute("href")).toContain("/api/stored-files/a1/content");
  });

  it("names the running processing stage below the file name instead of a badge", () => {
    const document = {
      id: "d1", status: "processing" as const, processing_stage: "scan" as const, pdf_status: "queued" as const, extraction_status: null,
      pdf_url: null, pdf_download_url: null, version_count: 1, current_version_number: 1, current_version_label: null, detail_url: "/api/documents/d1",
    };
    render(<FilesView initialItems={[makeItem({ id: "a1", original_name: "Vereinsreglement.docx", document })]}  canShare />);

    expect(screen.getByRole("status")).toHaveTextContent("Wird verarbeitet · Virenprüfung");
    expect(screen.queryByText("In Verarbeitung", { selector: ".badge" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Teilen" })).toBeInTheDocument();
  });

  it("says the PDF view is being created for a document still waiting for it, in tiles and list", () => {
    window.localStorage.removeItem("hocx.files.view");
    render(<FilesView initialItems={[makeItem({ id: "a1", original_name: "Sitzung.docx", source: "protocol_image", document: null, document_pending: true })]} />);

    expect(screen.getByRole("status")).toHaveTextContent("PDF-Ansicht wird erstellt");
    expect(screen.queryByText("Keine PDF-Ansicht")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Liste" }));
    expect(screen.getByRole("status")).toHaveTextContent("PDF-Ansicht wird erstellt");
  });

  it("shows tiles by default and remembers the chosen view", () => {
    window.localStorage.removeItem("hocx.files.view");
    render(<FilesView initialItems={[makeItem({ id: "a1", original_name: "Statuten.pdf" })]} />);

    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Dateien als Kacheln" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Liste" }));
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(window.localStorage.getItem("hocx.files.view")).toBe("list");
  });

  it("shows the generated PDF of a Word file instead of the original", () => {
    const document = {
      id: "d1", status: "ready" as const, processing_stage: null, pdf_status: "done" as const, extraction_status: "done",
      pdf_url: "/api/documents/d1/pdf", pdf_download_url: "/api/documents/d1/pdf?download=1", version_count: 1, current_version_number: 1,
      current_version_label: null, detail_url: "/api/documents/d1",
    };
    render(<FilesView initialItems={[makeItem({ id: "a1", original_name: "Vereinsreglement.docx", document })]} />);

    expect(screen.getByText("Vereinsreglement.pdf")).toBeInTheDocument();
    expect(screen.queryByText("Vereinsreglement.docx")).not.toBeInTheDocument();
    expect(document.pdf_url && screen.getByRole("link", { name: "PDF öffnen" }).getAttribute("href")).toContain("/api/documents/d1/pdf");
    expect(screen.getByText("PDF", { selector: ".files-type-icon-extension" })).toBeInTheDocument();
  });

  it("shows an empty state when there are no files", () => {
    render(<FilesView initialItems={[]} />);
    expect(screen.getByText("Noch keine Dateien vorhanden")).toBeInTheDocument();
  });

  it("shows a load-more sentinel once a full page has loaded", () => {
    const fullPage = Array.from({ length: 60 }, (_, i) => makeItem({ id: `page1-${i}` }));
    render(<FilesView initialItems={fullPage} />);

    expect(screen.getByText(/Mehr laden/)).toBeInTheDocument();
  });

  it("hides the load-more sentinel once a short page indicates there is nothing left", () => {
    const shortPage = [makeItem({ id: "only-one" })];
    render(<FilesView initialItems={shortPage} />);

    expect(screen.queryByText(/Mehr laden/)).not.toBeInTheDocument();
  });

  it("opens the document upload window from the header button", () => {
    render(<FilesView initialItems={[]} canDelete />);
    expect(screen.queryByText("Dateien hochladen", { selector: "h2" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "+ Dateien hochladen" }));

    expect(screen.getByText("Dateien hochladen", { selector: "h2" })).toBeInTheDocument();
    expect(screen.getByText("Noch keine Dateien ausgewählt.")).toBeInTheDocument();
  });

  it("opens the upload window with the files dropped anywhere on the page already queued", () => {
    render(<FilesView initialItems={[]} canDelete />);
    const pdf = new File(["x"], "bericht.pdf", { type: "application/pdf" });
    const photo = new File(["x"], "foto.jpg", { type: "image/jpeg" });

    const drop = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(drop, "dataTransfer", { value: { types: ["Files"], files: [pdf, photo] } });
    act(() => {
      window.dispatchEvent(drop);
    });

    expect(screen.getByText("Dateien hochladen", { selector: "h2" })).toBeInTheDocument();
    expect(screen.getByText("bericht.pdf")).toBeInTheDocument();
    expect(screen.queryByText("foto.jpg", { selector: ".gallery-upload-file-name" })).not.toBeInTheDocument();
    expect(screen.getByText("Bilder bitte über die Fotos-Seite hochladen.")).toBeInTheDocument();
  });

  it("ignores drags that carry no files", () => {
    render(<FilesView initialItems={[]} />);
    const drop = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(drop, "dataTransfer", { value: { types: ["text/plain"], files: [] } });
    act(() => {
      window.dispatchEvent(drop);
    });
    expect(screen.queryByText("Dateien hochladen", { selector: "h2" })).not.toBeInTheDocument();
  });

  it("offers no upload, sharing or tag editing to accounts that may only read files", () => {
    // Nachtlauf 2026-11-22 (dateien-fotos/rechte): Konto mit files.read ohne files.manage bzw. ohne
    // sharing.public sah «Hochladen» und «Teilen» - das Backend lehnte mit 403 ab.
    const { unmount } = render(<FilesView initialItems={[]} />);
    expect(screen.queryByRole("button", { name: "+ Dateien hochladen" })).not.toBeInTheDocument();
    const drop = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(drop, "dataTransfer", { value: { types: ["Files"], files: [new File(["x"], "bericht.pdf", { type: "application/pdf" })] } });
    act(() => {
      window.dispatchEvent(drop);
    });
    expect(screen.queryByText("Dateien hochladen", { selector: "h2" })).not.toBeInTheDocument();
    unmount();

    render(<FilesView initialItems={[makeItem({ id: "a1", original_name: "Statuten.pdf" })]} />);
    expect(screen.queryByRole("button", { name: "+ Dateien hochladen" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Teilen" })).not.toBeInTheDocument();
  });
});
