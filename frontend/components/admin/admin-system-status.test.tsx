import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { AdminSystemStatus } from "./admin-system-status";
import { ContainerStatusEntry, SystemStatus } from "@/types/api";

function makeContainer(overrides: Partial<ContainerStatusEntry> = {}): ContainerStatusEntry {
  return {
    name: "hocx-backend-1",
    service: "backend",
    container_id: "abc123def456",
    state: "running",
    health: "healthy",
    health_output: null,
    restart_count: 0,
    started_at: "2026-10-09T12:00:00Z",
    exit_code: null,
    oom_killed: false,
    image: "ghcr.io/acme/hocx-backend:1.2.0",
    version: "1.2.0",
    cpu_percent: 1.5,
    memory_bytes: 512 * 1024 * 1024,
    memory_limit_bytes: 1024 * 1024 * 1024,
    status: "ok",
    reasons: [],
    ...overrides,
  };
}

function makeStatus(overrides: Partial<SystemStatus> = {}): SystemStatus {
  return {
    snapshot: {
      collected_at: "2026-10-11T12:00:00Z",
      docker_configured: true,
      docker_available: true,
      docker_error: null,
      compose_project: "hocx",
      containers: [makeContainer()],
      checks: [
        { key: "storage", status: "warning", params: { freePercent: 9.9, freeGb: 7.8, totalGb: 78.6 }, error: null },
        { key: "clamav", status: "critical", params: {}, error: "ConnectionError: refused" },
      ],
    },
    stale: false,
    problems: [],
    events: [],
    overload: [],
    ...overrides,
  };
}

describe("AdminSystemStatus", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
  });

  it("zeigt Dienste, Container und den Gesamtzustand", () => {
    render(<AdminSystemStatus initialStatus={makeStatus()} />);

    expect(screen.getByRole("heading", { name: "Alles in Ordnung" })).toBeInTheDocument();
    expect(screen.getByText("Keine offenen Probleme.")).toBeInTheDocument();
    // Dienste fachlich gruppiert, je Gruppe mit Anteil OK
    expect(screen.getByRole("heading", { name: "Infrastruktur" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Sicherheit" })).toBeInTheDocument();
    expect(screen.getAllByText("0/1 OK")).toHaveLength(2);
    expect(screen.getByText("Speicherplatz")).toBeInTheDocument();
    expect(screen.getByText("9,9 % frei · 7,8 von 78,6 GB")).toBeInTheDocument();
    expect(screen.getByText("Nicht erreichbar: ConnectionError: refused")).toBeInTheDocument();
    expect(screen.getByText("backend")).toBeInTheDocument();
    expect(screen.getByText("2 Tage")).toBeInTheDocument();
    expect(screen.getByText("1.2.0")).toBeInTheDocument();
    expect(screen.getByText(/^512.*MB von 1.*GB$/)).toBeInTheDocument();
  });

  it("zeigt den Page-Cache getrennt und färbt den Balken nur bei nicht freigebbarem Speicher", () => {
    const mib = 1024 * 1024;
    const status = makeStatus();
    status.snapshot!.containers = [
      makeContainer({
        service: "db",
        name: "hocx-db-1",
        memory_bytes: 1390 * mib,
        memory_limit_bytes: 1536 * mib,
        memory_cache_bytes: 1050 * mib,
        memory_unreclaimable_bytes: 320 * mib,
      }),
    ];
    const { container } = render(<AdminSystemStatus initialStatus={status} />);

    expect(screen.getByText(/^1.*GB von 1.*GB$/)).toBeInTheDocument();
    expect(screen.getByText(/^davon Cache 1.*GB$/)).toBeInTheDocument();
    expect(container.querySelector(".admin-status-bar")).not.toBeNull();
    expect(container.querySelector(".admin-status-bar-high")).toBeNull();
  });

  it("blendet mit «Nur Auffälligkeiten» Dienste im Zustand OK aus", () => {
    const status = makeStatus();
    status.snapshot!.checks.push({ key: "redis", status: "ok", params: { latencyMs: 1, usedMb: 1.3 }, error: null });
    render(<AdminSystemStatus initialStatus={status} />);

    expect(screen.getByText("Redis")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Nur Auffälligkeiten" }));
    expect(screen.queryByText("Redis")).not.toBeInTheDocument();
    expect(screen.getByText("Speicherplatz")).toBeInTheDocument();
  });

  it("übersetzt Probleme und Ereignisse anhand ihrer Schlüssel", () => {
    render(
      <AdminSystemStatus
        initialStatus={makeStatus({
          problems: [
            { key: "container:backend", source: "container", subject: "backend", reason: "unhealthy", severity: "critical", title: "x", message: "y", first_seen_at: null },
            { key: "check:storage", source: "check", subject: "storage", reason: "warning", severity: "warning", title: "x", message: "y", first_seen_at: null },
          ],
          events: [
            { id: 2, kind: "resolved", subject: "job:export_cleanup", reason: "failing", severity: "info", title: "x", message: "y", created_at: "2026-10-11T11:00:00Z" },
            { id: 1, kind: "container_restart", subject: "container:frontend", reason: "restarted", severity: "warning", title: "x", message: "y", created_at: "2026-10-11T10:00:00Z" },
          ],
        })}
      />,
    );

    expect(screen.getByRole("heading", { name: "1 kritisches Problem, 1 Warnung" })).toBeInTheDocument();
    expect(screen.getByText("Container backend ist unhealthy")).toBeInTheDocument();
    expect(screen.getByText("Speicherplatz knapp")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Storage →" })).toHaveAttribute("href", "/admin/storage");
    // Ereignisse: Art als eigene Markierung, der Text ohne «Behoben:»-Präfix
    const resolved = screen.getByText("Job Exporte aufräumen ist fehlgeschlagen").closest("li")!;
    expect(within(resolved).getByText("Behoben")).toBeInTheDocument();
    expect(screen.getByText("Container frontend wurde neu gestartet")).toBeInTheDocument();
  });

  it("zeigt den E-Mail-Versand mit Fehlern, letztem Erfolg und Problem-Link", () => {
    const status = makeStatus({
      problems: [
        { key: "email:smtp:auth", source: "email", subject: "smtp", reason: "auth", severity: "critical", title: "x", message: "y", first_seen_at: null },
      ],
    });
    status.snapshot!.checks.push({
      key: "email",
      status: "critical",
      params: {
        state: "failing", failures: 3, reason: "auth", lastSuccessAt: null,
        lastFailureAt: "2026-10-11T11:30:00Z", failingSince: "2026-10-11T11:00:00Z",
      },
      error: null,
    });
    render(<AdminSystemStatus initialStatus={status} />);

    expect(screen.getByText("E-Mail-Versand")).toBeInTheDocument();
    expect(screen.getByText(/^Gestört seit .+: 3 Fehler in Folge \(Anmeldung am SMTP-Server abgelehnt\) · letzter Fehler .+ · noch nie erfolgreich$/)).toBeInTheDocument();
    expect(screen.getByText("E-Mail-Versand gestört: Anmeldung am SMTP-Server abgelehnt")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Benachrichtigungen →" })).toHaveAttribute("href", "/admin/settings/notifications");
  });

  it("zeigt nicht eingerichteten E-Mail-Versand ruhig als eigenen Zustand", () => {
    const status = makeStatus();
    status.snapshot!.checks.push({
      key: "email", status: "unknown",
      params: { state: "disabled", failures: 0, reason: null, lastSuccessAt: null, lastFailureAt: null, failingSince: null },
      error: null,
    });
    render(<AdminSystemStatus initialStatus={status} />);

    expect(screen.getByText("Nicht eingerichtet – hocX versendet keine Mails")).toBeInTheDocument();
  });

  it("warnt bei veraltetem Stand und fehlender Container-Übersicht", () => {
    const status = makeStatus({ stale: true });
    status.snapshot = { ...status.snapshot!, docker_configured: false, containers: [] };
    render(<AdminSystemStatus initialStatus={status} />);

    expect(screen.getByText(/Der Systemstatus ist veraltet/)).toBeInTheDocument();
    expect(screen.getByText(/Die Container-Übersicht ist nicht eingerichtet/)).toBeInTheDocument();
  });

  it("listet abgewiesene neue Nutzer bei Überlast je Mandant mit Abo und Priorität", () => {
    render(
      <AdminSystemStatus
        initialStatus={makeStatus({
          overload: [
            { tenant_id: "t-1", tenant_name: "FC Beispiel", plan_name: "Starter", load_priority: 0, rejected: 12, users: 4, first_at: "2026-10-11T11:00:00Z", last_at: "2026-10-11T11:05:00Z" },
          ],
        })}
      />,
    );

    const row = screen.getByText("FC Beispiel").closest("tr")!;
    expect(within(row).getByText("Starter")).toBeInTheDocument();
    expect(within(row).getByText(/niedrig/)).toBeInTheDocument();
    expect(within(row).getByText("12")).toBeInTheDocument();
  });

  it("zeigt einen leeren Hinweis, wenn niemand abgewiesen wurde", () => {
    render(<AdminSystemStatus initialStatus={makeStatus()} />);

    expect(screen.getByText("In den letzten 7 Tagen wurde niemand wegen Überlast abgewiesen.")).toBeInTheDocument();
  });

  it("zeigt bei Laufzeit und Zusammenarbeit ohne Meldung einen Hinweis statt des Übersetzungsschlüssels", () => {
    // Backend (_check_runtime/_check_collaboration): hat in der letzten Minute kein Prozess
    // Messwerte gemeldet (z. B. direkt nach einem Neustart), kommt nur {"instances": 0}.
    const status = makeStatus();
    status.snapshot!.checks = [
      { key: "runtime", status: "unknown", params: { instances: 0 }, error: null },
      { key: "collaboration", status: "unknown", params: { instances: 0 }, error: null },
    ];
    render(<AdminSystemStatus initialStatus={status} />);

    expect(screen.queryAllByText(/admin\.system\.checks\./)).toHaveLength(0);
    expect(screen.getByText("In der letzten Minute hat kein Prozess Messwerte gemeldet.")).toBeInTheDocument();
    expect(screen.getByText("In der letzten Minute hat kein Backend-Prozess Messwerte gemeldet.")).toBeInTheDocument();
  });

  it("erklärt das lokale S3 vor der Erstmigration statt «Status unbekannt»", () => {
    const status = makeStatus();
    status.snapshot!.checks = [{ key: "local_s3", status: "ok", params: { needed: 1, reason: "initial_target", objects: 0, gb: 0 }, error: null }];
    render(<AdminSystemStatus initialStatus={status} />);
    expect(screen.getByText("Ziel der Erstmigration · 0 Objekte · 0 GB")).toBeInTheDocument();
  });
});
