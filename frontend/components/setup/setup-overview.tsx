"use client";

import Link from "next/link";
import type { Route } from "next";
import { useMemo, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { SetupProgressRing } from "@/components/setup/setup-progress-ring";
import { SetupTeamPanel } from "@/components/setup/setup-team";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { SETUP_STEP_PAGES, SETUP_WIZARD_HREF, isOpenStatus, setupErrorCode, setupStepHref } from "@/lib/setup/setup-links";
import { useSetupState } from "@/lib/setup/use-setup";
import { setupStepDescKey } from "@/components/setup/setup-flow";
import { useFinesEnabled } from "@/lib/fines";
import { formatDate } from "@/lib/utils/format";
import type { SetupGroup, SetupMode, SetupState, SetupStep, SetupStepStatus } from "@/types/api";

export type SetupFilter = "all" | "open" | "done" | "not_needed";

const GROUP_ORDER: SetupGroup[] = ["org", "people", "meet", "files", "modules", "safe", "me"];
const KNOWN_ERRORS = new Set(["dpa_required", "not_needed_not_allowed", "derived_only", "skip_not_allowed"]);

const STATUS_BADGE: Record<SetupStepStatus, BadgeVariant> = {
  done: "success",
  skipped: "warning",
  open: "info",
  not_needed: "neutral",
};

export function matchesSetupFilter(step: SetupStep, filter: SetupFilter): boolean {
  if (filter === "all") return true;
  if (filter === "open") return isOpenStatus(step.status);
  return step.status === filter;
}

type Props = {
  /** Server-Vorladung (GET /api/setup); ohne lädt die Seite selbst. */
  initialState?: SetupState | null;
  /** Nur persönliche Schritte (Mein Profil › Einrichtung), ohne eigenen Seitenkopf. */
  personal?: boolean;
  /** Team-Ansicht zeigen (settings.manage + access.manage, nur Benutzerführung). */
  showTeam?: boolean;
  /** In einen fremden Rahmen eingebettet (Mobil «Mehr › Einrichtung»): ohne Seitenkopf. */
  embedded?: boolean;
};

/**
 * Einstellungen › Einrichtung (Plan §4, Design «hocX Einrichtung abschliessen»): Filter, je Gruppe
 * eine Tabelle mit Stand und Aktionen («Nicht nötig» mit Rückfrage, «Jetzt erledigen», «Doch
 * erledigen»), «Diesen Bereich ausblenden» und darunter das Team.
 */
export function SetupOverview({ initialState = null, personal = false, showTeam = false, embedded = false }: Props) {
  const t = useTranslations("setupOverview.page");
  const tSetup = useTranslations("setup");
  // Bussen-System aus (1.15): Kurzbeschreibungen ohne Bussen
  const showsFines = useFinesEnabled();
  const confirm = useConfirm();
  const showToast = useToast();
  const { state, setState, failed, reload } = useSetupState(initialState);
  const [filter, setFilter] = useState<SetupFilter>("all");
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const steps = useMemo(
    () => (state?.steps ?? []).filter((step) => !personal || step.scope === "person"),
    [state, personal],
  );
  const counted = steps.filter((step) => step.feature_state !== "locked");
  const locked = steps.filter((step) => step.feature_state === "locked");

  if (!state) {
    return failed ? <StatusBanner tone="error" message={t("loadFailed")} /> : null;
  }

  const mode = state.mode;
  const done = counted.filter((step) => step.status === "done" || step.status === "not_needed").length;
  const total = counted.length;
  const counts: Record<SetupFilter, number> = {
    all: total,
    open: counted.filter((step) => isOpenStatus(step.status)).length,
    done: counted.filter((step) => step.status === "done").length,
    not_needed: counted.filter((step) => step.status === "not_needed").length,
  };

  function errorText(error: unknown): string {
    const code = setupErrorCode(error);
    return code && KNOWN_ERRORS.has(code) ? t(`errors.${code}`) : t("errors.generic");
  }

  async function setStatus(step: SetupStep, status: SetupStepStatus, message: string) {
    setBusyKey(step.key);
    try {
      await browserApiFetch(`/api/setup/steps/${step.key}`, { method: "PUT", body: JSON.stringify({ status }) });
      await reload();
      showToast(message, "success");
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusyKey(null);
    }
  }

  async function markNotNeeded(step: SetupStep) {
    const name = tSetup(`steps.${step.key}.title`);
    const ok = await confirm({ title: t("notNeededTitle", { step: name }), message: t("notNeededMessage"), confirmLabel: t("markNotNeeded") });
    if (ok) await setStatus(step, "not_needed", t("markedNotNeeded", { step: name }));
  }

  async function changeMode(next: SetupMode) {
    if (next === "off") {
      const ok = await confirm({ title: t("hideAreaTitle"), message: t("hideAreaMessage"), confirmLabel: t("hideArea") });
      if (!ok) return;
    }
    try {
      const result = await browserApiFetch<{ mode: SetupMode }>("/api/setup/mode", { method: "PUT", body: JSON.stringify({ mode: next }) });
      setState((current) => (current ? { ...current, mode: result.mode } : current));
      showToast(next === "off" ? t("areaHidden") : t("areaShown"), "success");
    } catch (error) {
      showToast(errorText(error), "error");
    }
  }

  function stateLine(step: SetupStep): string | null {
    if (step.source === "manual" && step.set_at) {
      const date = formatDate(step.set_at);
      return step.set_by ? t("setBy", { name: step.set_by, date }) : t("setAt", { date });
    }
    if (step.source === "derived" && step.detail && typeof step.detail.count === "number" && step.detail.count > 0) {
      return t("detailCount", { count: step.detail.count });
    }
    return step.source ? t(`source.${step.source}`) : null;
  }

  function actions(step: SetupStep): ReactNode {
    const title = tSetup(`steps.${step.key}.title`);
    const busy = busyKey === step.key;
    if (step.status === "not_needed") {
      return step.permitted ? (
        <button
          type="button"
          className="button-secondary"
          disabled={busy}
          aria-label={`${t("reopen")}: ${title}`}
          onClick={() => void setStatus(step, "open", t("reopened", { step: title }))}
        >
          {t("reopen")}
        </button>
      ) : null;
    }
    if (step.status === "done") {
      return (
        <Link href={SETUP_STEP_PAGES[step.key] as Route} className="button-secondary" aria-label={`${t("view")}: ${title}`}>
          {t("view")}
        </Link>
      );
    }
    if (!step.permitted) return null;
    return (
      <>
        {step.can_mark_not_needed ? (
          <button
            type="button"
            className="button-ghost"
            disabled={busy}
            aria-label={`${t("markNotNeeded")}: ${title}`}
            onClick={() => void markNotNeeded(step)}
          >
            {t("markNotNeeded")}
          </button>
        ) : null}
        <Link href={setupStepHref(step.key, mode) as Route} className="button-secondary" aria-label={`${t("doNow")}: ${title}`}>
          {t("doNow")}
        </Link>
      </>
    );
  }

  function stepRow(step: SetupStep, withActions: boolean) {
    const line = stateLine(step);
    return (
      <tr key={step.key} data-step={step.key}>
        <td>
          <div className="setup-overview-step">
            <span className="setup-overview-step-title">
              {tSetup(`steps.${step.key}.title`)}
              {step.feature_state === "new" ? <Badge variant="info">{tSetup("featureState.new")}</Badge> : null}
              {step.key === "avv" && isOpenStatus(step.status) ? <Badge variant="warning">{t("important")}</Badge> : null}
              {step.required && isOpenStatus(step.status) ? <Badge variant="warning">{t("required")}</Badge> : null}
              {step.blocked && isOpenStatus(step.status) ? <Badge variant="neutral">{t("blocked")}</Badge> : null}
              {!step.permitted && withActions && isOpenStatus(step.status) ? <Badge variant="neutral">{t("needsPermission")}</Badge> : null}
            </span>
            <span className="setup-overview-step-desc">{tSetup(setupStepDescKey(step.key, showsFines))}</span>
          </div>
        </td>
        <td>
          <div className="setup-overview-state">
            {withActions ? (
              <Badge variant={STATUS_BADGE[step.status]} dot>
                {tSetup(`status.${step.status}`)}
              </Badge>
            ) : (
              <Badge variant="neutral">{tSetup("featureState.locked")}</Badge>
            )}
            {withActions && line ? <span className="setup-overview-state-sub">{line}</span> : null}
          </div>
        </td>
        <td>
          <div className="setup-overview-actions">{withActions ? actions(step) : null}</div>
        </td>
      </tr>
    );
  }

  const columns = [
    { key: "step", label: t("colStep") },
    { key: "state", label: t("colState") },
    { key: "actions", label: t("colActions") },
  ];

  const groups = GROUP_ORDER.map((group) => ({
    group,
    all: counted.filter((step) => step.group === group),
  })).filter((entry) => entry.all.length > 0);
  const visibleGroups = groups
    .map((entry) => ({ ...entry, rows: entry.all.filter((step) => matchesSetupFilter(step, filter)) }))
    .filter((entry) => entry.rows.length > 0);

  const filterOptions = (["all", "open", "done", "not_needed"] as const).map((value) => ({
    value,
    label: t(`filter.${value}`),
    count: counts[value],
  }));

  const body = (
    <>
      {mode === "off" && state.can_manage && !personal ? (
        <div className="setup-overview-callout">
          <StatusBanner tone="info" message={t("hiddenNotice")} />
          <button type="button" className="button-secondary" onClick={() => void changeMode("card")}>
            {t("showArea")}
          </button>
        </div>
      ) : null}
      {counts.open === 0 && total > 0 ? (
        <div className="setup-overview-done" role="status">
          <strong>{t("allDoneTitle")}</strong>
          <span className="muted">{t("allDoneText")}</span>
        </div>
      ) : null}

      <div className="list-filter-row" role="group" aria-label={t("filterLabel")}>
        <FilterTabs options={filterOptions} value={filter} onChange={setFilter} />
      </div>

      {visibleGroups.length === 0 ? <p className="muted">{t("empty")}</p> : null}
      {visibleGroups.map(({ group, all, rows }) => (
        <section key={group} className="setup-overview-group" aria-labelledby={`setup-group-${group}`}>
          <div className="setup-overview-group-head">
            <h2 id={`setup-group-${group}`} className="setup-overview-group-title">{tSetup(`groups.${group}.title`)}</h2>
            <span className="muted">
              {t("groupCount", { done: all.filter((step) => !isOpenStatus(step.status)).length, total: all.length })}
            </span>
          </div>
          <DataTable columns={columns} className="setup-overview-table">
            {rows.map((step) => stepRow(step, true))}
          </DataTable>
        </section>
      ))}

      {locked.length > 0 && filter === "all" ? (
        <section className="setup-overview-group" aria-labelledby="setup-group-locked">
          <DataToolbar title={t("locked")} description={t("lockedHint")} />
          <DataTable columns={columns} className="setup-overview-table">
            {locked.map((step) => stepRow(step, false))}
          </DataTable>
        </section>
      ) : null}

      {showTeam && !personal ? <SetupTeamPanel /> : null}
    </>
  );

  const headerActions = (
    <>
      {state.can_manage && !personal && mode !== "off" ? (
        <button type="button" className="button-ghost" onClick={() => void changeMode("off")}>
          {t("hideArea")}
        </button>
      ) : null}
      {mode === "wizard" ? (
        <Link href={SETUP_WIZARD_HREF as Route} className="button-primary">
          {t("openWizard")}
        </Link>
      ) : null}
    </>
  );

  if (personal || embedded) {
    return (
      <div className={`setup-overview${personal ? " setup-overview-personal" : ""}`}>
        {embedded ? <div className="setup-overview-header-actions">{headerActions}</div> : null}
        {body}
      </div>
    );
  }

  return (
    <section className="panel setup-overview">
      <div className="page-header">
        <div className="setup-overview-header">
          <SetupProgressRing done={done} total={total} label={tSetup("progressLabel", { done, total })} />
          <div>
            <h1 className="page-title">{t("title")}</h1>
            <p className="muted">{state.can_manage ? t("description") : t("descriptionPersonal")}</p>
          </div>
        </div>
        <div className="setup-overview-header-actions">{headerActions}</div>
      </div>
      {body}
    </section>
  );
}
