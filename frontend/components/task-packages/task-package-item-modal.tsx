"use client";

import { FormEvent, ReactNode, useEffect, useId, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { HelpPopover } from "@/components/ui/help-popover";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { TagInput } from "@/components/ui/tag-input";
import { eligibleResponsibleList } from "@/lib/utils/responsible-lists";
import {
  ParticipantSummary,
  StructuredListDefinition,
  StructuredListEntry,
  TaskPackageDueRule,
  TaskPackageDueRuleType,
  TaskPackageEventTag,
  TaskPackageItem,
  TaskPackageRecurrence,
  TaskPackageRecurrenceType,
  TaskPackageResponsible,
} from "@/types/api";
import {
  CREATE_DAYS_BEFORE_MAX,
  ExampleContext,
  ResponsibleContext,
  dueBeforeCreation,
  entryLabel,
  eventTagsOf,
  itemExample,
  quotedTags,
  responsibleLabel,
} from "@/components/task-packages/task-package-labels";

export type TaskPackageItemPayload = {
  task: string;
  reference_link: string | null;
  tags: string[];
  responsible: TaskPackageResponsible[];
  recurrence: TaskPackageRecurrence;
  due_rule: TaskPackageDueRule;
};

type FormState = {
  task: string;
  referenceLink: string;
  tags: string;
  responsible: TaskPackageResponsible[];
  recurrenceType: TaskPackageRecurrenceType;
  dayOfMonth: string;
  weekday: string;
  /** Termin-Tags, kommagetrennt (Wert von TagInput) */
  eventTags: string;
  /** Leer = Pendenz entsteht sofort, sonst Tage vor dem Termin */
  createDaysBefore: string;
  dueType: TaskPackageDueRuleType;
  dueDay: string;
  dueMonth: string;
  offsetDays: string;
  offsetDirection: "after" | "before";
};

const RECURRENCE_TYPES: TaskPackageRecurrenceType[] = ["once", "monthly", "weekly", "events"];
const DUE_TYPES: TaskPackageDueRuleType[] = ["none", "fixed", "offset"];
const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6];
const MONTHS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];

/** Eine Auswahl für Ämtli (Listenzeile) und feste Personen: «l:<liste>:<zeile>» bzw. «p:<person>». */
type ResponsibleOption = { key: string; label: string; value: TaskPackageResponsible };

function responsibleKey(entry: TaskPackageResponsible): string {
  return entry.participant_id ? `p:${entry.participant_id}` : `l:${entry.list_definition_id ?? ""}:${entry.list_entry_id ?? ""}`;
}

function formFromItem(item: TaskPackageItem | null): FormState {
  const offset = item?.due_rule.offset_days ?? 0;
  return {
    task: item?.task ?? "",
    referenceLink: item?.reference_link ?? "",
    tags: (item?.tags ?? []).join(", "),
    responsible: item?.responsible ?? [],
    recurrenceType: item?.recurrence.type ?? "once",
    dayOfMonth: String(item?.recurrence.day_of_month ?? 1),
    weekday: String(item?.recurrence.weekday ?? 0),
    eventTags: item ? eventTagsOf(item.recurrence).join(",") : "",
    createDaysBefore: item?.recurrence.create_days_before != null ? String(item.recurrence.create_days_before) : "",
    dueType: item?.due_rule.type ?? "none",
    dueDay: String(item?.due_rule.day ?? 1),
    dueMonth: String(item?.due_rule.month ?? 1),
    offsetDays: String(Math.abs(offset)),
    offsetDirection: offset < 0 ? "before" : "after",
  };
}

/** "" → null (kein Vorlauf), ganze Zahl 0..CREATE_DAYS_BEFORE_MAX → Zahl, sonst undefined (ungültig). */
function parseCreateDaysBefore(value: string): number | null | undefined {
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (!/^\d+$/.test(trimmed)) return undefined;
  const days = Number(trimmed);
  return days <= CREATE_DAYS_BEFORE_MAX ? days : undefined;
}

function splitTags(value: string): string[] {
  const result: string[] = [];
  for (const tag of value.split(",")) {
    const trimmed = tag.trim();
    if (trimmed && !result.includes(trimmed)) result.push(trimmed);
  }
  return result;
}

export function payloadFromForm(form: FormState): TaskPackageItemPayload {
  const recurrence: TaskPackageRecurrence = { type: form.recurrenceType };
  if (form.recurrenceType === "monthly") recurrence.day_of_month = Number(form.dayOfMonth);
  if (form.recurrenceType === "weekly") recurrence.weekday = Number(form.weekday);
  if (form.recurrenceType === "events") {
    recurrence.event_tags = splitTags(form.eventTags);
    recurrence.create_days_before = parseCreateDaysBefore(form.createDaysBefore);
  }
  const dueRule: TaskPackageDueRule = { type: form.dueType };
  if (form.dueType === "fixed") {
    dueRule.day = Number(form.dueDay);
    dueRule.month = Number(form.dueMonth);
  }
  if (form.dueType === "offset") {
    const days = Math.abs(Number(form.offsetDays) || 0);
    dueRule.offset_days = form.offsetDirection === "before" ? -days : days;
  }
  return {
    task: form.task.trim(),
    reference_link: form.referenceLink.trim() || null,
    tags: splitTags(form.tags),
    responsible: form.responsible,
    recurrence,
    due_rule: dueRule,
  };
}

/** Eine Wahl als Karte (Radio + Titel + Beschreibung), darunter die Felder der gewählten Option. */
function ChoiceCard({
  name,
  checked,
  disabled,
  title,
  description,
  onSelect,
  children,
}: {
  name: string;
  checked: boolean;
  disabled?: boolean;
  title: string;
  description?: string;
  onSelect: () => void;
  children?: ReactNode;
}) {
  return (
    <div className={`task-package-choice${checked ? " task-package-choice-active" : ""}${disabled ? " task-package-choice-disabled" : ""}`}>
      <label className="task-package-choice-head">
        <input type="radio" name={name} checked={checked} disabled={disabled} onChange={onSelect} />
        <span className="task-package-choice-text">
          <strong>{title}</strong>
          {description ? <span className="task-package-choice-desc">{description}</span> : null}
        </span>
      </label>
      {checked && children ? <div className="task-package-choice-body">{children}</div> : null}
    </div>
  );
}

export function TaskPackageItemModal({
  open,
  item,
  packageName,
  responsibleLists,
  entriesByList,
  participants,
  eventTags,
  exampleCycle,
  onClose,
  onSave,
}: {
  open: boolean;
  item: TaskPackageItem | null;
  packageName?: string;
  responsibleLists: StructuredListDefinition[];
  entriesByList: Record<string, StructuredListEntry[]>;
  participants: ParticipantSummary[];
  /** Termin-Tags des Vereins mit Anzahl Termine */
  eventTags: TaskPackageEventTag[];
  /** Erster Zyklus des Pakets für das Beispiel «Einmal pro Zyklus» */
  exampleCycle?: ExampleContext["cycle"];
  onClose: () => void;
  onSave: (payload: TaskPackageItemPayload) => Promise<void>;
}) {
  const t = useTranslations("taskPackages");
  const tCommon = useTranslations("common");
  const [form, setForm] = useState<FormState>(() => formFromItem(item));
  const [saving, setSaving] = useState(false);
  const baseId = useId();

  useEffect(() => {
    if (!open) return;
    setForm(formFromItem(item));
  }, [open, item]);

  const participantsById = useMemo(() => new Map(participants.map((participant) => [participant.id, participant])), [participants]);
  const context: ResponsibleContext = useMemo(
    () => ({ listsById: new Map(responsibleLists.map((definition) => [definition.id, definition])), entriesByList, participantsById }),
    [responsibleLists, entriesByList, participantsById]
  );
  // Ämtli aller passenden Listen und Personen in einer Auswahl (Design: «Ämtli oder Person suchen»)
  const responsibleOptions: ResponsibleOption[] = useMemo(() => {
    const options: ResponsibleOption[] = [];
    for (const definition of responsibleLists) {
      const meta = eligibleResponsibleList(definition);
      for (const entry of entriesByList[definition.id] ?? []) {
        const value = { list_definition_id: definition.id, list_entry_id: entry.id };
        const label = meta ? entryLabel(entry, meta, participantsById, t) : entry.id;
        options.push({ key: responsibleKey(value), value, label: t("optionFromList", { entry: label, list: definition.name }) });
      }
    }
    for (const participant of participants) {
      const value = { participant_id: participant.id };
      options.push({ key: responsibleKey(value), value, label: t("optionPerson", { name: participant.display_name }) });
    }
    return options;
  }, [responsibleLists, entriesByList, participants, participantsById, t]);
  const selectedKeys = form.responsible.map(responsibleKey);

  // Reihenfolge der bestehenden Verantwortlichen bleibt, neu gewählte kommen ans Ende.
  function setResponsibleKeys(keys: string[]) {
    const wanted = new Set(keys);
    const kept = form.responsible.filter((entry) => wanted.has(responsibleKey(entry)));
    const existing = new Set(selectedKeys);
    const added = keys.filter((key) => !existing.has(key)).map((key) => responsibleOptions.find((option) => option.key === key)?.value).filter((value): value is TaskPackageResponsible => !!value);
    setForm({ ...form, responsible: [...kept, ...added] });
  }

  // Ein festes Datum gibt es nur bei "Einmal pro Zyklus" - beim Wechsel fällt es auf "Keine" zurück.
  function setRecurrenceType(type: TaskPackageRecurrenceType) {
    const dueType = type !== "once" && form.dueType === "fixed" ? "none" : form.dueType;
    // «Relativ» bei Terminen: zwei Tage vorher ist der häufigste Fall
    setForm({ ...form, recurrenceType: type, dueType });
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    try {
      await onSave(payloadFromForm(form));
    } finally {
      setSaving(false);
    }
  }

  const selectedEventTags = splitTags(form.eventTags);
  const eventTagsMissing = form.recurrenceType === "events" && selectedEventTags.length === 0;
  const countsByTag = new Map(eventTags.map((info) => [info.tag, info.event_count]));
  const unknownEventTags = form.recurrenceType === "events" ? selectedEventTags.filter((tag) => !countsByTag.get(tag)) : [];
  const matchingEvents = selectedEventTags.reduce((sum, tag) => sum + (countsByTag.get(tag) ?? 0), 0);
  const fixedNotAllowed = form.dueType === "fixed" && form.recurrenceType !== "once";
  const createDaysBefore = form.recurrenceType === "events" ? parseCreateDaysBefore(form.createDaysBefore) : null;
  const valid = form.task.trim().length > 0 && !fixedNotAllowed && !eventTagsMissing && createDaysBefore !== undefined;
  const payload = payloadFromForm(form);
  const late = createDaysBefore !== undefined && dueBeforeCreation(payload.recurrence, payload.due_rule);
  const anchor = form.recurrenceType === "once" ? t("anchor.cycleStart") : form.recurrenceType === "events" ? t("anchor.event") : t("anchor.occurrence");
  const example = valid ? itemExample(payload.recurrence, payload.due_rule, { cycle: exampleCycle ?? null, eventTags }, t) : null;
  const leadId = `${baseId}-lead`;

  return (
    <Modal open={open} title={item ? t("itemEditTitle") : t("itemCreateTitle")} description={packageName} onClose={onClose} size="wide">
      <ModalSaveForm className="grid task-package-form" onSubmit={handleSubmit}>
        <label className="field-stack">
          <span className="field-label">{t("taskLabel")}</span>
          <input value={form.task} onChange={(event) => setForm({ ...form, task: event.target.value })} placeholder={t("taskPlaceholder")} required autoFocus />
        </label>

        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("linkLabel")}</span>
            <input type="url" value={form.referenceLink} onChange={(event) => setForm({ ...form, referenceLink: event.target.value })} placeholder="https://" />
          </label>
          <div className="field-stack">
            <span className="field-label">{t("tagsLabel")}</span>
            <TagInput value={form.tags} onChange={(value) => setForm({ ...form, tags: value })} />
          </div>
        </div>

        <section className="task-package-form-section" aria-labelledby={`${baseId}-who`}>
          <h3 className="task-package-form-heading" id={`${baseId}-who`}>
            {t("sectionWho")} <HelpPopover topic={t("sectionWho")} docs={{ page: "aufgabenpakete", anchor: "verantwortliche-aus-listen" }}>{t("help.responsible")}</HelpPopover>
          </h3>
          <div className="task-package-responsible-box">
            {form.responsible.map((entry, index) => (
              <span key={`${responsibleKey(entry)}-${index}`} className="task-package-chip">
                <Badge variant={entry.participant_id ? "neutral" : "info"}>{responsibleLabel(entry, context, t)}</Badge>
                <button
                  type="button"
                  className="button-icon-soft button-icon-soft-sm"
                  aria-label={t("removeResponsible", { name: responsibleLabel(entry, context, t) })}
                  onClick={() => setForm({ ...form, responsible: form.responsible.filter((_, position) => position !== index) })}
                >
                  <ActionIcon name="close" />
                </button>
              </span>
            ))}
            <span className="task-package-responsible-add">
              <SearchableMultiSelect
                options={responsibleOptions}
                getId={(option) => option.key}
                getLabel={(option) => option.label}
                values={selectedKeys}
                onChange={setResponsibleKeys}
                triggerLabel={form.responsible.length ? t("addMoreResponsible") : responsibleLists.length ? t("addResponsible") : t("addPerson")}
                searchPlaceholder={responsibleLists.length ? t("responsibleSearch") : t("personSearch")}
                emptyLabel={t("responsibleNoMatch")}
                className="task-package-add-trigger"
              />
            </span>
          </div>
          <span className="field-help">
            {responsibleLists.length === 0 ? t("noResponsibleLists") : form.responsible.length === 0 ? t("responsibleNoneHelp") : t("responsibleHelp")}
          </span>
        </section>

        <section className="task-package-form-section" aria-labelledby={`${baseId}-when`}>
          <h3 className="task-package-form-heading" id={`${baseId}-when`}>
            {t("sectionWhen")} <HelpPopover topic={t("sectionWhen")} docs={{ page: "aufgabenpakete", anchor: "wiederholung" }}>{t("help.recurrence")}</HelpPopover>
          </h3>
          <div className="task-package-choices" role="radiogroup" aria-labelledby={`${baseId}-when`}>
            {RECURRENCE_TYPES.map((type) => (
              <ChoiceCard
                key={type}
                name={`${baseId}-recurrence`}
                checked={form.recurrenceType === type}
                title={t(`recurrenceType.${type}`)}
                description={t(`recurrenceTypeHelp.${type}`)}
                onSelect={() => setRecurrenceType(type)}
              >
                {type === "monthly" ? (
                  <div className="task-package-inline">
                    <span>{t("monthlyPrefix")}</span>
                    <input className="task-package-number" type="number" min={1} max={31} required value={form.dayOfMonth} aria-label={t("dayOfMonthLabel")} onChange={(event) => setForm({ ...form, dayOfMonth: event.target.value })} />
                    <span>{t("monthlySuffix")}</span>
                    <span className="muted">{t("dayOfMonthHelp")}</span>
                  </div>
                ) : type === "weekly" ? (
                  <div className="task-package-inline">
                    <span>{t("weeklyPrefix")}</span>
                    <span className="task-package-inline-select">
                      <Select value={form.weekday} aria-label={t("weekdayLabel")} onChange={(event) => setForm({ ...form, weekday: event.target.value })}>
                        {WEEKDAYS.map((weekday) => (
                          <option key={weekday} value={weekday}>
                            {t(`weekdays.${weekday}`)}
                          </option>
                        ))}
                      </Select>
                    </span>
                  </div>
                ) : type === "events" ? (
                  <div className="task-package-event-fields">
                    <div className="field-stack">
                      <span className="field-label" id={`${baseId}-tags`}>{t("eventTagsLabel")}</span>
                      <div className="task-package-event-tags" aria-labelledby={`${baseId}-tags`}>
                        <TagInput
                          value={form.eventTags}
                          onChange={(value) => setForm({ ...form, eventTags: value })}
                          suggestions={eventTags.map((info) => info.tag)}
                          offerCreate
                          placeholder={selectedEventTags.length ? t("eventTagAdd") : t("eventTagPlaceholder")}
                          alwaysShowPlaceholder
                        />
                      </div>
                      {eventTagsMissing ? (
                        <span className="task-package-field-error" role="alert">{t("eventTagsRequired")}</span>
                      ) : (
                        <span className="field-help">
                          {t("eventTagsMatch", { count: matchingEvents, tags: selectedEventTags.length })}
                        </span>
                      )}
                      {unknownEventTags.length ? (
                        <span className="task-package-field-warning" role="status">
                          {t("eventTagsUnknown", { count: unknownEventTags.length, tags: quotedTags(unknownEventTags, t) })}
                        </span>
                      ) : null}
                    </div>
                    <div className="task-package-inline">
                      <label htmlFor={leadId}>{t("leadPrefix")}</label>
                      <input
                        id={leadId}
                        className="task-package-number"
                        type="number"
                        inputMode="numeric"
                        min={0}
                        max={CREATE_DAYS_BEFORE_MAX}
                        step={1}
                        placeholder="–"
                        value={form.createDaysBefore}
                        aria-invalid={createDaysBefore === undefined || undefined}
                        aria-describedby={`${leadId}-help`}
                        onChange={(event) => setForm({ ...form, createDaysBefore: event.target.value })}
                      />
                      <span>{t("leadSuffix")}</span>
                      <span className="muted" id={`${leadId}-help`}>{t("leadHelp")}</span>
                    </div>
                  </div>
                ) : null}
              </ChoiceCard>
            ))}
          </div>
        </section>

        <section className="task-package-form-section" aria-labelledby={`${baseId}-due`}>
          <h3 className="task-package-form-heading" id={`${baseId}-due`}>
            {t("sectionDue")} <HelpPopover topic={t("sectionDue")} docs={{ page: "aufgabenpakete", anchor: "faelligkeit" }}>{t("help.due")}</HelpPopover>
          </h3>
          <div className="task-package-choices" role="radiogroup" aria-labelledby={`${baseId}-due`}>
            {DUE_TYPES.map((type) => (
              <ChoiceCard
                key={type}
                name={`${baseId}-due`}
                checked={form.dueType === type}
                disabled={type === "fixed" && form.recurrenceType !== "once"}
                title={t(`dueType.${type}`)}
                description={type === "fixed" ? (form.recurrenceType === "once" ? t("dueTypeHelp.fixed") : t("fixedOnlyOnceHint")) : type === "offset" ? t("dueTypeHelp.offset", { anchor }) : undefined}
                onSelect={() =>
                  setForm({
                    ...form,
                    dueType: type,
                    ...(type === "offset" && form.recurrenceType === "events" && !Number(form.offsetDays) ? { offsetDays: "2", offsetDirection: "before" as const } : {}),
                  })
                }
              >
                {type === "fixed" ? (
                  <div className="task-package-inline">
                    <span>{t("fixedPrefix")}</span>
                    <input className="task-package-number" type="number" min={1} max={31} required value={form.dueDay} aria-label={t("dueDayLabel")} onChange={(event) => setForm({ ...form, dueDay: event.target.value })} />
                    <span className="task-package-inline-select">
                      <Select value={form.dueMonth} aria-label={t("dueMonthLabel")} onChange={(event) => setForm({ ...form, dueMonth: event.target.value })}>
                        {MONTHS.map((month) => (
                          <option key={month} value={month}>
                            {t(`months.${month}`)}
                          </option>
                        ))}
                      </Select>
                    </span>
                  </div>
                ) : type === "offset" ? (
                  <div className="task-package-inline">
                    <input className="task-package-number" type="number" min={0} max={366} required value={form.offsetDays} aria-label={t("offsetDaysLabel")} onChange={(event) => setForm({ ...form, offsetDays: event.target.value })} />
                    <span>{t("offsetDaysUnit")}</span>
                    <SegmentedControl
                      aria-label={t("offsetDirectionLabel")}
                      value={form.offsetDirection}
                      onChange={(value) => setForm({ ...form, offsetDirection: value })}
                      options={[
                        { value: "before", label: t("offsetBeforeShort") },
                        { value: "after", label: t("offsetAfterShort") },
                      ]}
                    />
                    <span>{anchor}</span>
                    {late ? <span className="task-package-field-warning" role="status">{t("dueBeforeCreationShort")}</span> : null}
                  </div>
                ) : null}
              </ChoiceCard>
            ))}
          </div>
        </section>

        <p className="field-help">{t("propagationHelp")}</p>

        <div className="modal-actions task-package-modal-actions">
          <span className="task-package-modal-note" aria-live="polite">
            {eventTagsMissing ? t("saveNeedsEventTag") : example ? t("exampleLabel", { example }) : null}
          </span>
          <button type="button" className="button-ghost" onClick={onClose}>
            {tCommon("cancel")}
          </button>
          <button type="submit" className="button-primary" disabled={!valid || saving}>
            {saving ? t("saving") : t("saveItem")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
