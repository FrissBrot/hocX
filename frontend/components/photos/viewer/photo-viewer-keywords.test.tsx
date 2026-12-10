import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PhotoViewerKeywords } from "./photo-viewer-keywords";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

const messages = {
  common: { loading: "Wird geladen …", loadFailed: "Konnte nicht geladen werden.", reload: "Erneut laden" },
  photos: {
    viewer: {
      keywords: {
        show: "Suchbegriffe (nur für die Suche) · {count}", hide: "Suchbegriffe ausblenden", saving: "speichert …",
        inputLabel: "Suchbegriffe", placeholder: "+ Suchbegriff", hint: "Hinweis", loadError: "Die Suchbegriffe konnten nicht geladen werden.",
      },
    },
  },
  files: { keywords: { saveError: "Speichern fehlgeschlagen" } },
};

function renderKeywords() {
  return render(
    <NextIntlClientProvider locale="de" messages={messages}>
      <PhotoViewerKeywords fileId="file-1" />
    </NextIntlClientProvider>,
  );
}

class StatusError extends Error {
  constructor(message: string, public readonly status?: number) {
    super(message);
  }
}

describe("PhotoViewerKeywords: Laden", () => {
  beforeEach(() => browserApiFetchMock.mockReset());

  it("zeigt bei einem Serverfehler einen Hinweis und lädt mit «Erneut laden» neu", async () => {
    browserApiFetchMock.mockRejectedValueOnce(new StatusError("Serverfehler", 500));
    browserApiFetchMock.mockResolvedValueOnce({ keywords: ["Gipfel"], can_edit: true });
    renderKeywords();
    expect(await screen.findByText("Die Suchbegriffe konnten nicht geladen werden.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
    expect(await screen.findByRole("button", { name: /Suchbegriffe \(nur für die Suche\) · 1/ })).toBeInTheDocument();
    expect(screen.queryByText("Die Suchbegriffe konnten nicht geladen werden.")).not.toBeInTheDocument();
    expect(browserApiFetchMock).toHaveBeenCalledTimes(2);
  });

  it("zeigt bei einem Netzfehler (ohne Status) ebenfalls den Hinweis", async () => {
    browserApiFetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    renderKeywords();
    expect(await screen.findByRole("button", { name: "Erneut laden" })).toBeInTheDocument();
  });

  it("zeigt ohne Leserecht (403) nichts", async () => {
    browserApiFetchMock.mockRejectedValueOnce(new StatusError("Forbidden", 403));
    const { container } = renderKeywords();
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
