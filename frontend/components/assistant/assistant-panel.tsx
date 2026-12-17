"use client";

import "@/app/styles/assistant-panel.css";

import { FormEvent, KeyboardEvent, ReactNode, useEffect, useId, useRef, useState } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { Modal } from "@/components/ui/modal";
import { useConfirm } from "@/contexts/confirm-context";
import { ApiError } from "@/lib/api/client";
import {
  deleteAssistantConversation,
  deleteAssistantHistory,
  docsUrlForPath,
  loadAssistantConversation,
  loadAssistantHistory,
  safeAppPath,
  sendAssistantFeedback,
  type AssistantAccess,
  type AssistantAnswer,
  type AssistantConfidentialOffer,
  type AssistantConversationSummary,
  type AssistantNumberCard,
  type AssistantTarget,
} from "@/lib/assistant/api";
import { loadAssistantStatus, type AssistantQuota } from "@/lib/assistant/status";
import { askAssistantStream, type AssistantStep } from "@/lib/assistant/stream";
import { formatDate, formatDateTime, formatInteger, formatPercentNumber } from "@/lib/utils/format";

type Message =
  | { key: number; role: "user"; text: string; confidential?: boolean }
  | { key: number; role: "assistant"; answer: AssistantAnswer; question: string; feedback?: 1 | -1; offerUsed?: boolean }
  | { key: number; role: "error"; text: string };

// Unterhaltung im Speicher des Tabs; endet beim Neuladen. Mit Verlauf der Organisation (1.17) hält
// der Server sie zusätzlich (nur für die Person selbst), `conversationId` verbindet Folgefragen.
let conversation: Message[] = [];
let conversationId: string | null = null;
let nextKey = 1;

const EXAMPLES = ["0", "1", "2", "3"] as const;
const DATA_EXAMPLES = ["0", "1"] as const;
const DATA_REASONS = ["platform_off", "not_in_pilot", "tenant_disabled", "permission_missing", "area_none"] as const;
const AREAS = ["protocols", "todos", "events", "files", "lists", "stats"] as const;
const NUMBER_KEYS = [
  "gesamt", "offen", "in_arbeit", "erledigt", "abgebrochen", "ueberfaellig", "ohne_faelligkeit", "erledigt_letzte_30_tage",
  "faellig_7_tage", "faellig_30_tage", "eingeladen", "zugesagt", "abgemeldet", "anwesend", "verspaetet", "entschuldigt",
  "abwesend", "termine", "total", "protokolle", "quote_zugesagt_prozent", "quote_anwesend_prozent",
] as const;

/** Ruhige Hinweiszeile mit Symbol (Design 1.18 «Assistent im Dock»): nichts ist rot, nichts blockiert. */
function Note({ children, marker, id }: { children: ReactNode; marker?: "inserted"; id?: string }) {
  return (
    <p className="assistant-note" id={id}>
      {marker === "inserted" ? (
        <i className="assistant-note-swatch" aria-hidden="true" />
      ) : (
        <svg className="assistant-note-icon" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <circle cx="12" cy="12" r="9" />
          <path d="M12 11v5.5M12 7.8v.1" />
        </svg>
      )}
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
function numberKey(key: string): string {
  const dot = key.lastIndexOf(".");
  return dot === -1 ? key : key.slice(dot + 1);
}

/**
 * KI-Assistent (A1 1.16, A2 1.17): Hilfe zur Bedienung von hocX und – wenn die Organisation es
 * eingeschaltet hat – Fragen zu ihren Daten, in einer Schublade rechts (auf dem Smartphone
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
  onNavigate,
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
  onNavigate: (target: AssistantTarget) => void;
}) {
  const t = useTranslations("assistant");
  const tFeatures = useTranslations("common.features");
  const locale = useLocale();
  const [messages, setMessages] = useState<Message[]>(conversation);
  // Aus der Suche übernommener Text wird nur vorbefüllt, nie automatisch gesendet (die Person
  // entscheidet, ob der Text an den Anbieter geht)
  const [draft, setDraft] = useState(initialQuestion ?? "");
  const [pending, setPending] = useState(false);
  const [steps, setSteps] = useState<AssistantStep[]>([]);
  const [currentConversation, setCurrentConversation] = useState<string | null>(historyDays > 0 ? conversationId : null);
  const [view, setView] = useState<"chat" | "history">("chat");
  const [historyItems, setHistoryItems] = useState<AssistantConversationSummary[] | null>(null);
  const [historyError, setHistoryError] = useState(false);
  const [historyBusy, setHistoryBusy] = useState(false);
  const confirm = useConfirm();
  const withHistory = historyDays > 0;
  const controllerRef = useRef<AbortController | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const hintId = useId();

  useEffect(() => {
    conversation = messages;
    listRef.current?.lastElementChild?.scrollIntoView({ block: "nearest" });
  }, [messages]);

  useEffect(() => {
    conversationId = currentConversation;
  }, [currentConversation]);

  useEffect(() => () => controllerRef.current?.abort(), []);

  // Stand des Monatskontingents beim Öffnen (nur Zahlen der Organisation) für «noch x von y Fragen»
  const [quota, setQuota] = useState<AssistantQuota | null>(null);
  useEffect(() => {
    let cancelled = false;
    loadAssistantStatus(true)
      .then((status) => { if (!cancelled) setQuota(status.quota ?? null); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  async function ask(question: string, confidentialToken?: string) {
    const text = question.trim();
    if (!text || pending) return;
    if (text.length > maxChars) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: t("errors.tooLong", { max: maxChars }) }]);
      return;
    }
    if (!confidentialToken) setDraft("");
    setMessages((current) => [...current, { key: nextKey++, role: "user", text, confidential: Boolean(confidentialToken) }]);
    const controller = new AbortController();
    controllerRef.current = controller;
    setPending(true);
    setSteps([]);
    try {
      const answer = await askAssistantStream(
        { question: text, area, locale, confidential_token: confidentialToken ?? null, conversation_id: withHistory ? currentConversation : null },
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
    void ask(draft);
  }

  function onInputKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void ask(draft);
    }
  }

  async function feedback(messageKey: number, questionId: string, value: 1 | -1) {
    setMessages((current) => current.map((message) => (message.key === messageKey && message.role === "assistant" ? { ...message, feedback: value } : message)));
    try {
      await sendAssistantFeedback(questionId, value);
    } catch {
      // Rückmeldung ist freiwillig; ein Fehler ändert an der Antwort nichts
    }
  }

  // Der Klick ist die Bestätigung für genau diese Frage (kein zweiter Dialog); das Angebot gilt nur einmal
  function askConfidential(messageKey: number, question: string, offer: AssistantConfidentialOffer) {
    setMessages((current) => current.map((message) => (message.key === messageKey && message.role === "assistant" ? { ...message, offerUsed: true } : message)));
    void ask(question, offer.token);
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
        {t("answer.goTo", { title: target.title })}
      </button>
    );
  }

  function accessCard(access: AssistantAccess) {
    const permissionLabel = access.permission_label ?? access.permission ?? "";
    const featureLabel = access.feature ? tFeatures(access.feature) : "";
    return (
      <div className="assistant-access" role="note">
        <strong>{t("access.title")}</strong>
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
        <strong>{t(`numbers.title.${card.tool}`)}</strong>
        {card.stand ? <span className="muted assistant-small num">{t("numbers.stand", { date: formatDate(card.stand) })}</span> : null}
        <dl className="assistant-numbers-list">
          {card.values.map((entry) => {
            const key = numberKey(entry.key);
            const known = NUMBER_KEYS.find((candidate) => candidate === key);
            const value = key.endsWith("_prozent")
              ? t("numbers.percent", { value: formatPercentNumber(entry.value, locale) })
              : formatInteger(entry.value, locale);
            return (
              <div key={entry.key} className="assistant-numbers-row">
                <dt>{known ? t(`numbers.${known}`) : entry.key}</dt>
                <dd className="num">{value}</dd>
              </div>
            );
          })}
        </dl>
        {path ? (
          <Link href={path as Route} className="button-secondary assistant-goto" onClick={onClose}>
            {t("numbers.openList")}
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
        <div className="assistant-offer-head">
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
        <p className="assistant-small assistant-offer-privacy">{t("offer.privacy")}</p>
        {message.offerUsed ? (
          <span className="muted assistant-small" role="status">{t("offer.used")}</span>
        ) : (
          <div className="assistant-offer-action">
            <button type="button" className="button-primary" disabled={pending} onClick={() => askConfidential(message.key, message.question, offer)}>
              {t("offer.ask")}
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

  function renderAnswer(message: Extract<Message, { role: "assistant" }>) {
    const { answer } = message;
    const dataReason = DATA_REASONS.find((key) => key === answer.data_reason) ?? "platform_off";
    const fixed =
      answer.kind === "greeting" ? t("answer.greeting")
        : answer.kind === "refused" ? t(answer.notice === "advice" ? "answer.refusedAdvice" : "answer.refused")
          : answer.kind === "data_later" ? t("answer.dataLater")
            : answer.kind === "data_paused" ? t("answer.dataPaused")
              : answer.kind === "no_source" ? t("answer.noSource")
                : answer.kind === "data_off" ? t(`answer.dataOff.${dataReason}`)
                  : answer.kind === "data_no_source" ? t("answer.dataNoSource")
                    : answer.kind === "data_unfinished" ? t("answer.dataUnfinished")
                      : answer.kind === "unavailable" ? t("answer.unavailable")
                        : null;
    const dataSources = (answer.data_sources ?? []).filter((source) => source.title);
    const hasFeedback = (answer.kind === "answer" || answer.kind === "data_answer") && answer.question_id;
    const hasInserted = answer.segments?.some((segment) => segment.inserted) ?? false;
    const insertedHintId = `assistant-inserted-hint-${message.key}`;
    return (
      <div className="assistant-message assistant-message-bot">
        <span className="assistant-message-role">
          {t("panel.assistant")}
          {answer.confidential ? <> <ClassificationBadge level={2} /></> : null}
        </span>
        {fixed ? <p className="assistant-message-text">{fixed}</p> : answerText(answer, insertedHintId)}
        {hasInserted ? <Note marker="inserted" id={insertedHintId}>{t("answer.insertedHint")}</Note> : null}
        {answer.context_withheld ? <Note>{t("answer.contextWithheld", { count: answer.context_withheld })}</Note> : null}
        {answer.notice === "deep_quota" ? <Note>{t("answer.deepQuota")}</Note> : null}
        {answer.notice === "deep_used" ? <Note>{t("answer.deepUsed", { tariff: answer.charged ?? 0 })}</Note> : null}
        {answer.number_card ? numberCard(answer.number_card) : null}
        {answer.access ? accessCard(answer.access) : null}
        {answer.target ? targetButton(answer.target) : null}
        {answer.suggestions.length > 0 ? (
          <div className="assistant-suggestions">
            <span className="muted">{t("answer.suggestions")}</span>
            {answer.suggestions.map((target) => <span key={target.id}>{targetButton(target)}</span>)}
          </div>
        ) : null}
        {dataSources.length > 0 ? (
          <div className="assistant-sources">
            <span className="muted">{t("answer.sources")}</span>
            <ul className="assistant-data-sources">
              {dataSources.map((source) => {
                const path = safeAppPath(source.path);
                const label = (
                  <>
                    <span className="assistant-data-source-area">{areaLabel(source.area)}</span>
                    <span>{source.title}</span>
                    {source.date ? <span className="muted num">{formatDate(source.date)}</span> : null}
                  </>
                );
                return (
                  <li key={`${source.area}-${source.id}`}>
                    {path ? <Link href={path as Route} className="assistant-data-source" onClick={onClose}>{label}</Link> : <span className="assistant-data-source">{label}</span>}
                  </li>
                );
              })}
            </ul>
          </div>
        ) : null}
        {answer.sources.length > 0 ? (
          <div className="assistant-sources">
            <span className="muted">{dataSources.length > 0 ? t("answer.helpSources") : t("answer.sources")}</span>
            <ul>
              {answer.sources.map((source) => {
                const url = docsUrlForPath(source.page, source.anchor);
                const label = source.heading && source.heading !== source.title ? `${source.title} › ${source.heading}` : source.title;
                return <li key={`${source.page}#${source.anchor ?? ""}`}>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{label}</a> : label}</li>;
              })}
            </ul>
          </div>
        ) : null}
        {answer.confidential_offer && (answer.confidential_offer.count > 0 || (answer.confidential_offer.context ?? 0) > 0)
          ? confidentialOfferCard(message, answer.confidential_offer) : null}
        {hasFeedback ? (
          <div className="assistant-feedback" role="group" aria-label={t("answer.feedbackLabel")}>
            {message.feedback ? (
              <span className="muted" role="status">{t("answer.feedbackThanks")}</span>
            ) : (
              <>
                <button type="button" className="button-ghost" onClick={() => void feedback(message.key, answer.question_id!, 1)}>{t("answer.feedbackUp")}</button>
                <button type="button" className="button-ghost" onClick={() => void feedback(message.key, answer.question_id!, -1)}>{t("answer.feedbackDown")}</button>
              </>
            )}
          </div>
        ) : null}
      </div>
    );
  }

  const footer = !dataAvailable ? t("panel.footer") : dataConfidential ? t("panel.footerDataConfidential") : t("panel.footerData");
  const examples = [
    ...(dataAvailable ? DATA_EXAMPLES.map((key) => t(`panel.dataExamples.${key}`)) : []),
    ...EXAMPLES.map((key) => t(`panel.examples.${key}`)),
  ];

  // Kontingent (Design 10.12.): Restanzeige ab 80 %, bei leerem Kontingent ein ruhiger Hinweis; Hilfe geht weiter.
  const hasQuota = quota !== null && quota.quota !== 0;
  const quotaShare = quota !== null && hasQuota ? (quota.quota - quota.remaining) / quota.quota : 0;
  const quotaRemaining = quota?.remaining ?? 0;
  const quotaNearly = hasQuota && quotaShare >= 0.8 && quotaRemaining >= (quota?.help_tariff ?? 1);
  const quotaEmpty = quota !== null && (quota.limit_reached || (hasQuota && quotaRemaining < (quota?.help_tariff ?? 1)));

  // Verlauf (x1): Knöpfe im Kopf nur mit Verlauf der Organisation
  const headerActions = withHistory ? (
    <div className="assistant-head-actions">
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
    </div>
  ) : undefined;

  function historyView() {
    return (
      <section className="assistant-history" aria-labelledby="assistant-history-title">
        <h3 id="assistant-history-title" className="assistant-history-title">{t("history.title")}</h3>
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
      headerActions={headerActions}
      onClose={onClose}
    >
      <div className="assistant-body">
        {view === "history" ? historyView() : null}
        <div className="assistant-messages" ref={listRef} aria-live="polite" aria-label={t("panel.conversation")} hidden={view === "history"}>
          {messages.length === 0 ? (
            <div className="assistant-intro">
              <p>{dataAvailable ? t("panel.greetingData") : t("panel.greeting")}</p>
              <span className="muted">{t("panel.examplesLabel")}</span>
              <div className="assistant-examples">
                {examples.map((example) => (
                  <button key={example} type="button" className="button-secondary assistant-example" onClick={() => void ask(example)}>
                    {example}
                  </button>
                ))}
              </div>
              <p className="muted assistant-small">{withHistory ? t("panel.withHistory", { days: historyDays }) : t("panel.noHistory")}</p>
            </div>
          ) : null}
          {messages.map((message) =>
            message.role === "user" ? (
              <div key={message.key} className="assistant-message assistant-message-user">
                <span className="assistant-message-role">
                  {t("panel.you")}
                  {message.confidential ? <> <Badge variant="warning" dot>{t("offer.withConfidential")}</Badge></> : null}
                </span>
                <p className="assistant-message-text">{message.text}</p>
              </div>
            ) : message.role === "error" ? (
              <div key={message.key} className="assistant-message assistant-message-error" role="alert">
                <p className="assistant-message-text">{message.text}</p>
              </div>
            ) : (
              <div key={message.key}>{renderAnswer(message)}</div>
            ),
          )}
          {quotaEmpty ? (
            <section className="assistant-quota-empty" aria-label={t("usage.emptyTitle")}>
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
            <div className="assistant-message assistant-message-bot" role="status">
              {steps.length === 0 ? (
                <span className="muted">{t("panel.sending")}</span>
              ) : (
                <ol className="assistant-steps" aria-label={t("steps.label")}>
                  {steps.map((step, index) => (
                    <li key={index} className={index === steps.length - 1 ? "assistant-step-current" : "muted"}>{stepLabel(step)}</li>
                  ))}
                </ol>
              )}
              <button type="button" className="button-ghost assistant-goto" onClick={() => controllerRef.current?.abort()}>{t("panel.cancel")}</button>
            </div>
          ) : null}
        </div>
        <form className="assistant-form" onSubmit={submit}>
          <label className="field-stack">
            <span className="field-label">{t("panel.inputLabel")}</span>
            <textarea
              ref={inputRef}
              value={draft}
              maxLength={maxChars}
              rows={3}
              placeholder={dataAvailable ? t("panel.placeholderData") : t("panel.placeholder")}
              aria-describedby={hintId}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onInputKeyDown}
              autoFocus
            />
            <span id={hintId} className="field-help">{t("panel.sendHint")} {dataAvailable ? t("panel.privacyHintData") : t("panel.privacyHint")}</span>
          </label>
          {quotaNearly && quota ? (
            <Note>{t("usage.nearlyEmpty", { remaining: quota.remaining, quota: quota.quota })}</Note>
          ) : null}
          <div className="assistant-form-actions">
            <span className="muted assistant-small">{footer}</span>
            <button type="submit" className="button-primary" disabled={pending || !draft.trim()}>{t("panel.send")}</button>
          </div>
        </form>
      </div>
    </Modal>
  );
}
