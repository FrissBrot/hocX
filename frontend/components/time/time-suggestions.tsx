"use client";

import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import type { TimeBase } from "@/components/time/use-time-base";
import { useTimeError } from "@/components/time/use-time-base";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { createEntry, deleteEntry } from "@/lib/time/api";
import { addDays, formatHours, isoWeek, localToday, parseDuration } from "@/lib/time/duration";
import type { TimeProjectRef } from "@/lib/time/types";
import { formatShortWeekdayDate } from "@/lib/utils/format";
import { formatTimeValue } from "@/lib/utils/time";

export type TimeSuggestion = {
  event_id: string;
  title: string;
  work_date: string;
  start_time: string | null;
  end_time: string | null;
  minutes: number | null;
  project: TimeProjectRef;
};

const DISMISSED_KEY = "hocx.time.dismissedSuggestions";

/** «Nicht mehr vorschlagen» gilt je Gerät (Bequemlichkeit, kein Datenbestand); fehlt der Speicher, gilt nichts. */
function readDismissed(): Set<string> {
  try {
    const raw = window.localStorage.getItem(DISMISSED_KEY);
    return new Set(raw ? (JSON.parse(raw) as string[]).slice(-500) : []);
  } catch {
    return new Set();
  }
}

function writeDismissed(ids: Set<string>) {
  try {
    window.localStorage.setItem(DISMISSED_KEY, JSON.stringify([...ids].slice(-500)));
  } catch {
    // privater Modus o. ä.: dann eben nicht merken
  }
}

type Draft = { checked: boolean; activityId: string; duration: string };

/**
 * Vorschlag «Zeit aus Termin übernehmen» (Brief 74): Termine eines Projekts dieser Woche, an denen die Person
 * beteiligt war. Banner (Desktop) bzw. Karte (Handy) und ein Dialog mit Tätigkeit und Dauer je Termin. Es wird nichts
 * automatisch erfasst; übernommene Einträge sind Entwürfe.
 */
export function TimeSuggestions({ base, monday, mobile, lastActivityId, onTaken }: {
  base: TimeBase; monday: string; mobile: boolean; lastActivityId: string | null; onTaken: () => void;
}) {
  const t = useTranslations("time");
  const locale = useLocale();
  const showToast = useToast();
  const errorText = useTimeError();
  const [items, setItems] = useState<TimeSuggestion[]>([]);
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  const [later, setLater] = useState(false);
  const [open, setOpen] = useState(false);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);

  useEffect(() => setDismissed(readDismissed()), []);
  useEffect(() => {
    let alive = true;
    const today = localToday();
    const to = addDays(monday, 6) < today ? addDays(monday, 6) : today;
    if (to < monday) {
      setItems([]);
      return;
    }
    browserApiFetch<TimeSuggestion[]>(`/api/time/suggestions?date_from=${monday}&date_to=${to}`)
      .then((rows) => alive && setItems(rows))
      .catch(() => alive && setItems([]));
    return () => {
      alive = false;
    };
  }, [monday, round]);

  const visible = useMemo(
    () => items.filter((item) => !dismissed.has(item.event_id) && base.projectById(item.project.id)?.open && !base.isLocked(item.work_date)),
    [items, dismissed, base],
  );
  const activities = base.activities.filter((activity) => activity.archived_at === null);
  const fallbackActivity = lastActivityId && activities.some((a) => a.id === lastActivityId) ? lastActivityId : activities[0]?.id ?? "";

  function show() {
    setDrafts(Object.fromEntries(visible.map((item) => [item.event_id, { checked: true, activityId: fallbackActivity, duration: item.minutes ? formatHours(item.minutes) : "" }])));
    setOpen(true);
  }

  function dismiss(id: string) {
    const next = new Set(dismissed);
    next.add(id);
    setDismissed(next);
    writeDismissed(next);
  }

  const chosen = visible.filter((item) => drafts[item.event_id]?.checked);
  const valid = chosen.length > 0 && chosen.every((item) => drafts[item.event_id].activityId && parseDuration(drafts[item.event_id].duration));

  /** Übernommenes wieder entfernen (Toast «Rückgängig»): nur die eben angelegten Entwürfe. */
  async function undo(ids: string[]) {
    try {
      for (const id of ids) await deleteEntry(id);
      showToast(t("suggestions.undone"), "success");
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      onTaken();
      setRound((value) => value + 1);
    }
  }

  async function take() {
    if (!valid) return;
    setBusy(true);
    const created: string[] = [];
    try {
      for (const item of chosen) {
        const draft = drafts[item.event_id];
        const row = await createEntry({
          project_id: item.project.id, activity_id: draft.activityId, work_date: item.work_date,
          minutes: parseDuration(draft.duration), description: item.title,
          billable: base.activityById(draft.activityId)?.billable_default ?? true,
        });
        created.push(row.id);
      }
      showToast(t("suggestions.taken", { count: created.length }), "success", { action: { label: t("suggestions.undo"), onClick: () => void undo(created) } });
      setOpen(false);
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
      if (created.length > 0) {
        onTaken();
        setRound((value) => value + 1);
      }
    }
  }

  /** «Di., 16.03., 08:00 – 09:30» bzw. «heute, ab 10:00» */
  const when = (item: TimeSuggestion, relative = false) => {
    const day = relative && item.work_date === localToday() ? t("suggestions.today") : formatShortWeekdayDate(item.work_date, locale);
    const start = formatTimeValue(item.start_time);
    const end = formatTimeValue(item.end_time);
    if (!start) return day;
    return `${day}, ${end ? t("suggestions.timeSpan", { start, end }) : t("suggestions.timeFrom", { start })}`;
  };

  if (visible.length === 0 || activities.length === 0) return null;

  return (
    <>
      {mobile ? (
        later ? null : (
          <div className="time-suggestion-card" role="region" aria-label={t("suggestions.title")}>
            <span className="time-suggestion-what">{visible[0].title}{visible[0].minutes ? `, ${t("hours", { hours: formatHours(visible[0].minutes) })}` : ""}</span>
            <span className="muted">{when(visible[0], true)} · {visible[0].project.title}</span>
            {visible.length > 1 ? <span className="muted">{t("suggestions.more", { count: visible.length })}</span> : null}
            <div className="u-flex u-gap-2">
              <button type="button" className="button-primary" onClick={show}>{t("suggestions.take")}</button>
              <button type="button" className="button-ghost" onClick={() => setLater(true)}>{t("suggestions.later")}</button>
            </div>
          </div>
        )
      ) : (
        <StatusBanner
          tone="info"
          title={t("suggestions.banner", { count: visible.length })}
          message=""
          actions={<button type="button" className="button-secondary" onClick={show} data-help-id="time.suggestions.open">{t("suggestions.show")}</button>}
        />
      )}

      {open ? (
        <Modal
          open
          size={mobile ? "sheet" : "m"}
          title={t("suggestions.title")}
          description={t("suggestions.introWeek", { week: isoWeek(monday) })}
          onClose={() => setOpen(false)}
          footerStart={<span className="field-help">{t("suggestions.nothingAutomatic")}</span>}
          footer={(
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setOpen(false)} disabled={busy}>{t("suggestions.cancel")}</button>
              <button type="button" className="button-primary" onClick={() => void take()} disabled={!valid || busy}>
                {t("suggestions.takeCount", { count: chosen.length })}
              </button>
            </div>
          )}
        >
          <ul className="time-suggestion-list">
            {visible.map((item) => {
              const draft = drafts[item.event_id] ?? { checked: false, activityId: fallbackActivity, duration: "" };
              const update = (patch: Partial<Draft>) => setDrafts((current) => ({ ...current, [item.event_id]: { ...draft, ...patch } }));
              const missing = draft.checked && !parseDuration(draft.duration);
              return (
                <li key={item.event_id} className="time-suggestion-row">
                  <div className="time-suggestion-head">
                    <label className="u-flex u-gap-2 u-center">
                      <input type="checkbox" checked={draft.checked} onChange={(event) => update({ checked: event.target.checked })} />
                      <span className="time-recent-text">
                        <span className="time-suggestion-what">{item.title}</span>
                        <span className="muted">{when(item)} · {item.project.number} · {item.project.title}</span>
                      </span>
                    </label>
                    <button type="button" className="button-ghost" onClick={() => dismiss(item.event_id)}>{t("suggestions.dismiss")}</button>
                  </div>
                  <div className="time-suggestion-fields">
                    <label className="field-stack">
                      <span className="field-label">{t("entry.activity")}</span>
                      <Select value={draft.activityId} onChange={(event) => update({ activityId: event.target.value })}>
                        {activities.map((activity) => <option key={activity.id} value={activity.id}>{activity.name}</option>)}
                      </Select>
                    </label>
                    <label className="field-stack">
                      <span className="field-label">{t("suggestions.durationHours")}</span>
                      <input inputMode="decimal" className="num" value={draft.duration} onChange={(event) => update({ duration: event.target.value })}
                        aria-invalid={missing} aria-describedby={missing ? `time-suggestion-err-${item.event_id}` : undefined} />
                      {missing ? (
                        <span className="field-error" id={`time-suggestion-err-${item.event_id}`}>
                          {item.minutes === null ? t("suggestions.noEndError") : t("suggestions.durationError")}
                        </span>
                      ) : null}
                    </label>
                  </div>
                </li>
              );
            })}
          </ul>
        </Modal>
      ) : null}
    </>
  );
}
