"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { LoadState } from "@/components/ui/load-state";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateTime } from "@/lib/utils/format";

import type { PartnerNote, PartnerSummary } from "./partner-types";
import { PartnerCard, usePartnerError } from "./partner-ui";

type Entry = { key: string; at: string; kind: "note" | "invoice"; text: string; author?: string | null; note?: PartnerNote };

function HistoryIcon() {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M4 12a8 8 0 108-8 8 8 0 00-6.3 3.1M4 4v3.5h3.5M12 8v4l3 2" />
    </svg>
  );
}

/** Karte «Verlauf» der Kundenakte (Brief Nr. 71): Notizen (Datum, Text, Verfasser; «Notiz hinzufügen» oben)
 * und Ereignisse (ausgestellte Rechnungen aus der Übersicht, nur mit Finanzrecht). Notizen gehen nie an
 * den Assistenten. */
export function PartnerHistoryCard({ partnerId, canWrite, invoices }: {
  partnerId: string;
  canWrite: boolean;
  invoices: NonNullable<PartnerSummary["finance"]>["invoices"] | null;
}) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const confirm = useConfirm();
  const [notes, setNotes] = useState<PartnerNote[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const path = `/api/partners/${encodeURIComponent(partnerId)}/notes`;

  const load = useCallback(async () => {
    setFailed(false);
    try { setNotes(await browserApiFetch<PartnerNote[]>(path)); } catch { setFailed(true); }
  }, [path]);
  useEffect(() => { void load(); }, [load]);

  async function add() {
    if (!text.trim()) return;
    setBusy(true);
    try {
      const note = await browserApiFetch<PartnerNote>(path, { method: "POST", body: JSON.stringify({ body: text.trim() }) });
      setNotes((current) => [note, ...(current ?? [])]);
      setText("");
    } catch (err) {
      showToast(errorText(err), "error");
    } finally {
      setBusy(false);
    }
  }

  async function remove(note: PartnerNote) {
    if (!(await confirm({ message: t("history.deleteQuestion"), tone: "danger" }))) return;
    try {
      await browserApiFetch(`${path}/${note.id}`, { method: "DELETE" });
      setNotes((current) => (current ?? []).filter((n) => n.id !== note.id));
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  const entries: Entry[] = [
    ...(notes ?? []).map((note) => ({ key: `n-${note.id}`, at: note.created_at, kind: "note" as const, text: note.body, author: note.author, note })),
    ...(invoices ?? []).filter((inv) => inv.issue_date && inv.status !== "draft").map((inv) => ({
      key: `i-${inv.id}`, at: inv.issue_date as string, kind: "invoice" as const, text: t("history.invoiceIssued", { number: inv.number ?? "" }),
    })),
  ].sort((a, b) => b.at.localeCompare(a.at));

  return (
    <PartnerCard id="partner-history" icon={<HistoryIcon />} title={t("history.title")} testId="partner-history">
      {canWrite ? (
        <form className="pp-form" onSubmit={(e) => { e.preventDefault(); void add(); }}>
          <label className="field-stack">
            <span className="field-label">{t("history.newNote")}</span>
            <textarea value={text} maxLength={4000} onChange={(e) => setText(e.target.value)} />
            <span className="field-help">{t("history.noteHelp")}</span>
          </label>
          <div className="pp-form-actions">
            <button type="submit" className="button-secondary" disabled={busy || !text.trim()} data-testid="partner-note-add">{t("history.addNote")}</button>
          </div>
        </form>
      ) : null}
      {notes === null || failed ? <LoadState failed={failed} onRetry={() => void load()} /> : entries.length === 0 ? (
        <p className="muted">{t("history.empty")}</p>
      ) : (
        <ol className="partner-timeline">
          {entries.map((entry) => (
            <li key={entry.key} className={`partner-timeline-item partner-timeline-${entry.kind}`} data-testid="partner-history-entry">
              <span className="muted num">{entry.kind === "note" ? formatDateTime(entry.at) : formatDate(entry.at)}</span>
              <span className="partner-note">{entry.text}</span>
              {entry.kind === "note" ? (
                <span className="partner-row-main muted">
                  {entry.author ? <span>{entry.author}</span> : null}
                  {entry.note?.own && canWrite ? (
                    <button type="button" className="button-ghost" onClick={() => void remove(entry.note!)}>{t("history.delete")}</button>
                  ) : null}
                </span>
              ) : null}
            </li>
          ))}
        </ol>
      )}
    </PartnerCard>
  );
}
