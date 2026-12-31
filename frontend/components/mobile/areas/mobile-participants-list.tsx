"use client";

import "@/app/styles/mobile-participants.css";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { MobileIcon } from "@/components/mobile/mobile-icons";
import { MobileAvatar, MobileChip, MobileChipRow } from "@/components/mobile/mobile-ui";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { browserApiFetch } from "@/lib/api/client";
import { useHitobitoSourceName } from "@/lib/integrations/hitobito-source";
import { columnLabel } from "@/lib/participants/table-columns";
import { formatDate } from "@/lib/utils/format";
import { swissDateToday } from "@/lib/utils/participant-membership";
import type { ParticipantSummary, ParticipantTable, TableColumnInfo, TableRow } from "@/types/api";

/**
 * Mitgliederliste am Smartphone (1.19, Design Nr. 94 «Mitgliederliste mobil»): Filter-Blatt, Gruppieren-
 * Blatt, «Angaben auf der Karte» (höchstens zwei) und Stichtag. Daten wie am Desktop aus
 * GET /participants/table (gleicher Stichtag, gleicher Status, gleiche Gruppen «Gruppieren nach»; nur
 * sichtbare Spalten, Kontaktangaben nur mit Recht). Listen-, Login- und Beitragsfilter wirken auf die
 * geladenen Zeilen, damit «{n} anzeigen» schon im Blatt stimmt.
 */

export type MobileStatus = "active" | "inactive" | "left" | "all";
type Login = "all" | "with" | "without";
type Dues = "paid" | "open" | "overdue";

export type MobileListFilters = {
  status: MobileStatus;
  login: Login;
  /** Listen-Spalte → gewählte Bezeichnung */
  lists: Record<string, string>;
  dues: Dues | null;
};

export const DEFAULT_FILTERS: MobileListFilters = { status: "active", login: "all", lists: {}, dues: null };
const PREF_KEY = "participants.mobileList";
const MAX_CARD_FIELDS = 2;
const LONG_PRESS_MS = 500;
// Kontaktangaben, die ohne Recht «Kontaktdaten ansehen» gesperrt in der Auswahl stehen (nur Hinweis)
const CONTACT_FIELDS = ["phone", "address"] as const;
const DUES_VALUES: Dues[] = ["paid", "open", "overdue"];

/** Zahl der aktiven Filter für «Filter (n)»: alles, was vom Standard (aktiv, alle Logins) abweicht. */
export function activeFilterCount(filters: MobileListFilters): number {
  return (filters.status !== DEFAULT_FILTERS.status ? 1 : 0)
    + (filters.login !== "all" ? 1 : 0)
    + Object.values(filters.lists).filter(Boolean).length
    + (filters.dues ? 1 : 0);
}

/** Zeile passt zu Listen-, Login- und Beitragsfilter (Status und Stichtag filtert der Server). */
export function rowMatches(row: TableRow, filters: MobileListFilters, summary: ParticipantSummary | undefined): boolean {
  if (filters.login !== "all" && summary && Boolean(summary.login_enabled) !== (filters.login === "with")) return false;
  for (const [column, value] of Object.entries(filters.lists)) {
    if (!value) continue;
    const cell = row.cells[column];
    if (!Array.isArray(cell) || !(cell as string[]).includes(value)) return false;
  }
  if (filters.dues && row.cells.dues !== filters.dues) return false;
  return true;
}

function cellText(column: TableColumnInfo | undefined, value: unknown, t: ReturnType<typeof useTranslations>): string | null {
  if (value === null || value === undefined || value === "") return null;
  if (Array.isArray(value)) {
    const parts = column?.type === "roles" ? (value as { name?: string }[]).map((role) => role.name ?? "") : (value as string[]);
    const joined = parts.filter(Boolean).join(", ");
    return joined || null;
  }
  if (column?.type === "date") return formatDate(String(value));
  if (column?.type === "dues") return t(`table.dues.${String(value)}`);
  return String(value);
}

type Prefs = { cards?: string[]; group_by?: string | null };

/** Spalten, Einstellungen und Tabelle laden; neu laden bei Stichtag, Status, Gruppierung oder Kartenfeldern. */
export function useMobileParticipantTable(status: MobileStatus) {
  const [available, setAvailable] = useState<TableColumnInfo[] | null>(null);
  const [cardFields, setCardFields] = useState<string[]>([]);
  const [groupBy, setGroupBy] = useState<string>("");
  const [asOf, setAsOf] = useState<string | null>(null);
  const [data, setData] = useState<ParticipantTable | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const seq = useRef(0);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const columns = (await browserApiFetch<TableColumnInfo[]>("/api/participants/table/columns")) ?? [];
        const prefs = await browserApiFetch<{ values: Record<string, Prefs> }>("/api/users/me/ui-preferences").catch(() => null);
        if (cancelled) return;
        const saved = prefs?.values?.[PREF_KEY];
        const keys = new Set(columns.map((column) => column.key));
        const lists = columns.filter((column) => column.type === "list").map((column) => column.key);
        setAvailable(columns);
        setCardFields((saved?.cards ?? lists.slice(0, MAX_CARD_FIELDS)).filter((key) => keys.has(key)).slice(0, MAX_CARD_FIELDS));
        if (saved?.group_by && keys.has(saved.group_by)) setGroupBy(saved.group_by);
      } catch {
        if (!cancelled) { setAvailable([]); setFailed(true); setLoading(false); }
      }
    })();
    return () => { cancelled = true; };
  }, []);

  const savePrefs = useCallback((cards: string[], group: string) => {
    void browserApiFetch(`/api/users/me/ui-preferences/${encodeURIComponent(PREF_KEY)}`, {
      method: "PUT",
      body: JSON.stringify({ value: { cards, group_by: group || null } }),
    }).catch(() => undefined);
  }, []);

  const load = useCallback(async () => {
    if (available === null) return;
    const current = ++seq.current;
    setLoading(true);
    setFailed(false);
    try {
      const params = new URLSearchParams();
      // Listen (Filter-Blatt), Beitrag und Übername immer; dazu die Angaben auf der Karte
      const wanted = new Set<string>(["nickname", ...cardFields, ...(groupBy ? [groupBy] : [])]);
      for (const column of available) if (column.type === "list" || column.key === "dues") wanted.add(column.key);
      const keys = new Set(available.map((column) => column.key));
      for (const key of wanted) if (keys.has(key)) params.append("columns", key);
      if (groupBy) params.set("group_by", groupBy);
      if (asOf) params.set("at", asOf);
      params.set("status", status);
      params.set("limit", "2000");
      const result = await browserApiFetch<ParticipantTable>(`/api/participants/table?${params.toString()}`);
      if (current === seq.current) setData(result);
    } catch {
      if (current === seq.current) setFailed(true);
    } finally {
      if (current === seq.current) setLoading(false);
    }
  }, [available, cardFields, groupBy, asOf, status]);

  useEffect(() => { void load(); }, [load]);

  return {
    available: available ?? [],
    cardFields,
    setCardFields: (next: string[]) => { setCardFields(next); savePrefs(next, groupBy); },
    groupBy,
    setGroupBy: (next: string) => { setGroupBy(next); savePrefs(cardFields, next); },
    asOf,
    setAsOf,
    data,
    loading,
    failed,
    reload: load,
  };
}

export type MobileTable = ReturnType<typeof useMobileParticipantTable>;

/** Kopf: «Filter (n)», «Gruppieren», Stichtag-Chip. */
export function MobileListToolbar({ filterCount, onFilter, onGroup, asOf, onAsOf }: {
  filterCount: number;
  onFilter: () => void;
  onGroup: () => void;
  asOf: string | null;
  onAsOf: () => void;
}) {
  const t = useTranslations("participants.mobileList");
  return (
    <MobileChipRow>
      <MobileChip active={filterCount > 0} onClick={onFilter}>
        {filterCount > 0 ? t("filterCount", { count: filterCount }) : t("filter")}
      </MobileChip>
      <MobileChip active={false} onClick={onGroup}>{t("group")}</MobileChip>
      <MobileChip active={asOf !== null} onClick={onAsOf}>{t("asOf", { date: formatDate(asOf ?? swissDateToday()) })}</MobileChip>
    </MobileChipRow>
  );
}

/** Lange drücken = Mehrfachauswahl; kurzes Tippen öffnet die Person (Tastatur: Enter). */
function useLongPress(onLong: () => void) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const fired = useRef(false);
  const clear = () => { if (timer.current) clearTimeout(timer.current); timer.current = null; };
  return {
    fired,
    handlers: {
      onPointerDown: () => { fired.current = false; clear(); timer.current = setTimeout(() => { fired.current = true; onLong(); }, LONG_PRESS_MS); },
      onPointerUp: clear,
      onPointerLeave: clear,
      onPointerCancel: clear,
      onContextMenu: (event: React.MouseEvent) => { if (fired.current) event.preventDefault(); },
    },
  };
}

function MemberCard({ row, summary, fields, available, selecting, selected, onOpen, onToggle, onLongPress }: {
  row: TableRow;
  summary: ParticipantSummary | undefined;
  fields: string[];
  available: TableColumnInfo[];
  selecting: boolean;
  selected: boolean;
  onOpen: () => void;
  onToggle: () => void;
  onLongPress: () => void;
}) {
  const t = useTranslations("participants");
  const tList = useTranslations("participants.mobileList");
  const press = useLongPress(onLongPress);
  const sourceName = useHitobitoSourceName();
  const byKey = new Map(available.map((column) => [column.key, column]));
  const nickname = typeof row.cells.nickname === "string" && row.cells.nickname ? row.cells.nickname : null;
  const meta = fields.map((key) => cellText(byKey.get(key), row.cells[key], t)).filter(Boolean).join(" · ");
  const left = Boolean(row.left_at && row.left_at < swissDateToday());
  const state = left ? "left" : row.is_active ? "active" : "inactive";
  return (
    <li>
      <button
        type="button"
        className={`mobile-member-card${selected ? " mobile-member-card-selected" : ""}`}
        aria-pressed={selecting ? selected : undefined}
        onClick={() => { if (press.fired.current) { press.fired.current = false; return; } if (selecting) onToggle(); else onOpen(); }}
        {...press.handlers}
      >
        {selecting ? (
          <span className={`mobile-check${selected ? " mobile-check-on" : ""}`} aria-hidden="true">
            {selected ? <MobileIcon name="check" size={14} strokeWidth={3} /> : null}
          </span>
        ) : null}
        <MobileAvatar name={row.display_name} size="md" />
        <span className="mobile-member-card-text">
          <span className="mobile-member-card-name">
            <strong>{row.display_name}</strong>
            {nickname ? <span className="muted">{tList("nickname", { name: nickname })}</span> : null}
          </span>
          {meta ? <span className="mobile-member-card-meta">{meta}</span> : null}
          {/* «Verwaltet über …» (Brief 95) bleibt an der Karte sichtbar: die Herkunft gilt überall in der Liste */}
          {summary?.external_source ? (
            <span className="mobile-status-pill">{t(`externalSource.${summary.external_source}`, { source: sourceName(summary.external_source, summary.external_source_name) })}</span>
          ) : null}
        </span>
        <span className={`mobile-member-dot mobile-member-dot-${state}`} aria-hidden="true" />
        <span className="visually-hidden">{tList(`state.${state}`)}</span>
      </button>
    </li>
  );
}

/** Karten, nach Gruppen mit klebenden, einklappbaren Überschriften («Leitungsteam · 7»). */
export function MobileMemberCards({ table, rows, summaries, selecting, selected, onOpen, onToggle, onLongPress }: {
  table: MobileTable;
  rows: TableRow[];
  summaries: Map<string, ParticipantSummary>;
  selecting: boolean;
  selected: string[];
  onOpen: (id: string) => void;
  onToggle: (id: string) => void;
  onLongPress: (id: string) => void;
}) {
  const t = useTranslations("participants");
  const tList = useTranslations("participants.mobileList");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const byId = useMemo(() => new Map(rows.map((row) => [row.participant_id, row])), [rows]);
  const card = (row: TableRow, group: string) => (
    <MemberCard
      key={`${group}-${row.participant_id}`}
      row={row}
      summary={summaries.get(row.participant_id)}
      fields={table.cardFields}
      available={table.available}
      selecting={selecting}
      selected={selected.includes(row.participant_id)}
      onOpen={() => onOpen(row.participant_id)}
      onToggle={() => onToggle(row.participant_id)}
      onLongPress={() => onLongPress(row.participant_id)}
    />
  );
  const groups = table.groupBy && table.data?.groups ? table.data.groups : null;
  if (!groups) {
    return <ul className="mobile-member-list" aria-label={t("pageTitle")}>{rows.map((row) => card(row, "all"))}</ul>;
  }
  return (
    <div className="mobile-member-groups">
      {groups.map((group) => {
        const key = group.label ?? "__none__";
        const members = group.participant_ids.map((id) => byId.get(id)).filter((row): row is TableRow => Boolean(row));
        if (members.length === 0) return null;
        const open = !collapsed.has(key);
        const label = group.label ?? t("table.groupNone");
        const listId = `mobile-member-group-${key.replace(/[^a-zA-Z0-9_-]/g, "_")}`;
        return (
          <section key={key} className="mobile-member-group">
            <button
              type="button"
              className="mobile-member-group-head"
              aria-expanded={open}
              aria-controls={listId}
              onClick={() => setCollapsed((current) => { const next = new Set(current); if (next.has(key)) next.delete(key); else next.add(key); return next; })}
            >
              <span>{tList("groupHeader", { label, count: members.length })}</span>
              <MobileIcon name={open ? "chevronDown" : "chevronRight"} size={16} />
            </button>
            {open ? <ul id={listId} className="mobile-member-list" aria-label={label}>{members.map((row) => card(row, key))}</ul> : null}
          </section>
        );
      })}
    </div>
  );
}

/** Skelett-Karten beim ersten Laden. */
export function MobileMemberSkeleton() {
  const tCommon = useTranslations("participants.table");
  return (
    <ul className="mobile-member-list" aria-busy="true" aria-label={tCommon("loading")}>
      {[0, 1, 2, 3, 4].map((index) => <li key={index}><span className="mobile-member-card mobile-member-card-skeleton" aria-hidden="true" /></li>)}
    </ul>
  );
}

/** Filter-Blatt: Status, je Liste die Bezeichnungen, Login, Beitrag (nur mit Recht); Fuss «Zurücksetzen» / «{n} anzeigen». */
export function MobileFilterSheet({ open, onClose, filters, onApply, table, countFor }: {
  open: boolean;
  onClose: () => void;
  filters: MobileListFilters;
  onApply: (next: MobileListFilters) => void;
  table: MobileTable;
  /** Treffer mit den Filtern im Blatt (Listen, Login, Beitrag; Status braucht neues Laden) */
  countFor: (draft: MobileListFilters) => number | null;
}) {
  const t = useTranslations("participants");
  const tList = useTranslations("participants.mobileList");
  const [draft, setDraft] = useState<MobileListFilters>(filters);
  useEffect(() => { if (open) setDraft(filters); }, [open, filters]);
  const lists = table.available.filter((column) => column.type === "list");
  const values = useMemo(() => {
    const result: Record<string, string[]> = {};
    for (const column of lists) {
      const seen = new Set<string>();
      for (const row of table.data?.rows ?? []) {
        const cell = row.cells[column.key];
        if (Array.isArray(cell)) for (const label of cell as string[]) if (label) seen.add(label);
      }
      result[column.key] = [...seen].sort((a, b) => a.localeCompare(b));
    }
    return result;
  }, [lists, table.data]);
  const withDues = table.available.some((column) => column.key === "dues");
  const count = draft.status === filters.status ? countFor(draft) : null;
  const statusLabel = (value: Exclude<MobileStatus, "all">) => (value === "active" ? t("statusActive") : value === "inactive" ? t("statusInactive") : t("filters.left"));
  return (
    <Modal
      open={open}
      size="sheet"
      className="mobile-sheet"
      title={tList("filterTitle")}
      onClose={onClose}
      footer={
        <div className="modal-actions mobile-sheet-footer">
          <button type="button" className="button-ghost" onClick={() => setDraft(DEFAULT_FILTERS)}>{tList("reset")}</button>
          <button type="button" className="button-primary" onClick={() => { onApply(draft); onClose(); }}>
            {count === null ? tList("apply") : tList("show", { count })}
          </button>
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        <fieldset className="mobile-filter-group">
          <legend className="field-label">{tList("status")}</legend>
          <MobileChipRow>
            {(["active", "inactive", "left"] as const).map((value) => (
              <MobileChip key={value} active={draft.status === value} onClick={() => setDraft({ ...draft, status: draft.status === value ? "all" : value })}>
                {statusLabel(value)}
              </MobileChip>
            ))}
          </MobileChipRow>
        </fieldset>
        {lists.map((column) => (values[column.key]?.length ? (
          <fieldset key={column.key} className="mobile-filter-group">
            <legend className="field-label">{columnLabel(column, t)}</legend>
            <MobileChipRow>
              {values[column.key].map((label) => {
                const on = draft.lists[column.key] === label;
                return (
                  <MobileChip key={label} active={on} onClick={() => setDraft({ ...draft, lists: { ...draft.lists, [column.key]: on ? "" : label } })}>
                    {label}
                  </MobileChip>
                );
              })}
            </MobileChipRow>
          </fieldset>
        ) : null))}
        <fieldset className="mobile-filter-group">
          <legend className="field-label">{tList("login")}</legend>
          <MobileChipRow>
            {(["all", "with", "without"] as const).map((value) => (
              <MobileChip key={value} active={draft.login === value} onClick={() => setDraft({ ...draft, login: value })}>
                {tList(`loginOption.${value}`)}
              </MobileChip>
            ))}
          </MobileChipRow>
        </fieldset>
        {withDues ? (
          <fieldset className="mobile-filter-group">
            <legend className="field-label">{t("table.columns.dues")}</legend>
            <MobileChipRow>
              {DUES_VALUES.map((value) => (
                <MobileChip key={value} active={draft.dues === value} onClick={() => setDraft({ ...draft, dues: draft.dues === value ? null : value })}>
                  {tList(`dues.${value}`)}
                </MobileChip>
              ))}
            </MobileChipRow>
          </fieldset>
        ) : null}
      </div>
    </Modal>
  );
}

/** Gruppieren-Blatt: ohne / nach einer Liste; Einstieg zu «Angaben auf der Karte». */
export function MobileGroupSheet({ open, onClose, table, onChooseFields }: {
  open: boolean;
  onClose: () => void;
  table: MobileTable;
  onChooseFields: () => void;
}) {
  const t = useTranslations("participants");
  const tList = useTranslations("participants.mobileList");
  const lists = table.available.filter((column) => column.type === "list");
  const options = [{ value: "", label: tList("groupNone") }, ...lists.map((column) => ({ value: column.key, label: tList("groupByList", { name: columnLabel(column, t) }) }))];
  return (
    <Modal
      open={open}
      size="sheet"
      className="mobile-sheet"
      title={tList("groupTitle")}
      onClose={onClose}
      footer={<div className="modal-actions mobile-sheet-footer"><button type="button" className="button-primary" onClick={onClose}>{tList("done")}</button></div>}
    >
      <div className="grid mobile-sheet-body">
        <div className="mobile-card mobile-group-card" role="radiogroup" aria-label={tList("groupTitle")}>
          {options.map((option) => (
            <button
              key={option.value || "none"}
              type="button"
              role="radio"
              aria-checked={table.groupBy === option.value}
              className="mobile-list-row"
              onClick={() => table.setGroupBy(option.value)}
            >
              <span className="mobile-list-row-label">{option.label}</span>
              {table.groupBy === option.value ? <MobileIcon name="check" size={16} /> : null}
            </button>
          ))}
        </div>
        <button type="button" className="button-secondary mobile-button-block" onClick={onChooseFields}>{tList("chooseFields")}</button>
      </div>
    </Modal>
  );
}

/** «Angaben auf der Karte»: höchstens zwei; Kontaktangaben ohne Recht gesperrt mit Grund. */
export function MobileCardFieldsSheet({ open, onClose, table }: { open: boolean; onClose: () => void; table: MobileTable }) {
  const t = useTranslations("participants");
  const tList = useTranslations("participants.mobileList");
  const choosable = table.available.filter((column) => column.key !== "nickname");
  const keys = new Set(choosable.map((column) => column.key));
  const lockedContacts = CONTACT_FIELDS.filter((key) => !keys.has(key));
  const toggle = (key: string) => {
    const on = table.cardFields.includes(key);
    if (on) table.setCardFields(table.cardFields.filter((entry) => entry !== key));
    else if (table.cardFields.length < MAX_CARD_FIELDS) table.setCardFields([...table.cardFields, key]);
  };
  return (
    <Modal
      open={open}
      size="sheet"
      className="mobile-sheet"
      title={tList("fieldsTitle")}
      description={tList("fieldsHint")}
      onClose={onClose}
      footer={<div className="modal-actions mobile-sheet-footer"><button type="button" className="button-primary" onClick={onClose}>{tList("done")}</button></div>}
    >
      <div className="grid mobile-sheet-body">
        <div className="mobile-card mobile-group-card">
          {choosable.map((column) => {
            const on = table.cardFields.includes(column.key);
            const full = !on && table.cardFields.length >= MAX_CARD_FIELDS;
            return (
              <button key={column.key} type="button" className="mobile-list-row" aria-pressed={on} disabled={full} onClick={() => toggle(column.key)}>
                <span className={`mobile-check mobile-check-square${on ? " mobile-check-on" : ""}`} aria-hidden="true">{on ? <MobileIcon name="check" size={14} strokeWidth={3} /> : null}</span>
                <span className="mobile-list-row-label">{columnLabel(column, t)}</span>
              </button>
            );
          })}
          {lockedContacts.map((key) => (
            <button key={key} type="button" className="mobile-list-row" disabled aria-describedby={`mobile-card-field-${key}-locked`}>
              <span className="mobile-check mobile-check-square" aria-hidden="true" />
              <span className="mobile-row-stack">
                <span className="mobile-list-row-label">{t(`table.columns.${key}`)}</span>
                <span className="mobile-row-meta" id={`mobile-card-field-${key}-locked`}>{tList("contactNeedsRight")}</span>
              </span>
            </button>
          ))}
        </div>
      </div>
    </Modal>
  );
}

/** Stichtag: heute oder ein Datum (wie «Stand» am Desktop). */
export function MobileAsOfSheet({ open, onClose, table }: { open: boolean; onClose: () => void; table: MobileTable }) {
  const t = useTranslations("participants");
  const tList = useTranslations("participants.mobileList");
  const [draft, setDraft] = useState<string>(table.asOf ?? swissDateToday());
  useEffect(() => { if (open) setDraft(table.asOf ?? swissDateToday()); }, [open, table.asOf]);
  return (
    <Modal
      open={open}
      size="sheet"
      className="mobile-sheet"
      title={t("table.asOf")}
      onClose={onClose}
      footer={
        <div className="modal-actions mobile-sheet-footer">
          <button type="button" className="button-ghost" onClick={() => { table.setAsOf(null); onClose(); }}>{t("table.asOfToday")}</button>
          <button type="button" className="button-primary" disabled={!draft} onClick={() => { table.setAsOf(draft === swissDateToday() ? null : draft); onClose(); }}>{tList("done")}</button>
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        <label className="field-stack">
          <span className="field-label">{t("table.asOfDate")}</span>
          <DateInput value={draft} onChange={setDraft} />
        </label>
      </div>
    </Modal>
  );
}
