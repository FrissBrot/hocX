"use client";

import Link from "next/link";
import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { LoadState } from "@/components/ui/load-state";
import { Pagination } from "@/components/ui/pagination";
import { SearchInput } from "@/components/ui/search-input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { formatDateRange } from "@/lib/utils/format";

import { ProjectAdoptDialog } from "./project-adopt-dialog";
import { ProjectDialog } from "./project-dialog";
import { ProjectStatusBadge, projectNumber, projectTypeName } from "./project-labels";
import type { ProjectAccess, ProjectListItem, ProjectListResponse, ProjectPersonRef, ProjectTypeRead } from "./types";

type StatusFilter = "open" | "planned" | "active" | "paused" | "ended" | "all";
type ViewMode = "list" | "cards";

const PAGE_SIZE = 50;

/** Vergangen = Ende (oder ohne Ende: Start) vor heute. Ohne Datum: kommend. */
export function isPastProject(item: Pick<ProjectListItem, "start_date" | "end_date">, today: string): boolean {
  const last = item.end_date ?? item.start_date;
  return Boolean(last && last < today);
}

/**
 * Projektliste (Brief 63) bzw. Vereins-Sicht «Anlässe» (ohne Zeiterfassung und Verrechnung): Filter Status, Art,
 * Leitung, Kunde, Suche, «Nur meine»; Liste oder Karten (am Handy immer Karten). Sichtbar ist nur, was Kreis und
 * Stufe erlauben (Backend).
 */
export function ProjectsView({
  access,
  types,
  people,
  ownUserId,
  canSuggestFromBudgets: canAdopt = false,
}: {
  access: ProjectAccess;
  types: ProjectTypeRead[];
  people: ProjectPersonRef[];
  ownUserId: string | null;
  /** Übernahme «Aus bestehenden Lagerbudgets» anbieten (projects.manage + Finanzen lesen) */
  canSuggestFromBudgets?: boolean;
}) {
  const t = useTranslations("projects");
  const router = useRouter();
  const showToast = useToast();
  const eventView = access.eventView;
  const [status, setStatus] = useState<StatusFilter>("open");
  const [typeId, setTypeId] = useState("");
  const [leaderId, setLeaderId] = useState<string | null>(null);
  const [partner, setPartner] = useState<{ id: string; display_name: string } | null>(null);
  const [mine, setMine] = useState(false);
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const [offset, setOffset] = useState(0);
  const [view, setView] = useState<ViewMode>("list");
  const [page, setPage] = useState<ProjectListResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [creating, setCreating] = useState(false);
  const [adopting, setAdopting] = useState(false);
  // Übernahme nur anbieten, solange es Vorschläge gibt (Termine mit Budget ohne Projekt)
  const [suggestions, setSuggestions] = useState(0);
  useEffect(() => {
    if (!canAdopt) return;
    browserApiFetch<unknown[]>("/api/projects/adoption-candidates").then((rows) => setSuggestions(rows?.length ?? 0)).catch(() => setSuggestions(0));
  }, [canAdopt, round]);
  const canSuggestFromBudgets = canAdopt && suggestions > 0;

  useEffect(() => {
    const handle = setTimeout(() => setDebounced(query.trim()), 250);
    return () => clearTimeout(handle);
  }, [query]);

  useEffect(() => setOffset(0), [status, typeId, leaderId, partner, mine, debounced]);

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
    if (status !== "all") params.set("status", status);
    if (typeId) params.set("type_id", typeId);
    const leader = mine ? ownUserId : leaderId;
    if (leader) params.set("leader_id", leader);
    if (partner) params.set("partner_id", partner.id);
    if (debounced) params.set("q", debounced);
    setFailed(false);
    browserApiFetch<ProjectListResponse>(`/api/projects?${params.toString()}`, { signal: controller.signal })
      .then((result) => setPage(result ?? { items: [], total: 0 }))
      .catch((error: unknown) => {
        if ((error as { name?: string })?.name !== "AbortError") setFailed(true);
      });
    return () => controller.abort();
  }, [status, typeId, leaderId, partner, mine, debounced, offset, ownUserId, round]);

  const loadPartners = useCallback(async (q: string, signal: AbortSignal) => {
    const params = new URLSearchParams({ role: "customer", limit: "30" });
    if (q) params.set("q", q);
    const result = await browserApiFetch<{ items: { id: string; display_name: string }[] }>(`/api/partners?${params.toString()}`, { signal });
    return result?.items ?? [];
  }, []);

  const today = swissTodayIso();
  const filtered = status !== "open" || Boolean(typeId || leaderId || partner || mine || debounced);
  const items = page?.items ?? [];
  const groups = useMemo(() => {
    if (!eventView) return [{ key: "all", label: null as string | null, rows: items }];
    const upcoming = items.filter((item) => !isPastProject(item, today));
    const past = items.filter((item) => isPastProject(item, today));
    return [
      { key: "upcoming", label: t("list.upcoming"), rows: upcoming },
      { key: "past", label: t("list.past"), rows: past },
    ].filter((group) => group.rows.length > 0);
  }, [eventView, items, today, t]);

  const columns = eventView
    ? [
        { key: "title", label: t("list.colTitle") },
        { key: "period", label: t("list.colDate") },
        { key: "location", label: t("list.colLocation") },
        { key: "leader", label: t("list.colLeader") },
        { key: "status", label: t("list.colStatus") },
      ]
    : [
        { key: "number", label: t("list.colNumber") },
        { key: "title", label: t("list.colTitle") },
        { key: "type", label: t("list.colType") },
        ...(access.partners ? [{ key: "partner", label: t("list.colCustomer") }] : []),
        { key: "leader", label: t("list.colLeader") },
        { key: "period", label: t("list.colPeriod") },
        { key: "status", label: t("list.colStatus") },
      ];

  const statusOptions: { value: StatusFilter; label: string }[] = [
    { value: "open", label: t("filter.open") },
    { value: "planned", label: t("status.planned") },
    { value: "active", label: t("status.active") },
    { value: "paused", label: t("status.paused") },
    { value: "ended", label: t("filter.ended") },
    { value: "all", label: t("filter.all") },
  ];

  const href = (item: ProjectListItem) => `/projects/${item.id}` as Route;

  const empty = page && page.total === 0;
  return (
    <div className="grid projects-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{eventView ? t("list.titleEvents") : t("list.title")}</h1>
          <p className="muted">{eventView ? t("list.leadEvents") : t("list.lead")}</p>
        </div>
        {access.manage ? (
          <div className="u-flex u-wrap u-gap-2">
            {canSuggestFromBudgets ? (
              <button type="button" className="button-secondary" onClick={() => setAdopting(true)} data-help-id="projects.adopt">
                {t("list.adopt")}
              </button>
            ) : null}
            <button type="button" className="button-primary projects-new" onClick={() => setCreating(true)} data-help-id="projects.new">
              {eventView ? t("list.newEvent") : t("list.new")}
            </button>
          </div>
        ) : null}
      </div>

      <div className="projects-filters">
        <FilterTabs<StatusFilter> options={statusOptions} value={status} onChange={setStatus} variant="chips" ariaLabel={t("filter.status")} />
        <div className="projects-filter-row">
          <SearchInput value={query} onChange={setQuery} placeholder={t("filter.search")} clearLabel={t("filter.clear")} />
          {types.length > 1 ? (
            <Select value={typeId} onChange={(event) => setTypeId(event.target.value)} aria-label={t("filter.type")}>
              <option value="">{t("filter.allTypes")}</option>
              {types.filter((type) => !type.archived_at).map((type) => (
                <option key={type.id} value={type.id}>{projectTypeName(type, t)}</option>
              ))}
            </Select>
          ) : null}
          {people.length > 0 ? (
            <SearchableSelect<ProjectPersonRef, string>
              options={people}
              getId={(person) => person.id}
              getLabel={(person) => person.display_name}
              value={mine ? null : leaderId}
              onChange={(person) => setLeaderId(person?.id ?? null)}
              nullLabel={t("filter.allLeaders")}
              placeholder={t("filter.allLeaders")}
              searchPlaceholder={t("filter.searchPerson")}
              emptyLabel={t("filter.noMatches")}
              disabled={mine}
              triggerProps={{ "aria-label": t("filter.leader") }}
            />
          ) : null}
          {access.partners && !eventView ? (
            <SearchableSelect<{ id: string; display_name: string }, string>
              options={[]}
              loadOptions={loadPartners}
              selectedOption={partner}
              getId={(row) => row.id}
              getLabel={(row) => row.display_name}
              value={partner?.id ?? null}
              onChange={(row) => setPartner(row)}
              nullLabel={t("filter.allCustomers")}
              placeholder={t("filter.allCustomers")}
              searchPlaceholder={t("filter.searchCustomer")}
              emptyLabel={t("filter.noMatches")}
              triggerProps={{ "aria-label": t("filter.customer") }}
            />
          ) : null}
          {ownUserId ? <Switch checked={mine} onChange={setMine} label={t("filter.mine")} /> : null}
          <SegmentedControl<ViewMode>
            className="projects-view-toggle"
            value={view}
            onChange={setView}
            options={[{ value: "list", label: t("list.viewList") }, { value: "cards", label: t("list.viewCards") }]}
            aria-label={t("list.view")}
          />
        </div>
      </div>

      {!page ? (
        <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />
      ) : empty && !filtered ? (
        <EmptyState
          title={eventView ? t("list.emptyTitleEvents") : t("list.emptyTitle")}
          description={eventView ? t("list.emptyTextEvents") : t("list.emptyText")}
          actions={access.manage ? (
            <div className="u-flex u-wrap u-gap-2">
              <button type="button" className="button-primary" onClick={() => setCreating(true)}>
                {eventView ? t("list.newEvent") : t("list.new")}
              </button>
              {canSuggestFromBudgets ? <button type="button" className="button-secondary" onClick={() => setAdopting(true)}>{t("list.adopt")}</button> : null}
            </div>
          ) : undefined}
        />
      ) : empty ? (
        <EmptyState title={t("list.noMatchTitle")} description={t("list.noMatchText")} />
      ) : (
        <>
          {failed ? <LoadState failed onRetry={() => setRound((value) => value + 1)} /> : null}
          {groups.map((group) => (
            <section key={group.key} className="projects-group" aria-label={group.label ?? undefined}>
              {group.label ? <h2 className="projects-group-title">{group.label}</h2> : null}
              <div className={view === "list" ? "projects-table" : "projects-table projects-hidden"}>
                <DataTable columns={columns}>
                  {group.rows.map((item) => (
                    <tr key={item.id}>
                      {eventView ? null : <td className="num">{projectNumber(item.number)}</td>}
                      <td>
                        <Link className="table-row-link" href={href(item)}>{item.title}</Link>
                      </td>
                      {eventView ? (
                        <>
                          <td className="num">{formatDateRange(item.start_date, item.end_date) || "–"}</td>
                          <td>{item.location ?? "–"}</td>
                        </>
                      ) : (
                        <>
                          <td>{projectTypeName(item.type, t)}</td>
                          {access.partners ? <td>{item.partner?.display_name ?? "–"}</td> : null}
                        </>
                      )}
                      <td>{item.leader?.display_name ?? "–"}</td>
                      {eventView ? null : <td className="num">{formatDateRange(item.start_date, item.end_date) || "–"}</td>}
                      <td><ProjectStatusBadge status={item.status} /></td>
                    </tr>
                  ))}
                </DataTable>
              </div>
              <ul className={view === "cards" ? "projects-cards projects-cards-always" : "projects-cards"}>
                {group.rows.map((item) => (
                  <li key={item.id} className="projects-card">
                    <Link className="projects-card-link" href={href(item)}>
                      <span className="projects-card-head">
                        <span className="projects-card-title">{item.title}</span>
                        <ProjectStatusBadge status={item.status} />
                      </span>
                      <span className="muted num">
                        {[eventView ? null : projectNumber(item.number), formatDateRange(item.start_date, item.end_date)].filter(Boolean).join(" · ") || t("list.noDate")}
                      </span>
                      {item.leader ? <span className="muted">{t("list.leaderLine", { name: item.leader.display_name })}</span> : null}
                      {!eventView && item.partner ? <span className="muted">{item.partner.display_name}</span> : null}
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          ))}
          <Pagination offset={offset} limit={PAGE_SIZE} total={page.total} onOffsetChange={setOffset} />
        </>
      )}

      {adopting ? (
        <ProjectAdoptDialog
          types={types}
          onClose={() => setAdopting(false)}
          onDone={(count) => {
            setAdopting(false);
            showToast(t("adopt.done", { count }), "success");
            setRound((value) => value + 1);
          }}
        />
      ) : null}
      {creating ? (
        <ProjectDialog
          access={access}
          types={types}
          people={people}
          project={null}
          ownUserId={ownUserId}
          onClose={() => setCreating(false)}
          onSaved={(saved) => {
            setCreating(false);
            router.push(`/projects/${saved.id}` as Route);
          }}
        />
      ) : null}
    </div>
  );
}
