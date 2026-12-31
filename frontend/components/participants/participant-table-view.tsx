"use client";

import type { Route } from "next";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import { formatDate } from "@/lib/utils/format";
import { columnLabel, filterKindFor } from "@/lib/participants/table-columns";
import { ParticipantExportDialog } from "@/components/participants/participant-export-dialog";
import type { ParticipantTable, TableColumnInfo, TableFilterSpec, TableRow } from "@/types/api";
import { swissDateToday } from "@/lib/utils/participant-membership";

type FilterState = Record<string, { op?: "has" | "empty"; value?: string; from?: string; to?: string; contains?: string }>;

const PREF_KEY = "participants.table";

function buildFilters(available: TableColumnInfo[], state: FilterState): TableFilterSpec[] {
  const specs: TableFilterSpec[] = [];
  for (const column of available) {
    const entry = state[column.key];
    if (!entry) continue;
    const kind = filterKindFor(column);
    if (kind === "list") {
      if (entry.op === "empty") specs.push({ column: column.key, op: "empty" });
      else if (entry.op === "has") specs.push({ column: column.key, op: "has", value: entry.value || null });
    } else if (kind === "date") {
      if (entry.from || entry.to) specs.push({ column: column.key, op: "date", date_from: entry.from || null, date_to: entry.to || null });
    } else if (kind === "text") {
      if (entry.contains) specs.push({ column: column.key, op: "contains", value: entry.contains });
    }
  }
  return specs;
}

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

const DUES_BADGE: Record<string, "success" | "warning" | "danger"> = {
  paid: "success",
  open: "warning",
  overdue: "danger",
};

function renderCell(column: TableColumnInfo, row: TableRow, t: TFunc): React.ReactNode {
  const value = row.cells[column.key];
  if (value === null || value === undefined || value === "") return <span className="muted">—</span>;
  if (column.type === "list") return Array.isArray(value) ? (value as string[]).join(", ") : String(value);
  if (column.type === "roles") return Array.isArray(value) ? (value as { name?: string }[]).map((role) => role.name).filter(Boolean).join(", ") : "";
  if (column.type === "date") return formatDate(String(value));
  if (column.type === "dues") {
    const status = String(value);
    return <Badge variant={DUES_BADGE[status] ?? "neutral"}>{t(`table.dues.${status}`)}</Badge>;
  }
  return String(value);
}

/** Server-seitige Mitgliederliste (1.18, P8): Spaltenwahl, Filter je Spaltentyp, «Gruppieren nach»
 * und Stichtag kommen aus GET /participants/table. «Exportieren» öffnet den verschlüsselten Export. */
export function ParticipantTableView({ statusFilter }: { statusFilter: "all" | "active" | "inactive" | "left" }) {
  const t = useTranslations("participants");
  const showToast = useToast();
  const router = useRouter();
  const [available, setAvailable] = useState<TableColumnInfo[]>([]);
  const [chosen, setChosen] = useState<string[]>([]);
  const [groupBy, setGroupBy] = useState<string>("");
  const [asOf, setAsOf] = useState<string | null>(null);
  const [filterState, setFilterState] = useState<FilterState>({});
  const [data, setData] = useState<ParticipantTable | null>(null);
  const [loading, setLoading] = useState(false);
  const [columnsOpen, setColumnsOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  // Nur die jüngste Abfrage darf die Liste setzen (schnelle Filteränderungen, späte alte Antwort)
  const loadSeq = useRef(0);

  const chosenColumns = useMemo(() => available.filter((column) => chosen.includes(column.key)), [available, chosen]);
  const listColumns = useMemo(() => available.filter((column) => column.type === "list"), [available]);
  const filters = useMemo(() => buildFilters(available, filterState), [available, filterState]);

  // Verfügbare Spalten (nur sichtbare, kein Orakel) und gespeicherte Auswahl laden
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const columns = await browserApiFetch<TableColumnInfo[]>("/api/participants/table/columns");
        if (cancelled) return;
        setAvailable(columns ?? []);
        const prefs = await browserApiFetch<{ values: Record<string, { columns?: string[]; group_by?: string | null }> }>("/api/users/me/ui-preferences").catch(() => null);
        const saved = prefs?.values?.[PREF_KEY];
        if (cancelled) return;
        if (saved?.columns?.length) setChosen(saved.columns.filter((key) => (columns ?? []).some((column) => column.key === key)));
        if (saved?.group_by) setGroupBy(saved.group_by);
      } catch {
        if (!cancelled) setAvailable([]);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  const savePref = useCallback((columns: string[], group: string) => {
    void browserApiFetch(`/api/users/me/ui-preferences/${encodeURIComponent(PREF_KEY)}`, {
      method: "PUT",
      body: JSON.stringify({ value: { columns, group_by: group || null } }),
    }).catch(() => undefined);
  }, []);

  const load = useCallback(async () => {
    const seq = ++loadSeq.current;
    setLoading(true);
    try {
      const params = new URLSearchParams();
      for (const key of chosen) params.append("columns", key);
      if (groupBy && !chosen.includes(groupBy)) params.append("columns", groupBy);
      if (groupBy) params.set("group_by", groupBy);
      if (asOf) params.set("at", asOf);
      params.set("status", statusFilter);
      if (filters.length) params.set("filters", JSON.stringify(filters));
      params.set("limit", "2000");
      const result = await browserApiFetch<ParticipantTable>(`/api/participants/table?${params.toString()}`);
      if (seq === loadSeq.current) setData(result);
    } catch (error) {
      if (seq === loadSeq.current) showToast(error instanceof Error ? error.message : t("table.loadFailed"), "error");
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
  }, [chosen, groupBy, asOf, statusFilter, filters, showToast, t]);

  useEffect(() => { void load(); }, [load]);

  const dataColumns = useMemo(
    () => [{ key: "display_name", label: t("columns.name") }, ...chosenColumns.map((column) => ({ key: column.key, label: columnLabel(column, t) }))],
    [chosenColumns, t]
  );

  const rowsById = useMemo(() => new Map((data?.rows ?? []).map((row) => [row.participant_id, row])), [data]);

  function renderRow(row: TableRow) {
    const open = () => router.push(`/participants/${row.participant_id}` as Route);
    return (
      <tr
        key={row.participant_id}
        className="table-row-clickable"
        role="button"
        tabIndex={0}
        onClick={open}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            open();
          }
        }}
      >
        <td><strong>{row.display_name}</strong>{row.is_active ? null : <> <Badge variant="neutral">{t("statusInactive")}</Badge></>}</td>
        {chosenColumns.map((column) => <td key={column.key}>{renderCell(column, row, t)}</td>)}
      </tr>
    );
  }

  return (
    <div className="grid">
      <div className="participant-table-toolbar">
        <button type="button" className="button-secondary" data-help-id="participants.columns" onClick={() => setColumnsOpen(true)}>{t("table.chooseColumns")}</button>
        <label className="field-inline" data-help-id="participants.group">
          <span className="field-label">{t("table.groupBy")}</span>
          <Select value={groupBy} onChange={(event) => { setGroupBy(event.target.value); savePref(chosen, event.target.value); }}>
            <option value="">{t("table.groupNoneOption")}</option>
            {listColumns.map((column) => <option key={column.key} value={column.key}>{columnLabel(column, t)}</option>)}
          </Select>
        </label>
        <label className="field-inline">
          <span className="field-label">{t("table.asOf")}</span>
          <Select value={asOf === null ? "today" : "date"} onChange={(event) => setAsOf(event.target.value === "today" ? null : (asOf ?? swissDateToday()))}>
            <option value="today">{t("table.asOfToday")}</option>
            <option value="date">{t("table.asOfDate")}</option>
          </Select>
          {asOf !== null ? <DateInput value={asOf} onChange={(value) => setAsOf(value || null)} /> : null}
        </label>
        <button type="button" className="button-secondary participant-export-button" data-help-id="participants.export" onClick={() => setExportOpen(true)}>{t("export.button")}</button>
      </div>

      {chosenColumns.some((column) => filterKindFor(column)) ? (
        <div className="participant-filter-bar">
          {chosenColumns.map((column) => {
            const kind = filterKindFor(column);
            if (!kind) return null;
            const entry = filterState[column.key] ?? {};
            const update = (patch: Partial<FilterState[string]>) => setFilterState((current) => ({ ...current, [column.key]: { ...current[column.key], ...patch } }));
            return (
              <div key={column.key} className="participant-filter-field">
                <span className="field-label">{columnLabel(column, t)}</span>
                {kind === "text" ? (
                  <input value={entry.contains ?? ""} placeholder={t("table.filterContains")} onChange={(event) => update({ contains: event.target.value })} />
                ) : null}
                {kind === "date" ? (
                  <span className="participant-filter-dates">
                    <DateInput value={entry.from ?? ""} onChange={(value) => update({ from: value })} />
                    <DateInput value={entry.to ?? ""} onChange={(value) => update({ to: value })} />
                  </span>
                ) : null}
                {kind === "list" ? (
                  <span className="participant-filter-list">
                    <Select value={entry.op ?? ""} onChange={(event) => update({ op: (event.target.value || undefined) as "has" | "empty" | undefined })}>
                      <option value="">{t("table.filterAny")}</option>
                      <option value="has">{t("table.filterHas")}</option>
                      <option value="empty">{t("table.filterEmpty")}</option>
                    </Select>
                    {entry.op === "has" ? (
                      <input value={entry.value ?? ""} placeholder={t("table.filterEntry")} onChange={(event) => update({ value: event.target.value })} />
                    ) : null}
                  </span>
                ) : null}
              </div>
            );
          })}
        </div>
      ) : null}

      {loading ? <p className="muted">{t("table.loading")}</p> : null}

      {groupBy && data?.groups ? (
        data.groups.map((group) => (
          <section key={group.label ?? "__none__"} className="participant-group">
            <h3 className="participant-group-title">{(group.label ?? t("table.groupNone"))} <span className="muted">({group.count})</span></h3>
            <DataTable columns={dataColumns} emptyMessage={t("emptyFiltered")}>
              {group.participant_ids.map((id) => rowsById.get(id)).filter((row): row is TableRow => Boolean(row)).map(renderRow)}
            </DataTable>
          </section>
        ))
      ) : (
        <DataTable
          columns={dataColumns}
          emptyMessage={t("emptyFiltered")}
          footer={<span>{t("footerCount", { count: data?.total ?? 0 })}</span>}
        >
          {(data?.rows ?? []).map(renderRow)}
        </DataTable>
      )}
      {data?.truncated ? <p className="field-help">{t("table.truncated")}</p> : null}

      <Modal open={columnsOpen} onClose={() => setColumnsOpen(false)} title={t("table.chooseColumns")} description={t("table.chooseColumnsHint")}>
        <div className="grid">
          <div className="participant-check-grid">
            {available.map((column) => (
              <label key={column.key} className="checkbox-line">
                <input
                  type="checkbox"
                  checked={chosen.includes(column.key)}
                  onChange={(event) => {
                    const next = event.target.checked ? [...chosen, column.key] : chosen.filter((key) => key !== column.key);
                    setChosen(next);
                    savePref(next, groupBy);
                  }}
                />
                <span>{columnLabel(column, t)}</span>
              </label>
            ))}
          </div>
          <div className="modal-actions">
            <button type="button" className="button-primary" onClick={() => setColumnsOpen(false)}>{t("table.done")}</button>
          </div>
        </div>
      </Modal>

      <ParticipantExportDialog
        open={exportOpen}
        onClose={() => setExportOpen(false)}
        available={available}
        preselected={chosen}
        filters={filters}
        groupBy={groupBy || null}
        status={statusFilter}
        at={asOf}
        total={data?.total ?? null}
      />
    </div>
  );
}
