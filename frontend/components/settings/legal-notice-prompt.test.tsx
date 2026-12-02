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
const changes = [
  { status: "new" as const, name: "Neumail", purpose: "Versand von E-Mails", country: "USA, Standardvertragsklauseln", data_categories: "E-Mail-Adressen" },
  { status: "changed" as const, name: "Hosting AG", purpose: "Server", country: "Deutschland", data_categories: "Alle Daten", previous_name: "Hosting GmbH" },
  { status: "removed" as const, name: "Altmail", purpose: "Bisheriger Versand", country: "USA", data_categories: "" },
];
const TITLE = "Neue Liste der beigezogenen Dienstleister";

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

  it("zeigt eine neue AVV-Version, «Später» merkt sich die Sitzung und zeigt danach die beigezogenen Dienstleister", async () => {
    mount({ dpa, subprocessors });
    const dialog = await screen.findByRole("dialog", { name: "Neue Version 2.0 des Auftragsbearbeitungsvertrags" });
    expect(dialog.textContent).toContain("weiterhin die angenommene Version 1.0");
    expect(dialog.textContent).toContain("Was ist neu?");
    expect(dialog.textContent).toContain("Kürzere Löschfrist");
    fireEvent.click(screen.getByRole("button", { name: "Später" }));
    expect(window.sessionStorage.getItem(laterKey("t1", "v2"))).toBe("1");
    expect(await screen.findByRole("dialog", { name: TITLE })).toBeTruthy();
    expect(screen.getByText("Neuer Mailversand")).toBeTruthy();
    expect(screen.getByText("Gilt ab")).toBeTruthy();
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

  it("Beigezogene Dienstleister: Schliessen per Escape gilt als zur Kenntnis genommen (einmalig)", async () => {
    mount({ dpa: null, subprocessors });
    const dialog = await screen.findByRole("dialog", { name: TITLE });
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/legal-notices/subprocessors/ack", { method: "POST", body: JSON.stringify({ id: "n1" }) }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Beigezogene Dienstleister: Kopf, Fakten, Änderungen mit Zählung und Screenreader-Beschreibung", async () => {
    mount({ dpa: null, subprocessors: { ...subprocessors, url: "https://www.example.ch/subprocessors", changes } });
    const dialog = await screen.findByRole("dialog", { name: TITLE });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.textContent).toContain("Mitteilung des Betreibers · 30.11.2026");
    expect(dialog.textContent).toContain("Pfadi Muster");
    expect(dialog.textContent).toContain("1 neu, 1 geändert und 1 entfällt");
    expect(screen.getByText("Altmail").tagName).toBe("DEL");
    expect(dialog.textContent).toContain("bisher: Hosting GmbH");
    expect(dialog.textContent).toContain("Einstellungen › Datenschutz › Vertrag & Hinweise");
    // Beschreibung: Einleitung und Hinweis «erscheint nur einmal»
    const described = (dialog.getAttribute("aria-describedby") ?? "").split(" ").map((id) => document.getElementById(id)?.textContent ?? "");
    expect(described.join(" ")).toContain("Du musst nichts tun.");
    expect(described.join(" ")).toContain("Schliessen gilt als zur Kenntnis genommen.");
    const link = screen.getByRole("link", { name: /Ganze Liste ansehen/ });
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("Beigezogene Dienstleister: nur Mitteilung ohne Änderungen und ohne Stichtag", async () => {
    mount({ dpa: null, subprocessors: { ...subprocessors, effective_date: null, changes: [] } });
    const dialog = await screen.findByRole("dialog", { name: TITLE });
    expect(dialog.textContent).not.toContain("Was sich ändert");
    expect(dialog.textContent).not.toContain("Gilt ab");
    expect(dialog.textContent).toContain("Neuer Mailversand");
    expect(screen.queryByRole("link", { name: /Ganze Liste ansehen/ })).toBeNull();
  });

  it("Beigezogene Dienstleister: Tab bleibt im Dialog, «Verstanden» quittiert per Tastatur", async () => {
    mount({ dpa: null, subprocessors: { ...subprocessors, url: "https://www.example.ch/subprocessors", changes } });
    const dialog = await screen.findByRole("dialog", { name: TITLE });
    const ack = screen.getByRole("button", { name: "Verstanden" });
    ack.focus();
    fireEvent.keyDown(document.activeElement ?? dialog, { key: "Tab" });
    expect(dialog.contains(document.activeElement)).toBe(true);
    fireEvent.click(ack);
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
