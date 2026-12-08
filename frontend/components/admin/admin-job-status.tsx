"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Route } from "next";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { Badge, BadgeVariant } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal } from "@/components/ui/modal";
import { Pagination } from "@/components/ui/pagination";
import { SearchInput } from "@/components/ui/search-input";
import { StatTile } from "@/components/ui/stat-tile";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import { formatDateTime } from "@/lib/utils/format";
import { JobCategory, JobRunPage, JobState, JobStatusEntry, JobStatusOverview } from "@/types/api";

type Props = {
  initialOverview: JobStatusOverview;
  /** «Jetzt ausführen» nur für Owner (Backend: require_step_up("job-run")) */
  canRun?: boolean;
};

type TFunc = ReturnType<typeof useTranslations>;

// Jobs laufen im Minuten- bis Tagestakt - 30 s reicht, damit ein Fehler ohne Neuladen auftaucht.
const POLL_INTERVAL_MS = 30_000;
const RUNS_PAGE_SIZE = 20;

// Reihenfolge der Kategorien (Filter, Sortierung); "other" sammelt meldende, aber nicht registrierte Jobs.
const CATEGORY_ORDER: (JobCategory | "other")[] = ["virus_scan", "photo_analysis", "uploads", "documents", "storage", "backup", "cleanup", "maintenance", "other"];
const STATE_ORDER: JobState[] = ["failing", "overdue", "never_run", "running", "ok"];
const PROBLEM_STATES: JobState[] = ["failing", "overdue"];

type JobFilter = "all" | "problems" | JobCategory | "other";

const STATE_VARIANTS: Record<JobState, BadgeVariant> = {
  ok: "success",
  running: "info",
  failing: "danger",
  overdue: "warning",
  never_run: "neutral",
};

function formatInterval(seconds: number | null, t: TFunc): string {
  if (seconds === null) return t("interval.onDemand");
  if (seconds < 60) return t("interval.seconds", { count: seconds });
  if (seconds < 3600) return t("interval.minutes", { count: Math.round(seconds / 60) });
  if (seconds < 86400) return t("interval.hours", { count: Math.round(seconds / 3600) });
  return t("interval.days", { count: Math.round(seconds / 86400) });
}

function formatDuration(ms: number | null): string {
  if (ms === null) return "—";
  if (ms < 1000) return `${ms} ms`; // i18n-ok: Masseinheit
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return `${seconds} s`; // i18n-ok: Masseinheit
  return `${Math.floor(seconds / 60)} min ${seconds % 60} s`; // i18n-ok: Masseinheit
}

function jobTitle(job: JobStatusEntry, t: TFunc): string {
  // Registrierte Jobs haben feste Namen aus job_registry.py und darum einen Katalogeintrag unter
  // admin.jobs.jobNames - neue Jobs dort immer zusammen mit den Übersetzungen anlegen.
  return job.registered ? t(`jobNames.${job.name}.title`) : job.name;
}

function jobDescription(job: JobStatusEntry, t: TFunc): string | null {
  return job.registered ? t(`jobNames.${job.name}.description`) : null;
}

/** Zeitpunkt des letzten Lebenszeichens: Lauf oder (beim Worker) Heartbeat. */
function lastActivity(job: JobStatusEntry): string | null {
  const candidates = [job.last_finished_at, job.last_heartbeat_at].filter((value): value is string => value !== null);
  if (candidates.length === 0) return null;
  return candidates.reduce((latest, value) => (new Date(value) > new Date(latest) ? value : latest));
}

function isJobFilter(value: string | null): value is JobFilter {
  return value === "problems" || (value !== null && (CATEGORY_ORDER as string[]).includes(value));
}

export function AdminJobStatus({ initialOverview, canRun = false }: Props) {
  const t = useTranslations("admin.jobs");
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [overview, setOverview] = useState(initialOverview);
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const loadingRef = useRef(false);
  // Filter steht in der URL (nur Codes): teilbar, Zurück-Taste, Sprung aus der Übersicht.
  const requestedFilter = searchParams.get("filter");
  const filter: JobFilter = isJobFilter(requestedFilter) ? requestedFilter : "all";

  useEffect(() => {
    let cancelled = false;

    async function load() {
      if (loadingRef.current) return;
      loadingRef.current = true;
      try {
        const result = await browserApiFetch<JobStatusOverview>("/api/admin/jobs");
        if (!cancelled) setOverview(result);
      } catch {
        // Letzten Stand weiter zeigen statt die Ansicht bei einem kurzen Fehler zu leeren.
      } finally {
        loadingRef.current = false;
      }
    }

    const interval = setInterval(() => void load(), POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);

  const selectFilter = useCallback(
    (value: JobFilter) => {
      const params = new URLSearchParams(searchParams.toString());
      if (value === "all") params.delete("filter");
      else params.set("filter", value);
      const query = params.toString();
      router.replace((query ? `${pathname}?${query}` : pathname) as Route, { scroll: false });
    },
    [pathname, router, searchParams],
  );

  const categoryOf = (job: JobStatusEntry): JobCategory | "other" => job.category ?? "other";
  const countOf = (state: JobState) => overview.items.filter((job) => job.state === state).length;
  const problems = overview.items.filter((job) => PROBLEM_STATES.includes(job.state));
  const firstOverdue = overview.items.find((job) => job.state === "overdue");
  const worstFailing = overview.items
    .filter((job) => job.state === "failing")
    .sort((left, right) => right.consecutive_failures - left.consecutive_failures)[0];
  const categories = CATEGORY_ORDER.filter((category) => overview.items.some((job) => categoryOf(job) === category));

  // Fester Katalog (rund 50 Jobs): Suche und Filter im Browser, Sortierung Probleme zuerst.
  const needle = search.trim().toLocaleLowerCase();
  const visibleJobs = useMemo(
    () =>
      overview.items
        .filter((job) => (filter === "all" ? true : filter === "problems" ? PROBLEM_STATES.includes(job.state) : (job.category ?? "other") === filter))
        .filter((job) => {
          if (!needle) return true;
          const haystack = `${jobTitle(job, t)} ${jobDescription(job, t) ?? ""} ${job.name}`.toLocaleLowerCase();
          return haystack.includes(needle);
        })
        .sort((left, right) => {
          const byState = STATE_ORDER.indexOf(left.state) - STATE_ORDER.indexOf(right.state);
          if (byState !== 0) return byState;
          const byCategory = CATEGORY_ORDER.indexOf(left.category ?? "other") - CATEGORY_ORDER.indexOf(right.category ?? "other");
          return byCategory !== 0 ? byCategory : jobTitle(left, t).localeCompare(jobTitle(right, t));
        }),
    [overview.items, filter, needle, t],
  );
  const selectedJob = overview.items.find((job) => job.name === selectedName) ?? null;

  return (
    <div className="grid">
      <DataToolbar title={t("title")} description={t("description")} />

      <section className="admin-kpi-row" aria-label={t("kpis.title")}>
        <StatTile label={t("kpis.total")} value={overview.items.length} />
        <StatTile label={t("state.ok")} value={countOf("ok") + countOf("running")} hint={countOf("running") > 0 ? t("kpis.running", { count: countOf("running") }) : undefined} />
        <StatTile label={t("state.overdue")} value={countOf("overdue")} hint={firstOverdue ? jobTitle(firstOverdue, t) : undefined} />
        <StatTile
          label={t("state.failing")}
          value={countOf("failing")}
          hint={worstFailing && worstFailing.consecutive_failures > 1 ? t("consecutiveFailures", { count: worstFailing.consecutive_failures }) : undefined}
        />
      </section>

      <div className="list-filter-row">
        <FilterTabs<JobFilter>
          variant="chips"
          value={filter}
          onChange={selectFilter}
          options={[
            { value: "all", label: t("filter.all"), count: overview.items.length },
            { value: "problems", label: t("filter.problems"), count: problems.length },
            ...categories.map((category) => ({ value: category as JobFilter, label: t(`category.${category}`) })),
          ]}
        />
        <div className="list-filter-search">
          <SearchInput value={search} onChange={setSearch} placeholder={t("searchPlaceholder")} clearLabel={t("searchClear")} />
        </div>
      </div>

      <DataTable density="compact"
        columns={[t("columns.job"), t("columns.service"), t("columns.interval"), { key: "lastActivity", label: t("columns.lastActivity"), numeric: true }, { key: "duration", label: t("columns.duration"), numeric: true }, t("columns.state"), ""]}
        emptyMessage={overview.items.length === 0 ? t("empty") : t("emptyFiltered")}
        footer={overview.items.length > 0 ? <span className="muted">{t("footer", { shown: visibleJobs.length, total: overview.items.length })}</span> : undefined}
      >
        {visibleJobs.map((job) => (
          <JobRow key={job.name} job={job} onSelect={() => setSelectedName(job.name)} />
        ))}
      </DataTable>

      {selectedJob && (
        <JobDetailModal
          job={selectedJob}
          canRun={canRun}
          onClose={() => setSelectedName(null)}
          onRequested={async () => {
            try {
              setOverview(await browserApiFetch<JobStatusOverview>("/api/admin/jobs"));
            } catch {
              // nächster Abruf im Takt
            }
          }}
        />
      )}
    </div>
  );
}

function JobRow({ job, onSelect }: { job: JobStatusEntry; onSelect: () => void }) {
  const t = useTranslations("admin.jobs");
  const locale = useLocale();
  const activity = lastActivity(job);
  const description = jobDescription(job, t);
  const title = jobTitle(job, t);
  return (
    <tr className="table-row-clickable" onClick={onSelect} /* a11y-ok: Maus-Abkürzung, Tastatur über table-row-link (Name) */>
      <td>
        {/* Tastatur: Name als Knopf, die Zeile bleibt für die Maus klickbar */}
        <button type="button" className="table-row-link admin-job-name" onClick={(event) => { event.stopPropagation(); onSelect(); }}>
          {title}
        </button>
        {description && <div className="muted admin-job-description">{description}</div>}
        <div className="muted admin-cell-sub">{t(`category.${job.category ?? "other"}`)}</div>
        {!job.registered && <Badge variant="neutral">{t("unregistered")}</Badge>}
        {job.trigger_pending_since && <Badge variant="info">{t("run.pending")}</Badge>}
      </td>
      <td className="muted">{job.service ? t(`service.${job.service}`) : "—"}</td>
      <td className="muted">{job.registered ? formatInterval(job.interval_seconds, t) : "—"}</td>
      <td className="muted num">{activity ? formatDateTime(activity, locale) : "—"}</td>
      <td className="muted admin-cell-number num">{formatDuration(job.last_duration_ms)}</td>
      <td>
        <Badge variant={STATE_VARIANTS[job.state]} dot>{t(`state.${job.state}`)}</Badge>
        {job.consecutive_failures > 1 && (
          <div className="muted admin-job-description">{t("consecutiveFailures", { count: job.consecutive_failures })}</div>
        )}
      </td>
      <td onClick={(event) => event.stopPropagation()}>
        <button type="button" className="button-secondary" aria-label={t("historyFor", { name: title })} onClick={onSelect}>
          {t("historyButton")}
        </button>
      </td>
    </tr>
  );
}

function JobDetailModal({ job, canRun, onClose, onRequested }: { job: JobStatusEntry; canRun: boolean; onClose: () => void; onRequested: () => Promise<void> }) {
  const t = useTranslations("admin.jobs");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [running, setRunning] = useState(false);

  // Handaktion (1.10): legt nur eine Anforderung ab; der Job läuft im eigenen Dienst innert Sekunden.
  async function runNow() {
    const ok = await confirm({ title: t("run.confirmTitle"), message: t("run.confirm", { name: jobTitle(job, t) }), confirmLabel: t("run.button") });
    if (!ok) return;
    setRunning(true);
    try {
      await stepUpFetch("job-run", `/api/admin/jobs/${encodeURIComponent(job.name)}/run`, { method: "POST" });
      showToast(t("run.requested"), "success");
      await onRequested();
    } catch (error) {
      const code = apiErrorCode(error);
      showToast(code === "already_requested" ? t("run.alreadyRequested") : error instanceof Error ? error.message : t("run.failed"), "error");
    } finally {
      setRunning(false);
    }
  }
  const [runs, setRuns] = useState<JobRunPage | null>(null);
  const [offset, setOffset] = useState(0);
  const [expandedRunId, setExpandedRunId] = useState<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    const params = new URLSearchParams({ limit: String(RUNS_PAGE_SIZE), offset: String(offset) });
    browserApiFetch<JobRunPage>(`/api/admin/jobs/${encodeURIComponent(job.name)}/runs?${params.toString()}`)
      .then((result) => {
        if (!cancelled) setRuns(result);
      })
      .catch(() => {
        if (!cancelled) setRuns({ items: [], total: 0 });
      });
    return () => {
      cancelled = true;
    };
  }, [job.name, offset]);

  const dateOrDash = (value: string | null) => (value ? formatDateTime(value, locale) : "—");
  const description = jobDescription(job, t);

  return (
    <Modal open title={jobTitle(job, t)} description={description ?? undefined} onClose={onClose} size="wide">
      <div className="grid">
        <dl className="admin-job-details">
          <dt>{t("details.state")}</dt>
          <dd>
            <Badge variant={STATE_VARIANTS[job.state]}>{t(`state.${job.state}`)}</Badge>
          </dd>
          <dt>{t("details.interval")}</dt>
          <dd>{job.registered ? formatInterval(job.interval_seconds, t) : "—"}</dd>
          <dt>{t("details.maxSilence")}</dt>
          <dd>{job.max_silence_seconds !== null ? formatInterval(job.max_silence_seconds, t) : "—"}</dd>
          <dt>{t("details.lastSuccess")}</dt>
          <dd>{dateOrDash(job.last_success_at)}</dd>
          <dt>{t("details.lastFailure")}</dt>
          <dd>{dateOrDash(job.last_failure_at)}</dd>
          {job.kind === "worker" && (
            <>
              <dt>{t("details.lastHeartbeat")}</dt>
              <dd>{dateOrDash(job.last_heartbeat_at)}</dd>
            </>
          )}
          <dt>{t("details.runs")}</dt>
          <dd>{t("details.runCounts", { runs: job.run_count, failures: job.failure_count })}</dd>
        </dl>

        {canRun && job.manual ? (
          <div className="admin-job-run">
            <button type="button" className="button-secondary" disabled={running || Boolean(job.trigger_pending_since)} onClick={() => void runNow()}>
              {job.trigger_pending_since ? t("run.pending") : t("run.button")}
            </button>
            <span className="muted">{t("run.hint")}</span>
          </div>
        ) : null}

        {job.last_error && (
          <div className="grid admin-job-error-block">
            <span className="field-label">{t("details.lastError")}</span>
            <pre className="admin-job-error">{job.last_error}</pre>
          </div>
        )}

        <DataToolbar title={t("history.title")} description={t("history.description")} />
        <DataTable density="compact"
          columns={[{ key: "finished", label: t("history.columns.finished"), numeric: true }, { key: "duration", label: t("history.columns.duration"), numeric: true }, t("history.columns.result")]}
          emptyMessage={runs === null ? t("loading") : t("history.empty")}
        >
          {(runs?.items ?? []).map((run) => (
            <RunRows
              key={run.id}
              run={run}
              expanded={expandedRunId === run.id}
              onToggle={() => setExpandedRunId(expandedRunId === run.id ? null : run.id)}
            />
          ))}
        </DataTable>
        <Pagination offset={offset} limit={RUNS_PAGE_SIZE} total={runs?.total ?? 0} onOffsetChange={setOffset} />
      </div>
    </Modal>
  );
}

function RunRows({ run, expanded, onToggle }: { run: JobRunPage["items"][number]; expanded: boolean; onToggle: () => void }) {
  const t = useTranslations("admin.jobs");
  const locale = useLocale();
  const clickable = run.error !== null;
  return (
    <>
      <tr className={clickable ? "table-row-clickable" : undefined} onClick={clickable ? onToggle : undefined} /* a11y-ok: Maus-Abkürzung, Tastatur über table-row-link (Zeitpunkt) */>
        <td className="muted num">
          {clickable ? (
            // Tastatur: Aufklappen über den Zeitpunkt-Knopf, Zeile bleibt klickbar
            <button type="button" className="table-row-link table-row-toggle" aria-expanded={expanded} onClick={(event) => { event.stopPropagation(); onToggle(); }}>
              {formatDateTime(run.finished_at, locale)}
            </button>
          ) : (
            formatDateTime(run.finished_at, locale)
          )}
        </td>
        <td className="muted num">{formatDuration(run.duration_ms)}</td>
        <td>
          <Badge variant={run.status === "success" ? "success" : "danger"}>{t(`history.status.${run.status}`)}</Badge>
        </td>
      </tr>
      {expanded && run.error && (
        <tr>
          <td colSpan={3}>
            <pre className="admin-job-error">{run.error}</pre>
          </td>
        </tr>
      )}
    </>
  );
}
