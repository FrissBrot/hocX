"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { fetchActivities, fetchLocks, fetchSettings, fetchTimeProjects, timeErrorCode, timeErrorParams } from "@/lib/time/api";
import { monthStart } from "@/lib/time/duration";
import { formatMonthYear } from "@/lib/utils/format";
import type { TimeActivity, TimeLock, TimeProjectOption, TimeSettings } from "@/lib/time/types";

export type TimeBase = {
  projects: TimeProjectOption[];
  activities: TimeActivity[];
  settings: TimeSettings | null;
  locks: TimeLock[];
  loading: boolean;
  failed: boolean;
  reload: () => void;
  isLocked: (iso: string) => boolean;
  /** Sperre des Monats eines Datums (für «Gesperrt am … von …») */
  lockFor: (iso: string) => TimeLock | undefined;
  projectById: (id: string | null | undefined) => TimeProjectOption | undefined;
  activityById: (id: string | null | undefined) => TimeActivity | undefined;
};

/** Stammdaten jeder Zeit-Ansicht: Projekte mit Zeiterfassung, Tätigkeiten, Rundung, gesperrte Monate. */
export function useTimeBase(): TimeBase {
  const [projects, setProjects] = useState<TimeProjectOption[]>([]);
  const [activities, setActivities] = useState<TimeActivity[]>([]);
  const [settings, setSettings] = useState<TimeSettings | null>(null);
  const [locks, setLocks] = useState<TimeLock[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    Promise.all([fetchTimeProjects(), fetchActivities(true), fetchSettings(), fetchLocks()])
      .then(([p, a, s, l]) => {
        if (!alive) return;
        setProjects(p);
        setActivities(a);
        setSettings(s);
        setLocks(l);
        setFailed(false);
      })
      .catch(() => alive && setFailed(true))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [round]);

  const lockMap = useMemo(() => new Map(locks.map((lock) => [lock.month.slice(0, 10), lock])), [locks]);
  const projectMap = useMemo(() => new Map(projects.map((project) => [project.id, project])), [projects]);
  const activityMap = useMemo(() => new Map(activities.map((activity) => [activity.id, activity])), [activities]);
  return {
    projects, activities, settings, locks, loading, failed,
    reload: useCallback(() => setRound((value) => value + 1), []),
    isLocked: useCallback((iso: string) => lockMap.has(monthStart(iso)), [lockMap]),
    lockFor: useCallback((iso: string) => lockMap.get(monthStart(iso)), [lockMap]),
    projectById: useCallback((id) => (id ? projectMap.get(id) : undefined), [projectMap]),
    activityById: useCallback((id) => (id ? activityMap.get(id) : undefined), [activityMap]),
  };
}

/** Übersetzte Fehlermeldung eines Aufrufs der Zeiterfassung (Codes aus time_service.TimeError). */
export function useTimeError(): (error: unknown) => string {
  const t = useTranslations("time");
  const locale = useLocale();
  return useCallback(
    (error: unknown) => {
      const code = timeErrorCode(error);
      const params = timeErrorParams(error);
      if (code && t.has(`errors.${code}`)) {
        return t(`errors.${code}`, { ...params, month: params.month ? formatMonthYear(String(params.month), locale) : "" });
      }
      return error instanceof Error && error.message ? error.message : t("errors.generic");
    },
    [t, locale],
  );
}
