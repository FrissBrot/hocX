import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const replaceMock = vi.fn();
let searchParams = new URLSearchParams();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  usePathname: () => "/admin/settings/notifications",
  useSearchParams: () => searchParams,
}));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: vi.fn() }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));

import { AdminNotificationCenter, statusResponse } from "./admin-notification-center";
import type { EmailSettings, NotificationSettings, SystemStatus } from "@/types/api";

const settings: NotificationSettings = {
  ntfy_enabled: true, ntfy_server_url: "https://ntfy.example", ntfy_topic: "hocx-alerts", ntfy_token_set: true, admin_url: null,
  reminder_hours: 4, status_token: null, status_token_set: true, status_token_hint: "k3Pz", status_url: null,
  last_sent_at: "2026-11-29T13:02:00Z", last_send_error: null, last_send_error_at: null,
};
const email: EmailSettings = {
  email_enabled: true, smtp_host: "smtp.example", smtp_port: 587, smtp_security: "starttls", smtp_username: "u", smtp_password_set: true,
  email_from_address: "noreply@example.com", email_from_name: "hocX", email_link_base_url: null, effective_link_base_url: null,
  email_last_sent_at: null, email_last_error: null, email_last_error_at: null, pending_count: 4, failed_count: 3,
};
const status: SystemStatus = {
  snapshot: null, stale: false, overload: [],
  problems: [
    { key: "check:clamav", source: "check", subject: "clamav", reason: "slow", severity: "warning", title: "ClamAV", message: "langsam", first_seen_at: null },
  ],
  events: [
    { id: 2, kind: "resolved", subject: "domain", reason: null, severity: "info", title: "Behoben: Domain", message: "", created_at: "2026-11-29T14:24:00Z", notified_at: "2026-11-29T14:24:30Z" },
    { id: 1, kind: "problem", subject: "clamav", reason: "slow", severity: "warning", title: "Warnung: ClamAV langsam", message: "3.4 s", created_at: "2026-11-29T15:04:00Z", notified_at: null },
  ],
};

describe("AdminNotificationCenter (Einstellungen › Benachrichtigungen & E-Mail)", () => {
  beforeEach(() => {
    replaceMock.mockReset();
    searchParams = new URLSearchParams();
  });

  it("leitet die Antwort des Statusendpunkts wie das Backend ab", () => {
    expect(statusResponse(status)).toEqual({ httpStatus: 200, body: { status: "warning", critical: 0, warnings: 1, collected_at: null } });
    expect(statusResponse({ ...status, stale: true })?.httpStatus).toBe(503);
    expect(statusResponse(null)).toBeNull();
  });

  it("zeigt je Kanal eine Kennzahl, die auf den Reiter verlinkt", () => {
    render(<AdminNotificationCenter initialSettings={settings} initialEmail={email} systemStatus={status} />);

    const kpis = screen.getByRole("region", { name: "Zustand der Kanäle" });
    expect(within(kpis).getByText("HTTP 200")).toBeTruthy();
    expect(within(kpis).getByText(/Token endet auf «k3Pz» · 1 Warnung, 0 kritisch/)).toBeTruthy();
    expect(within(kpis).getByText("Wartend: 4 · Fehlgeschlagen: 3")).toBeTruthy();
    const links = within(kpis).getAllByRole("link").map((link) => link.getAttribute("href"));
    expect(links).toEqual(["/admin/settings/notifications", "/admin/settings/notifications?tab=status", "/admin/settings/notifications?tab=email"]);
    expect(screen.getByRole("tab", { name: /Alarme \(ntfy\)/ }).getAttribute("aria-selected")).toBe("true");
  });

  it("wechselt Reiter per Pfeiltaste und schreibt sie in die URL", () => {
    render(<AdminNotificationCenter initialSettings={settings} initialEmail={email} systemStatus={status} />);
    const ntfyTab = screen.getByRole("tab", { name: /Alarme \(ntfy\)/ });
    ntfyTab.focus();
    fireEvent.keyDown(ntfyTab, { key: "ArrowRight" });
    expect(replaceMock).toHaveBeenCalledWith("/admin/settings/notifications?tab=status", { scroll: false });
  });

  it("zeigt im Verlauf die Zustellung an ntfy und filtert nicht Zugestelltes", () => {
    searchParams = new URLSearchParams("tab=log");
    window.history.replaceState(null, "", "/admin/settings/notifications?tab=log");
    const { rerender } = render(<AdminNotificationCenter initialSettings={settings} initialEmail={email} systemStatus={status} />);

    expect(within(screen.getByText("Warnung: ClamAV langsam").closest("tr")!).getByText("Nicht zugestellt")).toBeTruthy();
    expect(within(screen.getByText("Behoben: Domain").closest("tr")!).getByText(/Zugestellt/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Nicht zugestellt/ }));
    expect(replaceMock).toHaveBeenCalledWith("/admin/settings/notifications?tab=log&log=undelivered", { scroll: false });

    searchParams = new URLSearchParams("tab=log&log=undelivered");
    rerender(<AdminNotificationCenter initialSettings={settings} initialEmail={email} systemStatus={status} />);
    expect(screen.queryByText("Behoben: Domain")).toBeNull();
    expect(screen.getByText("Warnung: ClamAV langsam")).toBeTruthy();
  });
});
