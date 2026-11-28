"use client";

import Link from "next/link";
import type { Route } from "next";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { formatDate, formatPercentNumber } from "@/lib/utils/format";
import { AdminTenantSummary } from "@/types/api";

/** «Abo auf einen Blick» der Mandanten-Übersicht: Plan, Vertrag, Zusatzpakete und Verifizierung als
 * Schlüssel-Wert-Liste - alles aus dem bereits geladenen Mandanten, ohne weiteren Abruf. */
export function TenantSubscriptionFacts({ tenant }: { tenant: AdminTenantSummary }) {
  const t = useTranslations("adminTenantDetail.subscriptionFacts");
  const locale = useLocale();
  const packages = tenant.assigned_storage_packages ?? [];
  return (
    <section className="panel admin-tenant-detail-panel" aria-labelledby="admin-tenant-subscription-facts-title">
      <div className="admin-tenant-detail-section-head">
        <h2 id="admin-tenant-subscription-facts-title">{t("title")}</h2>
        <Link href={`/admin/tenants/${tenant.id}/subscription` as Route}>{t("change")}</Link>
      </div>
      <dl className="admin-key-value">
        <div>
          <dt>{t("plan")}</dt>
          <dd>{tenant.plan_code ? t("planValue", { plan: tenant.plan_name ?? tenant.plan_code, cycle: t(`cycle.${tenant.billing_cycle}`) }) : t("noPlan")}</dd>
        </div>
        {tenant.discount_percent > 0 ? (
          <div>
            <dt>{t("discount")}</dt>
            <dd>{t("discountValue", { percent: formatPercentNumber(tenant.discount_percent, locale) })}</dd>
          </div>
        ) : null}
        <div>
          <dt>{t("start")}</dt>
          <dd>{tenant.billing_start_date ? formatDate(tenant.billing_start_date) : t("notSet")}</dd>
        </div>
        <div>
          <dt>{t("contractEnd")}</dt>
          <dd>{tenant.contract_ends_on ? formatDate(tenant.contract_ends_on) : t("openEnded")}</dd>
        </div>
        <div>
          <dt>{t("packages")}</dt>
          <dd>{packages.length > 0 ? packages.map((item) => t("packageValue", { name: item.name, quantity: item.quantity })).join(", ") : t("noPackages")}</dd>
        </div>
        <div>
          <dt>{t("verified")}</dt>
          <dd>
            {tenant.identity_verified_at ? (
              <Badge variant="success" dot>{t("verifiedSince", { date: formatDate(tenant.identity_verified_at) })}</Badge>
            ) : (
              <Badge variant="neutral" dot>{t("notVerified")}</Badge>
            )}
          </dd>
        </div>
        {tenant.billing_note ? (
          <div>
            <dt>{t("note")}</dt>
            <dd>{tenant.billing_note}</dd>
          </div>
        ) : null}
      </dl>
    </section>
  );
}
