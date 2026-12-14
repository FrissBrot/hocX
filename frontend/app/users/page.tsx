import { MobileUsers } from "@/components/mobile/areas/mobile-admin";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { AccessOverview, type AccessFilter } from "@/components/users/access-overview";
import { AppShell } from "@/components/ui/app-shell";
import { RouteTabs } from "@/components/ui/route-tabs";
import { userAreaTabs } from "@/components/ui/section-tabs";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { ParticipantInvite, RoleRead, TenantMfaPolicy, UserSummary } from "@/types/api";
import { can } from "@/lib/permissions";

// «Wer fehlt?» von der Sicherheitsseite (1.16): /users?missing=mfa bzw. ?missing=passkey
const MISSING_FILTERS: Record<string, AccessFilter> = { mfa: "mfaMissing", passkey: "passkeyMissing" };

export default async function UsersPage({ searchParams }: { searchParams: Promise<{ missing?: string }> }) {
  const session = await requireSession();
  const canAdmin = can(session, "access.manage");

  if (!canAdmin) {
    redirect("/");
  }

  const t = await getTranslations("nav");
  const [users, roles, invites, policy, { missing }] = await Promise.all([
    backendFetchWithSession<UserSummary[]>("/api/users"),
    backendFetchWithSession<RoleRead[]>("/api/roles"),
    backendFetchWithSession<ParticipantInvite[]>("/api/participants/invites"),
    backendFetchWithSession<TenantMfaPolicy>("/api/users/mfa-policy"),
    searchParams,
  ]);
  const access = {
    roles: roles ?? [],
    actorPermissions: session.permissions ?? [],
    enabledFeatures: session.current_tenant?.enabled_features ?? [],
  };

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileUsers initialUsers={users ?? []} {...access} />}
        desktop={
          <>
          <RouteTabs tabs={userAreaTabs(t, true, can(session, "reading_circles.manage"))} activeHref="/users" />
          <section className="panel">
            <AccessOverview
              users={users ?? []}
              invites={invites ?? []}
              roles={roles ?? []}
              tenantRequiresMfa={Boolean(session.current_tenant?.require_mfa)}
              missing={policy ? { mfa: policy.mfa_missing_user_ids ?? [], passkey: policy.passkey_missing_user_ids ?? [] } : null}
              initialFilter={(missing && Object.hasOwn(MISSING_FILTERS, missing) && MISSING_FILTERS[missing]) || "all"}
            />
          </section>
          </>
        }
      />
    </AppShell>
  );
}
