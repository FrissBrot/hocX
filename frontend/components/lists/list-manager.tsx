"use client";

import { DocumentExportDialog } from "@/components/documents/export-dialog";
import { ListImportDialog } from "@/components/lists/list-import-dialog";
import { ListCircleBadge, ListCircleNotice, useBoundListErrorMessage } from "@/components/lists/list-circle-badge";
import { useParticipantSelectable } from "@/contexts/participant-date-context";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/ui/empty-state";
import { ListColumnTypeMenu } from "@/components/lists/list-column-type-menu";
import { ListRoleChips } from "@/components/lists/list-role-chips";
import { ListValueTypeIcon } from "@/components/lists/list-value-type-icon";
import { StructuredListTable } from "@/components/lists/structured-list-table";
import { HistoricalEditConfirmModal, HistoricalViewBanner, ReconstructionBanner } from "@/components/ui/historical-view-banner";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { formatDate } from "@/lib/utils/format";
import { SearchInput } from "@/components/ui/search-input";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { Switch } from "@/components/ui/switch";
import { HelpPopover } from "@/components/ui/help-popover";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { useHistoricalList } from "@/lib/hooks/use-historical-list";
import { reorderKeyDown } from "@/lib/a11y/reorder";
import { labelColumnOf, responsibleColumnOf } from "@/lib/lists/list-display";
import { ColumnFormState, createListDefinition, isPersonType, ListSaveRequest, MAX_COLUMNS, newLocalId, updateListDefinition } from "@/lib/lists/save-list";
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

type ListDefinitionFormState = {
  name: string;
  description: string;
  columns: ColumnFormState[];
  /** localId der Spalten mit Rolle «Bezeichnung» bzw. «Verantwortliche» */
  labelColumn: string;
  responsibleColumn: string;
  is_active: boolean;
  is_group_source: boolean;
};



// «Neue Liste aus Datei» (1.16) erst beim Öffnen nachladen (Budget der Listen-Seite)
type FromFileDialogComponent = typeof import("@/components/lists/list-from-file-dialog").ListFromFileDialog;

type ListUsage = { kind: "element" | "protocol"; name: string; number?: string };

/** 409 beim Löschen: Fundstellen nennen statt nur «noch verknüpft» (Audit 07, U4). */
export function listDeleteErrorMessage(error: unknown, t: TFunc): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail as { code?: string; usages?: ListUsage[] } | undefined;
  if (detail?.code !== "list_in_use" || !Array.isArray(detail.usages)) return null;
  const places = detail.usages
    .map((usage) => (usage.kind === "protocol" ? t("usage.protocol", { number: usage.number ?? usage.name }) : t("usage.element", { name: usage.name })))
    .join(", ");
  return t("toasts.listInUse", { places });
}

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

function initialFormState(t: TFunc): ListDefinitionFormState {
  return {
    name: "",
    description: "",
    columns: [
      { localId: newLocalId(), title: t("defaultColumnOne"), value_type: "text" },
      { localId: newLocalId(), title: t("defaultColumnTwo"), value_type: "text" },
    ],
    labelColumn: "",
    responsibleColumn: "",
    is_active: true,
    is_group_source: false,
  };
}

function formFromDefinition(definition: StructuredListDefinition): ListDefinitionFormState {
  const columns = [...definition.columns]
    .sort((left, right) => left.sort_index - right.sort_index)
    .map((column) => ({ localId: column.id, id: column.id, title: column.title, value_type: column.value_type, savedType: column.value_type }));
  return {
    name: definition.name,
    description: definition.description ?? "",
    columns,
    // Rolle, die genau der automatischen Wahl entspricht, als «Automatisch» zeigen (neue Listen
    // bekommen die Rollen beim Anlegen explizit gesetzt)
    labelColumn: definition.label_column_id && definition.label_column_id !== labelColumnOf(definition.columns, null)?.id ? definition.label_column_id : "",
    responsibleColumn: definition.responsible_column_id && definition.responsible_column_id !== responsibleColumnOf(definition.columns, null)?.id ? definition.responsible_column_id : "",
    is_active: definition.is_active,
    is_group_source: definition.is_group_source ?? false,
  };
}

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
  const [modalOpen, setModalOpen] = useState(false);
  const [editingListId, setEditingListId] = useState<string | null>(null);
  const [form, setForm] = useState(() => initialFormState(t));
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const [exportOpen, setExportOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [FromFileDialog, setFromFileDialog] = useState<FromFileDialogComponent | null>(null);
  const [fromFileOpen, setFromFileOpen] = useState(false);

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
  const unassignedCount = displayedEntries.filter(isUnassigned).length;
  const showUnassignedFilter = unassignedCount > 0 || onlyUnassigned;
  const visibleEntries = displayedEntries.filter((entry) => {
    if (onlyUnassigned && !isUnassigned(entry)) return false;
    const query = search.trim().toLocaleLowerCase();
    if (!query) return true;
    const searchable = Object.values(entry.values ?? {}).map((value) => {
      const ids = Array.isArray(value.participant_ids) ? value.participant_ids : [value.participant_id];
      return [value.text_value, value.participant_name, ...(Array.isArray(value.participant_names) ? value.participant_names : []),
        ...availableParticipants.filter((p) => ids.includes(p.id)).map((p) => p.display_name),
        availableEvents.find((event) => event.id === value.event_id)?.title].join(" ");
    }).join(" ");
    return searchable.toLocaleLowerCase().includes(query);
  });

  function openCreate() {
    setEditingListId(null);
    setForm(initialFormState(t));
    setAdvancedOpen(false);
    setModalOpen(true);
  }

  // Knopf beim Nachladen nicht sperren: er behält so den Fokus, den der Dialog nach dem Schliessen zurückgibt
  async function openFromFile() {
    if (!FromFileDialog) {
      const loaded = await import("@/components/lists/list-from-file-dialog");
      setFromFileDialog(() => loaded.ListFromFileDialog);
    }
    setFromFileOpen(true);
  }

  function openEdit(definition: StructuredListDefinition) {
    setEditingListId(definition.id);
    setSelectedListId(definition.id);
    setForm(formFromDefinition(definition));
    // Abweichende Rollen gleich zeigen, sonst bleibt der Bereich zu
    setAdvancedOpen(Boolean(definition.label_column_id && definition.label_column_id !== labelColumnOf(definition.columns, null)?.id)
      || Boolean(definition.responsible_column_id && definition.responsible_column_id !== responsibleColumnOf(definition.columns, null)?.id));
    setModalOpen(true);
  }

  async function saveDefinition(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const saved = editingListId ? await saveExistingDefinition(editingListId) : await createDefinition();
      if (!saved) return;
      setLists((current) =>
        editingListId ? current.map((item) => (item.id === saved.id ? saved : item)) : [saved, ...current]
      );
      setEntriesByList((current) => ({ ...current, [saved.id]: current[saved.id] ?? [] }));
      if (editingListId) await reloadEntries(saved.id);
      setSelectedListId(saved.id);
      setModalOpen(false);
      showToast(editingListId ? t("toasts.listSaved") : t("toasts.listCreated"), "success");
    } catch (error) {
      showToast(boundListError(error) ?? (error instanceof Error ? error.message : t("toasts.listSaveFailed")), "error");
    }
  }

  async function reloadEntries(listId: string) {
    const entries = await browserApiFetch<StructuredListEntry[]>(`/api/lists/${listId}/entries`);
    setEntriesByList((current) => ({ ...current, [listId]: entries }));
  }

  function saveRequest(): ListSaveRequest {
    return {
      name: form.name,
      description: form.description,
      is_active: form.is_active,
      is_group_source: form.is_group_source,
      columns: form.columns,
      labelColumn: form.labelColumn,
      responsibleColumn: form.responsibleColumn,
    };
  }

  function createDefinition() {
    return createListDefinition(saveRequest());
  }

  function saveExistingDefinition(listId: string) {
    const original = lists.find((item) => item.id === listId);
    if (!original) return Promise.resolve(null);
    return updateListDefinition(original, saveRequest(), {
      confirmRemove: (column, usages) => confirm({
        message: usages.length
          ? t("columns.deleteConfirmUsed", { title: column.title, places: usages.map((usage) => usage.label).join(", ") })
          : t("columns.deleteConfirm", { title: column.title }),
        tone: "danger",
        confirmLabel: t("columns.deleteLabel"),
      }),
      confirmRetype: (titles) => confirm({
        message: t("columns.typeChangeConfirm", { titles: titles.join(", ") }),
        tone: "danger",
        confirmLabel: t("columns.typeChangeLabel"),
      }),
    });
  }

  function updateColumn(localId: string, patch: Partial<ColumnFormState>) {
    setForm((current) => {
      const columns = current.columns.map((column) => (column.localId === localId ? { ...column, ...patch } : column));
      const typeOf = (id: string) => columns.find((column) => column.localId === id)?.value_type;
      const label = current.labelColumn && typeOf(current.labelColumn) && !isPersonType(typeOf(current.labelColumn)!) ? current.labelColumn : "";
      const responsible = current.responsibleColumn && typeOf(current.responsibleColumn) && isPersonType(typeOf(current.responsibleColumn)!) ? current.responsibleColumn : "";
      return { ...current, columns, labelColumn: label, responsibleColumn: responsible };
    });
  }

  function removeColumn(localId: string) {
    setForm((current) => ({
      ...current,
      columns: current.columns.filter((column) => column.localId !== localId),
      labelColumn: current.labelColumn === localId ? "" : current.labelColumn,
      responsibleColumn: current.responsibleColumn === localId ? "" : current.responsibleColumn,
    }));
  }

  function addColumn() {
    setForm((current) => ({
      ...current,
      columns: [...current.columns, { localId: newLocalId(), title: t("columns.newTitle", { number: current.columns.length + 1 }), value_type: "text" }],
    }));
  }

  function moveColumnTo(from: number, to: number) {
    setForm((current) => {
      if (to < 0 || to >= current.columns.length || from === to) return current;
      const columns = [...current.columns];
      const [moved] = columns.splice(from, 1);
      columns.splice(to, 0, moved);
      return { ...current, columns };
    });
  }

  // «Erweitert: Rollen der Spalten» (1.13): leer = «Automatisch · <erste passende Spalte>»
  const roleColumns = form.columns.map((column, index) => ({ id: column.localId, value_type: column.value_type, sort_index: index, title: column.title }));
  const labelOptions = form.columns.filter((column) => !isPersonType(column.value_type)).map(({ localId, title }) => ({ localId, title }));
  const responsibleOptions = form.columns.filter((column) => isPersonType(column.value_type)).map(({ localId, title }) => ({ localId, title }));
  const autoLabel = labelColumnOf(roleColumns, null);
  const autoResponsible = responsibleColumnOf(roleColumns, null);
  const titleOfLocal = (localId: string) => form.columns.find((column) => column.localId === localId)?.title || t("columns.untitled");
  const roleText = (localId: string, auto: { title: string } | null) =>
    localId ? titleOfLocal(localId) : auto ? t("columns.roleAutoWith", { title: auto.title || t("columns.untitled") }) : t("columns.roleNoneAvailable");
  const roleSummary = t("formModal.advancedSummary", {
    label: roleText(form.labelColumn, autoLabel && !isPersonType(autoLabel.value_type) ? autoLabel : null),
    responsible: roleText(form.responsibleColumn, autoResponsible),
  });
  const retypedCount = form.columns.filter((column) => column.savedType && column.savedType !== column.value_type).length;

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
      showToast(boundListError(error) ?? (error instanceof Error ? error.message : t("toasts.entryCreateFailed")), "error");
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
      showToast(boundListError(error) ?? (error instanceof Error ? error.message : t("toasts.entrySaveFailed")), "error");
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
              onClick={() => { setSelectedListId(definition.id); setSearch(""); setOnlyUnassigned(false); }}>
              {definition.name} <span className="muted">{(entriesByList[definition.id] ?? []).length}</span>
              {!definition.is_active && <Badge variant="neutral">{t("inactive")}</Badge>}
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
                        <span className="muted">{displayedDefinition.description} · {t("sidebar.entryCount", { count: displayedEntries.length })}{displayedDefinition.updated_at ? ` · ${t("changed", { date: formatDate(displayedDefinition.updated_at) })}` : ""}</span>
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
                  {isLive && <ActionMenu items={[
                    { label: t("export"), onClick: () => setExportOpen(true) },
                    { label: t("import.action"), onClick: () => setImportOpen(true) },
                    { label: t("edit"), onClick: () => openEdit(selectedList) },
                    { label: t("deleteList"), danger: true, onClick: () => void deleteDefinition(selectedList.id) },
                  ]} />}
                      </>
                    }
                    highlightDepartedParticipants={isLive}
                    entries={displayedEntries}
                    visibleEntryIds={visibleEntries.map((entry) => entry.id)}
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

      {importOpen && selectedList && (
        <ListImportDialog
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
        />
      )}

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

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editingListId ? t("formModal.editTitle") : t("formModal.createTitle")}
        description={t("formModal.description")}
        size="wide"
        className="list-definition-modal"
        footer={<div className="list-definition-footer">
          <span className={`list-definition-foot-note${retypedCount ? " list-definition-foot-note-warning" : ""}`}>
            {retypedCount ? t("formModal.retypedNote", { count: retypedCount }) : editingListId ? t("formModal.appliesNow") : null}
          </span>
          <div className="modal-actions"><button type="button" className="button-ghost" onClick={() => setModalOpen(false)}>{t("formModal.cancel")}</button>
            <button data-modal-save form="list-definition-form" type="submit" className="button-primary" disabled={!form.name.trim() || !form.columns.length || form.columns.some((column) => !column.title.trim())}>{editingListId ? t("formModal.save") : t("formModal.create")}</button></div>
        </div>}
      >
        <ModalSaveForm id="list-definition-form" className="list-definition-form" onSubmit={saveDefinition}>
          <div className="list-definition-layout">
            <div className="list-definition-main grid">
              {editingListId ? <ListCircleNotice binding={bindingOf(editingListId)} /> : null}
              <div className="two-col">
                <label className="field-stack"><span className="field-label">{t("formModal.name")}</span>
                  <input value={form.name} placeholder={t("formModal.namePlaceholder")} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} required />
                </label>
                <label className="field-stack"><span className="field-label">{t("formModal.description2")} · <span className="muted">{t("formModal.optional")}</span></span>
                  <input value={form.description} onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))} placeholder={t("formModal.descriptionPlaceholder")} />
                </label>
              </div>
              <section className="list-definition-columns-section" aria-labelledby="list-definition-columns-title">
                <div className="list-definition-section">
                  <h3 id="list-definition-columns-title" className="list-definition-section-title">{t("formModal.columns")}</h3>
                  <span className="list-definition-count">{t("columns.count", { count: form.columns.length })}</span>
                  <HelpPopover topic={t("formModal.dataType")} docs={{ page: "listen", anchor: "datentypen" }}>
                    {t("help.dataType")}
                  </HelpPopover>
                </div>
                <ol className="list-definition-columns">
                  {form.columns.map((column, index) => {
                    const retyped = Boolean(column.savedType && column.savedType !== column.value_type);
                    return (
                      <li className="list-definition-column-item" key={column.localId}>
                        <div className="list-definition-column-row">
                          <span className="list-definition-number" aria-hidden="true">{index + 1}</span>
                          <input
                            aria-label={t("columns.titleLabel", { number: index + 1 })}
                            aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
                            data-reorder-key={`list-column-${column.localId}`}
                            value={column.title}
                            placeholder={t("columns.titlePlaceholder")}
                            onChange={(event) => updateColumn(column.localId, { title: event.target.value })}
                            onKeyDown={(event) => reorderKeyDown(event, {
                              index,
                              count: form.columns.length,
                              move: moveColumnTo,
                              focusKey: `list-column-${column.localId}`,
                            })}
                            required
                          />
                          <ListColumnTypeMenu
                            value={column.value_type}
                            label={t("columns.typeLabel", { number: index + 1 })}
                            saved={Boolean(column.savedType)}
                            onChange={(type) => updateColumn(column.localId, { value_type: type })}
                          />
                          <ActionMenu
                            ariaLabel={t("columns.moreActions", { title: column.title || t("columns.untitled") })}
                            icon="⋯"
                            triggerClassName="button-icon-soft"
                            items={[
                              { label: t("columns.moveUpShort"), disabled: index === 0, onClick: () => moveColumnTo(index, index - 1) },
                              { label: t("columns.moveDownShort"), disabled: index === form.columns.length - 1, onClick: () => moveColumnTo(index, index + 1) },
                              { label: t("columns.removeShort"), danger: true, separatorBefore: true, disabled: form.columns.length <= 1, onClick: () => removeColumn(column.localId) },
                            ]}
                          />
                        </div>
                        {retyped ? (
                          <div className="list-definition-column-warning" role="status">
                            <span>{t("columns.typeChangeHint")}</span>
                            <button type="button" className="button-ghost" onClick={() => updateColumn(column.localId, { value_type: column.savedType! })}>{t("columns.undo")}</button>
                          </div>
                        ) : null}
                      </li>
                    );
                  })}
                </ol>
                <div className="list-definition-add">
                  <button type="button" className="button-secondary" disabled={form.columns.length >= MAX_COLUMNS} onClick={addColumn}>{t("columns.add")}</button>
                  {form.columns.length >= MAX_COLUMNS ? <span className="field-help">{t("columns.limit", { max: MAX_COLUMNS })}</span> : null}{/* i18n-ok: Vergleich, kein Text */}
                  <span className="field-help">{t("columns.reorderHint")}</span>
                </div>
              </section>
              <section className="list-definition-advanced">
                <button
                  type="button"
                  className="list-definition-advanced-toggle"
                  aria-expanded={advancedOpen}
                  aria-controls="list-definition-advanced-body"
                  onClick={() => setAdvancedOpen((current) => !current)}
                >
                  <span className="list-definition-advanced-chevron" aria-hidden="true">›</span>
                  <span className="list-definition-advanced-text">
                    <span className="list-definition-section-title">{t("formModal.advanced")}</span>
                    <span className="list-definition-advanced-summary">{roleSummary}</span>
                  </span>
                </button>
                {advancedOpen ? (
                  <div id="list-definition-advanced-body" className="list-definition-advanced-body">
                    <p className="field-help">{t("formModal.advancedIntro")}</p>
                    <div className="list-definition-roles">
                      <div className="list-definition-role-card">
                        <strong>{t("columns.roleLabel")}</strong>
                        <span className="field-help">{t("columns.roleLabelHelp")}</span>
                        <ListRoleChips
                          label={t("columns.roleLabel")}
                          options={labelOptions}
                          value={form.labelColumn}
                          autoTitle={autoLabel?.title ?? null}
                          emptyMessage={t("columns.noLabelColumn")}
                          onChange={(localId) => setForm((current) => ({ ...current, labelColumn: localId }))}
                        />
                      </div>
                      <div className="list-definition-role-card">
                        <strong>{t("columns.roleResponsible")}</strong>
                        <span className="field-help">{t("columns.roleResponsibleHelp")}</span>
                        <ListRoleChips
                          label={t("columns.roleResponsible")}
                          options={responsibleOptions}
                          value={form.responsibleColumn}
                          autoTitle={autoResponsible?.title ?? null}
                          emptyMessage={t("columns.noPersonColumn")}
                          onChange={(localId) => setForm((current) => ({ ...current, responsibleColumn: localId }))}
                        />
                      </div>
                    </div>
                  </div>
                ) : null}
              </section>
            </div>
            <aside className="list-definition-side" aria-label={t("formModal.sideLabel")}>
              <section className="list-definition-side-section" aria-labelledby="list-definition-preview-title">
                <h3 id="list-definition-preview-title" className="list-definition-side-title">{t("formModal.preview")}</h3>
                <div className="list-definition-preview"><table className="data-table"><thead><tr>{form.columns.map((column) => <th key={column.localId}><span className="list-definition-preview-head"><ListValueTypeIcon type={column.value_type} />{column.title}</span></th>)}</tr></thead>
                  <tbody>{[0, 1].map((row) => <tr key={row}>{form.columns.map((column) => <td key={column.localId}><span className={column.value_type === "text" ? "" : "list-definition-example"}>{t(`previewValues.${column.value_type}.${row}`)}</span></td>)}</tr>)}</tbody>
                </table></div>
                <span className="field-help">{t("formModal.previewHint")}</span>
              </section>
              <section className="list-definition-side-section" aria-labelledby="list-definition-settings-title">
                <h3 id="list-definition-settings-title" className="list-definition-side-title">{t("formModal.settings")}</h3>
                <Switch
                  checked={form.is_active}
                  onChange={(checked) => setForm((current) => ({ ...current, is_active: checked }))}
                  label={t("formModal.active")}
                  help={t("formModal.activeHelp")}
                />
                <Switch
                  checked={form.is_group_source}
                  onChange={(checked) => setForm((current) => ({ ...current, is_group_source: checked }))}
                  label={t("formModal.groupSource")}
                  help={t("help.groupSource")}
                />
              </section>
            </aside>
          </div>
        </ModalSaveForm>
      </Modal>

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
