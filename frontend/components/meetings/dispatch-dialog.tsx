"use client";

// Einladung und Protokoll versenden (1.19, Roadmap D3; Brief 99). Modal L mit Reitern «Nachricht»,
// «Empfänger», «Vorschau» (feste Höhe). Empfänger bestimmt der Server (Einladungskreis bzw. Leser des
// Protokolls); hier nur abwählen. Vertraulich: Hinweis, kein PDF/keine Traktanden. Test an mich,
// Verlauf mit «nochmals» für Fehlgeschlagene. Kein automatischer Versand (R11).
import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";

export type DispatchKind = "invitation" | "protocol";

type Recipient = { id: string; name: string; reason: string | null };
type HistoryRow = { id: string; created_at: string; recipient_count: number; sent: number; failed: number; queued: number; skipped: number; pdf: boolean };
export type DispatchPreview = {
  kind: DispatchKind;
  title: string;
  event_date: string | null;
  confidential: boolean;
  draft: boolean;
  recipients: Recipient[];
  agenda: string[];
  pdf_available: boolean;
  pdf_reason: string | null;
  rsvp_available: boolean;
  default_subject: string;
  email_enabled: boolean;
  history: HistoryRow[];
};

export const DISPATCH_BODY_MAX = 4000;

/** Empfänger, die beim Senden etwas bekommen (Mail oder nur in hocX), ohne Abgewählte. */
export function sendableRecipients(recipients: Recipient[], excluded: Set<string>): Recipient[] {
  return recipients.filter((recipient) => !excluded.has(recipient.id) && (recipient.reason === null || recipient.reason === "mail_off"));
}

/** Body für POST …/dispatch/send (nur erlaubte Optionen je Art). */
export function dispatchPayload(kind: DispatchKind, state: { subject: string; body: string; agenda: boolean; ics: boolean; rsvp?: boolean; pdf: boolean; excluded: Set<string> }, test = false) {
  const options = kind === "invitation" ? { agenda: state.agenda, ics: state.ics, rsvp: state.rsvp ?? false } : { pdf: state.pdf };
  return { subject: state.subject.trim(), body: state.body, options, excluded: [...state.excluded], test };
}

export function DispatchDialog({ kind, targetId, open, onClose }: { kind: DispatchKind; targetId: string; open: boolean; onClose: () => void }) {
  const t = useTranslations("meetingDispatch");
  const locale = useLocale();
  const showToast = useToast();
  const base = kind === "invitation" ? `/api/events/${targetId}/dispatch` : `/api/protocols/${targetId}/dispatch`;
  const [preview, setPreview] = useState<DispatchPreview | null>(null);
  const [failed, setFailed] = useState(false);
  const [tab, setTab] = useState("message");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [agenda, setAgenda] = useState(true);
  const [ics, setIcs] = useState(true);
  const [rsvp, setRsvp] = useState(true);
  const [pdf, setPdf] = useState(true);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const value = await browserApiFetch<DispatchPreview>(`${base}/preview`);
      setPreview(value);
      setSubject(value.default_subject);
      setPdf(value.pdf_available);
      setAgenda(value.agenda.length > 0);
      setRsvp(value.rsvp_available);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, [base]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const sendable = useMemo(() => (preview ? sendableRecipients(preview.recipients, excluded) : []), [preview, excluded]);

  async function send(test: boolean) {
    if (!preview || busy) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<{ recipient_count: number }>(`${base}/send`, {
        method: "POST",
        body: JSON.stringify(dispatchPayload(kind, { subject, body, agenda, ics, rsvp, pdf, excluded }, test)),
      });
      showToast(test ? t("testSent") : t("sent", { count: result.recipient_count }), "success");
      if (test) await load();
      else onClose();
    } catch (error) {
      const code = (error as { detail?: { code?: string } })?.detail?.code;
      showToast(code === "dispatch_test_limit" ? t("testLimit") : t("sendFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function retry(id: string) {
    setBusy(true);
    try {
      const result = await browserApiFetch<{ recipient_count: number }>(`/api/dispatches/${id}/retry`, { method: "POST" });
      showToast(t("retried", { count: result.recipient_count }), "success");
      await load();
    } catch {
      showToast(t("sendFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function toggle(id: string) {
    setExcluded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const title = kind === "invitation" ? t("titleInvitation") : t("titleProtocol");
  const footer = (
    <div className="modal-footer-actions">
      <button type="button" className="button-secondary" disabled={!preview || busy || !subject.trim()} onClick={() => void send(true)}>
        {t("testButton")}
      </button>
      <button type="button" className="button-ghost" onClick={onClose}>{t("cancel")}</button>
      <button type="button" className="button-primary" disabled={!preview || busy || !subject.trim() || sendable.length === 0} onClick={() => void send(false)}>
        {t("sendButton", { count: sendable.length })}
      </button>
    </div>
  );

  const message = preview ? (
    <div className="grid dispatch-pane">
      {!preview.email_enabled ? <StatusBanner tone="info" message={t("emailOff")} /> : null}
      {preview.confidential ? <StatusBanner tone="warning" message={t("confidential")} /> : null}
      {preview.draft ? <StatusBanner tone="warning" message={t("draft")} /> : null}
      <label className="field-stack">
        <span className="field-label">{t("subject")}</span>
        <input value={subject} maxLength={200} onChange={(event) => setSubject(event.target.value)} />
      </label>
      <label className="field-stack">
        <span className="field-label">{t("body")}</span>
        <textarea value={body} rows={5} maxLength={DISPATCH_BODY_MAX} onChange={(event) => setBody(event.target.value)} />
        <span className="field-help">{t("bodyHelp")}</span>
      </label>
      {kind === "invitation" ? (
        <div className="field-stack">
          <label className="checkbox-row">
            <input type="checkbox" checked={agenda} disabled={preview.confidential || preview.agenda.length === 0} onChange={(event) => setAgenda(event.target.checked)} />
            <span>{preview.agenda.length === 0 ? t("agendaNone") : t("agenda", { count: preview.agenda.length })}</span>
          </label>
          <label className="checkbox-row">
            <input type="checkbox" checked={ics} disabled={preview.confidential} onChange={(event) => setIcs(event.target.checked)} />
            <span>{t("ics")}</span>
          </label>
          <label className="checkbox-row">
            <input type="checkbox" checked={rsvp} disabled={!preview.rsvp_available} onChange={(event) => setRsvp(event.target.checked)} />
            <span>{preview.rsvp_available ? t("rsvp") : t("rsvpUnavailable")}</span>
          </label>
        </div>
      ) : (
        <div className="field-stack">
          <label className="checkbox-row">
            <input type="checkbox" checked={pdf} disabled={!preview.pdf_available || preview.draft} onChange={(event) => setPdf(event.target.checked)} />
            <span>{t("pdf")}</span>
          </label>
          <span className="field-help">{preview.pdf_available ? t("pdfHelp") : t(`pdfReason.${preview.pdf_reason ?? "no_pdf"}`)}</span>
        </div>
      )}
      {preview.history.length > 0 ? (
        <div className="field-stack">
          <span className="field-label">{t("history")}</span>
          <ul className="dispatch-history">
            {preview.history.map((row) => (
              <li key={row.id} className="dispatch-history-row">
                <span>{t("historyRow", { at: formatDateTime(row.created_at, locale), count: row.recipient_count, failed: row.failed })}</span>
                {row.failed > 0 ? (
                  <button type="button" className="button-ghost" disabled={busy} onClick={() => void retry(row.id)}>{t("retry")}</button>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  ) : null;

  const recipients = preview ? (
    <div className="grid dispatch-pane">
      <p className="field-help">{kind === "invitation" ? t("recipientsInvitation") : t("recipientsProtocol")}</p>
      {preview.recipients.length === 0 ? <p className="muted">{t("noRecipients")}</p> : null}
      <ul className="dispatch-recipients">
        {preview.recipients.map((recipient) => {
          const blocked = recipient.reason !== null && recipient.reason !== "mail_off";
          return (
            <li key={recipient.id} className="dispatch-recipient">
              <label className="checkbox-row">
                <input type="checkbox" checked={!blocked && !excluded.has(recipient.id)} disabled={blocked} onChange={() => toggle(recipient.id)} />
                <span>{recipient.name}</span>
              </label>
              {recipient.reason ? <Badge variant={blocked ? "neutral" : "warning"}>{t(`reason.${recipient.reason}`)}</Badge> : null}
            </li>
          );
        })}
      </ul>
    </div>
  ) : null;

  const previewPane = preview ? (
    <div className="grid dispatch-pane dispatch-preview">
      <p className="field-label">{subject || preview.default_subject}</p>
      {preview.confidential ? <p>{t("previewConfidential")}</p> : (
        <>
          {body ? <p className="dispatch-preview-body">{body}</p> : null}
          {kind === "invitation" && agenda && preview.agenda.length > 0 ? (
            <ol className="dispatch-preview-agenda">{preview.agenda.map((item) => <li key={item}>{item}</li>)}</ol>
          ) : null}
          {kind === "invitation" && ics ? <p className="field-help">{t("previewIcs")}</p> : null}
          {kind === "invitation" && rsvp && preview.rsvp_available ? <p className="field-help">{t("previewRsvp")}</p> : null}
          {kind === "protocol" && pdf && preview.pdf_available ? <p className="field-help">{t("previewPdf")}</p> : null}
        </>
      )}
      <p className="field-help">{t("previewLink")}</p>
    </div>
  ) : null;

  const tabs = (
    <Tabs
      activeId={tab}
      onChange={setTab}
      tabs={[
        { id: "message", label: t("tabMessage"), content: message },
        { id: "recipients", label: t("tabRecipients"), count: sendable.length, content: recipients },
        { id: "preview", label: t("tabPreview"), content: previewPane },
      ]}
    />
  );

  return (
    <Modal open={open} title={title} description={preview?.title} onClose={onClose} size="l" footer={footer}>
      {failed ? <StatusBanner tone="error" message={t("loadFailed")} /> : null}
      {preview ? (
        kind === "invitation" ? (
          <div className="dispatch-dialog" data-help-id="events.dispatch">{tabs}</div>
        ) : (
          <div className="dispatch-dialog" data-help-id="protocols.dispatch">{tabs}</div>
        )
      ) : null}
    </Modal>
  );
}
