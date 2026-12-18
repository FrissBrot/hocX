"use client";

import { useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { REASON_CATEGORIES, type ReasonCategory, type Rsvp, type RsvpPayload } from "@/lib/attendance/api";
import { formatDateTime } from "@/lib/utils/format";

type Props = {
  rsvp: Rsvp | null;
  rsvpLate?: boolean;
  canRespond: boolean;
  deadlineAt?: string | null;
  /** Speichert die Rückmeldung; wirft bei Fehler (Aufrufer zeigt den Toast). */
  onSubmit: (payload: RsvpPayload) => Promise<void>;
  /** Stellvertretend für eine andere Person (Texte «zusagen»/«abmelden» statt «Ich komme»). */
  onBehalfOf?: string;
  /** Anmeldeschluss, wenn die Rückmeldung deswegen gesperrt ist (Design 1.18): zeigt statt des
   * neutralen «geschlossen» die Zeile «Rückmeldung nicht mehr möglich · Anmeldeschluss war …». */
  closedDeadlineAt?: string | null;
  /** Ansprechperson(en) des Termins für «Fragen an …» nach dem Anmeldeschluss (Design 1.18). */
  contact?: string | null;
};

/** «Ich komme» / «Ich komme nicht» (Konzept 6.5): nach der Antwort Status mit «Ändern». Beim
 * Abmelden fragt ein Dialog nach dem Grund (Kategorie, freiwillige Notiz ohne Gesundheitsdetails). */
export function RsvpControls({ rsvp, rsvpLate = false, canRespond, deadlineAt = null, onSubmit, onBehalfOf, closedDeadlineAt = null, contact = null }: Props) {
  const t = useTranslations("events.attendance.rsvp");
  const locale = useLocale();
  const [editing, setEditing] = useState(false);
  const [declineOpen, setDeclineOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(payload: RsvpPayload) {
    setBusy(true);
    try {
      await onSubmit(payload);
      setEditing(false);
      setDeclineOpen(false);
    } catch {
      // Toast zeigt der Aufrufer
    } finally {
      setBusy(false);
    }
  }

  const answered = rsvp !== null && !editing;
  return (
    <div className="attendance-rsvp">
      {answered ? (
        <div className="u-flex u-wrap u-gap-2 u-center">
          <Badge variant={rsvp === "accepted" ? "success" : "warning"} dot>
            {rsvp === "accepted" ? t("accepted") : rsvpLate ? t("declinedLate") : t("declined")}
          </Badge>
          {canRespond ? (
            <button type="button" className="button-ghost" onClick={() => setEditing(true)}>
              {t("change")}
            </button>
          ) : null}
        </div>
      ) : canRespond ? (
        <div className="attendance-rsvp-buttons">
          <button type="button" className="button-secondary" disabled={busy} onClick={() => void submit({ rsvp: "accepted" })}>
            {onBehalfOf ? t("acceptFor", { name: onBehalfOf }) : t("accept")}
          </button>
          <button type="button" className="button-secondary" disabled={busy} onClick={() => setDeclineOpen(true)}>
            {onBehalfOf ? t("declineFor", { name: onBehalfOf }) : t("decline")}
          </button>
          {rsvp !== null ? (
            <button type="button" className="button-ghost" disabled={busy} onClick={() => void submit({ rsvp: null })}>
              {t("reset")}
            </button>
          ) : null}
        </div>
      ) : closedDeadlineAt ? (
        <p className="attendance-rsvp-closed">
          <ActionIcon name="lock" className="attendance-rsvp-closed-icon" width={16} height={16} />
          <span>
            {contact
              ? t("closedDeadlineContact", { at: formatDateTime(closedDeadlineAt, locale), name: contact })
              : t("closedDeadline", { at: formatDateTime(closedDeadlineAt, locale) })}
          </span>
        </p>
      ) : (
        <span className="muted">{t("closed")}</span>
      )}
      {canRespond && deadlineAt && !answered ? (
        <span className="field-help">{t("deadline", { at: formatDateTime(deadlineAt, locale) })}</span>
      ) : null}
      <DeclineDialog
        open={declineOpen}
        onClose={() => setDeclineOpen(false)}
        title={onBehalfOf ? t("declineTitleFor", { name: onBehalfOf }) : t("declineTitle")}
        busy={busy}
        forOther={!!onBehalfOf}
        onConfirm={(category, note) => submit({ rsvp: "declined", reason_category: category, reason_note: note })}
      />
    </div>
  );
}

/** Abmelden mit Grund (Konzept 6.5, Design «Termin-Dialog»): Grund als Knöpfe, freiwillige Notiz ohne
 * Gesundheitsdetails, Hinweis zur Sichtbarkeit. Für die eigene Rückmeldung und stellvertretend. */
export function DeclineDialog({ open, onClose, title, description, busy = false, forOther = false, onConfirm }: {
  open: boolean;
  onClose: () => void;
  title: string;
  /** z. B. «Gesamtprobe · So 20.12. 19:00» */
  description?: string;
  busy?: boolean;
  /** Stellvertretend: Sichtbarkeitshinweis spricht von «der Person» statt «du» */
  forOther?: boolean;
  onConfirm: (category: ReasonCategory, note: string | null) => void | Promise<void>;
}) {
  const t = useTranslations("events.attendance.rsvp");
  const [category, setCategory] = useState<ReasonCategory>("none");
  const [note, setNote] = useState("");
  const reasonLabelId = useId();
  // Bei jedem Öffnen frisch
  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setCategory("none");
      setNote("");
    }
  }
  return (
    <Modal open={open} onClose={onClose} title={title} description={description}>
      <div className="grid">
        <div className="field-stack">
          <span className="field-label" id={reasonLabelId}>{t("reasonLabel")}</span>
          <div className="attendance-reason-buttons" role="group" aria-labelledby={reasonLabelId}>
            {REASON_CATEGORIES.map((value) => (
              <button
                key={value}
                type="button"
                className={`button-pill${category === value ? " button-pill-active" : ""}`}
                aria-pressed={category === value}
                onClick={() => setCategory(value)}
              >
                {t(`reasons.${value}`)}
              </button>
            ))}
          </div>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("noteLabel")}</span>
          <textarea value={note} maxLength={500} onChange={(event) => setNote(event.target.value)} />
          <span className="field-help">{t("noteHelp")}</span>
        </label>
        <p className="field-help">{forOther ? t("visibilityFor") : t("visibility")}</p>
      </div>
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onClose}>{t("cancel")}</button>
        <button type="button" className="button-primary" disabled={busy} onClick={() => void onConfirm(category, note.trim() || null)}>
          {t("confirmDecline")}
        </button>
      </div>
    </Modal>
  );
}
