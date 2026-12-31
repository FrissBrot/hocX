"use client";

import "@/app/styles/time.css";

import Link from "next/link";
import type { Route } from "next";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { MobileFab } from "@/components/mobile/mobile-ui";
import { TimeEntryDialog, type ProxyPerson, type TimeEntryPreset } from "@/components/time/time-entry-dialog";
import { PeriodStatusBadge, TimeStatusBadge, isEditable, periodStatus, worstStatus } from "@/components/time/time-status";
import { TimeSuggestions } from "@/components/time/time-suggestions";
import { useTimeBase, useTimeError, type TimeBase } from "@/components/time/use-time-base";
import { ActionMenu } from "@/components/ui/action-menu";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { useContentIsMobile } from "@/lib/hooks/use-is-mobile";
import { batch, createEntry, deleteEntry, fetchEntries } from "@/lib/time/api";
import { addDays, formatHours, formatHoursShort, isoWeek, localToday, mondayOf, weekDays } from "@/lib/time/duration";
import type { TimeEntry } from "@/lib/time/types";
import { formatDate, formatMonthYear, formatShortWeekdayDate, formatWeekdayDate } from "@/lib/utils/format";

type Props = {
  ownUserId: string | null;
  canTrack: boolean;
  /** Personen ohne Login, für die als Projektleitung erfasst werden darf */
  proxyPeople: ProxyPerson[];
};

type Row = { key: string; projectId: string; activityId: string };
type DialogState = { entry: TimeEntry | null; preset?: TimeEntryPreset } | null;

const rowKey = (projectId: string, activityId: string) => `${projectId}|${activityId}`;
const sumMinutes = (entries: TimeEntry[]) => entries.reduce((acc, entry) => acc + entry.minutes, 0);

/** Eigene bzw. stellvertretend erfasste Einträge der gewählten Person in einem Zeitraum. */
export function useWeekEntries(monday: string, personId: string | null, ownUserId: string | null) {
  const [entries, setEntries] = useState<TimeEntry[]>([]);
  const [previous, setPrevious] = useState<TimeEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const reload = useCallback(() => setRound((value) => value + 1), []);
  const loadedKey = useRef<string | null>(null);
  useEffect(() => {
    let alive = true;
    // Ladeanzeige nur beim Wechsel von Woche/Person: ein Neuladen nach dem Speichern lässt das Blatt stehen
    // (sonst verschwinden «Vorwoche übernehmen»-Zeilen und der Bildlauf springt nach oben)
    const key = `${monday}|${personId ?? ""}`;
    if (loadedKey.current !== key) setLoading(true);
    loadedKey.current = key;
    const person = personId && personId !== ownUserId ? personId : null;
    const query = (from: string) => ({ dateFrom: from, dateTo: addDays(from, 6), ...(person ? { personId: person } : { mine: true }) });
    Promise.all([fetchEntries(query(monday)), fetchEntries(query(addDays(monday, -7)))])
      .then(([current, before]) => {
        if (!alive) return;
        setEntries(current.items);
        setPrevious(before.items);
        setFailed(false);
      })
      .catch(() => alive && setFailed(true))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [monday, personId, ownUserId, round]);
  return { entries, previous, loading, failed, reload };
}

/** Banner «Monat gesperrt»: wann und von wem (sofern bekannt), alles bleibt sichtbar. */
function LockBanner({ base, iso }: { base: TimeBase; iso: string }) {
  const t = useTranslations("time");
  const locale = useLocale();
  const lock = base.lockFor(iso);
  const date = lock ? formatDate(lock.locked_at.slice(0, 10)) : "";
  return (
    <StatusBanner
      tone="info"
      title={t("week.lockedTitle", { month: formatMonthYear(`${iso.slice(0, 7)}-01`, locale) })}
      message={lock?.locked_by ? t("week.lockedBy", { date, name: lock.locked_by }) : lock ? t("week.lockedAt", { date }) : t("week.lockedView")}
    />
  );
}

/**
 * «Meine Zeit» (Briefs 72/73, Mockups «Zeit Wochenblatt»/«Zeit Tagesrapport»): Desktop zeigt das Wochenblatt
 * (Zeilen Tätigkeit × Projekt, Spalten Mo-So), das Handy den Tagesrapport mit Wochenleiste. Beide teilen Daten,
 * Dialog und «Woche einreichen» (bzw. «Nochmals einreichen», «Zurückziehen»).
 */
export function MyTimeView({ ownUserId, canTrack, proxyPeople }: Props) {
  const t = useTranslations("time");
  const locale = useLocale();
  const showToast = useToast();
  const errorText = useTimeError();
  const isMobile = useContentIsMobile();
  const base = useTimeBase();
  const today = localToday();
  const [day, setDay] = useState(today);
  const monday = mondayOf(day);
  const [personId, setPersonId] = useState<string | null>(null);
  const { entries, previous, loading, failed, reload } = useWeekEntries(monday, personId, ownUserId);
  const [dialog, setDialog] = useState<DialogState>(null);
  const [submitting, setSubmitting] = useState(false);
  const [online, setOnline] = useState(true);

  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    update();
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);

  const days = weekDays(monday);
  const weekMinutes = sumMinutes(entries);
  const openEntries = entries.filter((entry) => isEditable(entry) && !base.isLocked(entry.work_date));
  const submittedEntries = entries.filter((entry) => entry.status === "submitted" && !base.isLocked(entry.work_date));
  const rejected = entries.filter((entry) => entry.status === "rejected").sort((a, b) => a.work_date.localeCompare(b.work_date));
  const lockedMonths = [...new Set(days.filter((value) => base.isLocked(value)).map((value) => value.slice(0, 7)))];
  const weekStatus = periodStatus(entries);
  const recentProjectIds = useMemo(
    () => [...new Set([...entries, ...previous].sort((a, b) => b.work_date.localeCompare(a.work_date)).map((entry) => entry.project?.id).filter((id): id is string => Boolean(id)))],
    [entries, previous],
  );
  const proxyName = proxyPeople.find((person) => person.id === personId)?.name ?? null;
  // Alles Eingereichte, nichts mehr offen: die Woche lässt sich nur noch zurückziehen
  const weekSubmitted = openEntries.length === 0 && submittedEntries.length > 0;

  async function submitWeek() {
    if (openEntries.length === 0) return;
    setSubmitting(true);
    try {
      const result = await batch("submit", openEntries.map((entry) => entry.id));
      showToast(t("week.submitted", { count: result.count }), "success");
      reload();
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setSubmitting(false);
    }
  }

  async function withdrawWeek() {
    if (submittedEntries.length === 0) return;
    setSubmitting(true);
    try {
      const result = await batch("withdraw", submittedEntries.map((entry) => entry.id));
      showToast(t("week.withdrawn", { count: result.count }), "success");
      reload();
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setSubmitting(false);
    }
  }

  const label = t("week.label", { week: isoWeek(monday), from: formatDate(monday), to: formatDate(addDays(monday, 6)) });
  const shared = { base, entries, days, today, canTrack: canTrack && online, onOpen: setDialog };
  const submitLabel = rejected.length > 0 ? t("week.resubmit") : t("week.submit", { count: openEntries.length });
  const weekAction = !canTrack || entries.length === 0 ? null : weekSubmitted ? (
    <button type="button" className="button-secondary" onClick={() => void withdrawWeek()} disabled={submitting || !online} data-help-id="time.week.submit">
      {t("week.withdraw")}
    </button>
  ) : openEntries.length > 0 ? (
    <button type="button" className={isMobile ? "button-secondary" : "button-primary"} onClick={() => void submitWeek()} disabled={submitting || !online} data-help-id="time.week.submit">
      {submitLabel}
    </button>
  ) : null;
  const rejectedList = rejected.slice(0, 3).map((entry) => t("week.rejectedItem", { day: formatShortWeekdayDate(entry.work_date, locale), activity: entry.activity?.name ?? "", reason: entry.reject_reason ?? "" })).join(" · ");

  return (
    <div className="grid time-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">{t("pageIntro")}</p>
        </div>
        {!isMobile ? weekAction : null}
      </div>

      {!online ? <StatusBanner tone="warning" title={t("offlineTitle")} message={t("offlineText")} /> : null}

      <div className="time-toolbar">
        <div className="u-flex u-gap-2 u-center time-week-nav">
          <button type="button" className="button-icon" onClick={() => setDay(addDays(day, isMobile ? -1 : -7))} aria-label={isMobile ? t("day.previous") : t("week.previous")}>‹</button>
          <span className="time-week-label num">{isMobile ? formatWeekdayDate(day, locale) : label}</span>
          <button type="button" className="button-icon" onClick={() => setDay(addDays(day, isMobile ? 1 : 7))} disabled={addDays(day, isMobile ? 1 : 7) > addDays(today, isMobile ? 0 : 6)} aria-label={isMobile ? t("day.next") : t("week.next")}>›</button>
          {!isMobile ? <button type="button" className="button-secondary" onClick={() => setDay(today)} disabled={day === today}>{t("today")}</button> : null}
        </div>
        <div className="u-flex u-gap-3 u-center u-wrap">
          {proxyPeople.length > 0 ? (
            <label className="u-flex u-gap-2 u-center time-person-select">
              <span className="field-label">{t("week.person")}</span>
              <Select value={personId ?? ""} onChange={(event) => setPersonId(event.target.value || null)}>
                <option value="">{t("entry.self")}</option>
                {proxyPeople.map((person) => (
                  <option key={person.id} value={person.id}>{person.name}</option>
                ))}
              </Select>
            </label>
          ) : null}
          {isMobile ? <DayStatus entries={entries.filter((entry) => entry.work_date === day)} /> : (
            <>
              {weekStatus ? <PeriodStatusBadge status={weekStatus} /> : null}
              <span className="time-week-sum num" aria-label={t("week.sum", { hours: formatHours(weekMinutes) })}>{t("hours", { hours: formatHours(weekMinutes) })}</span>
            </>
          )}
        </div>
      </div>
      {proxyName ? <StatusBanner tone="info" title={t("week.proxyTitle", { name: proxyName })} message={t("week.proxyText", { name: proxyName })} /> : null}
      {rejected.length > 0 ? (
        <StatusBanner
          tone="error"
          title={t("week.rejectedTitle", { count: rejected.length })}
          message={rejectedList}
          actions={<button type="button" className="button-secondary" onClick={() => setDialog({ entry: rejected[0] })}>{t("week.rejectedFirst")}</button>}
        />
      ) : null}
      {lockedMonths.map((month) => <LockBanner key={month} base={base} iso={`${month}-01`} />)}
      {isMobile && weekSubmitted && canTrack ? (
        <StatusBanner
          tone="info"
          title={t("week.submittedTitle")}
          message={t("week.submittedText")}
          actions={<button type="button" className="button-secondary" onClick={() => void withdrawWeek()} disabled={submitting || !online}>{t("week.withdraw")}</button>}
        />
      ) : null}
      {canTrack && online && !personId && !base.loading ? (
        <TimeSuggestions
          base={base}
          monday={monday}
          mobile={isMobile}
          lastActivityId={[...entries, ...previous].sort((a, b) => b.work_date.localeCompare(a.work_date))[0]?.activity?.id ?? null}
          onTaken={reload}
        />
      ) : null}

      {base.loading || loading || base.failed || failed ? (
        <LoadState failed={base.failed || failed} onRetry={() => { base.reload(); reload(); }} />
      ) : isMobile ? (
        <DayReport {...shared} day={day} onDay={setDay} previous={previous} personId={personId} ownUserId={ownUserId} onReload={reload} />
      ) : (
        <WeekSheet {...shared} previous={previous} />
      )}

      {isMobile && weekAction && !weekSubmitted ? <div className="time-mobile-actions">{weekAction}</div> : null}
      {canTrack && isMobile && online && !base.isLocked(day) ? (
        <MobileFab label={t("track")} onClick={() => setDialog({ entry: null, preset: { workDate: day } })} />
      ) : null}

      <p className="field-help">{t(base.settings?.rounding_unit === 6 ? "roundingHint6" : "roundingHint15")}</p>

      {dialog ? (
        <TimeEntryDialog
          base={base}
          entry={dialog.entry}
          preset={{ ...dialog.preset, personId: dialog.preset?.personId ?? personId }}
          proxyPeople={proxyPeople}
          ownUserId={ownUserId}
          canTrack={canTrack && online}
          recentProjectIds={recentProjectIds}
          onClose={() => setDialog(null)}
          onChanged={reload}
        />
      ) : null}
    </div>
  );
}

/** Zustand eines Tags im Tagesrapport: «1 zurückgewiesen» oder der Zustand der Einträge. */
function DayStatus({ entries }: { entries: TimeEntry[] }) {
  const t = useTranslations("time");
  const status = periodStatus(entries);
  if (!status) return null;
  const rejectedCount = entries.filter((entry) => entry.status === "rejected").length;
  return <PeriodStatusBadge status={status} label={status === "rejected" ? t("day.rejectedCount", { count: rejectedCount }) : undefined} />;
}

type SharedProps = {
  base: TimeBase;
  entries: TimeEntry[];
  days: string[];
  today: string;
  canTrack: boolean;
  onOpen: (state: DialogState) => void;
};

/** Desktop: Raster Tätigkeit · Projekt über Mo-So mit Zeilen-, Tages- und Wochensumme. */
function WeekSheet({ base, entries, days, today, canTrack, onOpen, previous }: SharedProps & { previous: TimeEntry[] }) {
  const t = useTranslations("time");
  const locale = useLocale();
  const [extraRows, setExtraRows] = useState<Row[]>([]);
  const [cell, setCell] = useState<{ row: Row; day: string } | null>(null);

  const rows = useMemo(() => {
    const map = new Map<string, Row>();
    for (const entry of entries) {
      if (!entry.project || !entry.activity?.id) continue;
      const key = rowKey(entry.project.id, entry.activity.id);
      map.set(key, { key, projectId: entry.project.id, activityId: entry.activity.id });
    }
    for (const row of extraRows) if (!map.has(row.key)) map.set(row.key, row);
    return [...map.values()];
  }, [entries, extraRows]);

  const cellEntries = (row: Row, day: string) => entries.filter((entry) => entry.project?.id === row.projectId && entry.activity?.id === row.activityId && entry.work_date === day);
  const hiddenEntries = entries.filter((entry) => !entry.project || !entry.activity?.id);
  const firstOpenDay = days.includes(today) ? today : days[0];

  function copyPreviousRows() {
    const next: Row[] = [];
    for (const entry of previous) {
      if (!entry.project || !entry.activity?.id) continue;
      const project = base.projectById(entry.project.id);
      if (!project?.open) continue;
      const key = rowKey(entry.project.id, entry.activity.id);
      if (!next.some((row) => row.key === key)) next.push({ key, projectId: entry.project.id, activityId: entry.activity.id });
    }
    setExtraRows((current) => [...current, ...next]);
  }

  function openCell(row: Row, day: string) {
    const list = cellEntries(row, day);
    if (list.length === 1) onOpen({ entry: list[0] });
    else if (list.length > 1) setCell({ row, day });
    else if (canTrack && day <= today && !base.isLocked(day) && base.projectById(row.projectId)?.open) {
      onOpen({ entry: null, preset: { projectId: row.projectId, activityId: row.activityId, workDate: day } });
    }
  }

  const rowLabel = (row: Row) => {
    const project = base.projectById(row.projectId);
    const activity = base.activityById(row.activityId);
    const entry = entries.find((item) => item.project?.id === row.projectId);
    const projectText = project ? `${project.number} · ${project.title}` : entry?.project ? `${entry.project.number} · ${entry.project.title}` : "";
    return { projectText, activityText: activity?.name ?? "" };
  };

  if (rows.length === 0) {
    return (
      <div className="panel time-empty">
        <h2 className="section-title">{t("week.emptyTitle")}</h2>
        <p className="muted">{t("week.emptyText")}</p>
        {canTrack ? (
          <div className="u-flex u-gap-2 u-wrap">
            <button type="button" className="button-primary" onClick={() => onOpen({ entry: null, preset: { workDate: firstOpenDay } })} data-help-id="time.week.add_row">
              {t("week.addRow")}
            </button>
            {previous.length > 0 ? (
              <button type="button" className="button-secondary" onClick={copyPreviousRows}>{t("week.copyPreviousShort")}</button>
            ) : null}
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <div className="grid">
      <div className="table-shell time-sheet-shell">
        <table className="data-table time-sheet">
          <caption className="visually-hidden">{t("week.caption")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("week.colRow")}</th>
              {days.map((day) => (
                <th key={day} scope="col" className={day === today ? "num num-end time-today" : "num num-end"}>
                  {formatShortWeekdayDate(day, locale)}
                </th>
              ))}
              <th scope="col" className="num num-end">{t("week.colSum")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const { projectText, activityText } = rowLabel(row);
              const closed = !base.projectById(row.projectId)?.open;
              const rowMinutes = sumMinutes(entries.filter((entry) => entry.project?.id === row.projectId && entry.activity?.id === row.activityId));
              return (
                <tr key={row.key} className={closed ? "time-row-closed" : undefined}>
                  <th scope="row" className="time-row-label">
                    <span className="time-row-activity">{activityText}</span>
                    <Link className="time-row-project" href={`/time/projects/${row.projectId}` as Route}>
                      {projectText}{closed ? ` · ${t("week.rowClosed")}` : ""}
                    </Link>
                  </th>
                  {days.map((day) => {
                    const list = cellEntries(row, day);
                    const status = worstStatus(list);
                    const minutes = sumMinutes(list);
                    const reason = list.find((entry) => entry.status === "rejected")?.reject_reason ?? null;
                    const disabled = list.length === 0 && (!canTrack || day > today || base.isLocked(day) || closed);
                    return (
                      <td key={day} className="num num-end time-cell-td">
                        <button
                          type="button"
                          className={`time-cell${status ? ` time-cell-${status}` : " time-cell-empty"}${list.length > 1 ? " time-cell-multi" : ""}`}
                          onClick={() => openCell(row, day)}
                          disabled={disabled}
                          title={reason ? t("week.rejectedReason", { reason }) : undefined}
                          aria-label={t("week.cellLabel", {
                            row: `${projectText} ${activityText}`,
                            day: formatWeekdayDate(day, locale),
                            hours: formatHours(minutes),
                            status: status ? t(`status.${status}`) : t("week.cellEmpty"),
                          })}
                        >
                          {list.length > 0 ? formatHoursShort(minutes) : "–"}
                        </button>
                      </td>
                    );
                  })}
                  <td className="num num-end time-sum">{formatHours(rowMinutes)}</td>
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row">{t("week.daySum")}</th>
              {days.map((day) => {
                const minutes = sumMinutes(entries.filter((entry) => entry.work_date === day));
                return <td key={day} className="num num-end time-sum">{minutes > 0 ? formatHours(minutes) : "–"}</td>;
              })}
              <td className="num num-end time-sum time-total">{formatHours(sumMinutes(entries))}</td>
            </tr>
          </tfoot>
        </table>
      </div>
      {hiddenEntries.length > 0 ? <StatusBanner tone="neutral" message={t("week.hiddenProject", { count: hiddenEntries.length })} /> : null}
      <div className="time-legend" aria-hidden="true">
        {(["draft", "submitted", "approved", "rejected", "billed"] as const).map((status) => (
          <span key={status} className={`time-legend-item time-cell-${status}`}>{t(`status.${status}`)}</span>
        ))}
      </div>
      {canTrack ? (
        <div className="u-flex u-gap-2 u-wrap">
          <button type="button" className="button-secondary" onClick={() => onOpen({ entry: null, preset: { workDate: firstOpenDay } })} data-help-id="time.week.add_row">
            {t("week.addRow")}
          </button>
          {previous.length > 0 ? (
            <button type="button" className="button-ghost" onClick={copyPreviousRows}>
              {t("week.copyPrevious")}
            </button>
          ) : null}
        </div>
      ) : null}

      {cell ? (
        <Modal open title={t("week.cellTitle")} description={`${rowLabel(cell.row).activityText} · ${rowLabel(cell.row).projectText} · ${formatWeekdayDate(cell.day, locale)}`} onClose={() => setCell(null)} size="s">
          <ul className="time-cell-list">
            {cellEntries(cell.row, cell.day).map((entry) => (
              <li key={entry.id}>
                <button type="button" className="time-cell-list-item" onClick={() => { setCell(null); onOpen({ entry }); }}>
                  <span className="num">{formatHours(entry.minutes)} h</span>
                  <span className="muted">{entry.description ?? ""}</span>
                  <TimeStatusBadge status={entry.status} />
                </button>
              </li>
            ))}
          </ul>
          {canTrack && !base.isLocked(cell.day) ? (
            <div className="modal-actions">
              <button type="button" className="button-secondary" onClick={() => { const target = cell; setCell(null); onOpen({ entry: null, preset: { projectId: target.row.projectId, activityId: target.row.activityId, workDate: target.day } }); }}>
                {t("week.addEntry")}
              </button>
            </div>
          ) : null}
        </Modal>
      ) : null}
    </div>
  );
}

/** Handy: Tagesrapport mit Tagessumme, Wochenleiste, Karten je Eintrag (Menü «Weitere Aktionen») und «Wie gestern». */
function DayReport({
  base, entries, days, today, canTrack, onOpen, day, onDay, previous, personId, ownUserId, onReload,
}: SharedProps & { day: string; onDay: (day: string) => void; previous: TimeEntry[]; personId: string | null; ownUserId: string | null; onReload: () => void }) {
  const t = useTranslations("time");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const errorText = useTimeError();
  const [copying, setCopying] = useState(false);
  const dayEntries = entries.filter((entry) => entry.work_date === day);
  const yesterday = addDays(day, -1);
  const yesterdayEntries = [...entries, ...previous].filter((entry) => entry.work_date === yesterday && entry.project && entry.activity?.id && base.projectById(entry.project.id)?.open);
  const maxDay = Math.max(1, ...days.map((value) => sumMinutes(entries.filter((entry) => entry.work_date === value))));
  const locked = base.isLocked(day);
  const canCopy = canTrack && yesterdayEntries.length > 0 && !locked;

  async function copyYesterday() {
    setCopying(true);
    try {
      for (const entry of yesterdayEntries) {
        await createEntry({
          project_id: entry.project!.id, activity_id: entry.activity!.id!, work_date: day,
          ...(entry.start_time ? { start_time: entry.start_time.slice(0, 5), end_time: entry.end_time?.slice(0, 5) ?? null, break_minutes: entry.break_minutes ?? 0 } : { minutes: entry.minutes }),
          billable: entry.billable, description: entry.description,
          ...(personId && personId !== ownUserId ? { person_id: personId } : {}),
        });
      }
      showToast(t("day.copied", { count: yesterdayEntries.length }), "success");
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setCopying(false);
      onReload();
    }
  }

  async function remove(entry: TimeEntry) {
    const ok = await confirm({ message: t("entry.deleteConfirm"), tone: "danger", confirmLabel: t("entry.delete") });
    if (!ok) return;
    try {
      await deleteEntry(entry.id);
      showToast(t("entry.deleted"), "success");
      onReload();
    } catch (error) {
      showToast(errorText(error), "error");
    }
  }

  const copyButton = canCopy ? (
    <button type="button" className="button-secondary" onClick={() => void copyYesterday()} disabled={copying}>
      {t("day.likeYesterday", { count: yesterdayEntries.length })}
    </button>
  ) : null;

  return (
    <div className="grid time-day">
      <div className="u-flex u-between u-center time-day-sum-row">
        <span className="muted">{t("day.sumLabel")}</span>
        <strong className="num time-day-sum">{t("hours", { hours: formatHours(sumMinutes(dayEntries)) })}</strong>
      </div>
      <div className="time-week-strip" role="group" aria-label={t("day.weekStrip")}>
        {days.map((value) => {
          const minutes = sumMinutes(entries.filter((entry) => entry.work_date === value));
          return (
            <button
              key={value}
              type="button"
              className={value === day ? "time-strip-day time-strip-day-active" : "time-strip-day"}
              aria-pressed={value === day}
              onClick={() => onDay(value)}
              disabled={value > today}
            >
              <span className="time-strip-name">{formatShortWeekdayDate(value, locale)}</span>
              <span className="time-strip-bar" aria-hidden="true"><span style={{ height: `${Math.round((minutes / maxDay) * 100)}%` }} /></span>
              <span className="num time-strip-sum">{minutes > 0 ? formatHours(minutes) : "–"}</span>
            </button>
          );
        })}
      </div>
      {locked ? <LockBanner base={base} iso={day} /> : null}

      {dayEntries.length === 0 ? (
        <div className="panel time-empty">
          <h2 className="section-title">{t("day.emptyTitle")}</h2>
          <p className="muted">{t("day.emptyText")}</p>
          {copyButton}
        </div>
      ) : (
        <ul className="time-cards">
          {dayEntries.map((entry) => {
            const editable = (entry.can_edit ?? isEditable(entry)) && canTrack && !locked;
            const projectText = entry.project ? `${entry.project.number} · ${entry.project.title}` : t("entry.hiddenProject");
            return (
              <li key={entry.id}>
                <article className={`time-card time-card-${entry.status}`} aria-label={`${entry.activity?.name ?? ""} · ${projectText}`}>
                  <span className="time-card-head">
                    <button type="button" className="time-card-open" onClick={() => onOpen({ entry })}>
                      <span className="time-card-activity">{entry.activity?.name ?? ""}</span>
                      <span className="muted time-card-project">{projectText}</span>
                    </button>
                    <span className="num time-card-hours">{formatHours(entry.minutes)} h</span>
                  </span>
                  {entry.description ? <span className="time-card-text">{entry.description}</span> : null}
                  {entry.status === "rejected" && entry.reject_reason ? (
                    <span className="time-card-reason"><strong>{t("day.rejectedLabel")}</strong> {entry.reject_reason}</span>
                  ) : null}
                  <span className="u-flex u-between u-center">
                    {entry.status === "rejected" && editable ? (
                      <button type="button" className="button-secondary" onClick={() => onOpen({ entry })}>{t("day.fix")}</button>
                    ) : <TimeStatusBadge status={entry.status} />}
                    {!locked ? (
                      <ActionMenu
                        ariaLabel={t("day.actions")}
                        items={[
                          { label: editable ? t("day.edit") : t("day.view"), onClick: () => onOpen({ entry }) },
                          ...(editable ? [{ label: t("entry.delete"), danger: true, onClick: () => void remove(entry) }] : []),
                        ]}
                      />
                    ) : null}
                  </span>
                </article>
              </li>
            );
          })}
        </ul>
      )}

      {dayEntries.length > 0 ? copyButton : null}
    </div>
  );
}
