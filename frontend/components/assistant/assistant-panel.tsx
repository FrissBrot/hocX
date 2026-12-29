"use client";

import "@/app/styles/assistant-panel.css";

import { FormEvent, KeyboardEvent, ReactNode, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import {
  analyzeImport, EMPTY_ANSWERS, ImportAttachButton, ImportComposerExtras, ImportPending, ImportPreviewView, ImportProposalCard,
  ImportResultCard, useImportError, useImportUndo, ImportAiNotice, type ImportInput, type ImportItem, type ImportTarget,
} from "@/components/assistant/assistant-import";
import {
  analyzeMemberImport, applyMemberImport, MEMBER_FILE_PATTERN, MemberPreviewView, MemberProposalCard, MemberResultCard, previewMemberImport,
  useMemberImportConfirm, useMemberImportUndo, type MemberImportItem,
} from "@/components/assistant/member-import";
import {
  aiTypes, analyzeListImport, ListImportProposalCard, ListImportResultCard, listSource, StoredFilePicker, useListImportUndo,
  type ListImportInput, type ListImportItem,
} from "@/components/assistant/assistant-list-import";
import { LIST_IMPORT_HANDOFF_PATH, setListImportHandoff } from "@/lib/lists/import-handoff";
import { ActionIcon, type ActionIconKey } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { Modal } from "@/components/ui/modal";
import { useConfirm } from "@/contexts/confirm-context";
import { ApiError, browserApiBaseUrl, browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { openRequestId, pdfSourceHref } from "@/lib/assistant/source-links";
import { storeSourceMark } from "@/lib/assistant/source-mark";
import { storeSearchHandoff } from "@/lib/search/handoff";
import {
  deleteAssistantConversation,
  deleteAssistantHistory,
  docsUrlForPath,
  loadAssistantConversation,
  loadAssistantHistory,
  loadAssistantMyWeek,
  safeAppPath,
  type AssistantMyWeek,
  ASSISTANT_FEEDBACK_REASONS,
  type AssistantFeedbackReason,
  ASSISTANT_TOPIC_REASONS,
  ASSISTANT_TOPICS,
  type AssistantUnavailableTopic,
  sendAssistantFeedback,
  type AssistantAccess,
  type AssistantAnswer,
  type AssistantConfidentialOffer,
  type AssistantConversationSummary,
  type AssistantNumberCard,
  type AssistantTarget,
} from "@/lib/assistant/api";
import { loadAssistantStatus, type AssistantQuota } from "@/lib/assistant/status";
import { useShortcutLabel } from "@/lib/search/shortcuts";
import { apiErrorCode } from "@/lib/api/error-message";
import type { EventImportResult } from "@/types/api";
import { askAssistantStream, type AssistantPageObject, type AssistantStep } from "@/lib/assistant/stream";
import { ClarifyChoices, FollowUps, ListCard, MyWeekCard, PersonLinks } from "@/components/assistant/assistant-cards";
import { formatDate, formatDateTime, formatInteger, formatPercentNumber } from "@/lib/utils/format";

type Message =
  | { key: number; role: "user"; text: string; confidential?: boolean }
  | { key: number; role: "assistant"; answer: AssistantAnswer; question: string; feedback?: 1 | -1; feedbackReason?: AssistantFeedbackReason; offerUsed?: boolean }
  | { key: number; role: "error"; text: string }
  // Importe über den Assistenten (1.19 I4): Vorschlag bzw. Ergebnis, lokal gedeutet, nie im Verlauf
  | { key: number; role: "import"; item: ImportItem }
  // Mitglieder über den Assistenten (1.20 I8): Vorschlag bzw. Ergebnis, nie im Verlauf
  | { key: number; role: "member-import"; item: MemberImportItem }
  // Listen über den Assistenten (1.20 I7): Vorschlag «Neue Liste» bzw. Ergebnis, nie im Verlauf
  | { key: number; role: "listImport"; item: ListImportItem };

// Unterhaltung im Speicher des Tabs; endet beim Neuladen. Mit Verlauf der Organisation (1.17) hält
// der Server sie zusätzlich (nur für die Person selbst), `conversationId` verbindet Folgefragen.
let conversation: Message[] = [];
let conversationId: string | null = null;
let nextKey = 1;

const EXAMPLES = ["0", "1", "2", "3"] as const;
const DATA_EXAMPLES = ["0", "1"] as const;
/** 1.19 (QW9): Beispielfragen je Seite (Datenfragen), vor den allgemeinen. */
const AREA_EXAMPLES = { protocols: ["0", "1"], todos: ["0", "1"], events: ["0", "1"], files: ["0", "1"], lists: ["0", "1"] } as const;
/** 1.19 (QW1): Seiten der durchsuchten Bereiche bei «nichts gefunden». */
const TOPIC_PATHS: Record<string, string> = { todos: "/todos", protocols: "/protocols", events: "/events", files: "/files", lists: "/lists" };
const DATA_REASONS = ["platform_off", "not_in_pilot", "tenant_disabled", "permission_missing", "area_none", "access_admin_only"] as const;
// Feste Ablehnungen (Hinweis «notice» der Antwort): Rechts-/Steuerberatung, geschützte Angaben, fremde Organisation,
// Versuch, die Regeln zu ändern, Auftrag zum Versenden (1.19, lokal in hocX erkannt, ohne KI-Aufruf)
const REFUSED_TEXT: Record<string, "answer.refusedAdvice" | "answer.refusedProtected" | "answer.refusedForeign" | "answer.refusedInjection" | "answer.refusedSend"> = {
  advice: "answer.refusedAdvice",
  protected: "answer.refusedProtected",
  foreign: "answer.refusedForeign",
  injection: "answer.refusedInjection",
  send: "answer.refusedSend",
};
const AREAS = ["protocols", "todos", "events", "files", "lists", "stats", "projects", "submission_status", "account"] as const;
/** Bereiche mit eigenem Platzhalter im Eingabefeld («Frag etwas zu euren Protokollen …»). */
const PLACEHOLDER_AREAS = ["protocols", "todos", "events", "files", "lists"] as const;
const AREA_ICONS: Record<string, ActionIconKey> = { protocols: "protocol", todos: "task", events: "calendar", files: "folder", lists: "list", stats: "grid",
  submission_status: "upload", account: "people" };
const NUMBER_KEYS = [
  "gesamt", "offen", "in_arbeit", "erledigt", "abgebrochen", "ueberfaellig", "ohne_faelligkeit", "erledigt_letzte_30_tage",
  "faellig_7_tage", "faellig_30_tage", "eingeladen", "zugesagt", "abgemeldet", "anwesend", "verspaetet", "entschuldigt",
  "abwesend", "termine", "total", "protokolle", "quote_zugesagt_prozent", "quote_anwesend_prozent",
  // 1.20 (Assistent in die Breite): Termine zählen, eigene Aufgaben, Abgaben-Stand, Konto, Listenfilter
  "abgesagt", "durchgefuehrt_oder_geplant", "personen", "abgaben", "abgaben_offen", "sammelpendenzen", "pendenzen",
  "einladungen_offen", "elemente", "eingegangen", "abgeschlossen", "personen_offen", "kontingent_fragen_monat",
  "kontingent_fragen_verbleibend", "speicher_belegt_mb", "speicher_limit_mb", "personen_mit_login", "zugangslinks_aktiv",
  "ohne_zustaendige", "treffer", "summe", "eintraege",
] as const;
/** Vergleich zweier Zeiträume (1.20, F1): Präfix des Schlüssels im Block «vergleich». */
const COMPARE_PREFIXES = ["veraenderung_prozent", "differenz", "vorher"] as const;
/** Höhe des wachsenden Eingabefelds: höchstens so viele Pixel, danach scrollt es. */
const INPUT_MAX_HEIGHT = 160;

/** Symbole des Docks (Design 1.18 «Assistent im Dock»), nur hier verwendet. */
function DockIcon({ name, size = 16 }: { name: "sparkle" | "send" | "stop" | "shield" | "book" | "thumbUp" | "thumbDown" | "info" | "arrow"; size?: number }) {
  const paths: Record<typeof name, ReactNode> = {
    sparkle: <><path d="M12 3.5l1.8 4.7 4.7 1.8-4.7 1.8L12 16.5l-1.8-4.7L5.5 10l4.7-1.8z" /><path d="M18.5 15.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" /></>,
    send: <><path d="M12 19V5" /><path d="M6 11l6-6 6 6" /></>,
    stop: <rect x="7" y="7" width="10" height="10" rx="1.5" />,
    shield: <path d="M12 3.5l7.5 3v5.5c0 4.6-3.2 8.3-7.5 9.5-4.3-1.2-7.5-4.9-7.5-9.5V6.5z" />,
    book: <><path d="M5 4.5h9.5a3 3 0 013 3V20H8a3 3 0 01-3-3z" /><path d="M5 17a3 3 0 013-3h9.5" /></>,
    thumbUp: <><path d="M7.5 10.5v9h-3v-9z" /><path d="M7.5 10.5l3.6-6a2 2 0 013.6 1.5l-.7 3.5h4.6a2 2 0 012 2.3l-1.2 6.5a2 2 0 01-2 1.7H7.5" /></>,
    thumbDown: <><path d="M7.5 13.5v-9h-3v9z" /><path d="M7.5 13.5l3.6 6a2 2 0 003.6-1.5l-.7-3.5h4.6a2 2 0 002-2.3l-1.2-6.5a2 2 0 00-2-1.7H7.5" /></>,
    info: <><circle cx="12" cy="12" r="9" /><path d="M12 11v5.5M12 7.8v.1" /></>,
    arrow: <><path d="M5 12h14" /><path d="M13 6l6 6-6 6" /></>,
  };
  return (
    <svg className="assistant-icon" viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {paths[name]}
    </svg>
  );
}

/** Ruhige Hinweiszeile mit Symbol (Design 1.18 «Assistent im Dock»): nichts ist rot, nichts blockiert. */
function Note({ children, marker, id }: { children: ReactNode; marker?: "inserted"; id?: string }) {
  return (
    <p className="assistant-note" id={id}>
      {marker === "inserted" ? <i className="assistant-note-swatch" aria-hidden="true" /> : <DockIcon name="info" size={14} />}
      <span>{children}</span>
    </p>
  );
}

type ErrorKey = "busy" | "rateLimited" | "quotaExhausted" | "costCap" | "tooLong" | "unavailable" | "provider" | "confidentialInvalid" | "generic";

function errorKey(error: unknown): ErrorKey {
  if (!(error instanceof ApiError)) return "generic";
  const detail = error.detail as { code?: string; params?: { reason?: string } } | undefined;
  const code = detail?.code;
  if (code === "assistant_busy") return "busy";
  // 1605: Monatsgrenze der Organisation (Kostendeckel) statt Tageslimit der Person
  if (code === "assistant_quota_exhausted") return detail?.params?.reason === "cost_cap" ? "costCap" : "quotaExhausted";
  if (error.status === 429) return "rateLimited";
  if (code === "assistant_question_too_long") return "tooLong";
  if (code === "assistant_unavailable") return "unavailable";
  if (code === "assistant_provider_failed") return "provider";
  // A2: Bestätigung für vertrauliche Inhalte abgelaufen oder ungültig
  if (code === "assistant_confidential_invalid") return "confidentialInvalid";
  return "generic";
}

/** Letztes Segment eines Zahlen-Keys («todos.offen» -> «offen»). */
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** 1.20 (S3): Art und Kennung des geöffneten Objekts aus der Adresse (nie Titel oder Inhalte). */
function pageObjectOf(pathname: string | null, params: URLSearchParams | null): AssistantPageObject | null {
  const parts = (pathname ?? "").split("/").filter(Boolean);
  if (parts[0] === "protocols" && parts[1] && UUID_RE.test(parts[1])) return { kind: "protocol", id: parts[1] };
  if (parts[0] === "projects" && parts[1] && UUID_RE.test(parts[1])) return { kind: "project", id: parts[1] };
  const event = params?.get("event");
  if (parts[0] === "events" && event && UUID_RE.test(event)) return { kind: "event", id: event };
  const list = params?.get("open");
  if (parts[0] === "lists" && list && UUID_RE.test(list)) return { kind: "list", id: list };
  return null;
}

function numberKey(key: string): string {
  const dot = key.lastIndexOf(".");
  return dot === -1 ? key : key.slice(dot + 1);
}

/**
 * KI-Assistent (A1 1.16, A2 1.17, Dock-Design 1.19): Hilfe zur Bedienung von hocX und – wenn die
 * Organisation es eingeschaltet hat – Fragen zu ihren Daten, in einem Dock rechts (auf dem Smartphone
 * bildschirmfüllend). Antworten werden nur als Text gezeigt (keine Links aus dem Modell); Quellen
 * sind Seiten der Benutzerdoku bzw. Objekte der App, Ziele Kennungen der Hilfe-Landkarte. Werte,
 * die hocX nach der Antwort statt eines Platzhalters eingesetzt hat, sind markiert.
 */
export function AssistantPanel({
  onClose,
  pageLabel,
  area,
  maxChars,
  dataAvailable = false,
  dataConfidential = false,
  initialQuestion,
  historyDays = 0,
  importAvailable = false,
  importTargets = ["events"],
  onNavigate,
  onOpenPath,
}: {
  onClose: () => void;
  pageLabel: string;
  area: string;
  maxChars: number;
  dataAvailable?: boolean;
  dataConfidential?: boolean;
  initialQuestion?: string;
  /** Verlauf (1.17): wirksame Frist der Organisation in Tagen, 0 = kein Verlauf. */
  historyDays?: number;
  /** Importe über den Assistenten (1.19 I4): Organisation erlaubt es, die Person darf Termine bearbeiten. */
  importAvailable?: boolean;
  /** Ziele, die die Person importieren darf (Termine: «Termine bearbeiten», Listen: «Termine bearbeiten», Mitglieder: «Personen verwalten»). */
  importTargets?: string[];
  onNavigate: (target: AssistantTarget) => void;
  /** Seite wechseln, ohne das Dock zu schliessen (1.20 I7: Dialog «Neue Liste aus Datei» auf /lists). */
  onOpenPath?: (href: string) => void;
}) {
  const t = useTranslations("assistant");
  const tCommon = useTranslations("common");
  const tFeatures = useTranslations("common.features");
  const locale = useLocale();
  const [messages, setMessages] = useState<Message[]>(conversation);
  // Aus der Suche übernommener Text wird nur vorbefüllt, nie automatisch gesendet (die Person
  // entscheidet, ob der Text an den Anbieter geht)
  const [draft, setDraft] = useState(initialQuestion ?? "");
  const [pending, setPending] = useState(false);
  const [steps, setSteps] = useState<AssistantStep[]>([]);
  const [currentConversation, setCurrentConversation] = useState<string | null>(historyDays > 0 ? conversationId : null);
  const [view, setView] = useState<"chat" | "history" | "import" | "member-import">("chat");
  const [importTarget, setImportTarget] = useState<ImportTarget>("events");
  const tMembers = useTranslations("memberImport");
  const confirmMembers = useMemberImportConfirm();
  const undoMembers = useMemberImportUndo();
  // Anhang (Datei oder «Text als Terminliste») und offene Vorschau eines Importvorschlags
  const [attachment, setAttachment] = useState<{ kind: "file"; file: File } | { kind: "text" } | { kind: "stored"; id: string; name: string } | null>(null);
  // 1.20 I7: Dateiwahl aus «Dateien» für eine Liste
  const [pickerOpen, setPickerOpen] = useState(false);
  const undoListImport = useListImportUndo();
  const listsAvailable = importAvailable && importTargets.includes("lists");
  const [importKey, setImportKey] = useState<number | null>(null);
  const [importBusy, setImportBusy] = useState(false);
  const [importCommitting, setImportCommitting] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const importError = useImportError();
  const shortcutLabel = useShortcutLabel();
  const undoImport = useImportUndo();
  const [historyItems, setHistoryItems] = useState<AssistantConversationSummary[] | null>(null);
  const [historyError, setHistoryError] = useState(false);
  const [historyBusy, setHistoryBusy] = useState(false);
  const confirm = useConfirm();
  const withHistory = historyDays > 0;
  const controllerRef = useRef<AbortController | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const historyTitleRef = useRef<HTMLHeadingElement | null>(null);
  const hintId = useId();
  const footnoteId = useId();

  useEffect(() => {
    conversation = messages;
    listRef.current?.lastElementChild?.scrollIntoView({ block: "nearest" });
  }, [messages]);

  useEffect(() => {
    conversationId = currentConversation;
  }, [currentConversation]);

  useEffect(() => () => controllerRef.current?.abort(), []);

  // Eingabe wächst mit dem Text (eine Zeile, höchstens INPUT_MAX_HEIGHT, danach scrollt sie)
  useLayoutEffect(() => {
    const input = inputRef.current;
    if (!input) return;
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, INPUT_MAX_HEIGHT)}px`;
  }, [draft]);

  // Fokusführung: Verlauf -> Überschrift der Liste, zurück im Gespräch -> Eingabe
  const firstView = useRef(true);
  useEffect(() => {
    if (firstView.current) { firstView.current = false; return; }
    if (view === "history") historyTitleRef.current?.focus();
    else if (view === "chat") inputRef.current?.focus();
  }, [view]);

  // 1.20 (P1): «Meine Woche» beim Öffnen - von hocX gelesen, ohne Modell und ohne Kontingent
  const [week, setWeek] = useState<AssistantMyWeek | null>(null);
  useEffect(() => {
    if (!dataAvailable) return;
    let cancelled = false;
    loadAssistantMyWeek()
      .then((result) => { if (!cancelled) setWeek(result.week ?? null); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [dataAvailable]);

  // Stand des Monatskontingents beim Öffnen (nur Zahlen der Organisation) für «noch x von y Fragen»
  const [quota, setQuota] = useState<AssistantQuota | null>(null);
  useEffect(() => {
    let cancelled = false;
    loadAssistantStatus(true)
      .then((status) => { if (!cancelled) setQuota(status.quota ?? null); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  async function ask(question: string, confidentialToken?: string, deep?: boolean, group?: string) {
    const text = question.trim();
    // Mit Anhang (Importmodus) geht nichts an den Anbieter - auch nicht über Beispielknöpfe
    if (!text || pending || attachment) return;
    if (text.length > maxChars) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: t("errors.tooLong", { max: maxChars }) }]);
      return;
    }
    if (!confidentialToken && !deep) setDraft("");
    setMessages((current) => [...current, { key: nextKey++, role: "user", text, confidential: Boolean(confidentialToken) }]);
    const controller = new AbortController();
    controllerRef.current = controller;
    setPending(true);
    setSteps([]);
    try {
      const answer = await askAssistantStream(
        {
          question: text, area, locale, confidential_token: confidentialToken ?? null, deep: Boolean(deep),
          conversation_id: withHistory ? currentConversation : null, follow_up: messages.some((message) => message.role === "assistant"),
          // 1.20 (S3): geöffnetes Objekt der Seite («dieses Protokoll») - nur Art und Kennung aus der Adresse
          group: group ?? null, page_object: pageObjectOf(window.location.pathname, new URLSearchParams(window.location.search)),
        },
        { signal: controller.signal, onStep: (step) => setSteps((current) => [...current, step]) },
      );
      setMessages((current) => [...current, { key: nextKey++, role: "assistant", answer, question: text }]);
      if (withHistory && answer.conversation_id) setCurrentConversation(answer.conversation_id);
    } catch (error) {
      if (!controller.signal.aborted) {
        const key = errorKey(error);
        setMessages((current) => [...current, { key: nextKey++, role: "error", text: key === "tooLong" ? t("errors.tooLong", { max: maxChars }) : t(`errors.${key}`) }]);
      }
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null;
      setPending(false);
      setSteps([]);
      window.requestAnimationFrame(() => inputRef.current?.focus());
    }
  }

  function cancel() {
    controllerRef.current?.abort();
  }

  function newConversation() {
    controllerRef.current?.abort();
    setMessages([]);
    setCurrentConversation(null);
    setView("chat");
    window.requestAnimationFrame(() => inputRef.current?.focus());
  }

  async function showHistory() {
    setView("history");
    setHistoryError(false);
    setHistoryItems(null);
    try {
      const list = await loadAssistantHistory();
      setHistoryItems(list.conversations);
    } catch {
      setHistoryError(true);
    }
  }

  async function openConversation(id: string) {
    setHistoryBusy(true);
    try {
      const detail = await loadAssistantConversation(id);
      const restored: Message[] = [];
      for (const entry of detail.messages) {
        restored.push({ key: nextKey++, role: "user", text: entry.question, confidential: entry.confidential });
        // Angebote «vertraulich» sind abgelaufen und nicht gespeichert; Daumen nur am Tag der Frage
        restored.push({ key: nextKey++, role: "assistant", answer: entry.answer, question: entry.question, offerUsed: true });
      }
      setMessages(restored);
      setCurrentConversation(detail.id);
      setView("chat");
    } catch {
      setHistoryError(true);
    } finally {
      setHistoryBusy(false);
    }
  }

  async function removeConversation(item: AssistantConversationSummary) {
    const ok = await confirm({ title: t("history.deleteTitle"), message: t("history.deleteMessage", { title: item.title }), tone: "danger", icon: "delete", confirmLabel: t("history.delete") });
    if (!ok) return;
    try {
      await deleteAssistantConversation(item.id);
      setHistoryItems((current) => (current ?? []).filter((entry) => entry.id !== item.id));
      if (currentConversation === item.id) {
        setMessages([]);
        setCurrentConversation(null);
      }
    } catch {
      setHistoryError(true);
    }
  }

  async function removeAll() {
    const ok = await confirm({ title: t("history.deleteAllTitle"), message: t("history.deleteAllMessage"), tone: "danger", icon: "delete", confirmLabel: t("history.deleteAll") });
    if (!ok) return;
    try {
      await deleteAssistantHistory();
      setHistoryItems([]);
      setMessages([]);
      setCurrentConversation(null);
    } catch {
      setHistoryError(true);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (attachment) void runImport();
    else void ask(draft);
  }

  function updateImport(key: number, update: (item: ImportItem) => ImportItem) {
    setMessages((current) => current.map((message) => (message.key === key && message.role === "import" ? { ...message, item: update(message.item) } : message)));
  }

  function attachFile(file: File) {
    if (!importAvailable || pending || importBusy) return;
    setAttachment({ kind: "file", file });
    // Ziel: Termine, wer nur Mitglieder darf und eine Tabelle anhängt: Mitglieder
    setImportTarget(!importTargets.includes("events") && MEMBER_FILE_PATTERN.test(file.name) ? "members" : "events");
    window.requestAnimationFrame(() => inputRef.current?.focus());
  }

  function updateListImport(key: number, update: (item: ListImportItem) => ListImportItem) {
    setMessages((current) => current.map((message) => (message.key === key && message.role === "listImport" ? { ...message, item: update(message.item) } : message)));
  }

  // Listen (1.20 I7): lokal gedeutet; mit Bestätigung je Datei auf Wunsch die KI nur über das Spaltenprofil
  async function runListImport(ai: { key: number; item: Extract<ListImportItem, { kind: "proposal" }> } | null = null) {
    if (importBusy) return;
    let input: ListImportInput;
    if (ai) input = ai.item.input;
    else if (!attachment) return;
    else if (attachment.kind === "text") {
      if (!draft.trim()) return;
      input = { kind: "text", text: draft };
    } else input = attachment;
    if (!ai) setMessages((current) => [...current, { key: nextKey++, role: "user", text: input.kind === "file" ? input.file.name : input.kind === "stored" ? input.name : t("listImport.textMessage") }]);
    setImportBusy(true);
    try {
      const analysis = await analyzeListImport(input, Boolean(ai));
      if (ai) updateListImport(ai.key, () => ({ ...ai.item, analysis }));
      else {
        setMessages((current) => [...current, { key: nextKey++, role: "listImport", item: { kind: "proposal", input, analysis } }]);
        setAttachment(null);
        setDraft("");
      }
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: importError(error) }]);
    } finally {
      setImportBusy(false);
      window.requestAnimationFrame(() => inputRef.current?.focus());
    }
  }

  // «Vorschau öffnen»: der normale Dialog «Neue Liste aus Datei» auf der Listen-Seite (Dock bleibt offen); das
  // Ergebnis kommt als Karte mit «Rückgängig» zurück ins Gespräch
  function openListFlow(key: number, item: Extract<ListImportItem, { kind: "proposal" }>) {
    setListImportHandoff({
      source: listSource(item), initialName: item.analysis.name, initialTypes: aiTypes(item.analysis), origin: "assistant",
      onCreated: (result) => {
        updateListImport(key, () => ({ ...item, used: true }));
        setMessages((current) => [...current, {
          key: nextKey++, role: "listImport",
          item: { kind: "result", listId: result.listId, listName: "", batchId: result.batchId, created: result.created, appended: result.appended },
        }]);
      },
    });
    if (onOpenPath) onOpenPath(LIST_IMPORT_HANDOFF_PATH);
    else window.location.assign(LIST_IMPORT_HANDOFF_PATH);
  }

  async function undoListFromDock(key: number, item: Extract<ListImportItem, { kind: "result" }>) {
    if (!item.batchId) return;
    try {
      const undone = await undoListImport(item.batchId);
      if (undone) updateListImport(key, () => ({ ...item, undone }));
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: importError(error) }]);
    }
  }

  // Vorschlag erstellen (Brief 103): nur lokal, ohne Anbieter und ohne Kontingent
  async function runImport() {
    if (!attachment || importBusy) return;
    if (importTarget === "lists" || attachment.kind === "stored") {
      void runListImport();
      return;
    }
    if (attachment.kind === "file" && importTarget === "members") {
      void runMemberImport(attachment.file);
      return;
    }
    const input: ImportInput = attachment.kind === "file" ? attachment : { kind: "text", text: draft };
    // (stored geht oben in runListImport)
    if (input.kind === "text" && !input.text.trim()) return;
    setMessages((current) => [...current, { key: nextKey++, role: "user", text: input.kind === "file" ? input.file.name : t("import.textMessage") }]);
    setImportBusy(true);
    try {
      const analysis = await analyzeImport(input, EMPTY_ANSWERS);
      setMessages((current) => [...current, { key: nextKey++, role: "import", item: { kind: "proposal", input, analysis, answers: EMPTY_ANSWERS } }]);
      setAttachment(null);
      setDraft("");
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: importError(error) }]);
    } finally {
      setImportBusy(false);
      window.requestAnimationFrame(() => inputRef.current?.focus());
    }
  }

  async function answerImport(key: number, item: Extract<ImportItem, { kind: "proposal" }>, answers: typeof EMPTY_ANSWERS) {
    setImportBusy(true);
    try {
      // Mit KI gedeutet: das Ergebnis mitsenden (kein neuer Aufruf, keine Abbuchung)
      const analysis = await analyzeImport(item.input, answers, { replay: item.aiReplay ?? null });
      updateImport(key, () => ({ ...item, analysis, answers }));
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: importError(error) }]);
    } finally {
      setImportBusy(false);
    }
  }

  // «Mit KI deuten» (1.19 I5): die Person hat den Satz für diese Datei gesehen und bestätigt (E5)
  async function aiImport(key: number, item: Extract<ImportItem, { kind: "proposal" }>) {
    setImportBusy(true);
    try {
      const analysis = await analyzeImport(item.input, item.answers, { run: true });
      updateImport(key, () => ({ ...item, analysis, aiReplay: analysis.ai?.replay ?? null }));
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: importError(error) }]);
    } finally {
      setImportBusy(false);
    }
  }

  // «Übernehmen»: gewöhnlicher Aufruf der Person an den Termin-Import (ihr Recht, ihre Sitzung) - nie der Assistent
  async function commitImport(key: number, item: Extract<ImportItem, { kind: "proposal" }>, options: unknown, parts: string[] | null) {
    if (parts) {
      const ok = await confirm({ title: t("import.confirmTitle"), message: parts.join(" · "), confirmLabel: t("import.confirmAction") });
      if (!ok) return;
    }
    setImportCommitting(true);
    try {
      const result = await browserApiFetch<EventImportResult>("/api/events/import-rows", {
        method: "POST",
        body: JSON.stringify({ headers: item.analysis.headers, rows: item.analysis.rows, column_map: item.analysis.column_map, options, source: "assistant" }),
        headers: { "Content-Type": "application/json" },
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      updateImport(key, () => ({ ...item, used: true }));
      setMessages((current) => [...current, { key: nextKey++, role: "import", item: { kind: "result", result } }]);
      setView("chat");
      setImportKey(null);
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: importError(error) }]);
    } finally {
      setImportCommitting(false);
    }
  }

  // ── Mitglieder (1.20 I8): lokal gedeutet, Übernehmen über POST /member-imports mit dem Recht der Person ──
  function updateMember(key: number, update: (item: MemberImportItem) => MemberImportItem) {
    setMessages((current) => current.map((message) => (message.key === key && message.role === "member-import" ? { ...message, item: update(message.item) } : message)));
  }

  async function runMemberImport(file: File) {
    setMessages((current) => [...current, { key: nextKey++, role: "user", text: tMembers("dock.message", { name: file.name }) }]);
    setImportBusy(true);
    try {
      const analysis = await analyzeMemberImport(file);
      setMessages((current) => [...current, { key: nextKey++, role: "member-import", item: { kind: "proposal", file, analysis, decisions: {} } }]);
      setAttachment(null);
      setDraft("");
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: memberError(error) }]);
    } finally {
      setImportBusy(false);
      window.requestAnimationFrame(() => inputRef.current?.focus());
    }
  }

  function memberError(error: unknown): string {
    return apiErrorCode(error) === "member_import_table_only" ? tMembers("errors.tableOnly") : importError(error);
  }

  async function memberAnalysis(key: number, item: Extract<MemberImportItem, { kind: "proposal" }>, load: () => ReturnType<typeof analyzeMemberImport>) {
    setImportBusy(true);
    try {
      const analysis = await load();
      updateMember(key, () => ({ ...item, analysis }));
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: memberError(error) }]);
    } finally {
      setImportBusy(false);
    }
  }

  async function commitMembers(key: number, item: Extract<MemberImportItem, { kind: "proposal" }>) {
    if (!(await confirmMembers(item.analysis, item.decisions))) return;
    setImportCommitting(true);
    try {
      const result = await applyMemberImport(item.file, item.analysis.column_map, item.decisions);
      updateMember(key, () => ({ ...item, used: true }));
      setMessages((current) => [...current, { key: nextKey++, role: "member-import", item: { kind: "result", result } }]);
      setView("chat");
      setImportKey(null);
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: memberError(error) }]);
    } finally {
      setImportCommitting(false);
    }
  }

  async function undoMembersFromDock(key: number, item: Extract<MemberImportItem, { kind: "result" }>) {
    if (!item.result.batch_id) return;
    try {
      const undone = await undoMembers(item.result.batch_id);
      if (undone) updateMember(key, () => ({ ...item, undone }));
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: importError(error) }]);
    }
  }

  async function undoFromDock(key: number, item: Extract<ImportItem, { kind: "result" }>) {
    if (!item.result.batch_id) return;
    try {
      const undone = await undoImport(item.result.batch_id);
      if (undone) updateImport(key, () => ({ ...item, undone }));
    } catch (error) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: importError(error) }]);
    }
  }

  // Enter sendet, Umschalt+Enter macht eine neue Zeile (nicht während einer Eingabehilfe/IME)
  function onInputKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    // Importmodus (1.19 I4): nie an den Anbieter. Bei «Text als Terminliste» macht Enter eine neue Zeile
    // (Listen sind mehrzeilig), Strg/⌘+Enter erstellt den Vorschlag; bei einer Datei erstellt Enter ihn.
    if (attachment) {
      if (attachment.kind === "text" && !(event.ctrlKey || event.metaKey)) return;
      event.preventDefault();
      void runImport();
      return;
    }
    event.preventDefault();
    void ask(draft);
  }

  async function feedback(messageKey: number, questionId: string, value: 1 | -1, reason?: AssistantFeedbackReason) {
    setMessages((current) => current.map((message) => (message.key === messageKey && message.role === "assistant" ? { ...message, feedback: value, feedbackReason: reason } : message)));
    try {
      await sendAssistantFeedback(questionId, value, reason);
    } catch {
      // Rückmeldung ist freiwillig; ein Fehler ändert an der Antwort nichts
    }
  }

  // Der Klick ist die Bestätigung für genau diese Frage (kein zweiter Dialog); das Angebot gilt nur einmal
  function askConfidential(messageKey: number, question: string, offer: AssistantConfidentialOffer) {
    setMessages((current) => current.map((message) => (message.key === messageKey && message.role === "assistant" ? { ...message, offerUsed: true } : message)));
    void ask(question, offer.token);
  }

  // «Gründlicher versuchen» (1.19): nie automatisch, nur nach diesem Klick; das Angebot gilt nur einmal
  function askDeep(messageKey: number, question: string) {
    setMessages((current) => current.map((message) => (message.key === messageKey && message.role === "assistant" ? { ...message, offerUsed: true } : message)));
    void ask(question, undefined, true);
  }

  function areaLabel(value: string): string {
    const known = AREAS.find((key) => key === value);
    return known ? t(`areas.${known}`) : value;
  }

  function stepLabel(step: AssistantStep): string {
    if (step.step === "routing") return t("steps.routing");
    if (step.step === "deep") return t("steps.deep");
    if (step.step === "answer") return t("steps.answer");
    const group = step.group ?? "other";
    return step.count === null ? t(`steps.tool.${group}`) : t(`steps.toolCount.${group}`, { count: step.count });
  }

  function targetButton(target: AssistantTarget) {
    return (
      <button type="button" className="button-secondary assistant-goto" onClick={() => onNavigate(target)}>
        <DockIcon name="arrow" size={15} />
        <span>{t("answer.goTo", { title: target.title })}</span>
      </button>
    );
  }

  function accessCard(access: AssistantAccess) {
    const permissionLabel = access.permission_label ?? access.permission ?? "";
    const featureLabel = access.feature ? tFeatures(access.feature) : "";
    return (
      <div className="assistant-access" role="note">
        <div className="assistant-card-head">
          <ActionIcon name="lock" />
          <strong>{t("access.title")}</strong>
        </div>
        <p>
          {access.reason === "permission_missing"
            ? t("access.permission", { target: access.target.title, permission: permissionLabel })
            : t("access.feature", { target: access.target.title, feature: featureLabel })}
        </p>
        <p className="muted">{access.helpers.length > 0 ? t("access.helpers", { names: access.helpers.join(", ") }) : t("access.noHelpers")}</p>
      </div>
    );
  }

  function numberCard(card: AssistantNumberCard) {
    const path = safeAppPath(card.path);
    return (
      <section className="assistant-numbers" aria-label={t(`numbers.title.${card.tool}`)}>
        <div className="assistant-numbers-head">
          <strong>{t(`numbers.title.${card.tool}`)}</strong>
          {card.stand ? <span className="muted assistant-small num">{t("numbers.stand", { date: formatDate(card.stand) })}</span> : null}
        </div>
        <dl className="assistant-numbers-list">
          {card.values.map((entry) => {
            const key = numberKey(entry.key);
            const prefix = COMPARE_PREFIXES.find((candidate) => key.startsWith(`${candidate}_`));
            const base = prefix ? key.slice(prefix.length + 1) : key;
            const known = NUMBER_KEYS.find((candidate) => candidate === base);
            const percent = prefix === "veraenderung_prozent" || base.endsWith("_prozent");
            const value = percent
              ? t("numbers.percent", { value: formatPercentNumber(entry.value, locale) })
              : formatInteger(entry.value, locale);
            const label = known ? t(`numbers.${known}`) : entry.key;
            return (
              <div key={entry.key} className={`assistant-numbers-row${key === "ueberfaellig" && entry.value > 0 ? " assistant-numbers-row-due" : ""}`}>
                <dt>{prefix && known ? t(`numbers.compare.${prefix}`, { label }) : label}</dt>
                <dd className="num">{value}</dd>
              </div>
            );
          })}
        </dl>
        {path ? (
          <Link href={path as Route} className="button-ghost assistant-goto" onClick={onClose}>
            <span>{t("numbers.openList")}</span>
            <DockIcon name="arrow" size={15} />
          </Link>
        ) : null}
      </section>
    );
  }

  function confidentialOfferCard(message: Extract<Message, { role: "assistant" }>, offer: AssistantConfidentialOffer) {
    // Entscheidungskarte (1.18): Schloss, abgesetzter Rahmen, ein Hauptknopf. Die Liste der betroffenen
    // Objekte bleibt (Grundsatz Anonymisierung), eingeklappt unter der Zahl.
    return (
      <section className="assistant-offer" aria-label={t("offer.title")}>
        <div className="assistant-card-head assistant-offer-head">
          <ActionIcon name="lock" />
          <strong>{t("offer.title")}</strong>
        </div>
        {offer.count > 0 ? <p>{t("offer.intro", { count: offer.count })}</p> : null}
        {offer.context ? <p>{t("offer.context", { count: offer.context })}</p> : null}
        {offer.objects.length > 0 ? (
          <details className="assistant-offer-details">
            <summary>{t("offer.objectsShow", { count: offer.objects.length })}</summary>
            <ul className="assistant-offer-list">
              {offer.objects.map((object, index) => (
                <li key={`${object.area}-${index}`}>
                  <span className="muted">{areaLabel(object.area)}</span> {object.title}
                  {object.date ? <span className="muted num"> · {formatDate(object.date)}</span> : null}
                </li>
              ))}
            </ul>
          </details>
        ) : null}
        <p className="assistant-note assistant-offer-privacy">
          <DockIcon name="shield" size={14} />
          <span>{t("offer.privacy")}</span>
        </p>
        {message.offerUsed ? (
          <span className="muted assistant-small" role="status">{t("offer.used")}</span>
        ) : (
          <div className="assistant-offer-action">
            <button type="button" className="button-primary" disabled={pending} onClick={() => askConfidential(message.key, message.question, offer)}>
              <ActionIcon name="lock" />
              <span>{t("offer.ask")}</span>
            </button>
          </div>
        )}
      </section>
    );
  }

  function answerText(answer: AssistantAnswer, insertedHintId?: string) {
    if (answer.segments && answer.segments.length > 0) {
      // Eingesetzte Stellen (Namen, Beträge usw.) nur dezent hervorheben; die Erklärung steht EINMAL in
      // der Fussnote darunter (aria-describedby verknüpft sie mit dem Antworttext), nie als Text je Name.
      const hasInserted = answer.segments.some((segment) => segment.inserted);
      return (
        <p className="assistant-message-text" aria-describedby={hasInserted ? insertedHintId : undefined}>
          {answer.segments.map((segment, index) =>
            segment.inserted ? (
              <mark key={index} className="assistant-inserted" title={t("answer.inserted")}>
                {segment.text}
              </mark>
            ) : (
              <span key={index}>{segment.text}</span>
            ),
          )}
        </p>
      );
    }
    return <p className="assistant-message-text">{answer.text}</p>;
  }

  function topicLabel(topic: string): string {
    const known = ASSISTANT_TOPICS.find((key) => key === topic);
    return known ? t(`answer.topic.${known}`) : topic;
  }

  function reasonLabel(reason: string): string {
    const known = ASSISTANT_TOPIC_REASONS.find((key) => key === reason);
    return known ? t(`answer.topicReason.${known}`) : reason;
  }

  function unavailableList(items: AssistantUnavailableTopic[]) {
    if (items.length === 0) return null;
    return (
      <details className="assistant-explain-more">
        <summary>{t("answer.explainUnavailable", { count: items.length })}</summary>
        <ul className="assistant-explain-list">
          {items.map((item) => (
            <li key={item.topic}>{t("answer.topicWithReason", { topic: topicLabel(item.topic), reason: reasonLabel(item.reason) })}</li>
          ))}
        </ul>
      </details>
    );
  }

  // 1.19 (QW1): «nichts gefunden» erklärt - wo gesucht wurde (mit Link auf die Seite) und was nicht durchsucht wurde
  function explainCard(searched: string[], unavailable: AssistantUnavailableTopic[]) {
    return (
      <div className="assistant-explain">
        {searched.length > 0 ? (
          <div className="assistant-suggestions">
            <span className="assistant-label">{t("answer.explainSearched")}</span>
            <ul className="assistant-chips">
              {searched.map((topic) => (
                <li key={topic}>
                  {TOPIC_PATHS[topic] ? (
                    <Link href={TOPIC_PATHS[topic] as Route} className="assistant-chip" onClick={onClose}>{topicLabel(topic)}</Link>
                  ) : <span className="assistant-chip">{topicLabel(topic)}</span>}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {unavailableList(unavailable)}
      </div>
    );
  }

  // 1.19 (QW1): «Das kann ich»
  function capabilitiesCard(available: string[], unavailable: AssistantUnavailableTopic[]) {
    return (
      <div className="assistant-explain">
        {available.length > 0 ? (
          <div className="assistant-suggestions">
            <span className="assistant-label">{t("answer.capabilitiesAvailable")}</span>
            <ul className="assistant-chips">
              {available.map((topic) => <li key={topic}><span className="assistant-chip">{topicLabel(topic)}</span></li>)}
            </ul>
          </div>
        ) : null}
        {unavailableList(unavailable)}
      </div>
    );
  }

  function renderAnswer(message: Extract<Message, { role: "assistant" }>) {
    const { answer } = message;
    const dataReason = DATA_REASONS.find((key) => key === answer.data_reason) ?? "platform_off";
    const fixed =
      answer.kind === "greeting" ? t("answer.greeting")
        : answer.kind === "capabilities" ? t(answer.capabilities?.data ? "answer.capabilities" : "answer.capabilitiesHelpOnly")
        : answer.kind === "refused" ? t(answer.notice && Object.hasOwn(REFUSED_TEXT, answer.notice) ? REFUSED_TEXT[answer.notice] : "answer.refused")
          : answer.kind === "data_later" ? t("answer.dataLater")
            : answer.kind === "data_paused" ? t("answer.dataPaused")
              : answer.kind === "no_source" ? t("answer.noSource")
                : answer.kind === "data_off" ? t(`answer.dataOff.${dataReason}`)
                  : answer.kind === "data_no_source" ? t("answer.dataNoSource")
                    : answer.kind === "data_unfinished" ? t("answer.dataUnfinished")
                      : answer.kind === "clarify" ? t("clarify.text")
                      : answer.kind === "unavailable" ? t("answer.unavailable")
                        : null;
    // Grenz-Antworten (nicht eingeschaltet, Recht fehlt, Kontingent, nicht mehr verfügbar) als ruhige Karte
    const limit = answer.kind === "data_off" || answer.kind === "data_paused" || answer.kind === "data_later";
    const dataSources = (answer.data_sources ?? []).filter((source) => source.title);
    const hasFeedback = (answer.kind === "answer" || answer.kind === "data_answer") && answer.question_id;
    const hasInserted = answer.segments?.some((segment) => segment.inserted) ?? false;
    const insertedHintId = `assistant-inserted-hint-${message.key}`;
    const hasSources = dataSources.length > 0 || answer.sources.length > 0;
    const suggestions = answer.suggestions.length > 0 ? (
      <div className="assistant-suggestions">
        <span className="assistant-label">{t("answer.suggestions")}</span>
        <ul className="assistant-chips">
          {answer.suggestions.map((target) => (
            <li key={target.id}>
              <button type="button" className="assistant-chip" onClick={() => onNavigate(target)}>
                <span>{t("answer.goTo", { title: target.title })}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    ) : null;
    return (
      <div className="assistant-message assistant-message-bot">
        <span className={answer.confidential ? "assistant-message-role" : "visually-hidden"}>
          <span className="visually-hidden">{t("panel.assistant")}</span>
          {answer.confidential ? <ClassificationBadge level={2} /> : null}
        </span>
        {answer.kind === "unavailable" ? (
          <p className="assistant-gone">{fixed}</p>
        ) : limit ? (
          <div className="assistant-limit">
            <p className="assistant-message-text">{fixed}</p>
            {suggestions}
          </div>
        ) : fixed ? <p className="assistant-message-text">{fixed}</p> : answer.kind === "my_week" ? null : answerText(answer, insertedHintId)}
        {answer.my_week ? <MyWeekCard week={answer.my_week} onClose={onClose} /> : null}
        {answer.person_links && answer.person_links.length > 0 ? <PersonLinks links={answer.person_links} onClose={onClose} /> : null}
        {answer.clarify ? (
          <ClarifyChoices groups={answer.clarify} disabled={pending} onChoose={(group) => void ask(message.question, undefined, false, group)} />
        ) : null}
        {answer.capabilities ? capabilitiesCard(answer.capabilities.available, answer.capabilities.unavailable) : null}
        {answer.explain ? explainCard(answer.explain.searched, answer.explain.unavailable) : null}
        {answer.fallback ? <Note>{t(answer.fallback === "help" ? "answer.fallbackHelp" : "answer.fallbackData")}</Note> : null}
        {answer.number_card ? numberCard(answer.number_card) : null}
        {answer.list_card ? <ListCard card={answer.list_card} onClose={onClose} /> : null}
        {answer.follow_ups && answer.follow_ups.length > 0 ? (
          <FollowUps codes={answer.follow_ups} disabled={pending} onAsk={(question) => void ask(question)} />
        ) : null}
        {answer.access ? accessCard(answer.access) : null}
        {answer.target ? <div className="assistant-actions">{targetButton(answer.target)}</div> : null}
        {!limit ? suggestions : null}
        {hasSources ? (
          <div className="assistant-sources">
            <span className="assistant-label">{t("answer.sources")}</span>
            <ul className="assistant-chips assistant-data-sources">
              {dataSources.map((source) => {
                const path = safeAppPath(source.path);
                const label = (
                  <>
                    <ActionIcon name={AREA_ICONS[source.area] ?? "link"} width={13} height={13} />
                    <span className="visually-hidden">{areaLabel(source.area)}:</span>
                    <span className="assistant-chip-title">{source.title}</span>
                    {source.date ? <small className="num">{formatDate(source.date)}</small> : null}
                  </>
                );
                // 1.19: Fundstelle markieren - PDF im Browser-Viewer (Seite + Suchbegriff), sonst die hocX-Seite
                const pdfHref = pdfSourceHref(source.pdf, source.anchor, browserApiBaseUrl);
                const openId = openRequestId(path);
                const openSource = () => {
                  if (path && source.anchor) storeSourceMark(path, source.anchor);
                  // Datei/Foto: wie die globale Suche (Name über sessionStorage, nie in der Adresse)
                  if (openId) storeSearchHandoff({ id: openId, search: source.title });
                  onClose();
                };
                return (
                  <li key={`${source.area}-${source.id}`}>
                    {pdfHref ? (
                      <a href={pdfHref} target="_blank" rel="noopener noreferrer" className="assistant-chip assistant-data-source"
                        title={t("answer.sourcePdf")}>
                        {label}
                        <span className="visually-hidden">{t("answer.sourcePdf")}</span>
                      </a>
                    ) : path ? (
                      <Link href={path as Route} className="assistant-chip assistant-data-source" onClick={openSource}
                        title={source.anchor?.quote ? t("answer.sourceMarked") : undefined}>{label}</Link>
                    ) : <span className="assistant-chip assistant-data-source">{label}</span>}
                  </li>
                );
              })}
              {answer.sources.map((source) => {
                const url = docsUrlForPath(source.page, source.anchor);
                const label = source.heading && source.heading !== source.title ? `${source.title} › ${source.heading}` : source.title;
                const content = (
                  <>
                    <DockIcon name="book" size={13} />
                    <span className="assistant-chip-title">{label}</span>
                    <small>{t("answer.helpSources")}</small>
                  </>
                );
                return (
                  <li key={`${source.page}#${source.anchor ?? ""}`}>
                    {url ? <a className="assistant-chip" href={url} target="_blank" rel="noopener noreferrer">{content}</a> : <span className="assistant-chip">{content}</span>}
                  </li>
                );
              })}
            </ul>
          </div>
        ) : null}
        {hasInserted ? <Note marker="inserted" id={insertedHintId}>{t("answer.insertedHint")}</Note> : null}
        {answer.context_withheld ? <Note>{t("answer.contextWithheld", { count: answer.context_withheld })}</Note> : null}
        {answer.notice === "deep_quota" ? <Note>{t("answer.deepQuota")}</Note> : null}
        {answer.notice === "deep_used" ? <Note>{t("answer.deepUsed", { tariff: answer.charged ?? 0 })}</Note> : null}
        {answer.notice === "deep_offer" ? (
          <div className="assistant-offer-action">
            <Note>{t("answer.deepOffer")}</Note>
            {message.offerUsed ? null : (
              <button type="button" className="button-secondary" disabled={pending} onClick={() => askDeep(message.key, message.question)}>
                <span>{t("answer.deepOfferButton", { tariff: answer.deep_tariff ?? 0 })}</span>
              </button>
            )}
          </div>
        ) : null}
        {answer.confidential_offer && (answer.confidential_offer.count > 0 || (answer.confidential_offer.context ?? 0) > 0)
          ? confidentialOfferCard(message, answer.confidential_offer) : null}
        {hasFeedback ? (
          <div className="assistant-feedback" role="group" aria-label={t("answer.feedbackLabel")}>
            {message.feedback === -1 && !message.feedbackReason ? (
              <>
                {/* 1.19 (QW6): optional ein fester Grund, nie Freitext */}
                <span className="muted" role="status">{t("answer.feedbackReasonLabel")}</span>
                {ASSISTANT_FEEDBACK_REASONS.map((reason, index) => (
                  // Fokus auf den ersten Grund (der geklickte Daumen-Knopf verschwindet), Tastaturbedienung
                  <button key={reason} type="button" className="button-ghost" autoFocus={index === 0}
                    onClick={() => void feedback(message.key, answer.question_id!, -1, reason)}>
                    {t(`answer.feedbackReason.${reason}`)}
                  </button>
                ))}
              </>
            ) : message.feedback ? (
              <span className="muted" role="status">{t("answer.feedbackThanks")}</span>
            ) : (
              <>
                <button type="button" className="button-ghost button-icon" aria-label={t("answer.feedbackUp")} title={t("answer.feedbackUp")} onClick={() => void feedback(message.key, answer.question_id!, 1)}>
                  <DockIcon name="thumbUp" />
                </button>
                <button type="button" className="button-ghost button-icon" aria-label={t("answer.feedbackDown")} title={t("answer.feedbackDown")} onClick={() => void feedback(message.key, answer.question_id!, -1)}>
                  <DockIcon name="thumbDown" />
                </button>
              </>
            )}
          </div>
        ) : null}
      </div>
    );
  }

  const footer = !dataAvailable ? t("panel.footer") : dataConfidential ? t("panel.footerDataConfidential") : t("panel.footerData");
  const privacyHint = dataAvailable ? t("panel.privacyHintData") : t("panel.privacyHint");
  const areaExamples = dataAvailable && area in AREA_EXAMPLES
    ? AREA_EXAMPLES[area as keyof typeof AREA_EXAMPLES].map((key) => t(`panel.areaExamples.${area as keyof typeof AREA_EXAMPLES}.${key}`))
    : [];
  const examples = [
    ...areaExamples,
    ...(dataAvailable && areaExamples.length === 0 ? DATA_EXAMPLES.map((key) => t(`panel.dataExamples.${key}`)) : []),
    ...EXAMPLES.map((key) => t(`panel.examples.${key}`)),
    t("panel.examplesCapabilities"),
  ];
  // Platzhalter nach Seite (Mockup «Frag etwas zu euren Protokollen …»), nur mit Fragen zu Daten
  const placeholderArea = dataAvailable ? PLACEHOLDER_AREAS.find((key) => key === area) : undefined;
  const placeholder = placeholderArea ? t(`panel.placeholderArea.${placeholderArea}`) : dataAvailable ? t("panel.placeholderData") : t("panel.placeholder");

  // Kontingent (Design 10.12.): Restanzeige ab 80 %, bei leerem Kontingent ein ruhiger Hinweis; Hilfe geht weiter.
  const hasQuota = quota !== null && quota.quota !== 0;
  const quotaShare = quota !== null && hasQuota ? (quota.quota - quota.remaining) / quota.quota : 0;
  const quotaRemaining = quota?.remaining ?? 0;
  const quotaNearly = hasQuota && quotaShare >= 0.8 && quotaRemaining >= (quota?.help_tariff ?? 1);
  const quotaEmpty = quota !== null && (quota.limit_reached || (hasQuota && quotaRemaining < (quota?.help_tariff ?? 1)));

  // Kopf (Mockup): dezente Symbolknöpfe; Verlauf und «Neue Unterhaltung» nur mit Verlauf der Organisation
  const headerActions = (
    <div className="assistant-head-actions">
      {withHistory ? (
        <>
          <button
            type="button"
            className="button-ghost button-icon"
            aria-label={t("history.open")}
            title={t("history.open")}
            aria-pressed={view === "history"}
            onClick={() => (view === "history" ? setView("chat") : void showHistory())}
          >
            <ActionIcon name="history" />
          </button>
          <button type="button" className="button-ghost button-icon" aria-label={t("history.new")} title={t("history.new")} onClick={newConversation} disabled={pending}>
            <ActionIcon name="add" />
          </button>
        </>
      ) : null}
      <button type="button" className="button-ghost button-icon" aria-label={tCommon("close")} title={tCommon("close")} onClick={onClose}>
        <ActionIcon name="close" />
      </button>
    </div>
  );

  function historyView() {
    return (
      <section className="assistant-history" aria-labelledby="assistant-history-title">
        <h3 id="assistant-history-title" className="assistant-history-title" ref={historyTitleRef} tabIndex={-1}>{t("history.title")}</h3>
        <p className="muted assistant-small">{t("history.privacy", { days: historyDays })}</p>
        {historyError ? <p className="field-error" role="alert">{t("history.loadFailed")}</p> : null}
        {historyItems === null && !historyError ? <p className="muted" role="status">{t("history.loading")}</p> : null}
        {historyItems !== null && historyItems.length === 0 ? <p className="muted">{t("history.empty")}</p> : null}
        {historyItems && historyItems.length > 0 ? (
          <ul className="assistant-history-list">
            {historyItems.map((item) => (
              <li key={item.id} className="assistant-history-item">
                <button type="button" className="assistant-history-open" onClick={() => void openConversation(item.id)} disabled={historyBusy}>
                  <strong>{item.title}</strong>
                  <span className="muted assistant-small num">
                    {formatDateTime(item.last_at, locale)} · {t("history.count", { count: item.messages })}
                  </span>
                </button>
                <button
                  type="button"
                  className="button-ghost button-icon"
                  aria-label={t("history.deleteOne", { title: item.title })}
                  title={t("history.delete")}
                  onClick={() => void removeConversation(item)}
                >
                  <ActionIcon name="delete" />
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        <div className="assistant-history-actions">
          {historyItems && historyItems.length > 0 ? (
            <button type="button" className="button-ghost" onClick={() => void removeAll()}>
              <ActionIcon name="delete" />
              <span>{t("history.deleteAll")}</span>
            </button>
          ) : null}
          <button type="button" className="button-secondary" onClick={() => setView("chat")}>{t("history.back")}</button>
        </div>
      </section>
    );
  }

  return (
    <Modal
      open
      size="wide"
      className="assistant-drawer"
      title={t("panel.title")}
      description={t("panel.context", { page: pageLabel })}
      icon={<DockIcon name="sparkle" size={18} />}
      headerActions={headerActions}
      hideCloseButton
      onClose={onClose}
    >
      <div
        className={`assistant-body${dragOver ? " assistant-body-drop" : ""}`}
        onDragOver={(event) => {
          if (!importAvailable || !event.dataTransfer?.types.includes("Files")) return;
          event.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(event) => {
          if (!importAvailable) return;
          event.preventDefault();
          setDragOver(false);
          const file = event.dataTransfer?.files?.[0];
          if (file) attachFile(file);
        }}
      >
        {dragOver ? <div className="assistant-drop-hint" aria-hidden="true">{t("import.dropHere")}</div> : null}
        {view === "history" ? historyView() : null}
        {view === "member-import" ? (() => {
          const message = messages.find((entry) => entry.key === importKey && entry.role === "member-import");
          if (!message || message.role !== "member-import" || message.item.kind !== "proposal") return null;
          const item = message.item;
          return (
            <MemberPreviewView
              item={item}
              loading={importBusy}
              committing={importCommitting}
              onColumns={(columnMap) => void memberAnalysis(message.key, item, () => previewMemberImport(item.file, columnMap))}
              onDecide={(row, value) => updateMember(message.key, (current) => (current.kind === "proposal" ? { ...current, decisions: { ...current.decisions, [String(row)]: value } } : current))}
              onBack={() => { setView("chat"); setImportKey(null); }}
              onImport={() => void commitMembers(message.key, item)}
            />
          );
        })() : null}
        {view === "import" ? (() => {
          const message = messages.find((entry) => entry.key === importKey && entry.role === "import");
          if (!message || message.role !== "import" || message.item.kind !== "proposal") return null;
          const item = message.item;
          return (
            <ImportPreviewView
              item={item}
              loading={importBusy}
              committing={importCommitting}
              onAnswer={(answers) => void answerImport(message.key, item, answers)}
              onBack={() => { setView("chat"); setImportKey(null); }}
              onImport={(options, parts) => void commitImport(message.key, item, options, parts)}
            />
          );
        })() : null}
        <div className="assistant-messages" ref={listRef} aria-live="polite" aria-label={t("panel.conversation")} hidden={view !== "chat"}>
          {messages.length === 0 ? (
            <div className="assistant-intro">
              <span className="assistant-intro-icon" aria-hidden="true"><DockIcon name="sparkle" size={22} /></span>
              <p>{dataAvailable ? t("panel.greetingData") : t("panel.greeting")}</p>
              <span className="assistant-label" id={`${hintId}-examples`}>{t("panel.examplesLabel")}</span>
              <ul className="assistant-examples" aria-labelledby={`${hintId}-examples`}>
                {examples.map((example) => (
                  <li key={example}>
                    <button type="button" className="assistant-example" onClick={() => void ask(example)}>
                      <DockIcon name="sparkle" size={14} />
                      <span>{example}</span>
                    </button>
                  </li>
                ))}
              </ul>
              {week ? <MyWeekCard week={week} onClose={onClose} /> : null}
              <p className="muted assistant-small">{withHistory ? t("panel.withHistory", { days: historyDays }) : t("panel.noHistory")}</p>
            </div>
          ) : null}
          {messages.map((message) =>
            message.role === "user" ? (
              <div key={message.key} className="assistant-message assistant-message-user">
                <span className="visually-hidden">{t("panel.you")}</span>
                {message.confidential ? <Badge variant="violet" dot>{t("offer.withConfidential")}</Badge> : null}
                <p className="assistant-message-text">{message.text}</p>
              </div>
            ) : message.role === "error" ? (
              <div key={message.key} className="assistant-message assistant-message-error" role="alert">
                <p className="assistant-message-text">{message.text}</p>
              </div>
            ) : message.role === "member-import" ? (
              <div key={message.key}>
                {message.item.kind === "proposal" ? (
                  <MemberProposalCard
                    item={message.item}
                    name={message.item.file.name}
                    onOpen={() => { setImportKey(message.key); setView("member-import"); }}
                    onDiscard={() => updateMember(message.key, (item) => (item.kind === "proposal" ? { ...item, discarded: true } : item))}
                    aiNotice={message.item.analysis.ai ? (
                      <ImportAiNotice
                        ai={message.item.analysis.ai}
                        name={message.item.file.name}
                        busy={importBusy}
                        onAi={() => {
                          const item = message.item;
                          if (item.kind === "proposal") void memberAnalysis(message.key, item, () => analyzeMemberImport(item.file, true));
                        }}
                      />
                    ) : null}
                  />
                ) : (
                  <MemberResultCard item={message.item} onClose={onClose} onUndo={() => message.item.kind === "result" && void undoMembersFromDock(message.key, message.item)} />
                )}
              </div>
            ) : message.role === "import" ? (
              <div key={message.key}>
                {message.item.kind === "proposal" ? (
                  <ImportProposalCard
                    item={message.item}
                    onOpen={() => { setImportKey(message.key); setView("import"); }}
                    onDiscard={() => updateImport(message.key, (item) => ({ ...item, discarded: true }))}
                    onAi={() => message.item.kind === "proposal" && void aiImport(message.key, message.item)}
                    aiBusy={importBusy}
                  />
                ) : (
                  <ImportResultCard item={message.item} onClose={onClose} onUndo={() => message.item.kind === "result" && void undoFromDock(message.key, message.item)} />
                )}
              </div>
            ) : message.role === "listImport" ? (
              <div key={message.key}>
                {message.item.kind === "proposal" ? (
                  <ListImportProposalCard
                    item={message.item}
                    onOpen={() => message.item.kind === "proposal" && openListFlow(message.key, message.item)}
                    onDiscard={() => updateListImport(message.key, (item) => ({ ...item, discarded: true }))}
                    onAi={() => message.item.kind === "proposal" && void runListImport({ key: message.key, item: message.item })}
                    aiBusy={importBusy}
                  />
                ) : (
                  <ListImportResultCard item={message.item} onClose={onClose} onUndo={() => message.item.kind === "result" && void undoListFromDock(message.key, message.item)} />
                )}
              </div>
            ) : (
              <div key={message.key}>{renderAnswer(message)}</div>
            ),
          )}
          {importBusy && view === "chat" ? <ImportPending>{importTarget === "members" ? tMembers("dock.reading") : t("import.reading")}</ImportPending> : null}
          {quotaEmpty ? (
            <section className="assistant-limit" aria-label={t("usage.emptyTitle")}>
              <strong>{t("usage.emptyTitle")}</strong>
              <p>{quota?.limit_reached ? t("errors.costCap") : t("usage.emptyText")}</p>
              {quota?.can_request_package ? (
                <Link href={"/tenant-settings/abo?tab=assistant" as Route} className="button-secondary assistant-goto" onClick={onClose}>
                  {t("usage.requestPackage")}
                </Link>
              ) : null}
            </section>
          ) : null}
          {pending ? (
            <div className="assistant-run" role="status">
              <ol className="assistant-steps" aria-label={t("steps.label")}>
                {steps.length === 0 ? (
                  <li className="assistant-step-current"><span className="assistant-spinner" aria-hidden="true" />{t("panel.sending")}</li>
                ) : steps.map((step, index) => (
                  index === steps.length - 1 ? (
                    <li key={index} className="assistant-step-current"><span className="assistant-spinner" aria-hidden="true" />{stepLabel(step)}</li>
                  ) : (
                    <li key={index} className="assistant-step-done"><ActionIcon name="check" width={14} height={14} />{stepLabel(step)}</li>
                  )
                ))}
              </ol>
              <button type="button" className="assistant-chip assistant-cancel" onClick={cancel}>{t("panel.cancel")}</button>
            </div>
          ) : null}
        </div>
        <form className="assistant-form" onSubmit={submit} hidden={view === "import" || view === "member-import"}>
          {quotaNearly && quota ? (
            <Note>{t("usage.nearlyEmpty", { remaining: quota.remaining, quota: quota.quota })}</Note>
          ) : null}
          {attachment ? (
            <ImportComposerExtras
              input={attachment}
              onRemove={() => setAttachment(null)}
              targets={importTargets}
              target={attachment.kind === "stored" ? "lists" : attachment.kind === "file" || importTarget !== "members" ? importTarget : "events"}
              onTarget={setImportTarget}
            />
          ) : null}
          <div className="assistant-composer">
            {importAvailable ? (
              <ImportAttachButton
                disabled={pending || importBusy}
                allowText={importTargets.includes("events") || importTargets.includes("lists")}
                onFile={attachFile}
                onTextMode={() => {
                  setAttachment({ kind: "text" });
                  window.requestAnimationFrame(() => inputRef.current?.focus());
                }}
                onStored={listsAvailable ? () => setPickerOpen(true) : undefined}
              />
            ) : null}
            <textarea
              ref={inputRef}
              className="assistant-input"
              value={draft}
              maxLength={maxChars}
              rows={1}
              aria-label={t("panel.inputLabel")}
              title={t("panel.sendHint")}
              placeholder={attachment ? (attachment.kind !== "text" ? t("import.placeholderFile") : t(importTarget === "lists" ? "listImport.placeholderText" : "import.placeholderText", { shortcut: shortcutLabel("Enter") })) : placeholder}
              aria-describedby={`${hintId} ${footnoteId}`}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onInputKeyDown}
              onPaste={(event) => {
                // Datei aus der Zwischenablage (z. B. Bildschirmfoto) wird ein Anhang (Brief 103)
                const file = importAvailable ? event.clipboardData?.files?.[0] : undefined;
                if (file) {
                  event.preventDefault();
                  attachFile(file);
                }
              }}
              autoFocus
            />
            {pending ? (
              <button type="button" className="button-secondary button-icon assistant-send" aria-label={t("panel.cancel")} title={t("panel.cancel")} onClick={cancel}>
                <DockIcon name="stop" />
              </button>
            ) : (
              <button
                type="submit"
                className="button-primary button-icon assistant-send"
                aria-label={attachment ? t("import.create") : t("panel.send")}
                title={attachment ? t("import.create") : `${t("panel.send")} · ${t("panel.sendHint")}`}
                disabled={importBusy || (attachment ? attachment.kind === "text" && !draft.trim() : !draft.trim())}
              >
                <DockIcon name="send" />
              </button>
            )}
          </div>
          <span id={hintId} className="visually-hidden">{t("panel.sendHint")}</span>
          <p className="assistant-footnote" id={footnoteId}>
            <DockIcon name="shield" size={13} />
            <span>{privacyHint} {footer}</span>
          </p>
        </form>
        <StoredFilePicker
          open={pickerOpen}
          onClose={() => setPickerOpen(false)}
          onPick={(file) => {
            setPickerOpen(false);
            setImportTarget("lists");
            setAttachment({ kind: "stored", id: file.id, name: file.name });
            window.requestAnimationFrame(() => inputRef.current?.focus());
          }}
        />

      </div>
    </Modal>
  );
}
