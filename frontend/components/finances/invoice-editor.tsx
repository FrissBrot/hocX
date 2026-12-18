"use client";

import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { EventPicker } from "@/components/finances/booking-event-select";
import { Badge } from "@/components/ui/badge";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { browserApiFetch } from "@/lib/api/client";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatMoney } from "@/lib/utils/format";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { useToast } from "@/contexts/toast-context";
import type {
  FinanceEventOption,
  InvoiceLineInput,
  InvoiceRead,
  LedgerAccountChart,
  LedgerAccountNode,
  ParticipantSummary,
} from "@/types/api";

type RecipientMode = "member" | "third_party";
type Language = "de" | "en" | "fr" | "it";

/** Franken-Eingabe (z. B. «12.50») in ganzzahlige Rappen; null = ungültig/leer. */
function toRappen(input: string): number | null {
  const amount = parseAmountInput(input);
  if (amount === null) return null;
  return Math.round(amount * 100);
}

/** Anzeigename eines Ertragskontos aus dem Kontenplan (Nummer + Name), ohne i18n-Abhängigkeit. */
function accountLabel(account: LedgerAccountNode): string {
  const name = account.name ?? "";
  if (account.number && name) return `${account.number} ${name}`;
  return name || account.number || "";
}

type LineDraft = {
  key: string;
  description: string;
  quantity: string;
  unit: string;
  income_account_id: string | null;
  event_id: string | null;
  event: FinanceEventOption | null;
};

function emptyLine(): LineDraft {
  return { key: crypto.randomUUID(), description: "", quantity: "1", unit: "", income_account_id: null, event_id: null, event: null };
}

function lineFrom(line: InvoiceRead["lines"][number]): LineDraft {
  return {
    key: crypto.randomUUID(),
    description: line.description,
    quantity: String(line.quantity),
    unit: (line.unit_rappen / 100).toFixed(2),
    income_account_id: line.income_account_id,
    event_id: line.event_id,
    event: null,
  };
}

/**
 * Editor für eine Rechnung im Entwurf (F4, 1.18): Empfänger (Mitglied oder Dritt-Adresse),
 * Nachricht, Positionen und eine Live-Vorschau mit Summen. Speichern legt den Entwurf an bzw.
 * aktualisiert ihn; Ausstellen/Senden/… folgen in der Detailansicht.
 */
export function InvoiceEditor({
  bk,
  currency,
  invoice,
  onCancel,
  onSaved,
}: {
  bk: (path: string) => string;
  currency: string;
  invoice: InvoiceRead | null;
  onCancel: () => void;
  onSaved: (invoice: InvoiceRead) => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const money = (rp: number | null | undefined) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));

  const [members, setMembers] = useState<ParticipantSummary[]>([]);
  const [incomeAccounts, setIncomeAccounts] = useState<LedgerAccountNode[]>([]);
  const [saving, setSaving] = useState(false);

  // Entwurf eines Mitglieds hat keine erfasste Adresse (recipient_has_address = false);
  // eine Dritt-Adresse hat eine. Neue Rechnung startet mit der Mitglied-Auswahl.
  const [mode, setMode] = useState<RecipientMode>(invoice && invoice.recipient_has_address ? "third_party" : "member");
  const [recipientUserId, setRecipientUserId] = useState<string | null>(null);
  const [tp, setTp] = useState({
    name: invoice?.recipient.name ?? "",
    street: invoice?.recipient.street ?? "",
    building_number: invoice?.recipient.building_number ?? "",
    postal_code: invoice?.recipient.postal_code ?? "",
    town: invoice?.recipient.town ?? "",
    country: invoice?.recipient.country ?? "CH",
    email: "",
    language: "de" as Language,
  });
  const [message, setMessage] = useState(invoice?.message ?? "");
  const [invoiceEventId, setInvoiceEventId] = useState<string | null>(invoice?.event_id ?? null);
  const [lines, setLines] = useState<LineDraft[]>(invoice && invoice.lines.length > 0 ? invoice.lines.map(lineFrom) : [emptyLine()]);

  useEffect(() => {
    browserApiFetch<ParticipantSummary[]>("/api/participants?limit=500")
      .then((data) => setMembers(data ?? []))
      .catch(() => setMembers([]));
    browserApiFetch<LedgerAccountChart>(bk("/api/finance/ledger-accounts"))
      .then((chart) => setIncomeAccounts((chart?.accounts ?? []).filter((a) => a.kind === "income" && !a.is_group && !a.is_archived)))
      .catch(() => setIncomeAccounts([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function updateLine(key: string, patch: Partial<LineDraft>) {
    setLines((current) => current.map((line) => (line.key === key ? { ...line, ...patch } : line)));
  }

  const lineAmount = (line: LineDraft): number | null => {
    const unit = toRappen(line.unit);
    const quantity = parseAmountInput(line.quantity);
    if (unit === null || quantity === null) return null;
    return Math.round(unit * quantity);
  };

  const total = useMemo(() => lines.reduce((sum, line) => sum + (lineAmount(line) ?? 0), 0), [lines]);

  const thirdPartyValid = tp.name.trim() !== "" && tp.postal_code.trim() !== "" && tp.town.trim() !== "";
  // Beim Bearbeiten darf die bestehende Empfänger-Person stehen bleiben (recipientUserId ist dann
  // null = unverändert); eine neue Rechnung braucht eine Auswahl.
  const recipientValid = mode === "member" ? recipientUserId !== null || invoice !== null : thirdPartyValid;
  const linesValid = lines.length > 0 && lines.every((line) => line.description.trim() !== "" && line.income_account_id !== null && lineAmount(line) !== null && (lineAmount(line) ?? 0) >= 0);
  const canSave = recipientValid && linesValid && !saving;

  // Empfänger-Teil der Anfrage. Bei «Mitglied» ohne neue Auswahl (nur beim Bearbeiten) leer =
  // bestehender Empfänger bleibt.
  function recipientPayload(): Record<string, unknown> {
    if (mode === "member") return recipientUserId ? { recipient_user_id: recipientUserId } : {};
    return { third_party: { ...tp, email: tp.email.trim() || null } };
  }

  function buildLines(): InvoiceLineInput[] {
    return lines.map((line) => ({
      description: line.description.trim(),
      quantity: parseAmountInput(line.quantity) ?? 1,
      unit_rappen: toRappen(line.unit) ?? 0,
      income_account_id: line.income_account_id as string,
      event_id: line.event_id ?? null,
    }));
  }

  async function save() {
    if (!canSave) return;
    setSaving(true);
    try {
      const recipient = recipientPayload();
      let saved: InvoiceRead;
      if (invoice) {
        saved = await browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            ...recipient,
            message: message.trim() || null,
            event_id: invoiceEventId,
            clear_event: invoiceEventId === null,
            lines: buildLines(),
          }),
        });
      } else {
        saved = await browserApiFetch<InvoiceRead>(bk("/api/finance/invoices"), {
          method: "POST",
          body: JSON.stringify({
            ...recipient,
            currency: "CHF",
            message: message.trim() || null,
            event_id: invoiceEventId,
            lines: buildLines(),
          }),
        });
      }
      showToast(t("invoices.savedDraft"), "success");
      onSaved(saved);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "invoices.saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="invoice-editor">
      <div className="invoice-editor-grid">
        <section className="panel invoice-editor-form" aria-label={t("invoices.editorFormAria")}>
          <div className="invoice-editor-title">
            <h2 className="section-title">{invoice ? t("invoices.editTitle") : t("invoices.newTitle")}</h2>
            <Badge variant="neutral" dot>
              {t("invoices.status.draft")}
            </Badge>
          </div>
          <p className="muted invoice-editor-number-hint">{t("invoices.editorNumberHint")}</p>

          <fieldset className="invoice-fieldset">
            <legend className="field-label">{t("invoices.recipient")}</legend>
            <FilterTabs
              options={[
                { value: "member", label: t("invoices.recipientMember") },
                { value: "third_party", label: t("invoices.recipientThirdParty") },
              ]}
              value={mode}
              onChange={(value) => setMode(value as RecipientMode)}
              ariaLabel={t("invoices.recipient")}
            />
            {mode === "member" ? (
              <label className="field-stack invoice-field-spaced">
                <span className="field-label">{t("invoices.member")}</span>
                <SearchableSelect
                  options={members}
                  getId={(member) => member.id}
                  getLabel={(member) => member.display_name}
                  value={recipientUserId}
                  onChange={(member) => setRecipientUserId(member?.id ?? null)}
                  placeholder={t("invoices.memberPlaceholder")}
                />
              </label>
            ) : (
              <div className="invoice-address-grid invoice-field-spaced">
                <label className="field-stack invoice-address-full">
                  <span className="field-label">{t("invoices.addressName")}</span>
                  <input value={tp.name} onChange={(e) => setTp((v) => ({ ...v, name: e.target.value }))} maxLength={200} />
                </label>
                <label className="field-stack invoice-address-street">
                  <span className="field-label">{t("invoices.addressStreet")}</span>
                  <input value={tp.street} onChange={(e) => setTp((v) => ({ ...v, street: e.target.value }))} maxLength={70} />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("invoices.addressBuildingNumber")}</span>
                  <input value={tp.building_number} onChange={(e) => setTp((v) => ({ ...v, building_number: e.target.value }))} maxLength={16} />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("invoices.addressPostalCode")}</span>
                  <input value={tp.postal_code} onChange={(e) => setTp((v) => ({ ...v, postal_code: e.target.value }))} maxLength={16} />
                </label>
                <label className="field-stack invoice-address-town">
                  <span className="field-label">{t("invoices.addressTown")}</span>
                  <input value={tp.town} onChange={(e) => setTp((v) => ({ ...v, town: e.target.value }))} maxLength={35} />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("invoices.addressCountry")}</span>
                  <input value={tp.country} onChange={(e) => setTp((v) => ({ ...v, country: e.target.value.toUpperCase() }))} maxLength={2} />
                </label>
                <label className="field-stack invoice-address-full">
                  <span className="field-label">{t("invoices.addressEmail")}</span>
                  <input type="email" value={tp.email} onChange={(e) => setTp((v) => ({ ...v, email: e.target.value }))} maxLength={200} />
                  <span className="field-help">{t("invoices.addressEmailHelp")}</span>
                </label>
              </div>
            )}
          </fieldset>

          <label className="field-stack">
            <span className="field-label">{t("invoices.message")}</span>
            <textarea value={message} onChange={(e) => setMessage(e.target.value)} maxLength={140} rows={2} />
            <span className="field-help">{t("invoices.messageHelp")}</span>
          </label>

          <label className="field-stack">
            <span className="field-label">{t("invoices.invoiceEvent")}</span>
            <EventPicker value={invoiceEventId} onChange={(option) => setInvoiceEventId(option?.id ?? null)} nullLabel={t("invoices.noEvent")} ariaLabel={t("invoices.invoiceEvent")} />
          </label>

          <fieldset className="invoice-fieldset">
            <legend className="field-label">{t("invoices.positions")}</legend>
            <div className="invoice-lines">
              {lines.map((line, index) => (
                <div key={line.key} className="invoice-line">
                  <div className="invoice-line-head">
                    <span className="invoice-line-index num">{index + 1}</span>
                    <button
                      type="button"
                      className="button-icon-soft-danger"
                      aria-label={t("invoices.removeLine")}
                      onClick={() => setLines((current) => (current.length > 1 ? current.filter((l) => l.key !== line.key) : current))}
                      disabled={lines.length <= 1}
                    >
                      ✕
                    </button>
                  </div>
                  <label className="field-stack invoice-line-description">
                    <span className="field-label">{t("invoices.lineDescription")}</span>
                    <input value={line.description} onChange={(e) => updateLine(line.key, { description: e.target.value })} maxLength={200} />
                  </label>
                  <label className="field-stack invoice-line-quantity">
                    <span className="field-label">{t("invoices.lineQuantity")}</span>
                    <input inputMode="decimal" value={line.quantity} onChange={(e) => updateLine(line.key, { quantity: e.target.value })} />
                  </label>
                  <label className="field-stack invoice-line-unit">
                    <span className="field-label">{t("invoices.lineUnitPrice", { currency })}</span>
                    <input inputMode="decimal" value={line.unit} onChange={(e) => updateLine(line.key, { unit: e.target.value })} placeholder="0.00" />
                  </label>
                  <label className="field-stack invoice-line-account">
                    <span className="field-label">{t("invoices.lineIncomeAccount")}</span>
                    <SearchableSelect
                      options={incomeAccounts}
                      getId={(account) => account.id}
                      getLabel={accountLabel}
                      value={line.income_account_id}
                      onChange={(account) => updateLine(line.key, { income_account_id: account?.id ?? null })}
                      placeholder={t("invoices.lineIncomeAccountPlaceholder")}
                    />
                  </label>
                  <label className="field-stack invoice-line-event">
                    <span className="field-label">{t("invoices.lineEvent")}</span>
                    <EventPicker value={line.event_id} onChange={(option) => updateLine(line.key, { event_id: option?.id ?? null })} nullLabel={t("invoices.noEvent")} ariaLabel={t("invoices.lineEvent")} />
                  </label>
                  <div className="invoice-line-amount num num-end">{money(lineAmount(line))}</div>
                </div>
              ))}
            </div>
            <button type="button" className="button-secondary button-ghost" onClick={() => setLines((current) => [...current, emptyLine()])}>
              {t("invoices.addLine")}
            </button>
          </fieldset>
        </section>

        <aside className="panel invoice-preview" aria-label={t("invoices.previewAria")}>
          <h2 className="section-title">{t("invoices.preview")}</h2>
          <dl className="invoice-preview-meta">
            <div>
              <dt>{t("invoices.recipient")}</dt>
              <dd>
                {mode === "member"
                  ? members.find((m) => m.id === recipientUserId)?.display_name ?? t("invoices.previewNoRecipient")
                  : tp.name || t("invoices.previewNoRecipient")}
                {mode === "third_party" && (tp.street || tp.town) ? (
                  <>
                    <br />
                    <span className="muted">
                      {[tp.street, tp.building_number].filter(Boolean).join(" ")}
                      {tp.street || tp.building_number ? ", " : ""}
                      {[tp.postal_code, tp.town].filter(Boolean).join(" ")}
                    </span>
                  </>
                ) : null}
              </dd>
            </div>
          </dl>
          <table className="data-table invoice-preview-table">
            <thead>
              <tr>
                <th>{t("invoices.lineDescription")}</th>
                <th className="num num-end">{t("invoices.colQuantity")}</th>
                <th className="num num-end">{t("invoices.colAmount")}</th>
              </tr>
            </thead>
            <tbody>
              {lines.map((line) => (
                <tr key={line.key}>
                  <td>{line.description || <span className="muted">{t("invoices.previewLinePlaceholder")}</span>}</td>
                  <td className="num num-end">{parseAmountInput(line.quantity) ?? 1}</td>
                  <td className="num num-end">{money(lineAmount(line))}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="invoice-preview-total">
            <span>{t("invoices.total")}</span>
            <span className="num num-end">{money(total)}</span>
          </div>
          {message.trim() ? <p className="invoice-preview-message">{message}</p> : null}
        </aside>
      </div>

      <div className="invoice-editor-actions">
        <button type="button" className="button-ghost" onClick={onCancel}>
          {t("invoices.cancel")}
        </button>
        <button type="button" className="button-primary" onClick={save} disabled={!canSave} data-help-id="finances.invoices.new">
          {t("invoices.saveDraft")}
        </button>
      </div>
    </div>
  );
}
