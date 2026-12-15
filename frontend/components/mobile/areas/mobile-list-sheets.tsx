"use client";

// Formulare der Listen auf dem Smartphone (Liste anlegen/bearbeiten, Eintrag): seit 1.17 (L2) ein
// eigenes Modul, das mobile-lists.tsx erst beim Öffnen eines Formulars lädt (Budget /lists).
import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { useBoundListErrorMessage } from "@/components/lists/list-circle-badge";
import { ListColumnSettings } from "@/components/lists/list-column-settings";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { MobileSwitch } from "@/components/mobile/mobile-ui";
import { dateParts } from "@/components/mobile/mobile-utils";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { CONTENT_TYPES, missingRequired, numberInputText, optionsOf, parseNumberInput, REFERENCE_TYPES } from "@/lib/fields/field-values";
import { listFieldErrorMessage } from "@/lib/lists/list-errors";
import { ColumnFormState, columnSettingsValid, columnsForForm, createListDefinition, isPersonType, ListSaveRequest, MAX_COLUMNS, newLocalId, updateListDefinition } from "@/lib/lists/save-list";
import type { EventSummary, ListColumn, ParticipantSummary, StructuredListDefinition, StructuredListEntry, StructuredListValueType } from "@/types/api";

type Value = Record<string, unknown>;

function orderedColumns(list: StructuredListDefinition) {
  return [...list.columns].sort((left, right) => left.sort_index - right.sort_index);
}

function emptyValue(type: StructuredListValueType): Value {
  if (type === "participant") return { participant_id: null };
  if (type === "participants") return { participant_ids: [] };
  if (type === "event") return { event_id: null };
  if (type === "number" || type === "date" || type === "choice" || type === "boolean") return {};
  return { text_value: "" };
}

export function ListFormSheet({ list, entries = [], onClose, onSaved }: { list: StructuredListDefinition | null; entries?: StructuredListEntry[]; onClose: () => void; onSaved: (list: StructuredListDefinition, created: boolean) => void }) {
  const t = useTranslations("lists");
  const showToast = useToast();
  const boundListError = useBoundListErrorMessage();
  const confirm = useConfirm();
  const optionUsage = (columnId: string, optionId: string) => entries.filter((entry) => entry.values?.[columnId]?.option_id === optionId).length;
  const [form, setForm] = useState(() => ({
    name: list?.name ?? "",
    description: list?.description ?? "",
    is_active: list?.is_active ?? true,
    columns: list
      ? columnsForForm(list)
      : [
          { localId: newLocalId(), title: t("defaultColumnOne"), value_type: "participant" as StructuredListValueType },
          { localId: newLocalId(), title: t("defaultColumnTwo"), value_type: "text" as StructuredListValueType },
        ],
  }));
  const [saving, setSaving] = useState(false);
  const update = (patch: Partial<typeof form>) => setForm((current) => ({ ...current, ...patch }));
  const updateColumn = (localId: string, patch: Partial<ColumnFormState>) =>
    setForm((current) => ({ ...current, columns: current.columns.map((column) => (column.localId === localId ? { ...column, ...patch } : column)) }));
  const valid = form.name.trim() && form.columns.length > 0
    && form.columns.every((column) => column.title.trim() && columnSettingsValid(column, (optionId) => (column.id ? optionUsage(column.id, optionId) : 0)));

  async function save() {
    if (!valid || saving) return;
    setSaving(true);
    // Rollen: bestehende behalten (auf dem Handy ohne eigene Auswahl), neue Listen wie am Desktop
    const keep = (key: string | null | undefined, personRole: boolean) =>
      form.columns.find((column) => column.id === key && isPersonType(column.value_type) === personRole)?.localId
      ?? form.columns.find((column) => isPersonType(column.value_type) === personRole)?.localId ?? "";
    const request: ListSaveRequest = {
      name: form.name,
      description: form.description,
      is_active: form.is_active,
      is_group_source: list?.is_group_source ?? false,
      columns: form.columns,
      labelColumn: keep(list?.label_column_id, false),
      responsibleColumn: keep(list?.responsible_column_id, true),
    };
    try {
      const saved = list
        ? await updateListDefinition(list, request, {
            confirmRemove: (column, usages) => confirm({
              message: usages.length
                ? t("columns.deleteConfirmUsed", { title: column.title, places: usages.map((usage) => usage.label).join(", ") })
                : t("columns.deleteConfirm", { title: column.title }),
              tone: "danger",
              confirmLabel: t("columns.deleteLabel"),
            }),
            confirmRetype: (titles) => confirm({ message: t("columns.typeChangeConfirm", { titles: titles.join(", ") }), tone: "danger", confirmLabel: t("columns.typeChangeLabel") }),
          })
        : await createListDefinition(request);
      if (!saved) return;
      showToast(list ? t("toasts.listSaved") : t("toasts.listCreated"), "success");
      onSaved(saved, !list);
    } catch (error) {
      showToast(boundListError(error) ?? listFieldErrorMessage(error, list?.columns ?? [], t) ?? (error instanceof Error ? error.message : t("toasts.listSaveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      open
      size="sheet"
      title={list ? t("formModal.editTitle") : t("formModal.createTitle")}
      description={t("formModal.description")}
      onClose={onClose}
      className="mobile-sheet mobile-sheet-tall"
      footer={
        <div className="modal-actions mobile-sheet-footer">
          <button type="button" className="button-primary" data-modal-save disabled={!valid || saving} onClick={() => void save()}>
            {list ? t("formModal.save") : t("formModal.create")}
          </button>
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        <label className="field-stack">
          <span className="field-label">{t("formModal.name")}</span>
          <input value={form.name} onChange={(event) => update({ name: event.target.value })} />
        </label>
        <div className="mobile-card mobile-group-card">
          <button type="button" className="mobile-list-row" aria-pressed={form.is_active} onClick={() => update({ is_active: !form.is_active })}>
            <span className="mobile-list-row-label">{t("formModal.active")}</span>
            <MobileSwitch checked={form.is_active} />
          </button>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("formModal.description2")}</span>
          <input value={form.description} placeholder={t("formModal.descriptionPlaceholder")} onChange={(event) => update({ description: event.target.value })} />
        </label>
        <span className="field-label">{t("formModal.columns")}</span>
        {form.columns.map((column, index) => (
          <div key={column.localId} className="field-stack">
          <div className="mobile-list-column-row">
            <input aria-label={t("columns.titleLabel", { number: index + 1 })} value={column.title} onChange={(event) => updateColumn(column.localId, { title: event.target.value })} />
            <Select aria-label={t("columns.typeLabel", { number: index + 1 })} value={column.value_type} onChange={(event) => updateColumn(column.localId, { value_type: event.target.value as StructuredListValueType })}>
              <optgroup label={t("typeGroups.content")}>
                {CONTENT_TYPES.map((type) => <option key={type} value={type}>{t(`valueTypes.${type}`)}</option>)}
              </optgroup>
              <optgroup label={t("typeGroups.reference")}>
                {REFERENCE_TYPES.map((type) => <option key={type} value={type}>{t(`valueTypes.${type}`)}</option>)}
              </optgroup>
            </Select>
            <button
              type="button"
              className="mobile-icon-button"
              aria-label={t("columns.remove", { title: column.title })}
              disabled={form.columns.length <= 1}
              onClick={() => update({ columns: form.columns.filter((entry) => entry.localId !== column.localId) })}
            >
              <MobileIcon name="trash" />
            </button>
          </div>
          {column.savedType && column.savedType !== column.value_type ? <span className="field-help" role="status">{t("columns.typeChangeHint")}</span> : null}
          <ListColumnSettings column={column} index={index} optionUsage={optionUsage} onChange={(patch) => updateColumn(column.localId, patch)} />
          </div>
        ))}
        {form.columns.length < MAX_COLUMNS ? (
          <button
            type="button"
            className="button-secondary"
            onClick={() => update({ columns: [...form.columns, { localId: newLocalId(), title: t("columns.newTitle", { number: form.columns.length + 1 }), value_type: "text" }] })}
          >
            {t("columns.add")}
          </button>
        ) : null}
      </div>
    </Modal>
  );
}

function ValueField({
  column,
  value,
  onChange,
  participants,
  events,
  invalid,
  describedBy,
}: {
  column: ListColumn;
  value: Value;
  onChange: (value: Value) => void;
  participants: ParticipantSummary[];
  events: EventSummary[];
  invalid?: boolean;
  describedBy?: string;
}) {
  const t = useTranslations("lists");
  const locale = useLocale();
  const type = column.value_type;
  // Neue Feldtypen (1.17): Zahl als Text (Schweizer Format, geprüft beim Speichern), Datum,
  // Auswahl, Ja/Nein als Schalter
  if (type === "number") {
    return (
      <div className="u-flex u-gap-2 u-center">
        <input
          inputMode="decimal"
          className="num"
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          value={typeof value.number_value === "string" ? value.number_value : ""}
          onChange={(event) => onChange({ number_value: event.target.value })}
        />
        {column.config?.unit ? <span className="muted">{column.config.unit}</span> : null}
      </div>
    );
  }
  if (type === "date") {
    return <DateInput value={typeof value.date_value === "string" ? value.date_value : ""} onChange={(iso) => onChange({ date_value: iso || null })} />;
  }
  if (type === "choice") {
    return (
      <Select value={typeof value.option_id === "string" ? value.option_id : ""} onChange={(event) => onChange({ option_id: event.target.value || null })}>
        <option value="">{t("table.choiceNone")}</option>
        {optionsOf(column).map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
      </Select>
    );
  }
  if (type === "boolean") {
    const on = value.bool_value === true;
    return (
      <div className="mobile-card mobile-group-card">
        <button type="button" className="mobile-list-row" aria-pressed={on} onClick={() => onChange({ bool_value: !on })}>
          <span className="mobile-list-row-label">{on ? t("table.yes") : t("table.no")}</span>
          <MobileSwitch checked={on} />
        </button>
      </div>
    );
  }
  if (type === "participant") {
    return (
      <SearchableSelect
        options={participants}
        getId={(item) => item.id}
        getLabel={(item) => item.display_name}
        value={(value.participant_id as string | null) ?? null}
        onChange={(option) => onChange({ participant_id: option?.id ?? null })}
        nullLabel={t("table.noValue")}
      />
    );
  }
  if (type === "participants") {
    const ids = Array.isArray(value.participant_ids) ? (value.participant_ids as string[]) : [];
    return (
      <div className="mobile-card mobile-group-card mobile-scroll-list">
        {participants.filter((participant) => participant.is_active || ids.includes(participant.id)).map((participant) => {
          const on = ids.includes(participant.id);
          return (
            <button
              key={participant.id}
              type="button"
              className="mobile-list-row"
              aria-pressed={on}
              onClick={() => onChange({ participant_ids: on ? ids.filter((id) => id !== participant.id) : [...ids, participant.id] })}
            >
              <span className={`mobile-check mobile-check-square${on ? " mobile-check-on" : ""}`} aria-hidden="true">
                {on ? <MobileIcon name="check" size={14} strokeWidth={3} /> : null}
              </span>
              <span className="mobile-list-row-label">{participant.display_name}</span>
            </button>
          );
        })}
      </div>
    );
  }
  if (type === "event") {
    return (
      <SearchableSelect
        options={events}
        getId={(item) => item.id}
        getLabel={(item) => `${item.title} · ${dateParts.dayMonth(item.event_date, locale)}`}
        value={(value.event_id as string | null) ?? null}
        onChange={(option) => onChange({ event_id: option?.id ?? null })}
        nullLabel={t("table.noValue")}
      />
    );
  }
  return <input value={String(value.text_value ?? "")} onChange={(event) => onChange({ text_value: event.target.value })} />;
}

export function EntrySheet({
  list,
  entry,
  participants,
  events,
  nextSortIndex,
  onClose,
  onSaved,
  onDeleted,
}: {
  list: StructuredListDefinition;
  entry: StructuredListEntry | null;
  participants: ParticipantSummary[];
  events: EventSummary[];
  nextSortIndex: number;
  onClose: () => void;
  onSaved: (entry: StructuredListEntry, created: boolean) => void;
  onDeleted: (id: string) => void;
}) {
  const t = useTranslations("lists");
  const tMobile = useTranslations("mobile");
  const confirm = useConfirm();
  const showToast = useToast();
  const boundListError = useBoundListErrorMessage();
  const [values, setValues] = useState<Record<string, Value>>(() =>
    Object.fromEntries(orderedColumns(list).map((column) => {
      const stored = entry?.values?.[column.id];
      // Zahl im Formular als Text (Schweizer Format), geprüft beim Speichern
      if (column.value_type === "number") return [column.id, { number_value: numberInputText(stored) }];
      return [column.id, stored ?? emptyValue(column.value_type)];
    }))
  );
  const [saving, setSaving] = useState(false);
  const invalidNumbers = orderedColumns(list).filter((column) =>
    column.value_type === "number" && parseNumberInput(String(values[column.id]?.number_value ?? "")) === null);
  // Pflicht (Entscheid F2): neue Einträge vollständig; bestehende nur nicht leeren, was gefüllt war
  const parsedValues = Object.fromEntries(Object.entries(values).map(([key, value]) => {
    const column = list.columns.find((item) => item.id === key);
    if (column?.value_type !== "number") return [key, value];
    const parsed = parseNumberInput(String(value.number_value ?? ""));
    return [key, { number_value: parsed || null }];
  }));
  const missing = missingRequired(list.columns, parsedValues);
  const blocking = entry ? missing.filter((column) => !(entry.missing_required ?? []).includes(column.id)) : missing;

  async function save() {
    if (saving || invalidNumbers.length || blocking.length) return;
    setSaving(true);
    try {
      const saved = entry
        ? await browserApiFetch<StructuredListEntry>(`/api/list-entries/${entry.id}`, { method: "PATCH", body: JSON.stringify({ values: parsedValues }) })
        : await browserApiFetch<StructuredListEntry>(`/api/lists/${list.id}/entries`, {
            method: "POST",
            body: JSON.stringify({ sort_index: nextSortIndex, values: parsedValues }),
          });
      showToast(entry ? t("toasts.entrySaved") : t("toasts.entryCreated"), "success");
      onSaved(saved, !entry);
    } catch (error) {
      showToast(boundListError(error) ?? listFieldErrorMessage(error, list.columns, t) ?? (error instanceof Error ? error.message : entry ? t("toasts.entrySaveFailed") : t("toasts.entryCreateFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!entry || !(await confirm({ message: t("toasts.deleteEntryConfirm"), tone: "danger", confirmLabel: t("toasts.deleteLabel") }))) return;
    try {
      await browserApiFetch(`/api/list-entries/${entry.id}`, { method: "DELETE" });
      showToast(t("toasts.entryDeleted"), "success");
      onDeleted(entry.id);
    } catch (error) {
      showToast(boundListError(error) ?? (error instanceof Error ? error.message : t("toasts.entryDeleteFailed")), "error");
    }
  }

  return (
    <Modal
      open
      size="sheet"
      title={entry ? tMobile("lists.editEntry") : t("table.newEntryButton")}
      description={list.name}
      onClose={onClose}
      className="mobile-sheet"
      footer={
        <div className="modal-actions mobile-sheet-footer">
          {entry ? (
            <button type="button" className="button-danger" onClick={() => void remove()}>
              {t("table.deleteButton")}
            </button>
          ) : (
            <button type="button" className="button-ghost" onClick={onClose}>
              {tMobile("common.cancel")}
            </button>
          )}
          <button type="button" className="button-primary" data-modal-save disabled={saving || invalidNumbers.length > 0 || blocking.length > 0} onClick={() => void save()}>
            {tMobile("common.save")}
          </button>
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        {orderedColumns(list).map((column) => {
          const isMissing = missing.some((item) => item.id === column.id);
          const isInvalid = invalidNumbers.some((item) => item.id === column.id);
          const hintId = `list-entry-hint-${column.id}`;
          return (
            <div className="field-stack" key={column.id}>
              <span className="field-label">
                {column.title}
                {column.is_required ? <span className="list-required-mark" aria-hidden="true">*</span> : null}
              </span>
              <ValueField
                column={column}
                value={values[column.id] ?? emptyValue(column.value_type)}
                onChange={(next) => setValues((current) => ({ ...current, [column.id]: next }))}
                participants={participants}
                events={events}
                invalid={isInvalid}
                describedBy={isInvalid || isMissing ? hintId : undefined}
              />
              {isInvalid ? <span id={hintId} className="field-error">{t("table.numberInvalid")}</span>
                : isMissing ? <span id={hintId} className="field-help">{t("table.requiredField")}</span> : null}
            </div>
          );
        })}
      </div>
    </Modal>
  );
}
