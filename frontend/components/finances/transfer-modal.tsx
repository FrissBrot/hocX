"use client";

import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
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

type Props = {
  /** Aktive Bücher der Organisation (≥ 2, sonst gibt es nichts zu übertragen). */
  books: FinanceBook[];
  onClose: () => void;
  onDone: () => void;
};

/** Buchübergreifende Umbuchung / Innentransfer (1.18, Paket 5): Geld von einem Buch ins andere als
 * zwei verknüpfte Buchungen. Betrag, Von-Buch/Konto, Nach-Buch/Konto, Datum, Text. */
export function TransferModal({ books, onClose, onDone }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();

  const active = useMemo(() => books.filter((book) => !book.is_archived), [books]);

  const [fromBookId, setFromBookId] = useState<string | null>(active[0]?.id ?? null);
  const [toBookId, setToBookId] = useState<string | null>(active[1]?.id ?? null);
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
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState(todayISO);
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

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
  const previewAmount = amountRappen !== null && amountRappen > 0
    ? formatMoney(amountRappen / 100, active.find((b) => b.id === fromBookId)?.currency ?? "", locale, { currencyFirst: true })
    : null;

  async function submit() {
    if (!canSubmit) return;
    setBusy(true);
    setError("");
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
      showToast(t("transfer.created"), "success");
      onDone();
    } catch (err) {
      const code = errorCode(err);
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
        <p className="muted">{t("transfer.lead")}</p>
        <div className="finance-transfer-sides">
          <fieldset className="finance-transfer-side">
            <legend className="finance-transfer-side-title">{t("transfer.sideFrom")}</legend>
            <label className="field-stack">
              <span className="field-label">{t("transfer.fromBook")}</span>
              <SearchableSelect<FinanceBook, string>
                options={active}
                getId={(book) => book.id}
                getLabel={bookLabel}
                value={fromBookId}
                onChange={(book) => setFromBookId(book?.id ?? null)}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("transfer.fromAccount")}</span>
              <SearchableSelect<FinanceAccount, string>
                options={fromAccounts}
                getId={(account) => account.id}
                getLabel={accountLabel}
                value={fromAccountId}
                onChange={(account) => setFromAccountId(account?.id ?? null)}
                placeholder={t("transfer.accountPlaceholder")}
              />
            </label>
          </fieldset>
          <span className="finance-transfer-arrow" aria-hidden="true">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" focusable="false">
              <path d="M5 12h14M13 6l6 6-6 6" />
            </svg>
          </span>
          <fieldset className="finance-transfer-side">
            <legend className="finance-transfer-side-title">{t("transfer.sideTo")}</legend>
            <label className="field-stack">
              <span className="field-label">{t("transfer.toBook")}</span>
              <SearchableSelect<FinanceBook, string>
                options={active}
                getId={(book) => book.id}
                getLabel={bookLabel}
                value={toBookId}
                onChange={(book) => setToBookId(book?.id ?? null)}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("transfer.toAccount")}</span>
              <SearchableSelect<FinanceAccount, string>
                options={toAccounts}
                getId={(account) => account.id}
                getLabel={accountLabel}
                value={toAccountId}
                onChange={(account) => setToAccountId(account?.id ?? null)}
                placeholder={t("transfer.accountPlaceholder")}
              />
            </label>
          </fieldset>
        </div>
        <div className="finance-transfer-grid">
          <label className="field-stack">
            <span className="field-label">{t("transfer.amount")}</span>
            <input className="finance-transfer-amount num" inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} autoFocus />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("transfer.date")}</span>
            <DateInput value={date} onChange={setDate} />
          </label>
          <label className="field-stack finance-transfer-desc">
            <span className="field-label">{t("transfer.description")}</span>
            <input value={description} maxLength={200} onChange={(event) => setDescription(event.target.value)} placeholder={t("transfer.descriptionPlaceholder")} required />
          </label>
        </div>
        {sameBook ? <p className="muted" role="status">{t("transfer.sameBookHint")}</p> : null}
        {fromLoadFailed || toLoadFailed ? <p className="field-error" role="alert">{t("transfer.accountsLoadFailed")}</p> : null}
        {previewAmount && !sameBook ? <p className="muted" role="status">{t("transfer.preview", { amount: previewAmount })}</p> : null}
        {error ? <p className="field-error" role="alert">{error}</p> : null}
      </form>
    </Modal>
  );
}
