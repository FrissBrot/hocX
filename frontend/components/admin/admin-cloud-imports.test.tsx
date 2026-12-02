import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/contexts/toast-context", () => ({ useToast: () => () => undefined }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => () => Promise.resolve(false) }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: vi.fn() }));

import { AdminCloudImports, type AdminImport, type AdminImportOverview } from "./admin-cloud-imports";

function job(overrides: Partial<AdminImport> = {}): AdminImport {
  return {
    id: "j-1", tenant_name: "Alpha Team", source: "zip", status: "running", total_items: 10, total_bytes: 1024,
    counts: { imported: 4 }, error: null, created_at: "2026-11-30T10:00:00Z", started_at: "2026-11-30T10:01:00Z",
    last_progress_at: "2026-11-30T10:05:00Z", not_before: null, ...overrides,
  };
}

function overview(overrides: Partial<AdminImportOverview> = {}): AdminImportOverview {
  return {
    active: [job(), job({ id: "j-2", tenant_name: "Beta Gruppe" })],
    metrics: [{ day: "2026-11-30", source: "zip", jobs: 3, failed_jobs: 1, imported: 120, bytes: 2048, failed_items: 2 }],
    days: 30,
    ...overrides,
  };
}

describe("AdminCloudImports", () => {
  it("zeigt den Tag der Kennzahlen als TT.MM.JJJJ statt als ISO-Datum", () => {
    render(<AdminCloudImports initialOverview={overview()} />);
    expect(screen.getByText("30.11.2026")).toBeInTheDocument();
    expect(screen.queryByText("2026-11-30")).not.toBeInTheDocument();
  });

  it("benennt «Abbrechen» je Zeile mit der Organisation (Screenreader, Tastatur)", () => {
    render(<AdminCloudImports initialOverview={overview()} />);
    expect(screen.getByRole("button", { name: "Import von «Alpha Team» abbrechen" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Import von «Beta Gruppe» abbrechen" })).toBeInTheDocument();
  });
});
