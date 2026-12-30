"use client";

import Link from "next/link";
import type { Route } from "next";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { ProjectTimePanel } from "@/components/time/project-time-panel";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { LoadState } from "@/components/ui/load-state";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { StatusBanner } from "@/components/ui/status-banner";
import { Tabs, type TabItem } from "@/components/ui/tabs";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate, formatDateRange, formatTimestampDate } from "@/lib/utils/format";
import type { SessionInfo } from "@/types/api";

import { ProjectCloseDialog } from "./project-close-dialog";
import { ProjectDialog } from "./project-dialog";
import { ProjectFinanceTab } from "./project-finance-tab";
import { ProjectHistoryTab } from "./project-history-tab";
import { ProjectStatusBadge, TrafficLightBadge, projectNumber, projectTypeName } from "./project-labels";
import { ProjectLinksTab } from "./project-links";
import { ProjectOverviewTab } from "./project-overview-tab";
import {
  TAB_KIND,
  type ProjectAccess,
  type ProjectOpenStatus,
  type ProjectOverview,
  type ProjectPersonRef,
  type ProjectRead,
  type ProjectTab,
  type ProjectTypeRead,
} from "./types";

const ENDED = new Set(["closed", "cancelled"]);

/**
 * Projektakte (Briefs 65, 66, 69, 78): Kopf mit Nummer, Titel, Art, Status, Zeitraum, Leitung, Kunde und Stufe,
 * Aktionen (Bearbeiten, Zeit erfassen, Dreipunkt-Menü) und die Reiter je nach Projektart, Abo und Recht. Ein Reiter
 * ohne Leserecht des Bereichs fehlt (nicht leer). Die Akte zeigt nur, was die Person ohnehin sehen darf (Entscheid 7).
 */
export function ProjectFile({
  initialProject,
  access,
  types,
  people,
  currency,
  session,
}: {
  initialProject: ProjectRead;
  access: ProjectAccess;
  types: ProjectTypeRead[];
  people: ProjectPersonRef[];
  currency: string;
  session: SessionInfo;
}) {
  const t = useTranslations("projects");
  const router = useRouter();
  const searchParams = useSearchParams();
  const showToast = useToast();
  const confirm = useConfirm();
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const [project, setProject] = useState(initialProject);
  const [overview, setOverview] = useState<ProjectOverview | null>(null);
  const [overviewFailed, setOverviewFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  const [editing, setEditing] = useState(false);
  const [closing, setClosing] = useState(false);

  const ended = ENDED.has(project.status);
  const archived = project.archived_at !== null;
  const editable = !ended && !archived;
  const type = types.find((row) => row.id === project.type?.id) ?? null;

  const loadOverview = useCallback(() => setRevision((value) => value + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    setOverviewFailed(false);
    browserApiFetch<ProjectOverview>(`/api/projects/${project.id}/overview`, { signal: controller.signal })
      .then((result) => setOverview(result ?? null))
      .catch((error: unknown) => {
        if ((error as { name?: string })?.name !== "AbortError") setOverviewFailed(true);
      });
    return () => controller.abort();
  }, [project.id, revision]);

  const tabs = useMemo<ProjectTab[]>(() => {
    const allowed = new Set(type?.tabs ?? ["overview", "todos", "events", "protocols", "files", "photos", "submissions", "time", "finances", "history"]);
    allowed.add("overview");
    allowed.add("history");
    return (["overview", "todos", "events", "protocols", "files", "photos", "submissions", "time", "finances", "history"] as ProjectTab[]).filter((tab) => {
      if (!allowed.has(tab)) return false;
      const kind = TAB_KIND[tab];
      if (kind) return overview ? overview.counts[kind] != null : false;
      if (tab === "time") return access.time;
      if (tab === "finances") return access.accounting || access.billingRead;
      return true;
    });
  }, [type, overview, access]);

  const requested = (searchParams?.get("tab") ?? "overview") as ProjectTab;
  const activeTab = tabs.includes(requested) ? requested : "overview";

  const openTab = useCallback((tab: ProjectTab) => {
    const params = new URLSearchParams(searchParams?.toString() ?? "");
    if (tab === "overview") params.delete("tab");
    else params.set("tab", tab);
    const query = params.toString();
    router.replace(`/projects/${project.id}${query ? `?${query}` : ""}` as Route, { scroll: false });
  }, [router, searchParams, project.id]);

  async function call(path: string, body: Record<string, unknown> | null, success: string) {
    try {
      const saved = await browserApiFetch<ProjectRead>(`/api/projects/${project.id}${path}`, {
        method: "POST", ...(body ? { body: JSON.stringify(body) } : {}),
      });
      if (saved) setProject(saved);
      showToast(success, "success");
      loadOverview();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "errors", t("errors.saveFailed")), "error");
    }
  }

  async function setStatus(status: ProjectOpenStatus) {
    try {
      const saved = await browserApiFetch<ProjectRead>(`/api/projects/${project.id}/status`, {
        method: "PUT", body: JSON.stringify({ status, lock_version: project.lock_version }),
      });
      if (saved) setProject(saved);
      showToast(t("file.statusChanged"), "success");
      loadOverview();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "errors", t("errors.saveFailed")), "error");
    }
  }

  async function reopen() {
    const reason = await requestReason({
      title: t("file.reopenTitle"), description: project.title, intro: t("file.reopenText"), confirmLabel: t("file.reopen"),
      help: t("file.reasonHelp"), placeholder: t("file.reopenPlaceholder"),
    });
    if (reason) await call("/reopen", { reason, lock_version: project.lock_version }, t("file.reopened"));
  }

  async function cancel() {
    const reason = await requestReason({
      title: t("file.cancelTitle"), description: project.title, intro: t("file.cancelText"), confirmLabel: t("file.cancelConfirm"),
      tone: "danger", help: t("file.reasonHelp"), label: t("file.cancelReason"), cancelLabel: t("file.back"),
    });
    if (reason) await call("/cancel", { reason, lock_version: project.lock_version }, t("file.cancelled"));
  }

  async function remove() {
    const ok = await confirm({ title: t("file.deleteTitle"), message: t("file.deleteText", { title: project.title }), confirmLabel: t("file.delete"), tone: "danger" });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/projects/${project.id}`, { method: "DELETE" });
      showToast(t("file.deleted"), "success");
      router.push("/projects" as Route);
    } catch (error) {
      showToast(apiErrorMessage(error, t, "errors", t("errors.saveFailed")), "error");
    }
  }

  const menu: ActionMenuItem[] = [];
  if (project.can_edit && editable) {
    for (const status of ["planned", "active", "paused"] as ProjectOpenStatus[]) {
      if (status !== project.status) menu.push({ label: t(`file.setStatus.${status}`), onClick: () => void setStatus(status) });
    }
    menu.push({ label: t("file.close"), onClick: () => setClosing(true), separatorBefore: true });
    menu.push({ label: t("file.cancelProject"), onClick: () => void cancel() });
  }
  if (project.can_manage && ended && !archived) menu.push({ label: t("file.archive"), onClick: () => void call("/archive", null, t("file.archived")), separatorBefore: true });
  if (project.can_manage && archived) menu.push({ label: t("file.restore"), onClick: () => void call("/restore", null, t("file.restored")) });
  if (project.can_manage) menu.push({ label: t("file.delete"), onClick: () => void remove(), danger: true, separatorBefore: true });

  const headLine = [
    formatDateRange(project.start_date, project.end_date),
    project.leader ? t("file.leaderLine", { name: project.leader.display_name }) : "",
  ].filter(Boolean).join(" · ");
  const trackTime = access.timeTrack && type?.time_enabled && editable ? (`/time?project=${encodeURIComponent(project.id)}` as Route) : null;

  const tabContent = (tab: ProjectTab) => {
    const kind = TAB_KIND[tab];
    if (kind) return <ProjectLinksTab projectId={project.id} kind={kind} editable={editable} onChanged={loadOverview} />;
    switch (tab) {
      case "overview":
        return overview
          ? <ProjectOverviewTab project={project} overview={overview} tabs={tabs} onOpenTab={openTab} currency={currency} />
          : <LoadState failed={overviewFailed} onRetry={loadOverview} />;
      case "time":
        return <ProjectTimePanel projectId={project.id} session={session} />;
      case "finances":
        return <ProjectFinanceTab project={project} access={access} currency={currency} />;
      case "history":
        return <ProjectHistoryTab projectId={project.id} revision={revision} />;
      default:
        return null;
    }
  };

  const tabItems: TabItem[] = tabs.map((tab) => {
    const kind = TAB_KIND[tab];
    const count = kind ? overview?.counts[kind] ?? null : null;
    return {
      id: tab,
      label: t(`file.tab.${tab}`),
      count: count || null,
      countTone: tab === "todos" && overview?.todos_overdue ? "danger" : undefined,
      content: tab === activeTab ? tabContent(tab) : null,
    };
  });

  return (
    <div className="grid project-file">
      <nav className="project-breadcrumb" aria-label={t("file.breadcrumb")}>
        <Link href={"/projects" as Route}>{access.eventView ? t("list.titleEvents") : t("list.title")}</Link>
      </nav>
      <header className="project-head">
        <div className="project-head-main">
          <div className="project-head-title">
            <h1 className="page-title">{project.title}</h1>
            <span className="muted num project-head-number">{projectNumber(project.number)}</span>
          </div>
          <div className="project-head-badges">
            {project.type ? <Badge variant="info">{projectTypeName(project.type, t)}</Badge> : null}
            <ProjectStatusBadge status={project.status} />
            {overview && overview.traffic_light.level !== "grey" ? <TrafficLightBadge level={overview.traffic_light.level} /> : null}
            {project.classification >= 1 ? <ClassificationBadge level={project.classification} /> : null}
            {archived ? <Badge variant="neutral">{t("file.archivedBadge")}</Badge> : null}
            {project.partner ? <Link href={`/partners/${project.partner.id}` as Route}>{project.partner.display_name}</Link> : null}
          </div>
          {headLine ? <p className="muted num project-head-line">{headLine}</p> : null}
        </div>
        <div className="project-head-actions">
          {project.can_edit && editable ? (
            <button type="button" className={trackTime ? "button-secondary" : "button-primary"} onClick={() => setEditing(true)} data-help-id="projects.edit">{t("file.edit")}</button>
          ) : null}
          {project.can_edit && ended && !archived ? (
            <button type="button" className="button-secondary" onClick={() => void reopen()}>{t("file.reopen")}</button>
          ) : null}
          {trackTime ? (
            <Link className="button-primary projects-foot-dup" href={trackTime} data-help-id="projects.track_time">{t("file.trackTime")}</Link>
          ) : null}
          {menu.length ? <ActionMenu items={menu} ariaLabel={t("file.more")} data-help-id="projects.more" /> : null}
        </div>
      </header>

      {ended && project.closed_at ? (
        <StatusBanner
          tone="info"
          message={t(project.status === "cancelled" ? "file.cancelledBanner" : "file.closedBanner", {
            date: formatTimestampDate(project.closed_at),
            name: project.closed_by?.display_name ?? "",
            hasName: project.closed_by ? "yes" : "no",
          })}
        />
      ) : null}
      {archived ? <StatusBanner tone="info" message={t("file.archivedBanner")} /> : null}

      <Tabs tabs={tabItems} activeId={activeTab} onChange={(id) => openTab(id as ProjectTab)} />

      {editing ? (
        <ProjectDialog
          access={access}
          types={types}
          people={people}
          project={project}
          onClose={() => setEditing(false)}
          onSaved={(saved) => {
            setEditing(false);
            setProject(saved);
            loadOverview();
          }}
        />
      ) : null}
      {closing ? (
        <ProjectCloseDialog
          project={project}
          currency={currency}
          onClose={() => setClosing(false)}
          onOpenTab={openTab}
          onClosed={(saved) => {
            setClosing(false);
            setProject(saved);
            loadOverview();
          }}
        />
      ) : null}
      {reasonDialog}
      {trackTime && !TAB_KIND[activeTab] ? (
        <div className="projects-mobile-foot">
          <Link className="button-primary" href={trackTime}>{t("file.trackTime")}</Link>
        </div>
      ) : null}
    </div>
  );
}
