"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DocsLink } from "@/components/ui/help-popover";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime, formatFileSize, formatRappen } from "@/lib/utils/format";

// hocX Nonprofit in Einstellungen › Abo & Nutzung (Reiter «Nonprofit»): Status, Antrag stellen bzw.
// zurückziehen, Begründung einer Ablehnung und die Nonprofit-Abos aus dem Preiskatalog. Gebucht wird
// über die bestehende Abo-Verwaltung des Betreibers; die Genehmigung bucht nichts automatisch.

const API = "/api/nonprofit";

export type NonprofitApplication = {
  status: "pending" | "approved" | "rejected" | "withdrawn";
  tenant_name: string;
  legal_form: string;
  purpose: string;
  contribution: string;
  areas: string[];
  website_url: string | null;
  evidence: string | null;
  contact_name: string;
  contact_role: string;
  requested_at: string;
  decided_at: string | null;
  decision_note: string | null;
};

export type NonprofitPlan = {
  code: string;
  name: string;
  description: string | null;
  price_monthly_rp: number | null;
  price_yearly_rp: number | null;
  included_user_limit: number | null;
  included_storage_bytes: number | null;
  current: boolean;
};

export type NonprofitState = {
  status: "none" | "pending" | "approved" | "rejected";
  approved_at: string | null;
  revoked_at: string | null;
  verified_at: string | null;
  eligible: boolean;
  current_plan_code: string | null;
  applications: NonprofitApplication[];
  plans: NonprofitPlan[];
  legal_forms: string[];
  areas: string[];
};

type FormState = {
  legal_form: string;
  purpose: string;
  contribution: string;
  areas: string[];
  website_url: string;
  evidence: string;
  contact_name: string;
  contact_role: string;
  confirms_no_profit: boolean;
  confirms_volunteer_led: boolean;
};

const EMPTY_FORM: FormState = {
  legal_form: "association",
  purpose: "",
  contribution: "",
  areas: [],
  website_url: "",
  evidence: "",
  contact_name: "",
  contact_role: "",
  confirms_no_profit: false,
  confirms_volunteer_led: false,
};

const STATUS_VARIANT: Record<NonprofitState["status"], BadgeVariant> = {
  none: "neutral",
  pending: "info",
  approved: "success",
  rejected: "danger",
};

const WEBSITE_PATTERN = /^https?:\/\/\S+$/;

export function formIsComplete(form: FormState): boolean {
  const websiteOk = !form.website_url.trim() || WEBSITE_PATTERN.test(form.website_url.trim());
  return Boolean(
    form.purpose.trim() && form.contribution.trim() && form.contact_name.trim() && form.contact_role.trim()
      && form.confirms_no_profit && form.confirms_volunteer_led && websiteOk,
  );
}

function PlanCards({ plans }: { plans: NonprofitPlan[] }) {
  const t = useTranslations("tenantSettings.nonprofit");
  const locale = useLocale();
  if (plans.length === 0) return <p className="muted">{t("plans.empty")}</p>;
  return (
    <ul className="tenant-nonprofit-plans" aria-label={t("plans.title")}>
      {plans.map((plan) => (
        <li key={plan.code} className="tenant-nonprofit-plan">
          <div className="tenant-nonprofit-plan-head">
            <strong>{plan.name}</strong>
            {plan.current ? <Badge variant="success">{t("plans.current")}</Badge> : null}
          </div>
          {plan.description ? <span className="muted">{plan.description}</span> : null}
          <span className="tenant-nonprofit-plan-price">
            {plan.price_yearly_rp !== null
              ? t("plans.perYear", { price: formatRappen(plan.price_yearly_rp, locale) })
              : plan.price_monthly_rp !== null
                ? t("plans.perMonth", { price: formatRappen(plan.price_monthly_rp, locale) })
                : t("plans.onRequest")}
          </span>
          {plan.price_yearly_rp !== null && plan.price_monthly_rp !== null ? (
            <span className="muted">{t("plans.orMonthly", { price: formatRappen(plan.price_monthly_rp, locale) })}</span>
          ) : null}
          <span className="muted">
            {plan.included_user_limit === null ? t("plans.unlimitedUsers") : t("plans.users", { count: plan.included_user_limit })}
            {" · "}
            {plan.included_storage_bytes === null ? t("plans.unlimitedStorage") : t("plans.storage", { size: formatFileSize(plan.included_storage_bytes, locale) })}
          </span>
        </li>
      ))}
    </ul>
  );
}

function ApplicationForm({ state, busy, onSubmit }: { state: NonprofitState; busy: boolean; onSubmit: (form: FormState) => void }) {
  const t = useTranslations("tenantSettings.nonprofit");
  const tLabels = useTranslations("common.nonprofit");
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const update = (patch: Partial<FormState>) => setForm((current) => ({ ...current, ...patch }));
  const toggleArea = (area: string, checked: boolean) =>
    update({ areas: checked ? [...form.areas, area] : form.areas.filter((value) => value !== area) });

  return (
    <form
      className="grid tenant-nonprofit-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (formIsComplete(form)) onSubmit(form);
      }}
    >
      <h3 className="tenant-nonprofit-heading">{t("form.title")}</h3>
      <p className="muted">{t("form.intro")}</p>
      <label className="field-stack">
        <span className="field-label">{t("form.legalForm")}</span>
        <Select value={form.legal_form} onChange={(event) => update({ legal_form: event.target.value })}>
          {state.legal_forms.map((code) => (
            <option key={code} value={code}>{tLabels(`legalForms.${code}`)}</option>
          ))}
        </Select>
      </label>
      <label className="field-stack">
        <span className="field-label">{t("form.purpose")}</span>
        <textarea rows={4} maxLength={4000} required value={form.purpose} onChange={(event) => update({ purpose: event.target.value })} />
        <span className="field-help">{t("form.purposeHelp")}</span>
      </label>
      <label className="field-stack">
        <span className="field-label">{t("form.contribution")}</span>
        <textarea rows={4} maxLength={4000} required value={form.contribution} onChange={(event) => update({ contribution: event.target.value })} />
        <span className="field-help">{t("form.contributionHelp")}</span>
      </label>
      <fieldset className="tenant-nonprofit-areas">
        <legend className="field-label">{t("form.areas")}</legend>
        {state.areas.map((area) => (
          <label key={area} className="tenant-nonprofit-check">
            <input type="checkbox" checked={form.areas.includes(area)} onChange={(event) => toggleArea(area, event.target.checked)} />
            {tLabels(`areas.${area}`)}
          </label>
        ))}
      </fieldset>
      <div className="two-col">
        <label className="field-stack">
          <span className="field-label">{t("form.contactName")}</span>
          <input maxLength={200} required value={form.contact_name} onChange={(event) => update({ contact_name: event.target.value })} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("form.contactRole")}</span>
          <input maxLength={200} required value={form.contact_role} onChange={(event) => update({ contact_role: event.target.value })} />
          <span className="field-help">{t("form.contactRoleHelp")}</span>
        </label>
      </div>
      <label className="field-stack">
        <span className="field-label">{t("form.website")}</span>
        <input type="url" maxLength={500} inputMode="url" value={form.website_url} onChange={(event) => update({ website_url: event.target.value })} />
      </label>
      <label className="field-stack">
        <span className="field-label">{t("form.evidence")}</span>
        <textarea rows={2} maxLength={2000} value={form.evidence} onChange={(event) => update({ evidence: event.target.value })} />
        <span className="field-help">{t("form.evidenceHelp")}</span>
      </label>
      <label className="tenant-nonprofit-check">
        <input type="checkbox" checked={form.confirms_no_profit} onChange={(event) => update({ confirms_no_profit: event.target.checked })} />
        {t("form.confirmNoProfit")}
      </label>
      <label className="tenant-nonprofit-check">
        <input type="checkbox" checked={form.confirms_volunteer_led} onChange={(event) => update({ confirms_volunteer_led: event.target.checked })} />
        {t("form.confirmVolunteer")}
      </label>
      <div className="tenant-nonprofit-actions">
        <button type="submit" className="button-primary" disabled={busy || !formIsComplete(form)}>
          {t("form.submit")}
        </button>
      </div>
    </form>
  );
}

export function TenantNonprofitPanel() {
  const t = useTranslations("tenantSettings.nonprofit");
  const locale = useLocale();
  const toast = useToast();
  const confirm = useConfirm();
  const [state, setState] = useState<NonprofitState | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<NonprofitState>(API)
      .then((value) => { if (!cancelled) setState(value); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  async function call(path: string, init: RequestInit, success: string) {
    setBusy(true);
    try {
      setState(await browserApiFetch<NonprofitState>(path, init));
      toast(success, "success");
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("error"), "error");
    } finally {
      setBusy(false);
    }
  }

  function submit(form: FormState) {
    const body = { ...form, website_url: form.website_url.trim() || null, evidence: form.evidence.trim() || null };
    void call(`${API}/application`, { method: "POST", body: JSON.stringify(body) }, t("submitted"));
  }

  async function withdraw() {
    const ok = await confirm({ tone: "danger", message: t("withdrawConfirm"), confirmLabel: t("withdraw") });
    if (ok) await call(`${API}/application`, { method: "DELETE" }, t("withdrawn"));
  }

  if (failed) return <StatusBanner tone="error" message={t("loadFailed")} />;
  if (!state) return <p className="muted">{t("loading")}</p>;

  const pending = state.applications.find((row) => row.status === "pending") ?? null;
  const latestRejected = state.status === "rejected" ? state.applications.find((row) => row.status === "rejected") ?? null : null;
  const canApply = state.status === "none" || state.status === "rejected";

  return (
    <div className="tenant-abo-stack tenant-nonprofit">
      <section className="card tenant-nonprofit-card">
        <div className="tenant-nonprofit-card-head">
          <h2 className="tenant-nonprofit-heading">{t("title")}</h2>
          <Badge variant={STATUS_VARIANT[state.status]} dot>{t(`status.${state.status}`)}</Badge>
        </div>
        <p className="muted">{t("intro")}</p>
        {state.status === "approved" && state.approved_at ? (
          <StatusBanner tone="success" message={t("approvedSince", { date: formatDateTime(state.approved_at, locale) })} />
        ) : null}
        {state.status === "approved" && !state.verified_at ? <StatusBanner tone="warning" message={t("verificationMissing")} /> : null}
        {pending ? (
          <>
            <StatusBanner tone="neutral" message={t("pendingInfo", { date: formatDateTime(pending.requested_at, locale) })} />
            <div className="tenant-nonprofit-actions">
              <button type="button" className="button-secondary" disabled={busy} onClick={() => void withdraw()}>{t("withdraw")}</button>
            </div>
          </>
        ) : null}
        {latestRejected ? (
          <StatusBanner tone="warning" message={t("rejectedInfo", { reason: latestRejected.decision_note ?? "" })} />
        ) : null}
        {state.revoked_at && state.status === "none" ? <StatusBanner tone="neutral" message={t("revokedInfo")} /> : null}
        <p className="field-help">{t("noAutoBooking")}</p>
      </section>

      {canApply ? (
        <section className="card tenant-nonprofit-card">
          <ApplicationForm state={state} busy={busy} onSubmit={submit} />
        </section>
      ) : null}

      <section className="card tenant-nonprofit-card">
        <h2 className="tenant-nonprofit-heading">{t("plans.title")}</h2>
        <p className="muted">{state.eligible ? t("plans.eligibleHint") : t("plans.notEligibleHint")}</p>
        <PlanCards plans={state.plans} />
        {state.eligible ? (
          <p className="muted">
            {t("plans.howToBook")} <DocsLink page="einstellungen" anchor="nonprofit">{t("docsLink")}</DocsLink>
          </p>
        ) : null}
      </section>
    </div>
  );
}
