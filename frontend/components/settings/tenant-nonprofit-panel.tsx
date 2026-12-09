"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DocsLink } from "@/components/ui/help-popover";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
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

/** Serverseitiger Entwurf der Organisation (0930): für alle Administratoren sichtbar, ohne Bestätigungen. */
export type NonprofitDraft = {
  legal_form: string;
  purpose: string;
  contribution: string;
  areas: string[];
  website_url: string;
  evidence: string;
  contact_name: string;
  contact_role: string;
  updated_at: string;
  updated_by: string | null;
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
  draft?: NonprofitDraft | null;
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

/** Fehlende Pflichtangaben je Feld (Schlüssel = `form.*` im Namespace): Entwurf und Antrag zeigen dieselbe Liste. */
export function missingFields(form: FormState): ("purpose" | "contribution" | "contactName" | "contactRole" | "website")[] {
  const missing: ReturnType<typeof missingFields> = [];
  if (!form.purpose.trim()) missing.push("purpose");
  if (!form.contribution.trim()) missing.push("contribution");
  if (!form.contact_name.trim()) missing.push("contactName");
  if (!form.contact_role.trim()) missing.push("contactRole");
  if (form.website_url.trim() && !WEBSITE_PATTERN.test(form.website_url.trim())) missing.push("website");
  return missing;
}

export function formIsComplete(form: FormState): boolean {
  return missingFields(form).length === 0 && form.confirms_no_profit && form.confirms_volunteer_led;
}

function PlanTable({ plans }: { plans: NonprofitPlan[] }) {
  const t = useTranslations("tenantSettings.nonprofit");
  const locale = useLocale();
  return (
    <DataTable
      columns={[t("plans.columns.plan"), t("plans.columns.price"), t("plans.columns.users"), t("plans.columns.storage")]}
      emptyMessage={t("plans.empty")}
    >
      {plans.map((plan) => (
        <tr key={plan.code}>
          <td>
            <strong>{plan.name}</strong>
            {plan.current ? <> <Badge variant="success">{t("plans.current")}</Badge></> : null}
            {plan.description ? <div className="muted">{plan.description}</div> : null}
          </td>
          <td className="num">
            {plan.price_yearly_rp !== null
              ? t("plans.perYear", { price: formatRappen(plan.price_yearly_rp, locale) })
              : plan.price_monthly_rp !== null
                ? t("plans.perMonth", { price: formatRappen(plan.price_monthly_rp, locale) })
                : t("plans.onRequest")}
            {plan.price_yearly_rp !== null && plan.price_monthly_rp !== null ? (
              <div className="muted">{t("plans.orMonthly", { price: formatRappen(plan.price_monthly_rp, locale) })}</div>
            ) : null}
          </td>
          <td>{plan.included_user_limit === null ? t("plans.unlimitedUsers") : t("plans.users", { count: plan.included_user_limit })}</td>
          <td>{plan.included_storage_bytes === null ? t("plans.unlimitedStorage") : t("plans.storage", { size: formatFileSize(plan.included_storage_bytes, locale) })}</td>
        </tr>
      ))}
    </DataTable>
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

/** Entwurf als Formularstand; die beiden Bestätigungen gelten je Zeitpunkt und werden nie gespeichert. */
export function formFromDraft(draft: NonprofitDraft): FormState {
  return {
    legal_form: draft.legal_form || EMPTY_FORM.legal_form,
    purpose: draft.purpose,
    contribution: draft.contribution,
    areas: draft.areas,
    website_url: draft.website_url,
    evidence: draft.evidence,
    contact_name: draft.contact_name,
    contact_role: draft.contact_role,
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
  onChange,
  showHeading = true,
}: {
  state: NonprofitState;
  busy: boolean;
  onSubmit: (form: FormState) => void;
  /** apply: Antrag; confirm: Bestätigung vor Ablauf (verlängert sofort); renew: nach Ablauf (Antrag auf Verlängerung) */
  mode?: "apply" | "confirm" | "renew";
  initial?: FormState;
  /** Jede Eingabe (Entwurf automatisch speichern) */
  onChange?: (form: FormState) => void;
  /** false im Popup: der Titel steht dort im Kopf des Dialogs */
  showHeading?: boolean;
}) {
  const t = useTranslations("tenantSettings.nonprofit");
  const tLabels = useTranslations("common.nonprofit");
  const [form, setForm] = useState<FormState>(initial);
  const update = (patch: Partial<FormState>) => {
    const next = { ...form, ...patch };
    setForm(next);
    onChange?.(next);
  };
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
      {showHeading ? <h3 className="tenant-nonprofit-heading">{mode === "apply" ? t("form.title") : t(`${mode}.title`)}</h3> : null}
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

type FormMode = "apply" | "confirm" | "renew";
type SaveState = "idle" | "saving" | "saved" | "failed";

/** Autosave des Entwurfs ca. 1 s nach der letzten Eingabe */
const DRAFT_DELAY_MS = 1000;

function draftBody(form: FormState) {
  // Die zwei Bestätigungen gelten je Zeitpunkt und werden nie gespeichert
  const { confirms_no_profit: _a, confirms_volunteer_led: _b, ...fields } = form; // eslint-disable-line @typescript-eslint/no-unused-vars
  return fields;
}

/** Eingereichte Angaben während der Prüfung (aus `applications[0]`). */
function SubmittedData({ row }: { row: NonprofitApplication }) {
  const t = useTranslations("tenantSettings.nonprofit");
  const tLabels = useTranslations("common.nonprofit");
  const items: [string, string][] = [
    [t("form.legalForm"), tLabels(`legalForms.${row.legal_form}`)],
    [t("form.purpose"), row.purpose],
    [t("form.contribution"), row.contribution],
    [t("form.areas"), (row.areas ?? []).map((area) => tLabels(`areas.${area}`)).join(", ")],
    [t("form.contactName"), `${row.contact_name} (${row.contact_role})`],
    [t("form.website"), row.website_url ?? ""],
    [t("form.evidence"), row.evidence ?? ""],
  ];
  return (
    <section className="card tenant-nonprofit-card" aria-labelledby="tenant-nonprofit-submitted">
      <h2 className="tenant-nonprofit-heading" id="tenant-nonprofit-submitted">{t("submittedData.title")}</h2>
      <dl className="tenant-nonprofit-facts">
        {items.filter(([, value]) => value).map(([label, value]) => (
          <div key={label} className="tenant-nonprofit-fact">
            <dt className="field-label">{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </section>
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
  // Antrag bzw. Bestätigung im Popup (Entwurf wird dabei automatisch gespeichert)
  const [formOpen, setFormOpen] = useState(false);
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const pendingRef = useRef<FormState | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inflightRef = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<NonprofitState>(API)
      .then((value) => { if (!cancelled) setState(value); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  /** Wartende Eingaben sofort als Entwurf speichern (nach 1 s Pause, beim Schliessen, beim Verlassen). */
  const flushDraft = useCallback((): Promise<void> => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    const form = pendingRef.current;
    if (!form) return inflightRef.current;
    pendingRef.current = null;
    setSaveState("saving");
    const run = inflightRef.current.then(async () => {
      try {
        const next = await browserApiFetch<NonprofitState>(`${API}/draft`, { method: "PUT", body: JSON.stringify(draftBody(form)) });
        setState((current) => (current ? { ...current, draft: next.draft } : next));
        setSaveState(pendingRef.current ? "saving" : "saved");
      } catch {
        setSaveState("failed");
      }
    });
    inflightRef.current = run;
    return run;
  }, []);

  useEffect(() => () => { void flushDraft(); }, [flushDraft]);

  function onFormChange(form: FormState) {
    pendingRef.current = form;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => void flushDraft(), DRAFT_DELAY_MS);
  }

  function openForm() {
    setSaveState("idle");
    setFormOpen(true);
  }

  function closeForm() {
    setFormOpen(false);
    void flushDraft();
  }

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

  /** Vor dem Einreichen: keine Eingabe mehr als Entwurf nachschieben (er würde den Antrag überleben). */
  async function settleDraft() {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    pendingRef.current = null;
    await inflightRef.current;
  }

  async function submit(form: FormState) {
    await settleDraft();
    const body = { ...form, website_url: form.website_url.trim() || null, evidence: form.evidence.trim() || null };
    if (await call(`${API}/application`, { method: "POST", body: JSON.stringify(body) }, t("submitted"))) setFormOpen(false);
  }

  async function confirmDetails(form: FormState) {
    await settleDraft();
    const body = { ...form, website_url: form.website_url.trim() || null, evidence: form.evidence.trim() || null };
    // Nach Ablauf verlängert die Bestätigung nicht selbst: Antrag, den hocX prüft
    const done = state?.expired ? t("renew.done") : t("confirm.done");
    if (await call(`${API}/confirmation`, { method: "POST", body: JSON.stringify(body) }, done)) setFormOpen(false);
  }

  async function withdraw() {
    const ok = await confirm({ tone: "danger", message: t("withdrawConfirm"), confirmLabel: t("withdraw") });
    if (ok) await call(`${API}/application`, { method: "DELETE" }, t("withdrawn"));
  }

  async function discardDraft() {
    const ok = await confirm({ tone: "danger", message: t("draft.discardConfirm"), confirmLabel: t("draft.discard") });
    if (!ok) return;
    await settleDraft();
    await call(`${API}/draft`, { method: "DELETE" }, t("draft.discarded"));
  }

  if (failed) return <StatusBanner tone="error" message={t("loadFailed")} />;
  if (!state) return <p className="muted">{t("loading")}</p>;

  const pending = state.applications.find((row) => row.status === "pending") ?? null;
  const latestRejected = state.status === "rejected" ? state.applications.find((row) => row.status === "rejected") ?? null : null;
  const canApply = state.status === "none" || state.status === "rejected";
  const approved = state.status === "approved";
  const renewalPending = approved && !!state.renewal_requested_at;
  const mode: FormMode = canApply ? "apply" : state.expired ? "renew" : "confirm";
  const canEdit = canApply || approved;
  const draft = canEdit ? state.draft ?? null : null;
  const missing = draft ? missingFields(formFromDraft(draft)) : [];
  const initialForm = draft ? formFromDraft(draft) : mode === "apply" ? EMPTY_FORM : formFromDetails(state.details);

  // Stand als Zeilen (Datum + Stand) statt einzelner Banner
  const rows: { key: string; date: string; label: string }[] = [];
  if (pending) rows.push({ key: "requested", date: pending.requested_at, label: t("rows.requested") });
  if (latestRejected) rows.push({ key: "rejected", date: latestRejected.decided_at ?? latestRejected.requested_at, label: t("rows.rejected") });
  if (approved && state.approved_at) rows.push({ key: "approved", date: state.approved_at, label: t("rows.approved") });
  if (approved && state.reconfirmed_at) rows.push({ key: "reconfirmed", date: state.reconfirmed_at, label: t("rows.reconfirmed") });
  if (approved && state.expires_at) rows.push({ key: "validUntil", date: state.expires_at, label: t("rows.validUntil") });
  if (renewalPending && state.renewal_requested_at) rows.push({ key: "renewal", date: state.renewal_requested_at, label: t("rows.renewalRequested") });
  if (state.revoked_at && state.status === "none") rows.push({ key: "revoked", date: state.revoked_at, label: t("rows.revoked") });
  if (state.read_only_since) rows.push({ key: "readOnly", date: state.read_only_since, label: t("rows.readOnly") });
  rows.sort((a, b) => b.date.localeCompare(a.date));

  // Höchstens ein Hinweis, der wichtigste zuerst
  let hint: { tone: "error" | "warning" | "info"; message: string } | null = null;
  if (state.read_only_since) hint = { tone: "error", message: t("readOnlyInfo", { date: formatDateTime(state.read_only_since, locale) }) };
  else if (approved && !state.verified_at) hint = { tone: "warning", message: t("verificationMissing") };
  else if (approved && state.expired && !renewalPending) hint = { tone: "warning", message: t("expiredInfo") };
  else if (approved && state.confirm_due && !state.expired && !renewalPending && state.expires_at) {
    hint = { tone: "warning", message: t("confirm.due", { date: formatDateTime(state.expires_at, locale) }) };
  } else if (latestRejected) hint = { tone: "warning", message: t("rejectedInfo", { reason: latestRejected.decision_note ?? "" }) };
  else if (state.revoked_at && state.status === "none") {
    hint = { tone: "info", message: state.revoked_reason === "verification_revoked" ? t("revokedWithVerificationInfo") : t("revokedInfo") };
  }

  // Hauptaktion der Seite (öffnet das Popup); mit Entwurf übernimmt «Weiter bearbeiten» im Entwurfsblock
  let actionLabel: string | null = null;
  let actionPrimary = true;
  if (canApply) actionLabel = state.status === "rejected" ? t("actions.applyAgain") : t("actions.apply");
  else if (approved && renewalPending) { actionLabel = t("renew.update"); actionPrimary = false; }
  else if (approved && state.expired) actionLabel = t("renew.submit");
  else if (approved && state.confirm_due) actionLabel = t("confirm.submit");
  else if (approved) { actionLabel = t("confirm.update"); actionPrimary = false; }

  const modalTitle = mode === "apply" ? t("form.title") : t(`${mode}.title`);
  const saveText = saveState === "saving" ? t("draft.saving") : saveState === "saved" ? t("draft.saved") : saveState === "failed" ? t("draft.saveFailed") : null;

  return (
    <div className="tenant-abo-stack tenant-nonprofit">
      <section className="card tenant-nonprofit-card">
        <div className="tenant-nonprofit-card-head">
          <h2 className="tenant-nonprofit-heading">{t("title")}</h2>
          <Badge variant={STATUS_VARIANT[state.status]} dot>{t(`status.${state.status}`)}</Badge>
        </div>
        <p className="muted">{t("intro")}</p>
        <DataTable columns={[t("rows.columnDate"), t("rows.columnState")]} emptyMessage={t("rows.none")}>
          {rows.map((row) => (
            <tr key={row.key}>
              <td className="num">{formatDateTime(row.date, locale)}</td>
              <td>{row.label}</td>
            </tr>
          ))}
        </DataTable>
        {hint ? <StatusBanner tone={hint.tone} message={hint.message} /> : null}
        <p className="field-help">{approved ? t("nextSteps") : t("noAutoBooking")}</p>
        {pending || (actionLabel && !draft) ? (
          <div className="tenant-nonprofit-actions">
            {pending ? <button type="button" className="button-secondary" disabled={busy} onClick={() => void withdraw()}>{t("withdraw")}</button> : null}
            {actionLabel && !draft ? (
              <button type="button" className={actionPrimary ? "button-primary" : "button-secondary"} disabled={busy} aria-haspopup="dialog" onClick={openForm}>
                {actionLabel}
              </button>
            ) : null}
          </div>
        ) : null}
      </section>

      {draft ? (
        <section className="card tenant-nonprofit-card" aria-labelledby="tenant-nonprofit-draft">
          <div className="tenant-nonprofit-card-head">
            <h2 className="tenant-nonprofit-heading" id="tenant-nonprofit-draft">{t("draft.title")}</h2>
            <Badge variant="warning" dot>{t("draft.badge")}</Badge>
          </div>
          <p>
            {draft.updated_by
              ? t("draft.lastEdited", { name: draft.updated_by, date: formatDateTime(draft.updated_at, locale) })
              : t("draft.lastEditedAnon", { date: formatDateTime(draft.updated_at, locale) })}
          </p>
          <p className="muted">
            {missing.length > 0 ? t("draft.missing", { fields: missing.map((key) => t(`form.${key}`)).join(", ") }) : t("draft.complete")}
          </p>
          <p className="field-help">{t("draft.sharedHint")}</p>
          <div className="tenant-nonprofit-actions">
            <button type="button" className="button-ghost" disabled={busy} onClick={() => void discardDraft()}>{t("draft.discard")}</button>
            <button type="button" className="button-primary" disabled={busy} aria-haspopup="dialog" onClick={openForm}>{t("draft.resume")}</button>
          </div>
        </section>
      ) : null}

      {pending ? <SubmittedData row={pending} /> : null}

      <section className="card tenant-nonprofit-card">
        <h2 className="tenant-nonprofit-heading">{t("plans.title")}</h2>
        <p className="muted">{state.eligible ? t("plans.eligibleHint") : t("plans.notEligibleHint")}</p>
        <PlanTable plans={state.plans} />
        <p className="muted">
          {state.eligible ? t("plans.howToBook") : t("plans.howToBookAfterApproval")}{" "}
          <DocsLink page="einstellungen" anchor="nonprofit">{t("docsLink")}</DocsLink>
        </p>
      </section>

      <Modal open={formOpen && canEdit} title={modalTitle} onClose={closeForm}>
        <ApplicationForm
          state={state}
          busy={busy}
          mode={mode}
          initial={initialForm}
          showHeading={false}
          onChange={onFormChange}
          onSubmit={(form) => void (mode === "apply" ? submit(form) : confirmDetails(form))}
        />
        <p className="field-help" role="status">{saveText ?? t("draft.autosaveHint")}</p>
      </Modal>
    </div>
  );
}
