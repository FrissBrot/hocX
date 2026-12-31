import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

import deMessages from "@/messages/de/photos.json";
import { PhotoViewerCrop } from "./photo-viewer-crop";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiBaseUrl: "", browserApiFetch: (...args: unknown[]) => fetchMock(...args) }));
const toast = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

const proposal = { status: "proposed", corners: [[0, 0], [1, 0], [1, 1], [0, 1]], confidence: 0.9, preview_url: "/api/x/preview", processing: false };

function renderCrop(canManage = true) {
  return render(
    <NextIntlClientProvider locale="de" messages={{ photos: deMessages }}>
      <PhotoViewerCrop documentId="d1" canManage={canManage} />
    </NextIntlClientProvider>,
  );
}

describe("PhotoViewerCrop", () => {
  beforeEach(() => { fetchMock.mockReset(); toast.mockReset(); });

  it("zeigt den Vorschlag, prüft ihn im Dialog und nimmt ihn an (Design Nr. 86)", async () => {
    fetchMock.mockImplementation((_url: string, init?: { method?: string }) =>
      Promise.resolve(init?.method === "POST" ? { ...proposal, status: "accepted" } : proposal));
    renderCrop();
    expect(await screen.findByText("Zuschnitt-Vorschlag")).toBeInTheDocument();
    expect(screen.getByRole("img")).toHaveAttribute("src", "/api/x/preview");
    fireEvent.click(screen.getByRole("button", { name: "Zuschnitt prüfen" }));
    const dialog = await screen.findByRole("dialog", { name: "Zuschnitt prüfen" });
    expect(dialog).toHaveTextContent("Das Original bleibt erhalten.");
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Annehmen" })); });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/documents/d1/crop", { method: "POST", body: JSON.stringify({ action: "accept" }) }));
    expect(await screen.findByText("Übernommen")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Zuschnitt rückgängig" })).toBeInTheDocument();
  });

  it("Nachjustieren: Ecke per Pfeiltaste schieben und übernehmen", async () => {
    fetchMock.mockImplementation((_url: string, init?: { method?: string }) =>
      Promise.resolve(init?.method === "POST" ? { ...proposal, status: "adjusted" } : proposal));
    render(
      <NextIntlClientProvider locale="de" messages={{ photos: deMessages }}>
        <PhotoViewerCrop documentId="d1" canManage imageUrl="/api/x/display" name="Quittung.jpg" />
      </NextIntlClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Zuschnitt prüfen" }));
    fireEvent.click(screen.getByRole("button", { name: "Nachjustieren" }));
    const corner = screen.getByRole("button", { name: "Ecke oben links" });
    fireEvent.keyDown(corner, { key: "ArrowRight" });
    fireEvent.keyDown(corner, { key: "ArrowDown", shiftKey: true });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Übernehmen" })); });
    const post = fetchMock.mock.calls.find((call) => call[1]?.method === "POST");
    const body = JSON.parse(post![1].body);
    expect(body.action).toBe("adjust");
    expect(body.corners[0][0]).toBeCloseTo(0.01);
    expect(body.corners[0][1]).toBeCloseTo(0.05);
  });

  it("unsicherer Vorschlag sagt es im Dialog", async () => {
    fetchMock.mockResolvedValue({ ...proposal, confidence: 0.3 });
    renderCrop();
    fireEvent.click(await screen.findByRole("button", { name: "Zuschnitt prüfen" }));
    expect(await screen.findByText(/Die Ränder waren schwer zu erkennen/)).toBeInTheDocument();
  });

  it("ohne Schreibrecht keine Knöpfe, ohne Vorschlag nichts", async () => {
    fetchMock.mockResolvedValueOnce(proposal);
    const { unmount } = renderCrop(false);
    expect(await screen.findByText("Zuschnitt-Vorschlag")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    unmount();
    fetchMock.mockRejectedValueOnce(new Error("404"));
    const { container } = renderCrop();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(container).toBeEmptyDOMElement();
  });
});
