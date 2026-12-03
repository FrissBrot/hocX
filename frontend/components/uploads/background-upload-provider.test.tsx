import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const browserApiUploadMock = vi.fn();
const pushMock = vi.fn();
let pathname = "/photos";

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
  browserApiUpload: (...args: unknown[]) => browserApiUploadMock(...args),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => pathname,
}));

import { BackgroundUploadProvider, useBackgroundUpload } from "./background-upload-provider";
import { GalleryUploadModal } from "@/components/photos/gallery-upload-modal";
import { ConfirmProvider } from "@/contexts/confirm-context";
import { ToastProvider } from "@/contexts/toast-context";
import { backgroundUploads, logoutAfterUploads } from "@/lib/uploads/background-upload-controller";

type UploadOptions = { signal: AbortSignal; onProgress?: (loaded: number, total: number) => void };

// Übertragung, die erst auf Zuruf fertig wird (oder per Abbruch scheitert).
let pending: { resolve: (job: unknown) => void; options: UploadOptions } | null = null;

function clip(name: string): File {
  // Live-Clip-Endung: wird im Browser nicht analysiert, kein Vorab-Abgleich.
  return new File([new Uint8Array(100)], name, { type: "video/quicktime" });
}

function Page({ which, onClose }: { which: "photos" | "other"; onClose: () => void }) {
  return which === "photos" ? <GalleryUploadModal videoUploadsEnabled initialFiles={[clip("IMG_1.MOV"), clip("IMG_2.MOV")]} onClose={onClose} /> : <p>Andere Seite</p>;
}

// Wie das Abmelden im App-Shell: nachfragen, Logout-Aufruf, erst danach abbrechen.
function LogoutButton({ onResult, request = () => Promise.resolve() }: { onResult: (outcome: string) => void; request?: () => Promise<unknown> }) {
  const { confirmLeave } = useBackgroundUpload();
  return (
    <button type="button" onClick={() => void logoutAfterUploads(confirmLeave, request).then(onResult)}>
      Abmelden-Test
    </button>
  );
}

function renderShell(children: React.ReactNode) {
  return render(
    <ToastProvider>
      <ConfirmProvider>
        <BackgroundUploadProvider>{children}</BackgroundUploadProvider>
      </ConfirmProvider>
    </ToastProvider>,
  );
}

function beforeUnloadPrevented(): boolean {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}

async function startUpload() {
  fireEvent.click(screen.getByRole("button", { name: "2 Dateien hochladen" }));
  await waitFor(() => expect(pending).not.toBeNull());
}

describe("Galerie-Upload im Hintergrund", () => {
  beforeEach(async () => {
    await backgroundUploads.reset();
    pathname = "/photos";
    pending = null;
    pushMock.mockReset();
    browserApiFetchMock.mockReset();
    browserApiUploadMock.mockReset();
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
    browserApiFetchMock.mockImplementation((url: string) => {
      if (url === "/api/upload-jobs") return Promise.resolve({ id: "uj-1" });
      if (url === "/api/files/gallery-upload-jobs") return Promise.resolve([]);
      if (url === "/api/files/gallery-upload-jobs/job-1")
        return Promise.resolve({
          id: "job-1",
          imported_items: [],
          errors: [],
          error: null,
          upload_job_id: "uj-1",
          file_results: [
            { name: "IMG_1.MOV", status: "uploaded" },
            { name: "IMG_2.MOV", status: "uploaded" },
          ],
        });
      return Promise.resolve(null);
    });
    browserApiUploadMock.mockImplementation(
      (_url: string, _body: FormData, options: UploadOptions) =>
        new Promise((resolve, reject) => {
          pending = { resolve, options };
          options.signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
        }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("Seitenwechsel behält die Übertragung, die Anzeige zeigt den Fortschritt, danach folgt das Ergebnis", async () => {
    const onClose = vi.fn();
    const view = renderShell(<Page which="photos" onClose={onClose} />);
    expect(beforeUnloadPrevented()).toBe(false);
    await startUpload();
    // Dialog offen: keine zweite Anzeige.
    expect(document.querySelector(".bg-upload-indicator")).toBeNull();
    expect(screen.getByText(/Der Upload läuft weiter/)).toBeInTheDocument();

    // «Im Hintergrund weiter» schliesst nur die Ansicht; dann Seitenwechsel innerhalb von hocX.
    fireEvent.click(screen.getByRole("button", { name: "Im Hintergrund weiter" }));
    expect(onClose).toHaveBeenCalled();
    // Jede Seite rendert ihr eigenes <AppShell>: der ganze Shell wird abgebaut und neu eingehängt.
    pathname = "/events";
    view.unmount();
    renderShell(<Page which="other" onClose={onClose} />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(pending!.options.signal.aborted).toBe(false);
    expect(beforeUnloadPrevented()).toBe(true);

    act(() => pending!.options.onProgress?.(150, 200));
    const indicator = await screen.findByRole("button", { name: /Galerie-Upload: 1 von 2 übertragen/ });
    expect(indicator).toHaveTextContent("Bilder werden hochgeladen");

    // Fokussierbar und per Tastatur auslösbar: öffnet die Galerie mit dem Dialog.
    indicator.focus();
    expect(indicator).toHaveFocus();
    fireEvent.click(indicator);
    expect(pushMock).toHaveBeenCalledWith("/photos");

    await act(async () => pending!.resolve({ id: "job-1", status: "queued" }));
    expect(beforeUnloadPrevented()).toBe(false);
    // Verarbeitung fertig → Zusammenfassung auch ausserhalb der Galerie, mit Link in den Verlauf.
    expect(await screen.findByRole("button", { name: "Im Upload-Verlauf zuordnen/taggen" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Zur Galerie" }));
    expect(pushMock).toHaveBeenLastCalledWith("/photos");
  });

  it("✕ während der Übertragung fragt nach: Standard «Im Hintergrund weiter», Escape bleibt, Abbrechen nennt die Anzahl", async () => {
    const onClose = vi.fn();
    renderShell(<Page which="photos" onClose={onClose} />);
    await startUpload();

    fireEvent.click(screen.getByRole("button", { name: "Schliessen" }));
    const question = await screen.findByRole("alertdialog");
    expect(question).toHaveTextContent("Upload abbrechen oder im Hintergrund weiterlaufen lassen?");
    expect(within(question).getByRole("button", { name: "Im Hintergrund weiter" })).toHaveFocus();

    // Escape schliesst nur die Rückfrage - der Upload läuft weiter, der Dialog bleibt.
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(pending!.options.signal.aborted).toBe(false);
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Upload abbrechen" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(pending!.options.signal.aborted).toBe(true);
    expect(await screen.findByText(/Upload abgebrochen, noch keine Datei übertragen\. Wähle dieselben Dateien erneut, bereits übertragene werden übersprungen\./)).toBeInTheDocument();
    expect(beforeUnloadPrevented()).toBe(false);
  });

  it("Abmelden während der Übertragung fragt nach und bricht erst nach dem Logout ab", async () => {
    const onResult = vi.fn();
    let finishLogout!: () => void;
    const request = vi.fn(() => new Promise<void>((resolve) => { finishLogout = resolve; }));
    renderShell(
      <>
        <Page which="photos" onClose={vi.fn()} />
        <LogoutButton onResult={onResult} request={request} />
      </>,
    );
    await startUpload();
    fireEvent.click(screen.getByRole("button", { name: "Im Hintergrund weiter" }));

    fireEvent.click(screen.getByRole("button", { name: "Abmelden-Test" }));
    await screen.findByRole("alertdialog");
    fireEvent.click(screen.getByRole("button", { name: "Upload abbrechen und abmelden" }));
    await waitFor(() => expect(request).toHaveBeenCalled());
    // Logout-Aufruf läuft noch: der Upload auch.
    expect(pending!.options.signal.aborted).toBe(false);
    await act(async () => finishLogout());
    await waitFor(() => expect(onResult).toHaveBeenCalledWith("done"));
    expect(pending!.options.signal.aborted).toBe(true);
  });

  it("schlägt der Logout fehl, läuft der Upload weiter", async () => {
    const onResult = vi.fn();
    renderShell(
      <>
        <Page which="photos" onClose={vi.fn()} />
        <LogoutButton onResult={onResult} request={() => Promise.reject(new Error("offline"))} />
      </>,
    );
    await startUpload();
    fireEvent.click(screen.getByRole("button", { name: "Im Hintergrund weiter" }));
    fireEvent.click(screen.getByRole("button", { name: "Abmelden-Test" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Upload abbrechen und abmelden" }));
    await waitFor(() => expect(onResult).toHaveBeenCalledWith("failed"));
    expect(pending!.options.signal.aborted).toBe(false);
    expect(backgroundUploads.store.isRunning()).toBe(true);
    expect(beforeUnloadPrevented()).toBe(true);
  });

  it("Abbrechen der Rückfrage meldet nicht ab", async () => {
    const onResult = vi.fn();
    const request = vi.fn(() => Promise.resolve());
    renderShell(
      <>
        <Page which="photos" onClose={vi.fn()} />
        <LogoutButton onResult={onResult} request={request} />
      </>,
    );
    await startUpload();
    fireEvent.click(screen.getByRole("button", { name: "Im Hintergrund weiter" }));
    fireEvent.click(screen.getByRole("button", { name: "Abmelden-Test" }));
    fireEvent.keyDown((await screen.findByRole("alertdialog")) as HTMLElement, { key: "Escape" });
    await waitFor(() => expect(onResult).toHaveBeenCalledWith("stayed"));
    expect(request).not.toHaveBeenCalled();
    expect(pending!.options.signal.aborted).toBe(false);
  });

  it("Abmelden ohne laufende Übertragung fragt nicht", async () => {
    const onResult = vi.fn();
    renderShell(<LogoutButton onResult={onResult} />);
    fireEvent.click(screen.getByRole("button", { name: "Abmelden-Test" }));
    await waitFor(() => expect(onResult).toHaveBeenCalledWith("done"));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });
});
