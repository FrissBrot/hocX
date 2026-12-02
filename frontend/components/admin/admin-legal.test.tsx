import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const replaceMock = vi.fn();
let searchParams = new URLSearchParams();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  usePathname: () => "/admin/legal",
  useSearchParams: () => searchParams,
}));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: vi.fn() }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));

import { AdminLegal } from "./admin-legal";
import type { AdminDpaAcceptances } from "./admin-dpa";

const acceptances: AdminDpaAcceptances = { items: [], total: 0, offset: 0, limit: 50, counts: { tenants: 0, accepted_any: 0, accepted_current: 0 }, current_version: null };
const list = {
  items: [{ id: "s1", name: "Beispiel Hosting AG", purpose: "Server", country: "Schweiz", data_categories: "Alle", sort_order: 1, updated_at: "2026-11-28T10:00:00Z" }],
  changed_at: "2026-11-28T10:00:00Z", notified_at: null, notice_pending: true,
};
const links = { privacy: "/website/privacy", terms: "/website/terms", subprocessors: "/website/subprocessors" };

describe("AdminLegal (Plattform-Admin › Rechtliches)", () => {
  beforeEach(() => {
    replaceMock.mockReset();
    searchParams = new URLSearchParams();
  });

  it("zeigt Reiter mit Hinweiszählern und die Rechtstexte der Website", () => {
    render(<AdminLegal initialVersions={[]} initialAcceptances={acceptances} initialSubprocessors={list} websiteLinks={links} />);

    expect(screen.getByRole("heading", { level: 1, name: "Rechtliches" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: /Auftragsbearbeitungsvertrag/ }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tab", { name: /Beigezogene Dienstleister/ }).textContent).toContain("1");
    expect(screen.getByRole("link", { name: "Datenschutzerklärung" }).getAttribute("href")).toBe("/website/privacy");
    expect(screen.getByRole("link", { name: "Nutzungsbedingungen" }).getAttribute("href")).toBe("/website/terms");
  });

  it("wechselt den Reiter per Tastatur und hält ihn in der URL", () => {
    render(<AdminLegal initialVersions={[]} initialAcceptances={acceptances} initialSubprocessors={list} websiteLinks={null} />);
    const tab = screen.getByRole("tab", { name: /Auftragsbearbeitungsvertrag/ });
    tab.focus();
    fireEvent.keyDown(tab, { key: "ArrowRight" });
    expect(replaceMock).toHaveBeenCalledWith("/admin/legal?tab=sub", { scroll: false });
    expect(screen.queryByRole("link", { name: "Datenschutzerklärung" })).toBeNull();
  });

  it("öffnet den Reiter aus der URL und meldet fehlende Daten", () => {
    searchParams = new URLSearchParams("tab=sub");
    render(<AdminLegal initialVersions={null} initialAcceptances={null} initialSubprocessors={list} websiteLinks={null} />);
    expect(screen.getByRole("button", { name: "Beispiel Hosting AG" })).toBeTruthy();
  });
});
