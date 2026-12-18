"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch, type BrowserApiFetchInit } from "@/lib/api/client";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { formatDate, formatDateRange } from "@/lib/utils/format";
import type { EntryAssignmentRow, ParticipantSummary } from "@/types/api";

/** «Nachfolge erfassen» und «Verlauf» je Eintrag einer Profil-Liste (1.18, P10). Nachfolge schreibt
 * über den normalen Weg (Kreis-Abgleich, MFA gebundener Listen – `stepUp`); der Verlauf zeigt die
 * Journal-Zeilen des Eintrags. Eigenes Design steht aus (Design-Schliff-Gate). */
export function EntryAssignmentActions({ listId, entryId, stepUp, onChanged }: {
  listId: string;
  entryId: string;
  stepUp?: BrowserApiFetchInit;
  onChanged: () => void;
}) {
  const t = useTranslations("lists.assignmentHistory");
  const [mode, setMode] = useState<"succession" | "history" | null>(null);
  return (
    <>
      <button type="button" className="button-ghost" data-help-id="lists.succession" onClick={() => setMode("succession")}>{t("successionAction")}</button>
      <button type="button" className="button-ghost" data-help-id="lists.assignment_history" onClick={() => setMode("history")}>{t("historyAction")}</button>
      {mode === "succession" ? (
        <SuccessionDialog listId={listId} entryId={entryId} stepUp={stepUp}
          onClose={() => setMode(null)} onDone={() => { setMode(null); onChanged(); }} />
      ) : null}
      {mode === "history" ? (
        <HistoryPanel listId={listId} entryId={entryId} onClose={() => setMode(null)} onChanged={onChanged} />
      ) : null}
    </>
  );
}

function SuccessionDialog({ listId, entryId, stepUp, onClose, onDone }: {
  listId: string; entryId: string; stepUp?: BrowserApiFetchInit; onClose: () => void; onDone: () => void;
}) {
  const t = useTranslations("lists.assignmentHistory");
  const tc = useTranslations("common");
  const showToast = useToast();
  const [current, setCurrent] = useState<EntryAssignmentRow[] | null>(null);
  const [people, setPeople] = useState<ParticipantSummary[] | null>(null);
  const [fromUser, setFromUser] = useState<string | null>(null);
  const [toUser, setToUser] = useState<string | null>(null);
  const [onDate, setOnDate] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  // Vorschau «A endet am D-1, B beginnt am D» (A3): der Vorgänger endet am Vortag des Stichtags,
  // damit die «von-bis»-Anzeige keine Ein-Tages-Doppelbesetzung zeigt. Reine Datumsarithmetik in UTC
  // (kein Zeitzonen-Versatz), passend zur Schweizer Datums-Logik des Backends (swiss_today/D-1).
  const fromName = current?.find((row) => row.person_id === fromUser)?.person ?? "";
  const toName = people?.find((person) => person.id === toUser)?.display_name ?? "";
  const dayBeforeIso = (iso: string): string => {
    const [year, month, day] = iso.split("-").map(Number);
    if (!year || !month || !day) return "";
    return new Date(Date.UTC(year, month - 1, day - 1)).toISOString().slice(0, 10);
  };
  const showPreview = Boolean(fromUser && toUser && onDate && fromName && toName);

  if (current === null) {
    void browserApiFetch<EntryAssignmentRow[]>(`/api/lists/${listId}/entries/${entryId}/assignments`)
      .then((rows) => setCurrent(rows.filter((row) => row.current && row.person_id)))
      .catch(() => setCurrent([]));
  }
  if (people === null) {
    void browserApiFetch<ParticipantSummary[]>("/api/participants").then(setPeople).catch(() => setPeople([]));
  }

  return (
    <Modal open size="m" onClose={onClose} title={t("successionTitle")} icon="badge" description={t("successionHint")}>
      <ModalSaveForm className="grid" onSubmit={(event) => {
        event.preventDefault();
        if (!fromUser || !toUser || !onDate) { showToast(t("successionRequired"), "error"); return; }
        setBusy(true);
        void browserApiFetch(`/api/lists/${listId}/entries/${entryId}/succession`, {
          method: "POST",
          body: JSON.stringify({ from_user: fromUser, to_user: toUser, on_date: onDate, note: note.trim() || null }),
          ...stepUp,
        }).then(() => { showToast(t("successionDone"), "success"); onDone(); })
          .catch((error) => showToast(error instanceof Error ? error.message : t("saveFailed"), "error"))
          .finally(() => setBusy(false));
      }}>
        <label className="field-stack">
          <span className="field-label">{t("fromUser")}</span>
          <SearchableSelect options={current ?? []} getId={(row) => row.person_id ?? ""} getLabel={(row) => row.person}
            value={fromUser} onChange={(row) => setFromUser(row?.person_id ?? null)} placeholder={t("fromUserPlaceholder")} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("toUser")}</span>
          <SearchableSelect options={people ?? []} getId={(person) => person.id} getLabel={(person) => person.display_name}
            value={toUser} onChange={(person) => setToUser(person?.id ?? null)} placeholder={t("toUserPlaceholder")} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("onDate")}</span>
          <DateInput value={onDate} onChange={setOnDate} required />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("note")}</span>
          <input value={note} maxLength={200} onChange={(event) => setNote(event.target.value)} />
        </label>
        {showPreview ? (
          <p className="field-help">
            {t("successionPreview", { from: fromName, to: toName, dateBefore: formatDate(dayBeforeIso(onDate)), date: formatDate(onDate) })}
          </p>
        ) : null}
        {stepUp ? <StatusBanner tone="warning" message={t("circleWarning")} /> : null}
        <div className="table-toolbar-actions">
          <button type="button" className="button-secondary" onClick={onClose}>{tc("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy}>{stepUp ? t("confirmWithMfa") : t("successionAction")}</button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}

function HistoryPanel({ listId, entryId, onClose, onChanged }: {
  listId: string; entryId: string; onClose: () => void; onChanged: () => void;
}) {
  const t = useTranslations("lists.assignmentHistory");
  const tc = useTranslations("common");
  const showToast = useToast();
  const confirm = useConfirm();
  const [rows, setRows] = useState<EntryAssignmentRow[] | null>(null);

  if (rows === null) {
    void browserApiFetch<EntryAssignmentRow[]>(`/api/lists/${listId}/entries/${entryId}/assignments`).then(setRows).catch(() => setRows([]));
  }

  async function remove(row: EntryAssignmentRow) {
    const ok = await confirm({ message: t("deleteConfirm", { person: row.person }), tone: "danger", confirmLabel: tc("delete") });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/list-assignments/${row.assignment_id}`, { method: "DELETE" });
      showToast(t("deleted"), "success");
      setRows((rows ?? []).filter((other) => other.assignment_id !== row.assignment_id));
      onChanged();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    }
  }

  const period = (row: EntryAssignmentRow) =>
    row.current ? (row.valid_from ? t("since", { date: formatDate(row.valid_from) }) : t("sinceUnknown"))
                : formatDateRange(row.valid_from, row.valid_to);

  return (
    <Modal open size="m" onClose={onClose} title={t("historyTitle")} icon="badge">
      {rows === null ? <p className="muted">{tc("loading")}</p>
        : rows.length === 0 ? <p className="muted">{t("historyEmpty")}</p>
        : (
          <>
            <ul className="la-history-list">
              {rows.map((row) => (
                <li key={row.assignment_id} className="la-history-row">
                  <span className="la-history-main">
                    <strong>{row.person}</strong>
                    <Badge variant={row.origin === "manual" ? "info" : "neutral"}>{row.origin === "manual" ? t("manualBadge") : t("autoBadge")}</Badge>
                  </span>
                  <span className="muted num">{period(row)}</span>
                  {row.origin === "manual"
                    ? <button type="button" className="button-ghost button-danger" onClick={() => void remove(row)}>{tc("delete")}</button>
                    : <span />}
                </li>
              ))}
            </ul>
            <p className="field-help">{t("historyAutoNote")}</p>
          </>
        )}
    </Modal>
  );
}
