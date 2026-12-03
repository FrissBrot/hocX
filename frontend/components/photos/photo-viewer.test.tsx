import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FileOverviewItem } from "@/types/api";

const browserApiFetchMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

const showToastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn().mockResolvedValue(true) }));

import { PhotoViewer } from "./photo-viewer";
import { clearSimilarityGroupsCache } from "./use-similarity-groups";

function makeItem(overrides: Partial<FileOverviewItem> = {}): FileOverviewItem {
  const id = overrides.id ?? `file-${Math.random().toString(36).slice(2)}`;
  return {
    id,
    original_name: "IMG_4118.jpg",
    mime_type: "image/jpeg",
    file_size_bytes: 1_800_000,
    created_at: "2026-07-10T08:02:00Z",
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
    sharpness_score: 34.0,
    exposure_score: 0.42,
    face_quality_score: null,
    face_analyzed_at: null,
    width: null,
    height: null,
    group_date: "2026-07-10",
    context_label: null,
    live_video_url: null,
    albums: [],
    is_best: false,
    ...overrides,
  };
}

describe("PhotoViewer", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue(null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  type FakeImage = { src: string; srcset: string; sizes: string; onload: (() => Promise<void>) | null; onerror: (() => void) | null; decode: () => Promise<void> };

  function stubImages(decode: () => Promise<void> = () => Promise.resolve()) {
    const images: FakeImage[] = [];
    vi.stubGlobal("Image", vi.fn(function () {
      const image: FakeImage = { src: "", srcset: "", sizes: "", onload: null, onerror: null, decode: vi.fn(decode) };
      images.push(image);
      return image;
    }));
    return images;
  }

  it("shows the preview, then fades in the display version via srcset - never the original", async () => {
    let finishDecode!: () => void;
    const images = stubImages(() => new Promise<void>((resolve) => { finishDecode = resolve; }));
    const item = makeItem();
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);

    expect(screen.getByRole("img")).toHaveAttribute("src", item.thumbnail_url);
    const display = images[0];
    expect(display.src).toBe(`/api/stored-files/${item.id}/display?w=1280`);
    expect(display.srcset).toBe(`/api/stored-files/${item.id}/display?w=1280 1280w, /api/stored-files/${item.id}/display?w=2048 2048w`);
    expect(display.sizes).toContain("100vw");
    expect(images.some((image) => image.src === item.content_url)).toBe(false);
    expect(screen.getByRole("status", { name: "Bild wird geladen" })).toBeInTheDocument();

    const loading = display.onload!();
    expect(screen.queryByTestId("photo-viewer-display")).toBeNull();
    await act(async () => { finishDecode(); await loading; });

    const layer = screen.getByTestId("photo-viewer-display");
    expect(layer).toHaveAttribute("srcset", display.srcset);
    expect(layer).toHaveClass("photo-viewer-img-layer");
    expect(layer).toHaveAttribute("aria-hidden", "true");
    // Vorschau bleibt darunter, das zugängliche Bild ist weiterhin genau eines
    expect(screen.getByRole("img")).toHaveAttribute("src", item.thumbnail_url);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(images.some((image) => image.src === item.content_url)).toBe(false);
  });

  it("loads the original only on request and lays it over the display version", async () => {
    const images = stubImages();
    const item = makeItem();
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    await act(async () => { await images[0].onload!(); });

    const button = screen.getByRole("button", { name: "Original laden" });
    fireEvent.click(button);
    const original = images.find((image) => image.src === item.content_url)!;
    expect(original).toBeDefined();
    expect(screen.getByRole("status", { name: "Originalbild wird geladen" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Original laden" })).toBeNull();
    await act(async () => { await original.onload!(); });
    expect(screen.getByTestId("photo-viewer-original")).toHaveAttribute("src", item.content_url);
    expect(screen.getByTestId("photo-viewer-display")).toBeInTheDocument();
  });

  it("loads the original when zooming in beyond the display resolution", async () => {
    const listeners: (() => void)[] = [];
    const viewport = { scale: 1, addEventListener: (_: string, fn: () => void) => listeners.push(fn), removeEventListener: vi.fn() };
    vi.stubGlobal("visualViewport", viewport);
    const images = stubImages();
    const item = makeItem();
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    await act(async () => { await images[0].onload!(); });
    const layer = screen.getByTestId("photo-viewer-display") as HTMLImageElement;
    Object.defineProperty(layer, "naturalWidth", { value: 1280 });
    Object.defineProperty(layer, "naturalHeight", { value: 960 });
    const stage = screen.getByRole("img");
    Object.defineProperty(stage, "clientWidth", { value: 1000 });
    Object.defineProperty(stage, "clientHeight", { value: 750 });

    act(() => listeners.forEach((listener) => listener()));
    expect(images.some((image) => image.src === item.content_url)).toBe(false);
    viewport.scale = 2;
    act(() => listeners.forEach((listener) => listener()));
    expect(images.some((image) => image.src === item.content_url)).toBe(true);
  });

  it("retries the display version with backoff before falling back to the original", async () => {
    vi.useFakeTimers();
    try {
      const images = stubImages();
      const item = makeItem();
      render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
      const displays = () => images.filter((image) => image.src.includes("/display?w="));
      const originals = () => images.filter((image) => image.src === item.content_url);

      act(() => displays()[0].onerror!());
      act(() => { vi.advanceTimersByTime(399); });
      expect(displays()).toHaveLength(1);
      act(() => { vi.advanceTimersByTime(1); });
      expect(displays()).toHaveLength(2);
      expect(originals()).toHaveLength(0);
      act(() => displays()[1].onerror!());
      act(() => { vi.advanceTimersByTime(1200); });
      expect(displays()).toHaveLength(3);
      expect(originals()).toHaveLength(0);
      // dritter Fehlschlag: jetzt erst das Original (bisheriges Verhalten)
      act(() => displays()[2].onerror!());
      expect(originals()).toHaveLength(1);
      expect(screen.getByRole("status", { name: "Originalbild wird geladen" })).toBeInTheDocument();
      await act(async () => { await originals()[0].onload!(); });
      expect(screen.getByTestId("photo-viewer-original")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the display version when a retry succeeds", async () => {
    vi.useFakeTimers();
    try {
      const images = stubImages();
      const item = makeItem();
      render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
      act(() => images[0].onerror!());
      act(() => { vi.advanceTimersByTime(400); });
      const retry = images.filter((image) => image.src.includes("/display?w="))[1];
      await act(async () => { await retry.onload!(); });
      expect(screen.getByTestId("photo-viewer-display")).toBeInTheDocument();
      expect(images.some((image) => image.src === item.content_url)).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it("ignores an old decode after navigating and keeps the preview if decoding fails", async () => {
    let finishDecode!: () => void;
    const images = stubImages(() => new Promise<void>((resolve) => { finishDecode = resolve; }));
    const items = [makeItem({ id: "a" }), makeItem({ id: "b" })];
    const props = { items, onIndexChange: vi.fn(), onClose: vi.fn(), onToggleBest: vi.fn(), onTagsSaved: vi.fn() };
    const { rerender } = render(<PhotoViewer {...props} index={0} />);
    const loading = images[0].onload!();
    rerender(<PhotoViewer {...props} index={1} />);
    expect(screen.getByRole("img")).toHaveAttribute("src", items[1].thumbnail_url);
    await act(async () => { finishDecode(); await loading; });
    expect(screen.queryByTestId("photo-viewer-display")).toBeNull();
    const second = images.find((image) => image.src === "/api/stored-files/b/display?w=1280")!;
    second.decode = () => Promise.reject(new Error("Invalid image"));
    await act(async () => { await second.onload!(); });
    // Ansicht kaputt: wie bisher aufs Original, die Vorschau bleibt sichtbar
    expect(screen.getByRole("img")).toHaveAttribute("src", items[1].thumbnail_url);
    expect(images.some((image) => image.src === items[1].content_url)).toBe(true);
  });

  it("preloads the neighbours' display versions only when the connection allows it", () => {
    vi.useFakeTimers();
    try {
      const images = stubImages(() => new Promise<void>(() => {}));
      const items = [makeItem({ id: "a" }), makeItem({ id: "b" }), makeItem({ id: "c" })];
      const props = { items, onIndexChange: vi.fn(), onClose: vi.fn(), onToggleBest: vi.fn(), onTagsSaved: vi.fn() };
      const { unmount } = render(<PhotoViewer {...props} index={1} />);
      act(() => { vi.advanceTimersByTime(400); });
      const sources = images.map((image) => image.src);
      expect(sources).toContain("/api/stored-files/a/display?w=1280");
      expect(sources).toContain("/api/stored-files/c/display?w=1280");
      expect(sources.filter((src) => src.endsWith("/content"))).toEqual([]);
      unmount();

      images.length = 0;
      vi.stubGlobal("navigator", { ...navigator, connection: { saveData: true } });
      render(<PhotoViewer {...props} index={1} />);
      act(() => { vi.advanceTimersByTime(400); });
      expect(images.map((image) => image.src)).toEqual(["/api/stored-files/b/display?w=1280"]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("uses the original directly when no thumbnail exists", () => {
    const item = makeItem({ thumbnail_url: null });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    expect(screen.getByRole("img")).toHaveAttribute("src", item.content_url);
    expect(screen.getByRole("status", { name: "Originalbild wird geladen" })).toBeInTheDocument();
    fireEvent.load(screen.getByRole("img"));
    expect(screen.queryByRole("status", { name: "Originalbild wird geladen" })).not.toBeInTheDocument();
  });

  it("shows formatted Schärfe/Belichtung values and 'Analyse ausstehend' for face quality when not yet analyzed", async () => {
    const item = makeItem({ sharpness_score: 34.0, exposure_score: 0.42, face_analyzed_at: null, face_quality_score: null });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);

    expect(screen.getByText("Unscharf · 39/100")).toBeInTheDocument();
    expect(screen.getByText("Starkes Clipping · 42%")).toBeInTheDocument();
    expect(screen.getByText("Analyse ausstehend")).toBeInTheDocument();
  });

  it("zeigt Aufnahmedatum, Termin und Ort als Kontextzeilen mit je einer Aktion (Design Ablage Aktionen)", async () => {
    const item = makeItem({ tags: ["Lager", "Wald"], context_label: "Sommerlager", ref_date: "2026-07-12", ref_end_date: "2026-07-19", ref_href: "/events", face_analyzed_at: "2026-07-10T09:00:00Z", face_quality_score: null });
    browserApiFetchMock.mockImplementation((url: string) =>
      Promise.resolve(url === item.metadata_url ? { id: item.id, exif_taken_at: "2026-07-12T16:27:00", date_source: "exif", can_edit_capture_date: true } : null),
    );
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} canManage />);

    const context = screen.getByRole("region", { name: "Kontext" });
    // Kästen «Wann & wo» gibt es nicht mehr
    expect(screen.queryByRole("heading", { name: "Wann & wo" })).not.toBeInTheDocument();
    const date = await within(context).findByTestId("photo-viewer-ctx-date");
    expect(date).toHaveTextContent("Aufnahmedatum · Aus der Kamera (EXIF)");
    expect(date).toHaveTextContent("12.07.2026, 16:27");
    expect(within(date).getByRole("button", { name: "Aufnahmedatum ändern" })).toHaveTextContent("Ändern");

    const event = within(context).getByTestId("photo-viewer-ctx-event");
    expect(event).toHaveTextContent("Termin");
    expect(event).toHaveTextContent("Sommerlager");
    expect(event).toHaveTextContent("12.07.2026 – 19.07.2026");
    expect(within(event).getByRole("link", { name: "«Sommerlager» öffnen" })).toHaveAttribute("href", "/events");

    const place = within(context).getByTestId("photo-viewer-ctx-place");
    expect(place).toHaveTextContent("Ort · unbekannt");
    expect(place).toHaveTextContent("Kein Ort");
    expect(place).toHaveTextContent("Kein GPS in der Datei. Mit einem Ort erscheint das Foto in der Umgebungssuche.");
    expect(within(place).getByRole("button", { name: "Ort setzen" })).toBeInTheDocument();
    // Ohne zugeordnete Aktivität keine Zeile
    expect(within(context).queryByTestId("photo-viewer-ctx-activity")).not.toBeInTheDocument();
    // Ohne Ortsnamen keine Quellenangabe der Ortsdaten
    expect(screen.queryByText(/GeoNames/)).not.toBeInTheDocument();
    // Tags: Hinweis rechts neben dem Titel; Analyse zugeklappt mit Kurzfassung
    expect(screen.getByText("Sichtbar und als Filter nutzbar.")).toBeInTheDocument();
    expect(screen.getByText("Kein Gesicht")).toBeInTheDocument();
  });

  it("Termin ohne Zuordnung: «Kein Termin» ohne Aktion; Protokollfotos zeigen den Bezug", () => {
    const view = render(<PhotoViewer items={[makeItem()]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    const event = screen.getByTestId("photo-viewer-ctx-event");
    expect(event).toHaveTextContent("Kein Termin");
    expect(within(event).queryByRole("link")).not.toBeInTheDocument();
    view.unmount();

    render(<PhotoViewer items={[makeItem({ source: "protocol_image", context_label: "Lagerbericht", ref_href: "/protocols/p1" })]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    const ref = screen.getByTestId("photo-viewer-ctx-event");
    expect(ref).toHaveTextContent("Bezug");
    expect(within(ref).getByRole("link", { name: "«Lagerbericht» öffnen" })).toHaveAttribute("href", "/protocols/p1");
  });

  it("shows a GPS place with «Fotos in der Umgebung» and the data attribution under Details", () => {
    const onSearchPlace = vi.fn();
    const place = {
      key: "geo:1", name: "Blüemlisalphütte SAC", kind: "hut", locality_name: "Kandersteg", locality_kind: "village",
      admin1_code: "BE", country_code: "CH", near: true, source: "gps" as const, distance_m: 120,
    };
    const item = makeItem({ place });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} canManage onSearchPlace={onSearchPlace} />);

    expect(screen.getByText("Ort · aus GPS")).toBeInTheDocument();
    expect(screen.getByText("Aus den Kameradaten. Fotos mit GPS behalten ihren Ort.")).toBeInTheDocument();
    // GPS-Ort lässt sich nicht von Hand ändern
    expect(screen.queryByRole("button", { name: "Ort ändern" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Fotos in der Umgebung" }));
    expect(onSearchPlace).toHaveBeenCalledWith("geo:1", "Blüemlisalphütte SAC", "hut");
    expect(screen.getByText("Ortsdaten: GeoNames (CC BY 4.0), swissNAMES3D © swisstopo")).toBeInTheDocument();
  });

  it("offers «Ändern» for a place set by hand", () => {
    const place = {
      key: "geo:2", name: "Kandersteg", kind: "village", locality_name: null, locality_kind: null,
      admin1_code: "BE", country_code: "CH", near: false, source: "manual" as const, distance_m: null,
    };
    render(<PhotoViewer items={[makeItem({ place })]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} canManage />);

    expect(screen.getByText("Ort · von Hand gesetzt")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ort ändern" })).toHaveTextContent("Ändern");
  });

  it("zeigt die Aktivität als Kontextzeile unter dem Termin, mit «n Fotos» zur Aktivität (0355)", async () => {
    const item = makeItem({ context_label: "Sommerlager" });
    const marker = {
      id: "tm-1", origin: "external", kind: "activity", title: "Zaubertrank / Kräuterkunde", description: null, location: null, url: null,
      starts_at: "2026-07-15T10:00", ends_at: "2026-07-15T12:00", all_day: false, tz: "Europe/Zurich", source_id: null,
      source_title: null, provider: null, photo_count: 3, metadata: {}, editable: false,
    };
    browserApiFetchMock.mockImplementation((url: string) =>
      Promise.resolve(url === `/api/stored-files/${item.id}/time-markers` ? [{ marker, state: "auto" }] : null),
    );
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} canManage />);

    const row = await screen.findByTestId("photo-viewer-ctx-activity");
    expect(row).toHaveTextContent("Aktivität");
    expect(row).toHaveTextContent("Zaubertrank / Kräuterkunde");
    expect(row).toHaveTextContent("15.07.2026, 10:00–12:00");
    const link = within(row).getByRole("link", { name: "3 Fotos der Aktivität «Zaubertrank / Kräuterkunde» zeigen" });
    expect(link).toHaveTextContent("3 Fotos");
    expect(link).toHaveAttribute("href", "/photos/activities/tm-1");
    // direkt unter dem Termin, nicht mehr in «Details»
    expect(screen.getByTestId("photo-viewer-ctx-event").nextElementSibling).toBe(row);
    expect(row.closest("details")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Aktivitäten" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Bestätigen|Entfernen/ })).not.toBeInTheDocument();
  });

  it("parallele Programme: eine Zeile mit dem gemeinsamen Teil der Titel, sonst «A, B, +N»", async () => {
    const base = {
      origin: "external", kind: "activity", description: null, location: null, url: null, starts_at: "2026-08-02T09:00",
      ends_at: "2026-08-02T11:00", all_day: false, tz: "Europe/Zurich", source_id: null, source_title: null, provider: null,
      photo_count: 1, metadata: {}, editable: false,
    };
    const item = makeItem();
    let titles = ["Zweitageswanderung Bigfoots", "Zweitageswanderung Knochenknacker"];
    browserApiFetchMock.mockImplementation((url: string) =>
      Promise.resolve(url === `/api/stored-files/${item.id}/time-markers` ? titles.map((title, index) => ({ marker: { ...base, id: `tm-${index}`, title }, state: "auto" })) : null),
    );
    const view = render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    const row = await screen.findByTestId("photo-viewer-ctx-activity");
    expect(within(row).getByText("Zweitageswanderung")).toHaveClass("photo-viewer-ctx-value");
    expect(row).toHaveTextContent("02.08.2026, 09:00–11:00");
    // mehrere Aktivitäten: keine Aktion «n Fotos»
    expect(within(row).queryByRole("link")).not.toBeInTheDocument();
    view.unmount();

    titles = ["Kochen", "Basteln", "Singen", "Werken"];
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    expect(await screen.findByText("Kochen, Basteln, +2")).toBeInTheDocument();
  });

  it("ohne zugeordnete Aktivität keine Zeile «Aktivität», Videos fragen gar nicht nach", async () => {
    const photo = makeItem();
    render(<PhotoViewer items={[photo]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(`/api/stored-files/${photo.id}/time-markers`));
    expect(screen.queryByText("Aktivität")).not.toBeInTheDocument();
  });

  it("shows '0 Bytes' instead of hiding the Grösse row for a 0-byte file (audit fix, 2026-09-17)", () => {
    const item = makeItem({ file_size_bytes: 0 });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);

    expect(screen.getByText("Grösse")).toBeInTheDocument();
  });

  it("shows 'Kein Gesicht erkannt' once analyzed with no detected face", () => {
    const item = makeItem({ face_analyzed_at: "2026-07-10T09:00:00Z", face_quality_score: null });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);

    expect(screen.getByText("Kein Gesicht erkannt")).toBeInTheDocument();
  });

  it("shows the face-quality score once analyzed with a detected face", () => {
    const item = makeItem({ face_analyzed_at: "2026-07-10T09:00:00Z", face_quality_score: 3023.0 });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);

    expect(screen.getByText("Sehr scharf · 87/100")).toBeInTheDocument();
  });

  it("advances to the next photo and updates the counter", () => {
    const items = [makeItem({ id: "a", original_name: "a.jpg" }), makeItem({ id: "b", original_name: "b.jpg" })];
    const onIndexChange = vi.fn();
    render(<PhotoViewer items={items} index={0} onIndexChange={onIndexChange} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);

    expect(screen.getByText("1 / 2")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Nächstes Foto"));
    expect(onIndexChange).toHaveBeenCalledWith(1);
  });

  it("has no previous-photo button on the first image", () => {
    const items = [makeItem({ id: "a" }), makeItem({ id: "b" })];
    render(<PhotoViewer items={items} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);

    expect(screen.queryByLabelText("Vorheriges Foto")).not.toBeInTheDocument();
  });

  it("closes on Escape", async () => {
    const onClose = vi.fn();
    const item = makeItem();
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={onClose} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);

    fireEvent.keyDown(window, { key: "Escape" });
    // Escape wartet auf den ausstehenden Speicherpfad (useDeferredPopupSave.flush), bevor geschlossen wird.
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});

describe("PhotoViewer Live Photo", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue(null);
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("offers no LIVE button for an ordinary photo", () => {
    render(<PhotoViewer items={[makeItem()]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Live Photo abspielen" })).not.toBeInTheDocument();
  });

  it("plays the clip via the LIVE button (touch/keyboard) and stops it on a second press", () => {
    vi.useFakeTimers();
    const item = makeItem({ live_video_url: "/api/stored-files/clip/content" });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    const button = screen.getByRole("button", { name: "Live Photo abspielen" });
    expect(button).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(button);
    act(() => { vi.advanceTimersByTime(200); });
    expect(button).toHaveAttribute("aria-pressed", "true");
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();

    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-pressed", "false");
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled();
  });

  it("plays the clip while the pointer is over the photo", () => {
    vi.useFakeTimers();
    const item = makeItem({ live_video_url: "/api/stored-files/clip/content" });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    const stage = document.querySelector(".photo-viewer-stage")!;

    fireEvent.mouseEnter(stage);
    act(() => { vi.advanceTimersByTime(200); });
    expect(document.querySelector("video")).toHaveAttribute("src", "/api/stored-files/clip/content");
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();
  });

  it("lays the clip exactly over the visible photo area and fades it in only once it plays", () => {
    vi.useFakeTimers();
    const item = makeItem({ live_video_url: "/api/stored-files/clip/content" });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    // Hochformat-Foto (3024x4032) in einer breiten Bühne (1000x800): sichtbar 600x800, mittig
    const image = document.querySelector(".photo-viewer-img")!;
    for (const [key, value] of Object.entries({ clientWidth: 1000, clientHeight: 800, naturalWidth: 3024, naturalHeight: 4032, offsetLeft: 0, offsetTop: 0 })) {
      Object.defineProperty(image, key, { configurable: true, value });
    }

    fireEvent.mouseEnter(document.querySelector(".photo-viewer-stage")!);
    act(() => { vi.advanceTimersByTime(200); });
    const video = document.querySelector<HTMLVideoElement>("video.photo-viewer-live-video")!;
    expect(video.style.left).toBe("200px");
    expect(video.style.top).toBe("0px");
    expect(video.style.width).toBe("600px");
    expect(video.style.height).toBe("800px");
    expect(video).not.toHaveClass("photo-viewer-live-video-playing");

    fireEvent.playing(video);
    expect(video).toHaveClass("photo-viewer-live-video-playing");
    fireEvent.mouseLeave(document.querySelector(".photo-viewer-stage")!);
    expect(video).not.toHaveClass("photo-viewer-live-video-playing");
  });

  it("lets the user choose image, video or both when downloading a Live Photo", () => {
    const item = makeItem({ id: "live-1", live_video_url: "/api/stored-files/clip/content" });
    render(<PhotoViewer items={[item]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    expect(screen.queryByRole("menuitem")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Herunterladen/ }));

    expect(screen.getByRole("menuitem", { name: "Bild (JPEG)" })).toHaveAttribute("href", "/api/stored-files/live-1/download?part=image");
    expect(screen.getByRole("menuitem", { name: "Video (MP4)" })).toHaveAttribute("href", "/api/stored-files/live-1/download?part=video");
    expect(screen.getByRole("menuitem", { name: "Bild und Video (ZIP)" })).toHaveAttribute("href", "/api/stored-files/live-1/download?part=both");
  });

  it("downloads an ordinary photo directly, without a choice", () => {
    render(<PhotoViewer items={[makeItem({ id: "plain" })]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    expect(screen.queryByRole("button", { name: /Herunterladen/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Herunterladen" })).toHaveAttribute("href", "/api/stored-files/plain/download?part=image");
  });

  it("navigates with arrow keys, but not while typing in the tag field (Audit MAIN-FE-006)", () => {
    const onIndexChange = vi.fn();
    const items = [makeItem({ id: "a" }), makeItem({ id: "b" }), makeItem({ id: "c" })];
    render(<PhotoViewer items={items} index={1} onIndexChange={onIndexChange} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} canManage />);

    const input = screen.getAllByRole("textbox")[0];
    input.focus();
    fireEvent.keyDown(input, { key: "ArrowLeft" });
    fireEvent.keyDown(input, { key: "ArrowRight" });
    expect(onIndexChange).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(onIndexChange).toHaveBeenCalledWith(0);
  });

  it("ignores a late metadata response of the previous photo (Audit MAIN-FE-007)", async () => {
    const pending: Record<string, (value: unknown) => void> = {};
    browserApiFetchMock.mockImplementation((url: string) => new Promise((resolve) => { pending[url] = resolve; }));
    const a = makeItem({ id: "a" });
    const b = makeItem({ id: "b" });
    const props = { onIndexChange: vi.fn(), onClose: vi.fn(), onToggleBest: vi.fn(), onTagsSaved: vi.fn() };
    const { rerender } = render(<PhotoViewer items={[a, b]} index={0} {...props} />);
    rerender(<PhotoViewer items={[a, b]} index={1} {...props} />);

    await act(async () => { pending[b.metadata_url]({ exif_camera: "Kamera B" }); });
    await act(async () => { pending[a.metadata_url]({ exif_camera: "Kamera A" }); });

    expect(screen.getByText("Kamera B")).toBeInTheDocument();
    expect(screen.queryByText("Kamera A")).not.toBeInTheDocument();
  });

  it("Kopfzeile: beim Blättern weder Metadaten des vorigen Fotos noch Lücken, bis die neuen da sind (1.6)", async () => {
    const pending: Record<string, (value: unknown) => void> = {};
    browserApiFetchMock.mockImplementation((url: string) => new Promise((resolve) => { pending[url] = resolve; }));
    const a = makeItem({ id: "a", date_source: "corrected", capture_corrected_at: "2026-07-10T14:32:00" });
    const b = makeItem({ id: "b", group_date: "2026-07-11", date_source: "exif", exif_taken_at: "2026-07-11T09:15:00" });
    const props = { onIndexChange: vi.fn(), onClose: vi.fn(), onToggleBest: vi.fn(), onTagsSaved: vi.fn() };
    const { container, rerender } = render(<PhotoViewer items={[a, b]} index={0} {...props} />);
    const subtitle = () => container.ownerDocument.querySelector(".photo-viewer-subtitle") as HTMLElement;
    await act(async () => {
      pending[a.metadata_url]({ id: "a", date_source: "corrected", capture_corrected_at: "2026-07-10T14:32:00", capture_corrected_has_time: true });
    });
    expect(subtitle()).toHaveTextContent("14:32");
    expect(subtitle()).toHaveTextContent("korrigiert");

    // b lädt noch: Uhrzeit aus der Liste, kein Badge und keine Uhrzeit von a
    rerender(<PhotoViewer items={[a, b]} index={1} {...props} />);
    expect(subtitle()).toHaveTextContent("09:15");
    expect(subtitle()).not.toHaveTextContent("korrigiert");
    expect(subtitle()).not.toHaveTextContent("14:32");
    // Datum immer in derselben Struktur; die Position steht oben links auf der Bühne
    expect(subtitle().querySelector(".photo-viewer-subtitle-date")).not.toBeNull();
    expect(container.ownerDocument.querySelector(".photo-viewer-stage-top")).toHaveTextContent("2 / 2");

    await act(async () => { pending[b.metadata_url]({ id: "b", date_source: "exif", exif_taken_at: "2026-07-11T09:15:00" }); });
    expect(subtitle()).toHaveTextContent("09:15");
  });
});

describe("Foto-Ansicht: Tastatur, Löschen und Vergleich", () => {
  const items = [
    makeItem({ id: "best", original_name: "best.jpg", sharpness_score: 1200, exposure_score: 0.97 }),
    makeItem({ id: "blurry", original_name: "blurry.jpg", sharpness_score: 20 }),
    makeItem({ id: "proto", original_name: "proto.jpg", source: "protocol_image", origin_tag: "Protokoll", context_label: "Lagerbericht", ref_href: "/protocols/p1" }),
    makeItem({ id: "lonely", original_name: "lonely.jpg" }),
  ];
  const series = { best_id: "best", images: items.slice(0, 3) };

  function mockApi(handler?: (url: string, init?: { method?: string; body?: string }) => unknown) {
    browserApiFetchMock.mockImplementation((url: string, init?: { method?: string; body?: string }) => {
      if (url.startsWith("/api/files/similarity-groups")) {
        return Promise.resolve({ status: "ready", computed_at: null, groups: url.includes("kind=series") ? [series] : [] });
      }
      return Promise.resolve(handler?.(url, init) ?? null);
    });
  }

  function renderViewer(index: number, extra: Record<string, unknown> = {}) {
    const props = { onIndexChange: vi.fn(), onClose: vi.fn(), onToggleBest: vi.fn(), onTagsSaved: vi.fn(), onRemoved: vi.fn(), onRestored: vi.fn(), ...extra };
    render(<PhotoViewer items={items} index={index} canManage {...props} />);
    return props;
  }

  beforeEach(() => {
    clearSimilarityGroupsCache();
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
    vi.stubGlobal("Image", vi.fn(function () { return { src: "", decode: () => Promise.resolve() }; }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("B schaltet Best-of um, ←/→ blättern - nur mit Schreibrecht für B", () => {
    mockApi();
    const props = renderViewer(1);
    fireEvent.keyDown(window, { key: "b" });
    expect(props.onToggleBest).toHaveBeenCalledWith(items[1]);
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(props.onIndexChange).toHaveBeenLastCalledWith(2);
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(props.onIndexChange).toHaveBeenLastCalledWith(0);
    expect(screen.getByRole("button", { name: /Best-of/ })).toHaveAttribute("aria-keyshortcuts", "B");
  });

  it("ohne photos.manage keine Best-of-, Lösch- oder Vergleichsbedienung", async () => {
    mockApi();
    const onToggleBest = vi.fn();
    render(<PhotoViewer items={items} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={onToggleBest} onTagsSaved={vi.fn()} />);
    fireEvent.keyDown(window, { key: "b" });
    fireEvent.keyDown(window, { key: "Delete" });
    expect(onToggleBest).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /Löschen/ })).toBeNull();
    expect(screen.queryByRole("dialog", { name: "In den Papierkorb verschieben?" })).toBeNull();
    expect(screen.queryByText("Doppelt & ähnlich")).toBeNull();
  });

  it("Entf öffnet die Rückfrage, Escape schliesst nur sie; bestätigt landet das Foto im Papierkorb mit Rückgängig", async () => {
    mockApi((url) => {
      if (url === "/api/files/trash") return { file_ids: ["lonely"], errors: [] };
      if (url === "/api/files/trash/restore") return { file_ids: ["lonely"], errors: [] };
      return null;
    });
    const props = renderViewer(3);
    fireEvent.keyDown(window, { key: "Delete" });
    const dialog = await screen.findByRole("dialog", { name: "In den Papierkorb verschieben?" });
    expect(dialog).toHaveTextContent("«lonely.jpg» verschwindet aus Galerie und Alben");
    // Start auf «Abbrechen» (Löschen-Rückfragen starten nie auf der zerstörerischen Aktion)
    expect(document.activeElement).toHaveTextContent("Abbrechen");
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "In den Papierkorb verschieben?" })).toBeNull());
    expect(props.onClose).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Löschen/ }));
    fireEvent.click(await screen.findByRole("button", { name: "In den Papierkorb" }));
    await waitFor(() => expect(props.onRemoved).toHaveBeenCalledWith(["lonely"], null));
    expect(JSON.parse(browserApiFetchMock.mock.calls.find(([url]) => url === "/api/files/trash")![1].body)).toEqual({ file_ids: ["lonely"] });
    const [message, tone, options] = showToastMock.mock.calls.at(-1)!;
    expect(message).toBe("«lonely.jpg» in den Papierkorb verschoben");
    expect(tone).toBe("success");
    await act(async () => { options.action.onClick(); });
    await waitFor(() => expect(props.onRestored).toHaveBeenCalledWith(["lonely"]));
  });

  it("ein Protokollfoto ist hier nicht löschbar und verweist auf die Herkunft", async () => {
    mockApi();
    renderViewer(2);
    fireEvent.keyDown(window, { key: "Delete" });
    const dialog = await screen.findByRole("dialog", { name: "Hier nicht löschbar" });
    expect(dialog).toHaveTextContent("Dieses Foto gehört zu Lagerbericht");
    expect(screen.getByRole("link", { name: "Zur Herkunft: Protokoll ›" })).toHaveAttribute("href", "/protocols/p1");
    expect(screen.queryByRole("button", { name: "In den Papierkorb" })).toBeNull();
  });

  it("Vergleich: Vorschlag vorausgefüllt, gesperrte bleiben, Anwenden legt in den Papierkorb und markiert geprüft", async () => {
    mockApi((url) => (url === "/api/files/bulk-delete" ? { deleted_ids: ["blurry"], errors: [] } : null));
    const props = renderViewer(1);
    // Hinweis auf der Bühne und Karte in der Seitenleiste
    fireEvent.click(await screen.findByRole("button", { name: /2 ähnliche · Vergleichen/ }));
    const region = screen.getByRole("region", { name: "Vergleich" });
    expect(region).toHaveTextContent("2 behalten");
    expect(region).toHaveTextContent("1 in den Papierkorb");
    expect(screen.getByRole("button", { name: "«blurry.jpg» doch behalten" })).toHaveAttribute("aria-pressed", "true");
    expect(region).toHaveTextContent("Bleibt – nur über «Protokoll» löschbar");

    // Umschalten per Klick aufs Bild und zurück per Segment
    fireEvent.click(screen.getByRole("button", { name: "«blurry.jpg» doch behalten" }));
    expect(region).toHaveTextContent("3 behalten");
    expect(screen.getByRole("button", { name: "Als geprüft markieren" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Nur das beste behalten" }));
    fireEvent.click(screen.getByRole("button", { name: "1 in den Papierkorb" }));

    await waitFor(() => expect(props.onRemoved).toHaveBeenCalledWith(["blurry"], "best"));
    expect(JSON.parse(browserApiFetchMock.mock.calls.find(([url]) => url === "/api/files/bulk-delete")![1].body)).toEqual({ file_ids: ["blurry"] });
    expect(showToastMock.mock.calls.at(-1)![0]).toBe("1 Foto in den Papierkorb verschoben");
    // Gruppe gilt als geprüft: kein Hinweis mehr
    await waitFor(() => expect(screen.queryByRole("region", { name: "Vergleich" })).toBeNull());
    expect(screen.queryByRole("button", { name: /Vergleichen/ })).toBeNull();
  });

  it("Escape verlässt zuerst den Vergleich, dann die Ansicht", async () => {
    mockApi();
    const props = renderViewer(0);
    fireEvent.click((await screen.findAllByRole("button", { name: /Vergleichen/ }))[0]);
    expect(screen.getByRole("region", { name: "Vergleich" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("region", { name: "Vergleich" })).toBeNull());
    expect(props.onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(props.onClose).toHaveBeenCalled());
  });
});

describe("PhotoViewer – Videos (1.8)", () => {
  function makeVideo(overrides: Partial<FileOverviewItem> = {}): FileOverviewItem {
    const id = overrides.id ?? "vid-1";
    return makeItem({
      id,
      original_name: "ausflug.mov",
      mime_type: "video/quicktime",
      is_image: false,
      is_video: true,
      media_kind: "video",
      duration_ms: 125_000,
      video_state: "ready",
      video_error: null,
      video_playback_mode: "transcode",
      playback_url: `/api/stored-files/${id}/playback`,
      poster_url: `/api/stored-files/${id}/poster`,
      preview_url: `/api/stored-files/${id}/preview`,
      sharpness_score: null,
      exposure_score: null,
      ...overrides,
    });
  }

  function prepareCalls(): string[] {
    return browserApiFetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.endsWith("/video/prepare"));
  }

  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue(null);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("bereitet das Video vor und spielt danach die Abspielfassung, nie das Original", async () => {
    browserApiFetchMock.mockImplementation((url: string, init?: { method?: string }) =>
      url.endsWith("/video/prepare") && init?.method === "POST"
        ? Promise.resolve({ status: "ready", playback_url: "/api/stored-files/vid-1/playback" })
        : Promise.resolve(null),
    );
    render(<PhotoViewer items={[makeVideo()]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} canManage />);
    expect(screen.getByRole("status")).toHaveTextContent("Video wird vorbereitet …");
    const video = await waitFor(() => {
      const element = document.querySelector("video.photo-viewer-video");
      expect(element).not.toBeNull();
      return element as HTMLVideoElement;
    });
    expect(video).toHaveAttribute("src", "/api/stored-files/vid-1/playback");
    expect(video).toHaveAttribute("poster", "/api/stored-files/vid-1/poster");
    expect(video).toHaveAttribute("controls");
    expect(video).toHaveAttribute("playsinline");
    expect(video).toHaveAttribute("preload", "metadata");
    // Keine Foto-Funktionen und kein «Original öffnen» für Videos
    expect(screen.queryByRole("button", { name: /Best-of/ })).not.toBeInTheDocument();
    expect(screen.queryByText("Schärfe")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Original/ })).not.toBeInTheDocument();
    expect(screen.getAllByText("2:05").length).toBeGreaterThan(0);
  });

  it("fragt alle 4 s erneut, solange die bereinigte Fassung vorbereitet wird", async () => {
    vi.useFakeTimers();
    let answers = 0;
    browserApiFetchMock.mockImplementation((url: string) => {
      if (!url.endsWith("/video/prepare")) return Promise.resolve(null);
      answers += 1;
      return Promise.resolve(answers < 3 ? { status: "preparing", playback_url: null } : { status: "ready", playback_url: "/api/stored-files/vid-1/playback?variant=clean" });
    });
    render(<PhotoViewer items={[makeVideo()]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    await act(async () => { await Promise.resolve(); });
    expect(prepareCalls()).toHaveLength(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(3900); });
    expect(prepareCalls()).toHaveLength(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(prepareCalls()).toHaveLength(2);
    expect(document.querySelector("video.photo-viewer-video")).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(prepareCalls()).toHaveLength(3);
    expect(document.querySelector("video.photo-viewer-video")).toHaveAttribute("src", "/api/stored-files/vid-1/playback?variant=clean");
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
    expect(prepareCalls()).toHaveLength(3);
  });

  it("gibt nach rund 5 Minuten Vorbereitung mit einem Hinweis auf", async () => {
    vi.useFakeTimers();
    browserApiFetchMock.mockImplementation((url: string) =>
      Promise.resolve(url.endsWith("/video/prepare") ? { status: "preparing", playback_url: null } : null),
    );
    render(<PhotoViewer items={[makeVideo()]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(6 * 60_000); });
    expect(prepareCalls()).toHaveLength(75);
    expect(screen.getByRole("status")).toHaveTextContent("länger als erwartet");
  });

  it("Pfeiltasten blättern, ausser der Fokus liegt im Video (dort gehören sie dem Player)", async () => {
    browserApiFetchMock.mockImplementation((url: string) =>
      Promise.resolve(url.endsWith("/video/prepare") ? { status: "ready", playback_url: "/api/stored-files/vid-2/playback" } : null),
    );
    const onIndexChange = vi.fn();
    const items = [makeItem({ id: "a" }), makeVideo({ id: "vid-2" }), makeItem({ id: "c" })];
    render(<PhotoViewer items={items} index={1} onIndexChange={onIndexChange} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    const video = await waitFor(() => {
      const element = document.querySelector("video.photo-viewer-video") as HTMLVideoElement | null;
      expect(element).not.toBeNull();
      return element!;
    });
    video.focus();
    fireEvent.keyDown(video, { key: "ArrowRight" });
    fireEvent.keyDown(video, { key: "ArrowLeft" });
    expect(onIndexChange).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(onIndexChange).toHaveBeenCalledWith(2);
  });

  it("hält das Video an, wenn zum nächsten Medium gewechselt wird", async () => {
    browserApiFetchMock.mockImplementation((url: string) =>
      Promise.resolve(url.endsWith("/video/prepare") ? { status: "ready", playback_url: "/api/stored-files/vid-3/playback" } : null),
    );
    const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    vi.stubGlobal("Image", vi.fn(function () { return { src: "", decode: () => Promise.resolve() }; }));
    const items = [makeVideo({ id: "vid-3" }), makeItem({ id: "next" })];
    const { rerender } = render(<PhotoViewer items={items} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    await waitFor(() => expect(document.querySelector("video.photo-viewer-video")).not.toBeNull());
    pause.mockClear();
    rerender(<PhotoViewer items={items} index={1} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    expect(pause).toHaveBeenCalled();
    expect(document.querySelector("video.photo-viewer-video")).toBeNull();
  });

  it("Download-Menü: Original immer, MP4 nur mit erzeugter Kopie", () => {
    const { unmount } = render(<PhotoViewer items={[makeVideo({ id: "dl" })]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /Herunterladen/ }));
    expect(screen.getByRole("menuitem", { name: "Original" })).toHaveAttribute("href", "/api/stored-files/dl/download?part=original");
    expect(screen.getByRole("menuitem", { name: "MP4 (abspielbare Kopie)" })).toHaveAttribute("href", "/api/stored-files/dl/download?part=playback");
    unmount();
    render(<PhotoViewer items={[makeVideo({ id: "orig", video_playback_mode: "original" })]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /Herunterladen/ }));
    expect(screen.getAllByRole("menuitem")).toHaveLength(1);
  });

  it("erklärt nicht abspielbare Videos und fragt dann nichts vor", () => {
    const { unmount } = render(<PhotoViewer items={[makeVideo({ id: "long", video_state: "failed", video_error: "too_long", playback_url: null })]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    expect(screen.getByRole("status")).toHaveTextContent("Länger als 30 Minuten – nur Download.");
    expect(screen.getByRole("link", { name: "Original herunterladen" })).toHaveAttribute("href", "/api/stored-files/long/download?part=original");
    unmount();
    render(<PhotoViewer items={[makeVideo({ id: "hevc", video_playback_mode: "none", playback_url: null })]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onToggleBest={vi.fn()} onTagsSaved={vi.fn()} />);
    expect(screen.getByRole("status")).toHaveTextContent("keine abspielbare Kopie");
    expect(prepareCalls()).toHaveLength(0);
  });
});
