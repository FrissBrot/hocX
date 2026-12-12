import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { AccessSecurity } from "@/components/users/access-security";
import { ClassificationSettings } from "@/components/classification/classification-settings";
import { AppShell } from "@/components/ui/app-shell";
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
      <section className="panel">
        <AccessSecurity initialPolicy={policy} roles={roles ?? []} initialFourEyes={protocolPolicy ? protocolPolicy.four_eyes_protocols : null} />
      </section>
      {classificationPolicy ? (
        <section className="panel">
          <ClassificationSettings initialPolicy={classificationPolicy} />
        </section>
      ) : null}
    </AppShell>
  );
}
