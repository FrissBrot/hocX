"use client";

import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { listDeleteErrorMessage } from "@/components/lists/list-delete-error";
import { useBoundListErrorMessage } from "@/components/lists/list-circle-badge";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { useMobileSession, useOpenMore } from "@/components/mobile/mobile-shell";
import {
  MobileActionSheet,
  MobileAvatar,
  MobileDesktopHint,
  MobileEmpty,
  MobileFab,
  MobileListRow,
  MobileSubHeader,
} from "@/components/mobile/mobile-ui";
import { dateParts } from "@/components/mobile/mobile-utils";
import { SearchInput } from "@/components/ui/search-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import type { EventSummary, ParticipantSummary, StructuredListDefinition, StructuredListEntry } from "@/types/api";
import { Badge } from "@/components/ui/badge";
import {
  displayText,
  formatFieldNumber,
  isEmptyValue,
  isSummable,
  missingRequired,
  totalOf,
} from "@/lib/fields/field-values";
import type { ListColumn } from "@/types/api";

type Value = Record<string, unknown>;
// Formulare (Liste, Eintrag) erst beim Öffnen laden (Budget der Listen-Seite, 1.17)
type SheetsModule = typeof import("@/components/mobile/areas/mobile-list-sheets");

function orderedColumns(list: StructuredListDefinition) {
  return [...list.columns].sort((left, right) => left.sort_index - right.sort_index);
}

/** Spalte, die einen Eintrag benennt (Rolle «Bezeichnung», sonst die erste Spalte). */
function labelColumnOf(list: StructuredListDefinition) {
  const columns = orderedColumns(list);
  return columns.find((column) => column.id === list.label_column_id) ?? columns[0];
}

function useValueLabel(participants: ParticipantSummary[], events: EventSummary[]) {
  const locale = useLocale();
  const t = useTranslations("lists");
  return (column: ListColumn, value: Value): string => {
    const type = column.value_type;
    if (type === "number" || type === "date" || type === "choice" || type === "boolean") return displayText(column, value, { yes: t("table.yes") });
    if (type === "participant") return participants.find((item) => item.id === value.participant_id)?.display_name ?? "";
    if (type === "participants") {
      const ids = Array.isArray(value.participant_ids) ? (value.participant_ids as string[]) : [];
      return ids.map((id) => participants.find((item) => item.id === id)?.display_name).filter(Boolean).join(", ");
    }
    if (type === "event") {
      const event = events.find((item) => item.id === value.event_id);
      return event ? `${event.title} · ${dateParts.dayMonth(event.event_date, locale)}` : "";
    }
    return String(value.text_value ?? "");
  };
}

export function MobileLists({
  initialLists,
  initialEntriesByList,
  participants,
  events,
  autoOpenId = null,
}: {
  initialLists: StructuredListDefinition[];
  initialEntriesByList: Record<string, StructuredListEntry[]>;
  participants: ParticipantSummary[];
  events: EventSummary[];
  /** Liste, die direkt geöffnet wird (?open=<id>, z. B. aus der globalen Suche) */
  autoOpenId?: string | null;
}) {
  const t = useTranslations("lists");
  const tMobile = useTranslations("mobile");
  const openMore = useOpenMore();
  const session = useMobileSession();
  const confirm = useConfirm();
  const showToast = useToast();
  const boundListError = useBoundListErrorMessage();
  const valueLabel = useValueLabel(participants, events);
  const [lists, setLists] = useState(initialLists);
  const [entries, setEntries] = useState(initialEntriesByList);
  const [search, setSearch] = useState("");
  const [openListId, setOpenListId] = useState<string | null>(
    autoOpenId && initialLists.some((list) => list.id === autoOpenId) ? autoOpenId : null
  );
  useEffect(() => {
    if (autoOpenId && lists.some((list) => list.id === autoOpenId)) setOpenListId(autoOpenId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoOpenId]);
  const [listForm, setListForm] = useState<StructuredListDefinition | "new" | null>(null);
  const [entryForm, setEntryForm] = useState<StructuredListEntry | "new" | null>(null);
  const [listActions, setListActions] = useState(false);
  const [entrySearch, setEntrySearch] = useState("");
  const openList = lists.find((list) => list.id === openListId) ?? null;
  const [Sheets, setSheets] = useState<SheetsModule | null>(null);
  useEffect(() => {
    if ((!listForm && !entryForm) || Sheets) return;
    let active = true;
    void import("@/components/mobile/areas/mobile-list-sheets").then((loaded) => {
      if (active) setSheets(loaded);
    });
    return () => {
      active = false;
    };
  }, [listForm, entryForm, Sheets]);

  const visibleLists = lists.filter((list) => !search.trim() || list.name.toLowerCase().includes(search.trim().toLowerCase()));
  const listEntries = useMemo(() => {
    if (!openList) return [];
    const needle = entrySearch.trim().toLowerCase();
    return [...(entries[openList.id] ?? [])]
      .sort((a, b) => a.sort_index - b.sort_index)
      .filter(
        (entry) =>
          !needle ||
          orderedColumns(openList).map((column) => valueLabel(column, entry.values?.[column.id] ?? {})).join(" ").toLowerCase().includes(needle)
      );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openList, entries, entrySearch]);

  async function deleteList(list: StructuredListDefinition) {
    if (!(await confirm({ message: t("toasts.deleteListConfirm"), tone: "danger", confirmLabel: t("toasts.deleteLabel") }))) return;
    try {
      await browserApiFetch(`/api/lists/${list.id}`, { method: "DELETE" });
      setLists((current) => current.filter((item) => item.id !== list.id));
      setOpenListId(null);
      showToast(t("toasts.listDeleted"), "success");
    } catch (error) {
      showToast(listDeleteErrorMessage(error, t) ?? boundListError(error) ?? (error instanceof Error ? error.message : t("toasts.listDeleteFailed")), "error");
    }
  }

  // Summe je Zahlspalte über die sichtbaren Einträge (wie die Fusszeile am Desktop)
  const totals = openList
    ? orderedColumns(openList).filter((column) => isSummable(column.value_type)).map((column) => {
        const sum = totalOf(column, listEntries.map((entry) => entry.values?.[column.id]));
        return sum ? `${column.title} ${formatFieldNumber(column, sum.total)}` : "";
      }).filter(Boolean)
    : [];

  if (openList) {
    return (
      <div className="mobile-page mobile-page-list">
        <MobileSubHeader
          title={openList.name}
          subtitle={orderedColumns(openList).map((column) => column.title).join(" · ")}
          backLabel={t("pageTitle")}
          onBack={() => setOpenListId(null)}
          actions={
            <button type="button" className="mobile-icon-button" aria-label={t("table.actionsLabel")} onClick={() => setListActions(true)}>
              <MobileIcon name="more" />
            </button>
          }
        />
        <div className="mobile-section">
          <SearchInput value={entrySearch} onChange={setEntrySearch} placeholder={tMobile("common.searchPlaceholder")} />
        </div>
        {listEntries.length > 0 ? (
          <div className="mobile-section">
            <div className="mobile-card mobile-list-card">
              {listEntries.map((entry) => {
                // Karte: Bezeichnungs-Spalte als Titel, die übrigen Spalten darunter (Plan 6.2)
                const titleColumn = labelColumnOf(openList);
                const first = titleColumn ? valueLabel(titleColumn, entry.values?.[titleColumn.id] ?? {}) : "";
                const rest = orderedColumns(openList)
                  .filter((column) => column.id !== titleColumn?.id)
                  // Ja/Nein: angehakt als Spaltenname («Bezahlt»), sonst nichts
                  .map((column) => (column.value_type === "boolean"
                    ? (isEmptyValue(column, entry.values?.[column.id]) ? "" : column.title)
                    : valueLabel(column, entry.values?.[column.id] ?? {})))
                  .filter(Boolean)
                  .join(" · ");
                return (
                  <MobileListRow
                    key={entry.id}
                    onClick={() => setEntryForm(entry)}
                    leading={titleColumn?.value_type === "participant" && first ? <MobileAvatar name={first} size="sm" /> : undefined}
                    label={
                      <span className="mobile-row-stack">
                        <span className="mobile-row-title">{first || t("table.noValue")}</span>
                        <span className="mobile-row-meta">{rest || t("table.noValue")}</span>
                      </span>
                    }
                    trailing={missingRequired(openList.columns, entry.values ?? {}).length ? <Badge variant="warning">{t("table.missing")}</Badge> : undefined}
                  />
                );
              })}
            </div>
          </div>
        ) : (
          <MobileEmpty title={t("table.emptyMessage")} />
        )}
        {totals.length ? (
          <div className="mobile-section">
            <p className="muted num">
              {t("table.sumLabel", { count: listEntries.length })}: {totals.join(" · ")}
            </p>
          </div>
        ) : null}
        <div className="mobile-section">
          <MobileDesktopHint text={tMobile("lists.historyHint")} email={session?.user?.email} />
        </div>
        <MobileFab label={tMobile("lists.entryFab")} onClick={() => setEntryForm("new")} />

        {listActions ? (
          <MobileActionSheet
            title={openList.name}
            onClose={() => setListActions(false)}
            actions={[
              { label: t("edit"), onClick: () => setListForm(openList) },
              ...(openList.system_key ? [] : [{ label: t("deleteList"), onClick: () => void deleteList(openList), danger: true }]),
            ]}
          />
        ) : null}
        {listForm && Sheets ? <Sheets.ListFormSheet list={listForm === "new" ? null : listForm} entries={entries[openList.id] ?? []} onClose={() => setListForm(null)} onSaved={(saved) => {
          setLists((current) => current.map((item) => (item.id === saved.id ? saved : item)));
          setListForm(null);
        }} /> : null}
        {entryForm && Sheets ? (
          <Sheets.EntrySheet
            list={openList}
            entry={entryForm === "new" ? null : entryForm}
            participants={participants}
            events={events}
            nextSortIndex={(entries[openList.id] ?? []).reduce((max, entry) => Math.max(max, entry.sort_index), -1) + 1}
            onClose={() => setEntryForm(null)}
            onSaved={(saved, created) => {
              setEntries((current) => ({
                ...current,
                [openList.id]: created ? [...(current[openList.id] ?? []), saved] : (current[openList.id] ?? []).map((item) => (item.id === saved.id ? saved : item)),
              }));
              setEntryForm(null);
            }}
            onDeleted={(id) => {
              setEntries((current) => ({ ...current, [openList.id]: (current[openList.id] ?? []).filter((item) => item.id !== id) }));
              setEntryForm(null);
            }}
          />
        ) : null}
      </div>
    );
  }

  return (
    <div className="mobile-page mobile-page-list">
      <MobileSubHeader title={t("pageTitle")} subtitle={t("pageDescriptionEmpty")} backLabel={tMobile("tabs.more")} onBack={openMore} />
      <div className="mobile-section">
        <SearchInput value={search} onChange={setSearch} placeholder={t("sidebar.searchPlaceholder")} />
      </div>
      {visibleLists.length > 0 ? (
        <div className="mobile-section">
          <div className="mobile-card mobile-list-card">
            {visibleLists.map((list) => (
              <MobileListRow
                key={list.id}
                onClick={() => {
                  setOpenListId(list.id);
                  setEntrySearch("");
                }}
                label={
                  <span className="mobile-row-stack">
                    <span className="mobile-row-title">{list.name}</span>
                    <span className="mobile-row-meta">
                      {t("columns.count", { count: list.columns.length })} · {t("sidebar.entryCount", { count: (entries[list.id] ?? []).length })}
                    </span>
                  </span>
                }
                trailing={<span className={list.is_active ? "mobile-cycle-pill" : "mobile-status-pill"}>{list.is_active ? t("formModal.active") : tMobile("lists.inactive")}</span>}
              />
            ))}
          </div>
        </div>
      ) : (
        <MobileEmpty title={lists.length ? t("sidebar.empty") : t("emptyState.title")} hint={lists.length ? undefined : t("emptyState.description")} />
      )}
      <MobileFab label={tMobile("lists.fab")} onClick={() => setListForm("new")} />
      {listForm && Sheets ? (
        <Sheets.ListFormSheet
          list={listForm === "new" ? null : listForm}
          onClose={() => setListForm(null)}
          onSaved={(saved, created) => {
            setLists((current) => (created ? [saved, ...current] : current.map((item) => (item.id === saved.id ? saved : item))));
            setEntries((current) => ({ ...current, [saved.id]: current[saved.id] ?? [] }));
            setListForm(null);
            if (created) setOpenListId(saved.id);
          }}
        />
      ) : null}
    </div>
  );
}
