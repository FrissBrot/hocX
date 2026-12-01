import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const pushMock = vi.fn();

vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: pushMock, replace: vi.fn() }) }));

import { DPA_REVIEW_HREF, LegalNoticePrompt, laterKey, resetLegalNoticeCheck, type LegalNotices } from "./legal-notice-prompt";

const dpa = { version_id: "v2", version: "2.0", title: "AVV", valid_from: "2027-01-01", previous_version: "1.0", change_summary: "Neuer Speicherort\nKürzere Löschfrist" };
const subprocessors = { id: "n1", notified_at: "2026-11-30T10:00:00Z", effective_date: "2027-02-01", message: "Neuer Mailversand", url: null };

function mount(notices: LegalNotices, pathname = "/") {
  browserApiFetchMock.mockImplementation((path: string) => Promise.resolve(path === "/api/legal-notices" ? notices : undefined));
  return render(<LegalNoticePrompt tenantId="t1" tenantName="Pfadi Muster" enabled pathname={pathname} />);
}

describe("LegalNoticePrompt (Hinweise des Betreibers beim Öffnen)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    pushMock.mockReset();
    resetLegalNoticeCheck();
    window.sessionStorage.clear();
  });

  it("zeigt eine neue AVV-Version, «Später» merkt sich die Sitzung und zeigt danach die Unterauftragsbearbeiter", async () => {
    mount({ dpa, subprocessors });
    const dialog = await screen.findByRole("dialog", { name: "Neue Version 2.0 des Auftragsbearbeitungsvertrags" });
    expect(dialog.textContent).toContain("weiterhin die angenommene Version 1.0");
    expect(dialog.textContent).toContain("Was ist neu?");
    expect(dialog.textContent).toContain("Kürzere Löschfrist");
    fireEvent.click(screen.getByRole("button", { name: "Später" }));
    expect(window.sessionStorage.getItem(laterKey("t1", "v2"))).toBe("1");
    expect(await screen.findByRole("dialog", { name: "Änderung bei den Unterauftragsbearbeitern" })).toBeTruthy();
    expect(screen.getByText("Neuer Mailversand")).toBeTruthy();
    expect(screen.getByText("Die Änderung gilt ab 01.02.2027.")).toBeTruthy();
  });

  it("«Ansehen und annehmen» führt in die Datenschutz-Einstellungen mit geöffnetem Vertrag", async () => {
    mount({ dpa, subprocessors: null });
    const button = await screen.findByRole("button", { name: "Ansehen und annehmen" });
    button.focus();
    fireEvent.click(button);
    expect(pushMock).toHaveBeenCalledWith(DPA_REVIEW_HREF);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("erscheint nach «Später» in derselben Sitzung nicht erneut und nie auf der Datenschutzseite", async () => {
    window.sessionStorage.setItem(laterKey("t1", "v2"), "1");
    mount({ dpa, subprocessors: null });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    expect(screen.queryByRole("dialog")).toBeNull();

    resetLegalNoticeCheck();
    window.sessionStorage.clear();
    mount({ dpa, subprocessors: null }, "/tenant-settings/privacy");
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Unterauftragsbearbeiter: Schliessen per Escape gilt als zur Kenntnis genommen (einmalig)", async () => {
    mount({ dpa: null, subprocessors });
    const dialog = await screen.findByRole("dialog", { name: "Änderung bei den Unterauftragsbearbeitern" });
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/legal-notices/subprocessors/ack", { method: "POST", body: JSON.stringify({ id: "n1" }) }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("erscheint auch im Strict Mode (Effekt läuft zweimal) und fragt nur einmal", async () => {
    browserApiFetchMock.mockImplementation(() => Promise.resolve({ dpa, subprocessors: null }));
    render(<StrictMode><LegalNoticePrompt tenantId="t1" tenantName="Pfadi" enabled pathname="/" /></StrictMode>);
    expect(await screen.findByRole("dialog", { name: "Neue Version 2.0 des Auftragsbearbeitungsvertrags" })).toBeTruthy();
    expect(browserApiFetchMock).toHaveBeenCalledTimes(1);
  });

  it("fragt ohne Berechtigung nichts ab", () => {
    render(<LegalNoticePrompt tenantId="t1" tenantName="Pfadi" enabled={false} pathname="/" />);
    expect(browserApiFetchMock).not.toHaveBeenCalled();
  });
});
