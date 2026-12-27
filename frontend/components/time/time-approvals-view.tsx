"use client";

import "@/app/styles/time.css";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { TimeStatusBadge } from "@/components/time/time-status";
import { useTimeBase, useTimeError } from "@/components/time/use-time-base";
import { Badge } from "@/components/ui/badge";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { batch, fetchEntries } from "@/lib/time/api";
import { addDays, formatClock, formatHours, isSunday, isoWeek, localToday, mondayOf, parseDuration } from "@/lib/time/duration";
import type { TimeEntry, TimeStatus } from "@/lib/time/types";
import { formatDate, formatMonthYear } from "@/lib/utils/format";

type Period = "week" | "month";
type StatusFilter = "submitted" | "approved" | "rejected";

export type ApprovalGroup = { key: string; personName: string; week: number; monday: string; entries: TimeEntry[]; minutes: number };

/** Auffälligkeiten je Eintrag: mehr als 10 h am Tag (Summe der Person), Sonntag, ohne Text. */
export function entryFlags(entry: TimeEntry, dayMinutes: Map<string, number>): ("long" | "sunday" | "noText")[] {
  const flags: ("long" | "sunday" | "noText")[] = [];
  if ((dayMinutes.get(`${entry.person.id ?? entry.person.name}|${entry.work_date}`) ?? 0) > 600) flags.push("long");
  if (isSunday(entry.work_date)) flags.push("sunday");
  if (!entry.description?.trim()) flags.push("noText");
  return flags;
}

/** Gruppen je Person und Kalenderwoche (neuste Woche zuerst, innerhalb nach Datum). */
export function groupByPersonWeek(entries: TimeEntry[]): ApprovalGroup[] {
  const map = new Map<string, ApprovalGroup>();
  for (const entry of entries) {
    const monday = mondayOf(entry.work_date);
    const person = entry.person.id ?? entry.person.name;
    const key = `${person}|${monday}`;
    const group = map.get(key) ?? { key, personName: entry.person.name, week: isoWeek(monday), monday, entries: [], minutes: 0 };
    group.entries.push(entry);
    group.minutes += entry.minutes;
    map.set(key, group);
  }
  for (const group of map.values()) group.entries.sort((a, b) => a.work_date.localeCompare(b.work_date));
  return [...map.values()].sort((a, b) => b.monday.localeCompare(a.monday) || a.personName.localeCompare(b.personName));
}

function range(period: Period, anchor: string): { from: string; to: string } {
  if (period === "week") {
    const monday = mondayOf(anchor);
    return { from: monday, to: addDays(monday, 6) };
  }
  const from = `${anchor.slice(0, 7)}-01`;
  const next = new Date(Date.UTC(Number(anchor.slice(0, 4)), Number(anchor.slice(5, 7)), 1));
  return { from, to: addDays(next.toISOString().slice(0, 10), -1) };
}

/**
 * Freigaben (Brief 75): die Projektleitung prüft eingereichte Zeit ihrer Projekte, gibt frei oder weist mit Grund
 * zurück, korrigiert Freigegebenes mit Begründung. Eigene und selbst erfasste Zeit erscheint nie als freigebbar
 * (Vier-Augen, `can_decide` vom Backend). Die Leitung sieht nur Zeit ihrer Projekte, nie die übrige Zeit einer Person.
 */
export function TimeApprovalsView({ ownUserId, initialProjectId }: { ownUserId: string | null; initialProjectId: string | null }) {
  const t = useTranslations("time");
  const locale = useLocale();
  const showToast = useToast();
  const errorText = useTimeError();
  const base = useTimeBase();
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const [status, setStatus] = useState<StatusFilter>("submitted");
  const [period, setPeriod] = useState<Period>("month");
  const [anchor, setAnchor] = useState(localToday());
  const [projectId, setProjectId] = useState<string | null>(initialProjectId);
  const [personKey, setPersonKey] = useState<string | null>(null);
  const [entries, setEntries] = useState<TimeEntry[]>([]);
  const [monthApproved, setMonthApproved] = useState(0);
  const [budget, setBudget] = useState<{ budget: number | null; used: number } | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [correcting, setCorrecting] = useState<TimeEntry | null>(null);
  const reload = useCallback(() => setRound((value) => value + 1), []);

  // «Alles» bei eingereicht: alle offenen, unabhängig vom Zeitraum (nichts soll liegen bleiben)
  const span = range(period, anchor);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    const monthRange = range("month", localToday());
    Promise.all([
      fetchEntries({ status: [status], projectId, ...(status === "submitted" ? {} : { dateFrom: span.from, dateTo: span.to }) }),
      fetchEntries({ status: ["approved", "billed"], projectId, dateFrom: monthRange.from, dateTo: monthRange.to }),
    ])
      .then(([list, month]) => {
        if (!alive) return;
        // Nur Zeit, über die die Leitung entscheidet bzw. entschieden hat - nicht die eigene
        setEntries(list.items.filter((entry) => entry.can_decide || entry.can_correct || (status !== "submitted" && entry.person.id !== ownUserId)));
        setMonthApproved(month.items.filter((entry) => entry.person.id !== ownUserId).reduce((acc, entry) => acc + entry.rounded_minutes, 0));
        setSelected(new Set());
        setFailed(false);
      })
      .catch(() => alive && setFailed(true))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [status, projectId, span.from, span.to, ownUserId, round]);

  // Stundenbudget nur für ein gewähltes Projekt (Soll aus dem Projekt, Ist = alle sichtbaren, nicht zurückgewiesenen)
  useEffect(() => {
    if (!projectId) {
      setBudget(null);
      return;
    }
    let alive = true;
    Promise.all([
      browserApiFetch<{ budget_minutes: number | null }>(`/api/projects/${projectId}`),
      fetchEntries({ projectId, status: ["draft", "submitted", "approved", "billed"] }),
    ])
      .then(([project, all]) => alive && setBudget({ budget: project.budget_minutes, used: all.items.reduce((acc, entry) => acc + entry.rounded_minutes, 0) }))
      .catch(() => alive && setBudget(null));
    return () => {
      alive = false;
    };
  }, [projectId, round]);

  const people = useMemo(() => {
    const map = new Map<string, string>();
    for (const entry of entries) map.set(entry.person.id ?? entry.person.name, entry.person.name);
    return [...map.entries()].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name));
  }, [entries]);
  const visible = entries.filter((entry) => !personKey || (entry.person.id ?? entry.person.name) === personKey);
  const groups = useMemo(() => groupByPersonWeek(visible), [visible]);
  const dayMinutes = useMemo(() => {
    const map = new Map<string, number>();
    for (const entry of entries) {
      const key = `${entry.person.id ?? entry.person.name}|${entry.work_date}`;
      map.set(key, (map.get(key) ?? 0) + entry.minutes);
    }
    return map;
  }, [entries]);
  const submittedMinutes = entries.filter((entry) => entry.status === "submitted").reduce((acc, entry) => acc + entry.rounded_minutes, 0);
  const projectOptions = base.projects;
  const project = base.projectById(projectId);
  const selectedIds = [...selected].filter((id) => visible.some((entry) => entry.id === id && entry.can_decide));

  async function decide(ids: string[], approve: boolean) {
    if (ids.length === 0) return;
    let reason: string | null = null;
    if (!approve) {
      reason = await requestReason({
        title: t("approvals.rejectTitle", { count: ids.length }),
        description: t("approvals.rejectText"),
        confirmLabel: t("approvals.reject"),
        tone: "danger",
      });
      if (!reason) return;
    }
    setBusy(true);
    try {
      const result = approve ? await batch("approve", ids) : await batch("reject", ids, reason ?? undefined);
      showToast(t(approve ? "approvals.approved" : "approvals.rejected", { count: result.count }), "success");
      reload();
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  function toggle(id: string, on: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  return (
    <div className="grid time-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("approvals.title")}</h1>
          <p className="muted">{t("approvals.intro")}</p>
        </div>
      </div>

      <div className="time-tiles">
        <StatTile label={t("approvals.tileSubmitted")} value={t("hours", { hours: formatHours(submittedMinutes) })} />
        <StatTile label={t("approvals.tileMonth", { month: formatMonthYear(localToday(), locale) })} value={t("hours", { hours: formatHours(monthApproved) })} />
        {budget ? (
          <StatTile
            label={t("approvals.tileBudget")}
            value={budget.budget ? t("approvals.budgetValue", { used: formatHours(budget.used), budget: formatHours(budget.budget) }) : t("hours", { hours: formatHours(budget.used) })}
            hint={budget.budget ? undefined : t("approvals.noBudget")}
          />
        ) : null}
      </div>

      <div className="time-filters">
        <FilterTabs
          options={(["submitted", "approved", "rejected"] as const).map((value) => ({ value, label: t(`status.${value}`) }))}
          value={status}
          onChange={(value) => setStatus(value as StatusFilter)}
        />
        <label className="field-stack time-filter-field">
          <span className="field-label">{t("approvals.project")}</span>
          <SearchableSelect
            options={projectOptions}
            getId={(option) => option.id}
            getLabel={(option) => `${option.number} · ${option.title}`}
            value={projectId}
            onChange={(option) => setProjectId(option?.id ?? null)}
            nullLabel={t("approvals.allProjects")}
            placeholder={t("approvals.allProjects")}
          />
        </label>
        <label className="field-stack time-filter-field">
          <span className="field-label">{t("approvals.person")}</span>
          <SearchableSelect
            options={people}
            getId={(option) => option.id}
            getLabel={(option) => option.name}
            value={personKey}
            onChange={(option) => setPersonKey(option?.id ?? null)}
            nullLabel={t("approvals.allPeople")}
            placeholder={t("approvals.allPeople")}
          />
        </label>
        {status !== "submitted" ? (
          <div className="u-flex u-gap-2 u-center u-wrap">
            <SegmentedControl
              options={[{ value: "week", label: t("approvals.week") }, { value: "month", label: t("approvals.month") }]}
              value={period}
              onChange={setPeriod}
              aria-label={t("approvals.period")}
            />
            <button type="button" className="button-icon" onClick={() => setAnchor(period === "week" ? addDays(anchor, -7) : addDays(span.from, -1))} aria-label={t("approvals.earlier")}>‹</button>
            <span className="num time-week-label">{period === "week" ? t("week.label", { week: isoWeek(span.from), from: formatDate(span.from), to: formatDate(span.to) }) : formatMonthYear(span.from, locale)}</span>
            <button type="button" className="button-icon" onClick={() => setAnchor(period === "week" ? addDays(anchor, 7) : addDays(span.to, 1))} disabled={span.to >= localToday()} aria-label={t("approvals.later")}>›</button>
          </div>
        ) : null}
      </div>

      {project && !project.approvalRequired ? <StatusBanner tone="info" message={t("project.noApproval")} /> : null}

      {selectedIds.length > 0 ? (
        <div className="time-selection-bar" role="region" aria-label={t("approvals.selection")}>
          <span>{t("approvals.selected", { count: selectedIds.length })}</span>
          <div className="u-flex u-gap-2">
            <button type="button" className="button-secondary" onClick={() => void decide(selectedIds, false)} disabled={busy}>{t("approvals.reject")}</button>
            <button type="button" className="button-primary" onClick={() => void decide(selectedIds, true)} disabled={busy}>{t("approvals.approve")}</button>
          </div>
        </div>
      ) : null}

      {loading || failed || base.loading ? (
        <LoadState failed={failed} onRetry={reload} />
      ) : groups.length === 0 ? (
        <div className="panel time-empty">
          <h2 className="section-title">{status === "submitted" ? t("approvals.allDoneTitle") : t("approvals.emptyTitle")}</h2>
          <p className="muted">{status === "submitted" ? t("approvals.allDoneText") : t("approvals.emptyText")}</p>
        </div>
      ) : (
        <div className="time-groups">
          {groups.map((group) => {
            const decidable = group.entries.filter((entry) => entry.can_decide).map((entry) => entry.id);
            return (
              <section key={group.key} className="panel time-group" aria-label={`${group.personName} · ${t("approvals.weekShort", { week: group.week })}`}>
                <header className="time-group-head">
                  <h2 className="time-group-title">
                    {group.personName} · {t("approvals.weekShort", { week: group.week })} · <span className="num">{t("hours", { hours: formatHours(group.minutes) })}</span>
                  </h2>
                  {decidable.length > 0 ? (
                    <button type="button" className="button-secondary" onClick={() => void decide(decidable, true)} disabled={busy} data-help-id="time.approvals.approve_all">
                      {t("approvals.approveAll", { count: decidable.length })}
                    </button>
                  ) : null}
                </header>
                <ul className="time-approval-list">
                  {group.entries.map((entry) => {
                    const flags = entryFlags(entry, dayMinutes);
                    return (
                      <li key={entry.id} className="time-approval-row">
                        {entry.can_decide ? (
                          <input
                            type="checkbox"
                            className="time-approval-check"
                            checked={selected.has(entry.id)}
                            onChange={(event) => toggle(entry.id, event.target.checked)}
                            aria-label={t("approvals.selectEntry", { date: formatDate(entry.work_date), hours: formatHours(entry.minutes) })}
                          />
                        ) : <span className="time-approval-check" aria-hidden="true" />}
                        <span className="num time-approval-date">{formatDate(entry.work_date)}</span>
                        <span className="time-approval-main">
                          <span className="time-approval-what">
                            {entry.project ? `${entry.project.number} · ${entry.project.title}` : t("entry.hiddenProject")} · {entry.activity?.name ?? ""}
                          </span>
                          {entry.description ? <span className="muted time-text-cell">{entry.description}</span> : null}
                          {entry.reject_reason ? <span className="time-card-reason">{t("day.rejected", { reason: entry.reject_reason })}</span> : null}
                          {entry.correction_reason ? <span className="muted">{t("entry.corrected", { reason: entry.correction_reason })}</span> : null}
                          <span className="u-flex u-gap-1 u-wrap">
                            {entry.billable ? <Badge variant="info">{t("entry.billable")}</Badge> : <Badge>{t("approvals.notBillable")}</Badge>}
                            {flags.map((flag) => <Badge key={flag} variant="warning">{t(`approvals.flag.${flag}`)}</Badge>)}
                            {entry.entered_by_other ? <Badge>{t("entry.enteredByOther")}</Badge> : null}
                          </span>
                        </span>
                        <span className="num time-approval-hours" title={t("project.roundedTitle", { typed: formatHours(entry.minutes) })}>{formatHours(entry.minutes)} h</span>
                        <span className="time-approval-actions">
                          {entry.can_decide ? (
                            <>
                              <button type="button" className="button-secondary" onClick={() => void decide([entry.id], false)} disabled={busy}>{t("approvals.reject")}</button>
                              <button type="button" className="button-secondary" onClick={() => void decide([entry.id], true)} disabled={busy}>{t("approvals.approve")}</button>
                            </>
                          ) : entry.can_correct && !base.isLocked(entry.work_date) ? (
                            <button type="button" className="button-secondary" onClick={() => setCorrecting(entry)} data-help-id="time.approvals.correct">{t("approvals.correct")}</button>
                          ) : (
                            <TimeStatusBadge status={entry.status as TimeStatus} />
                          )}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              </section>
            );
          })}
        </div>
      )}

      {correcting ? <CorrectDialog entry={correcting} onClose={() => setCorrecting(null)} onDone={reload} /> : null}
      {reasonDialog}
    </div>
  );
}

/** Freigegebenen Eintrag korrigieren (Dauer, Text, verrechenbar) - nur mit Begründung, der Eintrag bleibt freigegeben. */
function CorrectDialog({ entry, onClose, onDone }: { entry: TimeEntry; onClose: () => void; onDone: () => void }) {
  const t = useTranslations("time");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const errorText = useTimeError();
  const [durationText, setDurationText] = useState(formatClock(entry.minutes));
  const [description, setDescription] = useState(entry.description ?? "");
  const [billable, setBillable] = useState(entry.billable);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const minutes = parseDuration(durationText);
  const valid = Boolean(minutes) && reason.trim().length >= 3;

  async function save() {
    if (!valid) return;
    setBusy(true);
    try {
      const body: Record<string, unknown> = { reason: reason.trim(), lock_version: entry.lock_version, description: description.trim() || null, billable };
      if (minutes !== entry.minutes) Object.assign(body, entry.start_time ? { start_time: null, end_time: null, break_minutes: null, minutes } : { minutes });
      await browserApiFetch(`/api/time/entries/${entry.id}/correct`, { method: "POST", body: JSON.stringify(body) });
      showToast(t("approvals.corrected"), "success");
      onDone();
      onClose();
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      size="s"
      title={t("approvals.correctTitle")}
      description={`${entry.person.name} · ${formatDate(entry.work_date)}`}
      onClose={onClose}
      footer={(
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{tCommon("cancel")}</button>
          <button type="button" className="button-primary" onClick={() => void save()} disabled={!valid || busy}>{t("approvals.correct")}</button>
        </div>
      )}
    >
      <div className="grid">
        <label className="field-stack">
          <span className="field-label">{t("entry.duration")}</span>
          <input inputMode="decimal" value={durationText} onChange={(event) => setDurationText(event.target.value)} aria-invalid={!minutes} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("entry.description")}</span>
          <textarea value={description} onChange={(event) => setDescription(event.target.value)} rows={3} maxLength={2000} />
        </label>
        <Switch checked={billable} onChange={setBillable} label={t("entry.billable")} />
        <label className="field-stack">
          <span className="field-label">{t("approvals.correctReason")}</span>
          <textarea value={reason} onChange={(event) => setReason(event.target.value)} rows={2} maxLength={1000} />
          <span className="field-help">{t("approvals.correctHelp")}</span>
        </label>
      </div>
    </Modal>
  );
}
