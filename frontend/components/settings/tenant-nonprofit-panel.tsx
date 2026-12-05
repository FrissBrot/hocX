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
// über die bestehende Abo-Verwaltung des Betreibers (kein Self-Service); die Genehmigung bucht nichts
// automatisch. Seit 4.12.2026: Zulassung alle 2 Jahre bestätigen (Formular ab 30 Tage vor Ablauf,
// vorbelegt mit dem letzten Stand), Hinweise zu Ablauf, Entzug mit der Verifizierung und «nur lesen».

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

export type NonprofitDetails = {
  legal_form: string;
  purpose: string;
  contribution: string;
  areas: string[];
  website_url: string | null;
  evidence: string | null;
  contact_name: string;
  contact_role: string;
};

export type NonprofitState = {
  status: "none" | "pending" | "approved" | "rejected";
  approved_at: string | null;
  revoked_at: string | null;
  /** admin | verification_revoked */
  revoked_reason?: string | null;
  expires_at?: string | null;
  reconfirmed_at?: string | null;
  /** Bestätigen-Formular offen (ab 30 Tage vor Ablauf) */
  confirm_due?: boolean;
  expired?: boolean;
  /** Nach Ablauf bestätigt: Antrag auf Verlängerung wartet auf hocX (seit) */
  renewal_requested_at?: string | null;
  /** Seit wann die Funktionen des Nonprofit-Abos nur noch lesbar sind (nach Entzug) */
  read_only_since?: string | null;
  details?: NonprofitDetails | null;
  confirmations?: { confirmed_at: string; changed: boolean; renewal_requested?: boolean }[];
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

export function formFromDetails(details: NonprofitDetails | null | undefined): FormState {
  if (!details) return EMPTY_FORM;
  return {
    legal_form: details.legal_form,
    purpose: details.purpose,
    contribution: details.contribution,
    areas: details.areas,
    website_url: details.website_url ?? "",
    evidence: details.evidence ?? "",
    contact_name: details.contact_name,
    contact_role: details.contact_role,
    // Die Bestätigungen gelten je Zeitpunkt: bewusst neu setzen
    confirms_no_profit: false,
    confirms_volunteer_led: false,
  };
}

function ApplicationForm({
  state,
  busy,
  onSubmit,
  mode = "apply",
  initial = EMPTY_FORM,
}: {
  state: NonprofitState;
  busy: boolean;
  onSubmit: (form: FormState) => void;
  /** apply: Antrag; confirm: Bestätigung vor Ablauf (verlängert sofort); renew: nach Ablauf (Antrag auf Verlängerung) */
  mode?: "apply" | "confirm" | "renew";
  initial?: FormState;
}) {
  const t = useTranslations("tenantSettings.nonprofit");
  const tLabels = useTranslations("common.nonprofit");
  const [form, setForm] = useState<FormState>(initial);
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
      <h3 className="tenant-nonprofit-heading">{mode === "apply" ? t("form.title") : t(`${mode}.title`)}</h3>
      <p className="muted">{mode === "apply" ? t("form.intro") : t(`${mode}.intro`)}</p>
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
          {mode === "apply" ? t("form.submit") : t(`${mode}.submit`)}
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
  // Vor Fälligkeit: Formular erst über «Angaben aktualisieren» öffnen
  const [editing, setEditing] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<NonprofitState>(API)
      .then((value) => { if (!cancelled) setState(value); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  async function call(path: string, init: RequestInit, success: string): Promise<boolean> {
    setBusy(true);
    try {
      setState(await browserApiFetch<NonprofitState>(path, init));
      toast(success, "success");
      return true;
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("error"), "error");
      return false;
    } finally {
      setBusy(false);
    }
  }

  function submit(form: FormState) {
    const body = { ...form, website_url: form.website_url.trim() || null, evidence: form.evidence.trim() || null };
    void call(`${API}/application`, { method: "POST", body: JSON.stringify(body) }, t("submitted"));
  }

  function confirmDetails(form: FormState) {
    const body = { ...form, website_url: form.website_url.trim() || null, evidence: form.evidence.trim() || null };
    // Nach Ablauf verlängert die Bestätigung nicht selbst: Antrag, den hocX prüft
    const done = state?.expired ? t("renew.done") : t("confirm.done");
    void call(`${API}/confirmation`, { method: "POST", body: JSON.stringify(body) }, done).then((ok) => { if (ok) setEditing(false); });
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
  const renewalPending = state.status === "approved" && !!state.renewal_requested_at;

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
        {state.status === "approved" && state.expires_at ? (
          <p className="muted">
            {t("validUntil", { date: formatDateTime(state.expires_at, locale) })}
            {state.reconfirmed_at ? ` · ${t("reconfirmedOn", { date: formatDateTime(state.reconfirmed_at, locale) })}` : ""}
          </p>
        ) : null}
        {state.status === "approved" && state.expired && !renewalPending ? <StatusBanner tone="warning" message={t("expiredInfo")} /> : null}
        {renewalPending && state.renewal_requested_at ? (
          <StatusBanner tone="neutral" message={t("renew.pending", { date: formatDateTime(state.renewal_requested_at, locale) })} />
        ) : null}
        {state.status === "approved" && state.confirm_due && !state.expired && state.expires_at ? (
          <StatusBanner tone="warning" message={t("confirm.due", { date: formatDateTime(state.expires_at, locale) })} />
        ) : null}
        {state.read_only_since ? (
          <StatusBanner tone="error" message={t("readOnlyInfo", { date: formatDateTime(state.read_only_since, locale) })} />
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
        {state.revoked_at && state.status === "none" ? (
          <StatusBanner tone="neutral" message={state.revoked_reason === "verification_revoked" ? t("revokedWithVerificationInfo") : t("revokedInfo")} />
        ) : null}
        <p className="field-help">{state.status === "approved" ? t("nextSteps") : t("noAutoBooking")}</p>
      </section>

      {canApply ? (
        <section className="card tenant-nonprofit-card">
          <ApplicationForm state={state} busy={busy} onSubmit={submit} />
        </section>
      ) : null}

      {state.status === "approved" && (!state.confirm_due || renewalPending) ? (
        <div className="tenant-nonprofit-actions">
          <button
            type="button"
            className="button-secondary"
            aria-expanded={editing}
            aria-controls="tenant-nonprofit-confirm"
            onClick={() => setEditing((current) => !current)}
          >
            {renewalPending ? t("renew.update") : t("confirm.update")}
          </button>
        </div>
      ) : null}

      {state.status === "approved" && ((state.confirm_due && !renewalPending) || editing) ? (
        <section className="card tenant-nonprofit-card" id="tenant-nonprofit-confirm">
          {/* key: nach einer Bestätigung neu vorbelegen */}
          <ApplicationForm
            key={state.renewal_requested_at ?? state.reconfirmed_at ?? "first"}
            state={state}
            busy={busy}
            mode={state.expired ? "renew" : "confirm"}
            initial={formFromDetails(state.details)}
            onSubmit={confirmDetails}
          />
        </section>
      ) : null}

      <section className="card tenant-nonprofit-card">
        <h2 className="tenant-nonprofit-heading">{t("plans.title")}</h2>
        <p className="muted">{state.eligible ? t("plans.eligibleHint") : t("plans.notEligibleHint")}</p>
        <PlanCards plans={state.plans} />
        <p className="muted">
          {state.eligible ? t("plans.howToBook") : t("plans.howToBookAfterApproval")}{" "}
          <DocsLink page="einstellungen" anchor="nonprofit">{t("docsLink")}</DocsLink>
        </p>
      </section>
    </div>
  );
}
