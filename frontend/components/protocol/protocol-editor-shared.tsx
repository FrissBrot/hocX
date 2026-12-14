"use client";

import { participantEligibleOn } from "@/lib/utils/participant-membership";

import { ReactNode, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslations } from "next-intl";

import { TrackedChangeHideButton } from "@/components/ui/tracked-change-hide-button";
import { usePopoverPosition, usePopoverDismiss, usePopoverFocus } from "@/components/ui/popover";
import { useSmartDateSuggestions } from "@/components/todos/use-smart-date-suggestions";
import { SearchInput } from "@/components/ui/search-input";
import { formatDate, formatMoney } from "@/lib/utils/format";
import { applyEventFilter, blockEventFilter, defaultEventFilter } from "@/lib/element-types/event-filter";
import { elementTypeCode } from "@/lib/element-types/registry";
import {
  EventSummary,
  ParticipantSummary,
  ProtocolElement,
  ProtocolElementBlock,
  ProtocolSummary,
  ProtocolTodo,
} from "@/types/api";
import { localIsoDate } from "@/lib/documents/todo-export-filter";
// Next-intl Translator-Funktion, durchgereicht an reine Hilfsfunktionen (keine eigenen
// Komponenten, koennen daher nicht selbst useTranslations() aufrufen) - siehe
// frontend/components/ui/app-shell-nav.ts::formatRoleLabel(role, t) fuer dasselbe Muster.
type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

export const TODO_STATUS = {
  open: 1,
  in_progress: 2,
  done: 3,
  cancelled: 4
} as const;

// Re-exported, not a second hand-duplicated copy (audit finding, 2026-08-25): this file
// used to define its own byte-for-byte identical protocolStatusLabel, so a future status
// label change made in only one of the two places would silently let the protocol list
// and the editor disagree on what a status displays as.
export { protocolStatusLabel } from "@/components/protocol/protocol-status";

export function resequenceProtocolElements(items: ProtocolElement[]) {
  return items.map((item, index) => ({ ...item, sort_index: (index + 1) * 10 }));
}

/** Strip trailing "(…)" from section names, e.g. "Gliähwurm (Enea, Archie)" → "Gliähwurm" */
/**
 * Hinweis nach einem Bild-Upload, wenn ein ähnliches Bild in der Organisation schon existiert.
 * `duplicate_warning` des Backends ist fester deutscher Text und dient nur als Signal.
 */
export function imageSimilarityNotice(created: { duplicate_warning?: string | null }, tProtocols: (key: string) => string): string | null {
  return created.duplicate_warning ? tProtocols("editor.imageSimilarExists") : null;
}

export function trimSectionName(name: string): string {
  return name.replace(/\s*\(.*\)$/, "").trim();
}


export function formatShortDate(value: string | null | undefined) {
  return formatDate(value);
}

export function formatFinanceAmount(amount: number, currency: string, locale?: string): string {
  return formatMoney(amount, currency, locale);
}

export function compareIsoDate(left: string | null | undefined, right: string | null | undefined) {
  if (!left && !right) return 0;
  if (!left) return -1;
  if (!right) return 1;
  return left.localeCompare(right);
}

// NICHT mehr fuer neuen Code verwenden - siehe attendanceOptions(t) unten. Als Konstante
// erhalten, weil frontend/components/tools/word-import-wizard.tsx (anderer Zustaendigkeits-
// bereich dieser i18n-Migration) sie noch modul-weit referenziert, ausserhalb einer Komponente
// und damit ohne Zugriff auf useTranslations().
export const ATTENDANCE_OPTIONS = [
  { value: "present", label: "Anwesend" },
  { value: "late", label: "Verspätet" },
  { value: "excused", label: "Entschuldigt" },
  { value: "absent", label: "Unentschuldigt" },
] as const;

export function attendanceOptions(t: TFunc) {
  return [
    { value: "present", label: t("attendance.present") },
    { value: "late", label: t("attendance.late") },
    { value: "excused", label: t("attendance.excused") },
    { value: "absent", label: t("attendance.absent") },
  ] as const;
}

export function attendanceParticipants(participants: ParticipantSummary[], asOf?: string) {
  return participants.filter((participant) => !participant.exclude_from_attendance && (!asOf || participantEligibleOn(participant, asOf)));
}

/** Abgeschlossene Anwesenheit stammt ausschließlich aus dem eingefrorenen Protokoll. Seit 1.16
 * gehört die Liste zum Termin: das Backend schreibt sie beim Öffnen in den Block (Einladungskreis
 * plus Teilnehmende der Vorlage) - stehen Einträge im Block, sind sie die Liste. */
export function protocolAttendanceParticipants(
  participants: ParticipantSummary[], entries: Array<Record<string, any>>,
  protocol: Pick<ProtocolSummary, "status" | "protocol_date">,
): ParticipantSummary[] {
  const fromEvent = entries.some((entry) => entry.participant_id != null);
  if (protocol.status !== "abgeschlossen" && !fromEvent) return attendanceParticipants(participants, protocol.protocol_date);
  return entries.filter((entry) => entry.participant_id != null).map((entry) => {
    const id = String(entry.participant_id);
    const current = participants.find((participant) => participant.id === id);
    return {
      tenant_id: "", first_name: null, last_name: null, email: null, is_active: false,
      joined_at: null, left_at: null, created_at: "", updated_at: "",
      ...current, id, display_name: String(entry.participant_name || current?.display_name || ""),
      exclude_from_attendance: false,
    };
  });
}

export type AttendanceTally = { present: number; late: number; excused: number; absent: number };

export function tallyAttendance(
  participants: ParticipantSummary[],
  attendanceEntries: Array<Record<string, any>>
): AttendanceTally {
  const eligible = attendanceParticipants(participants);
  const countByStatus = (status: string) =>
    eligible.filter((participant) => {
      const entry = attendanceEntries.find((candidate) => String(candidate.participant_id) === participant.id);
      return (entry?.status ?? null) === status;
    }).length;
  return {
    present: countByStatus("present"),
    late: countByStatus("late"),
    excused: countByStatus("excused"),
    absent: countByStatus("absent"),
  };
}

/**
 * The protocol's single "Anwesenheit" block, for the header/"Status & Zusammenarbeit"
 * summary tile - restricted to elements/blocks that are actually visible right now
 * (bug found 2026-09-27: the previous lookup searched every block regardless of
 * is_visible_snapshot, so a hidden or pending-delete attendance block - e.g. one awaiting
 * track-changes review, or one that simply sorts before the real one in `elements` - could
 * win the `.find()` and show a tally that matched nothing the user could actually see or
 * edit on screen). Deterministic by sort_index so element/reorder timing can't flip which
 * block wins.
 */
export function findVisibleAttendanceBlock(elements: ProtocolElement[]): ProtocolElementBlock | null {
  const candidates = elements
    .filter((element) => element.is_visible_snapshot)
    .flatMap((element) => element.blocks)
    .filter((block) => block.is_visible_snapshot && block.element_type_code === "attendance")
    .sort((left, right) => left.sort_index - right.sort_index);
  return candidates[0] ?? null;
}

export function visibleAttendanceTally(
  elements: ProtocolElement[],
  participants: ParticipantSummary[],
  asOf?: string,
  frozen = false
): AttendanceTally | null {
  const attendanceBlock = findVisibleAttendanceBlock(elements);
  if (!attendanceBlock) return null;
  const entries = Array.isArray(attendanceBlock.configuration_snapshot_json.attendance_entries)
    ? (attendanceBlock.configuration_snapshot_json.attendance_entries as Array<Record<string, any>>)
    : [];
  const roster = frozen || entries.some((entry) => entry.participant_id != null)
    ? protocolAttendanceParticipants(participants, entries, { status: "abgeschlossen", protocol_date: asOf })
    : asOf ? attendanceParticipants(participants, asOf) : participants;
  return tallyAttendance(roster, entries);
}

/** Übersetzungsschlüssel (Namespace «protocols») für den Typ eines Bausteins. */
export const BLOCK_TYPE_LABEL_KEYS: Record<string, string> = {
  text: "blockTypeText",
  static_text: "blockTypeText",
  display: "blockTypeDisplay",
  form: "blockTypeForm",
  todo: "blockTypeTodo",
  image: "blockTypeImage",
  bullet_list: "blockTypeBulletList",
  event_list: "eventsLabel",
  attendance: "blockTypeAttendance",
  matrix: "blockTypeMatrix",
  session_date: "blockTypeSessionDate",
  finance_balance: "blockTypeFinanceBalance",
  finance_transactions: "blockTypeFinanceTransactions",
  fine_list: "blockTypeFineList",
  chart: "blockTypeChart",
  entry_exit: "blockTypeEntryExit",
  session_notes: "blockTypeSessionNotes",
};

/**
 * Kurzzusammenfassung eines Punkts für die Gliederung (Design «Protokoll-Editor 1a»): bewusst
 * unabhängig vom getippten Text, damit die Gliederung beim Schreiben nicht neu rendert (S5).
 * Anwesenheit und Pendenzen mit Zahlen, sonst die Typen der Bausteine.
 */
export function outlineSummary(
  element: ProtocolElement,
  context: {
    attendance: AttendanceTally | null;
    attendanceTotal: number;
    todoCount: (blockId: string) => number;
    t: (key: string, values?: Record<string, string | number>) => string;
  }
): string {
  const codes = element.blocks.map((block) => block.element_type_code ?? "");
  if (codes.includes("attendance") && context.attendance) {
    const present = context.attendance.present + context.attendance.late;
    return context.t("outlineSummaryAttendance", { present, total: context.attendanceTotal });
  }
  if (codes.includes("todo")) {
    const count = element.blocks
      .filter((block) => block.element_type_code === "todo")
      .reduce((sum, block) => sum + context.todoCount(block.id), 0);
    return context.t("outlineSummaryTodos", { count });
  }
  const labels = [...new Set(codes.map((code) => BLOCK_TYPE_LABEL_KEYS[code]).filter(Boolean))].map((key) => context.t(key));
  return labels.join(" · ");
}

export function embeddedBlockOptions(t: TFunc) {
  return [
    { value: 1, label: t("embeddedBlock.text") },
    { value: 6, label: t("embeddedBlock.table") },
    { value: 2, label: t("embeddedBlock.todo") },
    { value: 3, label: t("embeddedBlock.image") },
    { value: 5, label: t("embeddedBlock.staticText") },
    { value: 7, label: t("embeddedBlock.eventList") },
    { value: 8, label: t("embeddedBlock.bulletPoints") },
    { value: 9, label: t("embeddedBlock.attendance") },
    { value: 10, label: t("embeddedBlock.sessionDate") },
  ] as const;
}

export function embeddedFormValueOptions(t: TFunc) {
  return [
    { value: "text", label: t("embeddedFormValue.freeText") },
    { value: "participant", label: t("embeddedFormValue.oneParticipant") },
    { value: "participants", label: t("embeddedFormValue.multipleParticipants") },
    { value: "event", label: t("embeddedFormValue.oneEvent") },
  ] as const;
}

export type MatrixEmbeddedBlock = {
  element_type_id: number;
  title?: string | null;
  block_kind?: string | null;
  text_content?: string | null;
  configuration_snapshot_json?: Record<string, unknown>;
};

export type ProtocolEventDraft = {
  event_date: string;
  event_end_date: string;
  tag: string;
  title: string;
  description: string;
  participant_count: string;
};

export function createProtocolEventDraft(protocolDate: string | undefined, defaultTag = ""): ProtocolEventDraft {
  return {
    event_date: protocolDate || localIsoDate(),
    event_end_date: "",
    tag: defaultTag,
    title: "",
    description: "",
    participant_count: "0",
  };
}

export function createInlineProtocolEventDraft(protocolDate: string | undefined, defaultTag = "", showTitle = true, t?: TFunc): ProtocolEventDraft {
  const draft = createProtocolEventDraft(protocolDate, defaultTag);
  if (!showTitle) {
    draft.title = t ? t("newEventTitle") : "Neuer Termin";
  }
  return draft;
}

export function canCreateProtocolEventDraft(draft: ProtocolEventDraft) {
  return Boolean(draft.event_date.trim() && draft.title.trim());
}

export function embeddedBlockKindForElementType(elementTypeId: number | string) {
  // Code aus der Elementtyp-Registry (element-types/registry.json) statt eigener Tabelle.
  return elementTypeCode(elementTypeId);
}

export function embeddedBlockTypeLabel(elementTypeId: number | string, t: TFunc) {
  return embeddedBlockOptions(t).find((option) => option.value === Number(elementTypeId))?.label ?? t("embeddedBlock.fallback", { id: elementTypeId });
}

export function nextEmbeddedItemId(items: Array<Record<string, any>>, prefix: string) {
  const maxValue = items.reduce((highest, item) => {
    const match = String(item.id ?? "").match(new RegExp(`^${prefix}-(\\d+)$`));
    const candidate = match ? Number(match[1]) : 0;
    return Math.max(highest, candidate);
  }, 0);
  return `${prefix}-${maxValue + 1}`;
}

export function createEmbeddedFormRow(id = "form-row-1") {
  return {
    id,
    label: "",
    value_type: "text",
    text_value: "",
    participant_id: null,
    participant_ids: [],
    event_id: null,
  };
}

export function createMatrixEmbeddedBlock(
  elementTypeId: number,
  rowLabel: string,
  protocol: ProtocolSummary,
  availableParticipants: ParticipantSummary[],
  configurationOverride: Record<string, unknown>,
  t: TFunc
): MatrixEmbeddedBlock {
  const blockKind = embeddedBlockKindForElementType(elementTypeId);
  const override = asObject(configurationOverride);

  if (elementTypeId === 2) {
    return {
      element_type_id: elementTypeId,
      title: rowLabel || embeddedBlockTypeLabel(elementTypeId, t),
      block_kind: blockKind,
      configuration_snapshot_json: {
        block_kind: blockKind,
        todo_items: [],
        ...override,
      },
    };
  }

  if (elementTypeId === 3) {
    return {
      element_type_id: elementTypeId,
      title: rowLabel || embeddedBlockTypeLabel(elementTypeId, t),
      block_kind: blockKind,
      configuration_snapshot_json: {
        block_kind: blockKind,
        images: [],
        ...override,
      },
    };
  }

  if (elementTypeId === 6) {
    return {
      element_type_id: elementTypeId,
      title: rowLabel || embeddedBlockTypeLabel(elementTypeId, t),
      block_kind: blockKind,
      configuration_snapshot_json: {
        block_kind: blockKind,
        rows: [createEmbeddedFormRow()],
        ...override,
      },
    };
  }

  if (elementTypeId === 7) {
    return {
      element_type_id: elementTypeId,
      title: rowLabel || embeddedBlockTypeLabel(elementTypeId, t),
      block_kind: blockKind,
      configuration_snapshot_json: {
        block_kind: blockKind,
        event_filter: defaultEventFilter("future"),
        event_gray_past: true,
        event_allow_end_date: false,
        event_show_date: true,
        event_show_tag: true,
        event_show_title: true,
        event_show_description: true,
        event_show_participant_count: false,
        ...override,
      },
    };
  }

  if (elementTypeId === 8) {
    return {
      element_type_id: elementTypeId,
      title: rowLabel || embeddedBlockTypeLabel(elementTypeId, t),
      block_kind: blockKind,
      configuration_snapshot_json: {
        block_kind: blockKind,
        bullet_items: [],
        ...override,
      },
    };
  }

  if (elementTypeId === 9) {
    const eligibleParticipants = attendanceParticipants(availableParticipants, protocol.protocol_date);
    return {
      element_type_id: elementTypeId,
      title: rowLabel || embeddedBlockTypeLabel(elementTypeId, t),
      block_kind: blockKind,
      configuration_snapshot_json: {
        block_kind: blockKind,
        attendance_entries: eligibleParticipants.map((participant) => ({
          participant_id: participant.id,
          participant_name: participant.display_name,
          status: null,
        })),
        ...override,
      },
    };
  }

  if (elementTypeId === 10) {
    return {
      element_type_id: elementTypeId,
      title: rowLabel || embeddedBlockTypeLabel(elementTypeId, t),
      block_kind: blockKind,
      configuration_snapshot_json: {
        block_kind: blockKind,
        selected_date: protocol.protocol_date ?? "",
        session_label: rowLabel || "Nächste Sitzung",
        session_tag: "next_session",
        ...override,
      },
    };
  }

  return {
    element_type_id: elementTypeId,
    title: rowLabel || embeddedBlockTypeLabel(elementTypeId, t),
    block_kind: blockKind,
    text_content: "",
    configuration_snapshot_json: {
      block_kind: blockKind,
      ...override,
    },
  };
}

export function asObject(value: unknown): Record<string, any> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, any>) : {};
}

export type ConfiguredSourceField = { field: string; label: string; enabled?: boolean };

/** Felder «aus Termin»/«aus Pendenz» eines Blocks (config.event_fields bzw. todo_fields) in der
 * gespeicherten Reihenfolge, wie im Baustein-Editor sortiert - bewusst ohne Umsortieren nach der
 * Standardliste. Abgewählte (enabled: false) und ausgeblendete Felder fehlen; ohne eigenes Label
 * gilt `fallbackLabel` (Alias des Mandanten bzw. Standardname). */
export function configuredSourceFields(
  saved: unknown,
  fallbackLabel: (field: string) => string,
  isHidden: (field: string) => boolean = () => false
): ConfiguredSourceField[] {
  if (!Array.isArray(saved)) return [];
  return (saved as ConfiguredSourceField[])
    .filter((entry) => entry && typeof entry.field === "string" && entry.enabled !== false && !isHidden(entry.field))
    .map((entry) => ({ ...entry, label: entry.label?.trim() || fallbackLabel(entry.field) }));
}

// repeat_source_id in the snapshot is the internal event id; EventSummary.id is the
// public UUID, so resolve through the block's public_reference_ids.
export function blockEventPublicId(block: ProtocolElementBlock): string | undefined {
  const config = asObject(block.configuration_snapshot_json);
  if (config.repeat_source_type !== "event" || config.repeat_source_id == null) return undefined;
  const internalId = String(config.repeat_source_id);
  return block.public_reference_ids?.events?.[internalId] ?? internalId;
}

export function readMatrixEmbeddedBlock(cell: Record<string, any>): MatrixEmbeddedBlock | null {
  const embeddedBlock = asObject(cell.embedded_block);
  const elementTypeId = Number(embeddedBlock.element_type_id ?? 0);
  if (!elementTypeId) {
    return null;
  }
  return {
    element_type_id: elementTypeId,
    title: typeof embeddedBlock.title === "string" ? embeddedBlock.title : null,
    block_kind: typeof embeddedBlock.block_kind === "string" ? embeddedBlock.block_kind : embeddedBlockKindForElementType(elementTypeId),
    text_content: typeof embeddedBlock.text_content === "string" ? embeddedBlock.text_content : "",
    configuration_snapshot_json: asObject(embeddedBlock.configuration_snapshot_json),
  };
}

export function embeddedBlockSummary(
  embeddedBlock: MatrixEmbeddedBlock,
  availableParticipants: ParticipantSummary[],
  availableEvents: EventSummary[],
  protocol: ProtocolSummary,
  t: TFunc,
  matrixColumn?: Record<string, any>,
  availableTemplates?: import("@/types/api").TemplateSummary[]
) {
  const config = asObject(embeddedBlock.configuration_snapshot_json);
  const elementTypeId = Number(embeddedBlock.element_type_id ?? 0);

  if (elementTypeId === 2) {
    const items = (Array.isArray(config.todo_items) ? config.todo_items : []) as Array<Record<string, any>>;
    const filledItems = items.filter((item) => String(item.task ?? "").trim());
    return filledItems.length ? t("summary.todoCount", { count: filledItems.length }) : t("summary.noTodos");
  }

  if (elementTypeId === 3) {
    const images = (Array.isArray(config.images) ? config.images : []) as Array<Record<string, any>>;
    const filledImages = images.filter((image) => String(image.url ?? "").trim());
    return filledImages.length ? t("summary.imageCount", { count: filledImages.length }) : t("summary.noImage");
  }

  if (elementTypeId === 6) {
    const rows = (Array.isArray(config.rows) ? config.rows : []) as Array<Record<string, any>>;
    return rows.length ? t("summary.rowCount", { count: rows.length }) : t("summary.emptyTable");
  }

  if (elementTypeId === 7) {
    const summaryTemplate = availableTemplates?.find((t) => t.id === protocol.template_id);
    const templateCycle = summaryTemplate?.cycle_config && summaryTemplate.cycle_config_id
      ? { id: summaryTemplate.cycle_config_id, reset_month: summaryTemplate.cycle_config.reset_month, reset_day: summaryTemplate.cycle_config.reset_day }
      : null;
    const matchingEvents = applyEventFilter(availableEvents, blockEventFilter(config), {
      protocolDate: protocol.protocol_date,
      column: matrixColumn,
      resolveCycle: (configId) => (configId === null ? templateCycle : null),
    });
    return matchingEvents.length ? t("summary.eventCount", { count: matchingEvents.length }) : t("summary.noEvents");
  }

  if (elementTypeId === 8) {
    const items = (Array.isArray(config.bullet_items) ? config.bullet_items : []) as string[];
    const filledItems = items.filter((item) => String(item).trim());
    return filledItems.length ? t("summary.bulletCount", { count: filledItems.length }) : t("summary.noBullets");
  }

  if (elementTypeId === 9) {
    const entries = (Array.isArray(config.attendance_entries) ? config.attendance_entries : []) as Array<Record<string, any>>;
    const eligibleParticipants = protocolAttendanceParticipants(availableParticipants, entries, protocol);
    const presentCount = eligibleParticipants.filter((participant) => {
      const entry = entries.find((currentEntry) => String(currentEntry.participant_id) === participant.id);
      return String(entry?.status ?? "") === "present";
    }).length;
    return eligibleParticipants.length ? t("summary.presentOf", { present: presentCount, total: eligibleParticipants.length }) : t("summary.noParticipants");
  }

  if (elementTypeId === 10) {
    if (!String(config.selected_date ?? "").trim()) return t("summary.noDate");
    const date = formatShortDate(String(config.selected_date));
    const time = String(config.selected_time ?? "").trim();
    return time ? t("summary.eventOnAt", { date, time }) : t("summary.eventOn", { date });
  }

  const text = String(embeddedBlock.text_content ?? "").trim();
  return text || t("summary.noContent");
}

export function visibleBlockTitle(block: {
  block_title_snapshot?: string | null;
  display_title_snapshot?: string | null;
  title_snapshot?: string | null;
}) {
  const blockTitle = String(block.block_title_snapshot ?? "").trim();
  const displayTitle = String(block.display_title_snapshot ?? "").trim();
  const title = String(block.title_snapshot ?? "").trim();
  return blockTitle || displayTitle || title || null;
}

export function TodoMiniMenu({
  label,
  compact = false,
  align = "start",
  triggerClassName,
  leading,
  title,
  children,
}: {
  label: string;
  compact?: boolean;
  align?: "start" | "end";
  /** Zusatzklasse am Auslöser, z. B. Fälligkeitsfarbe (todo-due-trigger-overdue) */
  triggerClassName?: string;
  /** Vor dem Text im Auslöser, z. B. Screenreader-Hinweis «überfällig» */
  leading?: ReactNode;
  /** Tooltip am Auslöser, z. B. der volle Fälligkeitstext, wenn das Badge «Heute» zeigt */
  title?: string;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const popoverStyle = usePopoverPosition(open, triggerRef, align, 6, { minWidth: 220 });
  usePopoverDismiss(open, () => setOpen(false), [triggerRef, panelRef]);
  // Tastatur: beim Öffnen Fokus auf den ersten Eintrag, Escape zurück auf den Auslöser
  const focus = usePopoverFocus({ open, panelRef, anchorRef: triggerRef, onClose: () => setOpen(false), mode: "dialog" });

  const popover = open && typeof document !== "undefined" ? createPortal(
    <div ref={panelRef} id="due-date-portal" className="mini-menu-popover-portal" style={popoverStyle} role="menu" onKeyDown={focus.onKeyDown} onFocus={focus.onFocus}>
      {children(() => setOpen(false))}
    </div>,
    document.body
  ) : null;

  return (
    <div className={`mini-menu${compact ? " mini-menu-compact" : ""}`}>
      <button
        ref={triggerRef}
        type="button"
        className={`mini-menu-trigger${open ? " mini-menu-trigger-open" : ""}${triggerClassName ? ` ${triggerClassName}` : ""}`}
        onClick={() => setOpen((current) => !current)}
        aria-haspopup="menu"
        aria-expanded={open}
        title={title}
      >
        {leading}
        <span className="mini-menu-trigger-label">{label}</span>
        <span className="mini-menu-trigger-icon">⌄</span>
      </button>
      {popover}
    </div>
  );
}

// Shared "track changes" rendering for a todo's task text - used identically by both
// session-todos-section.tsx and focused-element-editor.tsx, which otherwise duplicate
// their todo-card markup independently. Word-style: a single red accent, underline for
// added/new content, strikethrough for removed/old content. A pending-delete todo (a
// pre-existing todo deleted while tracked - it isn't really gone yet, see
// ProtocolTodoService.delete_todo) always renders fully struck through regardless of
// whether it also has a "changed" mark from an earlier edit. onAccept, if given, renders
// a hover-revealed "Ausblenden" icon that accepts this one todo's change.
export function TrackedTaskText({ todo, trackChangesActive, onAccept }: { todo: ProtocolTodo; trackChangesActive: boolean; onAccept?: () => void }) {
  const t = useTranslations("protocols.todos");
  if (!trackChangesActive) return <>{todo.task}</>;
  const hideButton = onAccept ? <TrackedChangeHideButton onAccept={onAccept} title={t("hideChangeTitle")} /> : null;
  if (todo.pending_delete) {
    return (
      <span className="tracked-run">
        <span className="tracked-strike">{todo.task}</span>
        {hideButton}
      </span>
    );
  }
  if (todo.tracked_change === "changed" && todo.tracked_change_before_json?.task) {
    return (
      <span className="tracked-run">
        <span className="tracked-strike">{todo.tracked_change_before_json.task}</span>{" "}
        <span className="tracked-underline">{todo.task}</span>
        {hideButton}
      </span>
    );
  }
  if (todo.tracked_change === "added") {
    return (
      <span className="tracked-run">
        <span className="tracked-underline">{todo.task}</span>
        {hideButton}
      </span>
    );
  }
  return <>{todo.task}</>;
}

export function TodoMenuOption({
  label,
  active = false,
  onClick,
  subtle,
}: {
  label: string;
  active?: boolean;
  onClick: () => void;
  subtle?: string;
}) {
  return (
    <button type="button" className={`mini-menu-option${active ? " mini-menu-option-active" : ""}`} onClick={onClick}>
      <span>{label}</span>
      {subtle ? <span className="mini-menu-option-subtle">{subtle}</span> : null}
    </button>
  );
}

// Search-filtered list of TodoMenuOptions for the dynamically-loaded (DB-backed) part
// of a TodoMiniMenu - e.g. the "Termine"/template section below a few fixed static
// options - so those menus get the app's standard search-to-filter pattern once the
// list is long enough to need it.
export function TodoMenuSearchList<T>({
  items,
  getKey,
  getLabel,
  getSubtle,
  isActive,
  onPick,
  emptyLabel,
  searchPlaceholder,
  onPickDate,
}: {
  items: T[];
  getKey: (item: T) => string | number;
  getLabel: (item: T) => string;
  getSubtle?: (item: T) => string | undefined;
  isActive?: (item: T) => boolean;
  onPick: (item: T) => void;
  emptyLabel?: string;
  searchPlaceholder?: string;
  /** Fälligkeits-Menüs: smarte Datumsvorschläge zum Getippten (morgen, Freitag, in 3 Wochen …) */
  onPickDate?: (date: string) => void;
}) {
  const tCommon = useTranslations("common");
  const resolvedEmptyLabel = emptyLabel ?? tCommon("noResults");
  const resolvedSearchPlaceholder = searchPlaceholder ?? tCommon("searchPlaceholder");
  const [search, setSearch] = useState("");
  const dateSuggestions = useSmartDateSuggestions(onPickDate ? search : "");
  const filtered = search.trim()
    ? items.filter((item) => getLabel(item).toLowerCase().includes(search.trim().toLowerCase()))
    : items;
  return (
    <>
      <SearchInput value={search} onChange={setSearch} placeholder={resolvedSearchPlaceholder} />
      {dateSuggestions.map((suggestion) => (
        <TodoMenuOption
          key={`date-${suggestion.kind}-${suggestion.date}`}
          label={suggestion.label}
          subtle={suggestion.subtle}
          active={false}
          onClick={() => onPickDate?.(suggestion.date)}
        />
      ))}
      {filtered.length === 0 ? (
        dateSuggestions.length || (onPickDate && !search.trim()) ? null : <span className="assignee-empty">{resolvedEmptyLabel}</span>
      ) : (
        filtered.map((item) => (
          <TodoMenuOption
            key={getKey(item)}
            label={getLabel(item)}
            subtle={getSubtle?.(item)}
            active={isActive?.(item) ?? false}
            onClick={() => onPick(item)}
          />
        ))
      )}
    </>
  );
}

/** Terminliste mit «Zeilen in Tag-Farbe» (event_show_tag_colors): Zeile hell in der Farbe des
 * ersten farbigen Tags hinterlegen, wie im PDF (documents/providers/events.py). */
export function eventRowTintStyle(
  tag: string | null | undefined,
  tagConfig: Record<string, { color?: string } | undefined>,
  enabled: boolean
): { backgroundColor: string } | undefined {
  if (!enabled || !tag) return undefined;
  const color = tag.split(",").map((item) => tagConfig[item.trim()]?.color).find(Boolean);
  return color ? { backgroundColor: `color-mix(in srgb, ${color} 14%, transparent)` } : undefined;
}
