"use client";

import { FormEvent, ReactNode, useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { NumberStepper } from "@/components/ui/number-stepper";
import { SearchableMultiSelect, SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl, useRadioGroupKeys } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import {
  ChipRadioGroup,
  CYCLE_OFFSET_OPTIONS,
  cycleOffsetLabel,
  FieldRow,
  singleParticipantEventFields,
} from "@/components/submission-assignments/submission-assignment-form";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import {
  applyTemplate,
  FILE_GROUP_KEYS,
  filledSources,
  initialWizardState,
  previewRequest,
  reconcileResponsible,
  stepProblem,
  TEMPLATE_KEYS,
  WIZARD_MAX_FILES,
  WIZARD_MAX_SIZE_MB,
  WIZARD_OFFSET_MAX,
  WIZARD_STEPS,
  windowModesFor,
  withSource,
  wizardPayload,
  type FileGroup,
  type WizardState,
  type WizardStep,
} from "@/lib/submissions/wizard";
import { formatDate } from "@/lib/utils/format";
import type {
  CycleConfigSummary,
  StructuredListDefinition,
  SubmissionAccessMode,
  SubmissionAssignment,
  SubmissionLink,
  SubmissionPreview,
  SubmissionSourceType,
} from "@/types/api";

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

// Bis zu so vielen Tags/Listen als Chips (wie im Formular), darüber mit Suche
const MAX_CHIPS = 12;
// Wartezeit, bevor die Vorschau nach einer Änderung neu geladen wird
const PREVIEW_DEBOUNCE_MS = 300;

type Person = { id: string; display_name: string; is_active?: boolean };

type Props = {
  open: boolean;
  onClose: () => void;
  /** Nach dem Erstellen (Liste aktualisieren, Rückmeldung) */
  onCreated: (assignment: SubmissionAssignment) => void;
  tenantName: string | null;
  links: SubmissionLink[];
  availableLists: StructuredListDefinition[];
  availableTags: string[];
  availableCycleConfigs: CycleConfigSummary[];
  availableEvents?: { tag: string | null }[];
  availableParticipants?: Person[];
  listsHidden?: boolean;
  participantsHidden?: boolean;
};

/** Karten als Einfachauswahl (Vorlage, Grundsatz, Quelle, Zeitraum) mit Tastatur wie eine Radio-Gruppe. */
function CardRadioGroup<T extends string>({
  options,
  value,
  onChange,
  labelledBy,
}: {
  options: { value: T; title: string; description: string }[];
  value: T | null;
  onChange: (value: T) => void;
  labelledBy: string;
}) {
  const itemProps = useRadioGroupKeys(options.length, options.findIndex((option) => option.value === value), (index) => onChange(options[index].value));
  return (
    <div className="subm-edit-sources" role="radiogroup" aria-labelledby={labelledBy}>
      {options.map((option, index) => {
        const { ref, ...keys } = itemProps(index);
        return (
          <button
            key={option.value}
            ref={ref}
            type="button"
            role="radio"
            aria-checked={option.value === value}
            className="subm-edit-source-card"
            onClick={() => onChange(option.value)}
            {...keys}
          >
            <span className="subm-edit-source-title">
              <span className="subm-radio-dot" aria-hidden="true" />
              <strong>{option.title}</strong>
            </span>
            <small>{option.description}</small>
          </button>
        );
      })}
    </div>
  );
}

/** Bezeichnung einer Personenquelle: Terminfeld (mit Alias) bzw. Spaltentitel der Liste. */
function sourceLabel(key: string, title: string | null, eventFieldLabel: (key: string) => string): string {
  return title ?? eventFieldLabel(key);
}

/** Zusammenfassung in Sätzen für «Prüfen». */
export function reviewSentences(
  state: WizardState,
  context: { listName: string | null; responsibleLabel: string | null; personNames: string[]; linkNames: string[]; elementCount: number | null },
  t: TFunc,
): string[] {
  const sentences: string[] = [];
  if (state.source_type === "events") {
    sentences.push(t("flow.review.events", { tag: state.tag_filter }));
  } else if (state.source_type === "list") {
    sentences.push(t("flow.review.list", { name: context.listName ?? "" }));
  } else {
    sentences.push(t("flow.review.once"));
  }
  if (context.elementCount !== null && state.source_type !== "manual") {
    sentences.push(t("flow.review.currentCount", { count: context.elementCount }));
  }
  if (state.window_mode === "around") {
    const before = state.offset_days_before === "" ? null : Number(state.offset_days_before);
    const after = state.offset_days_after === "" ? null : Number(state.offset_days_after);
    sentences.push(
      before !== null && after !== null ? t("flow.review.aroundBoth", { before, after })
        : before !== null ? t("flow.review.aroundBefore", { before })
          : after !== null ? t("flow.review.aroundAfter", { after })
            : t("flow.review.openUntilClosed"),
    );
  } else if (state.window_mode === "deadline" && state.deadline) {
    sentences.push(t("flow.review.deadline", { date: formatDate(state.deadline) }));
  } else {
    sentences.push(t("flow.review.openUntilClosed"));
  }
  if (state.source_type === "manual") {
    sentences.push(
      context.personNames.length > 0
        ? t("flow.review.people", { count: context.personNames.length, names: context.personNames.join(", ") })
        : t("flow.review.nobody"),
    );
  } else {
    sentences.push(context.responsibleLabel ? t("flow.review.responsible", { name: context.responsibleLabel }) : t("flow.review.nobody"));
  }
  if (state.access_mode === "internal") {
    sentences.push(t("flow.review.internal"));
  } else {
    sentences.push(context.linkNames.length > 0 ? t("flow.review.link", { links: context.linkNames.join(", ") }) : t("flow.review.noLink"));
  }
  return sentences;
}

export function SubmissionAssignmentWizard({
  open,
  onClose,
  onCreated,
  tenantName,
  links,
  availableLists,
  availableTags,
  availableCycleConfigs,
  availableEvents = [],
  availableParticipants = [],
  listsHidden = false,
  participantsHidden = false,
}: Props) {
  const t = useTranslations("submissionAssignments");
  const showToast = useToast();
  const eventFields = useEventFieldConfig();
  const uid = useId();
  const ids = (name: string) => `${uid}-${name}`;
  const [state, setState] = useState<WizardState>(initialWizardState);
  const [step, setStep] = useState(0);
  const [moreOpen, setMoreOpen] = useState(false);
  const [preview, setPreview] = useState<SubmissionPreview | null>(null);
  const [saving, setSaving] = useState(false);
  const update = (values: Partial<WizardState>) => setState((current) => ({ ...current, ...values }));

  // Bei jedem Öffnen von vorn, Standard-Links vorgewählt
  useEffect(() => {
    if (!open) return;
    setState({ ...initialWizardState, link_ids: links.filter((link) => link.is_default).map((link) => link.id) });
    setStep(0);
    setMoreOpen(false);
    setPreview(null);
    // bewusst nur beim Öffnen
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Vorschau (Anzahl Abgabefelder, Beispiele, Personenquellen, Personen ohne Login), verzögert
  const request = previewRequest(state);
  const requestKey = open && request ? JSON.stringify(request) : "";
  useEffect(() => {
    if (!requestKey) {
      setPreview(null);
      return;
    }
    let active = true;
    const timer = window.setTimeout(() => {
      browserApiFetch<SubmissionPreview>("/api/submission-assignments/preview", { method: "POST", body: requestKey })
        .then((data) => {
          if (active) setPreview(data);
        })
        .catch(() => {
          if (active) setPreview(null);
        });
    }, PREVIEW_DEBOUNCE_MS);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [requestKey]);

  // Gewählte Personenquelle nach neuer Vorschau abgleichen (leere Quelle weg, «nur intern» vorwählen)
  useEffect(() => {
    if (!preview) return;
    setState((current) => {
      const next = reconcileResponsible(current, preview);
      return next === current.responsible_participant_source ? current : { ...current, responsible_participant_source: next };
    });
  }, [preview]);

  const currentStep: WizardStep = WIZARD_STEPS[step];
  const lastStep = WIZARD_STEPS.length - 1;
  const problem = stepProblem(state, currentStep);
  // Weiter springen geht nur bis zum ersten Schritt, der noch etwas braucht
  const reachable = WIZARD_STEPS.findIndex((key) => stepProblem(state, key) !== null);
  const maxReachable = reachable === -1 ? lastStep : reachable;
  const internal = state.access_mode === "internal";
  const isEvents = state.source_type === "events";
  const isList = state.source_type === "list";
  const isManual = state.source_type === "manual";
  const selectedList = availableLists.find((list) => list.id === state.list_definition_id) ?? null;
  const eventFieldLabel = (key: string) =>
    eventFields.label(key, singleParticipantEventFields(t).find((field) => field.value === key)?.label ?? key);
  const sources = filledSources(preview);
  const chosenSource = preview?.responsible_sources.find((source) => source.key === state.responsible_participant_source) ?? null;
  const responsibleLabel = chosenSource ? sourceLabel(chosenSource.key, chosenSource.title, eventFieldLabel) : null;
  const people = availableParticipants.filter((person) => person.is_active !== false || state.responsible_participant_ids.includes(person.id));
  const personNames = state.responsible_participant_ids.map((id) => availableParticipants.find((person) => person.id === id)?.display_name ?? "").filter(Boolean);
  const selectedLinks = links.filter((link) => state.link_ids.includes(link.id));
  const tagsAsChips = availableTags.length > 0 && availableTags.length <= MAX_CHIPS; // i18n-ok: Vergleich, kein UI-Text
  const listsAsChips = availableLists.length > 0 && availableLists.length <= MAX_CHIPS; // i18n-ok: Vergleich, kein UI-Text
  const eventsPerTag = new Map<string, number>();
  for (const event of availableEvents) {
    if (event.tag) eventsPerTag.set(event.tag, (eventsPerTag.get(event.tag) ?? 0) + 1);
  }

  async function create() {
    if (stepProblem(state, "review") !== null || saving) return;
    setSaving(true);
    try {
      const saved = await browserApiFetch<SubmissionAssignment>("/api/submission-assignments", {
        method: "POST",
        body: JSON.stringify(wizardPayload(state)),
      });
      onCreated(saved);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("assignmentSaveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Enter geht zum nächsten Schritt; erstellt wird erst in «Prüfen»
    if (step < lastStep) {
      if (problem === null) setStep(step + 1);
      return;
    }
    return create();
  }

  function toggleGroup(group: FileGroup) {
    setState((current) => ({
      ...current,
      file_groups: current.file_groups.includes(group) ? current.file_groups.filter((item) => item !== group) : [...current.file_groups, group],
    }));
  }

  function toggleLink(id: string) {
    setState((current) => ({ ...current, link_ids: current.link_ids.includes(id) ? current.link_ids.filter((item) => item !== id) : [...current.link_ids, id] }));
  }

  function chooseAccess(mode: SubmissionAccessMode) {
    // «Nur intern» braucht Verantwortliche: dieselbe Vorwahl wie nach einer neuen Vorschau
    setState((current) => {
      const next = { ...current, access_mode: mode };
      return { ...next, responsible_participant_source: reconcileResponsible(next, preview) };
    });
  }

  const unit = isEvents ? "events" : isList ? "list" : "manual";
  const problemText = problem ? t(`flow.problem.${problem}`) : null;

  function stepWhat(): ReactNode {
    return (
      <>
        <FieldRow label={t("flow.template.label")} labelId={ids("template")} help={t("flow.template.help")}>
          <CardRadioGroup
            labelledBy={ids("template")}
            value={state.template}
            onChange={(key) => setState((current) => applyTemplate(current, key, swissTodayIso()))}
            options={TEMPLATE_KEYS.map((key) => ({ value: key, title: t(`flow.template.${key}.title`), description: t(`flow.template.${key}.description`) }))}
          />
        </FieldRow>
        <FieldRow label={t("flow.access.label")} labelId={ids("access")} help={t("flow.access.help")}>
          <CardRadioGroup
            labelledBy={ids("access")}
            value={state.access_mode}
            onChange={chooseAccess}
            options={(["internal", "link"] as const).map((mode) => ({ value: mode, title: t(`flow.access.${mode}.title`), description: t(`flow.access.${mode}.description`) }))}
          />
          {state.access_mode ? <p className="subm-field-description">{t(`flow.access.${state.access_mode}.note`)}</p> : null}
        </FieldRow>
        <FieldRow label={t("flow.titleLabel")} htmlFor={ids("title")} help={t("flow.titleHelp")}>
          <input id={ids("title")} value={state.title} aria-required="true" onChange={(event) => update({ title: event.target.value })} />
        </FieldRow>
        <FieldRow label={t("flow.descriptionLabel")} htmlFor={ids("description")} help={t("flow.descriptionHelp")}>
          <textarea
            id={ids("description")}
            rows={2}
            value={state.description}
            placeholder={t("flow.descriptionPlaceholder")}
            onChange={(event) => update({ description: event.target.value })}
          />
        </FieldRow>
      </>
    );
  }

  function previewBox(): ReactNode {
    if (isManual || !preview) return null;
    const more = preview.element_count - preview.samples.length;
    return (
      <div className="subm-field-panel" aria-live="polite" data-testid="submission-wizard-preview">
        <p className="subm-field-description">{isEvents ? t("flow.preview.events", { count: preview.element_count }) : t("flow.preview.list", { count: preview.element_count })}</p>
        {preview.samples.length > 0 ? (
          <ul className="subm-flow-samples">
            {preview.samples.map((sample, index) => (
              <li key={`${sample.label}-${index}`}>
                {sample.label}
                {sample.window_start || sample.window_end ? (
                  <span className="muted">
                    {" · "}
                    {sample.window_start && sample.window_end
                      ? t("windowRange", { start: formatDate(sample.window_start), end: formatDate(sample.window_end) })
                      : sample.window_end
                        ? t("deadlineNamed", { date: formatDate(sample.window_end) })
                        : t("flow.preview.opensOn", { date: formatDate(sample.window_start ?? "") })}
                  </span>
                ) : null}
              </li>
            ))}
            {more > 0 ? <li className="muted">{t("flow.preview.more", { count: more })}</li> : null}
          </ul>
        ) : null}
      </div>
    );
  }

  function responsibleRows(): ReactNode {
    if (isManual) {
      return (
        <FieldRow
          label={t("flow.people.label")}
          labelId={ids("people")}
          help={internal ? t("flow.people.helpInternal") : t("flow.people.helpLink")}
        >
          <SearchableMultiSelect
            options={people}
            getId={(person) => person.id}
            getLabel={(person) => person.display_name}
            values={state.responsible_participant_ids}
            onChange={(selected) => update({ responsible_participant_ids: selected })}
            emptySelectionLabel={t("wizard.manual.responsibleNone")}
            emptyLabel={participantsHidden ? t("wizard.manual.participantsNoPermission") : t("wizard.manual.noParticipants")}
            triggerProps={{ "aria-labelledby": ids("people") }}
          />
          {state.responsible_participant_ids.length > 0 ? <p className="subm-field-description">{t("flow.people.behaviour")}</p> : null}
        </FieldRow>
      );
    }
    if (!preview) return null;
    if (sources.length === 0) {
      return internal ? (
        <StatusBanner tone="warning" message={t(`flow.responsible.noneAvailableInternal.${unit}`)} />
      ) : (
        <p className="subm-field-note">{t("flow.responsible.nobodyLink")}</p>
      );
    }
    const mode = state.responsible_participant_source ? "one" : "none";
    return (
      <FieldRow label={t("flow.responsible.label")} labelId={ids("responsible")} help={t(`flow.responsible.help.${unit}`)}>
        <div className="subm-field-stack">
          {internal ? (
            <p className="subm-field-description">{t("flow.responsible.requiredInternal")}</p>
          ) : (
            <SegmentedControl
              aria-labelledby={ids("responsible")}
              value={mode}
              onChange={(value) => update({ responsible_participant_source: value === "none" ? "" : reconcileResponsible({ ...state, access_mode: "internal", responsible_participant_source: "" }, preview) })}
              options={[
                { value: "one", label: t(`flow.responsible.one.${unit}`) },
                { value: "none", label: t("flow.responsible.nobody") },
              ]}
            />
          )}
          {state.responsible_participant_source ? (
            <>
              <span className="subm-window-caption" id={ids("source")}>{t("flow.responsible.sourceLabel")}</span>
              <ChipRadioGroup
                labelledBy={ids("source")}
                value={state.responsible_participant_source}
                onChange={(key) => update({ responsible_participant_source: key })}
                options={sources.map((source) => ({
                  value: source.key,
                  label: sourceLabel(source.key, source.title, eventFieldLabel),
                  count: source.filled,
                  ariaLabel: t("flow.responsible.sourceWithCount", { name: sourceLabel(source.key, source.title, eventFieldLabel), count: source.filled }),
                }))}
              />
              <p className="subm-field-description">{t(internal ? `flow.responsible.behaviourInternal.${unit}` : `flow.responsible.behaviourLink.${unit}`)}</p>
            </>
          ) : (
            <p className="subm-field-description">{t("flow.responsible.nobodyLink")}</p>
          )}
        </div>
      </FieldRow>
    );
  }

  function stepWho(): ReactNode {
    const sourceOptions = (["events", "list", "manual"] as const).map((value) => ({
      value,
      title: t(`flow.source.${value}.title`),
      description: t(`flow.source.${value}.description`),
    }));
    return (
      <>
        <FieldRow label={t("flow.source.label")} labelId={ids("source-type")} help={t("flow.source.help")}>
          <CardRadioGroup<SubmissionSourceType>
            labelledBy={ids("source-type")}
            value={state.source_type}
            onChange={(value) => setState((current) => withSource(current, value))}
            options={sourceOptions}
          />
        </FieldRow>
        {isEvents ? (
          <FieldRow label={t("fields.eventTagLabel")} labelId={ids("tag")} help={t("flow.tagHelp")}>
            {tagsAsChips ? (
              <ChipRadioGroup
                labelledBy={ids("tag")}
                value={state.tag_filter}
                onChange={(tag) => update({ tag_filter: tag })}
                options={availableTags.map((tag) => {
                  const count = eventsPerTag.get(tag);
                  return { value: tag, label: tag, count, ariaLabel: count !== undefined ? t("fields.tagWithCount", { tag, count }) : undefined };
                })}
              />
            ) : (
              <SearchableSelect
                options={availableTags}
                getId={(tag) => tag}
                getLabel={(tag) => tag}
                value={state.tag_filter || null}
                onChange={(tag) => update({ tag_filter: tag ?? "" })}
                placeholder={t("chooseTagPlaceholder")}
                searchPlaceholder={t("searchTagPlaceholder")}
                emptyLabel={t("noTagsFound")}
                triggerProps={{ "aria-labelledby": ids("tag") }}
              />
            )}
          </FieldRow>
        ) : null}
        {isEvents && availableCycleConfigs.length > 0 ? (
          <FieldRow label={t("cycleLabel")} labelId={ids("cycle")} help={t("fields.cycleHelp")} invalid={problem === "cycle"}>
            <div className="subm-field-stack">
              <SegmentedControl
                aria-labelledby={ids("cycle")}
                value={state.cycle_config_id}
                onChange={(id) => update({ cycle_config_id: id, cycle_offsets: id ? (state.cycle_offsets.length > 0 ? state.cycle_offsets : [0]) : [] })}
                options={[{ value: "", label: t("fields.allCycles") }, ...availableCycleConfigs.map((cycle) => ({ value: cycle.id, label: cycle.name }))]}
              />
              {state.cycle_config_id ? (
                <div className="subm-edit-chips" role="group" aria-label={t("fields.cycleOffsetsLabel")}>
                  {CYCLE_OFFSET_OPTIONS.map((offset) => (
                    <button
                      key={offset}
                      type="button"
                      className="subm-edit-chip subm-edit-chip-check"
                      aria-pressed={state.cycle_offsets.includes(offset)}
                      onClick={() => update({ cycle_offsets: state.cycle_offsets.includes(offset) ? state.cycle_offsets.filter((item) => item !== offset) : [...state.cycle_offsets, offset] })}
                    >
                      <span className="subm-check" aria-hidden="true" />
                      {cycleOffsetLabel(offset, t)}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          </FieldRow>
        ) : null}
        {isList ? (
          <FieldRow label={t("listLabel")} labelId={ids("list")} help={listsHidden ? t("fields.listsNoPermission") : t("fields.listHelp")}>
            {listsAsChips ? (
              <ChipRadioGroup
                labelledBy={ids("list")}
                value={state.list_definition_id}
                onChange={(id) => update({ list_definition_id: id, responsible_participant_source: "" })}
                options={availableLists.map((list) => ({ value: list.id, label: list.name }))}
              />
            ) : (
              <SearchableSelect
                options={availableLists}
                getId={(list) => list.id}
                getLabel={(list) => list.name}
                value={state.list_definition_id || null}
                onChange={(list) => update({ list_definition_id: list ? list.id : "", responsible_participant_source: "" })}
                placeholder={t("chooseListPlaceholder")}
                searchPlaceholder={t("searchListPlaceholder")}
                emptyLabel={listsHidden ? t("fields.listsNoPermission") : t("noListsFound")}
                triggerProps={{ "aria-labelledby": ids("list") }}
              />
            )}
          </FieldRow>
        ) : null}
        {previewBox()}
        {responsibleRows()}
      </>
    );
  }

  function stepWhen(): ReactNode {
    const modes = windowModesFor(state.source_type);
    const groupsSummary = state.file_groups.length === 0 ? t("flow.files.all") : state.file_groups.map((group) => t(`flow.files.${group}`)).join(", ");
    const moreSummary = [
      state.max_files_per_element === "" ? t("unlimitedFiles") : t("maxFilesCount", { count: Number(state.max_files_per_element) }),
      t("maxSizeMb", { size: state.max_file_size_mb }),
      !internal && selectedLinks.length > 0 ? selectedLinks.map((link) => link.name).join(", ") : null,
    ].filter(Boolean).join(" · ");
    return (
      <>
        <FieldRow label={t("flow.window.label")} labelId={ids("window")} help={t("flow.window.help")} invalid={problem === "window" || problem === "deadline"}>
          <CardRadioGroup
            labelledBy={ids("window")}
            value={state.window_mode}
            onChange={(mode) => update({
              window_mode: mode,
              ...(mode === "around" && state.offset_days_before === "" && state.offset_days_after === "" ? { offset_days_before: 0, offset_days_after: 14 } : {}),
              ...(mode === "deadline" && !state.deadline ? { deadline: swissTodayIso() } : {}),
            })}
            options={modes.map((mode) => ({ value: mode, title: t(`flow.window.${mode}.title`), description: t(`flow.window.${mode}.description`) }))}
          />
          {state.window_mode === "around" ? (
            <div className="subm-field-inline">
              <span>{t("opens")}</span>
              <NumberStepper
                value={state.offset_days_before}
                onChange={(value) => update({ offset_days_before: value })}
                min={0}
                max={WIZARD_OFFSET_MAX}
                allowEmpty
                emptyLabel={t("fields.immediately")}
                label={t("daysBeforeEvent")}
              />
              <span>{t("fields.daysBefore")}</span>
              <span>{t("fields.closes")}</span>
              <NumberStepper
                value={state.offset_days_after}
                onChange={(value) => update({ offset_days_after: value })}
                min={0}
                max={WIZARD_OFFSET_MAX}
                allowEmpty
                emptyLabel={t("fields.never")}
                label={t("daysAfterEvent")}
              />
              <span>{t("fields.daysAfter")}</span>
            </div>
          ) : state.window_mode === "deadline" ? (
            <div className="subm-field-stack">
              <div className="subm-deadline-input">
                <DateInput value={state.deadline} onChange={(deadline) => update({ deadline })} aria-label={t("flow.window.deadlineLabel")} />
              </div>
              <p className="subm-field-description">{t("flow.window.deadlineHelp")}</p>
            </div>
          ) : (
            <p className="subm-field-description">{t("flow.window.manualHelp")}</p>
          )}
        </FieldRow>
        <FieldRow label={t("flow.files.label")} labelId={ids("files")} help={t("flow.files.help")}>
          <div className="subm-edit-chips" role="group" aria-labelledby={ids("files")}>
            {FILE_GROUP_KEYS.map((group) => (
              <button key={group} type="button" className="subm-edit-chip" aria-pressed={state.file_groups.includes(group)} onClick={() => toggleGroup(group)}>
                {t(`flow.files.${group}`)}
              </button>
            ))}
            <button type="button" className="subm-edit-chip" aria-pressed={state.file_groups.length === 0} onClick={() => update({ file_groups: [] })}>
              {t("flow.files.all")}
            </button>
          </div>
          <p className="subm-field-description">{groupsSummary}</p>
        </FieldRow>
        <div className="subm-field-row subm-field-row-wide">
          <div className="subm-field-row-head">
            <button
              type="button"
              className="subm-field-row-link"
              aria-expanded={moreOpen}
              aria-controls={ids("more")}
              onClick={() => setMoreOpen((current) => !current)}
            >
              {t("flow.more.label")}
            </button>
            <span className="subm-field-row-help">{moreSummary}</span>
          </div>
          {moreOpen ? (
            <div id={ids("more")} className="subm-field-row-control">
              <div className="subm-amounts">
                <div className="subm-amount">
                  <span className="subm-window-caption">{t("fields.maxFilesLabel")}</span>
                  <NumberStepper
                    value={state.max_files_per_element}
                    onChange={(value) => update({ max_files_per_element: value, auto_close: value === "" && state.auto_close === "max_files" ? "never" : state.auto_close })}
                    min={1}
                    max={WIZARD_MAX_FILES}
                    allowEmpty
                    decrementToEmpty={false}
                    emptyLabel={t("unlimited")}
                    emptyPlaceholder={t("fields.unlimitedSymbol")}
                    label={t("fields.maxFilesLabel")}
                  />
                </div>
                <div className="subm-amount">
                  <span className="subm-window-caption">{t("fields.maxSizeLabel")}</span>
                  <div className="subm-field-inline">
                    <NumberStepper
                      value={state.max_file_size_mb}
                      onChange={(value) => update({ max_file_size_mb: value === "" ? state.max_file_size_mb : value })}
                      min={1}
                      max={WIZARD_MAX_SIZE_MB}
                      label={t("fields.maxSizeLabel")}
                    />
                    <span>{t("fields.mb")}</span>
                  </div>
                </div>
              </div>
              {!internal ? (
                <div className="subm-field-stack">
                  <span className="subm-window-caption" id={ids("links")}>{t("reachableViaLabel")}</span>
                  {links.length === 0 ? (
                    <p className="subm-field-description">{t("noLinkYetHelp")}</p>
                  ) : (
                    <div className="subm-link-cards" role="group" aria-labelledby={ids("links")}>
                      {links.map((link) => {
                        const chosen = state.link_ids.includes(link.id);
                        return (
                          <button key={link.id} type="button" className="subm-link-card" aria-pressed={chosen} onClick={() => toggleLink(link.id)}>
                            <span className="subm-check" data-state={chosen ? "on" : "off"} aria-hidden="true" />
                            <span className="subm-link-card-text">
                              <span className="subm-link-card-name">
                                <span>{link.name}</span>
                                {link.is_default ? <Badge variant="neutral">{t("defaultLabel")}</Badge> : null}
                              </span>
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              ) : null}
              <div className="subm-field-stack">
                <span className="subm-window-caption" id={ids("auto-close")}>{t("autoCloseLabel")}</span>
                <SegmentedControl
                  aria-labelledby={ids("auto-close")}
                  value={state.auto_close}
                  onChange={(value) => update({ auto_close: value })}
                  options={[
                    { value: "never" as const, label: t("autoCloseNever") },
                    { value: "first_upload" as const, label: t("fields.autoCloseFirstUpload") },
                    { value: "max_files" as const, label: t("fields.autoCloseMaxFiles"), disabled: state.max_files_per_element === "" },
                  ]}
                />
              </div>
            </div>
          ) : null}
        </div>
      </>
    );
  }

  function stepReview(): ReactNode {
    const sentences = reviewSentences(
      state,
      {
        listName: selectedList?.name ?? null,
        responsibleLabel,
        personNames,
        linkNames: selectedLinks.map((link) => link.name),
        elementCount: preview?.element_count ?? null,
      },
      t,
    );
    const cannot = internal && preview ? preview.cannot_submit : 0;
    const names = preview?.cannot_submit_names ?? [];
    const moreNames = cannot - names.length;
    // Vorschau wie im Design «Abgaben neu»: mit Link die Abgabeseite, nur intern die Pendenz
    const sample = preview?.samples[0] ?? null;
    const sampleLabel = isManual ? state.title.trim() : sample?.label ?? null;
    const sampleEnd = isManual ? state.deadline || null : sample?.window_end ?? null;
    const hasPendingTodo = internal && (isManual ? state.responsible_participant_ids.length > 0 : Boolean(state.responsible_participant_source));
    return (
      <div className="subm-field-stack" data-testid="submission-wizard-review">
        <div className="subm-flow-review">
          <div className="subm-field-stack">
            <p className="subm-flow-sentence">{sentences.join(" ")}</p>
            <ul className="subm-flow-facts">
              <li>{t("flow.review.factScan")}</li>
              <li>{t("flow.review.factStorage")}</li>
            </ul>
            <div>
              <button type="button" className="button-ghost subm-flow-change" onClick={() => setStep(0)}>
                {t("flow.review.change")}
              </button>
            </div>
          </div>
          {!internal && sampleLabel ? (
            <div className="subm-flow-phone" role="img" aria-label={t("flow.review.boxPreviewLabel")}>
              <div className="subm-flow-phone-bar">
                <span className="subm-flow-phone-logo" aria-hidden="true">hX</span>
                <span>{tenantName ?? ""}</span>
              </div>
              <div className="subm-flow-phone-body">
                <span className="subm-flow-phone-eyebrow">{state.title.trim()}</span>
                <strong>{sampleLabel}</strong>
                {sampleEnd ? <span className="subm-flow-phone-date">{t("flow.review.openUntil", { date: formatDate(sampleEnd) })}</span> : null}
                <span className="subm-flow-drop">
                  {t("flow.review.chooseFiles")}
                  <small>{t("flow.review.maxSize", { size: state.max_file_size_mb })}</small>
                </span>
              </div>
            </div>
          ) : null}
          {hasPendingTodo && sampleLabel ? (
            <div className="subm-flow-todo" role="img" aria-label={t("flow.review.todoPreviewLabel")}>
              <span className="subm-flow-todo-label">{t("flow.review.todoPreviewTitle")}</span>
              <div className="subm-flow-todo-card">
                <strong>{isManual ? sampleLabel : t("flow.review.todoTitle", { title: state.title.trim(), element: sampleLabel })}</strong>
                <small className="muted">
                  {sampleEnd ? t("flow.review.todoDue", { date: formatDate(sampleEnd) }) : t("flow.review.todoNoDue")}
                </small>
                <span className="subm-flow-drop">
                  {t("flow.review.uploadFile")}
                  <small>{t("flow.review.onlyForYou")}</small>
                </span>
              </div>
            </div>
          ) : null}
        </div>
        {cannot > 0 ? (
          <StatusBanner
            tone="warning"
            message={
              moreNames > 0
                ? t("flow.review.cannotSubmitMore", { names: names.join(", "), count: moreNames })
                : t("flow.review.cannotSubmit", { names: names.join(", ") })
            }
          />
        ) : null}
      </div>
    );
  }

  const body = currentStep === "what" ? stepWhat() : currentStep === "who" ? stepWho() : currentStep === "when" ? stepWhen() : stepReview();

  return (
    <Modal open={open} title={t("flow.title")} className="subm-edit-modal subm-edit-modal-wizard" hideCloseButton onClose={onClose}>
      <ModalSaveForm className="subm-edit-form" onSubmit={handleSubmit}>
        <header className="subm-edit-heading">
          <div className="subm-edit-eyebrow">
            {t("newAssignment")}
            {tenantName ? <><span aria-hidden="true">·</span><span>{tenantName}</span></> : null}
          </div>
          <h2 className="subm-edit-question">{state.title.trim() || t("flow.title")}</h2>
          <button type="button" className="subm-edit-close" title={t("close")} aria-label={t("close")} onClick={onClose}><ActionIcon name="close" /></button>
        </header>

        <div className="subm-edit-main">
          <ol className="subm-edit-steps subm-flow-steps">
            {WIZARD_STEPS.map((key, index) => (
              <li key={key}>
                <button
                  type="button"
                  className="subm-edit-step"
                  aria-label={`${index + 1}. ${t(`flow.steps.${key}`)}`}
                  aria-current={index === step ? "step" : undefined}
                  data-done={index < step ? "true" : undefined}
                  disabled={index > maxReachable}
                  onClick={() => setStep(index)}
                >
                  <span className="subm-edit-step-bar" aria-hidden="true" />
                  <span>{index + 1}. {t(`flow.steps.${key}`)}</span>
                </button>
              </li>
            ))}
          </ol>
          <div className="subm-edit-step-body subm-edit-reveal" key={currentStep}>
            <div className="subm-edit-step-heading">
              <h3 className="subm-edit-question">{t(`flow.questions.${currentStep}`)}</h3>
              <span>{t(`flow.questionHelp.${currentStep}`)}</span>
            </div>
            {body}
          </div>
        </div>

        <footer className="subm-edit-footer">
          <p className="subm-edit-footer-summary">{t("flow.footer")}</p>
          <div className="subm-edit-actions">
            {problemText ? <span className="subm-edit-problem" role="status">{problemText}</span> : null}
            <button type="button" className="button-secondary" onClick={step === 0 ? onClose : () => setStep(step - 1)}>
              {step === 0 ? t("cancel") : t("wizard.back")}
            </button>
            {/* Eigene keys: sonst wird derselbe Knopf beim Klick auf «Weiter» zum Submit-Knopf und
                der Browser sendet das Formular noch im selben Klick ab. */}
            {step < lastStep ? (
              <button key="flow-next" type="button" className="button-primary" disabled={problem !== null} onClick={() => setStep(step + 1)}>
                {t("wizard.next")}
              </button>
            ) : (
              <button key="flow-create" data-modal-save type="submit" className="button-primary" disabled={problem !== null || saving}>
                {t("flow.create")}
              </button>
            )}
          </div>
        </footer>
      </ModalSaveForm>
    </Modal>
  );
}
