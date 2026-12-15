import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminCloseCheckRules } from "./admin-close-check-rules";

const api = vi.hoisted(() => ({ browserApiFetch: vi.fn(), stepUpFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api/client")>()), browserApiFetch: api.browserApiFetch }));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: api.stepUpFetch }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => api.toast }));

function rule(code: string, extra: Record<string, unknown> = {}) {
  return {
    rule: code, group: "data", level: "notice", default_mode: "active", mode: "active", mode_reason: "default", source: "local", changed_at: null,
    review_cases: null, review_ignored: null, last_30_days: { shown: 100, accepted: 61, ignored: 18, shadow: 0 }, ...extra,
  };
}

describe("Konsole › Assistent › Prüfregeln", () => {
  beforeEach(() => {
    api.browserApiFetch.mockReset().mockResolvedValue({ rules: [rule("todo_no_due"), rule("text_todo", { mode: "shadow", mode_reason: "default", last_30_days: { shown: 0, accepted: 0, ignored: 0, shadow: 12 } })] });
    api.stepUpFetch.mockReset();
    api.toast.mockReset();
  });

  it("zeigt Zähler, Modus und Grund, Prozent nur bei angezeigten Regeln, und erklärt die drei Bedingungen", async () => {
    render(<AdminCloseCheckRules />);
    const row = (await screen.findByText("Pendenz ohne Frist")).closest("tr") as HTMLElement;
    expect(within(row).getByText("61 %")).toBeTruthy();
    expect(within(row).getByText("18 %")).toBeTruthy();
    expect(within(row).getByText("aktiv")).toBeTruthy();
    expect(within(row).getByText("ab Werk")).toBeTruthy();
    const shadow = screen.getByText("Pendenz im Text").closest("tr") as HTMLElement;
    expect(within(shadow).getAllByText("–").length).toBeGreaterThanOrEqual(3);
    expect(screen.getByText(/mindestens 3 Organisationen/)).toBeTruthy();
  });

  it("ändert den Modus über das Menü mit Step-up «platform-settings»", async () => {
    api.stepUpFetch.mockResolvedValue({ rules: [rule("todo_no_due", { mode: "quiet", mode_reason: "console" })] });
    render(<AdminCloseCheckRules />);
    const row = (await screen.findByText("Pendenz ohne Frist")).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: /Modus ändern/ }));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Auf «leise» setzen", "In den Schatten setzen", "Ausschalten"]);
    fireEvent.click(screen.getByRole("menuitem", { name: "Auf «leise» setzen" }));
    await waitFor(() => expect(api.stepUpFetch).toHaveBeenCalledWith("platform-settings", "/api/admin/assistant/close-check/todo_no_due", { method: "PUT", body: JSON.stringify({ mode: "quiet" }) }));
    expect(await screen.findByText("leise")).toBeTruthy();
    expect(api.toast).toHaveBeenCalledWith("Modus gespeichert.", "success");
  });

  it("zeigt «Noch keine Zähler», solange nichts gezählt wurde", async () => {
    api.browserApiFetch.mockResolvedValue({ rules: [rule("todo_no_due", { last_30_days: { shown: 0, accepted: 0, ignored: 0, shadow: 0 } })] });
    render(<AdminCloseCheckRules />);
    expect(await screen.findByText(/Noch keine Zähler/)).toBeTruthy();
  });
});
