import { describe, expect, it } from "vitest";

import { PLATFORM_ROLE_PERMISSIONS as P } from "@/lib/admin/platform-roles.generated";

import { approvalFromResponse } from "@/components/admin/admin-approval-dialog";
import { attentionItems, buildAdminNav } from "@/components/ui/admin-shell-nav";

describe("Vier-Augen-Antrag (RB3)", () => {
  it("liest den Antrag aus der 409-Antwort", () => {
    const body = JSON.stringify({ detail: { code: "admin_approval_required", approval: { id: "a", code: "ABCD2345", group: "backup_restore", expires_at: "2026-12-30T10:00:00Z", second_owner: false } } });
    expect(approvalFromResponse(body)?.code).toBe("ABCD2345");
    expect(approvalFromResponse("kein json")).toBeNull();
    expect(approvalFromResponse(JSON.stringify({ detail: "x" }))).toBeNull();
  });

  it("zeigt Freigaben nur Owner und meldet offene in der Glocke", () => {
    const hrefs = (role: "owner" | "support") => buildAdminNav(role === "owner" ? P.owner : P.readonly).flatMap((group) => group.links.map((link) => link.href));
    expect(hrefs("owner")).toContain("/admin/approvals");
    expect(hrefs("support")).not.toContain("/admin/approvals");
    const counts = { tenants: 1, verifications_open: 0, nonprofit_open: 0, nonprofit_followup: 0, security_alerts: null, operations_problems: null,
      error_groups_open: null, package_requests_open: 0, assistant_checks: null, approvals_open: 2 };
    expect(attentionItems(counts, P.owner)).toEqual([{ key: "approvals_open", count: 2, href: "/admin/approvals" }]);
  });
});
