"use client";

import Link from "next/link";
import type { Route } from "next";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { StatTile } from "@/components/ui/stat-tile";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { formatDate, formatMoney, formatWeekdayDate } from "@/lib/utils/format";

import { ProjectAmpel, trafficReasonText } from "./project-labels";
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
  currency = "CHF",
}: {
  project: ProjectRead;
  currency?: string;
  overview: ProjectOverview;
  tabs: ProjectTab[];
  onOpenTab: (tab: ProjectTab) => void;
}) {
  const t = useTranslations("projects");
  const light = overview.traffic_light;
  const counts = overview.counts;
  const visibleTotal = Object.values(counts).reduce<number>((sum, value) => sum + (value ?? 0), 0);
  const reasonText = (reason: ProjectTrafficReason) => trafficReasonText(reason, t);
  const nextEvent = overview.next_events[0] ?? null;
  const locale = useLocale();
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });
  const hoursPercent = overview.minutes_recorded != null && overview.budget_minutes
    ? Math.floor((overview.minutes_recorded * 100) / overview.budget_minutes) : null;
  const today = swissTodayIso();

  return (
    <div className="project-overview">
      <section className={`project-light project-light-${light.level}`} aria-label={t("overview.lightTitle")}>
        <h2 className="project-section-title project-light-head">
          <ProjectAmpel level={light.level} />
        </h2>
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
            hint={overview.todos_overdue ? <span className="project-note-danger">{t("overview.tileTodosOverdue", { count: overview.todos_overdue })}</span> : undefined}
          />
        ) : null}
        {counts.event != null ? (
          <StatTile
            label={t("overview.tileNextEvent")}
            value={nextEvent ? <span className="num">{formatWeekdayDate(nextEvent.date, locale)}</span> : "–"}
            hint={nextEvent?.title}
          />
        ) : null}
        {overview.minutes_recorded != null ? (
          <StatTile
            label={t("overview.tileHours")}
            value={<span className="num">{overview.budget_minutes
              ? t("overview.hoursOf", { actual: hoursLabel(overview.minutes_recorded), target: hoursLabel(overview.budget_minutes) })
              : t("overview.hours", { hours: hoursLabel(overview.minutes_recorded) })}</span>}
            hint={hoursPercent != null ? <span className={hoursPercent >= 85 ? "project-note-warning" : undefined}>{t("overview.used", { percent: hoursPercent })}</span> : undefined}
          >
            {overview.budget_minutes ? (
              <span className={hoursPercent != null && hoursPercent > 100 ? "project-bar project-bar-danger" : hoursPercent != null && hoursPercent >= 85 ? "project-bar project-bar-warning" : "project-bar"} role="img" aria-label={t("overview.used", { percent: hoursPercent ?? 0 })}>
                <span className="project-bar-fill" style={{ width: `${Math.min(100, hoursPercent ?? 0)}%` }} />
              </span>
            ) : null}
          </StatTile>
        ) : null}
        {overview.billed_rappen != null ? (
          <StatTile
            label={t("overview.tileBilled")}
            value={<span className="num">{money(overview.billed_rappen)}</span>}
            hint={overview.unbilled_rappen ? t("overview.unbilled", { amount: money(overview.unbilled_rappen) }) : undefined}
          />
        ) : null}
      </div>

      {overview.milestones?.length ? (
        <section className="panel project-card" aria-labelledby="project-milestones-title">
          <div className="project-card-head">
            <h2 className="project-section-title" id="project-milestones-title">{t("overview.milestones")}</h2>
            {tabs.includes("todos") ? <button type="button" className="button-secondary button-ghost" onClick={() => onOpenTab("todos")}>{t("overview.allTodos")}</button> : null}
          </div>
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
                  {overview.next_todos.map((item) => {
                    const overdue = Boolean(item.date && item.date < today);
                    return (
                      <li key={item.id}>
                        <span className="projects-cell-main">
                          <Link href={itemHref(item) as Route}>{item.title}</Link>
                          {item.date ? <span className="muted num projects-cell-sub">{t("overview.dueOn", { date: formatDate(item.date) })}</span> : null}
                        </span>
                        {overdue ? <Badge variant="danger" dot>{t("overview.milestoneState.overdue")}</Badge> : null}
                      </li>
                    );
                  })}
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
            <ul className="project-mini-list">
              <li>
                <span className="projects-cell-main">
                  <strong>{project.leader?.display_name ?? "–"}</strong>
                  <span className="muted projects-cell-sub">{t("dialog.leader")}</span>
                </span>
              </li>
              {project.deputy ? (
                <li>
                  <span className="projects-cell-main">
                    <strong>{project.deputy.display_name}</strong>
                    <span className="muted projects-cell-sub">{t("dialog.deputy")}</span>
                  </span>
                </li>
              ) : null}
            </ul>
            {project.location ? <p className="muted">{t("overview.locationLine", { location: project.location })}</p> : null}
            {project.description ? <p className="project-description">{project.description}</p> : null}
          </section>
        </div>
      )}
      {overview.truncated ? <p className="field-help">{t("overview.truncated")}</p> : null}
    </div>
  );
}
