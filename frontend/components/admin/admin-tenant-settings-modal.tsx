"use client";

import { DragEvent, FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import {
  AdminAvatar,
  clampDiscountPercent,
  discountPercentForPrice,
  estimateSubscriptionCost,
  formatChfShort,
  hasPlanPrice,
  PlanBadge,
  planTones,
  BillingCycleToggle,
  PlanOption,
} from "@/components/admin/admin-plan-utils";
import { AdminUserCreateModal } from "@/components/admin/admin-user-create-modal";
import { MfaAdminModal } from "@/components/security/mfa-admin-modal";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { Tabs } from "@/components/ui/tabs";
import { StatusBanner } from "@/components/ui/status-banner";
import { AdminTenantVerificationPanel } from "@/components/admin/admin-identity-verification";
import { AdminTenantNonprofitPanel } from "@/components/admin/admin-nonprofit";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import { useConfirm } from "@/contexts/confirm-context";
import { formatFileSize, formatPercentNumber, formatTimestampDate } from "@/lib/utils/format";
import { CATEGORY_COLORS, categoryHints, categoryLabels, formatPercent, StorageQuotaComposition } from "@/components/storage/storage-usage-view";
import { PROFILE_IMAGE_ACCEPT, profileImageErrorMessage, profileImageProblem } from "@/lib/utils/profile-image";
import { primarySystemRole } from "@/components/users/user-form-shared";
import { rolesLabel } from "@/lib/permissions";
import {
  AdminFeature,
  AdminPlan,
  AdminStoragePackage,
  AdminTenantStoragePackageItem,
  AdminTenantSubscriptionUpdate,
  AdminTenantSummary,
  AdminTenantUser,
  StorageUsageRead,
  TenantCleanupCategory,
  TenantCleanupCounts,
} from "@/types/api";
import { Select } from "@/components/ui/select";

type Props = {
  open: boolean;
  onClose: () => void;
  tenant: AdminTenantSummary | null;
  onSaved: (tenant: AdminTenantSummary) => void;
  /** Detailseite /admin/tenants/[id]: genau einen Tab ohne Modal-Rahmen zeigen (Admin-Redesign §5.2).
   *  Geladen wird dann nur, was dieser Tab braucht (die Benutzerliste ist auditiert). */
  embeddedTab?: SettingsTab;
  /** support-Admin: Schreibknöpfe deaktiviert (das Backend lehnt ohnehin mit 403 ab). */
  readOnly?: boolean;
};

type TenantFormState = {
  name: string;
  profileImage: File | null;
  profileImageUrl: string | null;
  showOnWebsite: boolean;
};

const emptyTenantForm: TenantFormState = { name: "", profileImage: null, profileImageUrl: null, showOnWebsite: false };

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

// `t` ist immer ein useTranslations("admin")-Translator - siehe section-tabs.ts (dashboardTabs(t)
// etc.) fuer dasselbe Muster bei reinen Modul-Konstanten ohne eigene Komponente.
export function getRoleOptions(t: TFunc): { code: string; label: string }[] {
  return [
    { code: "reader", label: t("roleOptions.reader") },
    { code: "kassier", label: t("roleOptions.kassier") },
    { code: "writer", label: t("roleOptions.writer") },
    { code: "admin", label: t("roleOptions.admin") }
  ];
}

function getCleanupCategories(t: TFunc): { key: TenantCleanupCategory; title: string; description: string }[] {
  return [
    { key: "protocols", title: t("tenantModal.cleanup.categories.protocols.title"), description: t("tenantModal.cleanup.categories.protocols.description") },
    { key: "list_entries", title: t("tenantModal.cleanup.categories.list_entries.title"), description: t("tenantModal.cleanup.categories.list_entries.description") },
    { key: "lists_full", title: t("tenantModal.cleanup.categories.lists_full.title"), description: t("tenantModal.cleanup.categories.lists_full.description") },
    { key: "events", title: t("tenantModal.cleanup.categories.events.title"), description: t("tenantModal.cleanup.categories.events.description") },
    { key: "todos", title: t("tenantModal.cleanup.categories.todos.title"), description: t("tenantModal.cleanup.categories.todos.description") },
    { key: "participants", title: t("tenantModal.cleanup.categories.participants.title"), description: t("tenantModal.cleanup.categories.participants.description") },
    { key: "documents", title: t("tenantModal.cleanup.categories.documents.title"), description: t("tenantModal.cleanup.categories.documents.description") },
  ];
}

export type SettingsTab = "stammdaten" | "abo" | "benutzer" | "aufraeumen" | "speicher" | "verifizierung";

export function AdminTenantSettingsModal({ open, onClose, tenant, onSaved, embeddedTab, readOnly = false }: Props) {
  const t = useTranslations("admin");
  const locale = useLocale();
  const tNav = useTranslations("nav");
  const tCommon = useTranslations("common");
  const tStorage = useTranslations("storage");
  const storageHints = categoryHints(tStorage);
  const storageLabels = categoryLabels(tStorage);
  const roleOptions = useMemo(() => getRoleOptions(t), [t]);
  const cleanupCategories = useMemo(() => getCleanupCategories(t), [t]);
  const showToast = useToast();
  const confirm = useConfirm();
  const [activeTab, setActiveTab] = useState<SettingsTab>(embeddedTab ?? "stammdaten");
  // Im eingebetteten Modus nur laden, was der Tab braucht.
  const needs = (tab: SettingsTab) => !embeddedTab || embeddedTab === tab;
  const [tenantForm, setTenantForm] = useState<TenantFormState>(emptyTenantForm);
  const [tenantBusy, setTenantBusy] = useState(false);
  const [profilePreviewUrl, setProfilePreviewUrl] = useState<string | null>(null);
  const [dropActive, setDropActive] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [tenantUsers, setTenantUsers] = useState<AdminTenantUser[]>([]);
  const [usersLoading, setUsersLoading] = useState(false);
  const [userSearch, setUserSearch] = useState("");
  // Die Benutzer eines Mandanten sind ganz geladen (Plan-Limit): Suche im Browser, nie in der URL.
  const shownTenantUsers = useMemo(() => {
    const needle = userSearch.trim().toLocaleLowerCase();
    if (!needle) return tenantUsers;
    return tenantUsers.filter((u) => `${u.display_name} ${u.email ?? ""}`.toLocaleLowerCase().includes(needle));
  }, [tenantUsers, userSearch]);
  const [mfaModalUser, setMfaModalUser] = useState<AdminTenantUser | null>(null);
  const [addUserOpen, setAddUserOpen] = useState(false);

  const [cleanupCounts, setCleanupCounts] = useState<TenantCleanupCounts | null>(null);
  const [cleanupLoading, setCleanupLoading] = useState(false);
  const [cleanupSelected, setCleanupSelected] = useState<Set<TenantCleanupCategory>>(new Set());
  const [cleanupConfirmName, setCleanupConfirmName] = useState("");
  const [cleanupBusy, setCleanupBusy] = useState(false);
  const [cleanupLastResult, setCleanupLastResult] = useState<TenantCleanupCounts | null>(null);

  const [storageUsage, setStorageUsage] = useState<StorageUsageRead | null>(null);
  const [storageLoading, setStorageLoading] = useState(false);

  const [featureCatalog, setFeatureCatalog] = useState<AdminFeature[]>([]);
  const [selectedFeatures, setSelectedFeatures] = useState<Set<string>>(new Set());

  const [planCatalog, setPlanCatalog] = useState<AdminPlan[]>([]);
  const [subscriptionForm, setSubscriptionForm] = useState<AdminTenantSubscriptionUpdate>({
    plan_code: null,
    billing_cycle: "monthly",
    user_limit_override: null,
    discount_percent: 0,
    billing_note: null,
    billing_start_date: null,
    contract_ends_on: null,
  });
  const [subscriptionBusy, setSubscriptionBusy] = useState(false);
  // Eingabe während des Tippens; ohne Fokus zeigen beide Felder den gespeicherten Rabatt.
  const [discountDraft, setDiscountDraft] = useState<{ field: "percent" | "price"; value: string } | null>(null);

  const [storagePackageCatalog, setStoragePackageCatalog] = useState<AdminStoragePackage[]>([]);
  const [packageToAdd, setPackageToAdd] = useState("");
  const [packagesBusy, setPackagesBusy] = useState(false);

  // Nur beim Öffnen bzw. Wechsel des Mandanten auf den ersten Tab springen - nicht nach jedem
  // Speichern (onSaved reicht ein neues tenant-Objekt herein).
  useEffect(() => {
    if (open) setActiveTab(embeddedTab ?? "stammdaten");
  }, [open, tenant?.id, embeddedTab]);

  // Vorschau des gewählten, noch nicht gespeicherten Profilbilds.
  useEffect(() => {
    if (!tenantForm.profileImage) {
      setProfilePreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(tenantForm.profileImage);
    setProfilePreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [tenantForm.profileImage]);

  useEffect(() => {
    if (!open || !tenant) {
      return;
    }
    setTenantForm({
      name: tenant.name,
      showOnWebsite: tenant.show_on_website,
      profileImage: null,
      profileImageUrl: tenant.profile_image_url
    });

    if (needs("benutzer")) void loadTenantUsers(tenant.id);

    setCleanupSelected(new Set());
    setCleanupConfirmName("");
    setCleanupLastResult(null);
    if (needs("aufraeumen")) void loadCleanupPreview(tenant.id);

    if (needs("speicher")) void loadStorageUsage(tenant.id);

    // Angehakt = Zusatzmodule; Plan-Module kommen aus dem Plan (Planwechsel führt sie nach)
    setSelectedFeatures(new Set(tenant.addon_features));
    if (needs("abo")) void loadFeatureCatalog();

    setSubscriptionForm({
      plan_code: tenant.plan_code,
      billing_cycle: tenant.billing_cycle,
      user_limit_override: tenant.user_limit_override,
      discount_percent: tenant.discount_percent,
      billing_note: tenant.billing_note,
      billing_start_date: tenant.billing_start_date,
      contract_ends_on: tenant.contract_ends_on,
    });
    if (needs("abo") || needs("speicher")) void loadPlanCatalog();

    setPackageToAdd("");
    if (needs("speicher")) void loadStoragePackageCatalog();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, tenant, embeddedTab]);

  async function loadStoragePackageCatalog() {
    try {
      // Nicht buchbare Pakete (z.B. nach einem Katalog-Import mit Überschreiben) können nicht
      // mehr neu zugebucht werden; bestehende Zuweisungen bleiben oben in der Liste sichtbar.
      const result = (await browserApiFetch<AdminStoragePackage[]>("/api/admin/storage-packages")).filter((pkg) => pkg.is_bookable);
      setStoragePackageCatalog(result);
      setPackageToAdd((current) => current || (result[0]?.code ?? ""));
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.storagePackageCatalogLoadFailed"), "error");
    }
  }

  // Im GUI wird jedes Paket einzeln hinzugefügt/entfernt; das Backend speichert weiterhin
  // eine Anzahl pro Paket, deshalb wird hier nur quantity +1 / -1 gerechnet.
  async function changeStoragePackage(packageCode: string, delta: 1 | -1) {
    if (!tenant || !packageCode) return;
    const quantities = new Map(tenant.assigned_storage_packages.map((p) => [p.package_code, p.quantity]));
    quantities.set(packageCode, (quantities.get(packageCode) ?? 0) + delta);
    const items: AdminTenantStoragePackageItem[] = Array.from(quantities)
      .filter(([, quantity]) => quantity > 0)
      .map(([package_code, quantity]) => ({ package_code, quantity }));
    setPackagesBusy(true);
    try {
      const updated = await browserApiFetch<AdminTenantSummary>(`/api/admin/tenants/${tenant.id}/storage-packages`, {
        method: "PUT",
        body: JSON.stringify({ items }),
      });
      onSaved(updated);
      showToast(delta > 0 ? t("tenantModal.toasts.packageAdded") : t("tenantModal.toasts.packageRemoved"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.packagesSaveFailed"), "error");
    } finally {
      setPackagesBusy(false);
    }
  }

  async function loadFeatureCatalog() {
    try {
      const result = await browserApiFetch<AdminFeature[]>("/api/admin/features");
      setFeatureCatalog(result);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.featureCatalogLoadFailed"), "error");
    }
  }

  async function loadPlanCatalog() {
    try {
      const result = await browserApiFetch<AdminPlan[]>("/api/admin/plans");
      setPlanCatalog(result);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.planCatalogLoadFailed"), "error");
    }
  }

  const tones = useMemo(() => planTones(planCatalog), [planCatalog]);
  const selectedPlan = planCatalog.find((plan) => plan.code === subscriptionForm.plan_code);
  const planFeatureCodes = useMemo(() => new Set(selectedPlan?.feature_codes ?? []), [selectedPlan]);
  // Zusatzmodule = gebucht, aber nicht im gewählten Plan enthalten.
  const addOnFeatures = featureCatalog.filter(
    (feature) => selectedFeatures.has(feature.code) && !planFeatureCodes.has(feature.code) && feature.standalone_price_monthly_rp !== null
  );
  const cost = estimateSubscriptionCost({
    plan: selectedPlan,
    cycle: subscriptionForm.billing_cycle,
    addOns: addOnFeatures,
    discountPercent: subscriptionForm.discount_percent,
  });
  const cycleUnit = subscriptionForm.billing_cycle === "monthly" ? t("tenantModal.cycleUnit.monthly") : t("tenantModal.cycleUnit.yearly");

  async function submitSubscription(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!tenant) return;
    setSubscriptionBusy(true);
    try {
      const subscribed = await browserApiFetch<AdminTenantSummary>(`/api/admin/tenants/${tenant.id}/subscription`, {
        method: "PATCH",
        body: JSON.stringify(subscriptionForm),
      });
      // Module als Full-Replace: Plan-Module sind immer dabei, Zusatzmodule nur wenn angehakt.
      // Was der Planwechsel auf «nur lesen» gesetzt hat, bleibt so (Daten bleiben lesbar).
      const enabledCodes = Array.from(new Set([...selectedFeatures, ...planFeatureCodes]));
      const readOnlyCodes = (subscribed?.read_only_features ?? tenant.read_only_features).filter((code) => !enabledCodes.includes(code));
      const updated = await browserApiFetch<AdminTenantSummary>(`/api/admin/tenants/${tenant.id}/features`, {
        method: "PUT",
        body: JSON.stringify({ enabled_codes: enabledCodes, read_only_codes: readOnlyCodes }),
      });
      onSaved(updated);
      setSelectedFeatures(new Set(updated.addon_features));
      showToast(t("tenantModal.toasts.subscriptionSaved"), "success");
    } catch (error) {
      // hocX Nonprofit: Backend lehnt Nonprofit-Pläne ohne Zulassung + Verifizierung mit festem Code ab
      const message = error instanceof Error ? error.message : "";
      showToast(
        message === "nonprofit_plan_not_allowed" ? t("tenantModal.plan.nonprofitNotAllowed") : message || t("tenantModal.toasts.subscriptionSaveFailed"),
        "error",
      );
    } finally {
      setSubscriptionBusy(false);
    }
  }

  function toggleFeature(code: string) {
    setSelectedFeatures((current) => {
      const next = new Set(current);
      if (next.has(code)) {
        next.delete(code);
      } else {
        next.add(code);
      }
      return next;
    });
  }

  async function loadStorageUsage(tenantId: string) {
    setStorageLoading(true);
    try {
      const result = await browserApiFetch<StorageUsageRead>(`/api/admin/tenants/${tenantId}/storage`);
      setStorageUsage(result);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.storageLoadFailed"), "error");
    } finally {
      setStorageLoading(false);
    }
  }

  async function loadCleanupPreview(tenantId: string) {
    setCleanupLoading(true);
    try {
      const result = await browserApiFetch<TenantCleanupCounts>(`/api/admin/tenants/${tenantId}/cleanup/preview`);
      setCleanupCounts(result);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.previewLoadFailed"), "error");
    } finally {
      setCleanupLoading(false);
    }
  }

  function toggleCleanupCategory(key: TenantCleanupCategory) {
    setCleanupSelected((current) => {
      const next = new Set(current);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
  }

  const allCleanupSelected = cleanupCategories.every((category) => cleanupSelected.has(category.key));

  function toggleAllCleanupCategories() {
    setCleanupSelected(allCleanupSelected ? new Set() : new Set(cleanupCategories.map((category) => category.key)));
  }

  const cleanupNameMatches = !!tenant && cleanupConfirmName.trim() === tenant.name;

  async function submitCleanup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!tenant || cleanupSelected.size === 0 || !cleanupNameMatches) return;
    if (
      !(await confirm({
        message: t("tenantModal.cleanup.confirmMessage", { count: cleanupSelected.size, tenant: tenant.name }),
        tone: "danger",
        confirmLabel: t("tenantModal.cleanup.confirmFinalDelete")
      }))
    )
      return;
    setCleanupBusy(true);
    try {
      const result = await stepUpFetch<TenantCleanupCounts>("tenant-delete", `/api/admin/tenants/${tenant.id}/cleanup`, {
        method: "POST",
        body: JSON.stringify({ categories: Array.from(cleanupSelected), confirm_name: cleanupConfirmName.trim() })
      });
      setCleanupLastResult(result);
      setCleanupSelected(new Set());
      setCleanupConfirmName("");
      showToast(t("tenantModal.toasts.cleanupDone"), "success");
      void loadCleanupPreview(tenant.id);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.cleanupFailed"), "error");
    } finally {
      setCleanupBusy(false);
    }
  }

  async function loadTenantUsers(tenantId: string) {
    setUsersLoading(true);
    try {
      const result = await browserApiFetch<AdminTenantUser[]>(`/api/admin/tenants/${tenantId}/users`);
      setTenantUsers(result);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.usersLoadFailed"), "error");
    } finally {
      setUsersLoading(false);
    }
  }

  function pickProfileImage(file: File | null | undefined) {
    if (!file) return;
    const problem = profileImageProblem(file);
    if (problem) {
      showToast(tCommon(`profileImage.${problem}`), "error");
      return;
    }
    setTenantForm((current) => ({ ...current, profileImage: file }));
  }

  function handleProfileDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDropActive(false);
    pickProfileImage(event.dataTransfer.files?.[0]);
  }

  async function submitTenant(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!tenant) return;
    setTenantBusy(true);
    try {
      const formData = new FormData();
      formData.append("name", tenantForm.name);
      if (tenantForm.profileImage) {
        formData.append("profile_image", tenantForm.profileImage);
      }
      let updated = await browserApiFetch<AdminTenantSummary>(`/api/admin/tenants/${tenant.id}`, {
        method: "PATCH",
        body: formData
      });
      if (updated.show_on_website !== tenantForm.showOnWebsite) {
        updated = await browserApiFetch<AdminTenantSummary>(`/api/admin/tenants/${tenant.id}/website-listing`, {
          method: "PUT",
          body: JSON.stringify({ show_on_website: tenantForm.showOnWebsite })
        });
      }
      setTenantForm((current) => ({ ...current, profileImage: null, profileImageUrl: updated.profile_image_url }));
      showToast(t("tenantModal.toasts.tenantSaved"), "success");
      onSaved(updated);
    } catch (error) {
      showToast(profileImageErrorMessage(error, tCommon) ?? (error instanceof Error ? error.message : t("tenantModal.toasts.tenantSaveFailed")), "error");
    } finally {
      setTenantBusy(false);
    }
  }

  // Setzt genau eine Standardrolle (ersetzt alle Rollen des Kontos, z. B. "Admin" im Notfall);
  // eigene Rollen verwaltet der Mandant selbst.
  async function changeUserRole(userId: string, roleCode: string) {
    if (!tenant) return;
    const previous = tenantUsers;
    // Rollenwechsel ändert die Rechte sofort: vorher bestätigen (Admin-Redesign §1.3).
    const target = tenantUsers.find((u) => u.user_id === userId);
    const roleLabel = roleOptions.find((option) => option.code === roleCode)?.label ?? roleCode;
    if (!(await confirm({ message: t("tenantModal.toasts.roleChangeConfirm", { name: target?.display_name ?? "", role: roleLabel }), confirmLabel: t("tenantModal.toasts.roleChangeConfirmLabel") }))) return;
    try {
      const updated = await stepUpFetch<AdminTenantUser>("user-manage", `/api/admin/tenants/${tenant.id}/users/${userId}`, {
        method: "PUT",
        body: JSON.stringify({ role_code: roleCode })
      });
      setTenantUsers((current) => current.map((u) => (u.user_id === userId ? updated : u)));
      showToast(t("tenantModal.toasts.roleChanged"), "success");
    } catch (error) {
      setTenantUsers(previous);
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.roleChangeFailed"), "error");
    }
  }

  async function removeUser(userId: string, displayName: string) {
    if (!tenant) return;
    if (
      !(await confirm({
        message: t("tenantModal.toasts.userDeleteConfirm", { name: displayName }),
        tone: "danger",
        confirmLabel: t("tenantModal.table.delete")
      }))
    )
      return;
    try {
      await stepUpFetch("user-manage", `/api/admin/tenants/${tenant.id}/users/${userId}`, { method: "DELETE" });
      setTenantUsers((current) => current.filter((u) => u.user_id !== userId));
      showToast(t("tenantModal.toasts.userDeleted"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("tenantModal.toasts.userDeleteFailed"), "error");
    }
  }


  if (!tenant) {
    return null;
  }

  const storageQuota = storageUsage?.quota_bytes ?? null;
  const storageTotal = storageUsage?.total_bytes ?? tenant.storage_used_bytes;
  const storageBarTotal = storageQuota !== null && storageQuota > storageTotal ? storageQuota : storageTotal;
  const visibleCategories = storageUsage?.categories.filter((category) => category.bytes > 0) ?? [];
  const effectiveUserLimit = subscriptionForm.user_limit_override ?? selectedPlan?.included_user_limit ?? null;
  const effectiveStorageLimit =
    selectedPlan?.included_storage_bytes == null && tenant.package_storage_bytes === 0
      ? null
      : (selectedPlan?.included_storage_bytes ?? 0) + tenant.package_storage_bytes;

  const closeButton = embeddedTab ? null : (
    <button type="button" className="button-ghost" onClick={onClose}>
      {t("tenantModal.close")}
    </button>
  );

  const footer =
    activeTab === "stammdaten" ? (
      <div className="modal-footer-actions">
        {closeButton}
        <button type="submit" form="admin-tenant-stammdaten" className="button-primary" disabled={tenantBusy || readOnly}>
          {tenantBusy ? t("tenantModal.saving") : t("tenantModal.save")}
        </button>
      </div>
    ) : activeTab === "abo" ? (
      <>
        <span className="muted">
          {cost.totalRp === null ? t("tenantModal.planWithoutPrice") : t("tenantModal.total", { amount: formatChfShort(cost.totalRp, locale), unit: cycleUnit })}
        </span>
        <div className="modal-footer-actions">
          {closeButton}
          <button type="submit" form="admin-tenant-abo" className="button-primary" disabled={subscriptionBusy || readOnly}>
            {subscriptionBusy ? t("tenantModal.saving") : t("tenantModal.saveSubscription")}
          </button>
        </div>
      </>
    ) : (
      <div className="modal-footer-actions">{closeButton}</div>
    );

  const mfaModal = (
    <>
    <AdminUserCreateModal
      open={addUserOpen}
      onClose={() => setAddUserOpen(false)}
      onCreated={() => void loadTenantUsers(tenant.id)}
      fixedTenant={{ id: tenant.id, name: tenant.name }}
    />
    <MfaAdminModal
      open={!!mfaModalUser}
      onClose={() => setMfaModalUser(null)}
      title={mfaModalUser ? t("tenantModal.mfaTitle", { name: mfaModalUser.display_name }) : t("tenantModal.mfaTitleFallback")}
      loadPath={mfaModalUser ? `/api/admin/users/${mfaModalUser.user_id}/mfa` : null}
      deletePathBase={mfaModalUser ? `/api/admin/users/${mfaModalUser.user_id}/mfa/factors` : null}
    />
    </>
  );

  const tabs = [
          {
            id: "stammdaten",
            label: t("tenantModal.tabs.masterData"),
            content: (
              <form id="admin-tenant-stammdaten" className="grid admin-tenant-form" onSubmit={submitTenant}>
                <label className="field-stack">
                  <span className="field-label">{t("tenantModal.fields.tenantName")}</span>
                  <input value={tenantForm.name} onChange={(event) => setTenantForm((current) => ({ ...current, name: event.target.value }))} required />
                  {/* 1.12: verifizierter Name ist für die Organisation gesperrt, hier ist der Support-Weg */}
                  {tenant?.identity_verified_at ? <span className="field-help">{t("tenantModal.fields.tenantNameVerifiedHelp")}</span> : null}
                </label>
                <div className="field-stack">
                  <span className="field-label">{t("tenantModal.fields.profileImage")}</span>
                  <div
                    className={dropActive ? "admin-image-drop admin-image-drop-active" : "admin-image-drop"}
                    onDragOver={(event) => {
                      event.preventDefault();
                      setDropActive(true);
                    }}
                    onDragLeave={() => setDropActive(false)}
                    onDrop={handleProfileDrop}
                  >
                    <AdminAvatar name={tenant.name} imageUrl={profilePreviewUrl ?? tenantForm.profileImageUrl} toneKey={tenant.id} size="lg" />
                    <div>
                      <div>
                        {tenantForm.profileImage ? t("tenantModal.fields.profileImageSelected", { filename: tenantForm.profileImage.name }) : t("tenantModal.fields.dragHint")}
                        <button type="button" className="admin-inline-link" onClick={() => fileInputRef.current?.click()}>
                          {tenantForm.profileImage ? t("tenantModal.fields.chooseOther") : t("tenantModal.fields.chooseFile")}
                        </button>
                      </div>
                      <div className="muted">{t("tenantModal.fields.imageHint")}</div>
                    </div>
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept={PROFILE_IMAGE_ACCEPT}
                      className="admin-image-drop-input"
                      aria-label={t("tenantModal.fields.profileImageAria")}
                      onChange={(event) => pickProfileImage(event.target.files?.[0])}
                    />
                  </div>
                </div>
                <div className="field-stack">
                  <label className="admin-inline-check">
                    <input
                      type="checkbox"
                      checked={tenantForm.showOnWebsite}
                      onChange={(event) => setTenantForm((current) => ({ ...current, showOnWebsite: event.target.checked }))}
                    />
                    {t("tenantModal.fields.showOnWebsite")}
                  </label>
                  <span className="field-help">{t("tenantModal.fields.showOnWebsiteHelp")}</span>
                </div>
                <div className="admin-tenant-meta">
                  <span>
                    {t("tenantModal.meta.createdAt")} <strong>{formatTimestampDate(tenant.created_at)}</strong>
                  </span>
                  <span>
                    {t("tenantModal.meta.participants")} <strong>{tenant.participant_count}</strong>
                  </span>
                </div>
              </form>
            )
          },
          {
            id: "abo",
            label: t("tenantModal.tabs.plan"),
            content: (
              <form id="admin-tenant-abo" className="admin-abo-layout" onSubmit={submitSubscription}>
                <div className="admin-abo-main">
                  <section className="admin-form-section">
                    <div className="admin-section-title">{t("tenantModal.plan.sectionTitle")}</div>
                    <div className="admin-plan-options" role="radiogroup" aria-label={t("tenantModal.plan.ariaLabel")}>
                      {planCatalog.map((plan) => (
                        <PlanOption
                          key={plan.code}
                          plan={plan}
                          name="tenant-plan"
                          checked={subscriptionForm.plan_code === plan.code}
                          cycle={subscriptionForm.billing_cycle}
                          onSelect={() => setSubscriptionForm((current) => ({ ...current, plan_code: plan.code }))}
                        />
                      ))}
                    </div>
                    {selectedPlan?.nonprofit_only && selectedPlan.code !== tenant.plan_code && !tenant.nonprofit_eligible ? (
                      <StatusBanner tone="warning" message={t("tenantModal.plan.nonprofitNotAllowed")} />
                    ) : null}
                    {tenant.plan_nonprofit_only && tenant.nonprofit_eligible === false ? (
                      <StatusBanner tone="warning" message={t("tenantModal.plan.nonprofitRebooking")} />
                    ) : null}
                  </section>

                  <section className="admin-form-section">
                    <div className="admin-section-title">{t("tenantModal.billing.sectionTitle")}</div>
                    <BillingCycleToggle
                      value={subscriptionForm.billing_cycle}
                      onChange={(billing_cycle) => setSubscriptionForm((current) => ({ ...current, billing_cycle }))}
                    />
                  </section>

                  <section className="admin-form-section">
                    <div className="admin-section-title">{t("tenantModal.modules.sectionTitle")}</div>
                    {featureCatalog.length === 0 ? (
                      <div className="muted">{t("tenantModal.modules.empty")}</div>
                    ) : (
                      <div className="admin-module-options">
                        {featureCatalog.map((feature) => {
                          const inPlan = planFeatureCodes.has(feature.code);
                          const booked = selectedFeatures.has(feature.code);
                          // Ohne Einzelpreis nur über einen Plan buchbar - ein bereits gebuchtes Modul
                          // bleibt aber abwählbar.
                          const planOnly = !inPlan && feature.standalone_price_monthly_rp === null && !booked;
                          return (
                            <label
                              key={feature.code}
                              className={`admin-module-option${inPlan || booked ? " admin-module-option-checked" : ""}${inPlan || planOnly ? " admin-module-option-locked" : ""}`}
                            >
                              <input type="checkbox" checked={inPlan || booked} disabled={inPlan || planOnly} onChange={() => toggleFeature(feature.code)} />
                              <span>
                                <strong>{feature.name}</strong>
                                <span className="muted">
                                  {!inPlan && !booked && tenant?.read_only_features.includes(feature.code)
                                    ? t("tenantModal.modules.readOnly")
                                    : inPlan
                                    ? t("tenantModal.modules.includedInPlan")
                                    : feature.standalone_price_monthly_rp !== null
                                      ? t("tenantModal.modules.addon", { price: formatChfShort(feature.standalone_price_monthly_rp, locale) })
                                      : planOnly
                                        ? t("tenantModal.modules.planOnly")
                                        : t("tenantModal.modules.individuallyBooked")}
                                </span>
                              </span>
                            </label>
                          );
                        })}
                      </div>
                    )}
                  </section>

                  <div className="two-col">
                    <label className="field-stack">
                      <span className="field-label">{t("tenantModal.fields.discount")}</span>
                      <span className="admin-input-suffix">
                        <input
                          inputMode="decimal"
                          value={
                            discountDraft?.field === "percent"
                              ? discountDraft.value
                              : String(subscriptionForm.discount_percent)
                          }
                          onFocus={() => setDiscountDraft({ field: "percent", value: String(subscriptionForm.discount_percent) })}
                          onBlur={() => setDiscountDraft(null)}
                          onChange={(event) => {
                            const value = event.target.value;
                            setDiscountDraft({ field: "percent", value });
                            const parsed = Number(value.replace(",", "."));
                            if (value.trim() === "" || Number.isFinite(parsed)) {
                              setSubscriptionForm((current) => ({ ...current, discount_percent: clampDiscountPercent(parsed || 0) }));
                            }
                          }}
                        />
                        <span aria-hidden="true">%</span>
                      </span>
                    </label>
                    <label className="field-stack">
                      <span className="field-label">{t("tenantModal.fields.discountPrice")}</span>
                      <span className="admin-input-suffix admin-input-suffix-wide">
                        <input
                          inputMode="decimal"
                          disabled={!cost.subtotalRp}
                          value={
                            discountDraft?.field === "price"
                              ? discountDraft.value
                              : cost.totalRp === null
                                ? ""
                                : (cost.totalRp / 100).toFixed(2)
                          }
                          onFocus={() => setDiscountDraft({ field: "price", value: cost.totalRp === null ? "" : (cost.totalRp / 100).toFixed(2) })}
                          onBlur={() => setDiscountDraft(null)}
                          onChange={(event) => {
                            const value = event.target.value;
                            setDiscountDraft({ field: "price", value });
                            const parsed = Number(value.replace(",", ".").replace(/['’\s]/g, ""));
                            if (!cost.subtotalRp || value.trim() === "" || !Number.isFinite(parsed)) return;
                            const percent = discountPercentForPrice(cost.subtotalRp, Math.round(parsed * 100));
                            setSubscriptionForm((current) => ({ ...current, discount_percent: percent }));
                          }}
                        />
                        <span aria-hidden="true">CHF</span>
                      </span>
                      <span className="field-help">
                        {cost.subtotalRp
                          ? t("tenantModal.fields.discountPriceHelp", { price: formatChfShort(cost.subtotalRp, locale), unit: cycleUnit })
                          : t("tenantModal.fields.discountPriceUnavailable")}
                      </span>
                    </label>
                  </div>
                  <label className="field-stack">
                    <span className="field-label">{t("tenantModal.fields.internalNote")}</span>
                    <input
                      value={subscriptionForm.billing_note ?? ""}
                      onChange={(event) => setSubscriptionForm((current) => ({ ...current, billing_note: event.target.value }))}
                      placeholder={t("tenantModal.fields.internalNotePlaceholder")}
                    />
                  </label>
                  <label className="field-stack">
                    <span className="field-label">{t("tenantModal.fields.billingStart")}</span>
                    <DateInput
                      value={subscriptionForm.billing_start_date ?? ""}
                      onChange={(value) => setSubscriptionForm((current) => ({ ...current, billing_start_date: value || null }))}
                    />
                    <span className="field-help">
                      {t("tenantModal.fields.billingStartHelp", { date: formatTimestampDate(tenant.created_at) })}
                    </span>
                  </label>
                  <label className="field-stack">
                    <span className="field-label">{t("tenantModal.fields.contractEnd")}</span>
                    <DateInput
                      value={subscriptionForm.contract_ends_on ?? ""}
                      onChange={(value) => setSubscriptionForm((current) => ({ ...current, contract_ends_on: value || null }))}
                    />
                    <span className="field-help">{t("tenantModal.fields.contractEndHelp")}</span>
                  </label>
                  <label className="field-stack">
                    <span className="field-label">{t("tenantModal.fields.userLimitOverride")}</span>
                    <input
                      type="number"
                      min={1}
                      value={subscriptionForm.user_limit_override ?? ""}
                      placeholder={selectedPlan?.included_user_limit != null ? t("tenantModal.fields.userLimitPlanLimit", { limit: selectedPlan.included_user_limit }) : t("tenantModal.fields.userLimitUnlimited")}
                      onChange={(event) =>
                        setSubscriptionForm((current) => ({
                          ...current,
                          user_limit_override: event.target.value.trim() === "" ? null : Number(event.target.value),
                        }))
                      }
                    />
                    <span className="field-help">
                      {t("tenantModal.fields.userLimitHelp", {
                        count: tenant.user_count,
                        suffix: effectiveUserLimit !== null && tenant.user_count >= effectiveUserLimit ? t("tenantModal.fields.userLimitExceeded") : "."
                      })}
                    </span>
                  </label>
                </div>

                <aside className="admin-abo-side">
                  <div className="admin-section-title">{t("tenantModal.cost.sectionTitle")}</div>
                  <div className="card admin-cost-card">
                    <div className="admin-cost-row">
                      <span>{t("tenantModal.cost.plan", { name: selectedPlan?.name ?? "–" })}</span>
                      <span>{cost.planRp === null ? "–" : formatChfShort(cost.planRp, locale)}</span>
                    </div>
                    {addOnFeatures.map((feature) => (
                      <div className="admin-cost-row" key={feature.code}>
                        <span>+ {feature.name}</span>
                        <span>
                          {formatChfShort(
                            (feature.standalone_price_monthly_rp ?? 0) * (subscriptionForm.billing_cycle === "monthly" ? 1 : 12),
                            locale
                          )}
                        </span>
                      </div>
                    ))}
                    {subscriptionForm.discount_percent > 0 && cost.subtotalRp !== null && cost.totalRp !== null ? (
                      <div className="admin-cost-row admin-cost-row-discount">
                        <span>{t("tenantModal.cost.discountPercent", { percent: formatPercentNumber(subscriptionForm.discount_percent, locale) })}</span>
                        <span>– {formatChfShort(cost.subtotalRp - cost.totalRp, locale)}</span>
                      </div>
                    ) : null}
                    <div className="admin-cost-total">
                      <span>{t("tenantModal.cost.total")}</span>
                      <strong>{cost.totalRp === null ? t("tenantModal.cost.totalUndetermined") : `${formatChfShort(cost.totalRp, locale)}`}</strong>
                    </div>
                    <div className="muted admin-cost-hint">
                      {cost.totalRp === null
                        ? selectedPlan && !hasPlanPrice(selectedPlan)
                          ? t("tenantModal.cost.existingPlanNoPrice")
                          : t("tenantModal.cost.noPlanSelected")
                        : t("tenantModal.cost.perUnitExclVat", { unit: cycleUnit })}
                    </div>
                  </div>

                  <div className="admin-section-title">{t("tenantModal.limits.sectionTitle")}</div>
                  <dl className="admin-limit-list">
                    <div>
                      <dt>{t("tenantModal.limits.users")}</dt>
                      <dd>{effectiveUserLimit === null ? t("tenantModal.limits.unlimited") : effectiveUserLimit}</dd>
                    </div>
                    <div>
                      <dt>{t("tenantModal.limits.storage")}</dt>
                      <dd>{effectiveStorageLimit === null ? t("tenantModal.limits.unlimited") : formatFileSize(effectiveStorageLimit)}</dd>
                    </div>
                  </dl>
                  <p className="muted admin-side-note">
                    {t("tenantModal.sideNote")}
                  </p>
                </aside>
              </form>
            )
          },
          {
            id: "benutzer",
            label: t("tenantModal.tabs.users", { count: tenantUsers.length }),
            content: (
              <div className="grid">
                <div className="list-filter-row">
                  {tenantUsers.length > 0 ? (
                    <>
                      <span className="muted">{t("tenantModal.table.shown", { shown: shownTenantUsers.length, total: tenantUsers.length })}</span>
                      <div className="list-filter-search">
                        <SearchInput value={userSearch} onChange={setUserSearch} placeholder={t("tenantModal.table.search")} clearLabel={t("tenantModal.table.searchClear")} />
                      </div>
                    </>
                  ) : null}
                  {readOnly ? null : (
                    <button type="button" className="button-secondary" onClick={() => setAddUserOpen(true)}>
                      {t("tenantModal.addUser")}
                    </button>
                  )}
                </div>
                <div className="admin-user-table">
                  <DataTable density="compact"
                    columns={[
                      t("tenantModal.table.name"),
                      t("tenantModal.table.role"),
                      t("tenantModal.table.login"),
                      t("tenantModal.table.mfa"),
                      // Sichtbare Beschriftung statt .visually-hidden: ein absolut positioniertes Element im
                      // Tabellenkopf entkommt dem Scrollrahmen (.table-shell) und verbreitert die Seite (390 px).
                      t("tenantModal.table.actionAria"),
                    ]}
                    emptyMessage={usersLoading ? undefined : tenantUsers.length === 0 ? t("tenantModal.table.empty") : t("tenantModal.table.emptyFiltered")}
                  >
                    {shownTenantUsers.map((u) => (
                      <tr key={u.user_id}>
                        <td>
                          <div className="admin-user-name">
                            <AdminAvatar name={u.display_name} toneKey={u.user_id} size="sm" />
                            <div>
                              <strong>{u.display_name}</strong>
                              {u.email ? <div className="muted admin-cell-sub">{u.email}</div> : null}
                            </div>
                          </div>
                        </td>
                        <td>
                          <Select value={primarySystemRole(u.roles)} onChange={(event) => changeUserRole(u.user_id, event.target.value)} aria-label={t("tenantModal.table.roleAria", { name: u.display_name })}>
                            {roleOptions.map((r) => (
                              <option key={r.code} value={r.code}>
                                {r.label}
                              </option>
                            ))}
                          </Select>
                          <div className="muted admin-cell-sub">{rolesLabel(u.roles, tNav)}</div>
                        </td>
                        <td>
                          {!u.is_active ? (
                            <Badge variant="neutral" dot>{t("tenantModal.table.inactive")}</Badge>
                          ) : u.login_enabled ? (
                            <Badge variant="success" dot>{t("tenantModal.table.loginActive")}</Badge>
                          ) : (
                            <Badge variant="neutral" dot>{t("tenantModal.table.loginDisabled")}</Badge>
                          )}
                        </td>
                        <td>
                          <button type="button" className="button-ghost" aria-label={t("tenantModal.table.mfaAria", { name: u.display_name })} onClick={() => setMfaModalUser(u)}>
                            {t("tenantModal.table.show")}
                          </button>
                        </td>
                        <td className="admin-cell-end">
                          <button type="button" className="button-danger" aria-label={t("tenantModal.table.deleteAria", { name: u.display_name })} onClick={() => removeUser(u.user_id, u.display_name)}>
                            {t("tenantModal.table.delete")}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </DataTable>
                </div>
                <p className="muted">{t("tenantModal.usersHint")}</p>
              </div>
            )
          },
          {
            id: "aufraeumen",
            label: t("tenantModal.tabs.cleanup"),
            content: (
              <form className="grid admin-tenant-form" onSubmit={submitCleanup}>
                <div className="form-error-banner">
                  {t("tenantModal.cleanup.warning")}
                </div>

                <div className="field-stack">
                  <span className="field-label">{t("tenantModal.cleanup.whatLabel")}</span>
                  <label className="field-radio-option admin-cleanup-all">
                    <input type="checkbox" checked={allCleanupSelected} onChange={toggleAllCleanupCategories} />
                    <span>
                      <strong>{t("tenantModal.cleanup.allLabel")}</strong>
                      <div className="muted">{t("tenantModal.cleanup.allHint")}</div>
                    </span>
                  </label>
                  {cleanupCategories.map((category) => (
                    <label key={category.key} className="field-radio-option">
                      <input
                        type="checkbox"
                        checked={cleanupSelected.has(category.key)}
                        onChange={() => toggleCleanupCategory(category.key)}
                      />
                      <span>
                        <strong>
                          {category.title}
                          {cleanupCounts ? <span className="muted admin-cleanup-count">{t("tenantModal.cleanup.countAvailable", { count: cleanupCounts[category.key] })}</span> : null}
                        </strong>
                        <div className="muted">{category.description}</div>
                      </span>
                    </label>
                  ))}
                </div>

                {cleanupLastResult ? (
                  <div className="muted">
                    {t("tenantModal.cleanup.lastDeletedPrefix")}{Object.entries(cleanupLastResult)
                      .filter(([, count]) => count > 0)
                      .map(([key, count]) => `${cleanupCategories.find((c) => c.key === key)?.title ?? key}: ${count}`)
                      .join(", ") || t("tenantModal.cleanup.nothingDeleted")}
                  </div>
                ) : null}

                <label className="field-stack">
                  <span className="field-label">{t("tenantModal.cleanup.confirmLabel", { name: tenant.name })}</span>
                  <input
                    value={cleanupConfirmName}
                    onChange={(event) => setCleanupConfirmName(event.target.value)}
                    placeholder={tenant.name}
                    autoComplete="off"
                  />
                </label>

                <div className="table-actions table-actions-start">
                  <button
                    type="submit"
                    className="button-danger"
                    disabled={cleanupSelected.size === 0 || !cleanupNameMatches || cleanupBusy || cleanupLoading}
                  >
                    {cleanupBusy ? t("tenantModal.cleanup.deleting") : t("tenantModal.cleanup.deleteSelected")}
                  </button>
                </div>
              </form>
            )
          },
          {
            id: "speicher",
            label: t("tenantModal.tabs.storage"),
            content: (
              <div className="grid admin-tenant-form">
                {storageUsage ? (
                  <section className="admin-storage-overview">
                    <div className="admin-storage-total">
                      <span className="admin-storage-total-value">{formatFileSize(storageUsage.total_bytes)}</span>
                      <span className="muted">
                        {storageQuota !== null // i18n-ok: Ternary-Bedingung, kein UI-Text - der Checker liest "?" als JSX-Textende
                          ? t("tenantModal.storage.belegt", { quota: formatFileSize(storageQuota), percent: formatPercent(storageUsage.total_bytes, storageQuota) })
                          : t("tenantModal.storage.noLimit")}
                      </span>
                      {storageQuota !== null && storageUsage.total_bytes > storageQuota ? <Badge variant="danger">{t("tenantModal.storage.quotaExceeded")}</Badge> : null /* i18n-ok: Vergleichsoperator > vor Ternary, kein UI-Text */}
                    </div>
                    <div className="storage-usage-bar admin-storage-usage-bar">
                      {storageBarTotal > 0
                        ? visibleCategories.map((category) => (
                            <div
                              key={category.key}
                              className="storage-usage-segment"
                              style={{ width: `${(category.bytes / storageBarTotal) * 100}%`, background: CATEGORY_COLORS[category.key] }}
                              title={`${storageLabels[category.key]}: ${formatFileSize(category.bytes)} – ${storageHints[category.key]}`}
                            />
                          ))
                        : null}
                    </div>
                    {visibleCategories.length === 0 ? (
                      <div className="muted">{t("tenantModal.storage.noFiles")}</div>
                    ) : (
                      <div className="admin-storage-legend">
                        {visibleCategories.map((category) => (
                          <div key={category.key} className="admin-storage-legend-item" title={storageHints[category.key]}>
                            <span>
                              <span className="storage-legend-dot" style={{ background: CATEGORY_COLORS[category.key] }} />
                              {storageLabels[category.key]}
                            </span>
                            <strong>{formatFileSize(category.bytes)}</strong>
                          </div>
                        ))}
                      </div>
                    )}
                    <StorageQuotaComposition planStorageBytes={tenant.plan_storage_bytes} packageStorageBytes={tenant.package_storage_bytes} />
                  </section>
                ) : (
                  <div className="muted">{storageLoading ? t("tenantModal.storage.loading") : t("tenantModal.storage.noData")}</div>
                )}

                <section className="admin-form-section">
                  <div className="admin-section-title">{t("tenantModal.storage.extraPackagesTitle")}</div>
                  {tenant.assigned_storage_packages.length === 0 ? (
                    <div className="muted">{t("tenantModal.storage.noExtraPackages")}</div>
                  ) : (
                    <div className="admin-package-list">
                      {tenant.assigned_storage_packages.flatMap((pkg) =>
                        Array.from({ length: pkg.quantity }, (_, index) => (
                          <div key={`${pkg.package_code}-${index}`} className="admin-package-row">
                            <span>
                              <strong>{pkg.name}</strong> <span className="muted">{formatFileSize(pkg.bytes)}</span>
                            </span>
                            <button
                              type="button"
                              className="button-ghost"
                              disabled={packagesBusy}
                              onClick={() => void changeStoragePackage(pkg.package_code, -1)}
                            >
                              {t("tenantModal.storage.remove")}
                            </button>
                          </div>
                        ))
                      )}
                    </div>
                  )}
                  {storagePackageCatalog.length === 0 ? (
                    <div className="muted">{t("tenantModal.storage.noPackagesInCatalog")}</div>
                  ) : (
                    <div className="table-actions table-actions-start">
                      <Select value={packageToAdd} onChange={(event) => setPackageToAdd(event.target.value)} aria-label={t("tenantModal.storage.packageAria")}>
                        {storagePackageCatalog.map((pkg) => (
                          <option key={pkg.code} value={pkg.code}>
                            {pkg.name} ({formatFileSize(pkg.bytes)})
                          </option>
                        ))}
                      </Select>
                      <button
                        type="button"
                        className="button-secondary"
                        disabled={packagesBusy || !packageToAdd}
                        onClick={() => void changeStoragePackage(packageToAdd, 1)}
                      >
                        {packagesBusy ? t("tenantModal.saving") : t("tenantModal.storage.addPackage")}
                      </button>
                    </div>
                  )}
                </section>
              </div>
            )
          },
          {
            id: "verifizierung",
            label: t("tenantModal.tabs.verification"),
            content: (
              <>
                <AdminTenantVerificationPanel tenantId={tenant.id} tenantName={tenant.name} />
                <AdminTenantNonprofitPanel tenantId={tenant.id} tenantName={tenant.name} canDecide={!readOnly} />
              </>
            )
          }
  ];

  if (embeddedTab) {
    const embedded = tabs.find((tab) => tab.id === embeddedTab);
    return (
      <section className="panel admin-tenant-detail-panel">
        {/* support-Admin: Formulare sichtbar, Schreiben gesperrt (fieldset disabled). */}
        <fieldset className="admin-tenant-detail-fieldset" disabled={readOnly}>
          {embedded?.content}
        </fieldset>
        {embeddedTab === "stammdaten" || embeddedTab === "abo" ? <div className="admin-tenant-detail-footer">{footer}</div> : null}
        {mfaModal}
      </section>
    );
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t("tenantModal.title", { tenant: tenant.name })}
      size="wide"
      className="admin-tenant-modal"
      header={
        <div className="admin-modal-heading">
          <AdminAvatar name={tenant.name} imageUrl={tenant.profile_image_url} toneKey={tenant.id} size="lg" />
          <div>
            <div className="eyebrow">{t("tenantModal.eyebrow")}</div>
            <h2>{tenant.name}</h2>
          </div>
        </div>
      }
      headerActions={
        tenant.plan_code ? <PlanBadge name={tenant.plan_name ?? tenant.plan_code} tone={tones.get(tenant.plan_code) ?? "neutral"} /> : null
      }
      footer={footer}
    >
      <Tabs activeId={activeTab} onChange={(id) => setActiveTab(id as SettingsTab)} tabs={tabs} />
      {mfaModal}
    </Modal>
  );
}
