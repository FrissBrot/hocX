"use client";

import "@/app/styles/editor-popups.css";

import { useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { KeywordInput } from "@/components/ui/keyword-input";
import { ActionIcon, type ActionIconKey } from "@/components/ui/action-icons";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { SidePanel } from "@/components/ui/side-panel";
import { Switch } from "@/components/ui/switch";
import { ReorderButtons } from "@/components/ui/reorder-buttons";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { blockKind, type EventLinkField, isEditorBlockType } from "@/lib/protocol/block-kind";
import { eventLinkFields } from "@/lib/protocol/event-link-fields";
import { formatShortWeekdayDate } from "@/lib/utils/format";
import { optionsOf } from "@/lib/fields/field-values";
import { PeopleSettings } from "@/components/protocol/protocol-block-people-settings";
import type { EventSummary, ListColumn, ParticipantSummary, ProtocolElement, StructuredListDefinition } from "@/types/api";

// Einstellungen eines Blocks im Protokoll-Editor (1.16; 1.17 im Seitenbereich rechts, Design «Popups
// im Editor»). Wird erst beim Öffnen nachgeladen (import() im Editor, Budget der Protokollseite). Jede Änderung speichert sofort (API PATCH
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
  /** Personen anzeigen (1.17, P4): source, circle_id, list_id, entry_id, columns, display, group_list_id, show_vacant, sort */
  people?: Record<string, unknown>;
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
    event_link: t("editor.blocks.type.event_link"), list: t("editor.blocks.type.list"), people: t("editor.blocks.type.people"),
    text: t("blockTypeText"), static_text: t("blockTypeText"), todo: t("blockTypeTodo"), image: t("blockTypeImage"),
    event_list: t("eventsLabel"), form: t("blockTypeForm"), attendance: t("blockTypeAttendance"), matrix: t("blockTypeMatrix"),
    session_date: t("blockTypeSessionDate"), finance_balance: t("blockTypeFinanceBalance"),
    finance_transactions: t("blockTypeFinanceTransactions"), finance_decision: t("blockTypeFinanceDecision"), fine_list: t("blockTypeFineList"), chart: t("blockTypeChart"),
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

  // Letzte Änderung für «Nochmals» nach einem Fehler
  const [lastPatch, setLastPatch] = useState<BlockSettingsPatch | null>(null);
  const headingId = useId();

  async function save(patch: BlockSettingsPatch) {
    setLastPatch(patch);
    setState("saving");
    setState((await onSave(patch)) ? "saved" : "error");
  }

  function saveFilter(next: Record<string, unknown>) {
    void save({ event_filter: { ...filter, ...next } });
  }

  const pdfSection = (
    <section className="popup-section" aria-labelledby={`${headingId}-output`}>
      <h3 className="popup-section-title" id={`${headingId}-output`}>{t("settings.output")}</h3>
      <Switch
        checked={block.export_visible_snapshot}
        onChange={(checked) => void save({ export_visible: checked })}
        label={t("settings.exportVisible")}
        help={t("settings.exportVisibleHelp")}
      />
      {editable ? (
        <Switch
          checked={config.title_as_subtitle !== false}
          onChange={(checked) => void save({ title_as_subtitle: checked })}
          label={t("settings.titleAsSubtitle")}
        />
      ) : null}
    </section>
  );

  // Herkunft unter dem Kopf (Design «Vorlagen-Block»): aus der Vorlage (mit Zurücksetzen), nur hier,
  // oder nur in der Vorlage einstellbar (mit «In der Vorlage ändern»)
  const notice = !editable ? (
    <p className="popup-origin">
      <span>{t("settings.templateOnly")}</span>
      {templateHref ? <a className="popup-link" href={templateHref}>{t("settings.changeInTemplate")}</a> : null}
    </p>
  ) : fromTemplate ? (
    <p className="popup-origin">
      <span>{t("settings.fromTemplate")}</span>
      {block.config_customized ? (
        <button type="button" className="popup-link" onClick={() => void onReset().then(() => setState("saved"))}>{t("settings.reset")}</button>
      ) : null}
    </p>
  ) : (
    <p className="popup-origin popup-origin-local">{t("settings.onlyHere")}</p>
  );

  const footer = (
    <>
      <span className="muted">{t("settings.autosave")}</span>
      <span aria-live="polite">
        {state === "saving" ? <span className="muted">{t("settings.saving")}</span>
          : state === "saved" ? <span className="popup-save-ok">{t("settings.saved")}</span>
            : state === "error" ? (
              <span className="popup-save-error">
                {t("settings.failed")}
                {lastPatch ? <> · <button type="button" className="popup-link" onClick={() => void save(lastPatch)}>{t("settings.retry")}</button></> : null}
              </span>
            ) : null}
      </span>
    </>
  );

  const blockName = title || typeLabel;
  return (
    <SidePanel
      title={t("settings.title", { type: typeLabel })}
      onClose={onClose}
      className="protocol-block-settings"
      header={
        <>
          <span className="field-label popup-kind"><ActionIcon name={blockIcon(code)} />{typeLabel}</span>
          <h2>{blockName}</h2>
        </>
      }
      notice={notice}
      footer={footer}
    >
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

        {code === "image" ? <StatusBanner tone="info" message={t("settings.imageHelp")} /> : null}

        {code === "todo" ? (
          <section className="popup-section" aria-labelledby={`${headingId}-todo`}>
            <h3 className="popup-section-title" id={`${headingId}-todo`}>{t("settings.newTodos")}</h3>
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
          </section>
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

        {code === "people" ? <PeopleSettings blockId={block.id} config={config} onSave={save} /> : null}

        {code === "event_list" ? (
          <>
            <section className="popup-section" aria-labelledby={`${headingId}-which`}>
              <h3 className="popup-section-title" id={`${headingId}-which`}>{t("settings.whichEvents")}</h3>
              <div className="field-stack">
                <span className="field-label" id={`${headingId}-range`}>{t("settings.range")}</span>
                <SegmentedControl
                  className="popup-segment-full"
                  aria-labelledby={`${headingId}-range`}
                  value={String(range.mode ?? "all")}
                  onChange={(mode) => saveFilter({ range: { ...range, mode } })}
                  options={[
                    { value: "future", label: t("settings.rangeFuture") },
                    { value: "past", label: t("settings.rangePast") },
                    { value: "all", label: t("settings.rangeAll") },
                    { value: "window", label: t("settings.rangeWindow") },
                  ]}
                />
              </div>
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
              <Switch checked={filter.include_holidays === true} onChange={(checked) => saveFilter({ include_holidays: checked })} label={t("settings.holidays")} />
            </section>
            <section className="popup-section" aria-labelledby={`${headingId}-columns`}>
              <h3 className="popup-section-title" id={`${headingId}-columns`}>{t("settings.columnsShort")} <small>{t("settings.columnsHelp")}</small></h3>
              <div className="popup-chips" role="group" aria-labelledby={`${headingId}-columns`}>
                {EVENT_COLUMNS.map((key) => {
                  const on = config[key] === true || (config[key] === undefined && ["event_show_date", "event_show_title", "event_show_tag"].includes(key));
                  return (
                    <button key={key} type="button" className="popup-chip" aria-pressed={on} onClick={() => void save({ event_display: { [key]: !on } })}>
                      {on ? <ActionIcon name="check" width={14} height={14} /> : null}
                      {t(`settings.column.${key}`)}
                    </button>
                  );
                })}
              </div>
            </section>
            <section className="popup-section" aria-labelledby={`${headingId}-look`}>
              <h3 className="popup-section-title" id={`${headingId}-look`}>{t("settings.appearance")}</h3>
              <Switch checked={config.event_gray_past !== false} onChange={(checked) => void save({ event_display: { event_gray_past: checked } })} label={t("settings.grayPast")} />
              <Switch checked={config.event_show_cancelled === true} onChange={(checked) => void save({ event_display: { event_show_cancelled: checked } })} label={t("settings.showCancelled")} />
            </section>
          </>
        ) : null}

        {pdfSection}
    </SidePanel>
  );
}

/** Symbol der Blockart im Kopf des Seitenbereichs */
function blockIcon(code: string): ActionIconKey {
  if (code === "event_link" || code === "event_list" || code === "session_date") return "calendar";
  if (code === "todo") return "task";
  if (code === "image") return "image";
  if (code === "list" || code === "bullet_list") return "list";
  if (code === "people") return "people";
  if (code === "matrix" || code === "form") return "grid";
  if (code === "finance_balance" || code === "finance_transactions" || code === "finance_decision" || code === "fine_list") return "receipt";
  return "protocol";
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
      <section className="popup-section" aria-label={t("eventLink.event")}>
        <h3 className="popup-section-title">{t("eventLink.event")}</h3>
        <div className="protocol-link-chosen">
          <ActionIcon name="calendar" />
          <span className="protocol-link-text"><strong>{eventLabel}</strong></span>
          {canChange ? <button type="button" className="popup-link" onClick={onChangeEvent}>{t("eventLink.change")}</button> : null}
        </div>
      </section>
      <section className="popup-section" aria-label={t("eventLink.fields")}>
        <h3 className="popup-section-title">{t("eventLink.fields")} <small>{t("eventLink.fieldsHelp")}</small></h3>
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
      </section>
      <section className="popup-section" aria-label={t("eventLink.editing")}>
        <h3 className="popup-section-title">{t("eventLink.editing")}</h3>
        <Switch checked={editable} onChange={(checked) => void onSave({ editable: checked })} label={t("eventLink.editable")} help={t("eventLink.editableHelp")} />
      </section>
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
  const ids = useId();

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
      <section className="popup-section" aria-label={t("list.list")}>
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
      </section>
      <section className="popup-section" aria-labelledby={`${ids}-display`}>
        <h3 className="popup-section-title" id={`${ids}-display`}>{t("list.display")}</h3>
        <SegmentedControl
          className="popup-segment-full"
          aria-labelledby={`${ids}-display`}
          value={String(config.linked_list_display ?? "")}
          onChange={(value) => display({ display: value || null })}
          options={[
            { value: "", label: t("list.displayAuto") },
            { value: "table", label: t("list.displayTable") },
            { value: "assignment", label: t("list.displayAssignment") },
          ]}
        />
        <span className="field-help">{t("list.displayHelp")}</span>
      </section>
      <section className="popup-section" aria-label={t("list.columns")}>
        <h3 className="popup-section-title">{t("list.columns")}</h3>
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
      </section>
      <section className="popup-section" aria-label={t("list.order")}>
        <h3 className="popup-section-title">{t("list.order")}</h3>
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
          <SegmentedControl
            aria-label={t("list.sortDirection")}
            value={String(config.linked_list_sort_direction ?? "asc")}
            onChange={(value) => display({ sort_direction: value })}
            options={[
              { value: "asc", label: t("list.sortAsc") },
              { value: "desc", label: t("list.sortDesc") },
            ]}
          />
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
        <Switch checked={config.linked_list_highlight_empty === true} onChange={(checked) => display({ highlight_empty: checked })} label={t("list.highlightEmpty")} />
        {columns.some((column) => column.value_type === "number") ? (
          <Switch checked={config.linked_list_show_totals === true} onChange={(checked) => display({ show_totals: checked })} label={t("list.showTotals")} />
        ) : null}
        <StatusBanner tone="info" message={t("list.entriesLive")} />
      </section>
    </>
  );
}
