"use client";

import { useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { EventPicker } from "@/components/finances/booking-event-select";
import { ProjectPicker } from "@/components/finances/booking-project-select";
import { TaskPackagePicker } from "@/components/finances/booking-task-package-select";
import { useReceiptsModule } from "@/components/finances/receipts-lazy";
import { ActionIcon } from "@/components/ui/action-icons";
import { DateInput } from "@/components/ui/date-input";
import { HelpPopover } from "@/components/ui/help-popover";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { useShortcutLabel } from "@/lib/search/shortcuts";
import { matchesCombo } from "@/lib/keyboard/registry";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatMoney } from "@/lib/utils/format";
import type { FinanceBook, JournalEntry, JournalTemplate, LedgerAccountNode } from "@/types/api";

type LineDraft = {
  key: string;
  account_id: string | null;
  text: string;
  event_id: string | null;
  task_package_id: string | null;
  project_id: string | null;
  debit: string;
  credit: string;
};

let lineCounter = 0;
const newLine = (): LineDraft => ({ key: `l${++lineCounter}`, account_id: null, text: "", event_id: null, task_package_id: null, project_id: null, debit: "", credit: "" });

function toRappen(input: string): number | null {
  const amount = parseAmountInput(input);
  return amount === null ? null : Math.round(amount * 100);
}

const CREATE_ERRORS = new Set(["cashbook_period", "unbalanced", "account_is_group", "fiscal_year_closed", "account_not_found", "too_few_lines", "project_not_found"]);

type Props = {
  accounts: LedgerAccountNode[];
  templates: JournalTemplate[];
  currency: string;
  bk: (path: string) => string;
  initialDate: string;
  initialTemplate?: JournalTemplate | null;
  onClose: () => void;
  onSaved: (entry: JournalEntry) => void;
  /** Spalte «Projekt» (1.19 P3) */
  showProjects?: boolean;
  /** Andere aktive Bücher der Organisation: nennt der Text eines davon, schlägt die Maske eine Umbuchung vor
   * (Design 1.19 Nr. 90 «Vorschlag»: nur ein Hinweis, nie automatisch). */
  otherBooks?: FinanceBook[];
  onSuggestTransfer?: (args: { toBookId: string; amountRappen: number | null; date: string; description: string }) => void;
};

/** Anderes Buch, dessen Name im Text vorkommt (ohne Gross-/Kleinschreibung, Namen ab 3 Zeichen). */
export function bookNamedInText(text: string, books: FinanceBook[]): FinanceBook | null {
  const haystack = text.toLocaleLowerCase();
  if (!haystack.trim()) return null;
  return books.find((book) => {
    const name = book.name.trim().toLocaleLowerCase();
    return name.length >= 3 && haystack.includes(name);
  }) ?? null;
}

export function JournalEntryModal({ accounts, templates, currency, bk, initialDate, initialTemplate = null, onClose, onSaved, showProjects = false, otherBooks = [], onSuggestTransfer }: Props) {
  const t = useTranslations("finances");
  const tKeys = useTranslations("common.keys");
  const locale = useLocale();
  const showToast = useToast();
  const shortcutLabel = useShortcutLabel();
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  // Nur buchbare Konten (keine Gruppen, nicht archiviert)
  const bookable = useMemo(() => accounts.filter((a) => !a.is_group && !a.is_archived), [accounts]);

  const fromTemplate = (template: JournalTemplate): LineDraft[] =>
    template.lines.map((line) => ({
      key: `l${++lineCounter}`,
      account_id: line.account_id,
      text: line.text ?? "",
      event_id: null,
      task_package_id: null,
      project_id: null,
      debit: line.side === "debit" && line.amount_rappen ? String(line.amount_rappen / 100) : "",
      credit: line.side === "credit" && line.amount_rappen ? String(line.amount_rappen / 100) : "",
    }));

  const [date, setDate] = useState(initialDate);
  const [description, setDescription] = useState(initialTemplate?.name ?? "");
  const [lines, setLines] = useState<LineDraft[]>(initialTemplate ? fromTemplate(initialTemplate) : [newLine(), newLine()]);
  const [receipts, setReceipts] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function patchLine(key: string, patch: Partial<LineDraft>) {
    setLines((prev) => prev.map((line) => (line.key === key ? { ...line, ...patch } : line)));
  }
  function setDebit(key: string, value: string) {
    patchLine(key, { debit: value, credit: "" });
  }
  function setCredit(key: string, value: string) {
    patchLine(key, { credit: value, debit: "" });
  }

  const hasAmount = (line: LineDraft) => line.debit.trim() !== "" || line.credit.trim() !== "";
  // Buchbare Zeilen: Konto gewählt UND ein Betrag. Die Summen rechnen NUR über diese Zeilen, damit die
  // Differenzanzeige genau dem entspricht, was gebucht wird (sonst zählte ein Betrag ohne Konto mit,
  // würde aber nicht gesendet → Maske zeigte «ausgeglichen», der Server lehnte ab).
  const payloadLines = lines.filter((line) => line.account_id && hasAmount(line));
  const totalDebit = payloadLines.reduce((sum, line) => sum + (toRappen(line.debit) ?? 0), 0);
  const totalCredit = payloadLines.reduce((sum, line) => sum + (toRappen(line.credit) ?? 0), 0);
  const difference = totalDebit - totalCredit;
  const balanced = difference === 0 && totalDebit > 0;

  // Jede angefangene Zeile (Konto ODER Betrag) muss vollständig sein: Konto gewählt und genau eine
  // Seite mit gültigem Betrag. Eine Zeile mit Betrag ohne Konto (oder umgekehrt) sperrt das Buchen.
  const startedLines = lines.filter((line) => line.account_id !== null || hasAmount(line));
  const everyStartedValid = startedLines.every((line) => {
    if (!line.account_id) return false;
    const hasDebit = line.debit.trim() !== "";
    const hasCredit = line.credit.trim() !== "";
    if (hasDebit === hasCredit) return false; // genau eine Seite
    return toRappen(hasDebit ? line.debit : line.credit) !== null;
  });
  const canSubmit = !busy && description.trim().length > 0 && payloadLines.length >= 2 && everyStartedValid && balanced;
  // Vorschlag «Als Umbuchung buchen?»: «Nein» blendet ihn für dieses Buch aus
  const [dismissedBookIds, setDismissedBookIds] = useState<string[]>([]);
  const namedBook = onSuggestTransfer ? bookNamedInText(description, otherBooks) : null;
  const suggestBook = namedBook && !dismissedBookIds.includes(namedBook.id) ? namedBook : null;

  async function submit() {
    if (!canSubmit) return;
    setBusy(true);
    setError("");
    try {
      const body = payloadLines.map((line) => ({
        account_id: line.account_id,
        debit_rappen: toRappen(line.debit) ?? 0,
        credit_rappen: toRappen(line.credit) ?? 0,
        text: line.text.trim() || undefined,
        event_id: line.event_id ?? undefined,
        task_package_id: line.task_package_id ?? undefined,
        project_id: line.project_id ?? undefined,
      }));
      const entry = await browserApiFetch<JournalEntry>(bk("/api/finance/journal"), {
        method: "POST",
        body: JSON.stringify({ entry_date: date, description: description.trim(), source: "journal", lines: body }),
      });
      if (receipts.length > 0) {
        try {
          const { uploadReceipts, rejectionMessages } = await import("./receipts");
          const result = await uploadReceipts(entry.id, receipts, "/api/finance/journal");
          for (const message of rejectionMessages(result.rejected, t)) showToast(message, "error");
        } catch {
          showToast(t("journal.savedWithoutReceipts"), "error");
        }
      }
      showToast(t("journal.created", { number: entry.entry_number ?? "" }), "success");
      onSaved(entry);
    } catch (err) {
      const code = err instanceof ApiError && err.detail && typeof err.detail === "object" && "code" in err.detail ? String((err.detail as { code: unknown }).code) : "";
      setError(CREATE_ERRORS.has(code) ? t(`journal.errors.${code}`) : t("journal.errors.generic"));
    } finally {
      setBusy(false);
    }
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLFormElement>) {
    if (matchesCombo(event.nativeEvent, "Mod+Enter")) {
      event.preventDefault();
      void submit();
    }
  }

  return (
    <Modal open size="l" title={t("journal.newTitle")} onClose={onClose}
      footerStart={<span className="muted journal-kbd-hint">{t("journal.keyboardHint", { enter: tKeys("enter"), book: shortcutLabel(tKeys("enter")) })}</span>}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("journal.cancel")}</button>
          <button type="submit" form="journal-entry-form" className="button-primary" disabled={!canSubmit}>{busy ? t("journal.saving") : t("journal.book")}</button>
        </div>
      }
    >
      <form id="journal-entry-form" className="journal-entry-form" onSubmit={(e) => { e.preventDefault(); void submit(); }} onKeyDown={onKeyDown}>
        <div className="journal-entry-head">
          <label className="field-stack">
            <span className="field-label">{t("journal.dateLabel")}</span>
            <DateInput value={date} onChange={setDate} />
          </label>
          <label className="field-stack journal-entry-desc">
            <span className="field-label">{t("journal.descriptionLabel")}</span>
            <input value={description} maxLength={200} onChange={(e) => setDescription(e.target.value)} placeholder={t("journal.descriptionPlaceholder")} required autoFocus />
          </label>
          {suggestBook && onSuggestTransfer ? (
            <div className="journal-entry-suggest">
              <StatusBanner
                tone="info"
                title={t("transfer.suggestTitle")}
                message={t("transfer.suggestBody", { book: suggestBook.name })}
                actions={(
                  <>
                    <button type="button" className="button-secondary" onClick={() => onSuggestTransfer({ toBookId: suggestBook.id, amountRappen: totalDebit > 0 ? totalDebit : null, date, description: description.trim() })}>
                      {t("transfer.suggestAccept")}
                    </button>
                    <button type="button" className="button-ghost" onClick={() => setDismissedBookIds((prev) => [...prev, suggestBook.id])}>
                      {t("transfer.suggestDismiss")}
                    </button>
                  </>
                )}
              />
            </div>
          ) : null}
          {templates.length > 0 ? (
            <div className="field-stack">
              <span className="field-label">{t("journal.templateLabel")}</span>
              <SearchableSelect<JournalTemplate, string>
                options={templates}
                getId={(tpl) => tpl.id}
                getLabel={(tpl) => tpl.name}
                value={null}
                onChange={(tpl) => { if (tpl) { setLines(fromTemplate(tpl)); if (!description.trim()) setDescription(tpl.name); } }}
                placeholder={t("journal.templatePlaceholder")}
              />
            </div>
          ) : null}
        </div>

        <table className="journal-line-table">
          <thead>
            <tr>
              <th>{t("journal.colAccount")}</th>
              <th>{t("journal.colText")}</th>
              <th>{t("journal.colEvent")}</th>
              <th>{t("journal.colTaskPackage")}</th>
              {showProjects ? <th>{t("journal.colProject")}</th> : null}
              <th className="num">
                {t("journal.colDebit")}
                <HelpPopover topic={t("journal.sollHelpTopic")}>{t("journal.sollHelp")}</HelpPopover>
              </th>
              <th className="num">
                {t("journal.colCredit")}
                <HelpPopover topic={t("journal.habenHelpTopic")}>{t("journal.habenHelp")}</HelpPopover>
              </th>
              <th><span className="finance-visually-hidden">{t("journal.colRemove")}</span></th>
            </tr>
          </thead>
          <tbody>
            {lines.map((line) => (
              <tr key={line.key}>
                <td>
                  <SearchableSelect<LedgerAccountNode, string>
                    options={bookable}
                    getId={(a) => a.id}
                    getLabel={(a) => `${a.number ? `${a.number} ` : ""}${a.name ?? ""}`}
                    value={line.account_id}
                    onChange={(a) => patchLine(line.key, { account_id: a?.id ?? null })}
                    placeholder={t("journal.accountPlaceholder")}
                  />
                </td>
                <td><input className="journal-line-text" value={line.text} maxLength={200} onChange={(e) => patchLine(line.key, { text: e.target.value })} aria-label={t("journal.colText")} /></td>
                <td>
                  <EventPicker value={line.event_id} onChange={(option) => patchLine(line.key, { event_id: option?.id ?? null })} nullLabel={t("journal.eventNone")} ariaLabel={t("journal.colEvent")} />
                </td>
                <td>
                  <TaskPackagePicker value={line.task_package_id} onChange={(option) => patchLine(line.key, { task_package_id: option?.id ?? null })} nullLabel={t("journal.taskPackageNone")} ariaLabel={t("journal.colTaskPackage")} />
                </td>
                {showProjects ? (
                  <td>
                    <ProjectPicker value={line.project_id} onChange={(option) => patchLine(line.key, { project_id: option?.id ?? null })} nullLabel={t("journal.projectNone")} ariaLabel={t("journal.colProject")} />
                  </td>
                ) : null}
                <td className="num"><input className="journal-line-amount" inputMode="decimal" value={line.debit} onChange={(e) => setDebit(line.key, e.target.value)} aria-label={t("journal.colDebit")} /></td>
                <td className="num"><input className="journal-line-amount" inputMode="decimal" value={line.credit} onChange={(e) => setCredit(line.key, e.target.value)} aria-label={t("journal.colCredit")} /></td>
                <td>
                  <button type="button" className="button-icon-soft-sm button-icon-soft-danger" disabled={lines.length <= 2} aria-label={t("journal.removeLine")} title={t("journal.removeLine")} onClick={() => setLines((prev) => prev.filter((l) => l.key !== line.key))}>
                    <ActionIcon name="close" />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <button type="button" className="button-ghost journal-add-line" onClick={() => setLines((prev) => [...prev, newLine()])}>
          <ActionIcon name="add" /> {t("journal.addLine")}
        </button>

        <div className={`journal-balance${balanced ? " journal-balance-ok" : difference !== 0 ? " journal-balance-off" : ""}`} role="status">
          <span>{t("journal.sumDebit")} <strong>{money(totalDebit)}</strong></span>
          <span>{t("journal.sumCredit")} <strong>{money(totalCredit)}</strong></span>
          <span className="journal-balance-diff">
            {balanced ? t("journal.balanced") : t("journal.difference", { amount: money(Math.abs(difference)) })}
          </span>
        </div>

        <ReceiptsField files={receipts} onChange={setReceipts} />
        {error ? <p className="field-error" role="alert">{error}</p> : null}
      </form>
    </Modal>
  );
}

// Beleg-Staging im Formular (PendingReceipts der Belegablage, erst beim Buchen hochgeladen)
function ReceiptsField({ files, onChange }: { files: File[]; onChange: (files: File[]) => void }) {
  const receiptsModule = useReceiptsModule(true);
  if (!receiptsModule) return null;
  const { PendingReceipts } = receiptsModule;
  return <PendingReceipts files={files} onChange={onChange} />;
}
