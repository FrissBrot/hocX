"use client";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";

// hocX Nonprofit im Adminportal: Seite /admin/nonprofit (Anträge prüfen) und Abschnitt im Tab
// «Verifizierung» eines Mandanten (Zulassung, Entzug, Umbuchen-Meldung). Genehmigen verifiziert die
// Organisation im selben Schritt (Backend, nonprofit_service.approve) und bucht kein Abo.
// Seit 4.12.2026 (Migration 0721): Zulassung gilt 24 Monate; Bestätigungen der Organisationen gehen
// hier zur Kenntnis, abgelaufene Zulassungen verlängert oder entzieht der Plattform-Admin (keine
// automatische Sperre), «nur lesen» nach Entzug und Periodenende erscheint als Meldung.

export type AdminNonprofitApplication = {
  id: string;
  tenant_id: string;
  current_tenant_name: string;
  tenant_name: string;
  status: "pending" | "approved" | "rejected" | "withdrawn";
  legal_form: string;
  purpose: string;
  contribution: string;
  areas: string[];
  website_url: string | null;
  evidence: string | null;
  /** Personendaten: nur für owner-Admins, sonst null */
  contact_name: string | null;
  contact_role: string | null;
  requested_by_email: string | null;
  requested_at: string;
  decided_at: string | null;
  decided_by_email: string | null;
  decision_note: string | null;
  tenant_verified_at: string | null;
  tenant_approved_at: string | null;
  tenant_plan_name: string | null;
};

export type AdminNonprofitConfirmation = {
  id: string;
  tenant_id: string;
  current_tenant_name: string;
  tenant_name: string;
  legal_form: string;
  purpose: string;
  contribution: string;
  areas: string[];
  website_url: string | null;
  evidence: string | null;
  /** Personendaten: nur für owner-Admins, sonst null */
  contact_name: string | null;
  contact_role: string | null;
  changed: boolean;
  /** Nach Ablauf bestätigt (0722): Antrag auf Verlängerung - verlängern oder entziehen */
  renewal_requested?: boolean;
  confirmed_by_email: string | null;
  confirmed_at: string;
  previous_expires_at: string | null;
  expires_at: string | null;
  acknowledged_at: string | null;
  acknowledged_by_email: string | null;
};

export type AdminTenantNonprofit = {
  tenant_id: string;
  tenant_name: string;
  approved_at: string | null;
  approved_by_email: string | null;
  revoked_at: string | null;
  revoked_note: string | null;
  /** admin | verification_revoked */
  revoked_reason?: string | null;
  expires_at?: string | null;
  reconfirmed_at?: string | null;
  expired?: boolean;
  read_only_since?: string | null;
  confirmations?: AdminNonprofitConfirmation[];
  verified_at: string | null;
  eligible: boolean;
  plan_code: string | null;
  plan_name: string | null;
  plan_nonprofit_only: boolean;
  needs_rebooking: boolean;
  applications: AdminNonprofitApplication[];
};

export type AdminNonprofitFollowup = {
  confirmations: AdminNonprofitConfirmation[];
  expired: AdminTenantNonprofit[];
  read_only: AdminTenantNonprofit[];
};

type StatusFilter = "pending" | "approved" | "rejected" | "withdrawn" | "all";
export type NonprofitCounts = Partial<Record<StatusFilter | "needs_rebooking" | "confirmations_open" | "renewals_open" | "expired" | "read_only", number>>;
type DecisionKind = "approve" | "reject" | "revoke" | "extend";
/** Ziel einer Entscheidung aus «Zur Kenntnis» (abgelaufene Zulassung oder Verlängerungsantrag) */
type DecisionTarget = Pick<AdminTenantNonprofit, "tenant_id" | "tenant_name" | "verified_at">;
type Decision = { kind: DecisionKind; tenantId: string; tenantName: string; application: AdminNonprofitApplication | null; verified: boolean };

const STATUS_VARIANTS: Record<AdminNonprofitApplication["status"], BadgeVariant> = {
  pending: "info",
  approved: "success",
  rejected: "danger",
  withdrawn: "neutral",
};

type TFunc = ReturnType<typeof useTranslations>;

function errorMessage(t: TFunc, error: unknown): string {
  const raw = error instanceof Error ? error.message : "";
  const key = raw.startsWith("apiError.") ? `errors.${raw.slice("apiError.".length)}` : null;
  return key && t.has(key) ? t(key) : t("errors.generic");
}

/** Antragsangaben als Definitionsliste (Modal und Verlauf); auch für Bestätigungen. */
function ApplicationDetails({ application }: { application: Pick<AdminNonprofitApplication, "legal_form" | "purpose" | "contribution" | "areas" | "website_url" | "evidence" | "contact_name" | "contact_role"> }) {
  const t = useTranslations("admin.nonprofit");
  const tForm = useTranslations("common.nonprofit");
  return (
    <dl className="admin-nonprofit-details">
      <dt>{t("fields.legalForm")}</dt>
      <dd>{tForm.has(`legalForms.${application.legal_form}`) ? tForm(`legalForms.${application.legal_form}`) : application.legal_form}</dd>
      <dt>{t("fields.purpose")}</dt>
      <dd className="admin-nonprofit-text">{application.purpose}</dd>
      <dt>{t("fields.contribution")}</dt>
      <dd className="admin-nonprofit-text">{application.contribution}</dd>
      <dt>{t("fields.areas")}</dt>
      <dd>{application.areas.length ? application.areas.map((area) => (tForm.has(`areas.${area}`) ? tForm(`areas.${area}`) : area)).join(", ") : "—"}</dd>
      <dt>{t("fields.contact")}</dt>
      <dd>{application.contact_name ? t("contactValue", { name: application.contact_name, role: application.contact_role ?? "" }) : "—"}</dd>
      <dt>{t("fields.website")}</dt>
      {/* Link nur als Text: Angabe eines Mandanten, wird nie automatisch geöffnet */}
      <dd className="admin-nonprofit-text">{application.website_url || "—"}</dd>
      <dt>{t("fields.evidence")}</dt>
      <dd className="admin-nonprofit-text">{application.evidence || "—"}</dd>
    </dl>
  );
}

function DecisionModal({ decision, onClose, onDone }: { decision: Decision | null; onClose: () => void; onDone: (state: AdminTenantNonprofit) => void }) {
  const t = useTranslations("admin.nonprofit");
  const toast = useToast();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => setNote(""), [decision]);

  if (!decision) return null;
  const noteRequired = decision.kind === "reject" || decision.kind === "revoke";

  async function submit() {
    if (!decision) return;
    setBusy(true);
    try {
      const state = await browserApiFetch<AdminTenantNonprofit>(`/api/admin/tenants/${decision.tenantId}/nonprofit/${decision.kind}`, {
        method: "POST",
        // Beim Genehmigen den geprüften Namen mitschicken: er wird mitverifiziert
        body: JSON.stringify(decision.kind === "approve" ? { note: note.trim() || null, expected_name: decision.tenantName } : { note: note.trim() || null }),
      });
      toast(t(`done.${decision.kind}`, { name: decision.tenantName }), "success");
      onDone(state);
      onClose();
    } catch (error) {
      toast(errorMessage(t, error), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open size={decision.application ? "wide" : "default"} title={t(`modal.${decision.kind}Title`, { name: decision.tenantName })} onClose={onClose}>
      <div className="grid">
        {decision.application ? <ApplicationDetails application={decision.application} /> : null}
        {decision.kind === "approve" ? (
          <StatusBanner tone="info" message={decision.verified ? t("modal.approveVerified") : t("modal.approveUnverified", { name: decision.tenantName })} />
        ) : null}
        <p className="muted">{t(`modal.${decision.kind}Hint`)}</p>
        <label className="field-stack">
          <span className="field-label">{noteRequired ? t("modal.reasonRequired") : t("modal.note")}</span>
          <textarea rows={3} maxLength={2000} value={note} onChange={(event) => setNote(event.target.value)} />
        </label>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("modal.cancel")}</button>
          <button
            type="button"
            className={decision.kind === "approve" || decision.kind === "extend" ? "button-primary" : "button-danger"}
            disabled={busy || (noteRequired && !note.trim())}
            onClick={() => void submit()}
          >
            {t(`actions.${decision.kind}`)}
          </button>
        </div>
      </div>
    </Modal>
  );
}

const renewalTarget = (row: AdminNonprofitConfirmation): DecisionTarget => ({ tenant_id: row.tenant_id, tenant_name: row.current_tenant_name, verified_at: null });

/** «Zur Kenntnis»: Bestätigungen der Organisationen (nach Ablauf als Verlängerungsantrag), abgelaufene Zulassungen (verlängern oder
 *  entziehen, keine automatische Sperre) und Mandanten mit Nonprofit-Abo «nur lesen» nach Entzug. */
function NonprofitFollowup({
  followup,
  canDecide,
  onDecide,
  onChanged,
}: {
  followup: AdminNonprofitFollowup;
  canDecide: boolean;
  onDecide: (kind: DecisionKind, tenant: DecisionTarget) => void;
  onChanged: () => void;
}) {
  const t = useTranslations("admin.nonprofit");
  const locale = useLocale();
  const toast = useToast();
  const [details, setDetails] = useState<AdminNonprofitConfirmation | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const total = followup.confirmations.length + followup.expired.length + followup.read_only.length;
  if (total === 0) return null;

  async function acknowledge(row: AdminNonprofitConfirmation) {
    setBusy(row.id);
    try {
      await browserApiFetch<AdminNonprofitConfirmation>(`/api/admin/nonprofit-confirmations/${row.id}/acknowledge`, { method: "POST" });
      toast(t("followup.acknowledged", { name: row.current_tenant_name }), "success");
      setDetails(null);
      onChanged();
    } catch (error) {
      toast(errorMessage(t, error), "error");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="admin-form-section" aria-labelledby="nonprofit-followup-title">
      <div className="admin-section-title" id="nonprofit-followup-title">{t("followup.title")}</div>
      <p className="muted">{t("followup.description")}</p>
      <DataTable density="compact" columns={[t("columns.organisation"), t("followup.columns.kind"), t("followup.columns.date"), t("columns.actions")]} emptyMessage={t("followup.empty")}>
        {followup.confirmations.map((row) => (
          <tr key={`c-${row.id}`}>
            <td><strong>{row.current_tenant_name}</strong></td>
            <td>
              {row.renewal_requested ? (
                <Badge variant="warning" dot>{t("followup.kinds.renewal")}</Badge>
              ) : (
                <Badge variant="info" dot>{t("followup.kinds.confirmation")}</Badge>
              )}
              <div className="muted">{row.changed ? t("followup.changed") : t("followup.unchanged")}</div>
            </td>
            <td className="muted">
              {formatDateTime(row.confirmed_at, locale)}
              {row.renewal_requested && row.previous_expires_at ? (
                <div>{t("followup.expiredOn", { date: formatDateTime(row.previous_expires_at, locale) })}</div>
              ) : row.expires_at ? (
                <div>{t("followup.validUntil", { date: formatDateTime(row.expires_at, locale) })}</div>
              ) : null}
            </td>
            <td>
              <div className="admin-nonprofit-row-actions">
                <button type="button" className="button-secondary" onClick={() => setDetails(row)}>{t("actions.details")}</button>
                {canDecide && row.renewal_requested ? (
                  <>
                    <button type="button" className="button-danger" onClick={() => onDecide("revoke", renewalTarget(row))}>{t("actions.revoke")}</button>
                    <button type="button" className="button-primary" onClick={() => onDecide("extend", renewalTarget(row))}>{t("actions.extend")}</button>
                  </>
                ) : canDecide ? (
                  <button type="button" className="button-primary" disabled={busy === row.id} onClick={() => void acknowledge(row)}>{t("actions.acknowledge")}</button>
                ) : null}
              </div>
            </td>
          </tr>
        ))}
        {followup.expired.map((row) => (
          <tr key={`e-${row.tenant_id}`}>
            <td><strong>{row.tenant_name}</strong></td>
            <td><Badge variant="warning" dot>{t("followup.kinds.expired")}</Badge></td>
            <td className="muted">{row.expires_at ? formatDateTime(row.expires_at, locale) : "—"}</td>
            <td>
              {canDecide ? (
                <div className="admin-nonprofit-row-actions">
                  <button type="button" className="button-danger" onClick={() => onDecide("revoke", row)}>{t("actions.revoke")}</button>
                  <button type="button" className="button-primary" onClick={() => onDecide("extend", row)}>{t("actions.extend")}</button>
                </div>
              ) : null}
            </td>
          </tr>
        ))}
        {followup.read_only.map((row) => (
          <tr key={`r-${row.tenant_id}`}>
            <td>
              <strong>{row.tenant_name}</strong>
              {row.plan_name ? <div className="muted">{t("currentPlan", { plan: row.plan_name })}</div> : null}
            </td>
            <td><Badge variant="danger" dot>{t("followup.kinds.readOnly")}</Badge></td>
            <td className="muted">{row.read_only_since ? formatDateTime(row.read_only_since, locale) : "—"}</td>
            <td className="muted">{t("followup.readOnlyHint")}</td>
          </tr>
        ))}
      </DataTable>
      {details ? (
        <Modal
          open
          size="wide"
          title={t(details.renewal_requested ? "followup.renewalDetailsTitle" : "followup.detailsTitle", { name: details.current_tenant_name })}
          onClose={() => setDetails(null)}
        >
          <div className="grid">
            {details.renewal_requested ? <StatusBanner tone="warning" message={t("followup.renewalHint")} /> : null}
            <StatusBanner tone="info" message={details.changed ? t("followup.changedHint") : t("followup.unchangedHint")} />
            <ApplicationDetails application={details} />
            {details.confirmed_by_email ? <p className="muted">{t("followup.confirmedBy", { email: details.confirmed_by_email })}</p> : null}
            {canDecide && details.renewal_requested ? (
              <div className="modal-actions">
                <button type="button" className="button-ghost" onClick={() => setDetails(null)}>{t("modal.cancel")}</button>
                <button type="button" className="button-danger" onClick={() => { const target = renewalTarget(details); setDetails(null); onDecide("revoke", target); }}>{t("actions.revoke")}</button>
                <button type="button" className="button-primary" onClick={() => { const target = renewalTarget(details); setDetails(null); onDecide("extend", target); }}>{t("actions.extend")}</button>
              </div>
            ) : canDecide ? (
              <div className="modal-actions">
                <button type="button" className="button-ghost" onClick={() => setDetails(null)}>{t("modal.cancel")}</button>
                <button type="button" className="button-primary" disabled={busy === details.id} onClick={() => void acknowledge(details)}>{t("actions.acknowledge")}</button>
              </div>
            ) : null}
          </div>
        </Modal>
      ) : null}
    </section>
  );
}

/** Seite /admin/nonprofit: Anträge mit Mandantenbezug, Angaben und aktuellem Verifizierungsstatus. */
export function AdminNonprofitApplications({
  initialApplications,
  initialCounts = null,
  initialFollowup = null,
  canDecide,
}: {
  initialApplications: AdminNonprofitApplication[];
  initialCounts?: NonprofitCounts | null;
  initialFollowup?: AdminNonprofitFollowup | null;
  canDecide: boolean;
}) {
  const t = useTranslations("admin.nonprofit");
  const locale = useLocale();
  const toast = useToast();
  const [filter, setFilter] = useState<StatusFilter>("pending");
  const [applications, setApplications] = useState(initialApplications);
  const [counts, setCounts] = useState<NonprofitCounts | null>(initialCounts);
  const [decision, setDecision] = useState<Decision | null>(null);
  const [details, setDetails] = useState<AdminNonprofitApplication | null>(null);
  const [followup, setFollowup] = useState<AdminNonprofitFollowup>(initialFollowup ?? { confirmations: [], expired: [], read_only: [] });

  const load = useCallback(
    async (status: StatusFilter) => {
      try {
        setApplications(await browserApiFetch<AdminNonprofitApplication[]>(`/api/admin/nonprofit-applications?status=${status}`));
      } catch (error) {
        toast(errorMessage(t, error), "error");
      }
      try {
        setFollowup(await browserApiFetch<AdminNonprofitFollowup>("/api/admin/nonprofit-followup"));
      } catch {
        // letzte bekannte Liste stehen lassen
      }
      try {
        setCounts(await browserApiFetch<NonprofitCounts>("/api/admin/nonprofit-applications/counts"));
      } catch {
        // letzte bekannte Zähler stehen lassen
      }
    },
    [t, toast]
  );

  function changeFilter(next: StatusFilter) {
    setFilter(next);
    void load(next);
  }

  const open = (kind: DecisionKind, row: AdminNonprofitApplication) =>
    setDecision({ kind, tenantId: row.tenant_id, tenantName: row.current_tenant_name, application: row, verified: row.tenant_verified_at !== null });

  return (
    <div className="grid">
      <DataToolbar title={t("title")} description={t("description")} />
      {counts?.needs_rebooking ? <StatusBanner tone="warning" message={t("rebookingNotice", { count: counts.needs_rebooking })} /> : null}
      <NonprofitFollowup
        followup={followup}
        canDecide={canDecide}
        onDecide={(kind, row) => setDecision({ kind, tenantId: row.tenant_id, tenantName: row.tenant_name, application: null, verified: row.verified_at !== null })}
        onChanged={() => void load(filter)}
      />
      <FilterTabs
        variant="chips"
        options={(["pending", "approved", "rejected", "withdrawn", "all"] as const).map((value) => ({ value, label: t(`filter.${value}`), count: counts?.[value] }))}
        value={filter}
        onChange={changeFilter}
      />
      <DataTable density="compact"
        columns={[t("columns.organisation"), t("columns.purpose"), t("columns.verification"), t("columns.requested"), t("columns.status"), t("columns.actions")]}
        emptyMessage={filter === "pending" ? t("emptyPending") : t("empty")}
      >
        {applications.map((row) => (
          <tr key={row.id}>
            <td>
              <strong>{row.current_tenant_name}</strong>
              {row.tenant_name !== row.current_tenant_name && <div className="muted">{t("requestedAs", { name: row.tenant_name })}</div>}
              {row.tenant_plan_name ? <div className="muted">{t("currentPlan", { plan: row.tenant_plan_name })}</div> : null}
            </td>
            <td className="admin-nonprofit-text">{row.purpose}</td>
            <td>
              {row.tenant_verified_at ? (
                <Badge variant="success" dot>{t("verified")}</Badge>
              ) : (
                <Badge variant="neutral">{t("notVerified")}</Badge>
              )}
            </td>
            <td className="muted">
              {formatDateTime(row.requested_at, locale)}
              {row.requested_by_email && <div>{row.requested_by_email}</div>}
            </td>
            <td>
              <Badge variant={STATUS_VARIANTS[row.status]}>{t(`status.${row.status}`)}</Badge>
              {row.decision_note && <div className="muted">{row.decision_note}</div>}
            </td>
            <td>
              <div className="admin-nonprofit-row-actions">
                <button type="button" className="button-secondary" onClick={() => setDetails(row)}>{t("actions.details")}</button>
                {row.status === "pending" && canDecide ? (
                  <button type="button" className="button-primary" onClick={() => open("approve", row)}>{t("actions.review")}</button>
                ) : null}
              </div>
            </td>
          </tr>
        ))}
      </DataTable>
      {details ? (
        <Modal open size="wide" title={t("detailsTitle", { name: details.current_tenant_name })} onClose={() => setDetails(null)}>
          <div className="grid">
            <ApplicationDetails application={details} />
            {details.status === "pending" && canDecide ? (
              <div className="modal-actions">
                <button type="button" className="button-danger" onClick={() => { setDetails(null); open("reject", details); }}>{t("actions.reject")}</button>
                <button type="button" className="button-primary" onClick={() => { setDetails(null); open("approve", details); }}>{t("actions.approve")}</button>
              </div>
            ) : null}
          </div>
        </Modal>
      ) : null}
      <DecisionModal decision={decision} onClose={() => setDecision(null)} onDone={() => void load(filter)} />
    </div>
  );
}

/** Abschnitt im Mandanten-Tab «Verifizierung»: Zulassung, Entzug, Meldung «umbuchen», Verlauf. */
export function AdminTenantNonprofitPanel({ tenantId, tenantName, canDecide }: { tenantId: string; tenantName: string; canDecide: boolean }) {
  const t = useTranslations("admin.nonprofit");
  const locale = useLocale();
  const toast = useToast();
  const [state, setState] = useState<AdminTenantNonprofit | null>(null);
  const [decision, setDecision] = useState<Decision | null>(null);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<AdminTenantNonprofit>(`/api/admin/tenants/${tenantId}/nonprofit`)
      .then((value) => { if (!cancelled) setState(value); })
      .catch((error: unknown) => toast(errorMessage(t, error), "error"));
    return () => { cancelled = true; };
  }, [tenantId, t, toast]);

  if (!state) return <p className="muted">{t("loading")}</p>;
  const pending = state.applications.find((row) => row.status === "pending") ?? null;
  const openRenewal = state.confirmations?.find((row) => row.renewal_requested && !row.acknowledged_at) ?? null;
  const open = (kind: DecisionKind) =>
    setDecision({ kind, tenantId, tenantName, application: kind === "approve" || kind === "reject" ? pending : null, verified: state.verified_at !== null });

  return (
    <section className="admin-form-section">
      <div className="admin-section-title">{t("tenant.title")}</div>
      <div className="admin-verification-status">
        {state.approved_at ? (
          <Badge variant={state.eligible ? "success" : "warning"} dot>{t("tenant.approved", { date: formatDateTime(state.approved_at, locale) })}</Badge>
        ) : pending ? (
          <Badge variant="info" dot>{t("status.pending")}</Badge>
        ) : (
          <Badge variant="neutral">{t("tenant.notApproved")}</Badge>
        )}
        {state.approved_by_email && <span className="muted">{t("tenant.by", { email: state.approved_by_email })}</span>}
      </div>
      {state.approved_at && state.expires_at ? (
        <p className="muted">
          {state.expired
            ? t("tenant.expired", { date: formatDateTime(state.expires_at, locale) })
            : t("tenant.validUntil", { date: formatDateTime(state.expires_at, locale) })}
          {state.reconfirmed_at ? ` · ${t("tenant.reconfirmed", { date: formatDateTime(state.reconfirmed_at, locale) })}` : ""}
        </p>
      ) : null}
      {openRenewal ? (
        <StatusBanner tone="warning" message={t("tenant.renewalPending", { date: formatDateTime(openRenewal.confirmed_at, locale) })} />
      ) : state.expired ? (
        <StatusBanner tone="warning" message={t("tenant.expiredHint")} />
      ) : null}
      {state.read_only_since ? (
        <StatusBanner tone="warning" message={t("tenant.readOnly", { date: formatDateTime(state.read_only_since, locale) })} />
      ) : null}
      {state.approved_at && !state.verified_at ? <StatusBanner tone="warning" message={t("tenant.verificationMissing")} /> : null}
      {state.needs_rebooking ? <StatusBanner tone="warning" message={t("tenant.needsRebooking", { plan: state.plan_name ?? state.plan_code ?? "" })} /> : null}
      {state.revoked_at && !state.approved_at ? (
        <StatusBanner
          tone="warning"
          message={
            state.revoked_reason === "verification_revoked"
              ? t("tenant.revokedWithVerification", { date: formatDateTime(state.revoked_at, locale) })
              : t("tenant.revoked", { date: formatDateTime(state.revoked_at, locale), note: state.revoked_note ?? "" })
          }
        />
      ) : null}
      {canDecide ? (
        <div className="docverify-actions-row">
          {pending ? (
            <>
              <button type="button" className="button-danger" onClick={() => open("reject")}>{t("actions.reject")}</button>
              <button type="button" className="button-primary" onClick={() => open("approve")}>{t("actions.approve")}</button>
            </>
          ) : null}
          {state.approved_at ? <button type="button" className="button-danger" onClick={() => open("revoke")}>{t("actions.revoke")}</button> : null}
          {state.approved_at ? <button type="button" className="button-secondary" onClick={() => open("extend")}>{t("actions.extend")}</button> : null}
        </div>
      ) : null}
      <DataTable density="compact" columns={[{ key: "requested", label: t("columns.requested"), numeric: true }, t("columns.purpose"), t("columns.status")]} emptyMessage={t("tenant.noApplications")}>
        {state.applications.map((row) => (
          <tr key={row.id}>
            <td className="muted num">{formatDateTime(row.requested_at, locale)}</td>
            <td className="admin-nonprofit-text">{row.purpose}</td>
            <td>
              <Badge variant={STATUS_VARIANTS[row.status]}>{t(`status.${row.status}`)}</Badge>
              {row.decision_note && <div className="muted">{row.decision_note}</div>}
            </td>
          </tr>
        ))}
      </DataTable>
      {state.confirmations && state.confirmations.length > 0 ? (
        <DataTable density="compact" columns={[{ key: "date", label: t("followup.columns.date"), numeric: true }, t("followup.columns.kind"), t("columns.status")]} emptyMessage={t("followup.empty")}>
          {state.confirmations.map((row) => (
            <tr key={row.id}>
              <td className="muted num">{formatDateTime(row.confirmed_at, locale)}</td>
              <td>{row.renewal_requested ? t("followup.kinds.renewal") : t("followup.kinds.confirmation")} · {row.changed ? t("followup.changed") : t("followup.unchanged")}</td>
              <td>
                {row.acknowledged_at ? (
                  <Badge variant="success">{t("followup.acknowledgedAt", { date: formatDateTime(row.acknowledged_at, locale) })}</Badge>
                ) : (
                  <Badge variant="info">{t("followup.open")}</Badge>
                )}
              </td>
            </tr>
          ))}
        </DataTable>
      ) : null}
      <DecisionModal decision={decision} onClose={() => setDecision(null)} onDone={setState} />
    </section>
  );
}
