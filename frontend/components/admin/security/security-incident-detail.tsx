"use client";

import Link from "next/link";
import type { Route } from "next";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Tabs } from "@/components/ui/tabs";
import { DurationField } from "@/components/admin/security/security-blocks";
import {
  IncidentActionsSection,
  IncidentPaneHead,
  NotifyTenantsPane,
  RevokeDevicePane,
  type IncidentPane,
} from "@/components/admin/security/security-incident-actions";
import { useAdminResource } from "@/components/admin/security/use-admin-resource";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch, type StepUpPurpose } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { parseBlockMinutes } from "@/lib/admin/security-blocks";
import {
  INCIDENT_STATUSES,
  durationParts,
  incidentLabel,
  isOpenStatus,
  severityVariant,
  statusVariant,
} from "@/lib/admin/security-incidents";
import { countryName } from "@/lib/utils/country";
import { ALERT_RULES } from "@/components/admin/security/security-alert-rules";
import { formatDateTime } from "@/lib/utils/format";
import type { IncidentActivity, IncidentStatus, IncidentTimelineEvent, SecurityIncident, SecurityIncidentDetail } from "@/types/admin-security";

// log_chain: Vorfall der Hash-Kette (1.14, backend services/log_chain_service.py), keine Alarmregel des Anmeldeschutzes
const KNOWN_RULES = new Set<string>([...ALERT_RULES, "log_chain"]);
// Regeln mit gekürztem Konto-Pseudonym als Subjekt (backend incidents.ACCOUNT_RULES)
const ACCOUNT_RULES = new Set(["account_attack", "stepup_failures", "authz_probe", "privileged_new_country", "session_location"]);
const STAGES = [1, 2, 3, 4, 5] as const;
const MAX_MINUTES = 30 * 24 * 60;

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function useRuleTitle() {
  const t = useTranslations("adminSecurity");
  return (rule: string) => t(`alerts.rules.${KNOWN_RULES.has(rule) ? rule : "unknown"}`);
}

/** Titel eines Vorfalls: erste Regel, bei gebündelten Regeln mit «+ n weitere» (1.7, Migration 0292). */
export function useIncidentTitle() {
  const t = useTranslations("adminSecurity.incidents");
  const ruleTitle = useRuleTitle();
  return (incident: Pick<SecurityIncident, "rule" | "rules">) => {
    const extra = (incident.rules ?? [incident.rule]).filter((rule) => rule !== incident.rule).length;
    return extra ? t("moreRules", { title: ruleTitle(incident.rule), count: extra }) : ruleTitle(incident.rule);
  };
}

/** Betroffen: Netz/Konto als gekürztes Pseudonym, Admin/Mandant mit Namen (nur owner sieht Vorfälle). */
export function useAffectedLabel() {
  const t = useTranslations("adminSecurity.incidents.affected");
  return (incident: Pick<SecurityIncident, "rule" | "subject" | "subject_label" | "tenant">) => {
    if (!incident.subject) return t("platform");
    if (["spraying", "network", "cross_tenant"].includes(incident.rule)) return t("net", { subject: incident.subject });
    if (ACCOUNT_RULES.has(incident.rule)) return t("account", { subject: incident.subject });
    if (incident.rule === "tenant") return t("tenant", { name: incident.tenant?.name ?? incident.subject_label ?? `#${incident.subject}` });
    if (incident.rule === "admin_mfa" || incident.rule === "admin_new_device") return t("admin", { name: incident.subject_label ?? `#${incident.subject}` });
    return incident.subject;
  };
}

export function useDurationText() {
  const t = useTranslations("adminSecurity.incidents.duration");
  return (seconds: number | null) => {
    if (seconds === null) return "–"; // i18n-ok: Platzhalter ohne Text
    const parts = durationParts(seconds);
    if (parts.days > 0) return t("days", { days: parts.days, hours: parts.hours });
    if (parts.hours > 0) return t("hours", { hours: parts.hours, minutes: parts.minutes });
    return t("minutes", { minutes: parts.minutes });
  };
}

function eventsHref(detail: SecurityIncidentDetail): string {
  const params = new URLSearchParams({ range: "14d" });
  for (const [key, value] of Object.entries(detail.event_filter)) if (value) params.set(key, value);
  return `/admin/security/events?${params.toString()}`;
}

/**
 * Vorfall als Popup (1.12, Design «hocX Incident Popup»; Vorfälle-Seite und Lagebild): Kopf mit Nummer,
 * Schwere, Status und Links; Steuerleiste mit Status und Zuständig; Reiter Überblick, Verlauf (mit
 * Notizen) und Beteiligte; Seitenleiste mit Aktionen, Datenschutz und gebündelten Regeln; unten
 * Fehlalarm/Abschliessen bzw. Wieder öffnen. Feste Höhe, nur Reiterinhalt und Seitenleiste scrollen.
 *
 * Status, Zuständig, Notizen und «Das war ich» speichern seit 1.12 ohne Passkey (Nutzer-Entscheid
 * 2026-12-03, Audit-Log bleibt); Sperren, Widerrufen, Sessions beenden, Mandanten informieren und das
 * Kennzeichen «Datenschutzverletzung» verlangen ihn weiter. Unteransichten (Abschliessen mit
 * Begründung, Netz sperren, Mandanten informieren, Geräte) ersetzen den Inhalt statt eines zweiten Modals.
 */
export function SecurityIncidentPopup({
  incidentId,
  from,
  onClose,
  onChanged,
}: {
  incidentId: number;
  /** Seite, aus der das Popup geöffnet wurde: bestimmt den Link «Im Lagebild öffnen»/«In Vorfällen öffnen» */
  from: "list" | "situation";
  onClose: () => void;
  onChanged?: () => void;
}) {
  const t = useTranslations("adminSecurity.incidents");
  const tRoot = useTranslations("adminSecurity");
  const locale = useLocale();
  const showToast = useToast();
  const headingId = useId();
  const ruleTitle = useRuleTitle();
  const affected = useAffectedLabel();
  const resource = useAdminResource<SecurityIncidentDetail>(`/api/admin/auth-security/incidents/${incidentId}`);
  const [busy, setBusy] = useState(false);
  const [pane, setPane] = useState<Pane | null>(null);
  const [tab, setTab] = useState("overview");
  const paneReturn = useRef<{ element: HTMLElement; key: string | null } | null>(null);
  const detail = resource.data;

  function reloadAll() {
    resource.reload();
    onChanged?.();
  }

  /** Vorfall-Bearbeitung ohne Passkey (1.12); `stepUp` nur für Aktionen mit Wirkung auf Zugänge/Aufbewahrung. */
  async function mutate(path: string, body: unknown, success: string, stepUp?: StepUpPurpose) {
    setBusy(true);
    try {
      const url = `/api/admin/auth-security/incidents/${incidentId}/${path}`;
      const init = { method: "POST", body: JSON.stringify(body) };
      if (stepUp) await stepUpFetch(stepUp, url, init);
      else await browserApiFetch(url, init);
      showToast(success, "success");
      reloadAll();
      return true;
    } catch (error) {
      showToast(t("detail.failed", { message: errorMessage(error) }), "error");
      return false;
    } finally {
      setBusy(false);
    }
  }

  function openPane(next: Pane) {
    const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    // Knöpfe im Fuss verschwinden während der Unteransicht: über ihr data-pane-return wiederfinden
    paneReturn.current = active ? { element: active, key: active.dataset.paneReturn ?? null } : null;
    setPane(next);
  }

  function closePane() {
    setPane(null);
  }

  // Unteransicht offen: Fokus auf ihre Überschrift; zurück: auf den auslösenden Knopf (bleibt gerendert, nur verborgen)
  useEffect(() => {
    if (pane) {
      document.getElementById(`incident-${incidentId}-pane-${pane.kind}`)?.focus();
    } else if (paneReturn.current) {
      const { element, key } = paneReturn.current;
      paneReturn.current = null;
      const target = element.isConnected ? element : key ? document.querySelector<HTMLElement>(`[data-pane-return="${key}"]`) : null;
      target?.focus();
    }
  }, [pane, incidentId]);

  function changeStatus(status: IncidentStatus) {
    if (!detail || busy || status === detail.status) return;
    // Abschliessen mit optionaler Begründung (Unteransicht), Neu/In Bearbeitung sofort
    if (!isOpenStatus(status)) {
      openPane({ kind: "close", status });
      return;
    }
    void mutate("status", { status }, t("detail.statusSaved", { status: tRoot(`statuses.${status}`) }));
  }

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(`${window.location.origin}/admin/security/incidents?incident=${incidentId}`);
      showToast(t("detail.linkCopied", { label: incidentLabel(incidentId) }), "success");
    } catch {
      showToast(t("detail.copyFailed"), "error");
    }
  }

  const open = detail ? isOpenStatus(detail.status) : false;
  const otherPage = from === "list"
    ? <Link href={`/admin/security?incident=${incidentId}` as Route} className="admin-security-inline-link">{t("detail.openInSituation")}</Link>
    : <Link href={`/admin/security/incidents?incident=${incidentId}` as Route} className="admin-security-inline-link">{t("detail.openInList")}</Link>;

  const header = (
    <div className="admin-incident-popup-head">
      <div className="admin-incident-badges">
        <code className="admin-incident-id">{incidentLabel(incidentId)}</code>
        {detail ? <Badge variant={severityVariant(detail.severity)} dot>{tRoot(`severity.${detail.severity}`)}</Badge> : null}
        {detail ? <Badge variant={statusVariant(detail.status)}>{tRoot(`statuses.${detail.status}`)}</Badge> : null}
        {detail ? <span className="muted">{detail.active ? t("active") : t("cleared")}</span> : null}
        {detail?.privacy_breach ? <Badge variant="warning">{t("detail.privacyBreachBadge")}</Badge> : null}
      </div>
      <h2 id={headingId} className="admin-incident-popup-title">{detail ? ruleTitle(detail.rule) : incidentLabel(incidentId)}</h2>
      {detail ? (
        <p className="muted admin-incident-popup-sub">
          {affected(detail)} · {t("detail.window", { start: formatDateTime(detail.window.start, locale), end: formatDateTime(detail.window.end, locale) })}
        </p>
      ) : null}
    </div>
  );
  const headerActions = (
    <span className="admin-incident-head-actions">
      {otherPage}
      <button type="button" className="button-secondary button-ghost admin-incident-copy" onClick={() => void copyLink()}>{t("detail.copyLink")}</button>
    </span>
  );

  const footer = detail && !pane ? (
    <div className="modal-footer-actions">
      {open ? (
        <>
          <button type="button" className="button-secondary" data-pane-return="false_positive" disabled={busy} onClick={() => openPane({ kind: "close", status: "false_positive" })}>
            {t("detail.falseAlarm")}
          </button>
          <button type="button" className="button-primary" data-pane-return="resolved" disabled={busy} onClick={() => openPane({ kind: "close", status: "resolved" })}>
            {t("detail.resolve")}
          </button>
        </>
      ) : (
        <button type="button" className="button-secondary" disabled={busy} onClick={() => changeStatus("in_progress")}>{t("detail.reopen")}</button>
      )}
    </div>
  ) : undefined;

  let body: ReactNode;
  if (resource.failed || resource.forbidden) {
    body = <StatusBanner tone={resource.forbidden ? "info" : "error"} message={resource.forbidden ? tRoot("ownerOnly") : tRoot("loadFailed")} />;
  } else if (!detail) {
    body = <p className="muted">{resource.loading ? t("detail.loading") : null}</p>;
  } else {
    const takeOverPossible = open && detail.assignee?.id !== detail.me;
    const statusLabelId = `${headingId}-status`;
    body = (
      <>
        <div className="admin-incident-popup-view" hidden={pane !== null}>
          <div className="admin-incident-popup-bar">
            <div className="admin-incident-popup-field">
              <span className="field-label" id={statusLabelId}>{t("detail.statusLabel")}</span>
              <SegmentedControl
                aria-labelledby={statusLabelId}
                className="admin-incident-status-control"
                options={INCIDENT_STATUSES.map((status) => ({ value: status, label: tRoot(`statuses.${status}`) }))}
                value={detail.status}
                onChange={changeStatus}
              />
            </div>
            <label className="admin-incident-popup-field admin-incident-assignee">
              <span className="field-label">{t("detail.assigneeLabel")}</span>
              <Select
                value={detail.assignee?.id ?? ""}
                disabled={busy || !open}
                onChange={(event) => {
                  const value = event.target.value || null;
                  void mutate("assign", { admin_id: value }, t("detail.assigned"));
                }}
              >
                <option value="">{t("nobody")}</option>
                {detail.assignees.map((admin) => <option key={admin.id} value={admin.id}>{admin.name}</option>)}
              </Select>
            </label>
            {takeOverPossible ? (
              <button type="button" className="button-primary admin-incident-takeover" disabled={busy} onClick={() => void mutate("assign", { admin_id: detail.me }, t("detail.takenOver"))}>
                {t("detail.takeOver")}
              </button>
            ) : null}
          </div>
          <div className="admin-incident-popup-body">
            <div className="admin-incident-popup-main">
              <Tabs
                activeId={tab}
                onChange={setTab}
                tabs={[
                  { id: "overview", label: t("detail.tabs.overview"), content: <IncidentOverview detail={detail} headingId={headingId} /> },
                  {
                    id: "timeline", label: t("detail.tabs.timeline"), count: detail.timeline.length + detail.notes.length,
                    content: <IncidentNotesAndTimeline detail={detail} busy={busy} onSave={(note) => mutate("notes", { note }, t("detail.noteSaved"))} />,
                  },
                  {
                    id: "participants", label: t("detail.tabs.participants"),
                    content: (
                      <div className="section-stack">
                        <p className="field-help">{t("detail.participantsHint")}</p>
                        <Participants detail={detail} />
                        <Link href={eventsHref(detail) as Route} className="admin-security-inline-link">{t("detail.allEvents")}</Link>
                      </div>
                    ),
                  },
                ]}
              />
            </div>
            <aside className="admin-incident-popup-side" aria-label={t("detail.sideLabel")}>
              <IncidentActionsSection detail={detail} canBlock={detail.can_block} onPane={(kind) => openPane({ kind })} onChanged={reloadAll} />
              <section className="admin-incident-side-section" aria-labelledby={`${headingId}-privacy`}>
                <h3 id={`${headingId}-privacy`} className="audit-detail-title">{t("detail.privacyBreachTitle")}</h3>
                <label className="share-metadata-option">
                  <input
                    type="checkbox"
                    role="switch"
                    checked={detail.privacy_breach}
                    disabled={busy}
                    onChange={(event) =>
                      void mutate(
                        "privacy-breach",
                        { privacy_breach: event.target.checked },
                        event.target.checked ? t("detail.privacyBreachMarked") : t("detail.privacyBreachUnmarked"),
                        "security-incident",
                      )
                    }
                  />
                  <span className="album-picker-switch-track" aria-hidden="true" />
                  <span className="share-metadata-text">
                    <span>{t("detail.privacyBreachLabel")}</span>
                    <span className="field-help">
                      {detail.privacy_breach && detail.privacy_breach_marked_at
                        ? t("detail.privacyBreachSince", { date: formatDateTime(detail.privacy_breach_marked_at, locale) })
                        : t("detail.privacyBreachHelp")}
                    </span>
                  </span>
                </label>
              </section>
              <section className="admin-incident-side-section" aria-labelledby={`${headingId}-rules`}>
                <h3 id={`${headingId}-rules`} className="audit-detail-title">{t("detail.rulesLabel")}</h3>
                <ul className="admin-incident-rules">
                  {(detail.rules ?? [detail.rule]).map((rule) => <li key={rule}>{ruleTitle(rule)}</li>)}
                </ul>
              </section>
            </aside>
          </div>
        </div>
        {pane?.kind === "close" ? (
          <CloseIncidentPane
            id={`incident-${incidentId}-pane-close`}
            status={pane.status}
            busy={busy}
            onBack={closePane}
            onSubmit={async (status, reason) => {
              const ok = await mutate("status", reason ? { status, note: reason } : { status }, t("detail.statusSaved", { status: tRoot(`statuses.${status}`) }));
              if (ok) closePane();
            }}
          />
        ) : null}
        {pane?.kind === "block" ? (
          <BlockNetworkPane
            id={`incident-${incidentId}-pane-block`}
            net={detail.subject ?? ""}
            busy={busy}
            onBack={closePane}
            onSubmit={async (minutes, reason) => {
              const ok = await mutate("block", { minutes, reason }, t("detail.blocked"), "security-block");
              if (ok) closePane();
            }}
          />
        ) : null}
        {pane?.kind === "notify" ? <NotifyTenantsPane detail={detail} onBack={closePane} onChanged={reloadAll} /> : null}
        {pane?.kind === "revoke" ? <RevokeDevicePane detail={detail} onBack={closePane} onChanged={reloadAll} /> : null}
      </>
    );
  }

  return (
    <Modal
      open
      title={incidentLabel(incidentId)}
      header={header}
      labelledBy={headingId}
      headerActions={headerActions}
      onClose={onClose}
      // Escape in einer Unteransicht führt zurück zum Vorfall, sonst schliesst sie das Popup
      onEscape={() => (pane ? closePane() : onClose())}
      size="wide"
      className="admin-incident-popup"
      footer={footer}
    >
      {body}
    </Modal>
  );
}

type Pane = { kind: "close"; status: IncidentStatus } | { kind: IncidentPane };

function IncidentOverview({ detail, headingId }: { detail: SecurityIncidentDetail; headingId: string }) {
  const t = useTranslations("adminSecurity.incidents");
  const tRoot = useTranslations("adminSecurity");
  const locale = useLocale();
  const durationText = useDurationText();
  const acknowledged = detail.acknowledged_at ? (new Date(detail.acknowledged_at).getTime() - new Date(detail.first_seen_at).getTime()) / 1000 : null;
  const closedAfter = detail.closed_at ? (new Date(detail.closed_at).getTime() - new Date(detail.first_seen_at).getTime()) / 1000 : null;
  return (
    <div className="admin-incident-overview">
      <dl className="admin-incident-facts">
        {(["failures", "successes", "accounts", "networks", "tenants", "blocked"] as const).map((key) => (
          <div key={key}><dt>{t(`facts.${key}`)}</dt><dd>{detail.facts[key].toLocaleString(locale)}</dd></div>
        ))}
        <div><dt>{t("facts.maxRisk")}</dt><dd>{detail.max_risk ?? "–"}</dd></div>
        <div><dt>{t("facts.triggers")}</dt><dd>{detail.trigger_count}</dd></div>
        <div><dt>{t("facts.untilTakeover")}</dt><dd>{durationText(acknowledged)}</dd></div>
        <div><dt>{t("facts.untilClosed")}</dt><dd>{durationText(closedAfter)}</dd></div>
      </dl>

      <section className="audit-detail-section" aria-labelledby={`${headingId}-reasons`}>
        <h3 id={`${headingId}-reasons`} className="audit-detail-title">{t("detail.reasonsTitle")}</h3>
        {detail.reasons.length === 0 ? <p className="muted">{t("detail.noReasons")}</p> : (
          <ul className="admin-security-reason-list">
            {detail.reasons.map((reason) => (
              <li key={reason.code}>
                <span>{tRoot.has(`events.reasons.${reason.code}`) ? tRoot(`events.reasons.${reason.code}`) : reason.code}</span>
                <span className="muted">{t("detail.reasonCount", { count: reason.count })}</span>
                <span className="admin-security-mono">{reason.weight !== null ? `+${reason.weight}` : null}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="audit-detail-section" aria-labelledby={`${headingId}-stage`}>
        <h3 id={`${headingId}-stage`} className="audit-detail-title">{t("detail.stageTitle")}</h3>
        <ol className="admin-incident-stages" aria-label={detail.stage ? t("detail.stageReached", { stage: detail.stage }) : t("detail.stageNone")}>
          {STAGES.map((stage) => (
            <li key={stage} className={`admin-incident-stage${stage <= detail.stage ? " admin-incident-stage-reached" : ""}${stage === detail.stage ? " admin-incident-stage-current" : ""}`}>
              <span className="admin-incident-stage-bar" aria-hidden="true" />
              <span>{t(`stages.${stage}`)}</span>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}

function IncidentNotesAndTimeline({ detail, busy, onSave }: { detail: SecurityIncidentDetail; busy: boolean; onSave: (note: string) => Promise<boolean> }) {
  const t = useTranslations("adminSecurity.incidents.detail");
  const locale = useLocale();
  const [note, setNote] = useState("");
  return (
    <div className="section-stack">
      <ModalSaveForm
        className="section-stack"
        onSubmit={async (event) => {
          event.preventDefault();
          if (!note.trim()) return;
          if (await onSave(note.trim())) setNote("");
        }}
      >
        <label className="field-stack">
          <span className="field-label">{t("noteLabel")}</span>
          <textarea value={note} onChange={(event) => setNote(event.target.value)} maxLength={1000} rows={2} />
          <span className="field-help">{t("noteHelp")}</span>
        </label>
        <div className="admin-security-block-actions">
          <button type="submit" className="button-secondary" disabled={busy || !note.trim()}>{t("noteSave")}</button>
        </div>
      </ModalSaveForm>
      {detail.notes.length > 0 ? (
        <section className="audit-detail-section" aria-labelledby={`incident-${detail.id}-notes`}>
          <h3 id={`incident-${detail.id}-notes`} className="audit-detail-title">{t("notesTitle")}</h3>
          <ul className="admin-incident-notes">
            {detail.notes.map((item) => (
              <li key={item.id}>
                <span className="muted">{t("noteMeta", { name: item.admin ?? t("unknownAdmin"), time: formatDateTime(item.at, locale) })}</span>
                <span>{item.note}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      <IncidentTimeline detail={detail} />
    </div>
  );
}

function IncidentTimeline({ detail }: { detail: SecurityIncidentDetail }) {
  const t = useTranslations("adminSecurity.incidents.timeline");
  const ruleTitle = useRuleTitle();
  const tRoot = useTranslations("adminSecurity");
  const locale = useLocale();

  function activityText(item: IncidentActivity): string {
    const status = (value: string | null) => (value && tRoot.has(`statuses.${value}`) ? tRoot(`statuses.${value}`) : value ?? "");
    const severity = (value: string | null) => (value && tRoot.has(`severity.${value}`) ? tRoot(`severity.${value}`) : value ?? "");
    switch (item.type) {
      case "status":
        return t("status", { from: status(item.from), to: status(item.to) });
      case "assigned":
        return item.to ? t("assigned", { name: item.to }) : t("unassigned");
      case "escalated":
        return t("escalated", { to: severity(item.to) });
      case "block":
        return t("block", { net: item.to ?? "" });
      case "merged":
        return t("merged", { incident: item.from ?? "" });
      case "rule_added":
        return t("ruleAdded", { rule: ruleTitle(item.to ?? "") });
      case "self_confirmed":
        // mit Regel: nur diese Regel eines gebündelten Vorfalls bestätigt, der Vorfall blieb offen
        return item.to ? t("selfConfirmedRule", { rule: ruleTitle(item.to) }) : t("self_confirmed");
      case "tenant_notified": {
        const name = detail.actions?.notify_tenants.find((tenant) => tenant.id === item.to)?.name ?? t("tenantUnknown");
        return t("tenantNotified", { name, count: Number(item.from ?? 0) });
      }
      case "device_revoked":
        return item.from === "passkey" ? t("passkeyRevoked") : item.to === "all" ? t("devicesRevokedAll") : t("deviceRevoked");
      default:
        return t(item.type);
    }
  }

  function eventText(item: IncidentTimelineEvent): string {
    const base = item.marker === "first" ? t("eventFirst") : item.marker === "last" ? t("eventLast") : t("event");
    return `${base}: ${item.event_type} · ${tRoot.has(`outcomes.${item.outcome}`) ? tRoot(`outcomes.${item.outcome}`) : item.outcome}`;
  }

  return (
    <section className="audit-detail-section">
      <h3 className="audit-detail-title">{t("title")}</h3>
      <ol className="admin-incident-timeline">
        {detail.timeline.map((item) => {
          const kind = item.kind === "event"
            ? (item.outcome === "failure" ? "failure" : item.outcome === "success" ? "success" : item.event_type.startsWith("block.") ? "auto" : "event")
            : item.admin ? "person" : "rule";
          return (
            <li key={item.kind === "event" ? item.event_id : `a${item.id}`} className={`admin-incident-timeline-item admin-incident-kind-${kind}`}>
              <span className="admin-incident-timeline-time num">{formatDateTime(item.at, locale)}</span>
              <span className="admin-incident-timeline-dot" aria-hidden="true" />
              <span className="admin-incident-timeline-body">
                <span className="admin-incident-timeline-kind">{t(`kinds.${kind}`)}</span>
                <span>{item.kind === "event" ? eventText(item) : activityText(item)}</span>
                {item.kind === "event" ? (
                  <span className="muted admin-security-mono">
                    {[item.subject ? t("account", { value: item.subject }) : null, item.net ? t("net", { value: item.net }) : null,
                      item.country ? countryName(item.country, locale) : null, item.risk_score !== null ? t("risk", { score: item.risk_score }) : null,
                      item.stage ? t("stage", { stage: item.stage }) : null].filter(Boolean).join(" · ")}
                  </span>
                ) : item.admin ? <span className="muted">{item.admin}</span> : null}
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function Participants({ detail }: { detail: SecurityIncidentDetail }) {
  const t = useTranslations("adminSecurity.incidents.participants");
  const locale = useLocale();
  const columns = [t("value"), { key: "failures", label: t("failures"), numeric: true }, { key: "events", label: t("events"), numeric: true }];
  const groups: { key: string; title: string; rows: { key: string; label: ReactNode; failures: number; events: number }[] }[] = [
    { key: "networks", title: t("networks"), rows: detail.participants.networks.map((row) => ({ key: row.key, label: <code>{row.key}</code>, failures: row.failures, events: row.events })) },
    { key: "accounts", title: t("accounts"), rows: detail.participants.accounts.map((row) => ({ key: row.key, label: <code>{row.key}</code>, failures: row.failures, events: row.events })) },
    {
      key: "tenants", title: t("tenants"),
      rows: detail.participants.tenants.map((row) => ({
        key: row.id, label: <Link href={`/admin/tenants/${row.id}` as Route} className="admin-security-inline-link">{row.name}</Link>, failures: row.failures, events: row.events,
      })),
    },
    { key: "countries", title: t("countries"), rows: detail.participants.countries.map((row) => ({ key: row.code, label: countryName(row.code, locale) ?? row.code, failures: row.failures, events: row.events })) },
  ];
  const visible = groups.filter((group) => group.rows.length > 0);
  if (visible.length === 0) return <p className="muted">{t("empty")}</p>;
  return (
    <div className="admin-incident-participants">
      {visible.map((group) => (
        <div key={group.key} className="admin-incident-participant-group">
          <h4 className="field-label">{group.title}</h4>
          <DataTable density="compact" columns={columns}>
            {group.rows.map((row) => (
              <tr key={row.key}>
                <td>{row.label}</td>
                <td className="num num-end">{row.failures.toLocaleString(locale)}</td>
                <td className="num num-end">{row.events.toLocaleString(locale)}</td>
              </tr>
            ))}
          </DataTable>
        </div>
      ))}
    </div>
  );
}

function CloseIncidentPane({
  id, status, busy, onBack, onSubmit,
}: {
  id: string;
  status: IncidentStatus;
  busy: boolean;
  onBack: () => void;
  onSubmit: (status: IncidentStatus, reason: string | null) => Promise<void>;
}) {
  const t = useTranslations("adminSecurity.incidents.detail");
  const tRoot = useTranslations("adminSecurity");
  const [reason, setReason] = useState("");
  return (
    <section className="admin-incident-pane" aria-labelledby={id}>
      <IncidentPaneHead id={id} title={t("closeTitle", { status: tRoot(`statuses.${status}`) })} description={t("closeDescription")} onBack={onBack} />
      <ModalSaveForm
        className="section-stack"
        onSubmit={async (event) => {
          event.preventDefault();
          await onSubmit(status, reason.trim() || null);
          setReason("");
        }}
      >
        <label className="field-stack">
          <span className="field-label">{t("closeReasonLabel")}</span>
          <textarea value={reason} onChange={(event) => setReason(event.target.value)} maxLength={1000} rows={3} />
          <span className="field-help">{t("noteHelp")}</span>
        </label>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onBack}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy}>{t("closeSave")}</button>
        </div>
      </ModalSaveForm>
    </section>
  );
}

function BlockNetworkPane({
  id, net, busy, onBack, onSubmit,
}: {
  id: string;
  net: string;
  busy: boolean;
  onBack: () => void;
  onSubmit: (minutes: number, reason: string) => Promise<void>;
}) {
  const t = useTranslations("adminSecurity.incidents.detail");
  const tBlocks = useTranslations("adminSecurity.blocks");
  const [preset, setPreset] = useState("60");
  const [custom, setCustom] = useState("");
  const [reason, setReason] = useState("");
  const minutes = parseBlockMinutes(preset, custom, MAX_MINUTES);
  const valid = reason.trim().length > 2 && minutes !== null;
  return (
    <section className="admin-incident-pane" aria-labelledby={id}>
      <IncidentPaneHead id={id} title={t("blockTitle", { net })} description={t("blockDescription")} onBack={onBack} />
      <ModalSaveForm
        className="section-stack"
        onSubmit={async (event) => {
          event.preventDefault();
          if (!valid || minutes === null) return;
          await onSubmit(minutes, reason.trim());
          setReason("");
        }}
      >
        <DurationField preset={preset} custom={custom} onPreset={setPreset} onCustom={setCustom} />
        <label className="field-stack">
          <span className="field-label">{tBlocks("reasonLabel")}</span>
          <input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={200} required />
          <span className="field-help">{tBlocks("reasonHelp")}</span>
        </label>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onBack}>{tBlocks("cancel")}</button>
          <button type="submit" className="button-danger" disabled={!valid || busy}>{tBlocks("save")}</button>
        </div>
      </ModalSaveForm>
    </section>
  );
}
