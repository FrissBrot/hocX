import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import type { UploadPipelineOverview } from "@/types/api";
import { AdminUploadPipelineStatus } from "./admin-upload-pipeline-status";

const EMPTY: UploadPipelineOverview = { summary: [], files: { items: [], total: 0 }, abgabebox_quarantine: [] };

describe("AdminUploadPipelineStatus", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockImplementation(() => new Promise(() => undefined));
  });

  it("fasst die Zusammenfassung zu Kennzahlen je Prüfstatus zusammen, mit Aufteilung nach Herkunft", () => {
    render(
      <AdminUploadPipelineStatus
        initialOverview={{
          ...EMPTY,
          summary: [
            { source: "gallery_upload", scan_status: "clean", count: 1200 },
            { source: "gallery_upload", scan_status: "pending", count: 2 },
            { source: "submission_upload", scan_status: "pending", count: 1 },
            { source: "submission_upload", scan_status: "infected", count: 1 },
          ],
        }}
      />,
    );
    const tiles = screen.getByRole("region", { name: "Kennzahlen der Uploads" });
    const tile = (label: string) => within(tiles).getByText(label).parentElement as HTMLElement;
    expect(tile("Dateien")).toHaveTextContent(/1.204/);
    expect(within(tile("Dateien")).getByText(/·/)).toBeInTheDocument();
    expect(within(tiles).getAllByText("3")).toHaveLength(1);
    // Ohne Treffer bleibt die Kachel bei 0 und ohne Aufteilung.
    expect(within(tiles).getAllByText("0")).toHaveLength(1);
  });

  it("zeigt ohne Uploads einen Hinweis statt leerer Kacheln", () => {
    render(<AdminUploadPipelineStatus initialOverview={EMPTY} />);
    expect(screen.queryByRole("region", { name: "Kennzahlen der Uploads" })).not.toBeInTheDocument();
    expect(screen.getAllByText(/Noch keine/).length).toBeGreaterThan(0);
  });
});
