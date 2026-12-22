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

  it("zeigt den Vorschlag und übernimmt ihn", async () => {
    fetchMock.mockImplementation((_url: string, init?: { method?: string }) =>
      Promise.resolve(init?.method === "POST" ? { ...proposal, status: "accepted" } : proposal));
    renderCrop();
    expect(await screen.findByText("Zuschnitt-Vorschlag")).toBeInTheDocument();
    expect(screen.getByRole("img")).toHaveAttribute("src", "/api/x/preview");
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Übernehmen" })); });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/documents/d1/crop", { method: "POST", body: JSON.stringify({ action: "accept" }) }));
    expect(await screen.findByText("Übernommen")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Verwerfen" })).toBeNull();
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
