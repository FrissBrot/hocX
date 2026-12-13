import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { AccessSecurity } from "@/components/users/access-security";
import { AppShell } from "@/components/ui/app-shell";
import { Badge } from "@/components/ui/badge";
import { DocsLink } from "@/components/ui/docs-link";
import { RouteTabs } from "@/components/ui/route-tabs";
import { userAreaTabs } from "@/components/ui/section-tabs";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";
import { ClassificationPolicy, RoleRead, TenantMfaPolicy } from "@/types/api";

export default async function AccessSecurityPage() {
  const session = await requireSession();
  if (!can(session, "access.manage")) {
    redirect("/");
  }
  const t = await getTranslations("nav");
  const tUsers = await getTranslations("users");
  const [policy, roles] = await Promise.all([
    backendFetchWithSession<TenantMfaPolicy>("/api/users/mfa-policy"),
    backendFetchWithSession<RoleRead[]>("/api/roles"),
  ]);
  const protocolPolicy = can(session, "settings.manage")
    ? await backendFetchWithSession<{ four_eyes_protocols: boolean }>("/api/users/protocol-policy")
    : null;
  // Klassifizierung (1.15, K3): Ausnahme der Organisation und Abweichungen (settings.manage)
  const classificationPolicy = can(session, "settings.manage")
    ? await backendFetchWithSession<ClassificationPolicy>("/api/classification/policy")
    : null;

  return (
    <AppShell initialSession={session}>
      <RouteTabs tabs={userAreaTabs(t, true, can(session, "reading_circles.manage"))} activeHref="/users/security" />
      <AccessSecurity
        initialPolicy={policy}
        roles={roles ?? []}
        initialFourEyes={protocolPolicy ? protocolPolicy.four_eyes_protocols : null}
        classificationPolicy={classificationPolicy}
        header={(
          <div className="page-header">
            <div>
              <h1 className="page-title">{tUsers("security.title")}</h1>
              <p className="muted">{tUsers("security.description")}</p>
              <DocsLink page="konto" anchor="mfa">{tUsers("security.docs")}</DocsLink>
            </div>
          </div>
        )}
        fixedTier={(
          <li className="acsec-tier acsec-tier-fixed">
            <span className="acsec-tier-num" aria-hidden="true">1</span>
            <div className="acsec-tier-body">
              <div className="acsec-tier-head">
                <strong>{tUsers("security.adminTitle")}</strong>
                <Badge variant="info">{tUsers("security.alwaysRequired")}</Badge>
              </div>
              <p className="field-help">{tUsers("security.adminHelp")}</p>
            </div>
          </li>
        )}
      />
    </AppShell>
  );
}
