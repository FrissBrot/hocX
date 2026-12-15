"use client";

import "@/app/styles/protocol-block-dialogs.css";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { KeywordInput } from "@/components/ui/keyword-input";
import { Modal } from "@/components/ui/modal";
import { ReorderButtons } from "@/components/ui/reorder-buttons";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { blockKind, type EventLinkField, isEditorBlockType } from "@/lib/protocol/block-kind";
import { eventLinkFields } from "@/lib/protocol/event-link-fields";
import { formatShortWeekdayDate } from "@/lib/utils/format";
import { optionsOf } from "@/lib/fields/field-values";
import type { EventSummary, ListColumn, ParticipantSummary, ProtocolElement, StructuredListDefinition } from "@/types/api";

// Einstellungen eines Blocks im Protokoll-Editor (1.16). Wird erst beim Öffnen nachgeladen
// (import() im Editor, Budget der Protokollseite). Jede Änderung speichert sofort (API PATCH
// /protocol-element-blocks/{id}/settings) und gilt nur in diesem Protokoll.

type Block = ProtocolElement["blocks"][number];

export type BlockSettingsPatch = {
  block_title?: string;
  export_visible?: boolean;
  title_as_subtitle?: boolean;
  todo_due_tag_filter?: string;
  event_filter?: Record<string, unknown>;
  event_display?: Record<string, boolean>;
  todo_default_participant_id?: string;
  event_id?: string;
  event_fields?: EventLinkField[];
  editable?: boolean;
  list_id?: string;
  list_display?: Record<string, unknown>;
};

type Props = {
  block: Block;
  templateHref: string | null;
  onClose: () => void;
  onSave: (patch: BlockSettingsPatch) => Promise<boolean>;
  onReset: () => Promise<void>;
  /** Teil 2: Personen (Standard-Person), Listen, verknüpfter Termin und «Termin wechseln» */
  participants?: ParticipantSummary[];
  lists?: StructuredListDefinition[];
  linkedEvent?: EventSummary;
  onChangeEvent?: () => void;
};

const EVENT_COLUMNS = [
  "event_show_date",
  "event_show_end_date",
  "event_show_title",
  "event_show_tag",
  "event_show_tag_colors",
  "event_show_description",
  "event_show_location",
  "event_show_organizers",
  "event_show_participant_count",
] as const;

/** Typbezeichnung wie im Blockkopf (protocols.blockType*). */
function blockTypeLabel(t: (key: string) => string, code: string): string {
  const labels: Record<string, string> = {
    event_link: t("editor.blocks.type.event_link"), list: t("editor.blocks.type.list"),
    text: t("blockTypeText"), static_text: t("blockTypeText"), todo: t("blockTypeTodo"), image: t("blockTypeImage"),
    event_list: t("eventsLabel"), form: t("blockTypeForm"), attendance: t("blockTypeAttendance"), matrix: t("blockTypeMatrix"),
    session_date: t("blockTypeSessionDate"), finance_balance: t("blockTypeFinanceBalance"),
    finance_transactions: t("blockTypeFinanceTransactions"), fine_list: t("blockTypeFineList"), chart: t("blockTypeChart"),
    entry_exit: t("blockTypeEntryExit"), bullet_list: t("blockTypeBulletList"), display: t("blockTypeDisplay"),
  };
  return labels[code] ?? code;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

export function ProtocolBlockSettings({
  block, templateHref, onClose, onSave, onReset, participants = [], lists = [], linkedEvent, onChangeEvent,
}: Props) {
  const t = useTranslations("protocols.editor.blocks");
  const tTypes = useTranslations("protocols");
  const tFields = useTranslations("templates.elementEditor");
  const locale = useLocale();
  const fieldConfig = useEventFieldConfig();
  const code = blockKind(block);
  const config = asRecord(block.configuration_snapshot_json);
  const editable = isEditorBlockType(code);
  const fromTemplate = block.origin !== "protocol";
  const [title, setTitle] = useState(block.block_title_snapshot ?? block.title_snapshot ?? "");
  const [dueTag, setDueTag] = useState(String(config.todo_due_tag_filter ?? ""));
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const filter = asRecord(config.event_filter);
  const range = asRecord(filter.range);
  const typeLabel = blockTypeLabel(tTypes, code);

  async function save(patch: BlockSettingsPatch) {
    setState("saving");
    setState((await onSave(patch)) ? "saved" : "error");
  }

  function saveFilter(next: Record<string, unknown>) {
    void save({ event_filter: { ...filter, ...next } });
  }

  const pdfSection = (
    <fieldset className="protocol-block-settings-group">
      <legend className="field-label">{t("settings.output")}</legend>
      <label className="checkbox-row">
        <input type="checkbox" checked={block.export_visible_snapshot} onChange={(e) => void save({ export_visible: e.target.checked })} />
        <span>{t("settings.exportVisible")}</span>
      </label>
      <span className="field-help">{t("settings.exportVisibleHelp")}</span>
      {editable ? (
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={config.title_as_subtitle !== false}
            onChange={(e) => void save({ title_as_subtitle: e.target.checked })}
          />
          <span>{t("settings.titleAsSubtitle")}</span>
        </label>
      ) : null}
    </fieldset>
  );

  return (
    <Modal open onClose={onClose} title={t("settings.title", { type: typeLabel })} description={title || undefined}>
      <div className="grid">
        {fromTemplate && editable ? (
          <div>
            <p className="field-help">{t("settings.fromTemplate")}</p>
            {block.config_customized ? (
              <button type="button" className="button-secondary u-justify-self-start" onClick={() => void onReset().then(() => setState("saved"))}>
                {t("settings.reset")}
              </button>
            ) : null}
          </div>
        ) : null}
        {!fromTemplate ? <p className="field-help">{t("settings.onlyHere")}</p> : null}
        {!editable ? (
          <StatusBanner tone="info" message={t("settings.templateOnly")} />
        ) : null}
        {!editable && templateHref ? (
          <a className="button-secondary u-justify-self-start" href={templateHref}>{t("settings.changeInTemplate")}</a>
        ) : null}

        {editable ? (
          <label className="field-stack">
            <span className="field-label">{t("settings.blockTitle")}</span>
            <input
              value={title}
              maxLength={200}
              onChange={(e) => setTitle(e.target.value)}
              onBlur={() => { if (title !== (block.block_title_snapshot ?? block.title_snapshot ?? "")) void save({ block_title: title }); }}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); (e.target as HTMLInputElement).blur(); } }}
            />
            <span className="field-help">{t("settings.blockTitleHelp")}</span>
          </label>
        ) : null}

        {code === "image" ? <p className="field-help">{t("settings.imageHelp")}</p> : null}

        {code === "todo" ? (
          <label className="field-stack">
            <span className="field-label">{t("settings.dueTag")}</span>
            <input
              value={dueTag}
              maxLength={200}
              onChange={(e) => setDueTag(e.target.value)}
              onBlur={() => { if (dueTag !== String(config.todo_due_tag_filter ?? "")) void save({ todo_due_tag_filter: dueTag }); }}
            />
            <span className="field-help">{t("settings.dueTagHelp")}</span>
          </label>
        ) : null}

        {code === "todo" ? (
          <label className="field-stack">
            <span className="field-label">{t("settings.defaultPerson")}</span>
            <SearchableSelect
              options={participants}
              getId={(participant) => participant.id}
              getLabel={(participant) => participant.display_name}
              value={typeof config.todo_default_participant_id === "string" ? config.todo_default_participant_id : null}
              onChange={(participant) => void save({ todo_default_participant_id: participant?.id ?? "" })}
              nullLabel={t("settings.defaultPersonNone")}
            />
            <span className="field-help">{t("settings.defaultPersonHelp")}</span>
          </label>
        ) : null}

        {code === "event_link" ? (
          <EventLinkSettings
            fields={eventLinkFields(config.event_fields)}
            fieldLabel={(field) => fieldConfig.label(field, tFields(`eventField.${field}`))}
            isHidden={fieldConfig.hidden}
            eventLabel={linkedEvent ? [linkedEvent.title, formatShortWeekdayDate(linkedEvent.event_date, locale), linkedEvent.location].filter(Boolean).join(" · ") : t("eventLink.unavailable")}
            canChange={block.origin === "protocol" && Boolean(onChangeEvent)}
            onChangeEvent={onChangeEvent}
            editable={block.is_editable_snapshot}
            onSave={save}
          />
        ) : null}

        {code === "list" ? (
          <ListSettings
            config={config}
            listId={(() => { const raw = String(config.linked_list_id ?? ""); return block.public_reference_ids?.lists?.[raw] ?? raw; })()}
            lists={lists}
            canChange={block.origin === "protocol"}
            onSave={save}
          />
        ) : null}

        {code === "event_list" ? (
          <>
            <fieldset className="protocol-block-settings-group">
              <legend className="field-label">{t("settings.whichEvents")}</legend>
              <label className="field-stack">
                <span className="field-label">{t("settings.range")}</span>
                <Select value={String(range.mode ?? "all")} onChange={(e) => saveFilter({ range: { ...range, mode: e.target.value } })}>
                  <option value="future">{t("settings.rangeFuture")}</option>
                  <option value="past">{t("settings.rangePast")}</option>
                  <option value="all">{t("settings.rangeAll")}</option>
                  <option value="window">{t("settings.rangeWindow")}</option>
                </Select>
              </label>
              {range.mode === "window" ? (
                <div className="two-col">
                  <label className="field-stack">
                    <span className="field-label">{t("settings.windowStart")}</span>
                    <input
                      type="number"
                      inputMode="numeric"
                      defaultValue={Number(range.start_days ?? 0)}
                      onBlur={(e) => saveFilter({ range: { ...range, start_days: Number(e.target.value) || 0 } })}
                    />
                  </label>
                  <label className="field-stack">
                    <span className="field-label">{t("settings.windowEnd")}</span>
                    <input
                      type="number"
                      inputMode="numeric"
                      defaultValue={Number(range.end_days ?? 14)}
                      onBlur={(e) => saveFilter({ range: { ...range, end_days: Number(e.target.value) || 0 } })}
                    />
                  </label>
                </div>
              ) : null}
              <div className="field-stack">
                <span className="field-label" aria-hidden="true">{t("settings.tags")}</span>
                <KeywordInput
                  label={t("settings.tags")}
                  value={Array.isArray(filter.tags) ? (filter.tags as string[]) : []}
                  onChange={(tags) => saveFilter({ tags })}
                />
              </div>
              <div className="two-col">
                <label className="field-stack">
                  <span className="field-label">{t("settings.limit")}</span>
                  <input
                    type="number"
                    inputMode="numeric"
                    min={1}
                    max={500}
                    defaultValue={filter.limit == null ? "" : Number(filter.limit)}
                    onBlur={(e) => saveFilter({ limit: e.target.value ? Math.min(500, Math.max(1, Number(e.target.value))) : null })}
                  />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("settings.sort")}</span>
                  <Select value={String(filter.sort ?? "asc")} onChange={(e) => saveFilter({ sort: e.target.value })}>
                    <option value="asc">{t("settings.sortAsc")}</option>
                    <option value="desc">{t("settings.sortDesc")}</option>
                  </Select>
                </label>
              </div>
              <label className="checkbox-row">
                <input type="checkbox" checked={filter.include_holidays === true} onChange={(e) => saveFilter({ include_holidays: e.target.checked })} />
                <span>{t("settings.holidays")}</span>
              </label>
            </fieldset>
            <fieldset className="protocol-block-settings-group">
              <legend className="field-label">{t("settings.columns")}</legend>
              {EVENT_COLUMNS.map((key) => (
                <label className="checkbox-row" key={key}>
                  <input
                    type="checkbox"
                    checked={config[key] === true || (config[key] === undefined && ["event_show_date", "event_show_title", "event_show_tag"].includes(key))}
                    onChange={(e) => void save({ event_display: { [key]: e.target.checked } })}
                  />
                  <span>{t(`settings.column.${key}`)}</span>
                </label>
              ))}
              <label className="checkbox-row">
                <input type="checkbox" checked={config.event_gray_past !== false} onChange={(e) => void save({ event_display: { event_gray_past: e.target.checked } })} />
                <span>{t("settings.grayPast")}</span>
              </label>
              <label className="checkbox-row">
                <input type="checkbox" checked={config.event_show_cancelled === true} onChange={(e) => void save({ event_display: { event_show_cancelled: e.target.checked } })} />
                <span>{t("settings.showCancelled")}</span>
              </label>
            </fieldset>
          </>
        ) : null}

        {pdfSection}
        <p className="field-help" aria-live="polite">
          {state === "saving" ? t("settings.saving") : state === "error" ? t("settings.failed") : state === "saved" ? t("settings.saved") : t("settings.autosave")}
        </p>
      </div>
    </Modal>
  );
}

/** Termin verknüpfen: Termin, Felder (Auswahl, Reihenfolge, eigene Beschriftung), bearbeitbar. */
function EventLinkSettings({
  fields, fieldLabel, isHidden, eventLabel, canChange, onChangeEvent, editable, onSave,
}: {
  fields: EventLinkField[];
  fieldLabel: (field: string) => string;
  isHidden: (field: string) => boolean;
  eventLabel: string;
  canChange: boolean;
  onChangeEvent?: () => void;
  editable: boolean;
  onSave: (patch: BlockSettingsPatch) => Promise<void>;
}) {
  const t = useTranslations("protocols.editor.blocks");
  const [draft, setDraft] = useState(fields);
  const shown = draft.filter((entry) => !isHidden(entry.field));

  function commit(next: EventLinkField[]) {
    setDraft(next);
    void onSave({ event_fields: next.filter((entry) => entry.enabled) });
  }

  function move(from: number, to: number) {
    const source = shown[from];
    const target = shown[to];
    if (!source || !target) return;
    const next = [...draft];
    const a = next.indexOf(source);
    const b = next.indexOf(target);
    [next[a], next[b]] = [next[b], next[a]];
    commit(next);
  }

  return (
    <>
      <div className="field-stack">
        <span className="field-label">{t("eventLink.event")}</span>
        <div className="protocol-link-chosen">
          <span className="protocol-link-text"><strong>{eventLabel}</strong></span>
          {canChange ? <button type="button" className="button-secondary" onClick={onChangeEvent}>{t("eventLink.change")}</button> : null}
        </div>
      </div>
      <fieldset className="protocol-block-settings-group">
        <legend className="field-label">{t("eventLink.fields")}</legend>
        <span className="field-help">{t("eventLink.fieldsHelp")}</span>
        <ul className="protocol-link-field-list">
          {shown.map((entry, index) => (
            <li key={entry.field} className="protocol-link-field-row">
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={entry.enabled}
                  onChange={(e) => commit(draft.map((item) => (item.field === entry.field ? { ...item, enabled: e.target.checked } : item)))}
                />
                <span>{fieldLabel(entry.field)}</span>
              </label>
              {entry.enabled ? (
                <input
                  className="protocol-link-field-label"
                  aria-label={t("eventLink.ownLabel", { field: fieldLabel(entry.field) })}
                  placeholder={t("eventLink.ownLabelPlaceholder")}
                  maxLength={80}
                  value={entry.label}
                  onChange={(e) => setDraft(draft.map((item) => (item.field === entry.field ? { ...item, label: e.target.value } : item)))}
                  onBlur={() => commit(draft)}
                />
              ) : null}
              <ReorderButtons itemKey={`event-field:${entry.field}`} name={fieldLabel(entry.field)} index={index} count={shown.length} onMove={move} />
            </li>
          ))}
        </ul>
      </fieldset>
      <fieldset className="protocol-block-settings-group">
        <legend className="field-label">{t("eventLink.editing")}</legend>
        <label className="checkbox-row">
          <input type="checkbox" checked={editable} onChange={(e) => void onSave({ editable: e.target.checked })} />
          <span>{t("eventLink.editable")}</span>
        </label>
        <span className="field-help">{t("eventLink.editableHelp")}</span>
      </fieldset>
    </>
  );
}

/** Liste anzeigen: Liste, Darstellung, Spalten, Gruppieren, Sortieren, Filter, Leere hervorheben. */
function ListSettings({
  config, listId, lists, canChange, onSave,
}: {
  config: Record<string, unknown>;
  /** Öffentliche ID der Liste (Konfiguration speichert die interne) */
  listId: string;
  lists: StructuredListDefinition[];
  canChange: boolean;
  onSave: (patch: BlockSettingsPatch) => Promise<void>;
}) {
  const t = useTranslations("protocols.editor.blocks");
  const snapshot = asRecord(config.list_snapshot);
  const definition = lists.find((list) => list.id === listId);
  const columns = (Array.isArray(snapshot.columns) ? snapshot.columns : definition?.columns ?? []) as ListColumn[];
  const visible = Array.isArray(config.linked_list_visible_columns) ? (config.linked_list_visible_columns as string[]) : null;
  const ordered = visible
    ? [...visible.map((id) => columns.find((column) => column.id === id)).filter((column): column is ListColumn => Boolean(column)), ...columns.filter((column) => !visible.includes(column.id))]
    : columns;
  const isShown = (id: string) => !visible || visible.includes(id);
  const [filterText, setFilterText] = useState(String(config.linked_list_filter_text ?? ""));
  const filterColumn = columns.find((column) => column.id === config.linked_list_filter_column);
  const display = (patch: Record<string, unknown>) => void onSave({ list_display: patch });

  function setVisible(next: string[]) {
    display({ visible_columns: next.length === columns.length && next.every((id, index) => id === columns[index]?.id) ? null : next });
  }

  function move(from: number, to: number) {
    const next = [...ordered];
    [next[from], next[to]] = [next[to], next[from]];
    setVisible(next.map((column) => column.id).filter(isShown));
  }

  return (
    <>
      <label className="field-stack">
        <span className="field-label">{t("list.list")}</span>
        <SearchableSelect
          options={lists}
          getId={(list) => list.id}
          getLabel={(list) => list.name}
          value={definition ? definition.id : null}
          placeholder={String(snapshot.name ?? "") || t("list.choose")}
          disabled={!canChange}
          onChange={(list) => { if (list && list.id !== listId) void onSave({ list_id: list.id }); }}
        />
        {!canChange ? <span className="field-help">{t("list.fromTemplate")}</span> : null}
      </label>
      <label className="field-stack">
        <span className="field-label">{t("list.display")}</span>
        <Select value={String(config.linked_list_display ?? "")} onChange={(e) => display({ display: e.target.value || null })}>
          <option value="">{t("list.displayAuto")}</option>
          <option value="table">{t("list.displayTable")}</option>
          <option value="assignment">{t("list.displayAssignment")}</option>
        </Select>
        <span className="field-help">{t("list.displayHelp")}</span>
      </label>
      <fieldset className="protocol-block-settings-group">
        <legend className="field-label">{t("list.columns")}</legend>
        <ul className="protocol-link-field-list">
          {ordered.map((column, index) => (
            <li key={column.id} className="protocol-link-field-row">
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={isShown(column.id)}
                  onChange={(e) => setVisible(ordered.map((item) => item.id).filter((id) => (id === column.id ? e.target.checked : isShown(id))))}
                />
                <span>{column.title}</span>
              </label>
              <ReorderButtons itemKey={`list-column:${column.id}`} name={column.title} index={index} count={ordered.length} onMove={move} />
            </li>
          ))}
        </ul>
      </fieldset>
      <fieldset className="protocol-block-settings-group">
        <legend className="field-label">{t("list.order")}</legend>
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("list.groupBy")}</span>
            <Select value={String(config.linked_list_group_by ?? "")} onChange={(e) => display({ group_by: e.target.value || null })}>
              <option value="">{t("list.none")}</option>
              {columns.map((column) => <option key={column.id} value={column.id}>{column.title}</option>)}
            </Select>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("list.sortBy")}</span>
            <Select value={String(config.linked_list_sort_by ?? "")} onChange={(e) => display({ sort_by: e.target.value || null })}>
              <option value="">{t("list.none")}</option>
              {columns.map((column) => <option key={column.id} value={column.id}>{column.title}</option>)}
            </Select>
          </label>
        </div>
        {config.linked_list_sort_by ? (
          <label className="field-stack">
            <span className="field-label">{t("list.sortDirection")}</span>
            <Select value={String(config.linked_list_sort_direction ?? "asc")} onChange={(e) => display({ sort_direction: e.target.value })}>
              <option value="asc">{t("list.sortAsc")}</option>
              <option value="desc">{t("list.sortDesc")}</option>
            </Select>
          </label>
        ) : null}
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("list.filterColumn")}</span>
            <Select
              value={String(config.linked_list_filter_column ?? "")}
              onChange={(e) => { setFilterText(""); display({ filter_column: e.target.value || null, filter_text: null, filter_option_id: null, filter_bool: null }); }}
            >
              <option value="">{t("list.none")}</option>
              {columns.map((column) => <option key={column.id} value={column.id}>{column.title}</option>)}
            </Select>
          </label>
          {filterColumn?.value_type === "choice" ? (
            <label className="field-stack">
              <span className="field-label">{t("list.filterOption")}</span>
              <Select value={String(config.linked_list_filter_option_id ?? "")} onChange={(e) => display({ filter_option_id: e.target.value || null })}>
                <option value="">{t("list.filterAll")}</option>
                {optionsOf(filterColumn).map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
              </Select>
            </label>
          ) : filterColumn?.value_type === "boolean" ? (
            <label className="field-stack">
              <span className="field-label">{t("list.filterBool")}</span>
              <Select
                value={config.linked_list_filter_bool === true ? "yes" : config.linked_list_filter_bool === false ? "no" : ""}
                onChange={(e) => display({ filter_bool: e.target.value ? e.target.value === "yes" : null })}
              >
                <option value="">{t("list.filterAll")}</option>
                <option value="yes">{t("list.filterYes")}</option>
                <option value="no">{t("list.filterNo")}</option>
              </Select>
            </label>
          ) : (
            <label className="field-stack">
              <span className="field-label">{t("list.filterText")}</span>
              <input
                value={filterText}
                maxLength={200}
                disabled={!config.linked_list_filter_column}
                onChange={(e) => setFilterText(e.target.value)}
                onBlur={() => { if (filterText !== String(config.linked_list_filter_text ?? "")) display({ filter_text: filterText || null }); }}
              />
            </label>
          )}
        </div>
        <label className="checkbox-row">
          <input type="checkbox" checked={config.linked_list_highlight_empty === true} onChange={(e) => display({ highlight_empty: e.target.checked })} />
          <span>{t("list.highlightEmpty")}</span>
        </label>
        {columns.some((column) => column.value_type === "number") ? (
          <label className="checkbox-row">
            <input type="checkbox" checked={config.linked_list_show_totals === true} onChange={(e) => display({ show_totals: e.target.checked })} />
            <span>{t("list.showTotals")}</span>
          </label>
        ) : null}
        <span className="field-help">{t("list.entriesLive")}</span>
      </fieldset>
    </>
  );
}
