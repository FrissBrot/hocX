"use client";

import { FormEvent, KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { ApiError } from "@/lib/api/client";
import {
  askAssistant,
  docsUrlForPath,
  sendAssistantFeedback,
  type AssistantAccess,
  type AssistantAnswer,
  type AssistantTarget,
} from "@/lib/assistant/api";

type Message =
  | { key: number; role: "user"; text: string }
  | { key: number; role: "assistant"; answer: AssistantAnswer; feedback?: 1 | -1 }
  | { key: number; role: "error"; text: string };

// Unterhaltung nur im Speicher des Tabs (Entscheid A1: kein Verlauf); endet beim Neuladen
let conversation: Message[] = [];
let nextKey = 1;

const EXAMPLES = ["0", "1", "2", "3"] as const;

function errorKey(error: unknown): "busy" | "rateLimited" | "quotaExhausted" | "costCap" | "tooLong" | "unavailable" | "provider" | "generic" {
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
  return "generic";
}

/**
 * KI-Assistent A1 (1.16): Hilfe zur Bedienung von hocX in einer Schublade rechts (auf dem
 * Smartphone bildschirmfüllend). Antworten werden nur als Text gezeigt (keine Links aus dem
 * Modell); Quellen sind Seiten der Benutzerdoku, Ziele Kennungen der Hilfe-Landkarte.
 */
export function AssistantPanel({
  onClose,
  pageLabel,
  area,
  maxChars,
  initialQuestion,
  onNavigate,
}: {
  onClose: () => void;
  pageLabel: string;
  area: string;
  maxChars: number;
  initialQuestion?: string;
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
  const controllerRef = useRef<AbortController | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const hintId = useId();

  useEffect(() => {
    conversation = messages;
    listRef.current?.lastElementChild?.scrollIntoView({ block: "nearest" });
  }, [messages]);

  useEffect(() => () => controllerRef.current?.abort(), []);

  async function ask(question: string) {
    const text = question.trim();
    if (!text || pending) return;
    if (text.length > maxChars) {
      setMessages((current) => [...current, { key: nextKey++, role: "error", text: t("errors.tooLong", { max: maxChars }) }]);
      return;
    }
    setDraft("");
    setMessages((current) => [...current, { key: nextKey++, role: "user", text }]);
    const controller = new AbortController();
    controllerRef.current = controller;
    setPending(true);
    try {
      const answer = await askAssistant(text, area, locale, controller.signal);
      setMessages((current) => [...current, { key: nextKey++, role: "assistant", answer }]);
    } catch (error) {
      if (!controller.signal.aborted) {
        const key = errorKey(error);
        setMessages((current) => [...current, { key: nextKey++, role: "error", text: key === "tooLong" ? t("errors.tooLong", { max: maxChars }) : t(`errors.${key}`) }]);
      }
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null;
      setPending(false);
      window.requestAnimationFrame(() => inputRef.current?.focus());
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

  function renderAnswer(message: Extract<Message, { role: "assistant" }>) {
    const { answer } = message;
    const fixed =
      answer.kind === "greeting" ? t("answer.greeting")
        : answer.kind === "refused" ? t("answer.refused")
          : answer.kind === "data_later" ? t("answer.dataLater")
            : answer.kind === "data_paused" ? t("answer.dataPaused")
            : answer.kind === "no_source" ? t("answer.noSource")
              : null;
    return (
      <div className="assistant-message assistant-message-bot">
        <span className="assistant-message-role">{t("panel.assistant")}</span>
        <p className="assistant-message-text">{fixed ?? answer.text}</p>
        {answer.notice === "deep_quota" ? <p className="muted assistant-small">{t("answer.deepQuota")}</p> : null}
        {answer.access ? accessCard(answer.access) : null}
        {answer.target ? targetButton(answer.target) : null}
        {answer.suggestions.length > 0 ? (
          <div className="assistant-suggestions">
            <span className="muted">{t("answer.suggestions")}</span>
            {answer.suggestions.map((target) => <span key={target.id}>{targetButton(target)}</span>)}
          </div>
        ) : null}
        {answer.sources.length > 0 ? (
          <div className="assistant-sources">
            <span className="muted">{t("answer.sources")}</span>
            <ul>
              {answer.sources.map((source) => {
                const url = docsUrlForPath(source.page, source.anchor);
                const label = source.heading && source.heading !== source.title ? `${source.title} › ${source.heading}` : source.title;
                return <li key={`${source.page}#${source.anchor ?? ""}`}>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{label}</a> : label}</li>;
              })}
            </ul>
          </div>
        ) : null}
        {answer.kind === "answer" && answer.question_id ? (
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

  return (
    <Modal open size="wide" className="assistant-drawer" title={t("panel.title")} description={t("panel.context", { page: pageLabel })} onClose={onClose}>
      <div className="assistant-body">
        <div className="assistant-messages" ref={listRef} aria-live="polite" aria-label={t("panel.conversation")}>
          {messages.length === 0 ? (
            <div className="assistant-intro">
              <p>{t("panel.greeting")}</p>
              <span className="muted">{t("panel.examplesLabel")}</span>
              <div className="assistant-examples">
                {EXAMPLES.map((key) => (
                  <button key={key} type="button" className="button-secondary assistant-example" onClick={() => void ask(t(`panel.examples.${key}`))}>
                    {t(`panel.examples.${key}`)}
                  </button>
                ))}
              </div>
              <p className="muted assistant-small">{t("panel.noHistory")}</p>
            </div>
          ) : null}
          {messages.map((message) =>
            message.role === "user" ? (
              <div key={message.key} className="assistant-message assistant-message-user">
                <span className="assistant-message-role">{t("panel.you")}</span>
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
          {pending ? (
            <div className="assistant-message assistant-message-bot" role="status">
              <span className="muted">{t("panel.sending")}</span>
              <button type="button" className="button-ghost" onClick={() => controllerRef.current?.abort()}>{t("panel.cancel")}</button>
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
              placeholder={t("panel.placeholder")}
              aria-describedby={hintId}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onInputKeyDown}
              autoFocus
            />
            <span id={hintId} className="field-help">{t("panel.sendHint")} {t("panel.privacyHint")}</span>
          </label>
          <div className="assistant-form-actions">
            <span className="muted assistant-small">{t("panel.footer")}</span>
            <button type="submit" className="button-primary" disabled={pending || !draft.trim()}>{t("panel.send")}</button>
          </div>
        </form>
      </div>
    </Modal>
  );
}
