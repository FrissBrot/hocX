import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getTabbables } from "@/lib/a11y/focus";
import type { FileOverviewItem } from "@/types/api";

const browserApiFetchMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn().mockResolvedValue(true) }));

import { PhotoViewer } from "./photo-viewer";
import { clearSimilarityGroupsCache } from "./use-similarity-groups";

function makeItem(overrides: Partial<FileOverviewItem> = {}): FileOverviewItem {
  const id = overrides.id ?? "p1";
  return {
    id, original_name: "IMG_4821.jpg", mime_type: "image/jpeg", file_size_bytes: 4_800_000, created_at: "2026-07-10T08:02:00Z",
    source: "gallery_upload", is_image: true, content_url: `/api/stored-files/${id}/content`, thumbnail_url: `/api/stored-files/${id}/thumbnail`,
    tags_url: `/api/stored-files/${id}/tags`, metadata_url: `/api/stored-files/${id}/metadata`, ref_label: "", ref_date: null, ref_end_date: null,
    ref_href: null, tags: ["Sommerlager"], origin_tag: "Direkt hochgeladen", sharpness_score: 1200, exposure_score: 0.97, face_quality_score: null,
    face_analyzed_at: null, width: 6000, height: 4000, group_date: "2026-07-12", context_label: null, live_video_url: null, albums: [], is_best: false,
    ...overrides,
  };
}

type Init = { method?: string; body?: string };

function mockApi(extra: (url: string, init?: Init) => unknown = () => null) {
  browserApiFetchMock.mockImplementation((url: string, init?: Init) => {
    if (url.startsWith("/api/files/similarity-groups")) return Promise.resolve({ status: "ready", computed_at: null, groups: [] });
    if (url.endsWith("/metadata")) return Promise.resolve({ id: "p1", exif_taken_at: "2026-07-12T16:27:00", exif_camera: "Canon EOS R6", date_source: "exif", can_edit_capture_date: true });
    if (url.endsWith("/keywords") && !init?.method) return Promise.resolve({ keywords: ["Floss"], can_edit: true });
    return Promise.resolve(extra(url, init) ?? null);
  });
}

function renderViewer(extra: Record<string, unknown> = {}, item = makeItem()) {
  const props = { onIndexChange: vi.fn(), onClose: vi.fn(), onToggleBest: vi.fn(), onTagsSaved: vi.fn(), canManage: true, canShare: true, ...extra };
  render(<PhotoViewer items={[item]} index={0} {...props} />);
  return props;
}

function toolNames(): string[] {
  const toolbar = screen.getByRole("toolbar", { name: "Aktionen" });
  return Array.from(toolbar.querySelectorAll<HTMLElement>("button, a")).map((element) => element.getAttribute("aria-label") ?? "");
}

describe("Foto-Ansicht: Kopf und Werkzeugleiste (Design Ablage Aktionen)", () => {
  beforeEach(() => {
    clearSimilarityGroupsCache();
    browserApiFetchMock.mockReset();
    vi.stubGlobal("Image", vi.fn(function () { return { src: "", decode: () => Promise.resolve() }; }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("Kopf: Dateiname, Aufnahmedatum klein und Schliessen", async () => {
    mockApi();
    const props = renderViewer();
    const header = document.querySelector(".photo-viewer-header") as HTMLElement;
    expect(header).toHaveTextContent("IMG_4821.jpg");
    await waitFor(() => expect(header.querySelector(".photo-viewer-subtitle")).toHaveTextContent("16:27"));
    const close = within(header).getByRole("button", { name: "Schliessen" });
    expect(close).toHaveAttribute("title", "Schliessen (Esc)");
    fireEvent.click(close);
    await waitFor(() => expect(props.onClose).toHaveBeenCalled());
  });

  it("Symbolknöpfe mit Namen und Tooltip, Papierkorb zuletzt (rechts abgesetzt)", () => {
    mockApi();
    renderViewer();
    // «Original laden» erscheint, solange die Ansichtsstufe statt des Originals gezeigt wird
    expect(toolNames()).toEqual(["Best-of", "Herunterladen", "Teilen", "Original laden", "Original öffnen", "Löschen"]);
    const toolbar = screen.getByRole("toolbar", { name: "Aktionen" });
    for (const element of Array.from(toolbar.querySelectorAll<HTMLElement>("button, a"))) {
      expect(element.getAttribute("title"), element.getAttribute("aria-label") ?? "").toBeTruthy();
    }
    const best = within(toolbar).getByRole("button", { name: "Best-of" });
    expect(best).toHaveAttribute("aria-pressed", "false");
    expect(best).toHaveAttribute("aria-keyshortcuts", "B");
    expect(best).toHaveAttribute("title", "Best-of umschalten (B)");
    const trash = within(toolbar).getByRole("button", { name: "Löschen" });
    expect(trash).toHaveClass("photo-viewer-tool-danger");
    expect(trash).toHaveAttribute("title", "In den Papierkorb (Entf)");
    expect(within(toolbar).getByRole("link", { name: "Herunterladen" })).toHaveAttribute("href", "/api/stored-files/p1/download?part=image");
    expect(within(toolbar).getByRole("link", { name: "Original öffnen" })).toHaveAttribute("target", "_blank");
  });

  it("Best-of im Best-of: gedrückt und anders beschriftet", () => {
    mockApi();
    renderViewer({}, makeItem({ is_best: true }));
    expect(screen.getByRole("button", { name: "Im Best-of" })).toHaveAttribute("aria-pressed", "true");
  });

  it("ohne photos.manage und Teilen: nur Herunterladen und Original öffnen", () => {
    mockApi();
    renderViewer({ canManage: false, canShare: false });
    expect(toolNames()).toEqual(["Herunterladen", "Original laden", "Original öffnen"]);
  });

  it("Teilen öffnet das Popover am Knopf, Escape schliesst es und gibt den Fokus zurück", async () => {
    mockApi();
    const props = renderViewer();
    const share = screen.getByRole("button", { name: "Teilen" });
    share.focus();
    fireEvent.click(share);
    expect(share).toHaveAttribute("aria-expanded", "true");
    const dialog = await screen.findByRole("dialog", { name: "Freigabelink für dieses Foto" });
    fireEvent.keyDown(document.activeElement ?? dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Freigabelink für dieses Foto" })).toBeNull());
    expect(share).toHaveAttribute("aria-expanded", "false");
    await waitFor(() => expect(document.activeElement).toBe(share));
    expect(props.onClose).not.toHaveBeenCalled();
  });

  it("Tastatur: Kopf, Werkzeugleiste und Seitenleiste sind in logischer Reihenfolge Tab-Halte", async () => {
    mockApi();
    renderViewer();
    await screen.findByRole("button", { name: "Aufnahmedatum ändern" });
    const tabbables = getTabbables(document.querySelector(".photo-viewer") as HTMLElement);
    const names = tabbables.map((element) => element.getAttribute("aria-label") || element.textContent?.trim() || element.tagName);
    const order = ["Schliessen", "Best-of", "Herunterladen", "Teilen", "Original laden", "Original öffnen", "Löschen", "Aufnahmedatum ändern", "Ort setzen"];
    const positions = order.map((name) => names.indexOf(name));
    expect(positions.every((position) => position >= 0), names.join(" | ")).toBe(true);
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
    // Werkzeugleiste: jeder Knopf ein Tab-Halt (wie die Editor-Werkzeugleiste), kein tabindex=-1
    for (const element of Array.from(screen.getByRole("toolbar").querySelectorAll("button, a"))) {
      expect(element).not.toHaveAttribute("tabindex", "-1");
    }
  });

  it("Pfeile, Pos1/Ende wandern in der Werkzeugleiste; ausserhalb wirken B, Entf und Pfeile wie bisher", async () => {
    mockApi();
    const items = [makeItem({ id: "a" }), makeItem({ id: "b" }), makeItem({ id: "c" })];
    const props = { onIndexChange: vi.fn(), onClose: vi.fn(), onToggleBest: vi.fn(), onTagsSaved: vi.fn() };
    render(<PhotoViewer items={items} index={1} canManage {...props} />);
    const toolbar = screen.getByRole("toolbar", { name: "Aktionen" });
    const best = within(toolbar).getByRole("button", { name: "Best-of" });
    best.focus();
    fireEvent.keyDown(best, { key: "ArrowRight" });
    expect(document.activeElement).toBe(within(toolbar).getByRole("link", { name: "Herunterladen" }));
    fireEvent.keyDown(document.activeElement!, { key: "End" });
    expect(document.activeElement).toBe(within(toolbar).getByRole("button", { name: "Löschen" }));
    fireEvent.keyDown(document.activeElement!, { key: "Home" });
    expect(document.activeElement).toBe(best);
    expect(props.onIndexChange).not.toHaveBeenCalled();

    // Fokus auf dem Schliessen-Knopf im Kopf (keine Werkzeugleiste): Kürzel wie bisher
    const close = screen.getByRole("button", { name: "Schliessen" });
    close.focus();
    fireEvent.keyDown(close, { key: "b" });
    expect(props.onToggleBest).toHaveBeenCalledWith(items[1]);
    fireEvent.keyDown(close, { key: "ArrowRight" });
    expect(props.onIndexChange).toHaveBeenLastCalledWith(2);
    fireEvent.keyDown(close, { key: "Delete" });
    expect(await screen.findByRole("dialog", { name: "In den Papierkorb verschieben?" })).toBeInTheDocument();
    expect(within(toolbar).getByRole("button", { name: "Löschen" })).toHaveAttribute("aria-expanded", "true");
  });
});

describe("Foto-Ansicht: Seitenleiste (Design Ablage Aktionen)", () => {
  beforeEach(() => {
    clearSimilarityGroupsCache();
    browserApiFetchMock.mockReset();
    vi.stubGlobal("Image", vi.fn(function () { return { src: "", decode: () => Promise.resolve() }; }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("Suchbegriffe sind eingeklappt, mit Anzahl, und lassen sich per Knopf aufklappen", async () => {
    mockApi();
    renderViewer();
    const toggle = await screen.findByRole("button", { name: "Suchbegriffe (nur für die Suche) · 1" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    const region = document.getElementById(toggle.getAttribute("aria-controls")!)!;
    expect(region).toHaveAttribute("hidden");
    expect(getTabbables(region)).toHaveLength(0);
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveTextContent("Suchbegriffe ausblenden");
    expect(region).not.toHaveAttribute("hidden");
    expect(within(region).getByRole("textbox", { name: "Suchbegriffe" })).toBeInTheDocument();
    expect(within(region).getByText("Floss")).toBeInTheDocument();
  });

  it("Tags speichern wie bisher automatisch (verzögert) über die Tag-URL", async () => {
    mockApi((url, init) => (url.endsWith("/tags") && init?.method === "PATCH" ? JSON.parse(init.body ?? "{}").tags : null));
    const props = renderViewer();
    const input = screen.getAllByRole("textbox")[0];
    fireEvent.change(input, { target: { value: "Wald" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(props.onTagsSaved).toHaveBeenCalledWith("p1", ["Sommerlager", "Wald"]), { timeout: 3000 });
  });

  it("Alben als Zeile mit «+ Zu Album», leer «In keinem Album.»", () => {
    mockApi((url) => (url === "/api/files/albums" ? [] : null));
    renderViewer();
    const section = screen.getByRole("heading", { name: "Alben" }).closest("section")!;
    expect(within(section).getByText("In keinem Album.")).toBeInTheDocument();
    expect(within(section).getByText("+ Zu Album")).toBeInTheDocument();
  });

  it("«Doppelt & ähnlich» nur, wenn es ähnliche Aufnahmen gibt", () => {
    mockApi();
    renderViewer();
    expect(screen.queryByRole("heading", { name: "Doppelt & ähnlich" })).toBeNull();
    expect(screen.queryByText("Keine Duplikate oder ähnlichen Aufnahmen gefunden.")).toBeNull();
  });

  it("Details und Analyse sind zugeklappt, mit Kurzfassung im Titel", async () => {
    mockApi();
    renderViewer();
    const details = screen.getByRole("heading", { name: "Details" }).closest("details")!;
    const analysis = screen.getByRole("heading", { name: "Analyse" }).closest("details")!;
    expect(details).not.toHaveAttribute("open");
    expect(analysis).not.toHaveAttribute("open");
    await waitFor(() => expect(details.querySelector("summary")).toHaveTextContent("Canon EOS R6 · 4.6 MB"));
    expect(analysis.querySelector("summary")).toHaveTextContent("Scharf · Gut");
    // Inhalt bleibt erreichbar (aufklappen per Klick/Enter auf summary)
    expect(within(details).getByText("Bildmasse")).toBeInTheDocument();
    expect(within(analysis).getByText(/^Scharf · \d+\/100$/)).toBeInTheDocument();
  });
});
