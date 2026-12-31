"use client";

import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatMoney } from "@/lib/utils/format";
import type { FinanceAccount, FinanceBook, Transfer } from "@/types/api";
import { swissDateToday } from "@/lib/utils/participant-membership";

const CREATE_ERRORS = new Set([
  "amount_not_positive", "amount_too_large", "description_required", "account_not_found",
  "same_account", "same_book", "cross_currency", "fiscal_year_closed",
  "from_account_book_mismatch", "to_account_book_mismatch",
]);

function todayISO(): string {
  return swissDateToday();
}

function errorCode(err: unknown): string {
  if (err instanceof ApiError && err.detail && typeof err.detail === "object" && "code" in err.detail) {
    return String((err.detail as { code: unknown }).code);
  }
  return "";
}

/** Vorbelegung, z. B. aus dem Vorschlag «Als Umbuchung buchen» in der Buchungsmaske (Design 1.19 Nr. 90). */
export type TransferInitial = {
  fromBookId?: string | null;
  toBookId?: string | null;
  amountRappen?: number | null;
  date?: string;
  description?: string;
};

type Props = {
  /** Aktive Bücher der Organisation (≥ 2, sonst gibt es nichts zu übertragen). */
  books: FinanceBook[];
  initial?: TransferInitial;
  onClose: () => void;
  onDone: () => void;
};

/** Buchübergreifende Umbuchung / Innentransfer (1.18, Paket 5): Geld von einem Buch ins andere als
 * zwei verknüpfte Buchungen. Betrag, Von-Buch/Konto, Nach-Buch/Konto, Datum, Text. */
export function TransferModal({ books, initial, onClose, onDone }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();

  const active = useMemo(() => books.filter((book) => !book.is_archived), [books]);

  const [fromBookId, setFromBookId] = useState<string | null>(() => {
    const wanted = initial?.fromBookId;
    return wanted && active.some((book) => book.id === wanted) ? wanted : active[0]?.id ?? null;
  });
  const [toBookId, setToBookId] = useState<string | null>(() => {
    const wanted = initial?.toBookId;
    if (wanted && active.some((book) => book.id === wanted)) return wanted;
    return active.find((book) => book.id !== fromBookId)?.id ?? null;
  });
  const [fromAccounts, setFromAccounts] = useState<FinanceAccount[]>([]);
  const [toAccounts, setToAccounts] = useState<FinanceAccount[]>([]);
  const [fromAccountId, setFromAccountId] = useState<string | null>(null);
  const [toAccountId, setToAccountId] = useState<string | null>(null);
  // Ladezustand je Seite: solange die Kontoliste des gewählten Buchs lädt oder nicht geladen werden
  // kann, bleibt das Konto leer und Absenden gesperrt - so wird nie ein nach einem Buchwechsel
  // stehengebliebenes (altes) Konto gesendet.
  const [fromLoading, setFromLoading] = useState(false);
  const [toLoading, setToLoading] = useState(false);
  const [fromLoadFailed, setFromLoadFailed] = useState(false);
  const [toLoadFailed, setToLoadFailed] = useState(false);
  // Vorbelegter Betrag nur aus Rappen (Ganzzahl) in die Eingabe, nie über Gleitkomma gerechnet
  const [amount, setAmount] = useState(() =>
    initial?.amountRappen && initial.amountRappen > 0 ? `${Math.floor(initial.amountRappen / 100)}.${String(initial.amountRappen % 100).padStart(2, "0")}` : "",
  );
  const [date, setDate] = useState(() => initial?.date || todayISO());
  const [description, setDescription] = useState(initial?.description ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Geschäftsjahr abgeschlossen (Server-Code fiscal_year_closed): als Banner oben, nicht als Fusszeile
  const [yearClosed, setYearClosed] = useState(false);

  useEffect(() => {
    // Buchwechsel: gewähltes Konto sofort leeren, damit das alte Konto des alten Buchs nicht hängen
    // bleibt, und während des Ladens/bei Ladefehler leer bleiben (Absenden ist dann gesperrt).
    setFromAccounts([]);
    setFromAccountId(null);
    setFromLoadFailed(false);
    if (!fromBookId) { setFromLoading(false); return; }
    setFromLoading(true);
    let cancelled = false;
    browserApiFetch<FinanceAccount[]>(withBook("/api/finance/accounts", fromBookId))
      .then((list) => { if (cancelled) return; setFromAccounts(list); setFromAccountId(list[0]?.id ?? null); })
      .catch(() => { if (!cancelled) { setFromAccounts([]); setFromAccountId(null); setFromLoadFailed(true); } })
      .finally(() => { if (!cancelled) setFromLoading(false); });
    return () => { cancelled = true; };
  }, [fromBookId]);

  useEffect(() => {
    setToAccounts([]);
    setToAccountId(null);
    setToLoadFailed(false);
    if (!toBookId) { setToLoading(false); return; }
    setToLoading(true);
    let cancelled = false;
    browserApiFetch<FinanceAccount[]>(withBook("/api/finance/accounts", toBookId))
      .then((list) => { if (cancelled) return; setToAccounts(list); setToAccountId(list[0]?.id ?? null); })
      .catch(() => { if (!cancelled) { setToAccounts([]); setToAccountId(null); setToLoadFailed(true); } })
      .finally(() => { if (!cancelled) setToLoading(false); });
    return () => { cancelled = true; };
  }, [toBookId]);

  const parsed = parseAmountInput(amount);
  const amountRappen = parsed === null ? null : Math.round(parsed * 100);
  const sameBook = fromBookId !== null && fromBookId === toBookId;
  const accountsBusy = fromLoading || toLoading || fromLoadFailed || toLoadFailed;
  const canSubmit =
    !busy && !accountsBusy && !!fromAccountId && !!toAccountId && !sameBook
    && amountRappen !== null && amountRappen > 0
    && description.trim().length > 0 && !!date;

  const bookLabel = (book: FinanceBook) => book.name;
  const accountLabel = (account: FinanceAccount) => account.name;
  const currency = active.find((b) => b.id === fromBookId)?.currency ?? "";
  const money = (major: number) => formatMoney(major, currency, locale, { currencyFirst: true });
  const previewAmount = amountRappen !== null && amountRappen > 0 ? money(amountRappen / 100) : null;
  const fromBook = active.find((b) => b.id === fromBookId) ?? null;
  const toBook = active.find((b) => b.id === toBookId) ?? null;
  const fromAccount = fromAccounts.find((a) => a.id === fromAccountId) ?? null;
  const toAccount = toAccounts.find((a) => a.id === toAccountId) ?? null;
  // Kopf fasst zusammen (Mockup «Richtung»): «Vereinskasse → Lagerkasse · CHF 500.00»
  const summary = fromBook && toBook
    ? previewAmount
      ? t("transfer.summaryAmount", { from: fromBook.name, to: toBook.name, amount: previewAmount })
      : t("transfer.summary", { from: fromBook.name, to: toBook.name })
    : undefined;

  async function submit() {
    if (!canSubmit) return;
    setBusy(true);
    setError("");
    setYearClosed(false);
    try {
      await browserApiFetch<Transfer>("/api/finance/transfers", {
        method: "POST",
        body: JSON.stringify({
          from_account_id: fromAccountId,
          to_account_id: toAccountId,
          // Buch je Seite mitsenden: der Server lehnt ab, falls das Konto nicht zu diesem Buch gehört
          // (Schutz gegen ein nach einem Buchwechsel stehengebliebenes Konto).
          from_book_id: fromBookId,
          to_book_id: toBookId,
          // Als String mit 2 Stellen senden: exakt, keine Gleitkomma-Überraschung (Server rechnet in Rappen).
          amount: (amountRappen! / 100).toFixed(2),
          transaction_date: date,
          description: description.trim(),
        }),
      });
      showToast(previewAmount ? t("transfer.createdAmount", { amount: previewAmount }) : t("transfer.created"), "success");
      onDone();
    } catch (err) {
      const code = errorCode(err);
      if (code === "fiscal_year_closed") {
        setYearClosed(true);
        return;
      }
      setError(CREATE_ERRORS.has(code) ? t(`transfer.errors.${code}`) : t("transfer.errors.generic"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      size="m"
      title={t("transfer.title")}
      description={summary}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("transfer.cancel")}</button>
          <button type="submit" form="finance-transfer-form" className="button-primary" disabled={!canSubmit}>
            {busy ? t("transfer.saving") : t("transfer.submit")}
          </button>
        </div>
      }
    >
      <form id="finance-transfer-form" className="finance-transfer-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        {yearClosed ? (
          <StatusBanner tone="error" title={t("transfer.yearClosedTitle")} message={t("transfer.yearClosedHint")} />
        ) : null}
        <div className="finance-transfer-sides">
          <fieldset className="finance-transfer-side">
            <legend className="finance-transfer-side-title">{t("transfer.sideFrom")}</legend>
            <label className="field-stack">
              <span className="field-label"><span className="visually-hidden">{t("transfer.sideFrom")} </span>{t("transfer.book")}</span>
              <SearchableSelect<FinanceBook, string>
                options={active}
                getId={(book) => book.id}
                getLabel={bookLabel}
                value={fromBookId}
                onChange={(book) => setFromBookId(book?.id ?? null)}
              />
            </label>
            <label className="field-stack">
              <span className="field-label"><span className="visually-hidden">{t("transfer.sideFrom")} </span>{t("transfer.moneyAccount")}</span>
              <SearchableSelect<FinanceAccount, string>
                options={fromAccounts}
                getId={(account) => account.id}
                getLabel={accountLabel}
                value={fromAccountId}
                onChange={(account) => setFromAccountId(account?.id ?? null)}
                placeholder={t("transfer.accountPlaceholder")}
              />
            </label>
            {fromAccount ? <span className="field-help num finance-transfer-help">{t("transfer.balance", { amount: money(Number(fromAccount.balance)) })}</span> : null}
          </fieldset>
          <span className="finance-transfer-arrow" aria-hidden="true">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" focusable="false">
              <path d="M5 12h14M13 6l6 6-6 6" />
            </svg>
          </span>
          <fieldset className="finance-transfer-side">
            <legend className="finance-transfer-side-title">{t("transfer.sideTo")}</legend>
            <label className="field-stack">
              <span className="field-label"><span className="visually-hidden">{t("transfer.sideTo")} </span>{t("transfer.book")}</span>
              <SearchableSelect<FinanceBook, string>
                className={sameBook ? "finance-transfer-invalid" : undefined}
                triggerProps={sameBook ? { "aria-invalid": true } : undefined}
                options={active}
                getId={(book) => book.id}
                getLabel={bookLabel}
                value={toBookId}
                onChange={(book) => setToBookId(book?.id ?? null)}
              />
            </label>
            {sameBook ? <span className="field-error finance-transfer-help" role="alert">{t("transfer.sameBookHint")}</span> : null}
            <label className="field-stack">
              <span className="field-label"><span className="visually-hidden">{t("transfer.sideTo")} </span>{t("transfer.moneyAccount")}</span>
              <SearchableSelect<FinanceAccount, string>
                options={toAccounts}
                getId={(account) => account.id}
                getLabel={accountLabel}
                value={toAccountId}
                onChange={(account) => setToAccountId(account?.id ?? null)}
                placeholder={t("transfer.accountPlaceholder")}
              />
            </label>
            {toAccount && !sameBook ? <span className="field-help num finance-transfer-help">{t("transfer.balance", { amount: money(Number(toAccount.balance)) })}</span> : null}
          </fieldset>
        </div>
        <div className="finance-transfer-grid">
          <label className="field-stack">
            <span className="field-label">{currency ? t("transfer.amountCurrency", { currency }) : t("transfer.amount")}</span>
            <input className="finance-transfer-amount num" inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} autoFocus />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("transfer.date")}</span>
            <DateInput value={date} onChange={(value) => { setDate(value); setYearClosed(false); }} />
          </label>
          <label className="field-stack finance-transfer-desc">
            <span className="field-label">{t("transfer.description")}</span>
            <input value={description} maxLength={200} onChange={(event) => setDescription(event.target.value)} placeholder={t("transfer.descriptionPlaceholder")} required />
          </label>
        </div>
        {fromLoadFailed || toLoadFailed ? <p className="field-error" role="alert">{t("transfer.accountsLoadFailed")}</p> : null}
        {error ? <p className="field-error" role="alert">{error}</p> : null}
        <p className="field-help">{t("transfer.note")}</p>
      </form>
    </Modal>
  );
}
