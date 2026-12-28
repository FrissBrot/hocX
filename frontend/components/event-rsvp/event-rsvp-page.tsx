"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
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
      <p className="field-help">{t("privacy")}</p>
      <p className="event-rsvp-powered">{t("poweredBy")}</p>
    </footer>
  );

  if (state.kind !== "ready") {
    return (
      <main className="login-frame event-rsvp-frame">
        <section className="login-panel event-rsvp-panel">
          <div className="login-heading"><h1>{t("title")}</h1></div>
          {state.kind === "loading" ? <p className="muted">{t("loading")}</p> : null}
          {state.kind === "invalid" ? (
            <div className="event-rsvp-invalid" role="alert">
              <p className="login-status">{t("invalid")}</p>
              <p className="muted">{t("invalidHint")}</p>
            </div>
          ) : null}
          {state.kind === "error" ? <p className="login-status" role="alert">{t("failed")}</p> : null}
          {state.kind === "limited" ? <p className="login-status" role="alert">{t("rateLimited")}</p> : null}
        </section>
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
  const choosing = open && (view.rsvp === null || editing);

  return (
    <main className="login-frame event-rsvp-frame">
      <section className="login-panel event-rsvp-panel">
        <div className="login-heading">
          <p className="event-rsvp-eyebrow">{view.tenant_name}</p>
          <h1>{view.first_name ? t("greeting", { name: view.first_name }) : t("greetingNeutral")}</h1>
        </div>

        <div className="event-rsvp-card">
          <strong className="event-rsvp-title">{view.title}</strong>
          <span>{dateLabel}{timeLabel ? ` · ${timeLabel}` : ""}</span>
          {view.location ? <span className="muted">{view.location}</span> : null}
          {open && view.deadline_at ? <span className="muted">{t("deadline", { at: formatDateTime(view.deadline_at, locale) })}</span> : null}
        </div>

        {!open ? (
          <StatusBanner
            tone={view.state === "cancelled" ? "warning" : "info"}
            message={view.state === "deadline"
              ? t("state.deadline", { at: view.deadline_at ? formatDateTime(view.deadline_at, locale) : "" })
              : t(`state.${view.state}`)}
          />
        ) : null}

        {view.rsvp !== null && !choosing ? (
          <div className="event-rsvp-answer" role="status">
            <Badge variant={view.rsvp === "accepted" ? "success" : "warning"} dot>{answerText}</Badge>
            {view.rsvp === "declined" && view.reason_category && view.reason_category !== "none" ? (
              <span className="muted">{t(`reasons.${view.reason_category}`)}</span>
            ) : null}
            {open ? (
              <button type="button" className="button-ghost" onClick={() => { setEditing(true); setChoice(null); }}>
                {t("change")}
              </button>
            ) : null}
          </div>
        ) : null}

        {choosing ? (
          <div className="event-rsvp-choose">
            <p className="event-rsvp-question">{t("question")}</p>
            <div className="event-rsvp-buttons" role="group" aria-label={t("question")}>
              <button
                type="button"
                className={choice === "accepted" ? "button-primary" : "button-secondary"}
                aria-pressed={choice === "accepted"}
                disabled={busy}
                onClick={() => setChoice("accepted")}
              >
                {t("accept")}
              </button>
              <button
                type="button"
                className={choice === "declined" ? "button-primary" : "button-secondary"}
                aria-pressed={choice === "declined"}
                disabled={busy}
                onClick={() => setChoice("declined")}
              >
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
            {choice ? (
              <div className="event-rsvp-confirm">
                <span className="field-help">{t("confirmHint")}</span>
                <div className="event-rsvp-confirm-actions">
                  {view.rsvp !== null ? (
                    <button type="button" className="button-ghost" disabled={busy} onClick={() => { setEditing(false); setChoice(null); }}>
                      {t("cancel")}
                    </button>
                  ) : null}
                  <button type="button" className="button-primary" disabled={busy} onClick={() => void submit()}>
                    {choice === "accepted" ? t("confirmAccept") : t("confirmDecline")}
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        ) : null}

        {footer}
      </section>
    </main>
  );
}
