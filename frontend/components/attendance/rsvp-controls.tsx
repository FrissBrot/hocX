"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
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
};

/** «Ich komme» / «Ich komme nicht» (Konzept 6.5): nach der Antwort Status mit «Ändern». Beim
 * Abmelden fragt ein Dialog nach dem Grund (Kategorie, freiwillige Notiz ohne Gesundheitsdetails). */
export function RsvpControls({ rsvp, rsvpLate = false, canRespond, deadlineAt = null, onSubmit, onBehalfOf }: Props) {
  const t = useTranslations("events.attendance.rsvp");
  const locale = useLocale();
  const [editing, setEditing] = useState(false);
  const [declineOpen, setDeclineOpen] = useState(false);
  const [category, setCategory] = useState<ReasonCategory>("none");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(payload: RsvpPayload) {
    setBusy(true);
    try {
      await onSubmit(payload);
      setEditing(false);
      setDeclineOpen(false);
      setNote("");
      setCategory("none");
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
      ) : (
        <span className="muted">{t("closed")}</span>
      )}
      {canRespond && deadlineAt && !answered ? (
        <span className="field-help">{t("deadline", { at: formatDateTime(deadlineAt, locale) })}</span>
      ) : null}
      <Modal open={declineOpen} onClose={() => setDeclineOpen(false)} title={onBehalfOf ? t("declineTitleFor", { name: onBehalfOf }) : t("declineTitle")}>
        <div className="grid">
          <label className="field-stack">
            <span className="field-label">{t("reasonLabel")}</span>
            <Select value={category} onChange={(event) => setCategory(event.target.value as ReasonCategory)}>
              {REASON_CATEGORIES.map((value) => (
                <option key={value} value={value}>{t(`reasons.${value}`)}</option>
              ))}
            </Select>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("noteLabel")}</span>
            <textarea value={note} maxLength={500} onChange={(event) => setNote(event.target.value)} />
            <span className="field-help">{t("noteHelp")}</span>
          </label>
          <p className="field-help">{t("visibility")}</p>
        </div>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setDeclineOpen(false)}>{t("cancel")}</button>
          <button
            type="button"
            className="button-primary"
            disabled={busy}
            onClick={() => void submit({ rsvp: "declined", reason_category: category, reason_note: note.trim() || null })}
          >
            {t("confirmDecline")}
          </button>
        </div>
      </Modal>
    </div>
  );
}
