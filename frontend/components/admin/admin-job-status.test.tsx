import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();

vi.mock("@/contexts/toast-context", () => ({ useToast: () => () => undefined }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => () => Promise.resolve(true) }));
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

const replaceMock = vi.fn();
let currentSearch = "";

vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/jobs",
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(currentSearch),
}));

import { AdminJobStatus } from "./admin-job-status";
import { JobStatusEntry } from "@/types/api";

function makeJob(overrides: Partial<JobStatusEntry> = {}): JobStatusEntry {
  return {
    name: "upload_pipeline_rescan",
    registered: true,
    kind: "loop",
    service: "backend",
    category: "virus_scan",
    interval_seconds: 900,
    max_silence_seconds: 2700,
    state: "ok",
    last_status: "success",
    last_started_at: "2026-10-11T10:00:00Z",
    last_finished_at: "2026-10-11T10:00:02Z",
    last_success_at: "2026-10-11T10:00:02Z",
    last_failure_at: null,
    last_heartbeat_at: null,
    last_duration_ms: 2000,
    last_error: null,
    consecutive_failures: 0,
    run_count: 10,
    failure_count: 0,
    ...overrides,
  };
}

describe("AdminJobStatus", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    replaceMock.mockReset();
    currentSearch = "";
  });

  const threeJobs = [
    makeJob(),
    makeJob({ name: "photo_analysis_worker", kind: "worker", service: "photo-analysis-worker", category: "photo_analysis", interval_seconds: null, state: "overdue" }),
    makeJob({ name: "backup_db", registered: false, kind: null, service: null, category: null, interval_seconds: null, max_silence_seconds: null }),
  ];

  it("zeigt alle Jobs in einer Tabelle mit Kategorie, Zustand und Kennzahlen", () => {
    render(<AdminJobStatus initialOverview={{ generated_at: "2026-10-11T10:01:00Z", items: threeJobs }} />);

    const rows = screen.getAllByRole("row").slice(1);
    expect(rows).toHaveLength(3);
    // Probleme stehen zuoberst.
    expect(within(rows[0]).getByText("Überfällig")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Bildanalyse")).toBeInTheDocument();
    expect(screen.getByText("Nachprüfung interner Uploads")).toBeInTheDocument();
    expect(screen.getByText("alle 15 Minuten")).toBeInTheDocument();
    // Nicht registrierte Jobs erscheinen unter ihrem Rohnamen in der Kategorie "Weitere".
    expect(screen.getByText("backup_db")).toBeInTheDocument();
    expect(screen.getByText("Nicht registriert")).toBeInTheDocument();
    expect(screen.getByText("3 von 3 Jobs")).toBeInTheDocument();

    const tiles = screen.getByRole("region", { name: "Kennzahlen der Jobs" });
    expect(within(tiles).getByText("Jobs").parentElement).toHaveTextContent("3");
    expect(within(tiles).getByText("Überfällig").parentElement).toHaveTextContent("1");
  });

  it("beschriftet jeden Dienst der Job-Registry statt den Übersetzungsschlüssel zu zeigen", () => {
    // Dienste wie JobService in backend/app/core/job_registry.py - ein neuer Dienst braucht
    // admin.jobs.service.<dienst> in allen Sprachen, sonst steht der rohe Schlüssel in der Spalte.
    const services = ["backend", "job-worker", "abgabebox-backend", "photo-analysis-worker", "storage-worker", "backup-worker", "document-worker", "media-worker", "host"];
    const items = services.map((service, index) => makeJob({ name: `job_${index}`, registered: false, service }));
    render(<AdminJobStatus initialOverview={{ generated_at: "2026-10-11T10:01:00Z", items }} />);

    expect(screen.queryByText(/admin\.jobs\.service\./)).not.toBeInTheDocument();
    expect(screen.getByText("Medien-Worker")).toBeInTheDocument();
  });

  it("filtert über die URL auf Probleme und Kategorien", () => {
    currentSearch = "filter=problems";
    const { rerender } = render(<AdminJobStatus initialOverview={{ generated_at: "2026-10-11T10:01:00Z", items: threeJobs }} />);
    expect(screen.getAllByRole("row").slice(1)).toHaveLength(1);
    expect(screen.getByText("1 von 3 Jobs")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Virenprüfung/ }));
    expect(replaceMock).toHaveBeenCalledWith("/admin/jobs?filter=virus_scan", { scroll: false });
    fireEvent.click(screen.getByRole("tab", { name: /Alle/ }));
    expect(replaceMock).toHaveBeenLastCalledWith("/admin/jobs", { scroll: false });

    // Unbekannter Wert in der URL fällt auf «Alle» zurück.
    currentSearch = "filter=%3Cscript%3E";
    rerender(<AdminJobStatus initialOverview={{ generated_at: "2026-10-11T10:01:00Z", items: threeJobs }} />);
    expect(screen.getAllByRole("row").slice(1)).toHaveLength(3);
  });

  it("sucht im Browser nach Titel und zeigt einen leeren Zustand", () => {
    render(<AdminJobStatus initialOverview={{ generated_at: "2026-10-11T10:01:00Z", items: threeJobs }} />);
    fireEvent.change(screen.getByPlaceholderText("Job suchen"), { target: { value: "backup" } });
    expect(screen.getAllByRole("row").slice(1)).toHaveLength(1);
    fireEvent.change(screen.getByPlaceholderText("Job suchen"), { target: { value: "gibt-es-nicht" } });
    expect(screen.getByText("Keine Jobs für diese Auswahl.")).toBeInTheDocument();
  });

  it("öffnet den Verlauf per Tastatur über den Namen und über den Verlauf-Knopf", async () => {
    browserApiFetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<AdminJobStatus initialOverview={{ generated_at: "2026-10-11T10:01:00Z", items: [makeJob()] }} />);
    const name = screen.getByRole("button", { name: "Nachprüfung interner Uploads" });
    name.focus();
    expect(name).toHaveFocus();
    fireEvent.click(name);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Verlauf von «Nachprüfung interner Uploads»" })).toBeInTheDocument();
  });

  it("öffnet beim Klick die Details mit letzter Fehlermeldung und Verlauf", async () => {
    browserApiFetchMock.mockResolvedValue({
      items: [{ id: 1, status: "failure", started_at: "2026-10-11T10:00:00Z", finished_at: "2026-10-11T10:00:01Z", duration_ms: 1000, error: "OSError: disk full" }],
      total: 1,
    });
    render(
      <AdminJobStatus
        initialOverview={{
          generated_at: "2026-10-11T10:01:00Z",
          items: [makeJob({ name: "export_cleanup", category: "cleanup", state: "failing", consecutive_failures: 3, last_error: "OSError: disk full" })],
        }}
      />,
    );

    // Kachel «Fehlgeschlagen» und Zeile nennen beide die Serie.
    expect(screen.getAllByText("3 Fehlschläge in Folge")).toHaveLength(2);
    fireEvent.click(screen.getByText("Exporte aufräumen"));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("OSError: disk full")).toBeInTheDocument();
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/jobs/export_cleanup/runs?limit=20&offset=0"));
    // Zeile im Verlauf (zusätzlich zum Status-Badge oben im Dialog).
    await waitFor(() => expect(within(dialog).getAllByText("Fehlgeschlagen", { selector: ".badge" })).toHaveLength(2));
  });
});
