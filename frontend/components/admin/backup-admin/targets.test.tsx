import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useTranslations } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
const stepUpFetchMock = vi.fn();
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));

import type { BackupStatus, BackupTarget } from "@/types/api";

import { TargetCards } from "./targets";

const REPO = { ok: true, checked_at: null, last_ok_at: null, error_code: null, error: null, repository_id: null, encryption: null, borg_version: null,
  stored_bytes: null, original_bytes: null, deduplicated_bytes: null, quota_bytes: null, used_percent: null, staging_free_bytes: null,
  staging_total_bytes: null, last_gc_at: null, last_verify_at: null, last_verify_ok: null, last_restore_test_at: null, last_restore_test_ok: null };

function target(id: number, overrides: Partial<BackupTarget> = {}): BackupTarget {
  return {
    id, name: null, configured: true, immutable: false, overall: "ok", problems: [], interval_hours: 6, schedule_offset_minutes: 75,
    keep_within_days: 14, keep_daily: 14, keep_weekly: 8, keep_monthly: 12, next_backup_at: null, last_success_at: null, last_success_archive: null,
    last_failure_at: null, last_failure_code: null, restore_point_count: 3, last_verified_at: null, last_restore_test_at: null,
    repository_url: null, repository: REPO, probe: { state: "idle", requested_at: null, requested_by_email: null, finished_at: null, ok: null, steps: {} },
    first_seen_at: null, removed_at: null, ...overrides,
  };
}

function Cards({ targets, isOwner = true }: { targets: BackupTarget[]; isOwner?: boolean }) {
  const t = useTranslations("adminBackups");
  const status = { enabled: true, targets } as unknown as BackupStatus;
  return <TargetCards t={t} locale="de" status={status} isOwner={isOwner} onChanged={async () => undefined} />;
}

describe("TargetCards", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    stepUpFetchMock.mockReset();
    toastMock.mockReset();
  });

  it("zeigt je Ziel Zustand, Kennzeichen und Problem", () => {
    render(<Cards targets={[target(1), target(2, { name: "Konto 2", immutable: true, overall: "critical",
      problems: [{ code: "overdue", severity: "critical", params: { hours: 30 } }] })]} />);
    expect(screen.getByText("Hauptziel", { selector: "strong" })).toBeTruthy();
    expect(screen.getByText("Konto 2")).toBeTruthy();
    expect(screen.getByText("Unveränderlich")).toBeTruthy();
    expect(screen.getAllByText("Kritisch").length).toBeGreaterThan(0);
    expect(screen.getByText(/Das letzte erfolgreiche Backup ist zu alt/)).toBeTruthy();
    // Ziele entstehen nur auf dem Server
    expect(screen.getByText(/deploy.sh --add-backup-target/)).toBeTruthy();
  });

  it("startet Backup und Verbindungsprüfung für genau dieses Ziel", async () => {
    browserApiFetchMock.mockResolvedValue({});
    stepUpFetchMock.mockResolvedValue({ state: "pending" });
    render(<Cards targets={[target(1), target(2, { name: "Konto 2" })]} />);
    const backupButtons = screen.getAllByRole("button", { name: "Backup jetzt" });
    fireEvent.click(backupButtons[1]);
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    const [path, init] = browserApiFetchMock.mock.calls[0];
    expect(path).toBe("/api/admin/backups");
    expect(JSON.parse((init as { body: string }).body).target_id).toBe(2);
    fireEvent.click(screen.getAllByRole("button", { name: "Verbindung jetzt prüfen" })[1]);
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("backup-settings", "/api/admin/backups/probe?target_id=2", { method: "POST" }));
  });

  it("zeigt Support keine Aktionen", () => {
    render(<Cards targets={[target(1)]} isOwner={false} />);
    expect(screen.queryByRole("button")).toBeNull();
  });
});
