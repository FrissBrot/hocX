"use client";

// Zeile zum Erfassen einer Transaktion direkt im Protokoll-Block «Transaktionen». Die
// Transaktion wird mit dem Protokoll verknüpft (protocol_id), Datum vorbelegt mit dem
// Protokolldatum.
import { FormEvent, useState } from "react";
import { useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { Select } from "@/components/ui/select";
import { MAX_AMOUNT, parseAmountInput } from "@/lib/utils/amount";

type Props = {
  defaultDate: string;
  currency: string;
  onAdd: (values: { transaction_date: string; description: string; amount: number }) => Promise<boolean>;
};

export function FinanceTransactionForm({ defaultDate, currency, onAdd }: Props) {
  const t = useTranslations("protocols");
  const [date, setDate] = useState(defaultDate);
  const [description, setDescription] = useState("");
  const [direction, setDirection] = useState<"in" | "out">("in");
  const [amount, setAmount] = useState("");
  const [saving, setSaving] = useState(false);
  const value = parseAmountInput(amount);
  const amountInvalid = amount.trim() !== "" && (value === null || value > MAX_AMOUNT);
  const valid = !!date && !!description.trim() && value !== null && value <= MAX_AMOUNT;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!valid || saving || value === null) return;
    setSaving(true);
    const ok = await onAdd({ transaction_date: date, description: description.trim(), amount: direction === "out" ? -value : value });
    setSaving(false);
    if (ok) {
      setDescription("");
      setAmount("");
    }
  }

  return (
    <form className="finance-proto-add" onSubmit={submit} aria-label={t("transactionAddTitle")}>
      <DateInput value={date} onChange={(next) => setDate(next)} aria-label={t("dateLabel")} />
      <input value={description} onChange={(event) => setDescription(event.target.value)} placeholder={t("descriptionLabel")} aria-label={t("descriptionLabel")} maxLength={500} />
      <Select value={direction} onChange={(event) => setDirection(event.target.value as "in" | "out")} aria-label={t("transactionDirection")}>
        <option value="in">{t("transactionIncome")}</option>
        <option value="out">{t("transactionExpense")}</option>
      </Select>
      <input
        className="finance-proto-add-amount"
        inputMode="decimal"
        aria-invalid={amountInvalid || undefined}
        title={amountInvalid ? t("amountInvalid") : undefined}
        value={amount}
        onChange={(event) => setAmount(event.target.value)}
        placeholder={currency}
        aria-label={t("amountLabel")}
      />
      <button type="submit" className="button-secondary" disabled={!valid || saving}>
        {t("transactionAdd")}
      </button>
      {amountInvalid ? <span className="field-help todo-fine-error finance-proto-add-error" role="alert">{t("amountInvalid")}</span> : null}
    </form>
  );
}
