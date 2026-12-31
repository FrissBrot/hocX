"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { LoadState } from "@/components/ui/load-state";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateTime } from "@/lib/utils/format";

import type { PartnerNote, PartnerSummary } from "./partner-types";
import { PartnerCard, useMoney, usePartnerError } from "./partner-ui";

type Invoices = NonNullable<PartnerSummary["finance"]>["invoices"];
type Entry = { key: string; at: string; kind: "note" | "invoice"; text: string; detail?: string | null; author?: string | null; note?: PartnerNote };
type Filter = "all" | "notes" | "events";

/** Verlauf aus Notizen (Datum, Text, Verfasser) und Ereignissen (ausgestellte Rechnungen, nur mit
 * Finanzrecht), neuste zuerst. */
function useEntries(notes: PartnerNote[] | null, invoices: Invoices | null): Entry[] {
  const t = useTranslations("partners");
  const money = useMoney();
  return [
    ...(notes ?? []).map((note) => ({ key: `n-${note.id}`, at: note.created_at, kind: "note" as const, text: note.body, author: note.author, note })),
    ...(invoices ?? []).filter((inv) => inv.issue_date && inv.status !== "draft").map((inv) => ({
      key: `i-${inv.id}`, at: inv.issue_date as string, kind: "invoice" as const, text: t("history.invoiceIssued", { number: inv.number ?? "" }),
      detail: money(inv.total_rappen, inv.currency),
    })),
  ].sort((a, b) => b.at.localeCompare(a.at));
}

function EntryList({ entries, canWrite, onDelete }: { entries: Entry[]; canWrite: boolean; onDelete?: (note: PartnerNote) => void }) {
  const t = useTranslations("partners");
  return (
    <ol className="partner-timeline">
      {entries.map((entry) => (
        <li key={entry.key} className={`partner-timeline-item partner-timeline-${entry.kind}`} data-testid="partner-history-entry">
          {entry.kind === "note" && entry.author ? <span className="partner-name-sub">{t("history.noteBy", { name: entry.author })}</span> : null}
          <span className="partner-note">{entry.text}</span>
          {entry.detail ? <span className="muted num">{entry.detail}</span> : null}
          <span className="partner-row-main muted">
            <span className="num">{entry.kind === "note" ? formatDateTime(entry.at) : formatDate(entry.at)}</span>
            {entry.kind === "note" && entry.note?.own && canWrite && onDelete ? (
              <button type="button" className="button-ghost" onClick={() => onDelete(entry.note!)}>{t("history.delete")}</button>
            ) : null}
          </span>
        </li>
      ))}
    </ol>
  );
}

function HistoryIcon() {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M4 12a8 8 0 108-8 8 8 0 00-6.3 3.1M4 4v3.5h3.5M12 8v4l3 2" />
    </svg>
  );
}

/** Karte «Zuletzt» der Übersicht (Mockup Nr. 71): die zwei neusten Einträge, Link in den Reiter «Verlauf». */
export function PartnerRecentCard({ notes, invoices, onOpenHistory }: { notes: PartnerNote[] | null; invoices: Invoices | null; onOpenHistory: () => void }) {
  const t = useTranslations("partners");
  const entries = useEntries(notes, invoices).slice(0, 2);
  if (entries.length === 0) return null;
  return (
    <PartnerCard
      id="partner-recent"
      icon={<HistoryIcon />}
      title={t("history.recentTitle")}
      testId="partner-recent"
      actions={<button type="button" className="button-ghost" onClick={onOpenHistory}>{t("history.title")}</button>}
    >
      <EntryList entries={entries} canWrite={false} />
    </PartnerCard>
  );
}

/** Reiter «Verlauf» der Kundenakte (Mockup Nr. 71): Notiz oben erfassen, Ansicht Alles/Notizen/Ereignisse,
 * Einträge neuste zuerst. Notizen gehen nie an den Assistenten oder die Claude-Verbindung. */
export function PartnerHistoryPanel({ partnerId, notes, failed, onReload, onNotesChange, canWrite, invoices }: {
  partnerId: string;
  notes: PartnerNote[] | null;
  failed: boolean;
  onReload: () => void;
  onNotesChange: (notes: PartnerNote[]) => void;
  canWrite: boolean;
  invoices: Invoices | null;
}) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const confirm = useConfirm();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState<Filter>("all");
  const path = `/api/partners/${encodeURIComponent(partnerId)}/notes`;

  async function add() {
    if (!text.trim()) return;
    setBusy(true);
    try {
      const note = await browserApiFetch<PartnerNote>(path, { method: "POST", body: JSON.stringify({ body: text.trim() }) });
      onNotesChange([note, ...(notes ?? [])]);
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
      onNotesChange((notes ?? []).filter((n) => n.id !== note.id));
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  const entries = useEntries(notes, invoices).filter((entry) =>
    filter === "all" || (filter === "notes" ? entry.kind === "note" : entry.kind !== "note"));

  return (
    <section className="partner-tab-panel" data-testid="partner-history" aria-labelledby="partner-history-title">
      <h2 id="partner-history-title" className="visually-hidden">{t("history.title")}</h2>
      {canWrite ? (
        <form className="pp-form card section-card" onSubmit={(e) => { e.preventDefault(); void add(); }}>
          <label className="field-stack">
            <span className="field-label">{t("history.newNote")}</span>
            <textarea value={text} maxLength={4000} placeholder={t("history.placeholder")} onChange={(e) => setText(e.target.value)} />
          </label>
          <div className="pp-form-actions">
            <button type="submit" className="button-secondary" disabled={busy || !text.trim()} data-testid="partner-note-add">{t("history.addNote")}</button>
          </div>
        </form>
      ) : null}
      <SegmentedControl<Filter>
        options={[{ value: "all", label: t("history.filterAll") }, { value: "notes", label: t("history.filterNotes") }, { value: "events", label: t("history.filterEvents") }]}
        value={filter}
        onChange={setFilter}
        aria-label={t("history.filterLabel")}
      />
      {notes === null || failed ? <LoadState failed={failed} onRetry={onReload} /> : entries.length === 0 ? (
        <p className="muted">{t("history.empty")}</p>
      ) : (
        <EntryList entries={entries} canWrite={canWrite} onDelete={(note) => void remove(note)} />
      )}
      <p className="field-help">{t("history.noteHelp")}</p>
    </section>
  );
}
