"use client";

import { FormEvent, ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { TemplateAttendanceDefaultsFields } from "@/components/attendance/template-attendance-defaults";
import { ReadingCircleManageLink, ReadingCircleSelect, useReadingCircles } from "@/components/reading-circles/reading-circle-select";
import { ActionIcon } from "@/components/ui/action-icons";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { NavIcon, NavIconKey } from "@/components/ui/nav-icons";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useRadioGroupKeys } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { rovingKeyDown } from "@/lib/a11y/roving";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { CircleRef, TemplateAttendanceDefaults } from "@/lib/attendance/api";
import { showsCycleField } from "@/lib/cycles/primary";
import { formatDate } from "@/lib/utils/format";
import type { CycleConfigSummary, TemplateSummary } from "@/types/api";

/** Antwort von GET /api/templates/pattern-preview (nur lesend, rechnet im Backend). */
export type TemplatePatternPreview = {
  protocol_date: string;
  protocol_number: string | null;
  title: string | null;
  suggested_protocol_number_pattern: string;
  suggested_title_pattern: string;
  suggested_protocol_number: string | null;
  suggested_title: string | null;
  sensitive_internal_allowed: boolean;
  placeholders: Record<string, string>;
  unknown_protocol_number_placeholders: UnknownPlaceholder[];
  unknown_title_placeholders: UnknownPlaceholder[];
};

/** Platzhalter, den hocX nicht kennt, mit dem ähnlichsten bekannten (oder null). */
export type UnknownPlaceholder = { token: string; suggestion: string | null };

type SectionId = "general" | "numbering" | "access" | "flow" | "attendance";

type Draft = {
  name: string;
  description: string;
  cycle_config_id: string;
  protocol_number_pattern: string;
  title_pattern: string;
  todo_due_event_tag: string;
  auto_create_next_protocol: boolean;
  reading_circle_id: string | null;
  classification: number;
  sensitive_content_internal: boolean;
};

const SECTION_FIELDS: Record<Exclude<SectionId, "attendance">, (keyof Draft)[]> = {
  general: ["name", "description", "cycle_config_id"],
  numbering: ["protocol_number_pattern", "title_pattern"],
  access: ["reading_circle_id", "classification", "sensitive_content_internal"],
  flow: ["todo_due_event_tag", "auto_create_next_protocol"],
};

const SECTION_ICONS: Record<SectionId, NavIconKey> = {
  general: "templates",
  numbering: "lists",
  access: "lock",
  flow: "todos",
  attendance: "participants",
};

/** Platzhalter mit Übersetzungsschlüssel ihrer Bedeutung (Werte rechnet das Backend). */
const PLACEHOLDER_KEYS: Record<string, string> = {
  vorlage: "vorlage",
  n: "n",
  n_year: "nYear",
  n_month: "nMonth",
  n_cycle: "nCycle",
  n_cycle_all: "nCycleAll",
  cycle_yyyy_start: "cycleStart",
  cycle_yyyy_end: "cycleEnd",
  "date:DD.MM.YYYY": "dateLong",
  "date:DD.MM.YY": "dateShort",
  "date:DD.MM": "dateDayMonth",
  "date:YYYY-MM-DD": "dateIso",
  yyyy: "yyyy",
  yy: "yy",
  mm: "mm",
  m: "m",
  dd: "dd",
  d: "d",
};
const NUMBER_CHIPS = ["n", "n_year", "n_month", "n_cycle", "cycle_yyyy_start", "yy"];
const TITLE_CHIPS = ["vorlage", "n_cycle", "date:DD.MM.YYYY", "yy", "mm"];

function draftFrom(template: TemplateSummary): Draft {
  return {
    name: template.name,
    description: template.description ?? "",
    cycle_config_id: template.cycle_config_id ? String(template.cycle_config_id) : "",
    protocol_number_pattern: template.protocol_number_pattern ?? "",
    title_pattern: template.title_pattern ?? "",
    todo_due_event_tag: template.todo_due_event_tag ?? "",
    auto_create_next_protocol: Boolean(template.auto_create_next_protocol),
    reading_circle_id: template.default_reading_circle_id ?? null,
    classification: template.classification ?? 1,
    sensitive_content_internal: Boolean(template.sensitive_content_internal),
  };
}

type Props = {
  template: TemplateSummary;
  availableCycleConfigs: CycleConfigSummary[];
  eventTags: string[];
  canManageReadingCircles?: boolean;
  /** Link «Zugriff › Sicherheit» nur für Personen, die die Seite öffnen dürfen */
  canOpenSecuritySettings?: boolean;
  onClose: () => void;
  onSaved: (updated: TemplateSummary) => void;
};

/**
 * Vorlagen-Einstellungen (1.16, neu nach Design «hocX Vorlagen-Einstellungen»): Bereiche links,
 * Inhalt rechts (unter 900 px Reiter oben), fester Fuss mit Speichern. Wird beim Öffnen neu
 * gemountet, ein Abbrechen verwirft also den Entwurf. Die Vorschau von Nummer und Titel rechnet das
 * Backend (GET /api/templates/pattern-preview, nur lesend).
 */
export function TemplateSettingsModal({
  template,
  availableCycleConfigs,
  eventTags,
  canManageReadingCircles = false,
  canOpenSecuritySettings = false,
  onClose,
  onSaved,
}: Props) {
  const t = useTranslations("templates.settingsDialog");
  const tReadingCircle = useTranslations("protocols.readingCircle");
  const tClassification = useTranslations("protocols.classification");
  const tLevel = useTranslations("common.classification");
  const tAttendance = useTranslations("templates.attendanceDefaults");
  const locale = useLocale();
  const confirm = useConfirm();
  const baseId = useId();
  const formId = `${baseId}-form`;
  const panelId = `${baseId}-panel`;

  const initial = useMemo(() => draftFrom(template), [template]);
  const [draft, setDraft] = useState<Draft>(initial);
  const [section, setSection] = useState<SectionId>("general");
  const [nameError, setNameError] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [showAllTokens, setShowAllTokens] = useState(false);
  const nameRef = useRef<HTMLInputElement>(null);
  const numberRef = useRef<HTMLInputElement>(null);
  const titleRef = useRef<HTMLInputElement>(null);

  const { circles: readingCircles } = useReadingCircles(true);
  const [attendance, setAttendance] = useState<TemplateAttendanceDefaults | null>(null);
  const [attendanceLoaded, setAttendanceLoaded] = useState<TemplateAttendanceDefaults | null>(null);
  const [invitationCircles, setInvitationCircles] = useState<CircleRef[] | null>(null);
  useEffect(() => {
    let cancelled = false;
    browserApiFetch<TemplateAttendanceDefaults>(`/api/templates/${template.id}/attendance-defaults`)
      .then((loaded) => { if (!cancelled) { setAttendance(loaded); setAttendanceLoaded(loaded); } })
      // Ohne Antwort (z. B. Funktion nicht gebucht) entfällt der Bereich
      .catch(() => { if (!cancelled) setAttendance(null); });
    browserApiFetch<CircleRef[]>("/api/attendance/circles")
      .then((loaded) => { if (!cancelled) setInvitationCircles(loaded); })
      .catch(() => { if (!cancelled) setInvitationCircles([]); });
    return () => { cancelled = true; };
  }, [template.id]);

  // Vorschau (Backend, nur lesend), kurz verzögert nach jeder Eingabe; ältere Antworten verfallen
  const [preview, setPreview] = useState<TemplatePatternPreview | null>(null);
  const [previewFailed, setPreviewFailed] = useState(false);
  const previewRequest = useRef(0);
  useEffect(() => {
    const request = ++previewRequest.current;
    const params = new URLSearchParams({ template_id: template.id, name: draft.name });
    if (draft.cycle_config_id) params.set("cycle_config_id", draft.cycle_config_id);
    if (draft.protocol_number_pattern) params.set("protocol_number_pattern", draft.protocol_number_pattern);
    if (draft.title_pattern) params.set("title_pattern", draft.title_pattern);
    const timer = window.setTimeout(() => {
      browserApiFetch<TemplatePatternPreview>(`/api/templates/pattern-preview?${params.toString()}`)
        .then((loaded) => {
          if (request !== previewRequest.current) return;
          setPreview(loaded);
          setPreviewFailed(false);
        })
        .catch(() => { if (request === previewRequest.current) setPreviewFailed(true); });
    }, 250);
    return () => window.clearTimeout(timer);
  }, [template.id, draft.name, draft.cycle_config_id, draft.protocol_number_pattern, draft.title_pattern]);

  const attendanceChanged = Boolean(attendance && JSON.stringify(attendance) !== JSON.stringify(attendanceLoaded));
  const changedSections = useMemo(() => {
    const changed = new Set<SectionId>();
    for (const [id, fields] of Object.entries(SECTION_FIELDS) as [Exclude<SectionId, "attendance">, (keyof Draft)[]][]) {
      if (fields.some((field) => draft[field] !== initial[field])) changed.add(id);
    }
    if (attendanceChanged) changed.add("attendance");
    return changed;
  }, [draft, initial, attendanceChanged]);

  const exceptionAllowed = preview?.sensitive_internal_allowed ?? false;
  // Schalter gesperrt, wenn die Organisation die Ausnahme nicht erlaubt (ausschalten geht immer)
  const exceptionLocked = !exceptionAllowed && !draft.sensitive_content_internal;

  function update<K extends keyof Draft>(field: K, value: Draft[K]) {
    setDraft((current) => ({ ...current, [field]: value }));
    if (field === "name" && String(value).trim()) setNameError(false);
  }

  function unknownFor(field: "protocol_number_pattern" | "title_pattern"): UnknownPlaceholder[] {
    if (!preview || !draft[field]) return [];
    return (field === "protocol_number_pattern" ? preview.unknown_protocol_number_placeholders : preview.unknown_title_placeholders) ?? [];
  }

  function replaceToken(field: "protocol_number_pattern" | "title_pattern", token: string, replacement: string) {
    update(field, draft[field].split(token).join(replacement));
  }

  function insertToken(field: "protocol_number_pattern" | "title_pattern", token: string) {
    const input = (field === "protocol_number_pattern" ? numberRef : titleRef).current;
    const value = draft[field];
    const text = `[${token}]`;
    const start = input?.selectionStart ?? value.length;
    const end = input?.selectionEnd ?? value.length;
    update(field, value.slice(0, start) + text + value.slice(end));
    window.requestAnimationFrame(() => {
      if (!input) return;
      input.focus();
      input.setSelectionRange(start + text.length, start + text.length);
    });
  }

  const sectionLabel = (id: SectionId) => t(`sections.${id}.label`);
  const cycleName = availableCycleConfigs.find((cycle) => String(cycle.id) === draft.cycle_config_id)?.name;
  const circleName = readingCircles?.find((circle) => circle.id === draft.reading_circle_id)?.name;
  const summaries: Record<SectionId, string> = {
    general: cycleName ? t("sections.general.summaryCycle", { cycle: cycleName }) : t("sections.general.summary"),
    numbering: preview?.protocol_number
      ? t("sections.numbering.summary", { number: preview.protocol_number })
      : t("sections.numbering.summaryManual"),
    access: t("sections.access.summary", {
      level: draft.classification >= 2 ? tLevel("confidential") : tLevel("internal"),
      circle: draft.reading_circle_id ? circleName ?? t("sections.access.circleSet") : t("sections.access.noCircle"),
    }),
    flow: t("sections.flow.summary", {
      tag: draft.todo_due_event_tag || t("allEvents"),
      mode: draft.auto_create_next_protocol ? t("sections.flow.auto") : t("sections.flow.manual"),
    }),
    attendance: attendance?.attendance_enabled_default ? t("sections.attendance.summaryOn") : t("sections.attendance.summaryOff"),
  };
  const sections: SectionId[] = attendance ? ["general", "numbering", "access", "flow", "attendance"] : ["general", "numbering", "access", "flow"];

  async function requestClose() {
    if (saving) return;
    if (changedSections.size === 0) {
      onClose();
      return;
    }
    const names = new Intl.ListFormat(locale, { type: "conjunction" }).format(
      sections.filter((id) => changedSections.has(id)).map((id) => `«${sectionLabel(id)}»`)
    );
    const discard = await confirm({
      title: t("discard.title"),
      message: t("discard.message", { sections: names }),
      confirmLabel: t("discard.confirm"),
      cancelLabel: t("discard.keepEditing"),
      tone: "danger",
    });
    if (discard) onClose();
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    if (!draft.name.trim()) {
      setNameError(true);
      setSection("general");
      window.requestAnimationFrame(() => nameRef.current?.focus());
      return;
    }
    // Unbekannte Platzhalter in geänderten Mustern: nicht speichern, Feld zeigen (gespeicherte
    // Altwerte bleiben erlaubt, wie im Backend)
    const invalidField = (["protocol_number_pattern", "title_pattern"] as const).find(
      (field) => draft[field] !== initial[field] && unknownFor(field).length > 0
    );
    if (invalidField) {
      setSection("numbering");
      window.requestAnimationFrame(() => (invalidField === "protocol_number_pattern" ? numberRef : titleRef).current?.focus());
      return;
    }
    setSaving(true);
    setSaveError(null);
    let classificationSaved = false;
    try {
      let updated: TemplateSummary | null = null;
      // Zuerst die Klassifizierung: tiefer setzen bzw. Ausnahme einschalten verlangt die Bestätigung
      // mit dem zweiten Faktor. Bricht jemand dort ab, ist noch nichts gespeichert.
      const classificationChanges: Record<string, number | boolean> = {};
      if (draft.classification !== initial.classification) classificationChanges.classification = draft.classification;
      if (draft.sensitive_content_internal !== initial.sensitive_content_internal) {
        classificationChanges.sensitive_content_internal = draft.sensitive_content_internal;
      }
      if (Object.keys(classificationChanges).length > 0) {
        updated = await browserApiFetch<TemplateSummary>(`/api/templates/${template.id}`, {
          method: "PATCH",
          body: JSON.stringify(classificationChanges),
          stepUpDescription: tClassification("templateStepUp"),
        });
        classificationSaved = true;
      }
      const basicsChanged = (["general", "numbering", "flow"] as const).some((id) => changedSections.has(id));
      if (basicsChanged) {
        updated = await browserApiFetch<TemplateSummary>(`/api/templates/${template.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            name: draft.name.trim(),
            description: draft.description || null,
            cycle_config_id: draft.cycle_config_id || null,
            protocol_number_pattern: draft.protocol_number_pattern || null,
            title_pattern: draft.title_pattern || null,
            todo_due_event_tag: draft.todo_due_event_tag || null,
            auto_create_next_protocol: draft.auto_create_next_protocol,
          }),
        });
      }
      if (draft.reading_circle_id !== initial.reading_circle_id) {
        updated = await browserApiFetch<TemplateSummary>(`/api/templates/${template.id}/reading-circle`, {
          method: "PUT",
          body: JSON.stringify({ circle_id: draft.reading_circle_id }),
        });
      }
      if (attendance && attendanceChanged) {
        try {
          await browserApiFetch(`/api/templates/${template.id}/attendance-defaults`, { method: "PUT", body: JSON.stringify(attendance) });
        } catch {
          // Anwesenheit ist ein eigener Endpunkt: der Rest bleibt gespeichert, der Dialog sagt es
          setSaving(false);
          setSaveError(tAttendance("saveFailed"));
          setSection("attendance");
          if (updated) onSaved(updated);
          return;
        }
      }
      onSaved(updated ?? template);
    } catch (error) {
      const message = apiErrorMessage(error, tClassification, "apiErrors", error instanceof Error ? error.message : t("errors.unknown"));
      setSaveError(classificationSaved ? t("errors.partial", { message }) : t("errors.saveFailed", { message }));
      setSaving(false);
    }
  }

  function renderTabs() {
    return (
      <div
        className="template-settings-nav"
        role="tablist"
        aria-orientation="vertical"
        aria-label={t("sectionsLabel")}
        onKeyDown={(event) =>
          rovingKeyDown(event, {
            itemSelector: '[role="tab"]',
            orientation: "both",
            onMove: (element) => element.dataset.section && setSection(element.dataset.section as SectionId),
          })
        }
      >
        {sections.map((id) => {
          const active = id === section;
          return (
            <button
              key={id}
              type="button"
              role="tab"
              id={`${baseId}-tab-${id}`}
              data-section={id}
              aria-selected={active}
              aria-controls={active ? panelId : undefined}
              tabIndex={active ? 0 : -1}
              className={active ? "template-settings-tab template-settings-tab-active" : "template-settings-tab"}
              onClick={() => setSection(id)}
            >
              <NavIcon name={SECTION_ICONS[id]} className="template-settings-tab-icon" />
              <span className="template-settings-tab-text">
                <span className="template-settings-tab-label">
                  {sectionLabel(id)}
                  {changedSections.has(id) ? (
                    <span className="template-settings-dot" title={t("changed")}>
                      <span className="visually-hidden">{t("changed")}</span>
                    </span>
                  ) : null}
                </span>
                <span className="template-settings-tab-summary">{summaries[id]}</span>
              </span>
            </button>
          );
        })}
      </div>
    );
  }

  function sectionHead(id: SectionId) {
    return (
      <div className="template-settings-head">
        <h3>{sectionLabel(id)}</h3>
        <p className="muted">{t(`sections.${id}.intro`)}</p>
      </div>
    );
  }

  function renderGeneral() {
    const nameErrorId = `${baseId}-name-error`;
    return (
      <>
        {sectionHead("general")}
        <label className="field-stack">
          <span className="field-label">{t("nameLabel")}</span>
          <input
            ref={nameRef}
            value={draft.name}
            required
            aria-invalid={nameError || undefined}
            aria-describedby={nameError ? nameErrorId : undefined}
            onChange={(event) => update("name", event.target.value)}
          />
          {nameError ? <span className="field-error" id={nameErrorId}>{t("nameRequired")}</span> : null}
        </label>
        <label className="field-stack">
          <span className="field-label">{t("descriptionLabel")}</span>
          <textarea rows={3} value={draft.description} onChange={(event) => update("description", event.target.value)} />
          <span className="field-help">{t("descriptionHelp")}</span>
        </label>
        {showsCycleField(availableCycleConfigs, draft.cycle_config_id, { isNew: false }) ? (
          <div className="field-stack">
            <span className="field-label" id={`${baseId}-cycle-label`}>{t("cycleLabel")}</span>
            <SearchableSelect
              options={availableCycleConfigs}
              getId={(cycle) => cycle.id}
              getLabel={(cycle) => cycle.name}
              value={draft.cycle_config_id || null}
              onChange={(cycle) => update("cycle_config_id", cycle ? String(cycle.id) : "")}
              nullLabel={t("noCycle")}
              triggerProps={{ "aria-labelledby": `${baseId}-cycle-label` }}
            />
            <span className="field-help">
              {t("cycleHelp")}{" "}
              <a className="help-popover-link" href="/cycles">{t("cycleManage")}</a>
            </span>
          </div>
        ) : null}
      </>
    );
  }

  function patternField(field: "protocol_number_pattern" | "title_pattern") {
    const isNumber = field === "protocol_number_pattern";
    const value = draft[field];
    const result = isNumber ? preview?.protocol_number : preview?.title;
    const suggestedPattern = isNumber ? preview?.suggested_protocol_number_pattern : preview?.suggested_title_pattern;
    const suggestedResult = isNumber ? preview?.suggested_protocol_number : preview?.suggested_title;
    const chips = isNumber ? NUMBER_CHIPS : TITLE_CHIPS;
    const helpId = `${baseId}-${field}-help`;
    const resultId = `${baseId}-${field}-result`;
    const errorId = `${baseId}-${field}-error`;
    const unknown = unknownFor(field);
    return (
      <div className="template-settings-pattern">
        <label className="field-stack">
          <span className="field-label">{isNumber ? t("numberLabel") : t("titleLabel")}</span>
          <input
            ref={isNumber ? numberRef : titleRef}
            value={value}
            maxLength={500}
            placeholder={suggestedPattern ?? ""}
            aria-invalid={unknown.length > 0 || undefined}
            aria-describedby={unknown.length > 0 ? `${errorId} ${helpId} ${resultId}` : `${helpId} ${resultId}`}
            onChange={(event) => update(field, event.target.value)}
          />
          <span className="field-help" id={helpId}>{isNumber ? t("numberHelp") : t("titleHelp")}</span>
        </label>
        {unknown.length > 0 ? (
          <div className="template-settings-unknown" id={errorId}>
            {unknown.map((item) => (
              <p key={item.token} className="field-error">
                {item.suggestion
                  ? t("unknownWithSuggestion", { token: item.token, suggestion: item.suggestion })
                  : t("unknown", { token: item.token })}
                {item.suggestion ? (
                  <>
                    {" "}
                    <button
                      type="button"
                      className="button-ghost template-settings-fix"
                      aria-label={t("replaceTokenLabel", { token: item.token, suggestion: item.suggestion })}
                      onClick={() => replaceToken(field, item.token, item.suggestion as string)}
                    >
                      {t("replaceToken")}
                    </button>
                  </>
                ) : null}
              </p>
            ))}
          </div>
        ) : null}
        <div className="template-settings-result" id={resultId} aria-live="polite">
          {value ? (
            result && unknown.length === 0 ? <span>{t("result")} <strong className="num">{result}</strong></span> : null
          ) : suggestedPattern ? (
            <>
              <span>
                {t("suggestion")} <code>{suggestedPattern}</code>
                {suggestedResult ? <> · {t("result")} <strong className="num">{suggestedResult}</strong></> : null}
              </span>
              <button
                type="button"
                className="button-secondary"
                aria-label={isNumber ? t("applyNumber") : t("applyTitle")}
                onClick={() => update(field, suggestedPattern)}
              >
                {t("apply")}
              </button>
            </>
          ) : null}
        </div>
        <div className="template-settings-chips" role="group" aria-label={isNumber ? t("chipsNumber") : t("chipsTitle")}>
          {chips.map((token) => {
            const meaning = t(`tokens.${PLACEHOLDER_KEYS[token]}`);
            return (
              <button
                key={token}
                type="button"
                className="template-settings-chip"
                title={meaning}
                aria-label={t("insertToken", { token: `[${token}]`, meaning })}
                onClick={() => insertToken(field, token)}
              >
                <ActionIcon name="add" />
                [{token}]
              </button>
            );
          })}
        </div>
      </div>
    );
  }

  function renderNumbering() {
    const dateLabel = preview ? formatDate(preview.protocol_date) : "";
    return (
      <>
        {sectionHead("numbering")}
        <div className="template-settings-preview" aria-live="polite">
          <span className="template-settings-preview-label">
            <ActionIcon name="protocol" />
            {t("preview.label")}
          </span>
          {previewFailed ? (
            <span className="field-error">{t("preview.failed")}</span>
          ) : (
            <div className="template-settings-preview-values">
              <span>
                <small>{t("preview.number")}</small>
                <strong className="num">{preview ? preview.protocol_number ?? t("preview.numberManual") : "…"}</strong>
              </span>
              <span>
                <small>{t("preview.title")}</small>
                <strong>{preview ? preview.title ?? dateLabel : "…"}</strong>
              </span>
            </div>
          )}
          {preview && !previewFailed ? <span className="template-settings-preview-note">{t("preview.date", { date: dateLabel })}</span> : null}
        </div>
        {patternField("protocol_number_pattern")}
        {patternField("title_pattern")}
        <button
          type="button"
          className="button-ghost template-settings-more"
          aria-expanded={showAllTokens}
          aria-controls={`${baseId}-tokens`}
          onClick={() => setShowAllTokens((current) => !current)}
        >
          {showAllTokens ? t("hideAll") : t("showAll")}
        </button>
        {showAllTokens ? (
          <div className="template-settings-tokens" id={`${baseId}-tokens`}>
            <DataTable
              density="compact"
              columns={[
                { key: "token", label: t("table.token") },
                { key: "meaning", label: t("table.meaning") },
                { key: "example", label: t("table.example") },
              ]}
            >
              {Object.entries(PLACEHOLDER_KEYS).map(([token, key]) => (
                <tr key={token}>
                  <td><code>[{token}]</code></td>
                  <td>{t(`tokens.${key}`)}</td>
                  <td className="num">{preview?.placeholders[token] ?? ""}</td>
                </tr>
              ))}
            </DataTable>
            <p className="field-help">{t("bracketsNote")}</p>
          </div>
        ) : null}
      </>
    );
  }

  function renderAccess() {
    const lockId = `${baseId}-exception-lock`;
    return (
      <>
        {sectionHead("access")}
        <div className="field-stack">
          <span className="field-label" id={`${baseId}-circle-label`}>{tReadingCircle("templateLabel")}</span>
          <ReadingCircleSelect
            circles={readingCircles ?? []}
            value={draft.reading_circle_id}
            onChange={(id) => update("reading_circle_id", id)}
            disabled={readingCircles === null}
            labelledBy={`${baseId}-circle-label`}
          />
          <span className="field-help">{t("readingCircleHelp")}</span>
          {canManageReadingCircles ? <ReadingCircleManageLink /> : null}
        </div>
        <ClassificationOptions
          label={tClassification("templateLabel")}
          value={draft.classification}
          onChange={(level) => update("classification", level)}
          options={[
            { level: 1, title: tLevel("internal"), hint: t("classification.internalHint"), icon: "lock" },
            { level: 2, title: tLevel("confidential"), hint: t("classification.confidentialHint"), icon: "shield" },
          ]}
        />
        <p className="template-settings-callout">
          <ActionIcon name="lock" />
          <span>{t("classification.contentNote")}</span>
        </p>
        <Switch
          className={exceptionLocked ? "template-settings-switch template-settings-switch-locked" : "template-settings-switch"}
          checked={draft.sensitive_content_internal}
          disabled={exceptionLocked}
          onChange={(checked) => update("sensitive_content_internal", checked)}
          label={t("classification.exceptionLabel")}
          help={
            <>
              {t("classification.exceptionHelp")}
              {exceptionLocked && preview ? (
                <span className="template-settings-lock" id={lockId}>
                  <ActionIcon name="lock" />
                  {t("classification.exceptionLocked")}
                  {canOpenSecuritySettings ? <> <a className="help-popover-link" href="/users/security">{t("classification.exceptionLockedLink")}</a></> : null}
                </span>
              ) : null}
            </>
          }
        />
        <p className="template-settings-stepup">
          <ActionIcon name="lock" />
          {t("classification.stepUpNote")}
        </p>
      </>
    );
  }

  function renderFlow() {
    return (
      <>
        {sectionHead("flow")}
        <div className="field-stack">
          <span className="field-label" id={`${baseId}-tag-label`}>{t("todoTagLabel")}</span>
          <SearchableSelect
            options={eventTags}
            getId={(tag) => tag}
            getLabel={(tag) => tag}
            value={draft.todo_due_event_tag || null}
            onChange={(tag) => update("todo_due_event_tag", tag ?? "")}
            nullLabel={t("allEvents")}
            triggerProps={{ "aria-labelledby": `${baseId}-tag-label` }}
          />
          <span className="field-help">{t("todoTagHelp")}</span>
        </div>
        <Switch
          className="template-settings-switch"
          checked={draft.auto_create_next_protocol}
          onChange={(checked) => update("auto_create_next_protocol", checked)}
          label={t("autoCreateLabel")}
          help={t("autoCreateHelp")}
        />
      </>
    );
  }

  function renderAttendance() {
    if (!attendance) return null;
    return (
      <>
        {sectionHead("attendance")}
        <TemplateAttendanceDefaultsFields value={attendance} circles={invitationCircles} onChange={setAttendance} />
      </>
    );
  }

  const content: Record<SectionId, () => ReactNode> = {
    general: renderGeneral,
    numbering: renderNumbering,
    access: renderAccess,
    flow: renderFlow,
    attendance: renderAttendance,
  };

  const footer = (
    <>
      {changedSections.size > 0 ? (
        <span className="template-settings-dirty">
          <span className="template-settings-dot" aria-hidden="true" />
          {t("footer.changed", { count: changedSections.size })}
        </span>
      ) : (
        <span className="muted template-settings-saved">{t("footer.saved")}</span>
      )}
      <div className="modal-footer-actions">
        <button type="button" className="button-ghost" onClick={() => void requestClose()} disabled={saving}>
          {t("footer.cancel")}
        </button>
        <button type="submit" form={formId} data-modal-save className="button-primary" disabled={saving}>
          {saving ? t("footer.saving") : t("footer.save")}
        </button>
      </div>
    </>
  );

  return (
    <Modal
      open
      onClose={() => void requestClose()}
      title={t("title")}
      header={
        <div>
          <p className="template-settings-eyebrow">{t("eyebrow")}</p>
          <h2 id={`${baseId}-title`}>{template.name}</h2>
          <p className="muted">{t("description")}</p>
        </div>
      }
      labelledBy={`${baseId}-title`}
      size="wide"
      className="template-settings-modal"
      footer={footer}
    >
      <ModalSaveForm id={formId} className="template-settings-body" onSubmit={save} noValidate>
        {renderTabs()}
        <div
          className="template-settings-main"
          role="tabpanel"
          id={panelId}
          aria-labelledby={`${baseId}-tab-${section}`}
        >
          {saveError ? <StatusBanner tone="error" message={saveError} /> : null}
          {content[section]()}
        </div>
      </ModalSaveForm>
    </Modal>
  );
}

type ClassificationOption = { level: number; title: string; hint: string; icon: NavIconKey };

/** Klassifizierung als Optionskarten (Radiogruppe, Tastatur wie SegmentedControl). */
function ClassificationOptions({ label, value, options, onChange }: {
  label: string;
  value: number;
  options: ClassificationOption[];
  onChange: (level: number) => void;
}) {
  const labelId = useId();
  const itemProps = useRadioGroupKeys(options.length, options.findIndex((option) => option.level === value), (index) => onChange(options[index].level));
  return (
    <div className="field-stack">
      <span className="field-label" id={labelId}>{label}</span>
      <div className="template-settings-options" role="radiogroup" aria-labelledby={labelId}>
        {options.map((option, index) => {
          const { ref, ...keys } = itemProps(index);
          const selected = option.level === value;
          return (
            <button
              key={option.level}
              ref={ref}
              type="button"
              role="radio"
              aria-checked={selected}
              className={selected ? "template-settings-option template-settings-option-selected" : "template-settings-option"}
              onClick={() => onChange(option.level)}
              {...keys}
            >
              <span className="template-settings-option-icon" aria-hidden="true"><NavIcon name={option.icon} /></span>
              <span className="template-settings-option-text">
                <strong>{option.title}</strong>
                <small>{option.hint}</small>
              </span>
              <span className="template-settings-option-radio" aria-hidden="true" />
            </button>
          );
        })}
      </div>
    </div>
  );
}
