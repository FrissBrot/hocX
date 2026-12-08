"use client";

import type { Route } from "next";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { FormEvent, useCallback, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AdminPrivacyBreachDetail } from "@/components/admin/admin-privacy-breach-detail";
import { useAdminResource } from "@/components/admin/security/use-admin-resource";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { Pagination } from "@/components/ui/pagination";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { TimeInput } from "@/components/ui/time-input";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import {
  BREACH_FILTERS,
  BREACH_ROLES,
  BREACH_SOURCES,
  breachStatusVariant,
  isBreachFilter,
  joinDateTime,
  parseBreachId,
  splitDateTime,
  type Breach,
  type BreachFilter,
  type BreachList,
  type BreachStatus,
} from "@/lib/admin/privacy-breaches";
import { formatDateTime } from "@/lib/utils/format";

const PAGE_SIZE = 50;
const API = "/api/admin/privacy-breaches";


type CreateForm = { title: string; date: string; time: string; source: string; role: string; nature: string };

function emptyForm(): CreateForm {
  const now = splitDateTime(new Date().toISOString());
  return { title: "", date: now.date, time: now.time, source: "monitoring", role: "processor", nature: "" };
}

/** Plattform-Admin › Datenschutzverletzungen (1.10, DSV Art. 15 / DSGVO Art. 33 Abs. 5): Kennzahlen,
 * Filter und geöffneter Eintrag stehen in der URL (?status=, ?breach= - nur Codes und IDs). */
export function AdminPrivacyBreaches() {
  const t = useTranslations("admin.privacyBreaches");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const toast = useToast();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const requested = searchParams.get("status");
  const status: BreachFilter = isBreachFilter(requested) ? requested : "all";
  const breachId = parseBreachId(searchParams.get("breach"));
  const [offset, setOffset] = useState(0);
  const [form, setForm] = useState<CreateForm | null>(null);
  const [busy, setBusy] = useState(false);

  const list = useAdminResource<BreachList>(`${API}?status=${status}&offset=${offset}&limit=${PAGE_SIZE}`);

  const navigate = useCallback((patch: Record<string, string | null>) => {
    const next = new URLSearchParams(window.location.search);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || (key === "status" && value === "all")) next.delete(key);
      else next.set(key, value);
    }
    const query = next.toString();
    router.replace((query ? `${pathname}?${query}` : pathname) as Route, { scroll: false });
  }, [pathname, router]);

  const formValid = !!form && form.title.trim() !== "" && form.date !== "" && form.time !== "";

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!form || !formValid || busy) return;
    setBusy(true);
    try {
      const body = JSON.stringify({
        title: form.title.trim(), discovered_at: joinDateTime(form.date, form.time), detection_source: form.source,
        operator_role: form.role, nature: form.nature.trim() || null,
      });
      const created = await stepUpFetch<Breach>("privacy-breach", API, { method: "POST", body });
      setForm(null);
      toast(t("created", { reference: created.reference }), "success");
      list.reload();
      navigate({ breach: created.id });
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  if (breachId) {
    return (
      <AdminPrivacyBreachDetail
        breachId={breachId}
        onBack={() => {
          list.reload();
          navigate({ breach: null });
        }}
      />
    );
  }

  const counts = list.data?.counts;
  const items = list.data?.items ?? [];

  return (
    <div className="grid admin-breach-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted prose">{t("description")}</p>
        </div>
        <button type="button" className="button-primary" onClick={() => setForm(emptyForm())}>{t("new")}</button>
      </div>

      {list.forbidden ? <StatusBanner tone="info" message={t("ownerOnly")} /> : null}
      {list.failed ? <StatusBanner tone="error" message={t("loadFailed")} /> : null}

      {counts ? (
        <section className="admin-kpi-row" aria-label={t("kpis.title")}>
          <StatTile label={t("kpis.open")} value={counts.open} status={counts.open > 0 ? "warning" : "ok"} statusLabel={counts.open > 0 ? t("kpis.openState") : t("kpis.noneOpen")} />
          <StatTile label={t("kpis.overdue")} value={counts.overdue} status={counts.overdue > 0 ? "critical" : "ok"} statusLabel={counts.overdue > 0 ? t("kpis.overdueState") : t("kpis.inTime")} hint={t("kpis.overdueHint")} />
          <StatTile label={t("kpis.thisYear")} value={counts.this_year} />
          <StatTile label={t("kpis.total")} value={counts.total} hint={t("kpis.retentionHint")} />
        </section>
      ) : null}

      <section className="card section-stack">
        <FilterTabs<BreachFilter>
          variant="chips"
          options={BREACH_FILTERS.map((value) => ({ value, label: t(`filter.${value}`) }))}
          value={status}
          onChange={(value) => {
            setOffset(0);
            navigate({ status: value });
          }}
        />
        <DataTable density="compact"
          columns={[t("columns.reference"), t("columns.title"), { key: "discovered", label: t("columns.discovered"), numeric: true }, t("columns.status"), t("columns.tenants"), t("columns.deadline")]}
          emptyMessage={list.loading ? tCommon("loading") : status === "all" ? t("empty") : t("emptyFiltered")}
        >
          {items.map((item) => (
            <tr key={item.id}>
              <td>
                <button type="button" className="table-row-link" onClick={() => navigate({ breach: item.id })} aria-label={t("open", { reference: item.reference })}>
                  {item.reference}
                </button>
              </td>
              <td>{item.title}</td>
              <td className="num">{formatDateTime(item.discovered_at, locale)}</td>
              <td><Badge variant={breachStatusVariant(item.status)}>{t(`status.${item.status as BreachStatus}`)}</Badge></td>
              <td>{item.operator_role === "controller" ? t("notApplicable") : t("tenantsCell", { notified: item.tenants_notified, total: item.tenants })}</td>
              <td>
                {item.overdue ? (
                  <Badge variant="danger" dot>{t("overdue")}</Badge>
                ) : (
                  <span className="muted">{formatDateTime(item.deadline_at, locale)}</span>
                )}
              </td>
            </tr>
          ))}
        </DataTable>
        {list.data && list.data.total > PAGE_SIZE ? (
          <Pagination offset={offset} limit={PAGE_SIZE} total={list.data.total} onOffsetChange={setOffset} />
        ) : null}
      </section>

      <Modal open={!!form} onClose={() => setForm(null)} title={t("createTitle")}>
        {form ? (
          <ModalSaveForm className="grid" onSubmit={create}>
            <label className="field-stack">
              <span className="field-label">{t("fields.title")}</span>
              <input value={form.title} maxLength={200} onChange={(event) => setForm({ ...form, title: event.target.value })} autoFocus />
              <span className="field-help">{t("fields.titleHelp")}</span>
            </label>
            <div className="two-col">
              <label className="field-stack">
                <span className="field-label">{t("fields.discoveredDate")}</span>
                <DateInput value={form.date} onChange={(value) => setForm({ ...form, date: value })} />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("fields.discoveredTime")}</span>
                <TimeInput value={form.time} onChange={(value) => setForm({ ...form, time: value })} />
              </label>
            </div>
            <p className="field-help">{t("fields.discoveredHelp")}</p>
            <div className="two-col">
              <label className="field-stack">
                <span className="field-label">{t("fields.source")}</span>
                <Select value={form.source} onChange={(event) => setForm({ ...form, source: event.target.value })}>
                  {BREACH_SOURCES.map((value) => <option key={value} value={value}>{t(`source.${value}`)}</option>)}
                </Select>
              </label>
              <label className="field-stack">
                <span className="field-label">{t("fields.role")}</span>
                <Select value={form.role} onChange={(event) => setForm({ ...form, role: event.target.value })}>
                  {BREACH_ROLES.map((value) => <option key={value} value={value}>{t(`role.${value}`)}</option>)}
                </Select>
              </label>
            </div>
            <label className="field-stack">
              <span className="field-label">{t("fields.nature")}</span>
              <textarea rows={4} maxLength={5000} value={form.nature} onChange={(event) => setForm({ ...form, nature: event.target.value })} />
              <span className="field-help">{t("fields.noPersonalData")}</span>
            </label>
            <p className="field-help">{t("stepUpNote")}</p>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setForm(null)}>{tCommon("cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={!formValid || busy}>{t("createSubmit")}</button>
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>
    </div>
  );
}
