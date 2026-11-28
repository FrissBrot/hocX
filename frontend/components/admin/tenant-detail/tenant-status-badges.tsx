"use client";

import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { deriveTenantStatus } from "@/lib/admin/tenant-status";
import { AdminTenantSummary } from "@/types/api";

/** Abgeleitete Status als Badges mit Text (nie nur Farbe). `compact`: in der Liste «aktiv» weglassen. */
export function TenantStatusBadges({ tenant, compact = false }: { tenant: AdminTenantSummary; compact?: boolean }) {
  const t = useTranslations("adminTenantDetail.status");
  const statuses = deriveTenantStatus(tenant).filter((status) => !(compact && status.key === "active"));
  if (statuses.length === 0) return null;
  return (
    <span className="admin-tenant-status-badges">
      {statuses.map((status) => (
        <Badge key={status.key} variant={status.variant} dot>
          {t(status.key)}
        </Badge>
      ))}
    </span>
  );
}

/** Benutzerzahl einer Listenzeile: «12 / 15» mit Hinweis, sobald das Limit erreicht ist; ohne Limit nur die Zahl. */
export function TenantUserCount({ tenant }: { tenant: Pick<AdminTenantSummary, "user_count" | "effective_user_limit"> }) {
  const t = useTranslations("adminTenantDetail.overview");
  const limit = tenant.effective_user_limit;
  if (limit === null || limit === undefined) return <>{tenant.user_count}</>;
  return (
    <>
      {t("usersOfLimit", { count: tenant.user_count, limit })}
      {tenant.user_count >= limit ? (
        <div className="admin-cell-sub">
          <Badge variant="warning">{t("userLimitReached")}</Badge>
        </div>
      ) : null}
    </>
  );
}
