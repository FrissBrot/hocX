import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { FileOverviewItem } from "@/types/api";
import { IMAGE_RETRY_DELAYS_MS } from "@/lib/hooks/use-image-retry";
import { PhotoTile } from "./photo-tile";

const item = {
  id: "photo-1",
  original_name: "photo.jpg",
  thumbnail_url: "/api/stored-files/photo-1/thumbnail",
  content_url: "/api/stored-files/photo-1/content",
  width: 800,
  height: 600,
} as FileOverviewItem;

const observers: { callback: IntersectionObserverCallback; options?: IntersectionObserverInit }[] = [];
beforeEach(() => {
  observers.length = 0;
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) { observers.push({ callback, options }); }
    observe() {}
    disconnect() {}
  });
});
function intersect(index: number, visible: boolean) {
  act(() => observers[index].callback([{ isIntersecting: visible, intersectionRatio: visible ? 1 : 0 } as IntersectionObserverEntry], {} as IntersectionObserver));
}
afterEach(() => vi.unstubAllGlobals());

afterEach(() => vi.restoreAllMocks());

function renderTile() {
  render(<PhotoTile item={item} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  intersect(0, true);
  return screen.getByRole("img").parentElement;
}

it("reserves masonry rows from the photo height and updates them on resize", () => {
  let resize: ResizeObserverCallback = () => {};
  const disconnect = vi.fn();
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: ResizeObserverCallback) { resize = callback; }
    observe() {}
    disconnect = disconnect;
  });
  vi.spyOn(window, "getComputedStyle").mockReturnValue({ display: "grid", getPropertyValue: () => "12px" } as unknown as CSSStyleDeclaration);
  const bounds = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ height: 200 } as DOMRect);
  const { container, unmount } = render(<div className="photo-grid"><PhotoTile item={item} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} /></div>);
  const tile = container.querySelector(".photo-tile") as HTMLElement;
  expect(tile.style.gridRowEnd).toBe("span 212");
  bounds.mockReturnValue({ height: 150 } as DOMRect);
  act(() => resize([], {} as ResizeObserver));
  expect(tile.style.gridRowEnd).toBe("span 162");
  unmount();
  expect(disconnect).toHaveBeenCalledOnce();
});

it("reveals an image that finished loading before hydration without another load event", () => {
  vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(true);
  vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(480);
  expect(renderTile()).toHaveClass("photo-tile-preview-loaded");
});

it("keeps the placeholder while loading and reveals the image on load", () => {
  vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(false);
  const preview = renderTile();
  expect(preview).not.toHaveClass("photo-tile-preview-loaded");
  fireEvent.load(screen.getByRole("img"));
  expect(preview).toHaveClass("photo-tile-preview-loaded");
});

it("does not treat a failed image request as a successfully loaded image", () => {
  vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(true);
  vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(0);
  expect(renderTile()).not.toHaveClass("photo-tile-preview-loaded");
});

it("opens the photo on click when nothing is selected", () => {
  const onOpen = vi.fn();
  const onToggleSelect = vi.fn();
  render(<PhotoTile item={item} selected={false} selectionMode={false} onOpen={onOpen} onToggleSelect={onToggleSelect} />);
  fireEvent.click(screen.getByRole("img").parentElement!);
  expect(onOpen).toHaveBeenCalledTimes(1);
  expect(onToggleSelect).not.toHaveBeenCalled();
});

it("toggles selection on click instead of opening once a selection is active", () => {
  const onOpen = vi.fn();
  const onToggleSelect = vi.fn();
  render(<PhotoTile item={item} selected={false} selectionMode={true} onOpen={onOpen} onToggleSelect={onToggleSelect} />);
  fireEvent.click(screen.getByRole("img").parentElement!);
  expect(onToggleSelect).toHaveBeenCalledTimes(1);
  expect(onOpen).not.toHaveBeenCalled();
});

it("starts requests only for visible tiles, preserving offscreen placeholders until scrolling", () => {
  render(<>
    <PhotoTile item={item} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />
    <PhotoTile item={{ ...item, id: "photo-2", thumbnail_url: "/second.jpg" }} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />
  </>);
  const images = screen.getAllByRole("img");
  expect(images[0]).not.toHaveAttribute("src");
  expect(images[1]).not.toHaveAttribute("src");
  expect(observers[0].options).toEqual({ rootMargin: "0px", threshold: 0 });
  intersect(0, false);
  expect(images[0]).not.toHaveAttribute("src");
  intersect(0, true);
  expect(images[0]).toHaveAttribute("src", expect.stringContaining("/thumbnail"));
  expect(images[1]).not.toHaveAttribute("src");
  fireEvent.load(images[0]);
  expect(images[0].parentElement).toHaveClass("photo-tile-preview-loaded");
  expect(images[1].parentElement).not.toHaveClass("photo-tile-preview-loaded");
  intersect(1, true);
  expect(images[1]).toHaveAttribute("src", expect.stringContaining("/second.jpg"));
});

// --- Live Photo: der Clip spielt beim Hovern über dem Standbild ---

const liveItem = { ...item, live_video_url: "/api/stored-files/clip-1/content" } as FileOverviewItem;

function renderLiveTile() {
  const { container } = render(<PhotoTile item={liveItem} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  return { tile: container.querySelector(".photo-tile") as HTMLElement, video: () => container.querySelector("video") };
}

function stubMedia() {
  const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  return { play, pause };
}

it("shows no LIVE badge and loads no video for an ordinary photo", () => {
  vi.useFakeTimers();
  const { container } = render(<PhotoTile item={item} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  fireEvent.mouseEnter(container.querySelector(".photo-tile")!);
  act(() => { vi.advanceTimersByTime(1000); });
  expect(screen.queryByText("LIVE")).not.toBeInTheDocument();
  expect(container.querySelector("video")).toBeNull();
  vi.useRealTimers();
});

it("marks a Live Photo but does not load its clip until it is hovered", () => {
  vi.useFakeTimers();
  const { video } = renderLiveTile();
  expect(screen.getByText("LIVE")).toBeInTheDocument();
  act(() => { vi.advanceTimersByTime(1000); });
  expect(video()).toBeNull();
  vi.useRealTimers();
});

it("plays the clip while hovered and stops and rewinds it on leave", () => {
  vi.useFakeTimers();
  const { play, pause } = stubMedia();
  const { tile, video } = renderLiveTile();

  fireEvent.mouseEnter(tile);
  expect(video()).toBeNull(); // erst nach kurzer Verzögerung, damit Überstreichen nichts lädt
  act(() => { vi.advanceTimersByTime(200); });
  expect(video()).toHaveAttribute("src", "/api/stored-files/clip-1/content");
  expect(video()).toHaveProperty("muted", true);
  expect(play).toHaveBeenCalled();
  expect(video()).not.toHaveClass("photo-tile-live-video-playing"); // Standbild bleibt bis zum ersten Videobild

  fireEvent.playing(video()!);
  expect(video()).toHaveClass("photo-tile-live-video-playing");

  fireEvent.mouseLeave(tile);
  expect(pause).toHaveBeenCalled();
  expect(video()).not.toHaveClass("photo-tile-live-video-playing");
  vi.useRealTimers();
});

it("does not request the clip when the pointer only passes over the tile", () => {
  vi.useFakeTimers();
  stubMedia();
  const { tile, video } = renderLiveTile();
  fireEvent.mouseEnter(tile);
  act(() => { vi.advanceTimersByTime(50); });
  fireEvent.mouseLeave(tile);
  act(() => { vi.advanceTimersByTime(1000); });
  expect(video()).toBeNull();
  vi.useRealTimers();
});

it("never plays the clip when the user prefers reduced motion", () => {
  vi.useFakeTimers();
  const { play } = stubMedia();
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("prefers-reduced-motion"), addEventListener() {}, removeEventListener() {} }));
  const { tile } = renderLiveTile();
  fireEvent.mouseEnter(tile);
  act(() => { vi.advanceTimersByTime(200); });
  expect(play).not.toHaveBeenCalled();
  vi.useRealTimers();
});

it("falls back to the still photo when the clip cannot be loaded", () => {
  vi.useFakeTimers();
  stubMedia();
  const { tile, video } = renderLiveTile();
  fireEvent.mouseEnter(tile);
  act(() => { vi.advanceTimersByTime(200); });
  fireEvent.error(video()!);
  expect(video()).toBeNull();
  expect(screen.getByRole("img")).toBeInTheDocument();
  vi.useRealTimers();
});


it("shows a scanning badge for a pending photo and a hint instead of a broken image when the preview fails", () => {
  render(<PhotoTile item={{ ...item, scan_status: "pending" } as FileOverviewItem} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  intersect(0, true);
  expect(screen.getByText("Wird geprüft")).toBeTruthy();
  fireEvent.error(screen.getByRole("img"));
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.getByText(/Virenprüfung läuft/)).toBeTruthy();
});

it("never requests the preview of a blocked photo and labels it", () => {
  render(<PhotoTile item={{ ...item, scan_status: "error" } as FileOverviewItem} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.getByText("Gesperrt")).toBeTruthy();
});

it("names the photo in the selection checkbox label", () => {
  render(<PhotoTile item={item} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  expect(screen.getByRole("checkbox", { name: "photo.jpg auswählen" })).toBeTruthy();
});

// --- Bug 1.6: ein einzelner Fehlschlag (503 «Vorschau wird erzeugt», 429, Abbruch) liess die Kachel
// bis zum erneuten Mounten auf «Vorschau nicht verfügbar» stehen ---

function renderVisibleTile() {
  const view = render(<PhotoTile item={item} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  intersect(0, true);
  return view;
}

/** Neue URL je Versuch: der IntersectionObserver der Kachel fordert sie an, solange sie sichtbar ist. */
function intersectLatest() {
  intersect(observers.length - 1, true);
}

it("reloads the preview after a failed request without scrolling and never shows the placeholder meanwhile", () => {
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(0.5);
  vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(false);
  const { container } = renderVisibleTile();
  expect(screen.getByRole("img")).toHaveAttribute("src", "/api/stored-files/photo-1/thumbnail");
  fireEvent.error(screen.getByRole("img"));
  expect(screen.queryByText("Vorschau nicht verfügbar")).toBeNull();
  act(() => { vi.advanceTimersByTime(IMAGE_RETRY_DELAYS_MS[0]); });
  intersectLatest();
  expect(screen.getByRole("img")).toHaveAttribute("src", "/api/stored-files/photo-1/thumbnail?retry=1");
  fireEvent.load(screen.getByRole("img"));
  expect(container.querySelector(".photo-tile-preview-loaded")).not.toBeNull();
  expect(screen.queryByText("Vorschau nicht verfügbar")).toBeNull();
  vi.useRealTimers();
});

it("shows the placeholder only after every retry failed", () => {
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(0.5);
  renderVisibleTile();
  for (const delay of IMAGE_RETRY_DELAYS_MS) {
    fireEvent.error(screen.getByRole("img"));
    expect(screen.queryByText("Vorschau nicht verfügbar")).toBeNull();
    act(() => { vi.advanceTimersByTime(delay); });
    intersectLatest();
  }
  expect(screen.getByRole("img")).toHaveAttribute("src", expect.stringContaining(`retry=${IMAGE_RETRY_DELAYS_MS.length}`));
  fireEvent.error(screen.getByRole("img"));
  expect(screen.getByText("Vorschau nicht verfügbar")).toBeTruthy();
  expect(screen.queryByRole("img")).toBeNull();
  vi.useRealTimers();
});

it("does not request a retry while the tile is out of view", () => {
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(0.5);
  renderVisibleTile();
  fireEvent.error(screen.getByRole("img"));
  act(() => { vi.advanceTimersByTime(IMAGE_RETRY_DELAYS_MS[0]); });
  intersect(observers.length - 1, false);
  expect(screen.getByRole("img")).not.toHaveAttribute("src", expect.stringContaining("retry=1"));
  intersectLatest();
  expect(screen.getByRole("img")).toHaveAttribute("src", expect.stringContaining("retry=1"));
  vi.useRealTimers();
});

it("cancels a scheduled retry on unmount", () => {
  vi.useFakeTimers();
  const { unmount } = renderVisibleTile();
  fireEvent.error(screen.getByRole("img"));
  expect(vi.getTimerCount()).toBe(1);
  unmount();
  expect(vi.getTimerCount()).toBe(0);
  vi.useRealTimers();
});

// --- Videos (1.8): Poster, Play-Symbol, Dauer, Zustände und stumme Vorschau ---

const videoItem = {
  id: "video-1",
  original_name: "ausflug.mp4",
  thumbnail_url: "/api/stored-files/video-1/thumbnail",
  content_url: "/api/stored-files/video-1/content",
  width: 1920,
  height: 1080,
  is_image: false,
  is_video: true,
  media_kind: "video",
  duration_ms: 83_000,
  video_state: "ready",
  video_error: null,
  video_playback_mode: "transcode",
  playback_url: "/api/stored-files/video-1/playback",
  poster_url: "/api/stored-files/video-1/poster",
  preview_url: "/api/stored-files/video-1/preview",
  live_video_url: null,
  is_best: true,
  scan_status: "clean",
} as FileOverviewItem;

function renderVideoTile(overrides: Partial<FileOverviewItem> = {}) {
  const { container } = render(<PhotoTile item={{ ...videoItem, ...overrides }} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  // Ohne Poster wird gar nichts beobachtet/angefragt.
  if (observers.length > 0) intersect(0, true);
  return { tile: container.querySelector(".photo-tile") as HTMLElement, container };
}

it("shows a video with its poster, play symbol and duration, without photo badges", () => {
  const { container } = renderVideoTile();
  expect(screen.getByRole("img")).toHaveAttribute("src", "/api/stored-files/video-1/thumbnail");
  expect(container.querySelector(".photo-tile-video-play")).not.toBeNull();
  expect(screen.getByText("1:23")).toHaveClass("photo-tile-badge-duration");
  expect(screen.getByRole("button", { name: "Video ausflug.mp4 öffnen, Dauer 1:23" })).toBeInTheDocument();
  // «Beste» gibt es nur für Fotos, auch wenn das Backend is_best mitliefert.
  expect(screen.queryByLabelText("★ Best-of")).not.toBeInTheDocument();
});

it("never loads the video original as an image when there is no poster yet", () => {
  const { container } = renderVideoTile({ thumbnail_url: null, video_state: "processing", playback_url: null });
  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByText("Wird verarbeitet")).toBeInTheDocument();
  expect(screen.getByText(/Video wird verarbeitet/)).toBeInTheDocument();
});

it("marks videos that cannot be played or are download only", () => {
  const { unmount } = render(<PhotoTile item={{ ...videoItem, video_state: "failed", video_error: "unreadable", playback_url: null }} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  expect(screen.getByText("Nicht abspielbar")).toBeInTheDocument();
  unmount();
  render(<PhotoTile item={{ ...videoItem, video_state: "failed", video_error: "too_long", playback_url: null }} selected={false} selectionMode={false} onOpen={vi.fn()} onToggleSelect={vi.fn()} />);
  expect(screen.getByText("Nur Download")).toBeInTheDocument();
});

it("shows a blocked video as blocked, without poster or preview", () => {
  vi.useFakeTimers();
  const { tile, container } = renderVideoTile({ video_state: "blocked" });
  expect(screen.getByText("Gesperrt")).toBeInTheDocument();
  expect(container.querySelector("img")).toBeNull();
  fireEvent.mouseEnter(tile);
  act(() => { vi.advanceTimersByTime(500); });
  expect(container.querySelector("video")).toBeNull();
  vi.useRealTimers();
});

it("plays the muted preview on hover and on keyboard focus", () => {
  vi.useFakeTimers();
  const { play, pause } = stubMedia();
  const { tile, container } = renderVideoTile();
  expect(container.querySelector("video")).toBeNull();
  act(() => screen.getByRole("button", { name: /Video ausflug\.mp4 öffnen/ }).focus());
  act(() => { vi.advanceTimersByTime(200); });
  const preview = container.querySelector("video")!;
  expect(preview).toHaveAttribute("src", "/api/stored-files/video-1/preview");
  expect(preview).toHaveProperty("muted", true);
  expect(preview).toHaveAttribute("playsinline");
  expect(preview).toHaveAttribute("loop");
  expect(play).toHaveBeenCalled();
  act(() => screen.getByRole("button", { name: /Video ausflug\.mp4 öffnen/ }).blur());
  expect(pause).toHaveBeenCalled();
  fireEvent.mouseEnter(tile);
  act(() => { vi.advanceTimersByTime(200); });
  expect(play).toHaveBeenCalledTimes(2);
  vi.useRealTimers();
});

it("has no hover preview when the club switched playback copies off", () => {
  vi.useFakeTimers();
  stubMedia();
  const { tile, container } = renderVideoTile({ preview_url: null });
  fireEvent.mouseEnter(tile);
  act(() => { vi.advanceTimersByTime(500); });
  expect(container.querySelector("video")).toBeNull();
  vi.useRealTimers();
});
