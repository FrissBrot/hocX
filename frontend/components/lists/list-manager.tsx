"use client";

import { DocumentExportDialog } from "@/components/documents/export-dialog";
import { listDeleteErrorMessage } from "@/components/lists/list-delete-error";
import { ListSourceFiles } from "@/components/lists/list-source-files";
import { type ListImportHandoff, takeListImportHandoff } from "@/lib/lists/import-handoff";
import { ListCircleBadge, useBoundListErrorMessage } from "@/components/lists/list-circle-badge";
import { useParticipantSelectable } from "@/contexts/participant-date-context";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/ui/empty-state";
import { StructuredListTable } from "@/components/lists/structured-list-table";
import { EntryAssignmentActions } from "@/components/lists/entry-assignment-actions";
import { HistoricalEditConfirmModal, HistoricalViewBanner, ReconstructionBanner } from "@/components/ui/historical-view-banner";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { formatDate } from "@/lib/utils/format";
import { SearchInput } from "@/components/ui/search-input";
import { browserApiFetch } from "@/lib/api/client";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { useHistoricalList } from "@/lib/hooks/use-historical-list";
import { listFieldErrorMessage } from "@/lib/lists/list-errors";
import { displayText, missingRequired, optionsOf } from "@/lib/fields/field-values";
import { Select } from "@/components/ui/select";
import {
  EventSummary,
  ParticipantSummary,
  StructuredListDefinition,
  StructuredListEntry,
  ListValues,
  ListCircleBinding,
} from "@/types/api";

type ListManagerProps = {
  initialLists: StructuredListDefinition[];
  initialEntriesByList: Record<string, StructuredListEntry[]>;
  availableParticipants: ParticipantSummary[];
  availableEvents: EventSummary[];
  /** Liste, die beim Öffnen gewählt wird (?open=<id>, z. B. aus der globalen Suche) */
  autoOpenId?: string | null;
  /** «Abgeschlossene Daten ändern» (history.edit, 1.13): historische Ansichten freischalten. */
  canEditHistory?: boolean;
  /** Kreise aus Listen (1.16): welche Listen Lesekreise steuern (GET /api/list-circle-bindings) */
  circleBindings?: ListCircleBinding[];
  /** «Lesekreise verwalten»: Link in die Verwaltung am Kennzeichen */
  canManageCircles?: boolean;
};

// «Neue Liste aus Datei» (1.16) erst beim Öffnen nachladen (Budget der Listen-Seite)
type FromFileDialogComponent = typeof import("@/components/lists/list-from-file-dialog").ListFromFileDialog;
// Dialog «Liste erstellen/bearbeiten» (1.17: mit Spalten-Einstellungen) erst beim Öffnen laden
type DefinitionDialogComponent = typeof import("@/components/lists/list-definition-dialog").ListDefinitionDialog;
// Import (1.15; 1.17 mit Feldtypen und Fehlerzeilen) ebenfalls erst beim Öffnen laden
type ImportDialogComponent = typeof import("@/components/lists/list-import-dialog").ListImportDialog;
type BatchesModalComponent = typeof import("@/components/lists/list-import-batches-modal").ListImportBatchesModal;
type ImportFlowComponent = typeof import("@/components/lists/list-import-flow").ListImportFlow;

// Gemeinsam mit Mobil (list-delete-error.ts); hier weiterhin erreichbar (Tests)
export { listDeleteErrorMessage };


export function ListManager({
  initialLists,
  initialEntriesByList,
  availableParticipants,
  availableEvents,
  autoOpenId = null,
  canEditHistory = false,
  circleBindings = [],
  canManageCircles = false,
}: ListManagerProps) {
  const isParticipantSelectable = useParticipantSelectable();
  const t = useTranslations("lists");
  const showToast = useToast();
  const confirm = useConfirm();
  const boundListError = useBoundListErrorMessage();
  const tCircles = useTranslations("listsCircles");
  const bindingOf = (listId: string | null | undefined) => circleBindings.find((binding) => binding.list_id === listId) ?? null;
  // Gebundene Liste: Schreiben verlangt eine frische Bestätigung (Step-up-Dialog mit diesem Text)
  const stepUpFor = (listId: string) => (bindingOf(listId) ? { stepUpDescription: tCircles("stepUp") } : {});
  const [lists, setLists] = useState(initialLists);
  const [entriesByList, setEntriesByList] = useState(initialEntriesByList);
  const [selectedListId, setSelectedListId] = useState<string | null>(
    (autoOpenId && initialLists.some((definition) => definition.id === autoOpenId) ? autoOpenId : initialLists[0]?.id) ?? null
  );
  // Erneut gesucht, während /lists schon offen ist: neue ?open=-Liste wählen
  useEffect(() => {
    if (autoOpenId && lists.some((definition) => definition.id === autoOpenId)) setSelectedListId(autoOpenId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoOpenId]);
  const [search, setSearch] = useState("");
  const [onlyUnassigned, setOnlyUnassigned] = useState(false);
  // 1.17: unvollständige Einträge (Pflicht), Filter nach Auswahl/Ja-Nein, Sortierung per Spaltenkopf
  const [onlyIncomplete, setOnlyIncomplete] = useState(false);
  const [typeFilter, setTypeFilter] = useState("");
  const [sort, setSort] = useState<{ column: string; direction: "asc" | "desc" } | null>(null);
  const [dialogFor, setDialogFor] = useState<StructuredListDefinition | "new" | null>(null);

  const [exportOpen, setExportOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [FromFileDialog, setFromFileDialog] = useState<FromFileDialogComponent | null>(null);
  const [ImportDialog, setImportDialog] = useState<ImportDialogComponent | null>(null);
  // Importe einer Liste mit «Rückgängig» (1.20, T6); undoBatch öffnet direkt die Rückfrage
  const [BatchesModal, setBatchesModal] = useState<BatchesModalComponent | null>(null);
  const [batchesFor, setBatchesFor] = useState<{ listId: string; undoBatchId: string | null } | null>(null);
  // Übernahme aus «Dateien» bzw. dem Assistenten (1.20): Quelle kommt über die Übergabe (lib/lists/import-handoff.ts)
  const [ImportFlow, setImportFlow] = useState<ImportFlowComponent | null>(null);
  const [handoff, setHandoff] = useState<ListImportHandoff | null>(null);
  useEffect(() => {
    if (typeof window === "undefined" || new URLSearchParams(window.location.search).get("import") !== "handoff") return;
    const next = takeListImportHandoff();
    window.history.replaceState(null, "", window.location.pathname);
    if (!next) return;
    void import("@/components/lists/list-import-flow").then((loaded) => {
      setImportFlow(() => loaded.ListImportFlow);
      setHandoff(next);
    });
  }, []);
  const [fromFileOpen, setFromFileOpen] = useState(false);
  const [DefinitionDialog, setDefinitionDialog] = useState<DefinitionDialogComponent | null>(null);

  const selectedList = useMemo(
    () => lists.find((definition) => definition.id === selectedListId) ?? null,
    [lists, selectedListId]
  );

  const historical = useHistoricalList(selectedListId);
  const isHistorical = historical.mode === "historical";
  const isReconstructing = historical.mode === "reconstructing";
  const isLive = historical.mode === "live";
  const [showUnlockConfirm, setShowUnlockConfirm] = useState(false);
  const [isConfirmingReconstruction, setIsConfirmingReconstruction] = useState(false);
  const displayedDefinition = isLive ? selectedList : historical.definition;
  const displayedEntries = isLive ? entriesByList[selectedList?.id ?? ""] ?? [] : historical.entries;

  function isUnassigned(entry: StructuredListEntry) {
    if (!displayedDefinition) return false;
    return displayedDefinition.columns.some((column) => {
      const value = entry.values?.[column.id] ?? {};
      return column.value_type === "participant" ? !value.participant_id
        : column.value_type === "participants" ? !Array.isArray(value.participant_ids) || !value.participant_ids.length
        : column.value_type === "event" ? !value.event_id : false;
    });
  }
  const isIncomplete = (entry: StructuredListEntry) =>
    Boolean(displayedDefinition) && missingRequired(displayedDefinition!.columns, entry.values ?? {}).length > 0;
  const unassignedCount = displayedEntries.filter(isUnassigned).length;
  const showUnassignedFilter = unassignedCount > 0 || onlyUnassigned;
  const incompleteCount = displayedEntries.filter(isIncomplete).length;
  const showIncompleteFilter = incompleteCount > 0 || onlyIncomplete;
  // Filter nach Typ: Auswahl-Spalten je Option, Ja/Nein-Spalten Ja oder Nein (Wert «<art>:<spalte>:<wert>»)
  const filterColumns = (displayedDefinition?.columns ?? []).filter((column) => column.value_type === "choice" || column.value_type === "boolean");
  const [filterKind, filterColumn, filterValue] = typeFilter.split(":");
  const matchesTypeFilter = (entry: StructuredListEntry) => {
    if (!typeFilter) return true;
    const value = entry.values?.[filterColumn] ?? {};
    if (filterKind === "bool") return (value.bool_value === true) === (filterValue === "1");
    return value.option_id === filterValue;
  };
  const visibleEntries = displayedEntries.filter((entry) => {
    if (onlyUnassigned && !isUnassigned(entry)) return false;
    if (onlyIncomplete && !isIncomplete(entry)) return false;
    if (!matchesTypeFilter(entry)) return false;
    const query = search.trim().toLocaleLowerCase();
    if (!query) return true;
    const typed = (displayedDefinition?.columns ?? []).map((column) => displayText(column, entry.values?.[column.id], { yes: t("table.yes") }));
    const searchable = Object.values(entry.values ?? {}).map((value) => {
      const ids = Array.isArray(value.participant_ids) ? value.participant_ids : [value.participant_id];
      return [value.participant_name, ...(Array.isArray(value.participant_names) ? value.participant_names : []),
        ...availableParticipants.filter((p) => ids.includes(p.id)).map((p) => p.display_name),
        availableEvents.find((event) => event.id === value.event_id)?.title].join(" ");
    }).concat(typed).join(" ");
    return searchable.toLocaleLowerCase().includes(query);
  });
  // Spaltenkopf: aufsteigend -> absteigend -> eigene Reihenfolge
  const cycleSort = (column: string) => setSort((current) =>
    current?.column !== column ? { column, direction: "asc" } : current.direction === "asc" ? { column, direction: "desc" } : null);

  // Knopf beim Nachladen nicht sperren: er behält so den Fokus, den der Dialog nach dem Schliessen zurückgibt
  async function openDefinitionDialog(target: StructuredListDefinition | "new") {
    if (!DefinitionDialog) {
      const loaded = await import("@/components/lists/list-definition-dialog");
      setDefinitionDialog(() => loaded.ListDefinitionDialog);
    }
    setDialogFor(target);
  }

  function openCreate() {
    void openDefinitionDialog("new");
  }

  // Knopf beim Nachladen nicht sperren: er behält so den Fokus, den der Dialog nach dem Schliessen zurückgibt
  async function openFromFile() {
    if (!FromFileDialog) {
      const loaded = await import("@/components/lists/list-from-file-dialog");
      setFromFileDialog(() => loaded.ListFromFileDialog);
    }
    setFromFileOpen(true);
  }

  function openImport() {
    void import("@/components/lists/list-import-dialog").then((loaded) => {
      setImportDialog(() => loaded.ListImportDialog);
      setImportOpen(true);
    });
  }

  function openBatches(listId: string, undoBatchId: string | null = null) {
    void import("@/components/lists/list-import-batches-modal").then((loaded) => {
      setBatchesModal(() => loaded.ListImportBatchesModal);
      setBatchesFor({ listId, undoBatchId });
    });
  }

  function openEdit(definition: StructuredListDefinition) {
    setSelectedListId(definition.id);
    void openDefinitionDialog(definition);
  }

  async function handleSaved(saved: StructuredListDefinition, created: boolean) {
    setLists((current) => (created ? [saved, ...current] : current.map((item) => (item.id === saved.id ? saved : item))));
    setEntriesByList((current) => ({ ...current, [saved.id]: current[saved.id] ?? [] }));
    if (!created) await reloadEntries(saved.id);
    setSelectedListId(saved.id);
    setDialogFor(null);
    showToast(created ? t("toasts.listCreated") : t("toasts.listSaved"), "success");
  }

  async function reloadEntries(listId: string) {
    const entries = await browserApiFetch<StructuredListEntry[]>(`/api/lists/${listId}/entries`);
    setEntriesByList((current) => ({ ...current, [listId]: entries }));
  }

  async function deleteDefinition(listId: string) {
    const ok = await confirm({
      message: t("toasts.deleteListConfirm"),
      tone: "danger",
      confirmLabel: t("toasts.deleteLabel")
    });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/lists/${listId}`, { method: "DELETE" });
      const remainingLists = lists.filter((item) => item.id !== listId);
      setLists(remainingLists);
      setEntriesByList((current) => {
        const next = { ...current };
        delete next[listId];
        return next;
      });
      setSelectedListId((current) => (current === listId ? (remainingLists[0]?.id ?? null) : current));
      showToast(t("toasts.listDeleted"), "success");
    } catch (error) {
      showToast(listDeleteErrorMessage(error, t) ?? boundListError(error) ?? (error instanceof Error ? error.message : t("toasts.listDeleteFailed")), "error");
    }
  }

  const columnsOf = (listId: string) => lists.find((item) => item.id === listId)?.columns ?? [];

  async function createEntry(listId: string, payload: { sort_index: number; values: ListValues }) {
    try {
      const created = await browserApiFetch<StructuredListEntry>(`/api/lists/${listId}/entries`, {
        method: "POST",
        body: JSON.stringify(payload),
        ...stepUpFor(listId),
      });
      setEntriesByList((current) => ({
        ...current,
        [listId]: [...(current[listId] ?? []), created].sort((left, right) => left.sort_index - right.sort_index),
      }));
      showToast(t("toasts.entryCreated"), "success");
      return true;
    } catch (error) {
      showToast(boundListError(error) ?? listFieldErrorMessage(error, columnsOf(listId), t) ?? (error instanceof Error ? error.message : t("toasts.entryCreateFailed")), "error");
      return false;
    }
  }

  async function updateEntry(
    listId: string,
    entryId: string,
    payload: Partial<{ sort_index: number; values: ListValues }>
  ) {
    try {
      const updated = await browserApiFetch<StructuredListEntry>(`/api/list-entries/${entryId}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
        ...stepUpFor(listId),
      });
      setEntriesByList((current) => ({
        ...current,
        [listId]: (current[listId] ?? []).map((entry) => (entry.id === entryId ? updated : entry)),
      }));
      showToast(t("toasts.entrySaved"), "success");
      return true;
    } catch (error) {
      showToast(boundListError(error) ?? listFieldErrorMessage(error, columnsOf(listId), t) ?? (error instanceof Error ? error.message : t("toasts.entrySaveFailed")), "error");
      return false;
    }
  }

  async function deleteEntry(listId: string, entryId: string) {
    const ok = await confirm({
      message: t("toasts.deleteEntryConfirm"),
      tone: "danger",
      confirmLabel: t("toasts.deleteLabel")
    });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/list-entries/${entryId}`, { method: "DELETE", ...stepUpFor(listId) });
      setEntriesByList((current) => ({
        ...current,
        [listId]: (current[listId] ?? []).filter((entry) => entry.id !== entryId),
      }));
      showToast(t("toasts.entryDeleted"), "success");
    } catch (error) {
      showToast(boundListError(error) ?? (error instanceof Error ? error.message : t("toasts.entryDeleteFailed")), "error");
    }
  }

  async function updateHistoricalEntry(
    entryId: string,
    payload: Partial<{ sort_index: number; values: ListValues }>
  ) {
    if (!historical.editUnlocked) {
      setShowUnlockConfirm(true);
      return false;
    }
    try {
      await historical.saveHistoricalEntry(entryId, payload);
      showToast(t("toasts.historicalEntrySaved"), "success");
      return true;
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.historicalEntrySaveFailed"), "error");
      return false;
    }
  }

  async function deleteHistoricalEntry(entryId: string) {
    if (!historical.editUnlocked) {
      setShowUnlockConfirm(true);
      return;
    }
    const ok = await confirm({
      message: t("toasts.deleteHistoricalEntryConfirm"),
      tone: "danger",
      confirmLabel: t("toasts.removeLabel")
    });
    if (!ok) return;
    try {
      await historical.deleteHistoricalEntry(entryId);
      showToast(t("toasts.historicalEntryRemoved"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.entryRemoveFailed"), "error");
    }
  }

  // Reconstruction-mode edits stay purely local (no network call) until "Bestätigen" -
  // see useHistoricalList.confirmReconstruction.
  async function updateDraftEntry(
    entryId: string,
    payload: Partial<{ sort_index: number; values: ListValues }>
  ) {
    historical.updateDraftEntry(entryId, payload);
    return true;
  }

  async function deleteDraftEntry(entryId: string) {
    const ok = await confirm({
      message: t("toasts.deleteDraftEntryConfirm"),
      tone: "danger",
      confirmLabel: t("toasts.removeLabel")
    });
    if (!ok) return;
    historical.deleteDraftEntry(entryId);
  }

  async function confirmReconstruction() {
    setIsConfirmingReconstruction(true);
    try {
      await historical.confirmReconstruction();
      showToast(t("toasts.snapshotCreated"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.snapshotCreateFailed"), "error");
    } finally {
      setIsConfirmingReconstruction(false);
    }
  }

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">{lists.length === 0 ? t("pageDescriptionEmpty") : t("pageDescription")}</p>
        </div>
        {lists.length > 0 ? (
          <span data-help-id="lists.from_file">
            <ActionMenu
              ariaLabel={t("newList")}
              icon={<>{t("newList")} ▾</>}
              triggerClassName="button-primary"
              items={[
                { label: t("newListEmpty"), onClick: openCreate },
                { label: t("newListFromFile"), onClick: () => void openFromFile() },
              ]}
            />
          </span>
        ) : null}
      </div>
      {lists.length === 0 ? (
        <EmptyState
          title={t("emptyState.title")}
          description={t("emptyState.description")}
          actions={
            <>
              <button type="button" className="button-primary" onClick={openCreate}>
                {t("newList")}
              </button>
              <button type="button" className="button-secondary" data-help-id="lists.from_file" onClick={() => void openFromFile()}>
                {t("newListFromFile")}
              </button>
            </>
          }
          hint={t("emptyState.hint")}
        />
      ) : (
      <div className="list-manager-layout">

        <div className="list-manager-tabs" role="tablist" aria-label={t("pageTitle")}>
          {lists.map((definition) => (
            <button type="button" role="tab" key={definition.id}
              aria-selected={selectedListId === definition.id}
              aria-controls="list-manager-panel"
              className={`tabs-trigger${selectedListId === definition.id ? " tabs-trigger-active" : ""}`}
              onClick={() => { setSelectedListId(definition.id); setSearch(""); setOnlyUnassigned(false); setOnlyIncomplete(false); setTypeFilter(""); setSort(null); }}>
              {definition.name} <span className="muted">{(entriesByList[definition.id] ?? []).length}</span>
              {!definition.is_active && <Badge variant="neutral">{t("inactive")}</Badge>}
              {definition.system_key ? <Badge variant="info">{t("profile.systemBadge")}</Badge> : null}
              {(definition.classification ?? 1) > 1 ? <ClassificationBadge level={definition.classification ?? 2} /> : null}
              {definition.review_hint ? <Badge variant="warning">{t("classification.reviewHint")}</Badge> : null}
              <span className="list-manager-dot" aria-hidden="true" />
            </button>
          ))}
        </div>

        {/* Right: content */}
        <div className="list-manager-content" id="list-manager-panel" role="tabpanel">
          {selectedList ? (
            <div className="grid">

              {isHistorical && historical.cycleYear !== null && (
                <HistoricalViewBanner
                  cycleConfigName={historical.cycleConfigName ?? ""}
                  cycleYear={historical.cycleYear}
                  isEdited={historical.isEdited}
                  editUnlocked={historical.editUnlocked}
                  canUnlock={canEditHistory}
                  onRequestUnlock={() => setShowUnlockConfirm(true)}
                />
              )}

              {isReconstructing && historical.cycleYear !== null && (
                <ReconstructionBanner
                  cycleConfigName={historical.cycleConfigName ?? ""}
                  cycleYear={historical.cycleYear}
                  source={historical.reconstructSource}
                  isConfirming={isConfirmingReconstruction}
                  onConfirm={() => void confirmReconstruction()}
                  onCancel={historical.cancelReconstruction}
                />
              )}

              {!isLive && !historical.isLoading && !historical.definition ? (
                <p className="muted">
                  {isReconstructing
                    ? t("noDataForReconstruct")
                    : t("notFoundInCycle")}
                </p>
              ) : (
                displayedDefinition && (
                  <StructuredListTable
                    key={`${selectedList.id}-${historical.mode}-${historical.cycleConfigId}-${historical.cycleYear}`}
                    definition={displayedDefinition}
                    masterList
                    heading={
                      <div className="list-manager-filter">
                        <SearchInput value={search} onChange={setSearch} placeholder={t("searchList", { name: displayedDefinition.name })} />
                        {showUnassignedFilter && <button type="button" className={`button-secondary${onlyUnassigned ? " list-manager-filter-active" : ""}`} aria-pressed={onlyUnassigned} onClick={() => setOnlyUnassigned((value) => !value)}><span className="list-manager-dot" />{t("unassigned", { count: unassignedCount })}</button>}
                        {showIncompleteFilter && <button type="button" className={`button-secondary${onlyIncomplete ? " list-manager-filter-active" : ""}`} aria-pressed={onlyIncomplete} onClick={() => setOnlyIncomplete((value) => !value)}><span className="list-manager-dot" />{t("incomplete", { count: incompleteCount })}</button>}
                        {filterColumns.length ? (
                          <Select aria-label={t("typeFilter.label")} className="list-manager-type-filter" value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}>
                            <option value="">{t("typeFilter.all")}</option>
                            {filterColumns.map((column) => (
                              <optgroup key={column.id} label={column.title}>
                                {column.value_type === "boolean" ? (
                                  <>
                                    <option value={`bool:${column.id}:1`}>{t("typeFilter.yes", { title: column.title })}</option>
                                    <option value={`bool:${column.id}:0`}>{t("typeFilter.no", { title: column.title })}</option>
                                  </>
                                ) : optionsOf(column).map((option) => (
                                  <option key={option.id} value={`opt:${column.id}:${option.id}`}>{t("typeFilter.option", { title: column.title, label: option.label })}</option>
                                ))}
                              </optgroup>
                            ))}
                          </Select>
                        ) : null}
                        <span className="muted">{displayedDefinition.description} · {t("sidebar.entryCount", { count: displayedEntries.length })}{displayedDefinition.updated_at ? ` · ${t("changed", { date: formatDate(displayedDefinition.updated_at) })}` : ""}</span>
                        {isLive ? <ListSourceFiles listId={selectedList.id} /> : null}
                        {isLive ? <ListCircleBadge binding={bindingOf(selectedList.id)} canManageCircles={canManageCircles} /> : null}
                      </div>
                    }
                    headingActions={
                      <>
                  {(
                    <SearchableSelect
                      options={[
                        { id: "live", label: t("currentView"), cycle: null },
                        ...historical.availableCycles.map((cycle) => ({
                          id: `${cycle.cycle_config_id}:${cycle.cycle_year}`,
                          label: `${cycle.cycle_config_name} ${cycle.cycle_year}${cycle.has_snapshot ? ` ${t("viewOption.historical")}` : ` ${t("viewOption.noSnapshot")}`}`,
                          cycle,
                        })),
                      ]}
                      getId={(option) => option.id}
                      getLabel={(option) => option.label}
                      value={isLive ? "live" : `${historical.cycleConfigId}:${historical.cycleYear}`}
                      triggerProps={{ "aria-label": t("viewOption.viewAriaLabel") }}
                      onChange={(option) => {
                        if (!option) return;
                        if (option.cycle) {
                          historical.switchToHistorical(option.cycle.cycle_config_id, option.cycle.cycle_year, option.cycle.has_snapshot);
                        } else {
                          historical.switchToLive();
                        }
                      }}
                    />
                  )}
                  {isLive && <span data-help-id="lists.columns"><ActionMenu items={[
                    { label: t("export"), onClick: () => setExportOpen(true) },
                    { label: t("import.action"), onClick: openImport },
                    { label: t("import.batches"), onClick: () => openBatches(selectedList.id) },
                    { label: t("edit"), onClick: () => openEdit(selectedList) },
                    // Funktions-Liste (1.17, P3): nicht löschbar, Rolle wandert in den Einstellungen
                    ...(selectedList.system_key ? [] : [{ label: t("deleteList"), danger: true, onClick: () => void deleteDefinition(selectedList.id) }]),
                  ]} /></span>}
                      </>
                    }
                    highlightDepartedParticipants={isLive}
                    entries={displayedEntries}
                    visibleEntryIds={visibleEntries.map((entry) => entry.id)}
                    showTotals
                    sortByColumn={sort?.column ?? ""}
                    sortDirection={sort?.direction ?? "asc"}
                    onHeaderSort={cycleSort}
                    availableParticipants={availableParticipants}
                    availableEvents={availableEvents}
                    fullWidth
                    editable={isLive || isReconstructing || historical.editUnlocked}
                    allowCreate={isLive}
                    onCreateEntry={
                      isLive
                        ? (payload) => createEntry(selectedList.id, payload)
                        : async () => {
                            showToast(t("noNewEntries"), "error");
                            return false;
                          }
                    }
                    onUpdateEntry={
                      isLive
                        ? (entryId, payload) => updateEntry(selectedList.id, entryId, payload)
                        : isReconstructing
                          ? updateDraftEntry
                          : updateHistoricalEntry
                    }
                    onDeleteEntry={
                      isLive
                        ? (entryId) => deleteEntry(selectedList.id, entryId)
                        : isReconstructing
                          ? deleteDraftEntry
                          : deleteHistoricalEntry
                    }
                    entryActions={
                      isLive && selectedList.show_in_profile
                        ? (entryId) => (
                            <EntryAssignmentActions
                              listId={selectedList.id}
                              entryId={entryId}
                              stepUp={stepUpFor(selectedList.id)}
                              onChanged={() => void reloadEntries(selectedList.id)}
                            />
                          )
                        : undefined
                    }
                  />
                )
              )}
            </div>
          ) : (
            <p className="muted">{t("selectListPrompt")}</p>
          )}
        </div>
      </div>
      )}

      {exportOpen && selectedListId && (
        <DocumentExportDialog open={exportOpen} onClose={() => setExportOpen(false)} context={{ documentType: "list", params: { list_id: selectedListId } }} />
      )}

      {ImportDialog && importOpen && selectedList && (
        <ImportDialog
          open={importOpen}
          onClose={() => setImportOpen(false)}
          definition={selectedList}
          availableParticipants={availableParticipants}
          availableEvents={availableEvents}
          onImported={(result) => {
            // Neu angelegte Personen kennt die Seite noch nicht: dann ganz neu laden
            if (result.people_created > 0) window.location.reload();
            else void reloadEntries(selectedList.id);
          }}
          onUndo={(batchId) => openBatches(selectedList.id, batchId)}
        />
      )}

      {ImportFlow && handoff ? (
        <ImportFlow
          source={handoff.source}
          initialName={handoff.initialName}
          initialTypes={handoff.initialTypes}
          origin={handoff.origin}
          availableParticipants={availableParticipants}
          availableEvents={availableEvents}
          onClose={() => setHandoff(null)}
          onCreated={(result) => {
            handoff.onCreated?.(result);
            window.location.assign(`/lists?open=${encodeURIComponent(result.listId)}`);
          }}
        />
      ) : null}

      {BatchesModal && batchesFor ? (
        <BatchesModal
          open
          onClose={() => setBatchesFor(null)}
          listId={batchesFor.listId}
          listName={lists.find((item) => item.id === batchesFor.listId)?.name ?? ""}
          undoBatchId={batchesFor.undoBatchId}
          onUndone={() => void reloadEntries(batchesFor.listId)}
        />
      ) : null}

      {FromFileDialog && fromFileOpen ? (
        <FromFileDialog
          open={fromFileOpen}
          onClose={() => setFromFileOpen(false)}
          availableParticipants={availableParticipants}
          availableEvents={availableEvents}
          onCreated={(result) => {
            // Neue Liste samt Einträgen (und ggf. neuen Personen) vom Server: Seite mit der Liste neu laden
            window.location.assign(`/lists?open=${encodeURIComponent(result.list_id)}`);
          }}
        />
      ) : null}

      {DefinitionDialog && dialogFor ? (
        <DefinitionDialog
          definition={dialogFor === "new" ? null : dialogFor}
          entries={dialogFor === "new" ? [] : entriesByList[dialogFor.id] ?? []}
          binding={dialogFor === "new" ? null : bindingOf(dialogFor.id)}
          onClose={() => setDialogFor(null)}
          onSaved={handleSaved}
          onClassificationChanged={(saved) => setLists((current) => current.map((item) => (item.id === saved.id ? { ...item, classification: saved.classification, can_lower: saved.can_lower, review_hint: saved.review_hint } : item)))}
        />
      ) : null}

      <HistoricalEditConfirmModal
        open={showUnlockConfirm}
        onCancel={() => setShowUnlockConfirm(false)}
        onConfirm={(reason) => {
          historical.unlockEditing(reason);
          setShowUnlockConfirm(false);
        }}
      />
    </div>
  );
}
