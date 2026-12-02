import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useTranslations } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
const stepUpFetchMock = vi.fn();
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
const confirmMock = vi.fn(async () => true);
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import type { BackupSet } from "@/types/api";

import { isoDay } from "./backup-utils";
import { ProtectionPanel } from "./protection";
import { protectedLabel } from "./shared";

function backupSet(overrides: Partial<BackupSet> = {}): BackupSet {
  return {
    id: "s-1", archive_name: "hocx-rp-20261015T061500Z-0123456789abcdef0123456789abcdef", state: "completed", trigger: "manual",
    protected: false, protected_reason: null, protected_until: null, snapshot_at: "2026-10-15T06:15:00Z", finished_at: "2026-10-15T06:20:00Z",
    app_version: "1.7.0", alembic_revision: "0320", generation: 3, profile_name: "Lokal", profile_provider: "garage_local", db_dump_bytes: 1,
    object_count: 1, object_bytes: 1, new_object_count: 1, new_object_bytes: 1, deduplicated_bytes: 1, duration_seconds: 1,
    verify_state: "unverified", verified_at: null, restore_test_state: "untested", restore_tested_at: null, warnings: [], tenant_count: 1,
    reconstructed: false, ...overrides,
  };
}

function inDays(days: number): string {
  return isoDay(new Date(Date.now() + days * 86_400_000));
}

function display(iso: string): string {
  const [year, month, day] = iso.split("-");
  return `${day}.${month}.${year}`;
}

function Panel({ set, isOwner = true, onChanged = vi.fn() }: { set: BackupSet; isOwner?: boolean; onChanged?: (set: BackupSet) => void }) {
  const t = useTranslations("adminBackups");
  return <><ProtectionPanel t={t} set={set} isOwner={isOwner} onChanged={onChanged} /><span data-testid="label">{set.protected ? protectedLabel(t, set) : ""}</span></>;
}

describe("ProtectionPanel", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    stepUpFetchMock.mockReset();
    toastMock.mockReset();
    confirmMock.mockClear();
  });

  it("schützt einen Punkt nur mit Ablaufdatum - Feld und Knöpfe liegen in logischer Reihenfolge im Tab-Fluss", async () => {
    const until = inDays(45);
    const onChanged = vi.fn();
    browserApiFetchMock.mockResolvedValue(backupSet({ protected: true, protected_until: `${until}T22:59:59Z` }));
    render(<Panel set={backupSet()} onChanged={onChanged} />);
    expect(screen.getByText(/Nicht geschützt/)).toBeTruthy();
    const protect = screen.getByRole("button", { name: "Schützen" }) as HTMLButtonElement;
    expect(protect.disabled).toBe(true); // ohne Datum kein Schutz
    expect(screen.queryByRole("button", { name: "Schutz aufheben" })).toBeNull();

    const input = screen.getByRole("textbox") as HTMLInputElement;
    fireEvent.change(input, { target: { value: display(until) } });
    fireEvent.blur(input);
    await waitFor(() => expect(protect.disabled).toBe(false));
    // Tastatur: echtes Eingabefeld und echte Knöpfe ohne tabindex-Tricks, Reihenfolge Feld -> Kalender -> Schützen.
    const focusable = Array.from(document.querySelectorAll<HTMLElement>("input, button")).filter((el) => !el.hasAttribute("disabled"));
    expect(focusable[0]).toBe(input);
    expect(focusable[focusable.length - 1]).toBe(protect);
    expect(focusable.every((el) => el.tabIndex === 0)).toBe(true);
    protect.focus();
    expect(document.activeElement).toBe(protect);
    fireEvent.click(protect); // Enter/Leertaste lösen bei einem nativen <button> genau dieses click aus

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/backups/sets/s-1/protection",
      { method: "PUT", body: JSON.stringify({ protected: true, protected_until: until }) }));
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(expect.objectContaining({ protected: true })));
    expect(toastMock).toHaveBeenCalledWith(`Sicherungspunkt ist bis ${display(until)} geschützt.`, "success");
    expect(stepUpFetchMock).not.toHaveBeenCalled(); // schützen: ohne Passkey
    expect(confirmMock).not.toHaveBeenCalled();
  });

  it("lehnt ein Datum in der Vergangenheit ab", async () => {
    render(<Panel set={backupSet()} />);
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: display(inDays(-3)) } });
    fireEvent.blur(input);
    expect((screen.getByRole("button", { name: "Schützen" }) as HTMLButtonElement).disabled).toBe(true);
    expect(browserApiFetchMock).not.toHaveBeenCalled();
  });

  it("zeigt «geschützt bis» und hebt den Schutz erst nach Rückfrage und mit Passkey-Bestätigung auf", async () => {
    const until = inDays(20);
    const set = backupSet({ protected: true, protected_until: `${until}T22:59:59Z`, protected_reason: "Vor Update auf 1.7.0", trigger: "pre_deploy" });
    stepUpFetchMock.mockResolvedValue(backupSet());
    const onChanged = vi.fn();
    render(<Panel set={set} onChanged={onChanged} />);
    expect(screen.getByText(new RegExp(`Geschützt bis ${display(until).replaceAll(".", "\\.")}\\.`))).toBeTruthy();
    expect(screen.getByText(/Vor Update auf 1\.7\.0/)).toBeTruthy();
    expect(screen.getByText(/Verkürzen und Aufheben verlangen eine Passkey-Bestätigung/)).toBeTruthy();
    expect(screen.getByTestId("label").textContent).toBe(`geschützt bis ${display(until)}`);
    expect((screen.getByRole("button", { name: "Frist ändern" }) as HTMLButtonElement).disabled).toBe(true); // unverändert

    fireEvent.click(screen.getByRole("button", { name: "Schutz aufheben" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("backup-settings", "/api/admin/backups/sets/s-1/protection/reduce",
      { method: "PUT", body: JSON.stringify({ protected: false, protected_until: null }) }));
    expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ confirmLabel: "Mit Passkey aufheben" }));
    expect(browserApiFetchMock).not.toHaveBeenCalled();
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(expect.objectContaining({ protected: false })));
  });

  it("verlängert ohne Passkey, verkürzt nur nach Rückfrage und mit Passkey-Bestätigung", async () => {
    const until = inDays(20);
    const set = backupSet({ protected: true, protected_until: `${until}T22:59:59Z` });
    const longer = inDays(60);
    const shorter = inDays(5);
    browserApiFetchMock.mockResolvedValue(set);
    stepUpFetchMock.mockResolvedValue(set);
    render(<Panel set={set} />);
    const input = screen.getByRole("textbox") as HTMLInputElement;

    fireEvent.change(input, { target: { value: display(longer) } });
    fireEvent.blur(input);
    fireEvent.click(await screen.findByRole("button", { name: "Frist ändern" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/backups/sets/s-1/protection",
      { method: "PUT", body: JSON.stringify({ protected: true, protected_until: longer }) }));
    expect(stepUpFetchMock).not.toHaveBeenCalled();
    expect(confirmMock).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { value: display(shorter) } });
    fireEvent.blur(input);
    fireEvent.click(await screen.findByRole("button", { name: "Mit Passkey verkürzen" }));
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("backup-settings", "/api/admin/backups/sets/s-1/protection/reduce",
      { method: "PUT", body: JSON.stringify({ protected: true, protected_until: shorter }) }));
    expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ confirmLabel: "Mit Passkey verkürzen" }));
  });

  it("verkürzt und hebt nicht auf, wenn die Rückfrage abgelehnt wird", async () => {
    confirmMock.mockResolvedValue(false);
    const set = backupSet({ protected: true, protected_until: `${inDays(20)}T22:59:59Z` });
    render(<Panel set={set} />);
    fireEvent.click(screen.getByRole("button", { name: "Schutz aufheben" }));
    const input = screen.getByRole("textbox") as HTMLInputElement;
    fireEvent.change(input, { target: { value: display(inDays(5)) } });
    fireEvent.blur(input);
    fireEvent.click(await screen.findByRole("button", { name: "Mit Passkey verkürzen" }));
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(2));
    expect(stepUpFetchMock).not.toHaveBeenCalled();
    expect(browserApiFetchMock).not.toHaveBeenCalled();
    confirmMock.mockResolvedValue(true);
  });

  it("zeigt Nicht-Ownern und bei entfernten Punkten nur den Stand", () => {
    const { rerender } = render(<Panel set={backupSet()} isOwner={false} />);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Schützen" })).toBeNull();
    rerender(<Panel set={backupSet({ state: "pruned" })} />);
    expect(screen.queryByRole("button", { name: "Schützen" })).toBeNull();
  });

  it("meldet einen Fehler des Servers", async () => {
    stepUpFetchMock.mockRejectedValue(new Error("Das Ablaufdatum des Schutzes muss in der Zukunft liegen"));
    render(<Panel set={backupSet({ protected: true, protected_until: `${inDays(5)}T22:59:59Z` })} />);
    fireEvent.click(screen.getByRole("button", { name: "Schutz aufheben" }));
    await waitFor(() => expect(toastMock).toHaveBeenCalledWith("Das Ablaufdatum des Schutzes muss in der Zukunft liegen", "error"));
  });

  it("zeigt die Standardfrist eines nächtlichen Sicherungspunkts als Schweizer Kalendertag", () => {
    // Standardfrist = Zeitpunkt der Sicherung + 90 Tage (default_protected_until), also ein
    // beliebiger Zeitpunkt: 00:30 Schweizer Zeit am 13.01.2027 ist in UTC noch der 12.01.
    const set = backupSet({ protected: true, protected_until: "2027-01-12T23:30:00Z", trigger: "pre_restore" });
    render(<Panel set={set} />);
    expect(screen.getByText(/Geschützt bis 13\.01\.2027\./)).toBeTruthy();
    expect(screen.getByTestId("label").textContent).toBe("geschützt bis 13.01.2027");
    // Das Feld startet auf demselben Tag, «Frist ändern» bleibt ohne Änderung gesperrt.
    expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe("13.01.2027");
    expect((screen.getByRole("button", { name: "Frist ändern" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
