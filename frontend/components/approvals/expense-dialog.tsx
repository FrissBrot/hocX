"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { createExpense, deleteExpenseFile, submitExpense, updateExpense, uploadExpenseFiles } from "@/lib/expenses/api";
import type { Expense, ExpenseWrite } from "@/lib/expenses/types";
import { localToday } from "@/lib/time/duration";
import { parseAmountToRappen } from "@/lib/utils/amount";
import { formatRappen } from "@/lib/utils/format";

type Line = { key: string; id: string | null; spentOn: string; description: string; amount: string; pending: File[] };
type ProjectOption = { id: string; title: string; number: number };

let counter = 0;
const newKey = () => `line-${++counter}`;

function errorCode(error: unknown): string | null {
  if (error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail) {
    return String((error.detail as { code: unknown }).code);
  }
  return null;
}

/**
 * «Auslage einreichen» (1.20 K13, Brief F3): Positionen mit Datum, Text, Betrag und Beleg je Position, optional Projekt,
 * Auszahlung an (IBAN). «Speichern» legt einen Entwurf an, «Einreichen» schickt ihn zur Freigabe. Nach einer Rückfrage
 * wird dieselbe Auslage geändert und als neue Fassung eingereicht. Belege gehen durch die Upload-Pipeline (Virenprüfung).
 */
export function ExpenseDialog({ expense, canChooseProject, onClose, onSaved }: {
  expense: Expense | null;
  canChooseProject: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("expenses");
  const locale = useLocale();
  const showToast = useToast();
  const [title, setTitle] = useState(expense?.title ?? "");
  const [iban, setIban] = useState(expense?.payee_iban_masked ? "" : expense?.payee_iban ?? "");
  const [payee, setPayee] = useState(expense?.payee_name ?? "");
  const [project, setProject] = useState<string>(expense?.project_id ?? "");
  const [projects, setProjects] = useState<ProjectOption[]>([]);
  const [lines, setLines] = useState<Line[]>(() =>
    expense?.lines.length
      ? expense.lines.map((l) => ({ key: newKey(), id: l.id, spentOn: l.spent_on, description: l.description, amount: (l.amount_rappen / 100).toFixed(2), pending: [] }))
      : [{ key: newKey(), id: null, spentOn: localToday(), description: "", amount: "", pending: [] }]
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!canChooseProject) return;
    browserApiFetch<{ items: ProjectOption[] }>("/api/projects?archived=active&limit=200")
      .then((result) => setProjects(result.items ?? []))
      .catch(() => setProjects([]));
  }, [canChooseProject]);

  const total = useMemo(() => lines.reduce((sum, line) => sum + (parseAmountToRappen(line.amount) ?? 0), 0), [lines]);
  const filesByLine = useMemo(() => {
    const map = new Map<string, Expense["files"]>();
    for (const file of expense?.files ?? []) {
      const list = map.get(file.line_id ?? "") ?? [];
      list.push(file);
      map.set(file.line_id ?? "", list);
    }
    return map;
  }, [expense]);
  const valid = title.trim().length > 0 && lines.length > 0
    && lines.every((line) => line.description.trim() && (parseAmountToRappen(line.amount) ?? 0) > 0 && line.spentOn);

  function update(key: string, patch: Partial<Line>) {
    setLines((current) => current.map((line) => (line.key === key ? { ...line, ...patch } : line)));
  }

  function body(lockVersion: number | null): ExpenseWrite {
    return {
      title: title.trim(), project_id: project || null, payee_name: payee.trim() || null, payee_iban: iban.trim() || null,
      lock_version: lockVersion,
      lines: lines.map((line) => ({ id: line.id, spent_on: line.spentOn, description: line.description.trim(), amount_rappen: parseAmountToRappen(line.amount) ?? 0 })),
    };
  }

  async function save(submit: boolean) {
    setBusy(true);
    setError(null);
    try {
      let saved = expense ? await updateExpense(expense.id, body(expense.lock_version)) : await createExpense(body(null));
      // Belege je Position hochladen (Positionen in derselben Reihenfolge wie gespeichert)
      const sorted = [...saved.lines].sort((a, b) => a.position - b.position);
      let uploaded = false;
      for (const [index, line] of lines.entries()) {
        if (!line.pending.length) continue;
        const result = await uploadExpenseFiles(saved.id, sorted[index]?.id ?? null, line.pending);
        if (result.rejected.length) showToast(t("fileRejected", { name: result.rejected.map((r) => r.name).join(", ") }), "error");
        uploaded = true;
      }
      if (uploaded) saved = await browserApiFetch<Expense>(`/api/expenses/${encodeURIComponent(saved.id)}`);
      if (submit) {
        await submitExpense(saved.id, saved.lock_version);
        showToast(t("submitted"), "success");
      } else {
        showToast(t("saved"), "success");
      }
      onSaved();
      onClose();
    } catch (err) {
      const code = errorCode(err);
      setError(code && t.has(`errors.${code}`) ? t(`errors.${code}`) : err instanceof Error ? err.message : t("errors.generic"));
    } finally {
      setBusy(false);
    }
  }

  async function removeFile(fileId: string) {
    if (!expense) return;
    try {
      await deleteExpenseFile(expense.id, fileId);
      onSaved();
      onClose();
    } catch (err) {
      showToast(err instanceof Error ? err.message : t("errors.generic"), "error");
    }
  }

  return (
    <Modal open title={expense ? t("editTitle") : t("newTitle")} description={t("dialogIntro")} onClose={onClose} size="m">
      <div className="grid expense-dialog">
        {expense?.status === "changes_requested" && expense.reason && <StatusBanner tone="warning" message={t("changesReason", { reason: expense.reason })} />}
        {error && <StatusBanner tone="error" message={error} />}
        <label className="field-stack">
          <span className="field-label">{t("titleLabel")}</span>
          <input value={title} maxLength={200} onChange={(event) => setTitle(event.target.value)} />
        </label>
        {canChooseProject && (
          <div className="field-stack">
            <span className="field-label" id="expense-project-label">{t("projectLabel")}</span>
            <SearchableSelect
              options={projects} getId={(p) => p.id} getLabel={(p) => p.title} value={project}
              onChange={(p) => setProject(p ? p.id : "")} nullLabel={t("noProject")} triggerProps={{ "aria-labelledby": "expense-project-label" }}
            />
          </div>
        )}
        <section aria-labelledby="expense-lines" className="grid">
          <h3 id="expense-lines" className="section-title">{t("linesTitle")}</h3>
          {lines.map((line, index) => (
            <fieldset key={line.key} className="expense-line">
              <legend>{t("lineLegend", { position: index + 1 })}</legend>
              <div className="expense-line-fields">
                <label className="field-stack">
                  <span className="field-label">{t("dateLabel")}</span>
                  <DateInput value={line.spentOn} onChange={(value) => update(line.key, { spentOn: value })} />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("descriptionLabel")}</span>
                  <input value={line.description} maxLength={200} onChange={(event) => update(line.key, { description: event.target.value })} />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("amountLabel")}</span>
                  <input inputMode="decimal" value={line.amount} onChange={(event) => update(line.key, { amount: event.target.value })} />
                </label>
              </div>
              <ul className="expense-files">
                {(line.id ? filesByLine.get(line.id) ?? [] : []).map((file) => (
                  <li key={file.id}>
                    <span>{file.name}</span>
                    {file.scan_status !== "clean" && <span className="muted"> · {t(`scan.${file.scan_status === "infected" ? "infected" : "pending"}`)}</span>}
                    <button type="button" className="button-icon-soft-sm" aria-label={t("removeFile", { name: file.name })} onClick={() => removeFile(file.id)}><ActionIcon name="close" /></button>
                  </li>
                ))}
                {line.pending.map((file) => <li key={file.name} className="muted">{t("pendingFile", { name: file.name })}</li>)}
              </ul>
              <div className="expense-line-actions">
                <FilePickerButton label={t("addReceipt")} onFiles={(files) => update(line.key, { pending: [...line.pending, ...files] })} />
                {lines.length > 1 && (
                  <button type="button" className="button-ghost" onClick={() => setLines((current) => current.filter((l) => l.key !== line.key))}>
                    {t("removeLine")}
                  </button>
                )}
              </div>
            </fieldset>
          ))}
          <button type="button" className="button-secondary" disabled={lines.length >= 50}
            onClick={() => setLines((current) => [...current, { key: newKey(), id: null, spentOn: localToday(), description: "", amount: "", pending: [] }])}>
            {t("addLine")}
          </button>
          <p className="expense-total"><strong>{t("total", { amount: formatRappen(total, locale) })}</strong></p>
        </section>
        <section aria-labelledby="expense-payout" className="grid">
          <h3 id="expense-payout" className="section-title">{t("payoutTitle")}</h3>
          <label className="field-stack">
            <span className="field-label">{t("ibanLabel")}</span>
            <input value={iban} autoComplete="off" placeholder={expense?.payee_iban_masked ? expense.payee_iban ?? "" : ""}
              onChange={(event) => setIban(event.target.value)} />
            <span className="field-help">{t("ibanHelp")}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("payeeLabel")}</span>
            <input value={payee} maxLength={70} onChange={(event) => setPayee(event.target.value)} />
          </label>
        </section>
        <p className="muted">{t("whoDecides")}</p>
      </div>
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
        <button type="button" className="button-secondary" onClick={() => save(false)} disabled={busy || !valid}>{t("saveDraft")}</button>
        <button type="button" className="button-primary" onClick={() => save(true)} disabled={busy || !valid}>
          {expense?.status === "changes_requested" ? t("resubmit") : t("submit")}
        </button>
      </div>
    </Modal>
  );
}


/** Knopf, der die Dateiauswahl (Kamera am Handy) öffnet - per Tastatur wie jeder Knopf bedienbar. */
function FilePickerButton({ label, onFiles }: { label: string; onFiles: (files: File[]) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <button type="button" className="button-secondary" onClick={() => ref.current?.click()}>{label}</button>
      <input ref={ref} type="file" accept="application/pdf,image/*" capture="environment" className="visually-hidden" multiple tabIndex={-1}
        aria-hidden="true" onChange={(event) => { onFiles(Array.from(event.target.files ?? [])); event.target.value = ""; }} />
    </>
  );
}
