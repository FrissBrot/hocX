"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { browserApiFetch } from "@/lib/api/client";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { formatDate } from "@/lib/utils/format";
import type { ProfileAssignment, StructuredListDefinition } from "@/types/api";

/** Pflege-Oberfläche der Karte «Funktionen und Zuweisungen» (1.18, P10): «Datum korrigieren»,
 * «Löschen» (nur von Hand nachgetragene Zeilen) und «Frühere Funktion nachtragen». Nur für Personen
 * mit `meetings.edit`; ohne das Recht bleibt die serverseitige, JS-freie Liste. Eigenes Design steht
 * aus (Design-Schliff-Gate) – gebaut mit Design-System-Bausteinen. */
export function PersonAssignmentsEditor({ personId, rows }: { personId: string; rows: ProfileAssignment[] }) {
  const t = useTranslations("contactDetails.assignments");
  const tc = useTranslations("common");
  const showToast = useToast();
  const confirm = useConfirm();
  const router = useRouter();

  const [correctFor, setCorrectFor] = useState<ProfileAssignment | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const current = rows.filter((row) => row.current);
  const past = rows.filter((row) => !row.current);
  const anyManaged = rows.some((row) => row.managed);

  const period = (row: ProfileAssignment) => {
    if (row.current) return row.valid_from ? t("since", { date: formatDate(row.valid_from) }) : "";
    if (row.valid_from) return t("period", { from: formatDate(row.valid_from), to: formatDate(row.valid_to) });
    return t("until", { date: formatDate(row.valid_to) });
  };
  const value = (row: ProfileAssignment) => (row.column_title ? t("valueWithColumn", { value: row.value, column: row.column_title }) : row.value);

  async function remove(row: ProfileAssignment) {
    if (!row.assignment_id) return;
    const ok = await confirm({ message: t("edit.deleteConfirm", { value: row.value || t("noLabel") }), tone: "danger", confirmLabel: tc("delete") });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/list-assignments/${row.assignment_id}`, { method: "DELETE" });
      showToast(t("edit.deleted"), "success");
      router.refresh();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("edit.saveFailed"), "error");
    }
  }

  const list = (items: ProfileAssignment[]) => (
    <ul className="person-assignment-list">
      {items.map((row, index) => (
        <li key={`${row.assignment_id ?? row.list_name}-${index}`} className="person-assignment-row">
          <span className="person-assignment-main">
            <strong className="person-assignment-value">{value(row) || t("noLabel")}</strong>
            <Badge variant="neutral">{row.managed ? t("originManaged") : row.origin === "manual" ? t("originManual") : t("originAuto")}</Badge>
            <small className="person-assignment-label muted">{row.label}</small>
          </span>
          <span className="person-assignment-period muted num">{period(row)}</span>
          {row.list_id ? (
            <Link className="person-assignment-link" href={`/lists?open=${encodeURIComponent(row.list_id)}`} aria-label={t("openList", { list: row.list_name })}>
              {t("listLink")}
            </Link>
          ) : <span />}
          {row.can_edit && row.assignment_id ? (
            <ActionMenu
              ariaLabel={t("edit.menuLabel", { value: row.value || t("noLabel") })}
              items={[
                { label: t("edit.correctDate"), onClick: () => setCorrectFor(row) },
                ...(row.origin === "manual" ? [{ label: tc("delete"), danger: true, onClick: () => void remove(row) }] : []),
              ]}
            />
          ) : <span />}
        </li>
      ))}
    </ul>
  );

  return (
    <div className="person-assignment-body">
      <div className="person-assignment-toolbar">
        <button type="button" className="button-secondary" data-help-id="participants.assignments_history" onClick={() => setHistoryOpen(true)}>
          {t("edit.addHistory")}
        </button>
      </div>
      {anyManaged ? (
        <div className="hitobito-managed" role="note">
          <ActionIcon name="lock" className="hitobito-managed-icon" width={14} height={14} />
          <p className="hitobito-managed-text">{t("managedNotice")}</p>
        </div>
      ) : null}
      {current.length ? list(current) : <span className="muted">{t("empty")}</span>}
      {past.length ? (
        <details className="person-assignment-history" open>
          <summary>{t("history", { count: past.length })}</summary>
          {list(past)}
        </details>
      ) : null}

      {correctFor ? (
        <DateCorrectionDialog
          row={correctFor}
          busy={busy}
          onClose={() => setCorrectFor(null)}
          onSubmit={async (payload) => {
            if (!correctFor.assignment_id) return;
            setBusy(true);
            try {
              await browserApiFetch(`/api/list-assignments/${correctFor.assignment_id}`, { method: "PATCH", body: JSON.stringify(payload) });
              showToast(t("edit.saved"), "success");
              setCorrectFor(null);
              router.refresh();
            } catch (error) {
              showToast(error instanceof Error ? error.message : t("edit.saveFailed"), "error");
            } finally {
              setBusy(false);
            }
          }}
        />
      ) : null}

      {historyOpen ? (
        <HistoryDialog
          personId={personId}
          busy={busy}
          onClose={() => setHistoryOpen(false)}
          onDone={() => { setHistoryOpen(false); router.refresh(); }}
          setBusy={setBusy}
        />
      ) : null}
    </div>
  );
}

function DateCorrectionDialog({ row, busy, onClose, onSubmit }: {
  row: ProfileAssignment;
  busy: boolean;
  onClose: () => void;
  onSubmit: (payload: { valid_from: string | null; valid_to?: string | null; note: string | null }) => Promise<void>;
}) {
  const t = useTranslations("contactDetails.assignments");
  const tc = useTranslations("common");
  const [from, setFrom] = useState(row.valid_from ?? "");
  const [to, setTo] = useState(row.valid_to ?? "");
  const [note, setNote] = useState("");
  return (
    <Modal open size="m" onClose={onClose} title={t("edit.correctTitle")} icon="calendar"
           description={row.current ? t("edit.correctRunningHint") : undefined}>
      <ModalSaveForm className="grid" onSubmit={(event) => {
        event.preventDefault();
        const payload: { valid_from: string | null; valid_to?: string | null; note: string | null } = {
          valid_from: from || null, note: note.trim() || null,
        };
        if (!row.current) payload.valid_to = to || null;
        void onSubmit(payload);
      }}>
        <label className="field-stack">
          <span className="field-label">{t("edit.validFrom")}</span>
          <DateInput value={from} onChange={setFrom} />
        </label>
        {!row.current ? (
          <label className="field-stack">
            <span className="field-label">{t("edit.validTo")}</span>
            <DateInput value={to} onChange={setTo} required />
          </label>
        ) : null}
        <label className="field-stack">
          <span className="field-label">{t("edit.note")}</span>
          <input value={note} maxLength={200} onChange={(event) => setNote(event.target.value)} />
        </label>
        <div className="table-toolbar-actions">
          <button type="button" className="button-secondary" onClick={onClose}>{tc("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy}>{tc("save")}</button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}

function HistoryDialog({ personId, busy, setBusy, onClose, onDone }: {
  personId: string;
  busy: boolean;
  setBusy: (value: boolean) => void;
  onClose: () => void;
  onDone: () => void;
}) {
  const t = useTranslations("contactDetails.assignments");
  const tc = useTranslations("common");
  const showToast = useToast();
  const [lists, setLists] = useState<StructuredListDefinition[] | null>(null);
  const [listId, setListId] = useState("");
  const [label, setLabel] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [note, setNote] = useState("");

  if (lists === null) {
    void browserApiFetch<StructuredListDefinition[]>("/api/lists")
      .then((all) => setLists(all.filter((definition) => definition.show_in_profile)))
      .catch(() => setLists([]));
  }

  return (
    <Modal open size="m" onClose={onClose} title={t("edit.addTitle")} icon="badge" description={t("edit.addHint")}>
      <ModalSaveForm className="grid" onSubmit={(event) => {
        event.preventDefault();
        if (!listId || !from || !to) {
          showToast(t("edit.addRequired"), "error");
          return;
        }
        setBusy(true);
        void browserApiFetch(`/api/lists/${listId}/assignments/history`, {
          method: "POST",
          body: JSON.stringify({ person_id: personId, label: label.trim() || null, valid_from: from, valid_to: to, note: note.trim() || null }),
        }).then(() => {
          showToast(t("edit.added"), "success");
          onDone();
        }).catch((error) => {
          showToast(error instanceof Error ? error.message : t("edit.saveFailed"), "error");
        }).finally(() => setBusy(false));
      }}>
        <label className="field-stack">
          <span className="field-label">{t("edit.list")}</span>
          <Select value={listId} aria-label={t("edit.list")} onChange={(event) => setListId(event.target.value)}>
            <option value="">{t("edit.listPlaceholder")}</option>
            {(lists ?? []).map((definition) => (
              <option key={definition.id} value={definition.id}>{definition.name}</option>
            ))}
          </Select>
        </label>
        <label className="field-stack">
          <span className="field-label">{t("edit.label")}</span>
          <input value={label} maxLength={200} onChange={(event) => setLabel(event.target.value)} placeholder={t("edit.labelPlaceholder")} />
        </label>
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("edit.validFrom")}</span>
            <DateInput value={from} onChange={setFrom} required />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("edit.validTo")}</span>
            <DateInput value={to} onChange={setTo} required />
          </label>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("edit.note")}</span>
          <input value={note} maxLength={200} onChange={(event) => setNote(event.target.value)} />
        </label>
        <div className="table-toolbar-actions">
          <button type="button" className="button-secondary" onClick={onClose}>{tc("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy}>{tc("save")}</button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
