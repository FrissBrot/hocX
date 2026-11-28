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

function renderStep() {
  const onJob = vi.fn();
  render(<ImportSourceStep providers={[google]} job={null} blocked={false} onJob={onJob} onFiles={vi.fn()} onCancelled={vi.fn()} />);
  return onJob;
}

describe("ImportSourceStep: Google-Dokumente als PDF (1.7)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue({ id: "job-1", source: "google_drive", status: "draft" });
  });

  it("bietet die Auswahl nur bei Google Drive an, Standard bleibt das Office-Format", async () => {
    renderStep();
    expect(screen.queryByLabelText(/^Google-Dokumente umwandeln in/)).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: /Google Drive/ }));
    const select = screen.getByLabelText(/^Google-Dokumente umwandeln in/) as HTMLSelectElement;
    expect(select.value).toBe("office");
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    const body = JSON.parse(browserApiFetchMock.mock.calls[0][1].body);
    expect(body).toMatchObject({ source: "google_drive", google_export_format: "office" });
  });

  it("schickt «pdf», wenn PDF gewählt ist", async () => {
    renderStep();
    fireEvent.click(screen.getByRole("radio", { name: /Google Drive/ }));
    fireEvent.change(screen.getByLabelText(/^Google-Dokumente umwandeln in/), { target: { value: "pdf" } });
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    expect(JSON.parse(browserApiFetchMock.mock.calls[0][1].body).google_export_format).toBe("pdf");
  });

  it("schickt das Feld bei anderen Quellen nicht mit", async () => {
    renderStep();
    fireEvent.click(screen.getByRole("radio", { name: /ZIP/ }));
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    expect(JSON.parse(browserApiFetchMock.mock.calls[0][1].body)).not.toHaveProperty("google_export_format");
  });
});
