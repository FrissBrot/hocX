"use client";

import Link from "next/link";
import type { Route } from "next";
import { FormEvent, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AdminCatalogImportModal, downloadCatalogConfig } from "@/components/admin/admin-catalog-import";
import { AdminCatalogRebooking, needsRebooking } from "@/components/admin/admin-catalog-rebooking";
import { AdminAvatar, featureIcon, formatChfShort, hasPlanPrice, PlanBadge, planTones } from "@/components/admin/admin-plan-utils";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { HelpPopover } from "@/components/ui/help-popover";
import { Modal } from "@/components/ui/modal";
import { NavIcon } from "@/components/ui/nav-icons";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { formatFileSize, formatRappen } from "@/lib/utils/format";
import {
  AdminFeature,
  AdminFeatureUpdate,
  AdminPlan,
  AdminPlanWrite,
  AdminStoragePackage,
  AdminStoragePackageWrite,
  AdminTenantPage,
  AdminTenantSummary,
  LoadPriority,
} from "@/types/api";

const LOAD_PRIORITIES: LoadPriority[] = [0, 1, 2];

type Props = {
  initialPlans: AdminPlan[];
  initialFeatures: AdminFeature[];
  initialStoragePackages: AdminStoragePackage[];
};

type PlanFormState = {
  code: string;
  isNew: boolean;
  name: string;
  description: string;
  isBookable: boolean;
  isFeatured: boolean;
  nonprofitOnly: boolean;
  loadPriority: LoadPriority;
  priceMonthlyChf: string;
  priceYearlyChf: string;
  userLimit: string;
  userUnlimited: boolean;
  storageGb: string;
  storageUnlimited: boolean;
  assistantCredits: string;
  assistantCostCapChf: string;
  monthlyTouched: boolean;
  yearlyTouched: boolean;
  featureCodes: Set<string>;
};

type FeatureFormState = {
  code: string;
  name: string;
  description: string;
  priceMonthlyChf: string;
};

type StoragePackageFormState = {
  code: string;
  isNew: boolean;
  name: string;
  isBookable: boolean;
  storageGb: string;
  priceMonthlyChf: string;
  priceYearlyChf: string;
  monthlyTouched: boolean;
  yearlyTouched: boolean;
};

function storagePackageToForm(pkg: AdminStoragePackage): StoragePackageFormState {
  return {
    code: pkg.code,
    isNew: false,
    name: pkg.name,
    isBookable: pkg.is_bookable,
    storageGb: bytesToGbInput(pkg.bytes),
    priceMonthlyChf: rpToChfInput(pkg.price_monthly_rp),
    priceYearlyChf: rpToChfInput(pkg.price_yearly_rp),
    monthlyTouched: isManualMonthly(pkg.price_monthly_rp, pkg.price_yearly_rp),
    yearlyTouched: isManualYearly(pkg.price_monthly_rp, pkg.price_yearly_rp),
  };
}

const emptyStoragePackageForm: StoragePackageFormState = {
  code: "",
  isNew: true,
  name: "",
  isBookable: true,
  storageGb: "",
  priceMonthlyChf: "",
  priceYearlyChf: "",
  monthlyTouched: false,
  yearlyTouched: false,
};

// Monatspreis-Vorschlag: Jahrespreis / 12 + 20 % Aufschlag, auf 5 Rappen gerundet.
function suggestMonthlyRp(yearlyRp: number): number {
  return Math.round(((yearlyRp / 12) * 1.2) / 5) * 5;
}

function suggestMonthlyChf(yearlyChf: string): string {
  const yearlyRp = chfInputToRp(yearlyChf);
  return yearlyRp === null ? "" : rpToChfInput(suggestMonthlyRp(yearlyRp));
}

// Umgekehrt: Jahrespreis = Monatspreis × 12 / 1.2, auf 5 Rappen (wie backend app/services/plan_pricing.py).
function suggestYearlyRp(monthlyRp: number): number {
  return Math.round((monthlyRp * 12) / 1.2 / 5) * 5;
}

function suggestYearlyChf(monthlyChf: string): string {
  const monthlyRp = chfInputToRp(monthlyChf);
  return monthlyRp === null ? "" : rpToChfInput(suggestYearlyRp(monthlyRp));
}

// Ein Jahrespreis, der weder leer ist noch zum Monatspreis passt, gilt als bewusst gesetzt.
function isManualYearly(monthlyRp: number | null, yearlyRp: number | null): boolean {
  if (yearlyRp === null) return false;
  return monthlyRp === null || (yearlyRp !== suggestYearlyRp(monthlyRp) && monthlyRp !== suggestMonthlyRp(yearlyRp));
}

// Ein bestehender Monatspreis, der vom Vorschlag abweicht, gilt als bewusst gesetzt und wird
// beim Ändern des Jahrespreises nicht mehr automatisch überschrieben.
function isManualMonthly(monthlyRp: number | null, yearlyRp: number | null): boolean {
  if (monthlyRp === null) return false;
  return yearlyRp === null || monthlyRp !== suggestMonthlyRp(yearlyRp);
}

// Gleiche Reihenfolge wie das Backend: links günstig, rechts teuer (Monatspreis bzw. aus dem
// Jahrespreis umgerechnet); Pläne ohne Preis (individuell) ganz rechts.
function monthlyEquivalent(plan: AdminPlan): number | null {
  if (plan.price_monthly_rp !== null) return plan.price_monthly_rp;
  return plan.price_yearly_rp !== null ? suggestMonthlyRp(plan.price_yearly_rp) : null;
}

function comparePlans(a: AdminPlan, b: AdminPlan): number {
  const priceA = monthlyEquivalent(a);
  const priceB = monthlyEquivalent(b);
  if (priceA !== priceB) {
    if (priceA === null) return 1;
    if (priceB === null) return -1;
    return priceA - priceB;
  }
  return a.code.localeCompare(b.code);
}

// Kleinstes Paket zuoberst.
function compareStoragePackages(a: AdminStoragePackage, b: AdminStoragePackage): number {
  return a.bytes - b.bytes || a.code.localeCompare(b.code);
}

const BYTES_PER_GB = 1024 * 1024 * 1024;

// Speichergrössen werden in GB eingegeben (1 GB = 1024 MB, gleich wie formatFileSize anzeigt).
function bytesToGbInput(bytes: number): string {
  return String(Math.round((bytes / BYTES_PER_GB) * 100) / 100);
}

function gbInputToBytes(value: string): number {
  return Math.round(Number(value.trim().replace(",", ".")) * BYTES_PER_GB);
}

function rpToChfInput(rp: number | null): string {
  return rp === null ? "" : (rp / 100).toFixed(2);
}

function chfInputToRp(value: string): number | null {
  const trimmed = value.trim();
  if (trimmed === "") return null;
  const parsed = Number(trimmed.replace(",", "."));
  return Number.isFinite(parsed) ? Math.round(parsed * 100) : null;
}

function planToForm(plan: AdminPlan): PlanFormState {
  return {
    code: plan.code,
    isNew: false,
    name: plan.name,
    description: plan.description ?? "",
    isBookable: plan.is_bookable,
    isFeatured: plan.is_featured,
    nonprofitOnly: plan.nonprofit_only,
    loadPriority: plan.load_priority,
    priceMonthlyChf: rpToChfInput(plan.price_monthly_rp),
    priceYearlyChf: rpToChfInput(plan.price_yearly_rp),
    userLimit: plan.included_user_limit === null ? "" : String(plan.included_user_limit),
    userUnlimited: plan.included_user_limit === null,
    storageGb: plan.included_storage_bytes === null ? "" : bytesToGbInput(plan.included_storage_bytes),
    storageUnlimited: plan.included_storage_bytes === null,
    assistantCredits: plan.included_assistant_credits === null ? "" : String(plan.included_assistant_credits),
    assistantCostCapChf: rpToChfInput(plan.assistant_cost_cap_rp),
    monthlyTouched: isManualMonthly(plan.price_monthly_rp, plan.price_yearly_rp),
    yearlyTouched: isManualYearly(plan.price_monthly_rp, plan.price_yearly_rp),
    featureCodes: new Set(plan.feature_codes),
  };
}

const emptyPlanForm: PlanFormState = {
  code: "",
  isNew: true,
  name: "",
  description: "",
  isBookable: true,
  isFeatured: false,
  nonprofitOnly: false,
  loadPriority: 1,
  priceMonthlyChf: "",
  priceYearlyChf: "",
  userLimit: "10",
  userUnlimited: false,
  storageGb: "5",
  storageUnlimited: false,
  assistantCredits: "",
  assistantCostCapChf: "",
  monthlyTouched: false,
  yearlyTouched: false,
  featureCodes: new Set(),
};

function featureToForm(feature: AdminFeature): FeatureFormState {
  return {
    code: feature.code,
    name: feature.name,
    description: feature.description ?? "",
    priceMonthlyChf: rpToChfInput(feature.standalone_price_monthly_rp),
  };
}

type PricingView = "plans" | "modules" | "packages" | "rebooking";

export function AdminPlanPricing({ initialPlans, initialFeatures, initialStoragePackages }: Props) {
  const t = useTranslations("admin.pricing");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [view, setView] = useState<PricingView>("plans");
  const [plans, setPlans] = useState<AdminPlan[]>(() => [...initialPlans].sort(comparePlans));
  const [features, setFeatures] = useState<AdminFeature[]>(initialFeatures);
  const [storagePackages, setStoragePackages] = useState<AdminStoragePackage[]>(() =>
    [...initialStoragePackages].sort(compareStoragePackages)
  );

  const [planForm, setPlanForm] = useState<PlanFormState | null>(null);
  const [planBusy, setPlanBusy] = useState(false);
  const [planTenants, setPlanTenants] = useState<AdminTenantSummary[] | null>(null);
  const [featureForm, setFeatureForm] = useState<FeatureFormState | null>(null);
  const [featureBusy, setFeatureBusy] = useState(false);
  const [storagePackageForm, setStoragePackageForm] = useState<StoragePackageFormState | null>(null);
  const [storagePackageBusy, setStoragePackageBusy] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [downloadBusy, setDownloadBusy] = useState(false);
  // Mandanten auf nicht buchbaren Plänen/Paketen (Tab "Umbuchen"), null = wird geladen.
  const [rebookingTenants, setRebookingTenants] = useState<AdminTenantSummary[] | null>(null);

  const tones = useMemo(() => planTones(plans), [plans]);

  // "Mandanten mit diesem Plan" in der Vorschau des Plan-Editors.
  const editedPlanCode = planForm && !planForm.isNew ? planForm.code : null;
  useEffect(() => {
    setPlanTenants(null);
    if (!editedPlanCode) return;
    let cancelled = false;
    browserApiFetch<AdminTenantPage>(`/api/admin/tenants?limit=8&offset=0&plan=${encodeURIComponent(editedPlanCode)}`)
      .then((page) => {
        if (!cancelled) setPlanTenants(page.items);
      })
      .catch(() => {
        if (!cancelled) setPlanTenants([]);
      });
    return () => {
      cancelled = true;
    };
  }, [editedPlanCode]);

  async function loadRebookingTenants() {
    try {
      const page = await browserApiFetch<AdminTenantPage>("/api/admin/tenants?limit=500&offset=0&needs_rebooking=true");
      setRebookingTenants(page.items);
    } catch {
      setRebookingTenants((current) => current ?? []);
    }
  }

  useEffect(() => {
    void loadRebookingTenants();
  }, []);

  // Nach einem Katalog-Import alles neu laden, statt die Vorschau-Daten nachzubauen.
  async function reloadCatalog() {
    try {
      const [nextPlans, nextFeatures, nextPackages] = await Promise.all([
        browserApiFetch<AdminPlan[]>("/api/admin/plans"),
        browserApiFetch<AdminFeature[]>("/api/admin/features"),
        browserApiFetch<AdminStoragePackage[]>("/api/admin/storage-packages"),
      ]);
      setPlans([...nextPlans].sort(comparePlans));
      setFeatures(nextFeatures);
      setStoragePackages([...nextPackages].sort(compareStoragePackages));
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("reloadFailed"), "error");
    }
    await loadRebookingTenants();
  }

  async function downloadConfig() {
    setDownloadBusy(true);
    try {
      await downloadCatalogConfig();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("downloadFailed"), "error");
    } finally {
      setDownloadBusy(false);
    }
  }

  function handleRebookedTenant(updated: AdminTenantSummary) {
    setRebookingTenants((current) =>
      (current ?? []).flatMap((tenant) =>
        tenant.id !== updated.id ? [tenant] : needsRebooking(updated, plans, storagePackages) ? [updated] : []
      )
    );
  }

  function updatePlanForm(patch: Partial<PlanFormState>) {
    setPlanForm((current) => (current ? { ...current, ...patch } : current));
  }

  async function submitPlan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!planForm) return;
    setPlanBusy(true);
    try {
      const payload: AdminPlanWrite = {
        name: planForm.name.trim(),
        description: planForm.description.trim() === "" ? null : planForm.description.trim(),
        is_bookable: planForm.isBookable,
        is_featured: planForm.isFeatured,
        nonprofit_only: planForm.nonprofitOnly,
        load_priority: planForm.loadPriority,
        price_monthly_rp: chfInputToRp(planForm.priceMonthlyChf),
        price_yearly_rp: chfInputToRp(planForm.priceYearlyChf),
        included_user_limit: planForm.userUnlimited || planForm.userLimit.trim() === "" ? null : Number(planForm.userLimit),
        included_storage_bytes: planForm.storageUnlimited || planForm.storageGb.trim() === "" ? null : gbInputToBytes(planForm.storageGb),
        included_assistant_credits: planForm.assistantCredits.trim() === "" ? null : Math.max(0, Math.round(Number(planForm.assistantCredits))),
        assistant_cost_cap_rp: chfInputToRp(planForm.assistantCostCapChf),
        sort_order: 0,
        feature_codes: Array.from(planForm.featureCodes),
      };
      // Neue Pläne per POST - ohne Code erzeugt das Backend ihn aus dem Namen.
      const updated = await browserApiFetch<AdminPlan>(
        planForm.isNew ? "/api/admin/plans" : `/api/admin/plans/${encodeURIComponent(planForm.code)}`,
        { method: planForm.isNew ? "POST" : "PUT", body: JSON.stringify(payload) }
      );
      setPlans((current) => [...current.filter((p) => p.code !== updated.code), updated].sort(comparePlans));
      setPlanForm(null);
      showToast(t("planSaved"), "success");
      void loadRebookingTenants();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("planSaveFailed"), "error");
    } finally {
      setPlanBusy(false);
    }
  }

  async function submitFeature(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!featureForm) return;
    setFeatureBusy(true);
    try {
      const payload: AdminFeatureUpdate = {
        name: featureForm.name,
        description: featureForm.description.trim() === "" ? null : featureForm.description.trim(),
        standalone_price_monthly_rp: chfInputToRp(featureForm.priceMonthlyChf),
      };
      const updated = await stepUpFetch<AdminFeature>("catalog-change", `/api/admin/features/${encodeURIComponent(featureForm.code)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      setFeatures((current) => current.map((f) => (f.code === updated.code ? updated : f)));
      setFeatureForm(null);
      showToast(t("featureSaved"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("featureSaveFailed"), "error");
    } finally {
      setFeatureBusy(false);
    }
  }

  async function submitStoragePackage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!storagePackageForm) return;
    setStoragePackageBusy(true);
    try {
      const payload: AdminStoragePackageWrite = {
        name: storagePackageForm.name,
        bytes: gbInputToBytes(storagePackageForm.storageGb),
        price_monthly_rp: chfInputToRp(storagePackageForm.priceMonthlyChf),
        price_yearly_rp: chfInputToRp(storagePackageForm.priceYearlyChf),
        sort_order: 0,
        is_bookable: storagePackageForm.isBookable,
      };
      const updated = await browserApiFetch<AdminStoragePackage>(
        storagePackageForm.isNew
          ? "/api/admin/storage-packages"
          : `/api/admin/storage-packages/${encodeURIComponent(storagePackageForm.code)}`,
        { method: storagePackageForm.isNew ? "POST" : "PUT", body: JSON.stringify(payload) }
      );
      setStoragePackages((current) =>
        [...current.filter((p) => p.code !== updated.code), updated].sort(compareStoragePackages)
      );
      setStoragePackageForm(null);
      showToast(t("packageSaved"), "success");
      void loadRebookingTenants();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("packageSaveFailed"), "error");
    } finally {
      setStoragePackageBusy(false);
    }
  }

  async function deleteCatalogEntry(kind: "plans" | "storage-packages", entry: AdminPlan | AdminStoragePackage) {
    if (entry.tenant_count !== 0) return;
    if (!(await confirm({ message: t("deleteConfirm", { name: entry.name }), confirmLabel: t("delete"), tone: "danger" }))) return;
    try {
      await stepUpFetch("catalog-change", `/api/admin/${kind}/${encodeURIComponent(entry.code)}`, { method: "DELETE" });
      if (kind === "plans") setPlans((current) => current.filter((plan) => plan.code !== entry.code));
      else setStoragePackages((current) => current.filter((pkg) => pkg.code !== entry.code));
      showToast(t("deleted"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("deleteFailed"), "error");
      void reloadCatalog();
    }
  }

  function toggleFeatureCode(code: string) {
    setPlanForm((current) => {
      if (!current) return current;
      const next = new Set(current.featureCodes);
      if (next.has(code)) next.delete(code);
      else next.add(code);
      return { ...current, featureCodes: next };
    });
  }

  const headerAction =
    view === "plans" ? (
      <button type="button" className="button-primary" onClick={() => setPlanForm(emptyPlanForm)}>
        + Neuer Plan
      </button>
    ) : view === "packages" ? (
      <button type="button" className="button-primary" onClick={() => setStoragePackageForm(emptyStoragePackageForm)}>
        + Neues Speicherpaket
      </button>
    ) : null;

  const previewMonthlyRp = planForm ? chfInputToRp(planForm.priceMonthlyChf) : null;

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("description")}</p>
        </div>
        <div className="admin-pricing-header-actions">
          <button type="button" className="button-secondary" onClick={() => void downloadConfig()} disabled={downloadBusy}>
            {t("downloadConfig")}
          </button>
          <button type="button" className="button-secondary" onClick={() => setImportOpen(true)}>
            {t("importConfig")}
          </button>
          {headerAction}
        </div>
      </div>

      <div className="admin-pricing-tabs">
        <FilterTabs
          value={view}
          onChange={setView}
          options={[
            { value: "plans", label: t("tabPlans"), count: plans.length },
            { value: "modules", label: t("tabModules"), count: features.length },
            { value: "packages", label: t("tabStoragePackages"), count: storagePackages.length },
            { value: "rebooking", label: t("tabRebooking"), count: rebookingTenants?.length },
          ]}
        />
      </div>

      {view === "plans" ? (
        <>
          {plans.length === 0 ? (
            <div className="card muted">{t("noPlansYet")}</div>
          ) : (
            <div className="admin-plan-grid">
              {plans.map((plan) => {
                const tone = tones.get(plan.code) ?? "neutral";
                return (
                  <article key={plan.code} className={`card admin-plan-card admin-plan-card-${tone}`}>
                    <div className="admin-plan-card-head">
                      <h2>{plan.name}</h2>
                      <div className="admin-badge-row">
                        {plan.is_featured ? <Badge variant="info">{t("featuredBadge")}</Badge> : null}
                        {plan.nonprofit_only ? <Badge variant="info">{t("nonprofitBadge")}</Badge> : null}
                        {plan.load_priority !== 1 ? (
                          <Badge variant={plan.load_priority === 0 ? "warning" : "info"}>{t(`loadPriority.badge.${plan.load_priority}`)}</Badge>
                        ) : null}
                        <Badge variant={plan.is_bookable ? "success" : "neutral"}>{plan.is_bookable ? t("bookable") : t("notBookable")}</Badge>
                      </div>
                    </div>
                    <p className="muted admin-plan-card-description">{plan.description ?? "\u00a0"}</p>
                    {hasPlanPrice(plan) ? (
                      <div className="admin-plan-card-price">
                        <div>
                          <span className="admin-plan-card-amount">{formatChfShort(plan.price_monthly_rp ?? plan.price_yearly_rp, locale)}</span>
                          <span className="muted"> / {plan.price_monthly_rp !== null ? t("month") : t("year")}</span>
                        </div>
                        <div className="muted">
                          {plan.price_monthly_rp !== null && plan.price_yearly_rp !== null
                            ? t("orPerYear", { price: formatChfShort(plan.price_yearly_rp, locale) })
                            : "\u00a0"}
                        </div>
                      </div>
                    ) : (
                      <div className="admin-plan-card-price">
                        <div>
                          <span className="admin-plan-card-amount">–</span> <span className="muted">{t("noPriceSet")}</span>
                        </div>
                        <div className="muted">{t("individualPerTenant")}</div>
                      </div>
                    )}
                    <dl className="admin-limit-list">
                      <div>
                        <dt>{t("users")}</dt>
                        <dd>{plan.included_user_limit === null ? t("unlimited") : t("upTo", { count: plan.included_user_limit })}</dd>
                      </div>
                      <div>
                        <dt>{t("storage")}</dt>
                        <dd>{plan.included_storage_bytes === null ? t("unlimited") : formatFileSize(plan.included_storage_bytes)}</dd>
                      </div>
                      <div>
                        <dt>{t("assistantCredits")}</dt>
                        <dd>{plan.included_assistant_credits === null ? t("assistantCreditsNone") : t("assistantCreditsValue", { count: plan.included_assistant_credits })}</dd>
                      </div>
                    </dl>
                    <ul className="admin-plan-card-features">
                      {features.map((feature) => {
                        const included = plan.feature_codes.includes(feature.code);
                        return (
                          <li key={feature.code} className={included ? "admin-plan-feature-included" : undefined}>
                            <span className="admin-plan-feature-mark" aria-hidden="true">
                              {included ? "✓" : "–"}
                            </span>
                            <span className="admin-sr-only">{included ? t("includedPrefix") : t("notIncludedPrefix")}</span>
                            {feature.name}
                          </li>
                        );
                      })}
                    </ul>
                    <div className="admin-plan-card-foot">
                      <Link href={`/admin/tenants?plan=${encodeURIComponent(plan.code)}` as Route} className="admin-plan-card-link">
                        {t("tenantCount", { count: plan.tenant_count })} →
                      </Link>
                      <div className="table-actions">
                        <button type="button" className="button-ghost" onClick={() => setPlanForm(planToForm(plan))}>{t("edit")}</button>
                        {plan.tenant_count === 0 && <button type="button" className="button-danger" onClick={() => void deleteCatalogEntry("plans", plan)}>{t("delete")}</button>}
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
          <p className="muted admin-page-footnote">
            {t("nonBookablePlansFootnote")}
          </p>
        </>
      ) : null}

      {view === "modules" ? (
        <>
          <DataTable density="compact" columns={[t("colModule"), t("colAddonPrice"), t("colIncludedIn"), t("colAsAddon"), { key: "tenants", label: t("colTenants"), numeric: true }, ""]} emptyMessage={t("noModulesInCatalog")}>
            {features.map((feature) => {
              const includedIn = plans.filter((plan) => plan.feature_codes.includes(feature.code));
              return (
                <tr key={feature.code}>
                  <td>
                    <div className="admin-module-name">
                      <span className="tenant-module-icon admin-module-icon">
                        <NavIcon name={featureIcon(feature)} />
                      </span>
                      <div>
                        <strong>{feature.name}</strong>
                        {feature.description ? <div className="muted admin-cell-sub">{feature.description}</div> : null}
                      </div>
                    </div>
                  </td>
                  <td>
                    <strong>
                      {feature.standalone_price_monthly_rp === null ? "–" : t("perMonth", { price: formatChfShort(feature.standalone_price_monthly_rp, locale) })}
                    </strong>
                  </td>
                  <td>
                    <div className="admin-badge-row">
                      {includedIn.length === 0 ? <span className="muted">–</span> : null}
                      {includedIn.map((plan) => (
                        <PlanBadge key={plan.code} name={plan.name} tone={tones.get(plan.code) ?? "neutral"} />
                      ))}
                    </div>
                  </td>
                  <td>
                    {feature.standalone_price_monthly_rp === null ? (
                      <span className="admin-status-dot admin-status-dot-off">{t("no")}</span>
                    ) : (
                      <span className="admin-status-dot admin-status-dot-on">{t("bookable")}</span>
                    )}
                  </td>
                  <td className="admin-cell-number num num-end">{feature.tenant_count ?? "–"}</td>
                  <td className="admin-cell-end">
                    <button type="button" className="button-ghost" onClick={() => setFeatureForm(featureToForm(feature))}>
                      {t("edit")}
                    </button>
                  </td>
                </tr>
              );
            })}
          </DataTable>
          <p className="muted admin-page-footnote">
            {t("coreFeatureFootnote")}
          </p>
        </>
      ) : null}

      {view === "packages" ? (
        <>
          <DataTable density="compact"
            columns={[t("colPackage"), { key: "size", label: t("colSize"), numeric: true }, { key: "pricePerYear", label: t("colPricePerYear"), numeric: true }, { key: "pricePerMonth", label: t("colPricePerMonth"), numeric: true }, t("colAvailability"), ""]}
            emptyMessage={t("noPackagesYet")}
          >
            {storagePackages.map((pkg) => (
              <tr key={pkg.code}>
                <td>
                  <strong>{pkg.name}</strong>
                  <div className="muted admin-cell-sub">{t("tenantCount", { count: pkg.tenant_count })}</div>
                </td>
                <td className="num num-end">{formatFileSize(pkg.bytes)}</td>
                <td className="num num-end">{formatRappen(pkg.price_yearly_rp, locale)}</td>
                <td className="num num-end">{formatRappen(pkg.price_monthly_rp, locale)}</td>
                <td>
                  <Badge variant={pkg.is_bookable ? "success" : "neutral"}>{pkg.is_bookable ? t("bookable") : t("notBookable")}</Badge>
                </td>
                <td className="admin-cell-end">
                  <ActionMenu items={[
                    { label: t("edit"), onClick: () => setStoragePackageForm(storagePackageToForm(pkg)) },
                    ...(pkg.tenant_count === 0 ? [{ label: t("delete"), danger: true, onClick: () => void deleteCatalogEntry("storage-packages", pkg) }] : []),
                  ]} />
                </td>
              </tr>
            ))}
          </DataTable>
          <p className="muted admin-page-footnote">{t("storagePackagesFootnote")}</p>
        </>
      ) : null}

      {view === "rebooking" ? (
        <AdminCatalogRebooking
          tenants={rebookingTenants}
          plans={plans}
          storagePackages={storagePackages}
          onTenantSaved={handleRebookedTenant}
        />
      ) : null}

      <AdminCatalogImportModal open={importOpen} onClose={() => setImportOpen(false)} onImported={() => void reloadCatalog()} />

      <Modal
        open={planForm !== null}
        onClose={() => setPlanForm(null)}
        title={planForm?.isNew ? t("newPlan") : t("editPlanNamed", { name: planForm?.name ?? "" })}
        size="wide"
        className="admin-plan-modal"
        header={
          planForm ? (
            <div className="admin-plan-modal-heading">
              <div className="eyebrow">{planForm.isNew ? t("newPlan") : t("editPlan")}</div>
              <input
                className="admin-plan-name-input"
                form="admin-plan-form"
                value={planForm.name}
                onChange={(event) => updatePlanForm({ name: event.target.value })}
                placeholder={t("planNamePlaceholder")}
                aria-label={t("planNamePlaceholder")}
                required
              />
            </div>
          ) : null
        }
        footer={
          <div className="modal-footer-actions">
            <button type="button" className="button-ghost" onClick={() => setPlanForm(null)}>
              {t("cancel")}
            </button>
            <button type="submit" form="admin-plan-form" className="button-primary" disabled={planBusy || !planForm || planForm.name.trim() === ""}>
              {planBusy ? t("saving") : planForm?.isNew ? t("createPlan") : t("save")}
            </button>
          </div>
        }
      >
        {planForm && (
          <form id="admin-plan-form" className="grid admin-abo-layout" onSubmit={submitPlan}>
            <div className="admin-abo-main">
              <section className="admin-form-section">
                <div className="admin-section-title">{t("basics")}</div>
                <div className="admin-plan-availability">
                  <div className="field-stack">
                    <span className="field-label">{t("availability")}</span>
                    <div>
                      <FilterTabs
                        value={planForm.isBookable ? "bookable" : "hidden"}
                        onChange={(value) => updatePlanForm({ isBookable: value === "bookable" })}
                        options={[
                          { value: "bookable", label: t("bookable") },
                          { value: "hidden", label: t("notBookable") },
                        ]}
                      />
                    </div>
                  </div>
                  <p className="field-help">{planForm.isBookable ? t("tenantsCanBookThemselves") : t("onlyAdminCanAssign")}</p>
                </div>
                <div className="field-stack">
                  <label className="admin-inline-check">
                    <input
                      type="checkbox"
                      checked={planForm.isFeatured}
                      onChange={(event) => updatePlanForm({ isFeatured: event.target.checked })}
                    />
                    {t("featuredOnWebsite")}
                  </label>
                  <span className="field-help">{t("featuredOnWebsiteHelp")}</span>
                </div>
                <div className="field-stack">
                  <label className="admin-inline-check">
                    <input
                      type="checkbox"
                      checked={planForm.nonprofitOnly}
                      onChange={(event) => updatePlanForm({ nonprofitOnly: event.target.checked })}
                    />
                    {t("nonprofitOnly")}
                  </label>
                  <span className="field-help">{t("nonprofitOnlyHelp")}</span>
                </div>
                <div className="field-stack">
                  <span className="field-label">{t("loadPriority.label")}</span>
                  <div>
                    <FilterTabs
                      value={String(planForm.loadPriority)}
                      onChange={(value) => updatePlanForm({ loadPriority: Number(value) as LoadPriority })}
                      options={LOAD_PRIORITIES.map((priority) => ({ value: String(priority), label: t(`loadPriority.option.${priority}`) }))}
                    />
                  </div>
                  <span className="field-help">{t(`loadPriority.help.${planForm.loadPriority}`)}</span>
                </div>
                <label className="field-stack">
                  <span className="field-label">{t("description2")}</span>
                  <textarea rows={3} value={planForm.description} onChange={(event) => updatePlanForm({ description: event.target.value })} />
                </label>
              </section>

              <section className="admin-form-section">
                <div className="admin-section-title">{t("price")}</div>
                <PriceFields
                  yearlyChf={planForm.priceYearlyChf}
                  monthlyChf={planForm.priceMonthlyChf}
                  monthlyTouched={planForm.monthlyTouched}
                  yearlyTouched={planForm.yearlyTouched}
                  onChange={(prices) => updatePlanForm(prices)}
                />
                <span className="field-help">
                  {t("priceHelp")}
                </span>
              </section>

              <section className="admin-form-section">
                <div className="admin-section-title">{t("usersAndStorage")}</div>
                <div className="two-col">
                  <div className="field-stack">
                    <span className="field-label">{t("users")}</span>
                    <div className="admin-limit-input">
                      <input
                        type="number"
                        min={1}
                        placeholder={planForm.userUnlimited ? t("unlimited") : t("numberOfUsers")}
                        value={planForm.userUnlimited ? "" : planForm.userLimit}
                        disabled={planForm.userUnlimited}
                        onChange={(event) => updatePlanForm({ userLimit: event.target.value })}
                        aria-label={t("userLimit")}
                      />
                      <label className="admin-inline-check">
                        <input type="checkbox" checked={planForm.userUnlimited} onChange={(event) => updatePlanForm({ userUnlimited: event.target.checked })} />
                        {t("unlimitedLower")}
                      </label>
                    </div>
                  </div>
                  <div className="field-stack">
                    <span className="field-label">{t("storageGb")}</span>
                    <div className="admin-limit-input">
                      <input
                        type="number"
                        min={0.01}
                        step="any"
                        placeholder={planForm.storageUnlimited ? t("unlimited") : t("storageInGb")}
                        value={planForm.storageUnlimited ? "" : planForm.storageGb}
                        disabled={planForm.storageUnlimited}
                        onChange={(event) => updatePlanForm({ storageGb: event.target.value })}
                        aria-label={t("storageLimitInGb")}
                      />
                      <label className="admin-inline-check">
                        <input
                          type="checkbox"
                          checked={planForm.storageUnlimited}
                          onChange={(event) => updatePlanForm({ storageUnlimited: event.target.checked })}
                        />
                        {t("unlimitedLower")}
                      </label>
                    </div>
                  </div>
                </div>
                <span className="field-help">{t("storageLimitHelp")}</span>
                <label className="field-stack">
                  <span className="field-label">{t("assistantCredits")}</span>
                  <input
                    type="number"
                    min={0}
                    step={1}
                    placeholder={t("assistantCreditsNone")}
                    value={planForm.assistantCredits}
                    onChange={(event) => updatePlanForm({ assistantCredits: event.target.value })}
                  />
                  <span className="field-help">{t("assistantCreditsHelp")}</span>
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("assistantCostCap")}</span>
                  <input
                    type="number"
                    min={0}
                    step={0.01}
                    placeholder={t("assistantCostCapNone")}
                    value={planForm.assistantCostCapChf}
                    onChange={(event) => updatePlanForm({ assistantCostCapChf: event.target.value })}
                  />
                  <span className="field-help">{t("assistantCostCapHelp")}</span>
                </label>
              </section>

              <section className="admin-form-section">
                <div className="admin-section-title">
                  {t("includedModules")}{" "}
                  <HelpPopover topic={t("includedModules")}>{t("planChangeAffectsTenantsHelp")}</HelpPopover>
                </div>
                {!planForm.isNew ? <span className="field-help">{t("planChangeAffectsTenants")}</span> : null}
                {features.length === 0 ? (
                  <div className="muted">{t("noModulesInCatalog")}</div>
                ) : (
                  <div className="admin-module-options">
                    {features.map((feature) => {
                      const checked = planForm.featureCodes.has(feature.code);
                      return (
                        <label key={feature.code} className={checked ? "admin-module-option admin-module-option-checked" : "admin-module-option"}>
                          <input type="checkbox" checked={checked} onChange={() => toggleFeatureCode(feature.code)} />
                          <span>
                            <strong>{feature.name}</strong>
                            {feature.description ? <span className="muted">{feature.description}</span> : null}
                          </span>
                        </label>
                      );
                    })}
                  </div>
                )}
              </section>
            </div>

            <aside className="admin-abo-side">
              <div className="admin-section-title">{t("previewForTenant")}</div>
              <div className="card admin-plan-preview">
                <Badge variant={planForm.isBookable ? "success" : "neutral"}>{planForm.isBookable ? t("bookable") : t("notBookable")}</Badge>
                <div className="admin-plan-preview-name">{planForm.name.trim() || t("newPlan")}</div>
                <dl className="admin-plan-preview-stats">
                  <div>
                    <dt>{t("monthlyPrice")}</dt>
                    <dd>{previewMonthlyRp === null ? t("notSetYet") : t("perMonth", { price: formatChfShort(previewMonthlyRp, locale) })}</dd>
                  </div>
                  <div>
                    <dt>{t("usersShort")}</dt>
                    <dd>{planForm.userUnlimited || planForm.userLimit.trim() === "" ? t("unlimitedLower") : planForm.userLimit}</dd>
                  </div>
                  <div>
                    <dt>{t("storage")}</dt>
                    <dd>{planForm.storageUnlimited || planForm.storageGb.trim() === "" ? t("unlimitedLower") : t("gbValue", { value: planForm.storageGb })}</dd>
                  </div>
                </dl>
              </div>
              <div className="admin-section-title">{t("tenantsWithThisPlan")}</div>
              {planForm.isNew || (planTenants !== null && planTenants.length === 0) ? (
                <p className="muted admin-side-note">{t("notAssignedToAnyTenant")}</p>
              ) : planTenants === null ? (
                <p className="muted admin-side-note">{t("loading")}</p>
              ) : (
                <ul className="admin-plan-tenant-list">
                  {planTenants.map((tenant) => (
                    <li key={tenant.id}>
                      <AdminAvatar name={tenant.name} imageUrl={tenant.profile_image_url} toneKey={tenant.id} size="sm" />
                      <span>{tenant.name}</span>
                    </li>
                  ))}
                </ul>
              )}
            </aside>
          </form>
        )}
      </Modal>

      <Modal
        open={featureForm !== null}
        onClose={() => setFeatureForm(null)}
        title={featureForm ? t("editFeatureNamed", { name: featureForm.name }) : t("editFeature")}
        size="default"
      >
        {featureForm && (
          <form className="grid" onSubmit={submitFeature}>
            <label className="field-stack">
              <span className="field-label">{t("name")}</span>
              <input
                value={featureForm.name}
                onChange={(event) => setFeatureForm((current) => (current ? { ...current, name: event.target.value } : current))}
                required
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("description2")}</span>
              <input
                value={featureForm.description}
                onChange={(event) => setFeatureForm((current) => (current ? { ...current, description: event.target.value } : current))}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("addonPricePerMonth")}</span>
              <input
                type="number"
                min={0}
                step="0.05"
                value={featureForm.priceMonthlyChf}
                onChange={(event) => setFeatureForm((current) => (current ? { ...current, priceMonthlyChf: event.target.value } : current))}
              />
              <span className="field-help">{t("addonPriceHelp")}</span>
            </label>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setFeatureForm(null)}>
                {t("cancel")}
              </button>
              <button type="submit" className="button-primary" disabled={featureBusy}>
                {featureBusy ? t("saving") : t("save")}
              </button>
            </div>
          </form>
        )}
      </Modal>

      <Modal
        open={storagePackageForm !== null}
        onClose={() => setStoragePackageForm(null)}
        title={storagePackageForm?.isNew ? t("createStoragePackage") : t("editStoragePackageNamed", { name: storagePackageForm?.name ?? "" })}
        size="default"
      >
        {storagePackageForm && (
          <form className="grid" onSubmit={submitStoragePackage}>
            <div className="two-col">
              <label className="field-stack">
                <span className="field-label">{t("name")}</span>
                <input
                  value={storagePackageForm.name}
                  onChange={(event) => setStoragePackageForm((current) => (current ? { ...current, name: event.target.value } : current))}
                  required
                />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("sizeGb")}</span>
                <input
                  type="number"
                  min={0.01}
                  step="any"
                  value={storagePackageForm.storageGb}
                  onChange={(event) =>
                    setStoragePackageForm((current) => (current ? { ...current, storageGb: event.target.value } : current))
                  }
                  required
                />
              </label>
            </div>
            <div className="field-stack">
              <span className="field-label">{t("availability")}</span>
              <div>
                <FilterTabs
                  value={storagePackageForm.isBookable ? "bookable" : "hidden"}
                  onChange={(value) =>
                    setStoragePackageForm((current) => (current ? { ...current, isBookable: value === "bookable" } : current))
                  }
                  options={[
                    { value: "bookable", label: t("bookable") },
                    { value: "hidden", label: t("notBookable") },
                  ]}
                />
              </div>
              <span className="field-help">{storagePackageForm.isBookable ? t("packageBookableHelp") : t("packageNotBookableHelp")}</span>
            </div>
            <PriceFields
              yearlyChf={storagePackageForm.priceYearlyChf}
              monthlyChf={storagePackageForm.priceMonthlyChf}
              monthlyTouched={storagePackageForm.monthlyTouched}
              yearlyTouched={storagePackageForm.yearlyTouched}
              onChange={(prices) => setStoragePackageForm((current) => (current ? { ...current, ...prices } : current))}
            />
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setStoragePackageForm(null)}>
                {t("cancel")}
              </button>
              <button type="submit" className="button-primary" disabled={storagePackageBusy}>
                {storagePackageBusy ? t("saving") : t("save")}
              </button>
            </div>
          </form>
        )}
      </Modal>
    </div>
  );
}

type PriceFieldsValue = { priceYearlyChf: string; priceMonthlyChf: string; monthlyTouched: boolean; yearlyTouched: boolean };

/** Monats- und Jahrespreis berechnen sich gegenseitig (Monat = Jahr / 12 + 20 %), solange der
 * andere Wert nicht von Hand gesetzt wurde; Leeren schaltet die Berechnung wieder ein. Fehlt beim
 * Speichern einer, ergänzt ihn das Backend nach derselben Regel. */
function PriceFields({
  yearlyChf,
  monthlyChf,
  monthlyTouched,
  yearlyTouched,
  onChange,
}: {
  yearlyChf: string;
  monthlyChf: string;
  monthlyTouched: boolean;
  yearlyTouched: boolean;
  onChange: (value: PriceFieldsValue) => void;
}) {
  const t = useTranslations("admin.pricing");
  return (
    <div className="two-col">
      <label className="field-stack">
        <span className="field-label">{t("yearlyPriceChf")}</span>
        <input
          type="number"
          min={0}
          step="0.05"
          value={yearlyChf}
          onChange={(event) =>
            onChange({
              priceYearlyChf: event.target.value,
              priceMonthlyChf: monthlyTouched ? monthlyChf : suggestMonthlyChf(event.target.value),
              monthlyTouched,
              // Leeren schaltet die Berechnung aus dem Monatspreis wieder ein
              yearlyTouched: event.target.value.trim() !== "",
            })
          }
        />
      </label>
      <label className="field-stack">
        <span className="field-label">{t("monthlyPriceChf")}</span>
        <input
          type="number"
          min={0}
          step="0.05"
          value={monthlyChf}
          onChange={(event) =>
            onChange({
              priceYearlyChf: yearlyTouched ? yearlyChf : suggestYearlyChf(event.target.value),
              priceMonthlyChf: event.target.value,
              // Leeren schaltet den automatischen Vorschlag wieder ein.
              monthlyTouched: event.target.value.trim() !== "",
              yearlyTouched,
            })
          }
        />
      </label>
    </div>
  );
}
