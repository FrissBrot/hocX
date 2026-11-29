import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FileOverviewItem } from "@/types/api";

const browserApiFetchMock = vi.fn();
const showToastMock = vi.fn();
const confirmMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

vi.mock("@/contexts/toast-context", () => ({
  useToast: () => showToastMock,
}));

vi.mock("@/contexts/confirm-context", () => ({
  useConfirm: () => confirmMock,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

class FakeIntersectionObserver implements IntersectionObserver {
  static instances: FakeIntersectionObserver[] = [];
  readonly root = null;
  readonly rootMargin = "";
  readonly thresholds: ReadonlyArray<number> = [];
  constructor(private callback: IntersectionObserverCallback) {
    FakeIntersectionObserver.instances.push(this);
  }
  intersect() { this.callback([{ isIntersecting: true, intersectionRatio: 1 } as IntersectionObserverEntry], this); }
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }
}

import { PhotosView } from "./photos-view";

// Tausendertrennung wie in der App (de-CH), je nach ICU-Version ' oder ’
const N1553 = new Intl.NumberFormat("de-CH").format(1553);

function makeItem(overrides: Partial<FileOverviewItem> = {}): FileOverviewItem {
  const id = overrides.id ?? `file-${Math.random().toString(36).slice(2)}`;
  return {
    id,
    original_name: "urlaubsfoto.jpg",
    mime_type: "image/jpeg",
    file_size_bytes: 12_345,
    created_at: "2026-07-10T10:00:00Z",
    source: "gallery_upload",
    is_image: true,
    content_url: `/api/stored-files/${id}/content`,
    thumbnail_url: `/api/stored-files/${id}/thumbnail`,
    tags_url: `/api/stored-files/${id}/tags`,
    metadata_url: `/api/stored-files/${id}/metadata`,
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
    group_date: "2026-07-10",
    context_label: null,
    albums: [],
    is_best: null,
    ...overrides,
  };
}

// Zeitleiste (Datumsansicht): Anzahl je Tag wie GET /api/files/timeline, Tage per date_from/date_to.
function timelineFor(items: FileOverviewItem[]) {
  const counts = new Map<string, number>();
  for (const item of items) counts.set(item.group_date!, (counts.get(item.group_date!) ?? 0) + 1);
  return Array.from(counts, ([date, count]) => ({ date, count })).sort((a, b) => b.date.localeCompare(a.date));
}

function filesFor(items: FileOverviewItem[], url: string) {
  const params = new URLSearchParams(url.split("?")[1]);
  const from = params.get("date_from");
  const to = params.get("date_to");
  return items.filter((item) => (!from || item.group_date! >= from) && (!to || item.group_date! <= to));
}

function mockFilesAndProgress(items: FileOverviewItem[], progress: { total_images: number; analyzed_images: number; pending_images: number; active_jobs: number; active_job_image_count: number }) {
  browserApiFetchMock.mockImplementation((url: string) => {
    if (url === "/api/files/analysis-progress") return Promise.resolve(progress);
    if (url === "/api/files/tags") return Promise.resolve([]);
    if (url === "/api/files/albums") return Promise.resolve([]);
    if (url.startsWith("/api/files/timeline?")) return Promise.resolve(timelineFor(items));
    if (url.startsWith("/api/files?")) return Promise.resolve(filesFor(items, url));
    return Promise.resolve([]);
  });
}

const NO_PROGRESS = { total_images: 0, analyzed_images: 0, pending_images: 0, active_jobs: 0, active_job_image_count: 0 };

describe("PhotosView", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
    confirmMock.mockReset();
    FakeIntersectionObserver.instances = [];
    vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver);
    // jsdom kennt kein Layout: die Zeitleiste rechnet mit der Breite ihres Inhaltsbereichs.
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(1000);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(600);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shows the Alle Fotos / Alben / Duplikate / Ähnliche tabs", () => {
    mockFilesAndProgress([], NO_PROGRESS);
    render(<PhotosView />);
    const [viewTabs] = screen.getAllByRole("tablist");
    expect(Array.from(viewTabs.querySelectorAll('[role="tab"]')).map((tab) => tab.textContent)).toEqual(["Alle Fotos", "Alben", "Duplikate", "Ähnliche"]);
  });

  it("Filter «Fotos | Videos | Alle» setzt media_kind und blendet Nur-Foto-Funktionen unter «Videos» aus", async () => {
    mockFilesAndProgress([makeItem({ id: "a" })], NO_PROGRESS);
    render(<PhotosView />);
    const media = screen.getByRole("group", { name: "Medienart" });
    expect(Array.from(media.querySelectorAll('[role="tab"]')).map((tab) => tab.textContent)).toEqual(["Fotos", "Videos", "Alle"]);
    expect(media.querySelector('[aria-selected="true"]')?.textContent).toBe("Alle");
    await waitFor(() => expect(browserApiFetchMock.mock.calls.some(([url]) => String(url).startsWith("/api/files/timeline?"))).toBe(true));
    expect(browserApiFetchMock.mock.calls.some(([url]) => String(url).includes("media_kind="))).toBe(false);

    fireEvent.click(screen.getByRole("tab", { name: "Videos" }));
    await waitFor(() => expect(browserApiFetchMock.mock.calls.some(([url]) => String(url).includes("media_kind=video"))).toBe(true));
    expect(screen.queryByRole("tab", { name: "Duplikate" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Ähnliche" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Sortierung/ }));
    expect(screen.queryByRole("menuitemradio", { name: /Schärfe/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Filter zurücksetzen" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Fotos" }));
    await waitFor(() => expect(browserApiFetchMock.mock.calls.some(([url]) => String(url).includes("media_kind=image"))).toBe(true));
    expect(screen.getByRole("tab", { name: "Duplikate" })).toBeInTheDocument();
  });

  it("sucht entprellt nach Relevanz, zeigt Anzahl und Leerzustand und setzt zurück", async () => {
    mockFilesAndProgress([makeItem({ id: "a" })], { ...NO_PROGRESS, total_images: 1553 });
    browserApiFetchMock.mockImplementation((url: string) => {
      if (url === "/api/files/analysis-progress") return Promise.resolve({ ...NO_PROGRESS, total_images: 1553 });
      if (url.startsWith("/api/files/timeline?")) return Promise.resolve(url.includes("search=") ? [] : timelineFor([makeItem({ id: "a" })]));
      if (url.startsWith("/api/files?")) return Promise.resolve(url.includes("search=") ? [] : [makeItem({ id: "a" })]);
      return Promise.resolve([]);
    });
    render(<PhotosView />);
    const input = screen.getByRole("textbox", { name: "Fotos durchsuchen" });
    fireEvent.change(input, { target: { value: "stadt" } });
    fireEvent.change(input, { target: { value: "stadt game" } });

    expect(await screen.findByText("Keine Fotos für „stadt game“")).toBeInTheDocument();
    const searches = browserApiFetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith("/api/files?") && url.includes("search="));
    // Nur die fertige Eingabe geht ans Backend, sortiert nach besten Treffern
    expect(searches).toHaveLength(1);
    expect(searches[0]).toContain("search=stadt+game");
    expect(searches[0]).toContain("sort_by=relevance");
    expect(await screen.findByText(`0 von ${N1553} Fotos`)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sortierung: Beste Treffer" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Filter zurücksetzen" }));
    await waitFor(() => expect(screen.queryByText("Keine Fotos für „stadt game“")).not.toBeInTheDocument());
    expect(screen.getByRole("textbox", { name: "Fotos durchsuchen" })).toHaveValue("");
  });

  it("has no manual analysis button - analysis runs automatically", async () => {
    mockFilesAndProgress([makeItem({ id: "a" })], NO_PROGRESS);
    render(<PhotosView />);
    await screen.findAllByRole("checkbox");
    expect(screen.queryByRole("button", { name: /Analyse/ })).not.toBeInTheDocument();
  });

  it("preserves photos after a pagination failure, pauses automatic loading and retries the same page", async () => {
    const items = Array.from({ length: 60 }, (_, index) => makeItem({ id: `photo-${index}` }));
    mockFilesAndProgress([], NO_PROGRESS);
    browserApiFetchMock.mockImplementation((url: string) => {
      if (url === "/api/files/analysis-progress") return Promise.resolve(NO_PROGRESS);
      if (url.startsWith("/api/files?")) return url.includes("skip=0") ? Promise.resolve(items) : Promise.reject(new Error("Backend nicht erreichbar"));
      return Promise.resolve([]);
    });
    // Seitenweises Nachladen gibt es nur noch ausserhalb der Datumsansicht (hier: Album)
    render(<PhotosView albumId="album-1" />);
    await screen.findByRole("button", { name: "Mehr laden (60 geladen)" });

    fireEvent.click(screen.getByRole("button", { name: "Mehr laden (60 geladen)" }));
    const retry = await screen.findByRole("button", { name: "Erneut versuchen" });
    expect(showToastMock).toHaveBeenCalledWith(expect.stringContaining("Weitere Fotos"), "error");
    expect(screen.getAllByRole("checkbox")).toHaveLength(60);
    const observerCount = FakeIntersectionObserver.instances.length;

    fireEvent.click(screen.getAllByRole("checkbox")[0]);
    expect(FakeIntersectionObserver.instances).toHaveLength(observerCount);

    browserApiFetchMock.mockImplementation((url: string) => {
      if (url.startsWith("/api/files?")) return Promise.resolve([makeItem({ id: "next-photo" })]);
      return Promise.resolve([]);
    });
    fireEvent.click(retry);
    await waitFor(() => expect(screen.getAllByRole("checkbox")).toHaveLength(61));
    const pageRequests = browserApiFetchMock.mock.calls.filter(([url]) => url.startsWith("/api/files?") && url.includes("skip=60"));
    expect(pageRequests).toHaveLength(2);
    expect(pageRequests[0][0]).toContain("skip=60");
    expect(pageRequests[1][0]).toBe(pageRequests[0][0]);
    expect(screen.queryByRole("button", { name: "Erneut versuchen" })).not.toBeInTheDocument();
  });

  it("renders controls and placeholders while photos are pending, then reveals each loaded image", async () => {
    let resolvePhotos!: (items: FileOverviewItem[]) => void;
    const pendingPhotos = new Promise<FileOverviewItem[]>((resolve) => { resolvePhotos = resolve; });
    browserApiFetchMock.mockImplementation((url: string) => {
      if (url.startsWith("/api/files?")) return pendingPhotos;
      if (url === "/api/files/analysis-progress") return Promise.resolve(NO_PROGRESS);
      return Promise.resolve([]);
    });
    // Masonry-Kacheln mit echtem Seitenverhältnis: Album- und Sortieransichten ausserhalb der Zeitleiste
    render(<PhotosView albumId="album-1" />);

    expect(screen.getByRole("status", { name: "Fotos werden geladen" })).toBeInTheDocument();
    expect(screen.queryByText("Keine Fotos gefunden.")).not.toBeInTheDocument();
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(expect.stringContaining("/api/files?")));

    resolvePhotos([makeItem({ id: "pending" })]);
    const image = await screen.findByRole("img", { name: "urlaubsfoto.jpg" });
    expect(screen.queryByRole("status", { name: "Fotos werden geladen" })).not.toBeInTheDocument();
    expect(image.parentElement).toHaveStyle({ aspectRatio: "1.3333333333333333" });
    expect(image.parentElement).not.toHaveClass("photo-tile-preview-loaded");
    act(() => FakeIntersectionObserver.instances.forEach((observer) => observer.intersect()));
    fireEvent.load(image);
    expect(image.parentElement).toHaveClass("photo-tile-preview-loaded");
  });

  it("groups photos under a date header with weekday/date and count", async () => {
    const items = [
      makeItem({ id: "a", group_date: "2026-07-10" }),
      makeItem({ id: "b", group_date: "2026-07-10" }),
    ];
    mockFilesAndProgress(items, NO_PROGRESS);
    render(<PhotosView />);

    expect(await screen.findByText(/Freitag, 10\. Juli 2026/)).toBeInTheDocument();
    expect(screen.getByText(/2 Fotos/)).toBeInTheDocument();
  });

  it("lädt in der Datumsansicht zuerst die Zeitleiste und dann nur die sichtbaren Tage", async () => {
    const items = [
      makeItem({ id: "a", group_date: "2026-07-10" }),
      makeItem({ id: "b", group_date: "2024-03-02" }),
    ];
    mockFilesAndProgress(items, NO_PROGRESS);
    render(<PhotosView />);

    expect(await screen.findAllByRole("checkbox")).toHaveLength(2);
    const urls = browserApiFetchMock.mock.calls.map(([url]) => String(url));
    expect(urls.some((url) => url.startsWith("/api/files/timeline?") && url.includes("only_images=true"))).toBe(true);
    const dayRequests = urls.filter((url) => url.startsWith("/api/files?"));
    expect(dayRequests.length).toBeGreaterThan(0);
    expect(dayRequests.every((url) => url.includes("date_from=") && url.includes("date_to="))).toBe(true);
    // Zeitstrahl mit Jahren und quadratische Kacheln (keine nachträgliche Höhenmessung)
    const scrubber = screen.getByRole("slider", { name: "Zeitstrahl: zu einem Datum springen" });
    expect(scrubber).toHaveTextContent("2026");
    expect(scrubber).toHaveTextContent("2024");
    expect(screen.getAllByRole("img", { name: "urlaubsfoto.jpg" })[0].parentElement).toHaveStyle({ aspectRatio: "1" });
  });

  it("shows the bulk-action bar with a count once photos are selected", async () => {
    const items = [makeItem({ id: "a" }), makeItem({ id: "b" })];
    mockFilesAndProgress(items, NO_PROGRESS);
    render(<PhotosView />);

    const checkboxes = await screen.findAllByRole("checkbox");
    fireEvent.click(checkboxes[0]);
    fireEvent.click(checkboxes[1]);

    await waitFor(() => expect(screen.getByText("2 Fotos ausgewählt")).toBeInTheDocument());
  });

  it("selects all loaded photos from the bulk bar", async () => {
    mockFilesAndProgress([makeItem({ id: "a" }), makeItem({ id: "b" }), makeItem({ id: "c" })], NO_PROGRESS);
    render(<PhotosView />);
    const checkboxes = await screen.findAllByRole("checkbox");
    fireEvent.click(checkboxes[0]);
    fireEvent.click(screen.getByRole("button", { name: "Alle auswählen", exact: true }));
    expect(screen.getByText("3 Fotos ausgewählt")).toBeInTheDocument();
    expect(checkboxes.every((checkbox) => checkbox.getAttribute("aria-checked") === "true")).toBe(true);
  });

  it("never renders the analysis progress bar text", async () => {
    mockFilesAndProgress([], NO_PROGRESS);
    render(<PhotosView />);

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/files/analysis-progress"));
    expect(screen.queryByText(/Foto-Analyse läuft/)).not.toBeInTheDocument();
  });

  it("shows the analysis pill next to the page title while pending", async () => {
    mockFilesAndProgress([], { total_images: 30, analyzed_images: 19, pending_images: 11, active_jobs: 1, active_job_image_count: 11 });
    render(<PhotosView />);

    expect(await screen.findByText(/Analyse läuft · 11 Bilder/)).toBeInTheDocument();
    expect(screen.queryByText(/19 von 30 Bildern bewertet/)).not.toBeInTheDocument();
  });

  it("shows a notice for photos in shared albums that still need to be released", async () => {
    mockFilesAndProgress([], NO_PROGRESS);
    const baseImplementation = browserApiFetchMock.getMockImplementation()!;
    browserApiFetchMock.mockImplementation((url: string, init?: unknown) =>
      url === "/api/files/album-pending-releases"
        ? Promise.resolve([{ album_id: "album-1", album_name: "Sommerlager", album_kind: "cycle", pending_count: 3 }])
        : baseImplementation(url, init),
    );
    render(<PhotosView />);

    expect(await screen.findByText("3 Fotos im geteilten Album „Sommerlager“ warten noch auf deine Freigabe.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Prüfen" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "Alben" })).toHaveAttribute("aria-selected", "true"));
  });

  it("shows no release notice when nothing is pending", async () => {
    mockFilesAndProgress([], NO_PROGRESS);
    render(<PhotosView />);

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/files/album-pending-releases"));
    expect(screen.queryByText(/warten noch auf deine Freigabe/)).not.toBeInTheDocument();
  });

  it("filters the album view to pending photos and releases the selection", async () => {
    const items = [makeItem({ id: "p1", share_pending: true }), makeItem({ id: "p2", share_pending: true })];
    const onReleased = vi.fn();
    browserApiFetchMock.mockImplementation((url: string) => {
      if (url.startsWith("/api/files?")) return Promise.resolve(items);
      if (url === "/api/files/albums/album-1/release") return Promise.resolve({ released: 1 });
      return Promise.resolve([]);
    });
    render(<PhotosView albumId="album-1" sharePendingOnly onReleased={onReleased} />);

    expect(await screen.findAllByText("Nicht freigegeben")).toHaveLength(2);
    expect(browserApiFetchMock.mock.calls.some(([url]) => String(url).includes("share_pending=true"))).toBe(true);

    fireEvent.click(screen.getAllByRole("checkbox")[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Freigeben" }));

    await waitFor(() => expect(onReleased).toHaveBeenCalled());
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/files/albums/album-1/release", {
      method: "POST",
      body: JSON.stringify({ file_ids: ["p1"] }),
    });
    expect(showToastMock).toHaveBeenCalledWith("1 Foto freigegeben.", "success");
  });
});
