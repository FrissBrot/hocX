import path from "node:path";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (path: string, init?: RequestInit) => fetchMock(path, init) }));
const confirmMock = vi.fn();
const toastMock = vi.fn();
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));

import { jumpSentence, TenantStorageTab, trendNoteKey } from "./tenant-storage-tab";
import { createTranslator } from "next-intl";
import { loadNamespace } from "@/i18n/load-messages";
import type { StorageHistoryRead, StorageUsageRead, TenantSubscription } from "@/types/api";

const GB = 1024 ** 3;
const subscription = {
  included_storage_bytes: 80 * GB,
  package_storage_bytes: 20 * GB,
  storage_used_bytes: 0,
} as TenantSubscription;

const usage: StorageUsageRead = {
  total_bytes: 90 * GB,
  quota_bytes: 100 * GB,
  categories: [
    { key: "photos", label: "Fotos", bytes: 80 * GB },
    { key: "trash", label: "Papierkorb", bytes: 10 * GB },
    { key: "videos", label: "Videos", bytes: 0 },
  ],
};

const history: StorageHistoryRead = {
  points: [
    { month: "2026-10", bytes: 86 * GB },
    { month: "2026-11", bytes: 88 * GB },
    { month: "2026-12", bytes: 90 * GB },
  ],
  collecting_since: "2026-10-01",
  rate_bytes_per_month: 2 * GB,
  months_left: 5,
  quota_bytes: 100 * GB,
};

beforeEach(() => {
  fetchMock.mockReset();
  confirmMock.mockReset();
  toastMock.mockReset();
  fetchMock.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path === "/api/storage/history") return history;
    if (path === "/api/media-settings" && !init) return { video_playback_copies: true, copies_count: 214, copies_bytes: 2 * GB, videos_without_copies: 12 };
    if (path === "/api/media-settings") return { video_playback_copies: false, copies_count: 0, copies_bytes: 0, videos_without_copies: 12, freed_bytes: 2 * GB };
    if (path === "/api/files/trash") return { items: [], total_bytes: 0, retention_days: 30 };
    throw new Error(path);
  });
});

describe("TenantStorageTab", () => {
  it("zeigt Kategorien mit Anteil am Kontingent, freien Platz, Kontingent-Aufteilung und Prognose", async () => {
    render(<TenantStorageTab subscription={subscription} storageUsage={usage} canManageMedia={false} canOpenTrash={false} />);
    const table = screen.getByRole("table", { name: "Speicher nach Kategorie" });
    expect(table).toHaveTextContent("Fotos");
    expect(table).toHaveTextContent("80 %");
    expect(table).toHaveTextContent("Frei");
    expect(table).not.toHaveTextContent("Videos"); // leere Kategorien fehlen
    expect(screen.getByText("Fast voll")).toBeInTheDocument();
    expect(screen.getByText(/davon im Papierkorb/)).toBeInTheDocument();
    expect(screen.getByText(/aus dem Abo/)).toBeInTheDocument();
    expect(await screen.findByText("Bei diesem Tempo reicht das Kontingent noch etwa 5 Monate.")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /90 GB von 100 GB belegt/ })).toBeInTheDocument();
    // Tabellenalternative zum Diagramm
    expect(screen.getByText("Daten als Tabelle")).toBeInTheDocument();
    expect(screen.getByText("Ob Abspielkopien gespeichert werden, stellt jemand mit dem Recht «Einstellungen verwalten» ein.")).toBeInTheDocument();
  });

  it("Abspielkopien ausschalten fragt nach, «Löschen» gibt den Platz frei (Tastatur: Leertaste am Schalter)", async () => {
    confirmMock.mockResolvedValue(true);
    render(<TenantStorageTab subscription={subscription} storageUsage={usage} canManageMedia canOpenTrash={false} />);
    expect(await screen.findByTestId("media-settings-status")).toHaveTextContent("214 Kopien und Vorschauen");
    const toggle = screen.getByRole("switch", { name: /Abspielkopien speichern/ });
    toggle.focus();
    expect(toggle).toHaveFocus();
    fireEvent.click(toggle); // Leertaste auf einer Checkbox löst click aus
    await vi.waitFor(() => expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger", confirmLabel: "Löschen" })));
    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/api/media-settings", expect.objectContaining({ method: "PATCH", body: JSON.stringify({ video_playback_copies: false, delete_existing_copies: true }) })),
    );
    await vi.waitFor(() => expect(toastMock).toHaveBeenCalledWith(expect.stringContaining("freigegeben"), "success"));
  });

  it("öffnet den Papierkorb nur mit Recht", async () => {
    const { rerender } = render(<TenantStorageTab subscription={subscription} storageUsage={usage} canManageMedia={false} canOpenTrash={false} />);
    expect(screen.queryByRole("button", { name: "Papierkorb öffnen" })).not.toBeInTheDocument();
    rerender(<TenantStorageTab subscription={subscription} storageUsage={usage} canManageMedia={false} canOpenTrash />);
    fireEvent.click(screen.getByRole("button", { name: "Papierkorb öffnen" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });
});

describe("jumpSentence", () => {
  const deTenant = loadNamespace(path.join(process.cwd(), "messages", "de"), "tenantSettings") as { storageTab: Record<string, unknown> };
  const t = createTranslator({ locale: "de", messages: { storageTab: deTenant.storageTab }, namespace: "storageTab" });
  it("nennt den Titel nur, wenn das Backend ihn liefert", () => {
    const jump = { month: "2026-07", growth_bytes: 9 * GB, kind: "event" as const, bytes: 8 * GB, title: "Sommerlager" };
    expect(jumpSentence(t as never, jump, "de")).toMatch(/^Der Sprung im Juli kommt vor allem von Fotos zum Termin «Sommerlager» \(8(\.0)? GB\)\.$/);
    expect(jumpSentence(t as never, { ...jump, title: null }, "de")).toMatch(/^Der Sprung im Juli kommt vor allem von Fotos zu einem Termin \(/);
    expect(jumpSentence(t as never, { ...jump, kind: "cloud_import", title: null }, "de")).toContain("von einem Cloud-Import");
  });
});

describe("trendNoteKey", () => {
  it("unterscheidet Prognose, kein Wachstum, zu wenig Messungen und kein Kontingent", () => {
    expect(trendNoteKey({ ...history, rate_bytes_per_month: null })).toEqual({ key: "noteNoForecast" });
    expect(trendNoteKey({ ...history, rate_bytes_per_month: -5 })).toEqual({ key: "noteNoGrowth" });
    expect(trendNoteKey({ ...history, quota_bytes: null, months_left: null })).toEqual({ key: "noteNoQuota" });
    expect(trendNoteKey({ ...history, months_left: 0.4 })).toEqual({ key: "noteFull" });
    expect(trendNoteKey(history)).toEqual({ key: "noteMonthsLeft", months: 5 });
  });
});
