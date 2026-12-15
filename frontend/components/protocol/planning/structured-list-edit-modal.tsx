"use client";

import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StructuredListTable } from "@/components/lists/structured-list-table";
import {
  EventSummary,
  ListValues,
  ParticipantSummary,
  StructuredListDefinition,
  StructuredListEntry,
} from "@/types/api";
import { Select } from "@/components/ui/select";

/** Spalten-Key der Liste oder "" (keine Gruppierung/Sortierung) */
type SortColumn = string;

type EntryPayload = {
  sort_index: number;
  values: ListValues;
};

type StructuredListEditModalProps = {
  open: boolean;
  onClose: () => void;
  definition: StructuredListDefinition;
  entries: StructuredListEntry[];
  availableParticipants: ParticipantSummary[];
  availableEvents: EventSummary[];
  groupByColumn: SortColumn;
  /** Sichtbare Spalten des Blocks (Spalten-Keys), sonst alle */
  visibleColumns?: string[] | null;
  sortByColumn: SortColumn;
  sortDirection: "asc" | "desc";
  onChangeGroupBy: (value: SortColumn) => void;
  onChangeSortBy: (value: SortColumn) => void;
  onChangeSortDirection: (value: "asc" | "desc") => void;
  onCreateEntry: (payload: EntryPayload) => Promise<boolean>;
  onUpdateEntry: (entryId: string, payload: Partial<EntryPayload>) => Promise<boolean>;
  onDeleteEntry: (entryId: string) => Promise<void>;
};

/**
 * Planning-mode ("geplant") popup for editing the list behind a "Tabelle aus Liste"
 * block. Reuses the exact same StructuredListTable + callbacks that used to render
 * inline in the protocol editor — only the sort/group controls and the editable
 * table now live here instead of inline, analogous to the Listen-Tab editor.
 */
export function StructuredListEditModal({
  open,
  onClose,
  definition,
  entries,
  availableParticipants,
  availableEvents,
  groupByColumn,
  visibleColumns = null,
  sortByColumn,
  sortDirection,
  onChangeGroupBy,
  onChangeSortBy,
  onChangeSortDirection,
  onCreateEntry,
  onUpdateEntry,
  onDeleteEntry,
}: StructuredListEditModalProps) {
  const t = useTranslations("protocols");
  const listColOptions: { value: SortColumn; label: string }[] = [...definition.columns]
    .sort((left, right) => left.sort_index - right.sort_index)
    .map((column) => ({ value: column.id, label: column.title }));

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={definition.name}
      eyebrow={t("editListTitle")}
      size="l"
      icon="list"
      footerStart={t("editListAutosave")}
      footer={
        <div className="modal-footer-actions">
          <button type="button" className="button-primary" onClick={onClose}>{t("editListDone")}</button>
        </div>
      }
    >
      <div className="list-block-config-bar">
        <label className="list-block-config-item">
          <span className="list-block-config-label">{t("groupByLabel")}</span>
          <SearchableSelect
            options={listColOptions}
            getId={(o) => o.value}
            getLabel={(o) => o.label}
            value={groupByColumn || null}
            nullLabel={t("noGrouping")}
            onChange={(o) => onChangeGroupBy(o ? o.value : "")}
          />
        </label>
        <label className="list-block-config-item">
          <span className="list-block-config-label">{t("sortLabel")}</span>
          <SearchableSelect
            options={listColOptions}
            getId={(o) => o.value}
            getLabel={(o) => o.label}
            value={sortByColumn || null}
            nullLabel={t("manualLabel")}
            onChange={(o) => onChangeSortBy(o ? o.value : "")}
          />
        </label>
        <label className="list-block-config-item">
          <Select
            value={sortDirection}
            disabled={!sortByColumn}
            onChange={(e) => onChangeSortDirection(e.target.value === "desc" ? "desc" : "asc")}
          >
            <option value="asc">A–Z</option>
            <option value="desc">Z–A</option>
          </Select>
        </label>
      </div>
      <StructuredListTable
        definition={definition}
        entries={entries}
        availableParticipants={availableParticipants}
        availableEvents={availableEvents}
        editable
        fullWidth
        emptyMessage={t("noListEntriesYet")}
        groupByColumn={groupByColumn}
        visibleColumns={visibleColumns}
        sortByColumn={sortByColumn}
        sortDirection={sortDirection}
        onCreateEntry={onCreateEntry}
        onUpdateEntry={onUpdateEntry}
        onDeleteEntry={onDeleteEntry}
      />
      <StatusBanner tone="info" message={t("editListLive")} />
    </Modal>
  );
}
