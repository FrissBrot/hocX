"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Pagination } from "@/components/ui/pagination";
import { PillMenu } from "@/components/ui/pill-menu";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SearchInput } from "@/components/ui/search-input";
import { StatTile, type StatTileDelta } from "@/components/ui/stat-tile";
import { TenantPicker } from "@/components/admin/tenant-picker";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatInteger } from "@/lib/utils/format";
import { ErrorGroupStatus, SystemErrorLogEntry, SystemErrorLogFilterOptions, SystemErrorLogGroup, SystemErrorLogPage, SystemErrorLogSummary } from "@/types/api";

type Props = {
  initialPage: SystemErrorLogPage;
  initialFilterOptions: SystemErrorLogFilterOptions;
  /** Status von Fehlergruppen setzen: nur Owner (Backend require_admin_write) */
  canWrite?: boolean;
};

type GroupStatusFilter = "all" | ErrorGroupStatus;
const GROUP_STATUS_VARIANT: Record<ErrorGroupStatus, "danger" | "success" | "neutral"> = { open: "danger", resolved: "success", ignored: "neutral" };

const PAGE_SIZE = 50;

const SOURCE_LABELS: Record<string, string> = {
  backend: "hocX",
  "abgabebox-backend": "Abgabebox",
};

type TFunc = ReturnType<typeof useTranslations>;

/** Vergleich mit den 24 Stunden davor; weniger Fehler ist gut. Ohne Vorwert kein Vergleich. */
function errorDelta(summary: SystemErrorLogSummary, t: TFunc): StatTileDelta | null {
  if (summary.previous_24h === 0) return null;
  const percent = Math.round(((summary.last_24h - summary.previous_24h) / summary.previous_24h) * 100);
  if (percent === 0) return { text: t("kpis.deltaFlat"), direction: "flat", tone: "neutral" };
  return {
    text: t(percent > 0 ? "kpis.deltaUp" : "kpis.deltaDown", { percent: Math.abs(percent) }),
    direction: percent > 0 ? "up" : "down",
    tone: percent > 0 ? "bad" : "good",
  };
}

export function AdminErrorLog({ initialPage, initialFilterOptions, canWrite = false }: Props) {
  const t = useTranslations("admin.errorLog");
  const [page, setPage] = useState(initialPage);
  const [filterOptions] = useState(initialFilterOptions);
  const [tenantId, setTenantId] = useState<string>("");
  const [errorType, setErrorType] = useState<string>("");
  const [source, setSource] = useState<string>("");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [dateFrom, setDateFrom] = useState<string>("");
  const [dateTo, setDateTo] = useState<string>("");
  const [view, setView] = useState<"entries" | "grouped">("entries");
  const [groups, setGroups] = useState<SystemErrorLogGroup[] | null>(null);
  // Gruppen je Route tragen den Bearbeitungsstand (offen/erledigt/ignoriert, 1.10) - darum Standard
  const [groupBy, setGroupBy] = useState<"type" | "route">("route");
  const [groupStatus, setGroupStatus] = useState<GroupStatusFilter>("open");
  const [groupsReload, setGroupsReload] = useState(0);
  const [groupsFailed, setGroupsFailed] = useState(false);
  const showToast = useToast();
  const [summary, setSummary] = useState<SystemErrorLogSummary | null>(null);
  // Suche in Typ, Meldung und Pfad: nur im Seitenzustand (nie in der Adresse), verzögert abgeschickt.
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const locale = useLocale();

  useEffect(() => {
    const timer = setTimeout(() => {
      setQuery(search.trim());
      setOffset(0);
      setExpandedId(null);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  // Kennzahlen der letzten 24 Stunden: unabhängig von Filtern, einmal beim Öffnen.
  useEffect(() => {
    let cancelled = false;
    browserApiFetch<SystemErrorLogSummary>("/api/admin/error-logs/summary")
      .then((result) => {
        if (!cancelled) setSummary(result);
      })
      .catch(() => {
        // ohne Kennzahlen bleibt die Seite benutzbar
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (view !== "grouped") return;
    let cancelled = false;
    setGroupsFailed(false);
    const params = new URLSearchParams();
    if (tenantId) params.set("tenant_id", tenantId);
    if (source) params.set("source", source);
    if (dateFrom) params.set("from", dateFrom);
    if (dateTo) params.set("to", dateTo);
    if (query) params.set("q", query);
    if (groupBy === "route") params.set("group_by", "route");
    if (groupStatus !== "all") params.set("status", groupStatus);
    browserApiFetch<SystemErrorLogGroup[]>(`/api/admin/error-logs/groups?${params.toString()}`)
      .then((result) => {
        if (cancelled) return;
        setGroups(result);
        setGroupsFailed(false);
      })
      .catch(() => {
        // vorherige Gruppen stehen lassen, wie bei der Liste; ohne Gruppen Fehler statt «Wird geladen …»
        if (!cancelled) setGroupsFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [view, tenantId, source, dateFrom, dateTo, query, groupBy, groupStatus, groupsReload]);

  async function changeGroupStatus(group: SystemErrorLogGroup, status: ErrorGroupStatus) {
    if (!group.fingerprint || group.status === status) return;
    try {
      await browserApiFetch(`/api/admin/error-logs/groups/${encodeURIComponent(group.fingerprint)}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      showToast(t(`groupStatus.changed.${status}`), "success");
      setGroupsReload((value) => value + 1);
      // Kennzahl «Gruppen offen» nachführen
      browserApiFetch<SystemErrorLogSummary>("/api/admin/error-logs/summary").then(setSummary).catch(() => undefined);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("groupStatus.failed"), "error");
    }
  }

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      try {
        const params = new URLSearchParams();
        if (tenantId) params.set("tenant_id", tenantId);
        if (errorType) params.set("error_type", errorType);
        if (source) params.set("source", source);
        if (dateFrom) params.set("from", dateFrom);
        if (dateTo) params.set("to", dateTo);
        if (query) params.set("q", query);
        params.set("limit", String(PAGE_SIZE));
        params.set("offset", String(offset));
        const result = await browserApiFetch<SystemErrorLogPage>(`/api/admin/error-logs?${params.toString()}`);
        if (!cancelled) setPage(result);
      } catch {
        // keep showing the previous page rather than blanking the table on a transient error
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [tenantId, errorType, source, dateFrom, dateTo, query, offset]);

  function resetAndSet(setter: (value: string) => void) {
    return (value: string) => {
      setter(value);
      setOffset(0);
      setExpandedId(null);
    };
  }

  return (
    <div className="grid">
      <DataToolbar
        title={t("title")}
        description={t("description")}
      />

      {summary ? (
        <section className="admin-kpi-row" aria-label={t("kpis.title")}>
          <StatTile label={t("kpis.last24h")} value={formatInteger(summary.last_24h, locale)} delta={errorDelta(summary, t)} />
          <StatTile label={t("kpis.tenants24h")} value={formatInteger(summary.tenants_24h, locale)} />
          <StatTile label={t("kpis.openGroups")} value={formatInteger(summary.open_groups ?? 0, locale)} hint={t("kpis.openGroupsHint")} />
          <StatTile
            label={t("kpis.top")}
            value={summary.top_error_type ?? "–"}
            hint={summary.top_error_type ? t("kpis.topCount", { count: summary.top_error_count }) : t("kpis.none24h")}
          />
        </section>
      ) : null}

      <article className="card">
        <div className="admin-error-filters">
          <label className="field-stack">
            <span className="field-label">{t("searchLabel")}</span>
            <SearchInput value={search} onChange={setSearch} placeholder={t("searchPlaceholder")} clearLabel={t("searchClear")} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("tenant")}</span>
            <TenantPicker value={tenantId || null} onChange={(item) => resetAndSet(setTenantId)(item ? item.id : "")} nullLabel={t("all")} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("errorType")}</span>
            <SearchableSelect
              options={filterOptions.error_types}
              getId={(item) => item}
              getLabel={(item) => item}
              value={errorType || null}
              onChange={(item) => resetAndSet(setErrorType)(item ?? "")}
              nullLabel={t("all")}
            />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("source")}</span>
            <SearchableSelect
              options={filterOptions.sources}
              getId={(s) => s}
              getLabel={(s) => SOURCE_LABELS[s] ?? s}
              value={source || null}
              onChange={(s) => resetAndSet(setSource)(s ?? "")}
              nullLabel={t("all")}
            />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("dateFrom")}</span>
            <DateInput value={dateFrom} max={dateTo || undefined} onChange={(value) => resetAndSet(setDateFrom)(value ?? "")} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("dateTo")}</span>
            <DateInput value={dateTo} min={dateFrom || undefined} onChange={(value) => resetAndSet(setDateTo)(value ?? "")} />
          </label>
        </div>
      </article>

      <FilterTabs<"entries" | "grouped">
        options={[
          { value: "entries", label: t("viewEntries") },
          { value: "grouped", label: t("viewGrouped") },
        ]}
        value={view}
        onChange={setView}
      />

      {view === "grouped" ? (
        <FilterTabs<"type" | "route">
          variant="chips"
          options={[
            { value: "type", label: t("groupByType") },
            { value: "route", label: t("groupByRoute") },
          ]}
          value={groupBy}
          onChange={(value) => {
            setGroups(null);
            setGroupBy(value);
          }}
        />
      ) : null}

      {view === "grouped" ? (
        <FilterTabs<GroupStatusFilter>
          variant="chips"
          options={[
            { value: "open", label: t("groupStatus.open") },
            { value: "resolved", label: t("groupStatus.resolved") },
            { value: "ignored", label: t("groupStatus.ignored") },
            { value: "all", label: t("all") },
          ]}
          value={groupStatus}
          onChange={(value) => {
            setGroups(null);
            setGroupStatus(value);
          }}
        />
      ) : null}

      {view === "grouped" ? (
        <DataTable density="compact"
          columns={[
            t("colType"), { key: "count", label: t("colCount"), numeric: true }, { key: "tenants", label: t("colTenants"), numeric: true }, { key: "first", label: t("colFirst"), numeric: true }, { key: "last", label: t("colLast"), numeric: true },
            ...(groupBy === "route" ? [t("groupStatus.column")] : []),
          ]}
          emptyMessage={
            groups === null ? (groupsFailed ? t("groupsLoadFailed") : t("loading")) : query ? t("noErrorsForSearch") : groupStatus !== "all" ? t("groupStatus.empty") : t("noErrorsFound")
          }
        >
          {(groups ?? []).map((group) => (
            <tr key={`${group.error_type} ${group.route ?? ""}`}>
              <td>
                {/* Sprung zu den Einträgen dieses Typs */}
                <button
                  type="button"
                  className="table-row-link"
                  onClick={() => {
                    resetAndSet(setErrorType)(group.error_type);
                    setView("entries");
                  }}
                >
                  <Badge variant="danger">{group.error_type}</Badge>
                </button>
                {group.route ? <div className="muted admin-cell-sub">{group.route}</div> : null}
              </td>
              <td className="num admin-cell-number">{formatInteger(group.count, locale)}</td>
              <td className="muted num admin-cell-number">{group.tenants}</td>
              <td className="muted num">{new Date(group.first_at).toLocaleString(locale)}</td>
              <td className="num">{new Date(group.last_at).toLocaleString(locale)}</td>
              {groupBy === "route" ? (
                <td>
                  {group.status ? (
                    canWrite && group.fingerprint ? (
                      <PillMenu<ErrorGroupStatus>
                        value={group.status}
                        options={(["open", "resolved", "ignored"] as const).map((value) => ({ value, label: t(`groupStatus.${value}`), variant: GROUP_STATUS_VARIANT[value] }))}
                        onChange={(value) => void changeGroupStatus(group, value)}
                      />
                    ) : (
                      <Badge variant={GROUP_STATUS_VARIANT[group.status]}>{t(`groupStatus.${group.status}`)}</Badge>
                    )
                  ) : null}
                  {group.regressed_at && group.status === "open" ? <div className="muted admin-cell-sub">{t("groupStatus.regressed")}</div> : null}
                  {group.status_changed_by && group.status !== "open" ? (
                    <div className="muted admin-cell-sub">{t("groupStatus.changedBy", { email: group.status_changed_by })}</div>
                  ) : null}
                </td>
              ) : null}
            </tr>
          ))}
        </DataTable>
      ) : null}

      {view === "entries" ? (
      <>
      <DataTable density="compact"
        columns={[{ key: "time", label: t("colTime"), numeric: true }, t("tenant"), t("source"), t("colType"), t("colStatus"), t("colRoute"), t("colMessage")]}
        emptyMessage={loading ? t("loading") : query ? t("noErrorsForSearch") : t("noErrorsFound")}
      >
        {page.items.map((entry) => (
          <ErrorRow key={entry.id} entry={entry} expanded={expandedId === entry.id} onToggle={() => setExpandedId(expandedId === entry.id ? null : entry.id)} />
        ))}
      </DataTable>

      <Pagination offset={offset} limit={PAGE_SIZE} total={page.total} onOffsetChange={setOffset} />
      </>
      ) : null}
    </div>
  );
}

function ErrorRow({ entry, expanded, onToggle }: { entry: SystemErrorLogEntry; expanded: boolean; onToggle: () => void }) {
  const t = useTranslations("admin.errorLog");
  const locale = useLocale();
  return (
    <>
      <tr className="table-row-clickable" onClick={onToggle} /* a11y-ok: Maus-Abkürzung, Tastatur über table-row-link (Zeitstempel) */>
        <td className="muted num">
          {/* Tastatur: Aufklappen über den Zeitstempel-Knopf (aria-expanded), Zeile bleibt klickbar */}
          <button type="button" className="table-row-link table-row-toggle" aria-expanded={expanded} onClick={(event) => { event.stopPropagation(); onToggle(); }}>
            {new Date(entry.created_at).toLocaleString(locale)}
          </button>
        </td>
        <td>{entry.tenant_name ?? <span className="muted">—</span>}</td>
        <td>{SOURCE_LABELS[entry.source] ?? entry.source}</td>
        <td>
          <Badge variant="danger">{entry.error_type}</Badge>
        </td>
        <td className="muted">{entry.status_code ?? "—"}</td>
        <td className="muted">
          {entry.request_method ? `${entry.request_method} ` : ""}
          {entry.request_path ?? "—"}
        </td>
        <td>{entry.error_message}</td>
      </tr>
      {expanded && (
        <tr>
          <td colSpan={7}>
            <div className="grid admin-error-details">
              {entry.actor_email && (
                <div className="muted">{t("triggeredBy", { email: entry.actor_email })}</div>
              )}
              {entry.traceback && (
                <pre className="admin-error-traceback">{entry.traceback}</pre>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}
