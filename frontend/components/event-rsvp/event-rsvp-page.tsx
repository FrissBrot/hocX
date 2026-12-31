"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionIcon, type ActionIconKey } from "@/components/ui/action-icons";
import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import { REASON_CATEGORIES, type ReasonCategory, type Rsvp } from "@/lib/attendance/api";
import { formatDateTime, formatWeekdayDate } from "@/lib/utils/format";
import { formatTimeValue } from "@/lib/utils/time";

const STORAGE_KEY = "hocx-event-rsvp";

export type EventRsvpView = {
  tenant_name: string;
  first_name: string | null;
  title: string;
  event_date: string;
  event_end_date: string | null;
  start_time: string | null;
  end_time: string | null;
  location: string | null;
  state: "open" | "cancelled" | "started" | "deadline" | "closed";
  deadline_at: string | null;
  rsvp: Rsvp | null;
  rsvp_late: boolean;
  reason_category: ReasonCategory | null;
};

type Link = { token: string; answer: Rsvp | null };

/**
 * Token und vorgewählte Antwort aus dem Fragment (#token=…&answer=yes|no) lesen und sofort aus
 * Adresszeile und Verlauf entfernen. Danach hält nur der Speicher dieses Tabs (sessionStorage) den
 * Link: nach dem Neuladen geht es weiter, in einem neuen Tab nicht (wie «Meine Abgabe»).
 */
export function takeLink(): Link {
  const hash = window.location.hash.slice(1);
  let token = "";
  let answer: Rsvp | null = null;
  if (hash) {
    const params = new URLSearchParams(hash);
    token = params.get("token") ?? (hash.includes("=") ? "" : hash);
    const raw = params.get("answer");
    answer = raw === "yes" ? "accepted" : raw === "no" ? "declined" : null;
    window.history.replaceState(null, "", window.location.pathname);
    try {
      if (token) window.sessionStorage.setItem(STORAGE_KEY, token);
    } catch {
      // ohne sessionStorage gilt der Link nur bis zum Neuladen
    }
  }
  if (!token) {
    try {
      token = window.sessionStorage.getItem(STORAGE_KEY) ?? "";
    } catch {
      token = "";
    }
  }
  return { token, answer };
}

/** Ungültiger Link: auch aus dem Speicher des Tabs entfernen (Security-Review D1). */
function forgetLink() {
  try {
    window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // ohne sessionStorage nichts zu tun
  }
}

type State = { kind: "loading" } | { kind: "invalid" } | { kind: "error" } | { kind: "limited" } | { kind: "ready"; view: EventRsvpView };

/**
 * «An- oder abmelden» (1.19 D1): persönlicher Link aus Erinnerung bzw. Einladung, ohne Login und ohne
 * App-Navigation. Öffnen ändert nichts; «Ich komme» / «Ich komme nicht» wählt die Antwort, erst
 * «… bestätigen» schreibt sie (Mail-Scanner öffnen Links). Grund nur aus der Auswahl, keine Notiz (R2).
 */
export function EventRsvpPage() {
  const t = useTranslations("eventRsvp");
  const locale = useLocale();
  const showToast = useToast();
  const reasonId = useId();
  const linkRef = useRef<Link | null>(null);
  const [token, setToken] = useState("");
  const [state, setState] = useState<State>({ kind: "loading" });
  const [choice, setChoice] = useState<Rsvp | null>(null);
  const [reason, setReason] = useState<ReasonCategory>("none");
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    linkRef.current ??= takeLink();
    const { token: current, answer } = linkRef.current;
    setToken(current);
    if (!current) {
      forgetLink();
      setState({ kind: "invalid" });
      return;
    }
    let cancelled = false;
    browserApiFetch<EventRsvpView>("/api/public/event-rsvp/view", { method: "POST", body: JSON.stringify({ token: current }) })
      .then((view) => {
        if (cancelled) return;
        setState({ kind: "ready", view });
        // Vorgewählt aus der Mail: nur anzeigen, die Person bestätigt selbst
        if (answer && view.state === "open" && answer !== view.rsvp) {
          setChoice(answer);
          setEditing(true);
        }
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        if (apiErrorCode(error) === "link_invalid") {
          forgetLink();
          setState({ kind: "invalid" });
        } else if (apiErrorCode(error) === "rate_limited") setState({ kind: "limited" });
        else setState({ kind: "error" });
      });
    return () => { cancelled = true; };
    // Nur einmal beim Öffnen laden (der Link steht in linkRef); t/showToast lösen keinen neuen Abruf aus
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function submit() {
    if (!choice) return;
    setBusy(true);
    try {
      const view = await browserApiFetch<EventRsvpView>("/api/public/event-rsvp/answer", {
        method: "POST",
        body: JSON.stringify({ token, rsvp: choice, ...(choice === "declined" ? { reason_category: reason } : {}) }),
      });
      setState({ kind: "ready", view });
      setEditing(false);
      setChoice(null);
      showToast(t("saved"), "success");
    } catch (error) {
      const code = apiErrorCode(error);
      if (code === "link_invalid") {
        forgetLink();
        setState({ kind: "invalid" });
      }
      else if (code === "rate_limited") showToast(t("rateLimited"), "error");
      else if (code?.startsWith("rsvp_")) {
        // Zustand hat sich geändert (abgesagt, Frist vorbei …): neu laden zeigt den Grund
        const view = await browserApiFetch<EventRsvpView>("/api/public/event-rsvp/view", { method: "POST", body: JSON.stringify({ token }) }).catch(() => null);
        if (view) setState({ kind: "ready", view });
        setEditing(false);
      } else showToast(t("failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  const footer = (
    <footer className="event-rsvp-footer">
      <p>{t("privacy")}</p>
      <p>{t("poweredBy")}</p>
    </footer>
  );

  if (state.kind !== "ready") {
    return (
      <main className="login-frame event-rsvp-frame">
        <section className="login-panel event-rsvp-panel" aria-busy={state.kind === "loading" || undefined}>
          <div className="event-rsvp-heading"><h1>{t("title")}</h1></div>
          {state.kind === "loading" ? (
            <div className="event-rsvp-loading">
              <div className="event-rsvp-card" aria-hidden="true">
                <span className="skeleton skeleton-line event-rsvp-skeleton-title" />
                <span className="skeleton skeleton-line event-rsvp-skeleton-short" />
                <span className="skeleton skeleton-line event-rsvp-skeleton-short" />
              </div>
              <p className="muted event-rsvp-small">{t("loading")}</p>
            </div>
          ) : null}
          {state.kind === "invalid" ? <ResultBlock tone="neutral" icon="link" title={t("invalid")} text={t("invalidHint")} alert /> : null}
          {state.kind === "error" ? <ResultBlock tone="danger" icon="close" title={t("failed")} alert /> : null}
          {state.kind === "limited" ? <ResultBlock tone="warning" icon="postpone" title={t("rateLimitedTitle")} text={t("rateLimitedHint")} alert /> : null}
        </section>
        {footer}
      </main>
    );
  }

  const view = state.view;
  const open = view.state === "open";
  const startLabel = view.start_time ? formatTimeValue(view.start_time) : "";
  const timeLabel = view.start_time && view.end_time ? t("timeRange", { start: startLabel, end: formatTimeValue(view.end_time) }) : startLabel;
  const dateLabel = view.event_end_date && view.event_end_date !== view.event_date
    ? `${formatWeekdayDate(view.event_date, locale)} – ${formatWeekdayDate(view.event_end_date, locale)}`
    : formatWeekdayDate(view.event_date, locale);
  const answerText = view.rsvp === "accepted" ? t("accepted") : view.rsvp_late ? t("declinedLate") : t("declined");
  const reasonText = view.rsvp === "declined" && view.reason_category && view.reason_category !== "none"
    ? t("reasonShown", { reason: t(`reasons.${view.reason_category}`) })
    : undefined;
  const choosing = open && (view.rsvp === null || editing);
  const deadlineAt = view.deadline_at ? formatDateTime(view.deadline_at, locale) : "";

  return (
    <main className="login-frame event-rsvp-frame">
      <div className="event-rsvp-brand">
        <span className="event-rsvp-avatar" aria-hidden="true">{initialsOf(view.tenant_name)}</span>
        <strong>{view.tenant_name}</strong>
      </div>
      <section className="login-panel event-rsvp-panel">
        <div className="event-rsvp-heading">
          <h1>{t("title")}</h1>
          <p className="muted">{view.first_name ? t("greeting", { name: view.first_name }) : t("greetingNeutral")}</p>
        </div>

        <div className="event-rsvp-card">
          <strong className="event-rsvp-title">{view.title}</strong>
          <span className="event-rsvp-meta"><ActionIcon name="calendar" />{dateLabel}</span>
          {timeLabel ? <span className="event-rsvp-meta">{timeLabel}</span> : null}
          {view.location ? <span className="event-rsvp-meta">{view.location}</span> : null}
        </div>
        {choosing && deadlineAt ? <p className="muted event-rsvp-small">{t("deadline", { at: deadlineAt })}</p> : null}

        {!open ? (
          view.state === "cancelled" ? (
            <ResultBlock tone="danger" icon="close" title={t("state.cancelled")} text={t("state.cancelledHint")} />
          ) : (
            <ResultBlock
              tone="neutral"
              icon="lock"
              title={t("state.closedTitle")}
              text={view.state === "deadline"
                ? t("state.deadline", { at: deadlineAt })
                : t(`state.${view.state}`)}
            />
          )
        ) : null}
        {!open && view.rsvp !== null ? <p className="muted event-rsvp-small" role="status">{answerText}{reasonText ? ` · ${reasonText}` : ""}</p> : null}

        {open && view.rsvp !== null && !choosing ? (
          <ResultBlock
            tone={view.rsvp === "accepted" ? "success" : "neutral"}
            icon={view.rsvp === "accepted" ? "check" : "close"}
            title={answerText}
            text={reasonText}
            status
            action={(
              <button type="button" className="button-secondary" onClick={() => { setEditing(true); setChoice(null); }}>
                {t("change")}
              </button>
            )}
          />
        ) : null}

        {choosing ? (
          <div className="event-rsvp-choose">
            <h2 className="event-rsvp-question">{t("question")}</h2>
            <div className="event-rsvp-buttons" role="group" aria-label={t("question")}>
              <button
                type="button"
                className={choice === "accepted" ? "button-primary" : "button-secondary"}
                aria-pressed={choice === "accepted"}
                disabled={busy}
                onClick={() => setChoice("accepted")}
              >
                <ActionIcon name="check" />
                {t("accept")}
              </button>
              <button
                type="button"
                className={choice === "declined" ? "button-primary" : "button-secondary"}
                aria-pressed={choice === "declined"}
                disabled={busy}
                onClick={() => setChoice("declined")}
              >
                <ActionIcon name="close" />
                {t("decline")}
              </button>
            </div>
            {choice === "declined" ? (
              <label className="field-stack" htmlFor={reasonId}>
                <span className="field-label">{t("reasonLabel")}</span>
                <Select id={reasonId} value={reason} disabled={busy} onChange={(event) => setReason(event.target.value as ReasonCategory)}>
                  {REASON_CATEGORIES.map((category) => (
                    <option key={category} value={category}>{t(`reasons.${category}`)}</option>
                  ))}
                </Select>
              </label>
            ) : null}
            <p className="field-help event-rsvp-note">{t("confirmHint")}</p>
            {choice ? (
              <div className="event-rsvp-confirm-actions">
                {view.rsvp !== null ? (
                  <button type="button" className="button-ghost" disabled={busy} onClick={() => { setEditing(false); setChoice(null); }}>
                    {t("cancel")}
                  </button>
                ) : null}
                <button type="button" className="button-primary" disabled={busy} onClick={() => void submit()}>
                  <ActionIcon name="check" />
                  {choice === "accepted" ? t("confirmAccept") : t("confirmDecline")}
                </button>
              </div>
            ) : null}
          </div>
        ) : null}
      </section>
      {footer}
    </main>
  );
}

function initialsOf(name: string): string {
  return name.trim().split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]?.toUpperCase() ?? "").join("");
}

/** Ergebnis bzw. Zustand: Symbol im getönten Kreis, Titel, ein Satz, optional eine Aktion (Mockup Nr. 97). */
function ResultBlock({ tone, icon, title, text, action, alert, status }: {
  tone: "success" | "neutral" | "danger" | "warning";
  icon: ActionIconKey;
  title: string;
  text?: string;
  action?: React.ReactNode;
  alert?: boolean;
  status?: boolean;
}) {
  return (
    <div className="event-rsvp-result" role={alert ? "alert" : status ? "status" : undefined}>
      <span className={`event-rsvp-result-icon event-rsvp-result-icon-${tone}`} aria-hidden="true"><ActionIcon name={icon} width={22} height={22} /></span>
      <h2 className="event-rsvp-result-title">{title}</h2>
      {text ? <p className="muted">{text}</p> : null}
      {action}
    </div>
  );
}
