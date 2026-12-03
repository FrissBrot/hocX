import { readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const browserApiUploadMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
  browserApiUpload: (...args: unknown[]) => browserApiUploadMock(...args),
}));

import { GalleryUploadModal } from "./gallery-upload-modal";
import { GalleryTransferStoreProvider } from "@/components/uploads/background-upload-provider";
import { createGalleryTransferStore } from "@/lib/uploads/gallery-transfer-store";

function fixture(name: string, as = name): File {
  const bytes = readFileSync(join(__dirname, "../../lib/image-analysis/__fixtures__", name));
  return new File([new Uint8Array(bytes)], as, { type: name.endsWith(".jpg") ? "image/jpeg" : "" });
}

type PrecheckBody = { estimated_taken_on: string | null; upload_job_id?: string; files: { client_id: string; sha256: string; metadata: unknown }[] };

function precheckBodies(): PrecheckBody[] {
  return browserApiFetchMock.mock.calls
    .filter(([url]) => url === "/api/files/upload-precheck")
    .map(([, init]) => JSON.parse((init as { body: string }).body));
}

function uploadedNames(): string[][] {
  return browserApiUploadMock.mock.calls.map(([, body]) => (body as FormData).getAll("files").map((file) => (file as File).name));
}

function renderModal(files: File[], extra: Partial<Parameters<typeof GalleryUploadModal>[0]> = {}) {
  const onClose = vi.fn();
  const onQueued = vi.fn();
  // Übertragung läuft im globalen Store (1.12); seine Rückmeldungen ersetzen die früheren Props.
  const onSessionEnd = vi.fn();
  const onSessionComplete = vi.fn();
  onSessionEnd.mockImplementation((session) => onSessionComplete(session));
  const store = createGalleryTransferStore({ onQueued, onSessionEnd });
  render(
    <GalleryTransferStoreProvider store={store}>
      <GalleryUploadModal initialFiles={files} onClose={onClose} {...extra} />
    </GalleryTransferStoreProvider>,
  );
  return { onClose, onQueued, onSessionComplete, onSessionEnd, store };
}

function mockPrecheck(status: (clientId: string, sha: string) => string, applied: string[] = []) {
  browserApiFetchMock.mockImplementation((url: string, init?: { body?: string }) => {
    if (url === "/api/files/upload-precheck") {
      const body = JSON.parse(init?.body ?? "{}") as PrecheckBody;
      return Promise.resolve({
        results: body.files.map((file) => ({
          client_id: file.client_id,
          status: status(file.client_id, file.sha256),
          file_id: "existing",
          applied: status(file.client_id, file.sha256) === "metadata_updated" ? applied : [],
          conflicts: [],
        })),
      });
    }
    return Promise.resolve([]);
  });
}

describe("GalleryUploadModal – Analyse, Schätzdatum und Vorab-Abgleich", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiUploadMock.mockReset();
    browserApiFetchMock.mockResolvedValue([]);
    browserApiUploadMock.mockImplementation(() => Promise.resolve({ id: `job-${browserApiUploadMock.mock.calls.length}`, status: "queued" }));
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("zeigt den Hinweis nur für Bilder ohne Aufnahmedatum und bietet das Schätzdatum an", async () => {
    renderModal([fixture("full.jpg", "mit.jpg"), fixture("plain.jpg", "ohne-1.jpg"), fixture("plain.jpg", "ohne-2.jpg")]);
    expect(await screen.findByText(/Für 2 Bilder wurde kein Aufnahmedatum gefunden/)).toBeInTheDocument();
    expect(screen.getByText("Geschätztes Aufnahmedatum für Bilder ohne Aufnahmedatum")).toBeInTheDocument();
    expect(screen.getAllByText("Bereit · kein Aufnahmedatum gefunden")).toHaveLength(2);
  });

  it("zeigt keinen Hinweis, wenn alle Bilder ein Aufnahmedatum haben", async () => {
    renderModal([fixture("full.jpg", "a.jpg")]);
    await waitFor(() => expect(screen.queryByText("Bilder werden geprüft…", { exact: false })).not.toBeInTheDocument());
    expect(screen.queryByText("Geschätztes Aufnahmedatum für Bilder ohne Aufnahmedatum")).not.toBeInTheDocument();
  });

  it("behandelt nicht prüfbare Bilder nicht als Bilder ohne Datum", async () => {
    renderModal([new File([new TextEncoder().encode("kein bekanntes Format")], "seltsam.jpg")]);
    expect(await screen.findByText(/1 Bild konnte im Browser nicht geprüft werden/)).toBeInTheDocument();
    expect(screen.queryByText(/wurde kein Aufnahmedatum gefunden/)).not.toBeInTheDocument();
  });

  it("überträgt vorhandene Bilder nicht und sendet Schätzdatum samt Metadaten mit", async () => {
    const known = fixture("plain.jpg", "schon-da.jpg");
    mockPrecheck((clientId) => (clientId === "0" ? "metadata_updated" : "upload_required"), ["estimated_taken_on"]);
    const { onClose, onSessionComplete, onQueued } = renderModal([known, fixture("full.jpg", "neu.jpg")]);
    await screen.findByText(/Für 1 Bild wurde kein Aufnahmedatum gefunden/);

    const input = document.querySelector(".gallery-upload-estimate input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "01.08.1998" } });
    fireEvent.blur(input);
    fireEvent.click(screen.getByRole("button", { name: "2 Bilder hochladen" }));

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const [body] = precheckBodies();
    expect(body.estimated_taken_on).toBe("1998-08-01");
    expect(body.files).toHaveLength(2);
    expect(uploadedNames()).toEqual([["neu.jpg"]]);
    const form = browserApiUploadMock.mock.calls[0][1] as FormData;
    expect(form.get("estimated_taken_on")).toBe("1998-08-01");
    // JPEG: der Server liest die Datei selbst - keine Browser-Hinweise (GPS) im Auftrag (IMGMETA-004).
    expect(form.get("file_metadata")).toBeNull();
    expect(onQueued).toHaveBeenCalledTimes(1);
    expect(onSessionComplete).toHaveBeenCalledWith({
      jobIds: ["job-1"],
      precheckResults: [{ name: "schon-da.jpg", status: "metadata_updated", file_id: "existing", applied: ["estimated_taken_on"], conflicts: [] }],
      uploadJobId: null,
    });
  });

  it("fasst Vorab-Abgleich und alle Pakete in einem Upload-Vorgang zusammen und schliesst ihn ab", async () => {
    mockPrecheck((clientId) => (clientId === "0" ? "already_exists" : "upload_required"));
    const fallback = browserApiFetchMock.getMockImplementation()!;
    browserApiFetchMock.mockImplementation((url: string, init?: { body?: string }) =>
      url === "/api/upload-jobs" ? Promise.resolve({ id: "uj-1" }) : fallback(url, init),
    );
    const { onClose, onSessionComplete } = renderModal([fixture("full.jpg", "da.jpg"), fixture("plain.jpg", "neu.jpg")]);
    await waitFor(() => expect(screen.queryByText("Bilder werden geprüft…", { exact: false })).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "2 Bilder hochladen" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const opened = browserApiFetchMock.mock.calls.find(([url]) => url === "/api/upload-jobs");
    expect(JSON.parse(opened![1].body).channel).toBe("gallery");
    expect(precheckBodies()[0].upload_job_id).toBe("uj-1");
    expect((browserApiUploadMock.mock.calls[0][1] as FormData).get("upload_job_id")).toBe("uj-1");
    expect(onSessionComplete.mock.calls[0][0].uploadJobId).toBe("uj-1");
    await waitFor(() => expect(browserApiFetchMock.mock.calls.some(([url]) => url === "/api/upload-jobs/uj-1/complete")).toBe(true));
  });

  it("sendet Browser-Hinweise nur für HEIC-Dateien mit (IMGMETA-004)", async () => {
    mockPrecheck(() => "upload_required");
    const { onClose } = renderModal([fixture("full.heic", "IMG_1.HEIC"), fixture("full.jpg", "neu.jpg")]);
    await waitFor(() => expect(screen.queryByText("Bilder werden geprüft…", { exact: false })).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "2 Bilder hochladen" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const form = browserApiUploadMock.mock.calls[0][1] as FormData;
    const hints = JSON.parse(String(form.get("file_metadata")));
    expect(hints).toHaveLength(1);
    expect(hints[0].metadata.taken_at).toBe("2024-06-01T18:45:00");
  });

  it("lädt nichts hoch, wenn alle Bilder schon vorhanden sind", async () => {
    mockPrecheck(() => "already_exists");
    const { onSessionComplete, onClose } = renderModal([fixture("full.jpg", "a.jpg")]);
    await waitFor(() => expect(screen.queryByText("Bilder werden geprüft…", { exact: false })).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "1 Bild hochladen" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(browserApiUploadMock).not.toHaveBeenCalled();
    expect(onSessionComplete.mock.calls[0][0].precheckResults[0].status).toBe("skipped");
  });

  it("fällt bei einem Fehler des Vorab-Abgleichs auf den normalen Upload zurück", async () => {
    browserApiFetchMock.mockImplementation((url: string) => (url === "/api/files/upload-precheck" ? Promise.reject(new Error("down")) : Promise.resolve([])));
    const { onClose } = renderModal([fixture("full.jpg", "a.jpg"), fixture("plain.jpg", "b.jpg")]);
    await waitFor(() => expect(screen.queryByText("Bilder werden geprüft…", { exact: false })).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "2 Bilder hochladen" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(uploadedNames()).toEqual([["a.jpg", "b.jpg"]]);
  });

  it("teilt grosse Auswahlen automatisch in Aufträge zu höchstens 50 Dateien", async () => {
    mockPrecheck(() => "upload_required");
    const bytes = readFileSync(join(__dirname, "../../lib/image-analysis/__fixtures__", "plain.jpg"));
    const files = Array.from({ length: 120 }, (_, index) => {
      const copy = new Uint8Array(bytes.length + 1);
      copy.set(bytes);
      copy[bytes.length] = index; // eindeutiger Hash je Datei
      return new File([copy], `bild-${index}.jpg`, { type: "image/jpeg" });
    });
    const { onClose, onSessionComplete } = renderModal(files);
    await waitFor(() => expect(screen.queryByText("Bilder werden geprüft…", { exact: false })).not.toBeInTheDocument(), { timeout: 15000 });
    fireEvent.click(screen.getByRole("button", { name: "120 Bilder hochladen" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled(), { timeout: 15000 });
    expect(uploadedNames().map((names) => names.length)).toEqual([50, 50, 20]);
    expect(onSessionComplete.mock.calls[0][0].jobIds).toEqual(["job-1", "job-2", "job-3"]);
  }, 30000);

  it("zeigt bei ZIP-Dateien das Schätzdatum mit Server-Hinweis an und prüft sie nicht im Browser", async () => {
    renderModal([new File([new Uint8Array([0x50, 0x4b, 3, 4])], "album.zip", { type: "application/zip" })]);
    expect(await screen.findByText(/Bilder in ZIP-Dateien prüft der Server/)).toBeInTheDocument();
  });

  it("nimmt einzelne Videos an, ohne sie im Browser einzulesen oder vorab abzugleichen", async () => {
    mockPrecheck(() => "upload_required");
    const video = new File([new Uint8Array([0, 0, 0, 24])], "ausflug.mp4", { type: "video/mp4" });
    const read = vi.spyOn(video, "arrayBuffer");
    const { onClose } = renderModal([fixture("full.jpg", "a.jpg"), video], { videoUploadsEnabled: true });
    expect(document.querySelector('input[type="file"][accept]')?.getAttribute("accept")).toContain("video/mp4");
    expect(await screen.findByText("Video · bereit")).toBeInTheDocument();
    expect(screen.getByText(/Videos enthalten oft Ton/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("Bilder werden geprüft…", { exact: false })).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "2 Dateien hochladen" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(read).not.toHaveBeenCalled();
    expect(precheckBodies()[0].files).toHaveLength(1);
    expect(uploadedNames()).toEqual([["a.jpg", "ausflug.mp4"]]);
  });

  it("begrenzt Videos auf 1 GiB und warnt bei grossen Videos vor langsamer Leitung", async () => {
    const big = new File([new Uint8Array(1)], "lang.mov", { type: "video/quicktime" });
    Object.defineProperty(big, "size", { value: 1024 ** 3 + 1 });
    renderModal([big], { videoUploadsEnabled: true });
    expect(await screen.findByText("«lang.mov» ist zu gross (maximal 1 GiB).")).toBeInTheDocument();
    expect(screen.getByText(/Grosses Video/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1 Datei hochladen" })).toBeDisabled();
  });

  it("weist Videos ab, wenn der Betrieb Video-Uploads abgeschaltet hat - Live-Clips bleiben", async () => {
    const live = [fixture("full.jpg", "IMG_1.JPG"), new File([new Uint8Array(1)], "IMG_1.MOV", { type: "video/quicktime" })];
    renderModal(live);
    expect(document.querySelector('input[type="file"][accept]')?.getAttribute("accept")).not.toContain("video/mp4");
    expect(await screen.findByText("Live-Photo-Video, gehört zum gleichnamigen Bild")).toBeInTheDocument();
    expect(screen.queryByText(/Video-Uploads sind derzeit abgeschaltet/)).not.toBeInTheDocument();
    cleanup();
    renderModal([new File([new Uint8Array(1)], "film.mp4", { type: "video/mp4" })]);
    expect(await screen.findByText(/«film\.mp4»: Video-Uploads sind derzeit abgeschaltet/)).toBeInTheDocument();
  });
});
