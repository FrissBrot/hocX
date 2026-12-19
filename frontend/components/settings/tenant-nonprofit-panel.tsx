"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DocsLink } from "@/components/ui/help-popover";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { formatPlanPrice } from "@/components/website/website-plan-features";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime, formatFileSize } from "@/lib/utils/format";

// hocX Nonprofit in Einstellungen › Abo & Nutzung (Reiter «Nonprofit»), Design «hocX Nonprofit Antrag»
// (Release 1.18): je Zustand eine Hero-Karte mit Titel, Lead, Eckdaten und einer Hauptaktion; der Antrag
// bzw. die Bestätigung öffnen im Popup (Entwurf wird dabei automatisch gespeichert). Darunter die
// Nonprofit-Abos als Karten aus dem Preiskatalog. Gebucht wird über die bestehende Abo-Verwaltung des
// Betreibers (kein Self-Service); die Genehmigung bucht nichts automatisch. Zulassung alle 2 Jahre
// bestätigen (Formular ab 30 Tage vor Ablauf, vorbelegt), Hinweise zu Ablauf, Entzug und «nur lesen».

const API = "/api/nonprofit";
const FORM_ID = "tenant-nonprofit-form";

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

/** Pflichtangaben neben den beiden Bestätigungen (6 Pflicht total). */
type RequiredField = "purpose" | "contribution" | "contactName" | "contactRole";
const REQUIRED_FIELDS: readonly RequiredField[] = ["purpose", "contribution", "contactName", "contactRole"];

/** Fehlende Pflichtangaben je Feld (Schlüssel = `form.*` im Namespace): Entwurf und Antrag zeigen dieselbe Liste. */
export function missingFields(form: FormState): (RequiredField | "website")[] {
  const missing: (RequiredField | "website")[] = [];
  if (!form.purpose.trim()) missing.push("purpose");
  if (!form.contribution.trim()) missing.push("contribution");
  if (!form.contact_name.trim()) missing.push("contactName");
  if (!form.contact_role.trim()) missing.push("contactRole");
  if (form.website_url.trim() && !WEBSITE_PATTERN.test(form.website_url.trim())) missing.push("website");
  return missing;
}

/** Nur die vier Textfelder (ohne Website-Format), für den Fortschritt «N von 6 Pflichtangaben». */
export function missingRequiredFields(form: FormState): RequiredField[] {
  return REQUIRED_FIELDS.filter((key) =>
    key === "purpose" ? !form.purpose.trim()
      : key === "contribution" ? !form.contribution.trim()
        : key === "contactName" ? !form.contact_name.trim()
          : !form.contact_role.trim(),
  );
}

export function formIsComplete(form: FormState): boolean {
  return missingFields(form).length === 0 && form.confirms_no_profit && form.confirms_volunteer_led;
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

type FormMode = "apply" | "confirm" | "renew";
type SaveState = "idle" | "saving" | "saved" | "failed";

/** Autosave des Entwurfs ca. 1 s nach der letzten Eingabe */
const DRAFT_DELAY_MS = 1000;

function draftBody(form: FormState) {
  // Die zwei Bestätigungen gelten je Zeitpunkt und werden nie gespeichert
  const { confirms_no_profit: _a, confirms_volunteer_led: _b, ...fields } = form; // eslint-disable-line @typescript-eslint/no-unused-vars
  return fields;
}

/** Nonprofit-Abos als Karten (Preise und Umfang unverändert aus dem Preiskatalog). */
function PlanCards({ plans }: { plans: NonprofitPlan[] }) {
  const t = useTranslations("tenantSettings.nonprofit");
  const locale = useLocale();
  if (plans.length === 0) return <p className="muted">{t("plans.empty")}</p>;
  return (
    <ul className="tenant-nonprofit-plans">
      {plans.map((plan) => {
        const yearly = plan.price_yearly_rp !== null;
        const amount = yearly ? formatPlanPrice(plan.price_yearly_rp as number, locale) : plan.price_monthly_rp !== null ? formatPlanPrice(plan.price_monthly_rp, locale) : null;
        const unit = yearly ? t("plans.yearUnit") : plan.price_monthly_rp !== null ? t("plans.monthUnit") : null;
        const monthly = yearly && plan.price_monthly_rp !== null ? t("plans.orMonthly", { price: formatPlanPrice(plan.price_monthly_rp, locale) }) : null;
        return (
          <li key={plan.code} className="tenant-nonprofit-plan">
            <div className="tenant-nonprofit-plan-head">
              <strong>{plan.name}</strong>
              {plan.current ? <Badge variant="success">{t("plans.yours")}</Badge> : null}
            </div>
            {plan.description ? <p className="muted">{plan.description}</p> : null}
            <p className="tenant-nonprofit-plan-price">
              <span className="tenant-nonprofit-plan-amount">{amount ?? t("plans.onRequest")}</span>
              {unit ? <span className="tenant-nonprofit-plan-unit"> {unit}</span> : null}
            </p>
            {monthly ? <p className="tenant-nonprofit-plan-mon muted">{monthly}</p> : null}
            <ul className="tenant-nonprofit-plan-stats">
              <li>
                <span aria-hidden="true" className="tenant-nonprofit-plan-check">✓</span>
                {plan.included_user_limit === null ? t("plans.unlimitedUsers") : t("plans.users", { count: plan.included_user_limit })}
              </li>
              <li>
                <span aria-hidden="true" className="tenant-nonprofit-plan-check">✓</span>
                {plan.included_storage_bytes === null ? t("plans.unlimitedStorage") : t("plans.storage", { size: formatFileSize(plan.included_storage_bytes, locale) })}
              </li>
            </ul>
          </li>
        );
      })}
    </ul>
  );
}

type Fact = { label: string; value: string };

function Facts({ items }: { items: Fact[] }) {
  if (items.length === 0) return null;
  return (
    <dl className="tenant-nonprofit-facts">
      {items.map((fact) => (
        <div key={fact.label} className="tenant-nonprofit-fact">
          <dt className="field-label">{fact.label}</dt>
          <dd>{fact.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Antragsformular (im Popup). Kontrolliert: der Formularstand liegt im Panel, damit der Senden-Knopf im Fuss steht. */
function ApplicationForm({
  state,
  value,
  mode,
  onChange,
  onSubmit,
}: {
  state: NonprofitState;
  value: FormState;
  /** apply: Antrag; confirm: Bestätigung vor Ablauf; renew: nach Ablauf (Antrag auf Verlängerung) */
  mode: FormMode;
  onChange: (form: FormState) => void;
  onSubmit: (form: FormState) => void;
}) {
  const t = useTranslations("tenantSettings.nonprofit");
  const tLabels = useTranslations("common.nonprofit");
  const update = (patch: Partial<FormState>) => onChange({ ...value, ...patch });
  const toggleArea = (area: string, checked: boolean) =>
    update({ areas: checked ? [...value.areas, area] : value.areas.filter((item) => item !== area) });

  return (
    <ModalSaveForm
      id={FORM_ID}
      className="grid tenant-nonprofit-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (formIsComplete(value)) onSubmit(value);
      }}
    >
      <h3 className="tenant-nonprofit-section">{t("form.sectionOrg")}</h3>
      <label className="field-stack">
        <span className="field-label">{t("form.legalForm")}</span>
        <Select value={value.legal_form} onChange={(event) => update({ legal_form: event.target.value })}>
          {state.legal_forms.map((code) => (
            <option key={code} value={code}>{tLabels(`legalForms.${code}`)}</option>
          ))}
        </Select>
      </label>
      <label className="field-stack">
        <span className="field-label">{t("form.purpose")}<span className="tenant-nonprofit-req" aria-hidden="true">*</span></span>
        <textarea rows={4} maxLength={4000} required value={value.purpose} onChange={(event) => update({ purpose: event.target.value })} />
        <span className="field-help">{t("form.purposeHelp")}</span>
      </label>
      <label className="field-stack">
        <span className="field-label">{t("form.contribution")}<span className="tenant-nonprofit-req" aria-hidden="true">*</span></span>
        <textarea rows={4} maxLength={4000} required value={value.contribution} onChange={(event) => update({ contribution: event.target.value })} />
        <span className="field-help">{t("form.contributionHelp")}</span>
      </label>
      <fieldset className="tenant-nonprofit-areas">
        <legend className="field-label">{t("form.areas")}</legend>
        {state.areas.map((area) => (
          <label key={area} className="tenant-nonprofit-check">
            <input type="checkbox" checked={value.areas.includes(area)} onChange={(event) => toggleArea(area, event.target.checked)} />
            {tLabels(`areas.${area}`)}
          </label>
        ))}
      </fieldset>
      <h3 className="tenant-nonprofit-section">{t("form.sectionContact")}</h3>
      <div className="two-col">
        <label className="field-stack">
          <span className="field-label">{t("form.contactName")}<span className="tenant-nonprofit-req" aria-hidden="true">*</span></span>
          <input maxLength={200} required value={value.contact_name} onChange={(event) => update({ contact_name: event.target.value })} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("form.contactRole")}<span className="tenant-nonprofit-req" aria-hidden="true">*</span></span>
          <input maxLength={200} required value={value.contact_role} onChange={(event) => update({ contact_role: event.target.value })} />
          <span className="field-help">{t("form.contactRoleHelp")}</span>
        </label>
      </div>
      <label className="field-stack">
        <span className="field-label">{t("form.website")}</span>
        <input type="url" maxLength={500} inputMode="url" value={value.website_url} onChange={(event) => update({ website_url: event.target.value })} />
      </label>
      <label className="field-stack">
        <span className="field-label">{t("form.evidence")}</span>
        <input maxLength={2000} value={value.evidence} onChange={(event) => update({ evidence: event.target.value })} />
        <span className="field-help">{t("form.evidenceHelp")}</span>
      </label>
      <h3 className="tenant-nonprofit-section">{t("form.sectionConfirm")}</h3>
      <label className="tenant-nonprofit-check">
        <input type="checkbox" checked={value.confirms_no_profit} onChange={(event) => update({ confirms_no_profit: event.target.checked })} />
        {t("form.confirmNoProfit")}
      </label>
      <label className="tenant-nonprofit-check">
        <input type="checkbox" checked={value.confirms_volunteer_led} onChange={(event) => update({ confirms_volunteer_led: event.target.checked })} />
        {t("form.confirmVolunteer")}
      </label>
      {mode === "apply" ? <p className="field-help">{t("form.noChange")}</p> : null}
    </ModalSaveForm>
  );
}

export function TenantNonprofitPanel() {
  const t = useTranslations("tenantSettings.nonprofit");
  const tLabels = useTranslations("common.nonprofit");
  const locale = useLocale();
  const toast = useToast();
  const confirm = useConfirm();
  const [state, setState] = useState<NonprofitState | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  // Antrag bzw. Bestätigung im Popup (Entwurf wird dabei automatisch gespeichert)
  const [formOpen, setFormOpen] = useState(false);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const [savedTime, setSavedTime] = useState<string | null>(null);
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
    const current = pendingRef.current;
    if (!current) return inflightRef.current;
    pendingRef.current = null;
    setSaveState("saving");
    const run = inflightRef.current.then(async () => {
      try {
        const next = await browserApiFetch<NonprofitState>(`${API}/draft`, { method: "PUT", body: JSON.stringify(draftBody(current)) });
        setState((value) => (value ? { ...value, draft: next.draft } : next));
        setSavedTime(new Date().toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }));
        setSaveState(pendingRef.current ? "saving" : "saved");
      } catch {
        setSaveState("failed");
      }
    });
    inflightRef.current = run;
    return run;
  }, [locale]);

  useEffect(() => () => { void flushDraft(); }, [flushDraft]);

  function onFormChange(next: FormState) {
    setForm(next);
    pendingRef.current = next;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => void flushDraft(), DRAFT_DELAY_MS);
  }

  function openForm(initial: FormState) {
    setForm(initial);
    setSaveState("idle");
    setSavedTime(null);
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

  async function submit(data: FormState) {
    // Knopf sofort sperren (auch während des abschliessenden Entwurf-Flush), kein Doppel-Submit
    setBusy(true);
    await settleDraft();
    const body = { ...data, website_url: data.website_url.trim() || null, evidence: data.evidence.trim() || null };
    if (await call(`${API}/application`, { method: "POST", body: JSON.stringify(body) }, t("submitted"))) setFormOpen(false);
  }

  async function confirmDetails(data: FormState) {
    setBusy(true);
    await settleDraft();
    const body = { ...data, website_url: data.website_url.trim() || null, evidence: data.evidence.trim() || null };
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
  const draftForm = draft ? formFromDraft(draft) : null;
  const initialForm = draftForm ?? (mode === "apply" ? EMPTY_FORM : formFromDetails(state.details));

  const fmt = (value: string) => formatDateTime(value, locale);
  const progressValue = (source: FormState) => {
    const textMissing = missingRequiredFields(source);
    const labels = [...textMissing.map((key) => t(`form.${key}`)), t("draft.confirmationsLabel")];
    const list = new Intl.ListFormat(locale, { type: "conjunction" }).format(labels);
    return t("draft.progressValue", { filled: REQUIRED_FIELDS.length - textMissing.length, list });
  };

  // Höchstens ein Hinweis, der wichtigste zuerst (ergänzt die Hero-Karte)
  let hint: { tone: "error" | "warning" | "info"; message: string } | null = null;
  if (state.read_only_since) hint = { tone: "error", message: t("readOnlyInfo", { date: fmt(state.read_only_since) }) };
  else if (approved && !state.verified_at) hint = { tone: "warning", message: t("verificationMissing") };
  else if (approved && state.expired && !renewalPending) hint = { tone: "warning", message: t("expiredInfo") };
  else if (approved && state.confirm_due && !state.expired && !renewalPending && state.expires_at) {
    hint = { tone: "warning", message: t("confirm.due", { date: fmt(state.expires_at) }) };
  } else if (approved && renewalPending) {
    hint = { tone: "info", message: t("renewalPendingInfo") };
  } else if (state.revoked_at && state.status === "none" && !state.read_only_since) {
    hint = { tone: "info", message: state.revoked_reason === "verification_revoked" ? t("revokedWithVerificationInfo") : t("revokedInfo") };
  }

  // Hero-Karte je Zustand: Titel, Lead, Eckdaten und Aktionen
  type Action = { label: string; onClick: () => void; kind: "primary" | "secondary" | "ghost"; dialog?: boolean };
  let heroTitle = t("hero.none.title");
  let heroLead = t("intro");
  const facts: Fact[] = [];
  const actions: Action[] = [];

  if (draft && canApply) {
    heroTitle = t("hero.draft.title");
    heroLead = t("hero.draft.lead");
    facts.push({ label: t("facts.lastEdited"), value: draft.updated_by ? t("draft.lastEditedValue", { name: draft.updated_by, date: fmt(draft.updated_at) }) : fmt(draft.updated_at) });
    facts.push({ label: t("facts.progress"), value: progressValue(draftForm as FormState) });
    actions.push({ label: t("draft.discard"), onClick: () => void discardDraft(), kind: "ghost" });
    actions.push({ label: t("draft.resume"), onClick: () => openForm(initialForm), kind: "primary", dialog: true });
  } else if (pending) {
    heroTitle = t("hero.pending.title");
    heroLead = t("hero.pending.lead");
    facts.push({ label: t("facts.submitted"), value: fmt(pending.requested_at) });
    facts.push({ label: t("facts.form"), value: tLabels(`legalForms.${pending.legal_form}`) });
    if (pending.areas?.length) facts.push({ label: t("facts.areas"), value: pending.areas.map((area) => tLabels(`areas.${area}`)).join(", ") });
    if (pending.evidence) facts.push({ label: t("facts.evidence"), value: pending.evidence });
    actions.push({ label: t("withdraw"), onClick: () => void withdraw(), kind: "secondary" });
  } else if (approved) {
    heroTitle = t("hero.approved.title");
    heroLead = state.verified_at ? t("hero.approved.leadVerified") : t("hero.approved.lead");
    if (state.approved_at) facts.push({ label: t("facts.approvedSince"), value: fmt(state.approved_at) });
    if (state.expires_at) {
      facts.push({ label: t("facts.validUntil"), value: state.confirm_due || state.expired ? fmt(state.expires_at) : t("facts.validUntilNote", { date: fmt(state.expires_at) }) });
    }
    const current = state.plans.find((plan) => plan.current);
    if (current) facts.push({ label: t("facts.abo"), value: current.name });
    if (renewalPending) actions.push({ label: t("renew.update"), onClick: () => openForm(initialForm), kind: "secondary", dialog: true });
    else if (state.expired) actions.push({ label: t("renew.submit"), onClick: () => openForm(initialForm), kind: "primary", dialog: true });
    else if (state.confirm_due) actions.push({ label: t("confirm.submit"), onClick: () => openForm(initialForm), kind: "primary", dialog: true });
    else actions.push({ label: t("confirm.update"), onClick: () => openForm(initialForm), kind: "secondary", dialog: true });
  } else if (latestRejected) {
    heroTitle = t("hero.rejected.title");
    heroLead = t("hero.rejected.lead");
    facts.push({ label: t("facts.decided"), value: fmt(latestRejected.decided_at ?? latestRejected.requested_at) });
    if (latestRejected.decision_note) facts.push({ label: t("facts.reason"), value: latestRejected.decision_note });
    actions.push({ label: t("actions.applyAgain"), onClick: () => openForm(EMPTY_FORM), kind: "primary", dialog: true });
  } else {
    // «Kein Antrag» (ggf. nach Entzug)
    const revoked = !!state.revoked_at;
    heroTitle = t("hero.none.title");
    heroLead = revoked ? t("hero.revokedLead") : t("intro");
    if (state.read_only_since) facts.push({ label: t("facts.readOnlySince"), value: fmt(state.read_only_since) });
    actions.push({ label: revoked ? t("actions.applyAgain") : t("actions.apply"), onClick: () => openForm(EMPTY_FORM), kind: "primary", dialog: true });
  }

  // Zustands-Badge: im Entwurf «Entwurf» (warnend), sonst aus dem Antragsstatus
  const badgeVariant: BadgeVariant = draft && canApply ? "warning" : STATUS_VARIANT[state.status];
  const badgeLabel = draft && canApply ? t("draft.badge") : t(`status.${state.status}`);

  const modalTitle = mode === "apply" ? t("form.title") : t(`${mode}.title`);
  const modalIntro = mode === "apply" ? t("form.intro") : t(`${mode}.intro`);
  const submitLabel = mode === "apply" ? t("form.submit") : t(`${mode}.submit`);
  const cancelLabel = mode === "confirm" ? t("form.cancel") : t("form.later");
  const saveText = saveState === "saving" ? t("draft.saving")
    : saveState === "saved" ? t("draft.savedAt", { time: savedTime ?? "" })
      : saveState === "failed" ? t("draft.saveFailed") : t("draft.autosaveHint");

  return (
    <div className="tenant-abo-stack tenant-nonprofit">
      <section className="card tenant-nonprofit-card">
        <div className="tenant-nonprofit-card-head">
          <div className="tenant-nonprofit-hero-title">
            <span className="field-help">{t("title")}</span>
            <h2 className="tenant-nonprofit-heading">{heroTitle}</h2>
          </div>
          <Badge variant={badgeVariant} dot>{badgeLabel}</Badge>
        </div>
        <p className="muted">{heroLead}</p>
        <Facts items={facts} />
        {hint ? <StatusBanner tone={hint.tone} message={hint.message} /> : null}
        {actions.length > 0 ? (
          <div className="tenant-nonprofit-actions">
            {actions.map((action) => (
              <button
                key={action.label}
                type="button"
                className={`button-${action.kind}`}
                disabled={busy}
                aria-haspopup={action.dialog ? "dialog" : undefined}
                onClick={action.onClick}
              >
                {action.label}
              </button>
            ))}
          </div>
        ) : null}
      </section>

      <section className="card tenant-nonprofit-card">
        <h2 className="tenant-nonprofit-heading">{t("plans.title")}</h2>
        <p className="muted">{state.eligible ? t("plans.eligibleHint") : t("plans.notEligibleHint")}</p>
        <PlanCards plans={state.plans} />
        <p className="field-help">
          {t("plans.footNote")} · <DocsLink page="einstellungen" anchor="nonprofit">{t("docsLink")}</DocsLink>
        </p>
      </section>

      <Modal
        open={formOpen && canEdit}
        title={modalTitle}
        description={modalIntro}
        onClose={closeForm}
        footerStart={<span role="status" className="tenant-nonprofit-save field-help">{saveText}</span>}
        footer={
          <div className="modal-footer-actions">
            <button type="button" className="button-secondary" onClick={closeForm}>{cancelLabel}</button>
            <button type="submit" form={FORM_ID} className="button-primary" disabled={busy || !formIsComplete(form)}>{submitLabel}</button>
          </div>
        }
      >
        <ApplicationForm
          state={state}
          value={form}
          mode={mode}
          onChange={onFormChange}
          onSubmit={(data) => void (mode === "apply" ? submit(data) : confirmDetails(data))}
        />
      </Modal>
    </div>
  );
}
