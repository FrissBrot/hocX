"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AdminCallout } from "@/components/admin/admin-callout";
import { useAdminResource } from "@/components/admin/security/use-admin-resource";
import { TenantPicker } from "@/components/admin/tenant-picker";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { TimeInput } from "@/components/ui/time-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import {
  BREACH_AUTHORITY,
  BREACH_CATEGORIES,
  BREACH_RISKS,
  BREACH_ROLES,
  BREACH_SENSITIVE,
  BREACH_SOURCES,
  BREACH_STATUSES,
  BREACH_SUBJECTS,
  BREACH_TYPES,
  breachStatusVariant,
  isClosed,
  joinDateTime,
  splitDateTime,
  type Breach,
  type BreachStatus,
} from "@/lib/admin/privacy-breaches";
import { formatDateTime, formatInteger } from "@/lib/utils/format";

const API = "/api/admin/privacy-breaches";

type DateTimeValue = { date: string; time: string };

type Form = {
  title: string;
  status: string;
  discovered: DateTimeValue;
  occurredFrom: DateTimeValue;
  occurredUntil: DateTimeValue;
  detection_source: string;
  detection_note: string;
  responsible: string;
  nature: string;
  breach_types: string[];
  operator_role: string;
  data_categories: string[];
  sensitive_data: string;
  persons_estimate: string;
  records_estimate: string;
  cause: string;
  risk_level: string;
  risk_assessment: string;
  immediate_measures: string;
  preventive_measures: string;
  evidence_ref: string;
  authority_status: string;
  authority_name: string;
  authorityAt: DateTimeValue;
  authority_note: string;
  subjects_status: string;
  subjectsAt: DateTimeValue;
  subjects_note: string;
};

function toForm(row: Breach): Form {
  return {
    title: row.title, status: row.status, discovered: splitDateTime(row.discovered_at), occurredFrom: splitDateTime(row.occurred_from),
    occurredUntil: splitDateTime(row.occurred_until), detection_source: row.detection_source, detection_note: row.detection_note ?? "",
    responsible: row.responsible ?? "", nature: row.nature ?? "", breach_types: row.breach_types, operator_role: row.operator_role,
    data_categories: row.data_categories, sensitive_data: row.sensitive_data,
    persons_estimate: row.persons_estimate === null ? "" : String(row.persons_estimate),
    records_estimate: row.records_estimate === null ? "" : String(row.records_estimate), cause: row.cause ?? "",
    risk_level: row.risk_level, risk_assessment: row.risk_assessment ?? "", immediate_measures: row.immediate_measures ?? "",
    preventive_measures: row.preventive_measures ?? "", evidence_ref: row.evidence_ref ?? "", authority_status: row.authority_status,
    authority_name: row.authority_name ?? "", authorityAt: splitDateTime(row.authority_notified_at), authority_note: row.authority_note ?? "",
    subjects_status: row.subjects_status, subjectsAt: splitDateTime(row.subjects_notified_at), subjects_note: row.subjects_note ?? "",
  };
}

function text(value: string): string | null {
  return value.trim() || null;
}

function count(value: string): number | null {
  return value.trim() === "" ? null : Math.max(0, Math.floor(Number(value)));
}

export function formPayload(form: Form) {
  return {
    title: form.title.trim(), status: form.status, discovered_at: joinDateTime(form.discovered.date, form.discovered.time),
    occurred_from: joinDateTime(form.occurredFrom.date, form.occurredFrom.time),
    occurred_until: joinDateTime(form.occurredUntil.date, form.occurredUntil.time), detection_source: form.detection_source,
    detection_note: text(form.detection_note), responsible: text(form.responsible), nature: text(form.nature), breach_types: form.breach_types,
    operator_role: form.operator_role, data_categories: form.data_categories, sensitive_data: form.sensitive_data,
    persons_estimate: count(form.persons_estimate), records_estimate: count(form.records_estimate), cause: text(form.cause),
    risk_level: form.risk_level, risk_assessment: text(form.risk_assessment), immediate_measures: text(form.immediate_measures),
    preventive_measures: text(form.preventive_measures), evidence_ref: text(form.evidence_ref), authority_status: form.authority_status,
    authority_name: text(form.authority_name),
    authority_notified_at: form.authority_status === "notified" ? joinDateTime(form.authorityAt.date, form.authorityAt.time) : null,
    authority_note: text(form.authority_note), subjects_status: form.subjects_status,
    subjects_notified_at: form.subjects_status === "notified" ? joinDateTime(form.subjectsAt.date, form.subjectsAt.time) : null,
    subjects_note: text(form.subjects_note),
  };
}

function DateTimeFields({ label, value, onChange }: { label: string; value: DateTimeValue; onChange: (value: DateTimeValue) => void }) {
  const t = useTranslations("admin.privacyBreaches");
  return (
    <div className="two-col">
      <label className="field-stack">
        <span className="field-label">{t("fields.dateOf", { label })}</span>
        <DateInput value={value.date} onChange={(date) => onChange({ ...value, date })} />
      </label>
      <label className="field-stack">
        <span className="field-label">{t("fields.timeOf", { label })}</span>
        <TimeInput value={value.time} onChange={(time) => onChange({ ...value, time })} />
      </label>
    </div>
  );
}

function toggle(list: string[], value: string, on: boolean): string[] {
  return on ? [...new Set([...list, value])] : list.filter((item) => item !== value);
}

/** Detail eines Eintrags: alle Angaben nach RUNBOOK 28.6, betroffene Organisationen mit Meldung
 * (Frist 48 h), Mustertexte aus RUNBOOK 28.8. Speichern mit Passkey (Zweck privacy-breach). */
export function AdminPrivacyBreachDetail({ breachId, onBack }: { breachId: string; onBack: () => void }) {
  const t = useTranslations("admin.privacyBreaches");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const toast = useToast();
  const confirm = useConfirm();
  const resource = useAdminResource<Breach>(`${API}/${breachId}`);
  const [row, setRow] = useState<Breach | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const [tenantToAdd, setTenantToAdd] = useState<string | null>(null);
  const [tenantPersons, setTenantPersons] = useState("");
  const [notifying, setNotifying] = useState<{ ids: number[]; message: string } | null>(null);
  const [recipients, setRecipients] = useState<Record<number, number>>({});
  const [template, setTemplate] = useState<"tenant" | "subjects" | null>(null);

  useEffect(() => {
    if (resource.data) {
      setRow(resource.data);
      setForm(toForm(resource.data));
    }
  }, [resource.data]);

  const apply = useCallback((next: Breach) => {
    setRow(next);
    setForm(toForm(next));
  }, []);

  const placeholder = t("templates.placeholder");
  const templateValues = useMemo(() => {
    if (!row) return null;
    const period = row.occurred_from
      ? t("templates.period", { from: formatDateTime(row.occurred_from, locale), until: row.occurred_until ? formatDateTime(row.occurred_until, locale) : placeholder })
      : placeholder;
    return {
      reference: row.reference,
      discovered: formatDateTime(row.discovered_at, locale),
      period,
      nature: row.nature || placeholder,
      categories: row.data_categories.length ? row.data_categories.map((code) => t(`category.${code}`)).join(", ") : placeholder,
      persons: row.persons_estimate !== null ? formatInteger(row.persons_estimate, locale) : placeholder,
      records: row.records_estimate !== null ? formatInteger(row.records_estimate, locale) : placeholder,
      sensitive: t(`sensitive.${row.sensitive_data}`),
      consequences: row.risk_assessment || placeholder,
      measures: row.immediate_measures || placeholder,
      contact: row.responsible || placeholder,
      placeholder,
    };
  }, [row, locale, placeholder, t]);

  if (resource.forbidden) return <StatusBanner tone="info" message={t("ownerOnly")} />;
  if (resource.failed) {
    return (
      <div className="grid">
        <button type="button" className="button-ghost admin-breach-back" onClick={onBack}>{t("back")}</button>
        <StatusBanner tone="error" message={t("notFound")} />
      </div>
    );
  }
  if (!row || !form || !templateValues) return <p className="muted">{tCommon("loading")}</p>;

  const set = (patch: Partial<Form>) => setForm((current) => (current ? { ...current, ...patch } : current));
  const formValid = form.title.trim() !== "" && form.discovered.date !== "" && form.discovered.time !== ""
    && (form.authority_status !== "notified" || form.authorityAt.date !== "")
    && (form.subjects_status !== "notified" || form.subjectsAt.date !== "");
  const notifiable = row.affected_tenants.filter((entry) => entry.tenant_id !== null);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form || !formValid || busy) return;
    setBusy(true);
    try {
      apply(await stepUpFetch<Breach>("privacy-breach", `${API}/${breachId}`, { method: "PATCH", body: JSON.stringify(formPayload(form)) }));
      toast(t("saved"), "success");
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function addTenant() {
    if (!tenantToAdd || busy) return;
    setBusy(true);
    try {
      const body = JSON.stringify({ tenant_id: tenantToAdd, persons_estimate: count(tenantPersons) });
      apply(await stepUpFetch<Breach>("privacy-breach", `${API}/${breachId}/tenants`, { method: "POST", body }));
      setTenantToAdd(null);
      setTenantPersons("");
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function removeTenant(entryId: number, name: string) {
    if (busy || !(await confirm({ message: t("tenants.removeConfirm", { name }), confirmLabel: t("tenants.remove"), tone: "danger" }))) return;
    setBusy(true);
    try {
      apply(await stepUpFetch<Breach>("privacy-breach", `${API}/${breachId}/tenants/${entryId}`, { method: "DELETE", body: "" }));
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function openNotify() {
    const pending = notifiable.filter((entry) => !entry.notified_at).map((entry) => entry.id);
    setNotifying({ ids: pending.length ? pending : notifiable.map((entry) => entry.id), message: t("templates.tenant", templateValues!) });
    try {
      const preview = await browserApiFetch<{ entry_id: number; recipients: number }[]>(`${API}/${breachId}/notify-preview`);
      setRecipients(Object.fromEntries(preview.map((item) => [item.entry_id, item.recipients])));
    } catch {
      setRecipients({});
    }
  }

  async function sendNotify(event: FormEvent) {
    event.preventDefault();
    if (!notifying || notifying.ids.length === 0 || !notifying.message.trim() || busy) return;
    setBusy(true);
    try {
      const body = JSON.stringify({ entry_ids: notifying.ids, message: notifying.message });
      apply(await stepUpFetch<Breach>("privacy-breach", `${API}/${breachId}/notify`, { method: "POST", body }));
      setNotifying(null);
      toast(t("notify.sent", { count: notifying.ids.length }), "success");
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      toast(t("templates.copied"), "success");
    } catch {
      toast(t("templates.copyFailed"), "error");
    }
  }

  const templateText = template === "tenant" ? t("templates.tenant", templateValues) : template === "subjects" ? t("templates.subjects", templateValues) : "";

  return (
    <div className="grid admin-breach-page">
      <div>
        <button type="button" className="button-ghost admin-breach-back" onClick={onBack}>{t("back")}</button>
      </div>
      <div className="page-header">
        <div>
          <p className="muted admin-breach-eyebrow">{t("referenceLabel", { reference: row.reference })}</p>
          <h1 className="page-title">{row.title}</h1>
          <p className="muted">
            {t("discoveredLine", { date: formatDateTime(row.discovered_at, locale) })}
            {" · "}
            {t("deadlineLine", { date: formatDateTime(row.deadline_at, locale) })}
          </p>
        </div>
        <Badge variant={breachStatusVariant(row.status)}>{t(`status.${row.status as BreachStatus}`)}</Badge>
      </div>

      {row.overdue ? <StatusBanner tone="error" message={t("overdueBanner")} /> : null}
      {!row.overdue && !isClosed(row.status) && row.operator_role !== "controller" && row.tenants > row.tenants_notified ? (
        <StatusBanner tone="warning" message={t("deadlineBanner", { date: formatDateTime(row.deadline_at, locale) })} />
      ) : null}

      <form className="grid" onSubmit={save}>
        <section className="card section-stack" aria-labelledby="breach-section-record">
          <h2 className="section-title" id="breach-section-record">{t("sections.record")}</h2>
          <label className="field-stack">
            <span className="field-label">{t("fields.title")}</span>
            <input value={form.title} maxLength={200} onChange={(event) => set({ title: event.target.value })} />
          </label>
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("fields.status")}</span>
              <Select value={form.status} onChange={(event) => set({ status: event.target.value })}>
                {BREACH_STATUSES.map((value) => <option key={value} value={value}>{t(`status.${value}`)}</option>)}
              </Select>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("fields.responsible")}</span>
              <input value={form.responsible} maxLength={200} onChange={(event) => set({ responsible: event.target.value })} />
            </label>
          </div>
          <DateTimeFields label={t("fields.discovered")} value={form.discovered} onChange={(discovered) => set({ discovered })} />
          <DateTimeFields label={t("fields.occurredFrom")} value={form.occurredFrom} onChange={(occurredFrom) => set({ occurredFrom })} />
          <DateTimeFields label={t("fields.occurredUntil")} value={form.occurredUntil} onChange={(occurredUntil) => set({ occurredUntil })} />
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("fields.source")}</span>
              <Select value={form.detection_source} onChange={(event) => set({ detection_source: event.target.value })}>
                {BREACH_SOURCES.map((value) => <option key={value} value={value}>{t(`source.${value}`)}</option>)}
              </Select>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("fields.sourceNote")}</span>
              <input value={form.detection_note} maxLength={2000} onChange={(event) => set({ detection_note: event.target.value })} />
            </label>
          </div>
        </section>

        <section className="card section-stack" aria-labelledby="breach-section-scope">
          <h2 className="section-title" id="breach-section-scope">{t("sections.scope")}</h2>
          <p className="field-help">{t("fields.noPersonalData")}</p>
          <label className="field-stack">
            <span className="field-label">{t("fields.nature")}</span>
            <textarea rows={4} maxLength={5000} value={form.nature} onChange={(event) => set({ nature: event.target.value })} />
          </label>
          <fieldset className="admin-breach-choices">
            <legend className="field-label">{t("fields.types")}</legend>
            {BREACH_TYPES.map((value) => (
              <label key={value} className="checkbox-row">
                <input type="checkbox" checked={form.breach_types.includes(value)} onChange={(event) => set({ breach_types: toggle(form.breach_types, value, event.target.checked) })} />
                <span>{t(`type.${value}`)}</span>
              </label>
            ))}
          </fieldset>
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("fields.role")}</span>
              <Select value={form.operator_role} onChange={(event) => set({ operator_role: event.target.value })}>
                {BREACH_ROLES.map((value) => <option key={value} value={value}>{t(`role.${value}`)}</option>)}
              </Select>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("fields.sensitive")}</span>
              <Select value={form.sensitive_data} onChange={(event) => set({ sensitive_data: event.target.value })}>
                {BREACH_SENSITIVE.map((value) => <option key={value} value={value}>{t(`sensitive.${value}`)}</option>)}
              </Select>
            </label>
          </div>
          <fieldset className="admin-breach-choices">
            <legend className="field-label">{t("fields.categories")}</legend>
            {BREACH_CATEGORIES.map((value) => (
              <label key={value} className="checkbox-row">
                <input type="checkbox" checked={form.data_categories.includes(value)} onChange={(event) => set({ data_categories: toggle(form.data_categories, value, event.target.checked) })} />
                <span>{t(`category.${value}`)}</span>
              </label>
            ))}
          </fieldset>
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("fields.persons")}</span>
              <input type="number" min={0} inputMode="numeric" value={form.persons_estimate} onChange={(event) => set({ persons_estimate: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("fields.records")}</span>
              <input type="number" min={0} inputMode="numeric" value={form.records_estimate} onChange={(event) => set({ records_estimate: event.target.value })} />
            </label>
          </div>
          <label className="field-stack">
            <span className="field-label">{t("fields.cause")}</span>
            <textarea rows={3} maxLength={5000} value={form.cause} onChange={(event) => set({ cause: event.target.value })} />
          </label>
        </section>

        <section className="card section-stack" aria-labelledby="breach-section-risk">
          <h2 className="section-title" id="breach-section-risk">{t("sections.risk")}</h2>
          <label className="field-stack">
            <span className="field-label">{t("fields.risk")}</span>
            <Select value={form.risk_level} onChange={(event) => set({ risk_level: event.target.value })}>
              {BREACH_RISKS.map((value) => <option key={value} value={value}>{t(`risk.${value}`)}</option>)}
            </Select>
            <span className="field-help">{t("fields.riskHelp")}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("fields.riskAssessment")}</span>
            <textarea rows={3} maxLength={5000} value={form.risk_assessment} onChange={(event) => set({ risk_assessment: event.target.value })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("fields.immediate")}</span>
            <textarea rows={3} maxLength={5000} value={form.immediate_measures} onChange={(event) => set({ immediate_measures: event.target.value })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("fields.preventive")}</span>
            <textarea rows={3} maxLength={5000} value={form.preventive_measures} onChange={(event) => set({ preventive_measures: event.target.value })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("fields.evidence")}</span>
            <input value={form.evidence_ref} maxLength={2000} onChange={(event) => set({ evidence_ref: event.target.value })} />
            <span className="field-help">{t("fields.evidenceHelp")}</span>
          </label>
        </section>

        <section className="card section-stack" aria-labelledby="breach-section-reports">
          <h2 className="section-title" id="breach-section-reports">{t("sections.reports")}</h2>
          <p className="field-help">{t("fields.reportsHelp")}</p>
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("fields.authority")}</span>
              <Select value={form.authority_status} onChange={(event) => set({ authority_status: event.target.value })}>
                {BREACH_AUTHORITY.map((value) => <option key={value} value={value}>{t(`authority.${value}`)}</option>)}
              </Select>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("fields.authorityName")}</span>
              <input value={form.authority_name} maxLength={200} onChange={(event) => set({ authority_name: event.target.value })} />
            </label>
          </div>
          {form.authority_status === "notified" ? (
            <DateTimeFields label={t("fields.authorityAt")} value={form.authorityAt} onChange={(authorityAt) => set({ authorityAt })} />
          ) : null}
          <label className="field-stack">
            <span className="field-label">{t("fields.authorityNote")}</span>
            <textarea rows={2} maxLength={2000} value={form.authority_note} onChange={(event) => set({ authority_note: event.target.value })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("fields.subjects")}</span>
            <Select value={form.subjects_status} onChange={(event) => set({ subjects_status: event.target.value })}>
              {BREACH_SUBJECTS.map((value) => <option key={value} value={value}>{t(`subjects.${value}`)}</option>)}
            </Select>
          </label>
          {form.subjects_status === "notified" ? (
            <DateTimeFields label={t("fields.subjectsAt")} value={form.subjectsAt} onChange={(subjectsAt) => set({ subjectsAt })} />
          ) : null}
          <label className="field-stack">
            <span className="field-label">{t("fields.subjectsNote")}</span>
            <textarea rows={2} maxLength={2000} value={form.subjects_note} onChange={(event) => set({ subjects_note: event.target.value })} />
          </label>
        </section>

        <div className="admin-breach-save">
          <p className="field-help">{t("stepUpNote")}</p>
          <button type="submit" className="button-primary" disabled={!formValid || busy}>{tCommon("save")}</button>
        </div>
      </form>

      <section className="card section-stack" aria-labelledby="breach-section-tenants">
        <div className="admin-breach-section-head">
          <h2 className="section-title" id="breach-section-tenants">{t("tenants.title")}</h2>
          <button type="button" className="button-secondary" disabled={notifiable.length === 0 || row.status === "dismissed"} onClick={() => void openNotify()}>
            {t("notify.open")}
          </button>
        </div>
        <p className="field-help">{t("tenants.help")}</p>
        <DataTable density="compact" columns={[t("tenants.columns.name"), t("tenants.columns.persons"), t("tenants.columns.notified"), t("tenants.columns.actions")]} emptyMessage={t("tenants.empty")}>
          {row.affected_tenants.map((entry) => (
            <tr key={entry.id}>
              <td>{entry.tenant_name}{entry.tenant_id === null ? <span className="muted"> {t("tenants.deleted")}</span> : null}</td>
              <td>{entry.persons_estimate !== null ? formatInteger(entry.persons_estimate, locale) : t("notApplicable")}</td>
              <td>
                {entry.notified_at ? (
                  <>{formatDateTime(entry.notified_at, locale)}<div className="muted">{t("tenants.recipients", { count: entry.notified_recipients ?? 0 })}</div></>
                ) : (
                  <Badge variant={row.overdue ? "danger" : "warning"}>{t("tenants.notNotified")}</Badge>
                )}
              </td>
              <td>
                {entry.notified_at ? null : (
                  <button type="button" className="button-danger" disabled={busy} onClick={() => void removeTenant(entry.id, entry.tenant_name)} aria-label={t("tenants.removeFor", { name: entry.tenant_name })}>
                    {t("tenants.remove")}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </DataTable>
        <div className="admin-breach-add">
          <label className="field-stack">
            <span className="field-label">{t("tenants.add")}</span>
            <TenantPicker value={tenantToAdd} onChange={(tenant) => setTenantToAdd(tenant?.id ?? null)} placeholder={t("tenants.pick")} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("tenants.columns.persons")}</span>
            <input type="number" min={0} inputMode="numeric" value={tenantPersons} onChange={(event) => setTenantPersons(event.target.value)} />
          </label>
          <button type="button" className="button-secondary" disabled={!tenantToAdd || busy} onClick={() => void addTenant()}>{t("tenants.addButton")}</button>
        </div>
      </section>

      <section className="card section-stack" aria-labelledby="breach-section-templates">
        <h2 className="section-title" id="breach-section-templates">{t("templates.title")}</h2>
        <p className="field-help">{t("templates.help")}</p>
        <div className="table-actions table-actions-start">
          <button type="button" className="button-secondary" onClick={() => setTemplate("tenant")}>{t("templates.tenantButton")}</button>
          <button type="button" className="button-secondary" onClick={() => setTemplate("subjects")}>{t("templates.subjectsButton")}</button>
        </div>
        <p className="muted">{t("retention", { years: row.retention_years })}</p>
      </section>

      <Modal open={!!notifying} onClose={() => setNotifying(null)} title={t("notify.title", { reference: row.reference })} size="wide">
        {notifying ? (
          <ModalSaveForm className="grid" onSubmit={sendNotify}>
            <AdminCallout tone="warning" title={t("notify.calloutTitle")}>
              <p className="prose">{t("notify.calloutText")}</p>
            </AdminCallout>
            <fieldset className="admin-breach-choices">
              <legend className="field-label">{t("notify.tenants")}</legend>
              {notifiable.map((entry) => (
                <label key={entry.id} className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={notifying.ids.includes(entry.id)}
                    onChange={(event) => setNotifying({ ...notifying, ids: event.target.checked ? [...notifying.ids, entry.id] : notifying.ids.filter((id) => id !== entry.id) })}
                  />
                  <span>
                    {entry.tenant_name}
                    {" · "}
                    {entry.notified_at ? t("notify.followUp") : t("notify.first")}
                    {recipients[entry.id] === 0 ? <span className="muted"> {t("notify.noRecipients")}</span>
                      : recipients[entry.id] !== undefined ? <span className="muted"> {t("tenants.recipients", { count: recipients[entry.id] })}</span> : null}
                  </span>
                </label>
              ))}
            </fieldset>
            <label className="field-stack">
              <span className="field-label">{t("notify.message")}</span>
              <textarea rows={16} maxLength={10000} value={notifying.message} onChange={(event) => setNotifying({ ...notifying, message: event.target.value })} />
              <span className="field-help">{t("notify.messageHelp")}</span>
            </label>
            <p className="field-help">{t("stepUpNote")}</p>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setNotifying(null)}>{tCommon("cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={busy || notifying.ids.length === 0 || !notifying.message.trim()}>
                {t("notify.send", { count: notifying.ids.length })}
              </button>
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>

      <Modal open={template !== null} onClose={() => setTemplate(null)} title={template === "subjects" ? t("templates.subjectsButton") : t("templates.tenantButton")} size="wide">
        <div className="grid">
          <p className="field-help prose">{t("templates.legalHint")}</p>
          <textarea className="admin-breach-template" rows={18} readOnly value={templateText} aria-label={t("templates.textLabel")} />
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setTemplate(null)}>{tCommon("close")}</button>
            <button type="button" className="button-primary" onClick={() => void copy(templateText)}>{t("templates.copy")}</button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
