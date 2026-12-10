/**
 * Erstell-Assistent «Neue Abgabe» (1.14, Paket «Abgaben neu»): Zustand, Vorlagen, Prüfung je
 * Schritt und daraus der Body für POST /api/submission-assignments bzw. …/preview. Rein (ohne
 * React), damit Payload und Regeln getestet sind. Regeln wie das Backend
 * (schemas/submission.py, SubmissionService._validate_source_fields_dict, _ensure_internal_responsible).
 */
import type {
  SubmissionAccessMode,
  SubmissionAutoClose,
  SubmissionPreview,
  SubmissionPreviewRequest,
  SubmissionSourceType,
} from "@/types/api";

export const WIZARD_STEPS = ["what", "who", "when", "review"] as const;
export type WizardStep = (typeof WIZARD_STEPS)[number];

/** «manual» = offen, bis du schliesst; «around» = rund um den Anlass (nur Termine); «deadline» = Stichtag. */
export type WindowMode = "manual" | "around" | "deadline";

/** Dateigruppen im Assistenten; leer gewählt = alle Dateien. */
export const FILE_GROUPS = {
  photos: ["jpg", "jpeg", "png", "gif", "webp", "heic", "heif"],
  videos: ["mp4", "mov", "m4v"],
  pdf: ["pdf"],
  office: ["doc", "docx", "xls", "xlsx", "ppt", "pptx", "pages", "key", "numbers"],
} as const;
export type FileGroup = keyof typeof FILE_GROUPS;
export const FILE_GROUP_KEYS = Object.keys(FILE_GROUPS) as FileGroup[];

export const TEMPLATE_KEYS = ["photos", "reports", "listDocs", "once", "blank"] as const;
export type TemplateKey = (typeof TEMPLATE_KEYS)[number];

export type WizardState = {
  template: TemplateKey | null;
  /** null = noch nicht entschieden (Grundsatzentscheid in Schritt 1 ist Pflicht) */
  access_mode: SubmissionAccessMode | null;
  title: string;
  description: string;
  source_type: SubmissionSourceType;
  tag_filter: string;
  cycle_config_id: string;
  cycle_offsets: number[];
  list_definition_id: string;
  /** Terminfeld bzw. Spalten-Key der Liste; "" = niemand Bestimmtes */
  responsible_participant_source: string;
  /** Einmalige Sammlung: Personen, die eine Pendenz bekommen */
  responsible_participant_ids: string[];
  window_mode: WindowMode;
  offset_days_before: number | "";
  offset_days_after: number | "";
  deadline: string;
  file_groups: FileGroup[];
  max_files_per_element: number | "";
  max_file_size_mb: number;
  auto_close: SubmissionAutoClose;
  link_ids: string[];
};

export const initialWizardState: WizardState = {
  template: null,
  access_mode: null,
  title: "",
  description: "",
  source_type: "events",
  tag_filter: "",
  cycle_config_id: "",
  cycle_offsets: [],
  list_definition_id: "",
  responsible_participant_source: "",
  responsible_participant_ids: [],
  window_mode: "manual",
  offset_days_before: "",
  offset_days_after: "",
  deadline: "",
  file_groups: [],
  max_files_per_element: 5,
  max_file_size_mb: 25,
  auto_close: "never",
  link_ids: [],
};

/** Grösstes Zeitfenster in Tagen (Backend OFFSET_DAYS_MAX). */
export const WIZARD_OFFSET_MAX = 3650;
export const WIZARD_MAX_FILES = 999;
export const WIZARD_MAX_SIZE_MB = 100;
/** Videogrenze wie der Standard des Backends (max_video_size_mb). */
const MAX_VIDEO_SIZE_MB = 1024;

export function addDaysIso(iso: string, days: number): string {
  const [year, month, day] = iso.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day + days)).toISOString().slice(0, 10);
}

/** Vorlage anwenden: Quelle, Zeitraum, Dateien und automatisches Schliessen; Titel, Hinweis,
 * Grundsatzentscheid und Links bleiben. */
export function applyTemplate(state: WizardState, key: TemplateKey, todayIso: string): WizardState {
  const base: WizardState = {
    ...state,
    template: key,
    tag_filter: "",
    cycle_config_id: "",
    cycle_offsets: [],
    list_definition_id: "",
    responsible_participant_source: "",
    responsible_participant_ids: [],
    deadline: "",
    offset_days_before: "",
    offset_days_after: "",
  };
  switch (key) {
    case "photos":
      return { ...base, source_type: "events", window_mode: "around", offset_days_before: 0, offset_days_after: 14, file_groups: ["photos", "videos"], max_files_per_element: "", auto_close: "never" };
    case "reports":
      return { ...base, source_type: "events", window_mode: "around", offset_days_before: 0, offset_days_after: 14, file_groups: ["pdf", "office"], max_files_per_element: 5, auto_close: "never" };
    case "listDocs":
      return { ...base, source_type: "list", window_mode: "manual", file_groups: ["pdf", "office", "photos"], max_files_per_element: 5, auto_close: "never" };
    case "once":
      return { ...base, source_type: "manual", window_mode: "deadline", deadline: addDaysIso(todayIso, 14), file_groups: [], max_files_per_element: 5, auto_close: "never" };
    case "blank":
      return { ...initialWizardState, template: key, access_mode: state.access_mode, title: state.title, description: state.description, link_ids: state.link_ids };
  }
}

/** Zeitraum-Arten, die zur Quelle passen (Termine haben keinen Stichtag, nur Termine «rund um»). */
export function windowModesFor(source: SubmissionSourceType): WindowMode[] {
  return source === "events" ? ["manual", "around"] : ["manual", "deadline"];
}

/** Quelle wechseln: Zeitraum passend machen, Verantwortliche zurücksetzen. */
export function withSource(state: WizardState, source: SubmissionSourceType): WizardState {
  const modes = windowModesFor(source);
  return {
    ...state,
    source_type: source,
    responsible_participant_source: "",
    window_mode: modes.includes(state.window_mode) ? state.window_mode : "manual",
  };
}

export function allowedFileTypes(groups: FileGroup[]): string[] {
  return groups.flatMap((group) => [...FILE_GROUPS[group]]);
}

function slugify(title: string): string {
  return title
    .toLowerCase()
    .replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

/** Slug aus dem Titel wie im Formular; ohne verwertbare Zeichen ein neutraler Name. */
export function wizardSlug(title: string): string {
  return slugify(title) || "abgabe"; // i18n-ok: technischer Slug, kein UI-Text
}

function offsetInvalid(value: number | ""): boolean {
  return value !== "" && (!Number.isInteger(value) || value < 0 || value > WIZARD_OFFSET_MAX);
}

export type WizardProblem =
  | "title"
  | "accessMode"
  | "tag"
  | "cycle"
  | "list"
  | "responsibleSource"
  | "responsiblePeople"
  | "window"
  | "deadline";

/** Erster Grund, warum der Schritt (bzw. alles bis zu ihm) noch nicht weitergeht; null = ok. */
export function stepProblem(state: WizardState, step: WizardStep): WizardProblem | null {
  const order = WIZARD_STEPS.indexOf(step);
  if (!state.title.trim()) return "title";
  if (state.access_mode === null) return "accessMode";
  if (order < 1) return null;
  const internal = state.access_mode === "internal";
  if (state.source_type === "events") {
    if (!state.tag_filter) return "tag";
    if (state.cycle_config_id && state.cycle_offsets.length === 0) return "cycle";
    if (internal && !state.responsible_participant_source) return "responsibleSource";
  } else if (state.source_type === "list") {
    if (!state.list_definition_id) return "list";
    if (internal && !state.responsible_participant_source) return "responsibleSource";
  } else if (internal && state.responsible_participant_ids.length === 0) {
    return "responsiblePeople";
  }
  if (order < 2) return null;
  if (state.window_mode === "around" && (offsetInvalid(state.offset_days_before) || offsetInvalid(state.offset_days_after))) return "window";
  if (state.window_mode === "deadline" && !state.deadline) return "deadline";
  return null;
}

function effectiveWindow(state: WizardState) {
  const isEvents = state.source_type === "events";
  const around = isEvents && state.window_mode === "around";
  const deadline = !isEvents && state.window_mode === "deadline" && state.deadline ? state.deadline : null;
  return {
    before: around && state.offset_days_before !== "" ? Number(state.offset_days_before) : null,
    after: around && state.offset_days_after !== "" ? Number(state.offset_days_after) : null,
    deadline,
  };
}

/** Body für POST /api/submission-assignments/preview; null, solange die Quelle noch fehlt. */
export function previewRequest(state: WizardState): SubmissionPreviewRequest | null {
  const window = effectiveWindow(state);
  const access_mode = state.access_mode ?? "link";
  if (state.source_type === "events") {
    if (!state.tag_filter) return null;
    return {
      source_type: "events",
      tag_filter: state.tag_filter,
      cycle_config_id: state.cycle_config_id || null,
      cycle_offsets: state.cycle_config_id ? state.cycle_offsets : [],
      offset_days_before: window.before,
      offset_days_after: window.after,
      responsible_participant_source: state.responsible_participant_source || null,
      access_mode,
    };
  }
  if (state.source_type === "list") {
    if (!state.list_definition_id) return null;
    return {
      source_type: "list",
      list_definition_id: state.list_definition_id,
      deadline: window.deadline,
      responsible_participant_source: state.responsible_participant_source || null,
      access_mode,
    };
  }
  return { source_type: "manual", deadline: window.deadline, responsible_participant_ids: state.responsible_participant_ids, access_mode };
}

/** Gültiger SubmissionAssignmentCreate-Body aus dem Assistenten (Backend-Regeln je Quelle). */
export function wizardPayload(state: WizardState) {
  const isEvents = state.source_type === "events";
  const isList = state.source_type === "list";
  const isManual = state.source_type === "manual";
  const internal = state.access_mode === "internal";
  const window = effectiveWindow(state);
  const maxFiles = state.max_files_per_element === "" ? null : Number(state.max_files_per_element);
  return {
    title: state.title.trim(),
    description: state.description.trim() || null,
    public_slug: wizardSlug(state.title),
    source_type: state.source_type,
    tag_filter: isEvents ? state.tag_filter : null,
    offset_days_before: window.before,
    offset_days_after: window.after,
    cycle_config_id: isEvents && state.cycle_config_id ? state.cycle_config_id : null,
    cycle_offsets: isEvents && state.cycle_config_id ? state.cycle_offsets : [],
    list_definition_id: isList ? state.list_definition_id : null,
    // Einzelabgaben tragen den Stichtag am Abgabefeld, nicht an der Abgabe
    deadline: isList ? window.deadline : null,
    allowed_file_types: allowedFileTypes(state.file_groups),
    max_files_per_element: maxFiles,
    max_file_size_mb: Number(state.max_file_size_mb),
    max_video_size_mb: MAX_VIDEO_SIZE_MB,
    sort_order: "date" as const,
    // Ohne Höchstzahl gibt es nichts zu erreichen
    auto_close: state.auto_close === "max_files" && maxFiles === null ? ("never" as const) : state.auto_close,
    keep_open_after_end: false,
    responsible_participant_source: isManual ? null : state.responsible_participant_source || null,
    // «Nur intern»: kein persönlicher Link und keine Abgabe-Links (Backend erzwingt beides)
    owner_access: internal ? ("off" as const) : ("manage" as const),
    owner_access_days: 30,
    owner_resubmit_only_personal: false,
    link_ids: internal ? [] : state.link_ids,
    reviewer_ids: [],
    todo_tags: [],
    todo_own_tag: false,
    file_visibility: { mode: "default" as const },
    access_mode: state.access_mode ?? "link",
    ...(isManual
      ? {
          manual_elements: [
            {
              id: null,
              name: state.title.trim(),
              window_start: null,
              window_end: window.deadline,
              responsible_participant_ids: state.responsible_participant_ids,
            },
          ],
        }
      : {}),
  };
}

/** Personenquellen der Vorschau, die wirklich Personen liefern (mindestens ein gefüllter Eintrag). */
export function filledSources(preview: SubmissionPreview | null): SubmissionPreview["responsible_sources"] {
  return (preview?.responsible_sources ?? []).filter((source) => source.filled > 0);
}

/**
 * Verantwortliche nach einer neuen Vorschau abgleichen: eine gewählte Quelle ohne Personen fällt
 * weg; bei «nur intern» ist ohne Wahl die Quelle mit den meisten Einträgen vorgewählt.
 */
export function reconcileResponsible(state: WizardState, preview: SubmissionPreview | null): string {
  if (state.source_type === "manual" || !preview) return state.responsible_participant_source;
  const sources = filledSources(preview);
  if (state.responsible_participant_source && sources.some((source) => source.key === state.responsible_participant_source)) {
    return state.responsible_participant_source;
  }
  if (state.access_mode !== "internal" || sources.length === 0) return "";
  return [...sources].sort((left, right) => right.filled - left.filled)[0].key;
}
