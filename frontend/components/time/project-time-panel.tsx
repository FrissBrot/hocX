"use client";

import "@/app/styles/time.css";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { TimeEntryDialog, type TimeEntryPreset } from "@/components/time/time-entry-dialog";
import { TimeStatusBadge } from "@/components/time/time-status";
import { useTimeBase } from "@/components/time/use-time-base";
import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { can, featureAccess } from "@/lib/permissions";
import { fetchEntries } from "@/lib/time/api";
import { formatHours } from "@/lib/time/duration";
import type { TimeEntry } from "@/lib/time/types";
import { formatDate } from "@/lib/utils/format";
import type { SessionInfo } from "@/types/api";

type Props = {
  /** Öffentliche ID des Projekts */
  projectId: string;
  session: SessionInfo | null;
  /** Eigene Seite (/time/projects/[id]): Projektnummer und Titel im Kopf; im Reiter der Projektakte weglassen */
  showProjectTitle?: boolean;
};

/** Summen je Tätigkeit aus gerundeten Minuten (wie Auswertung und Rechnung). */
export function sumsByActivity(entries: TimeEntry[]): { name: string; minutes: number; billable: number; entries: number }[] {
  const map = new Map<string, { name: string; minutes: number; billable: number; entries: number }>();
  for (const entry of entries) {
    if (entry.status === "rejected") continue;
    const key = entry.activity?.id ?? "";
    const row = map.get(key) ?? { name: entry.activity?.name ?? "", minutes: 0, billable: 0, entries: 0 };
    row.minutes += entry.rounded_minutes;
    if (entry.billable) row.billable += entry.rounded_minutes;
    row.entries += 1;
    map.set(key, row);
  }
  return [...map.values()].sort((a, b) => b.minutes - a.minutes || a.name.localeCompare(b.name));
}

/**
 * «Zeit eines Projekts» zum Einbetten in die Projektakte (Reiter «Zeit», Briefs 72/75/77): Kennzahlen, Summen je
 * Tätigkeit, alle sichtbaren Einträge und «Zeit erfassen» mit fest gesetztem Projekt. Wer weder das Projekt leitet
 * noch «Alle Zeiten ansehen» hat, sieht nur die eigene Zeit (das Backend filtert, hier steht der Hinweis).
 * Ohne Feature «Zeiterfassung» oder ohne Recht rendert die Komponente nichts.
 */
export function ProjectTimePanel({ projectId, session, showProjectTitle = false }: Props) {
  const t = useTranslations("time");
  const base = useTimeBase();
  const [entries, setEntries] = useState<TimeEntry[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [dialog, setDialog] = useState<{ entry: TimeEntry | null; preset?: TimeEntryPreset } | null>(null);

  const access = featureAccess(session, "time_tracking");
  const visible = access !== "none" && (can(session, "time.track") || can(session, "time.approve") || can(session, "time.read_all"));
  const canTrack = access === "full" && can(session, "time.track");
  const ownUserId = session?.user?.id ?? null;

  const reload = useCallback(() => setRound((value) => value + 1), []);
  useEffect(() => {
    if (!visible) return;
    let alive = true;
    setLoading(true);
    fetchEntries({ projectId }, 2000)
      .then((page) => {
        if (!alive) return;
        setEntries(page.items);
        setTruncated(page.total > page.items.length);
        setFailed(false);
      })
      .catch(() => alive && setFailed(true))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [projectId, round, visible]);

  const project = base.projectById(projectId);
  const sums = useMemo(() => sumsByActivity(entries), [entries]);
  const totals = useMemo(() => {
    const counted = entries.filter((entry) => entry.status !== "rejected");
    const sum = (list: TimeEntry[]) => list.reduce((acc, entry) => acc + entry.rounded_minutes, 0);
    return {
      all: sum(counted),
      billable: sum(counted.filter((entry) => entry.billable)),
      waiting: sum(counted.filter((entry) => entry.status === "submitted")),
      approved: sum(counted.filter((entry) => entry.status === "approved" || entry.status === "billed")),
    };
  }, [entries]);
  const onlyOwn = entries.length > 0 && ownUserId !== null && entries.every((entry) => entry.person.id === ownUserId)
    && !can(session, "time.read_all") && !(can(session, "time.approve") && project?.leaderId === ownUserId);

  if (!visible) return null;

  return (
    <section className="grid time-project-panel" aria-labelledby="time-project-heading" data-testid="project-time-panel">
      <div className="u-flex u-between u-wrap u-gap-3">
        <h2 id="time-project-heading" className="section-title">
          {showProjectTitle && project ? t("project.titleWith", { project: `${project.number} · ${project.title}` }) : t("project.title")}
        </h2>
        {canTrack && project?.open ? (
          <button type="button" className="button-primary" onClick={() => setDialog({ entry: null, preset: { projectId } })}>
            {t("track")}
          </button>
        ) : null}
      </div>
      {project && !project.open ? <StatusBanner tone="info" message={t("project.closed")} /> : null}
      {!project && !base.loading && !loading ? <StatusBanner tone="info" message={t("project.noTime")} /> : null}
      {onlyOwn ? <StatusBanner tone="info" message={t("project.onlyOwn")} /> : null}
      {project && !project.approvalRequired ? <StatusBanner tone="neutral" message={t("project.noApproval")} /> : null}
      {truncated ? <StatusBanner tone="warning" message={t("project.truncated")} /> : null}

      {loading || failed ? (
        <LoadState failed={failed} onRetry={reload} />
      ) : (
        <>
          <div className="time-tiles">
            <StatTile label={t("project.tileAll")} value={t("hours", { hours: formatHours(totals.all) })} />
            <StatTile label={t("project.tileBillable")} value={t("hours", { hours: formatHours(totals.billable) })} />
            <StatTile label={t("project.tileWaiting")} value={t("hours", { hours: formatHours(totals.waiting) })} />
            <StatTile label={t("project.tileApproved")} value={t("hours", { hours: formatHours(totals.approved) })} />
          </div>

          {sums.length > 0 ? (
            <DataTable
              density="compact"
              columns={[
                { key: "activity", label: t("project.colActivity") },
                { key: "entries", label: t("project.colEntries"), numeric: true },
                { key: "billable", label: t("project.colBillable"), numeric: true },
                { key: "hours", label: t("project.colHours"), numeric: true },
              ]}
            >
              {sums.map((row) => (
                <tr key={row.name}>
                  <td>{row.name}</td>
                  <td className="num num-end">{row.entries}</td>
                  <td className="num num-end">{formatHours(row.billable)}</td>
                  <td className="num num-end">{formatHours(row.minutes)}</td>
                </tr>
              ))}
            </DataTable>
          ) : null}

          <DataTable
            columns={[
              { key: "date", label: t("project.colDate") },
              { key: "person", label: t("project.colPerson") },
              { key: "activity", label: t("project.colActivity") },
              { key: "text", label: t("project.colText") },
              { key: "hours", label: t("project.colHours"), numeric: true },
              { key: "status", label: t("project.colStatus") },
            ]}
            emptyMessage={t("project.empty")}
          >
            {entries.map((entry) => (
              <tr key={entry.id}>
                <td className="num">
                  <button type="button" className="table-row-link" onClick={() => setDialog({ entry })}>
                    {formatDate(entry.work_date)}
                  </button>
                </td>
                <td>{entry.person.name}</td>
                <td>{entry.activity?.name ?? ""}</td>
                <td className="time-text-cell">{entry.description ?? ""}</td>
                <td className="num num-end" title={t("project.roundedTitle", { typed: formatHours(entry.minutes) })}>
                  {formatHours(entry.rounded_minutes)}
                </td>
                <td>
                  <TimeStatusBadge status={entry.status} />
                </td>
              </tr>
            ))}
          </DataTable>
          <p className="field-help">{t("project.roundedNote")}</p>
        </>
      )}

      {dialog ? (
        <TimeEntryDialog
          base={base}
          entry={dialog.entry}
          preset={dialog.preset}
          fixedProjectId={projectId}
          ownUserId={ownUserId}
          canTrack={canTrack && (dialog.entry === null || dialog.entry.person.id === ownUserId || dialog.entry.entered_by_other)}
          onClose={() => setDialog(null)}
          onChanged={reload}
        />
      ) : null}
    </section>
  );
}
