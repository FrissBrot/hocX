"use client";

import Link from "next/link";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { StatTile } from "@/components/ui/stat-tile";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { formatDate } from "@/lib/utils/format";

import { TrafficLightBadge } from "./project-labels";
import { itemHref } from "./project-links";
import type { ProjectLinkedItem, ProjectOverview, ProjectRead, ProjectTab, ProjectTrafficReason } from "./types";

/** Minuten als Stunden mit höchstens zwei Nachkommastellen («73.5»). */
export function hoursLabel(minutes: number): string {
  return String(Math.round((minutes / 60) * 100) / 100);
}

/** Stand eines Meilensteins: erledigt, überfällig (offen und Fälligkeit vorbei), fällig (mit Datum) oder offen. */
export function milestoneState(item: Pick<ProjectLinkedItem, "status" | "date">, today: string): "done" | "cancelled" | "overdue" | "due" | "open" {
  if (item.status === "done") return "done";
  if (item.status === "cancelled") return "cancelled";
  if (item.date && item.date < today) return "overdue";
  return item.date ? "due" : "open";
}

const MILESTONE_VARIANT = { done: "success", cancelled: "neutral", overdue: "danger", due: "info", open: "neutral" } as const;

/**
 * Projektakte, Reiter «Übersicht» (Brief 65): Ampel mit Gründen (je ein Link in den passenden Reiter),
 * Kennzahlen, nächste Pendenzen und Termine, Team. Die Zahlen rechnet das Backend nur aus Sichtbarem.
 */
export function ProjectOverviewTab({
  project,
  overview,
  tabs,
  onOpenTab,
}: {
  project: ProjectRead;
  overview: ProjectOverview;
  tabs: ProjectTab[];
  onOpenTab: (tab: ProjectTab) => void;
}) {
  const t = useTranslations("projects");
  const light = overview.traffic_light;
  const counts = overview.counts;
  const visibleTotal = Object.values(counts).reduce<number>((sum, value) => sum + (value ?? 0), 0);
  const reasonText = (reason: ProjectTrafficReason) =>
    t(`light.reason.${reason.code}`, { count: reason.count ?? 0, percent: reason.percent ?? 0, days: reason.days ?? 0 });
  const nextEvent = overview.next_events[0] ?? null;
  const today = swissTodayIso();

  return (
    <div className="project-overview">
      <section className={`project-light project-light-${light.level}`} aria-labelledby="project-light-title">
        <div className="project-light-head">
          <h2 id="project-light-title" className="project-section-title">{t("overview.lightTitle")}</h2>
          <TrafficLightBadge level={light.level} />
        </div>
        {light.reasons.length ? (
          <ul className="project-light-reasons">
            {light.reasons.map((reason) => (
              <li key={reason.code}>
                {tabs.includes(reason.tab) && reason.tab !== "overview" ? (
                  <button type="button" className="project-light-link" onClick={() => onOpenTab(reason.tab)}>{reasonText(reason)}</button>
                ) : (
                  <span>{reasonText(reason)}</span>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">{light.level === "grey" ? t("overview.lightNoData") : t("overview.lightOk")}</p>
        )}
      </section>

      <div className="project-tiles">
        {counts.todo != null ? (
          <StatTile
            label={t("overview.tileTodos")}
            value={<span className="num">{overview.todos_open}</span>}
            hint={overview.todos_overdue ? t("overview.tileTodosOverdue", { count: overview.todos_overdue }) : undefined}
          />
        ) : null}
        {counts.event != null ? (
          <StatTile
            label={t("overview.tileNextEvent")}
            value={nextEvent ? <span className="num">{formatDate(nextEvent.date)}</span> : "–"}
            hint={nextEvent?.title}
          />
        ) : null}
        {overview.minutes_recorded != null ? (
          <StatTile
            label={t("overview.tileHours")}
            value={<span className="num">{overview.budget_minutes
              ? t("overview.hoursOf", { actual: hoursLabel(overview.minutes_recorded), target: hoursLabel(overview.budget_minutes) })
              : t("overview.hours", { hours: hoursLabel(overview.minutes_recorded) })}</span>}
          >
            {overview.budget_minutes ? (
              <span className="project-bar" aria-hidden="true">
                <span className="project-bar-fill" style={{ width: `${Math.min(100, Math.round((overview.minutes_recorded * 100) / overview.budget_minutes))}%` }} />
              </span>
            ) : null}
          </StatTile>
        ) : null}
      </div>

      {overview.milestones?.length ? (
        <section className="panel project-card" aria-labelledby="project-milestones-title">
          <h2 className="project-section-title" id="project-milestones-title">{t("overview.milestones")}</h2>
          <ol className="project-milestones">
            {overview.milestones.map((item) => {
              const state = milestoneState(item, today);
              return (
                <li key={item.id} className={`project-milestone project-milestone-${state}`}>
                  <span className="project-milestone-dot" aria-hidden="true" />
                  <Link href={itemHref(item) as Route}>{item.title}</Link>
                  {item.date ? <span className="muted num">{formatDate(item.date)}</span> : null}
                  <Badge variant={MILESTONE_VARIANT[state]}>{t(`overview.milestoneState.${state}`)}</Badge>
                </li>
              );
            })}
          </ol>
        </section>
      ) : null}

      {visibleTotal === 0 && !overview.truncated ? (
        <EmptyState
          title={t("overview.emptyTitle")}
          description={t("overview.emptyText")}
          actions={
            <div className="u-flex u-wrap u-gap-2">
              {(["events", "todos", "files"] as ProjectTab[]).filter((tab) => tabs.includes(tab)).map((tab) => (
                <button key={tab} type="button" className="button-secondary" onClick={() => onOpenTab(tab)}>{t(`overview.start.${tab}`)}</button>
              ))}
            </div>
          }
        />
      ) : (
        <div className="project-cards-grid">
          {counts.todo != null ? (
            <section className="panel project-card">
              <h2 className="project-section-title">{t("overview.nextSteps")}</h2>
              {overview.next_todos.length ? (
                <ul className="project-mini-list">
                  {overview.next_todos.map((item) => (
                    <li key={item.id}>
                      <Link href={itemHref(item) as Route}>{item.title}</Link>
                      {item.date ? <span className="muted num">{formatDate(item.date)}</span> : null}
                    </li>
                  ))}
                </ul>
              ) : <p className="muted">{t("overview.noOpenTodos")}</p>}
            </section>
          ) : null}
          {counts.event != null ? (
            <section className="panel project-card">
              <h2 className="project-section-title">{t("overview.nextEvents")}</h2>
              {overview.next_events.length ? (
                <ul className="project-mini-list">
                  {overview.next_events.map((item) => (
                    <li key={item.id}>
                      <Link href={itemHref(item) as Route}>{item.title}</Link>
                      <span className="muted num">{formatDate(item.date)}</span>
                      {item.status === "cancelled" ? <Badge variant="neutral">{t("links.cancelled")}</Badge> : null}
                    </li>
                  ))}
                </ul>
              ) : <p className="muted">{t("overview.noEvents")}</p>}
            </section>
          ) : null}
          <section className="panel project-card">
            <h2 className="project-section-title">{t("overview.team")}</h2>
            <dl className="project-facts">
              <dt>{t("dialog.leader")}</dt>
              <dd>{project.leader?.display_name ?? "–"}</dd>
              <dt>{t("dialog.deputy")}</dt>
              <dd>{project.deputy?.display_name ?? "–"}</dd>
              {project.location ? (<><dt>{t("dialog.location")}</dt><dd>{project.location}</dd></>) : null}
            </dl>
            {project.description ? <p className="project-description">{project.description}</p> : null}
          </section>
        </div>
      )}
      {overview.truncated ? <p className="field-help">{t("overview.truncated")}</p> : null}
    </div>
  );
}
