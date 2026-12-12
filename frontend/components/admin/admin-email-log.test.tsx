import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => () => undefined }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => () => Promise.resolve(true) }));
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { AdminEmailLog } from "./admin-email-log";
import type { NotificationLogPage } from "@/types/api";

const PAGE: NotificationLogPage = {
  total: 2,
  items: [
    {
      id: "n1", created_at: "2026-11-17T20:00:00Z", deliver_after: "2026-11-17T20:00:00Z", sent_at: "2026-11-17T20:01:00Z",
      tenant_name: "Alpha Team", recipient_name: "Anna Muster", recipient_email: "anna@example.com", kind: "todo.due_soon",
      status: "sent", skip_reason: null, attempts: 2, last_error: null,
    },
    {
      id: "n2", created_at: "2026-11-17T20:00:00Z", deliver_after: "2026-11-17T20:00:00Z", sent_at: null,
      tenant_name: "Beta Gruppe", recipient_name: "Ben Muster", recipient_email: "ben@example.com", kind: "todo.overdue",
      status: "skipped", skip_reason: "obsolete", attempts: 0, last_error: null,
    },
  ],
};

describe("AdminEmailLog", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue(PAGE);
  });

  it("zeigt Empfänger, Art und Ergebnis und filtert nach Status", async () => {
    render(<AdminEmailLog />);
    expect(await screen.findByText("Anna Muster")).toBeInTheDocument();
    expect(screen.getByText("anna@example.com")).toBeInTheDocument();
    expect(screen.getByText("Erinnerung: bald fällig", { selector: "td" })).toBeInTheDocument();
    expect(screen.getByText("2 Versuche")).toBeInTheDocument();
    expect(screen.getByText(/überholt/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Übersprungen" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenLastCalledWith(expect.stringContaining("status=skipped")));
  });

  it("zeigt Kennzahlen je Ergebnis und filtert nach Art über den Code", async () => {
    browserApiFetchMock.mockResolvedValue({ ...PAGE, counts: { sent: 2418, pending: 4, failed: 3, skipped: 128 } });
    render(<AdminEmailLog />);
    const tiles = await screen.findByRole("region", { name: "Kennzahlen des Versands" });
    expect(within(tiles).getByText("Fehlgeschlagen").parentElement).toHaveTextContent("3");
    expect(within(tiles).getByText("Gesendet").parentElement).toHaveTextContent(/2.418/);

    fireEvent.change(screen.getByLabelText("Art"), { target: { value: "todo.due_soon" } });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenLastCalledWith(expect.stringContaining("kind=todo.due_soon")));
  });

  it("unterscheidet den leeren Zustand mit und ohne Filter", async () => {
    browserApiFetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<AdminEmailLog />);
    expect(await screen.findByText("Keine E-Mails gefunden.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Kennzahlen des Versands" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Fehlgeschlagen" }));
    expect(await screen.findByText("Keine E-Mails für diese Auswahl.")).toBeInTheDocument();
  });

  it("beschriftet jede Art aus dem Benachrichtigungskatalog und bietet sie im Filter an", async () => {
    // Arten wie KINDS in backend/app/notifications/catalog.py: eine neue Art braucht
    // admin.emailLog.kinds.<art> (Punkt als Unterstrich) in allen Sprachen und einen Eintrag im Filter.
    const catalog = [
      "todo.assigned", "todo.due_soon", "todo.overdue", "todo.reminder_manual", "todo.submission_done", "account.password_reset", "account.invite",
      "account.email_change", "account.login_confirm", "account.passkey_reset", "security.password_changed", "security.mfa_added",
      "security.mfa_removed", "security.passkey_reset_notice",
      "security.email_change_requested", "security.login_new_device", "security.mfa_not_completed", "security.login_suspicious",
      "security.failed_attempts", "security.login_after_lockout", "security.password_breached", "security.incident_notice",
      "security.email_changed", "fine.upcoming", "fine.issued", "submission.withdrawn", "export.ready", "export.failed",
      "cloud_import.needs_reauth", "cloud_import.done", "cloud_import.failed", "integration.paused", "platform.subprocessors_changed",
      "platform.dpa_published", "platform.privacy_breach", "platform.announcement", "platform.charge_reminder",
      "platform.nonprofit_lapsed", "platform.nonprofit_expiring",
      "claude.connection_created", "claude.connection_widened", "claude.connection_revoked", "claude.connection_expiring", "claude.daily_limit",
    ];
    browserApiFetchMock.mockResolvedValue({
      total: catalog.length,
      items: catalog.map((kind, index) => ({ ...PAGE.items[0], id: `k${index}`, recipient_name: `Person ${index}`, kind })),
    });
    render(<AdminEmailLog />);
    expect(await screen.findByText("Person 0")).toBeInTheDocument();

    // Kein roher Code («security.login_new_device») in Tabelle oder Filter
    expect(screen.queryAllByText(/^[a-z_]+\.[a-z_]+$/).map((node) => node.textContent)).toEqual([]);
    expect(screen.getByText("Sicherheit: Anmeldung von neuem Gerät", { selector: "td" })).toBeInTheDocument();
    const options = Array.from(screen.getByLabelText("Art").querySelectorAll("option")).map((option) => option.getAttribute("value"));
    expect(options.filter(Boolean).sort()).toEqual([...catalog].sort());
  });
});
