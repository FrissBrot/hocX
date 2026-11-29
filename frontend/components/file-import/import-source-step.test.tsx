import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  LONG_RUNNING_TIMEOUT_MS: 1,
  browserApiUpload: vi.fn(),
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(async () => true) }));

import type { CloudProvider } from "@/lib/files/file-import";

import { ImportSourceStep } from "./import-source-step";

const google: CloudProvider = { key: "google_drive", tiers: [], default_tier: "", info: {} };

function renderStep(source: "google_drive" | "zip") {
  const onJob = vi.fn();
  render(
    <ImportSourceStep
      providers={[google]} source={source} onSourceChange={vi.fn()} job={null} blocked={false}
      onJob={onJob} onFiles={vi.fn()} onCancelled={vi.fn()}
    />,
  );
  return onJob;
}

// Die Auswahl selbst liegt seit dem Import-Assistenten 1.7 in den Grundeinstellungen (Schritt
// «Regeln & Vorschau», import-rules-step.test.tsx); hier nur, was beim Anlegen mitgeht.
describe("ImportSourceStep: Google-Dokumente als PDF (1.7)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue({ id: "job-1", source: "google_drive", status: "draft" });
  });

  it("bietet die Auswahl im Schritt «Quelle» nicht mehr an", () => {
    renderStep("google_drive");
    expect(screen.getByRole("radio", { name: /Google Drive/ }).getAttribute("aria-checked")).toBe("true");
    expect(screen.queryByLabelText(/^Google-Dokumente umwandeln in/)).toBeNull();
  });

  it("legt einen Google-Drive-Auftrag mit dem Standard «office» an", async () => {
    renderStep("google_drive");
    fireEvent.click(screen.getByRole("button", { name: /^Weiter mit / }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    const body = JSON.parse(browserApiFetchMock.mock.calls[0][1].body);
    expect(body).toMatchObject({ source: "google_drive", google_export_format: "office" });
  });

  it("schickt das Feld bei anderen Quellen nicht mit", async () => {
    renderStep("zip");
    fireEvent.click(screen.getByRole("button", { name: "ZIP-Archive hochladen" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    expect(JSON.parse(browserApiFetchMock.mock.calls[0][1].body)).not.toHaveProperty("google_export_format");
  });
});
