import { describe, expect, it } from "vitest";

import { PLATFORM_ROLE_PERMISSIONS as P } from "@/lib/admin/platform-roles.generated";

import { activeAdminGroupId, adminBreadcrumb, attentionItems, buildAdminNav, findActiveAdminLink, groupCount, linkCount, linkStatus, resolveOpenAdminGroup, toggleAdminGroup } from "./admin-shell-nav";

const hrefs = (role: "owner" | "support") => buildAdminNav(role === "owner" ? P.owner : P.readonly).flatMap((group) => group.links.map((link) => link.href));

describe("admin-shell-nav", () => {
  it("hat die sieben Bereiche A–G für owner", () => {
    expect(buildAdminNav(P.owner).map((group) => group.id)).toEqual(["overview", "tenants", "access", "security", "operations", "analytics", "settings"]);
  });

  it("blendet owner-Seiten für support aus und lässt leere Gruppen weg", () => {
    const support = hrefs("support");
    expect(support).not.toContain("/admin/users");
    expect(support).not.toContain("/admin/system");
    expect(support).not.toContain("/admin/security/audit");
    expect(support).toContain("/admin/tenants");
    expect(support).toContain("/admin/security");
    expect(buildAdminNav(P.readonly).map((group) => group.id)).not.toContain("access");
  });

  it("führt die Einstellungsseiten (1.5.1); Integrationen und Technik nur für owner", () => {
    expect(hrefs("owner")).toEqual(expect.arrayContaining(["/admin/settings/security", "/admin/settings/integrations", "/admin/settings/system"]));
    expect(hrefs("support")).toContain("/admin/settings/security");
    expect(hrefs("support")).not.toContain("/admin/settings/integrations");
    expect(hrefs("support")).not.toContain("/admin/settings/system");
  });

  it("erkennt den aktiven Eintrag über den längsten Pfad", () => {
    const nav = buildAdminNav(P.owner);
    expect(findActiveAdminLink(nav, "/admin/security/events")?.link.href).toBe("/admin/security/events");
    expect(findActiveAdminLink(nav, "/admin/security")?.link.href).toBe("/admin/security");
    expect(findActiveAdminLink(nav, "/admin/tenants/abc/users")?.link.href).toBe("/admin/tenants");
    expect(findActiveAdminLink(nav, "/admin")?.link.href).toBe("/admin");
    expect(findActiveAdminLink(nav, "/admin/account")?.link.href).toBe("/admin/account");
  });

  it("baut Brotkrumen mit Bereich und Detailseite", () => {
    const nav = buildAdminNav(P.owner);
    expect(adminBreadcrumb(nav, "/admin")).toEqual({ groupTitleKey: null, link: null, nested: false });
    const detail = adminBreadcrumb(nav, "/admin/tenants/abc");
    expect(detail.groupTitleKey).toBe("groups.tenants");
    expect(detail.link?.href).toBe("/admin/tenants");
    expect(detail.nested).toBe(true);
    expect(adminBreadcrumb(nav, "/admin/jobs").nested).toBe(false);
  });

  it("zeigt Zähler nur, wenn sie grösser als 0 sind", () => {
    const nav = buildAdminNav(P.owner);
    const counts = { tenants: 3, verifications_open: 0, security_alerts: 2, operations_problems: null };
    const security = nav.find((group) => group.id === "security")!;
    expect(groupCount(security, counts)).toBe(2);
    expect(groupCount(nav.find((group) => group.id === "operations")!, counts)).toBeNull();
    const verifications = nav.find((group) => group.id === "tenants")!.links.find((link) => link.href === "/admin/verifications")!;
    expect(linkCount(verifications, counts)).toBeNull();
    expect(attentionItems(counts, P.owner)).toEqual([{ key: "security_alerts", count: 2, href: "/admin/security/incidents?status=new" }]);
    expect(attentionItems(counts, P.readonly)[0].href).toBe("/admin/security");
    expect(attentionItems(null, P.owner)).toEqual([]);
  });

  it("hocX Nonprofit: Eintrag unter Mandanten mit Zähler und Hinweis in der Glocke", () => {
    const nav = buildAdminNav(P.readonly);
    const link = nav.find((group) => group.id === "tenants")!.links.find((item) => item.href === "/admin/nonprofit")!;
    const counts = { tenants: 3, verifications_open: 0, nonprofit_open: 2, security_alerts: null, operations_problems: null };
    expect(linkCount(link, counts)).toBe(2);
    expect(attentionItems(counts, P.readonly)).toEqual([{ key: "nonprofit_open", count: 2, href: "/admin/nonprofit" }]);
    // Nonprofit-Meldungen zur Kenntnis (Bestätigungen, Ablauf, nur lesen) führen auf dieselbe Seite
    expect(attentionItems({ ...counts, nonprofit_open: 0, nonprofit_followup: 3 }, P.readonly)).toEqual([
      { key: "nonprofit_followup", count: 3, href: "/admin/nonprofit" },
    ]);
  });

  it("zeigt den Backup-Status als Punkt am Eintrag Backups (nur bekannte Werte)", () => {
    const nav = buildAdminNav(P.readonly);
    const backups = nav.flatMap((group) => group.links).find((link) => link.href === "/admin/backups")!;
    const base = { tenants: 1, verifications_open: 0, security_alerts: null, operations_problems: null };
    expect(linkStatus(backups, { ...base, backup_status: "critical" })).toBe("critical");
    expect(linkStatus(backups, { ...base, backup_status: null })).toBeNull();
    expect(linkStatus(backups, null)).toBeNull();
    const jobs = nav.flatMap((group) => group.links).find((link) => link.href === "/admin/jobs");
    if (jobs) expect(linkStatus(jobs, { ...base, backup_status: "warning" })).toBeNull();
  });

  describe("einklappbare Bereiche (1.5.1)", () => {
    const nav = buildAdminNav(P.owner);

    it("öffnet den Bereich der aktiven Seite automatisch, auch auf Detailseiten", () => {
      expect(activeAdminGroupId(nav, "/admin/jobs")).toBe("operations");
      expect(activeAdminGroupId(nav, "/admin/tenants/abc/users")).toBe("tenants");
      expect(resolveOpenAdminGroup(nav, "/admin/security/events", "operations")).toBe("security");
    });

    it("ohne aktiven Bereich gilt der gemerkte, unbekannte oder titellose fallen weg", () => {
      expect(activeAdminGroupId(nav, "/admin")).toBeNull();
      expect(resolveOpenAdminGroup(nav, "/admin", "analytics")).toBe("analytics");
      expect(resolveOpenAdminGroup(nav, "/admin/account", "gibt-es-nicht")).toBeNull();
      expect(resolveOpenAdminGroup(nav, "/admin", "overview")).toBeNull();
      // support sieht «Benutzer & Zugänge» nicht - ein gemerkter Bereich daraus öffnet nichts
      expect(resolveOpenAdminGroup(buildAdminNav(P.readonly), "/admin", "access")).toBeNull();
    });

    it("Klick öffnet einen Bereich und schliesst die anderen (Akkordeon), zweiter Klick schliesst", () => {
      expect(toggleAdminGroup("tenants", "operations")).toBe("operations");
      expect(toggleAdminGroup("operations", "operations")).toBeNull();
      expect(toggleAdminGroup(null, "security")).toBe("security");
    });
  });
});

describe("admin-shell-nav: Rollen (1.20, RBAC Phase 1)", () => {
  const links = (permissions: readonly string[]) => buildAdminNav(permissions).flatMap((group) => group.links.map((link) => link.href));
  it("zeigt Technik den Betrieb, aber keine Abrechnung und keine Personen", () => {
    const technical = links(P.technical);
    expect(technical).toEqual(expect.arrayContaining(["/admin/system", "/admin/jobs", "/admin/error-logs", "/admin/backups", "/admin/tenants"]));
    expect(technical).not.toContain("/admin/cashflow");
    expect(technical).not.toContain("/admin/users");
    expect(technical).not.toContain("/admin/admins");
  });
  it("zeigt Abrechnung Cashflow und Pakete, Support Organisationen und Konten", () => {
    expect(links(P.billing)).toEqual(expect.arrayContaining(["/admin/cashflow", "/admin/package-requests", "/admin/tenants"]));
    expect(links(P.billing)).not.toContain("/admin/system");
    expect(links(P.customer_support)).toEqual(expect.arrayContaining(["/admin/users", "/admin/verifications", "/admin/domains"]));
    expect(links(P.customer_support)).not.toContain("/admin/cashflow");
  });
  it("ohne Rechte nur die Übersicht", () => {
    expect(links([])).toEqual(["/admin"]);
  });
});
