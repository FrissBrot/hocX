"use client";

import { useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { financeErrorMessage } from "@/components/finances/finance-errors";
import { DateInput } from "@/components/ui/date-input";
import { LockedField } from "@/components/ui/locked-field";
import { Modal } from "@/components/ui/modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { browserApiFetch } from "@/lib/api/client";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatMoney } from "@/lib/utils/format";
import type { FinanceProjectOption, InvoiceSettings, ProjectCharge, ProjectChargeKind, ProjectChargeUnit } from "@/types/api";

/** Projektnummer wie «PR-14» (wie `projectNumber` in components/projects/project-labels.tsx, ohne dessen Namensraum). */
function projectNumberLabel(number: number): string {
  return `PR-${number}`;
}

const KINDS: ProjectChargeKind[] = ["material", "expense", "flat"];
const UNITS: ProjectChargeUnit[] = ["piece", "meter", "kilometer", "hour", "day", "flat"];

type Draft = {
  kind: ProjectChargeKind;
  charge_date: string;
  description: string;
  quantity: string;
  unit: ProjectChargeUnit;
  price: string;
  vat_code: string | null;
  billable: boolean;
};

/** Pauschale mit Betrag direkt (Menge 1 × Betrag); ältere Pauschalen mit anderer Menge bleiben bei Menge × Preis. */
function flatDirect(draft: Draft, charge: ProjectCharge | null): boolean {
  return draft.kind === "flat" && (charge === null || charge.kind !== "flat" || charge.quantity_hundredths === 100);
}

/** Betrag wie der Server (`project_billing_math.charge_amount_rappen`): Menge in Hundertsteln × Preis, kaufmännisch gerundet. */
export function chargeAmountRappen(quantityHundredths: number | null, priceRappen: number | null): number | null {
  if (quantityHundredths === null || priceRappen === null) return null;
  return Math.floor((quantityHundredths * priceRappen + 50) / 100);
}

/**
 * Position von Hand anlegen oder bearbeiten (1.19, Brief 81, Mockup «Position von Hand»): Material und Spesen mit Menge ×
 * Einzelpreis (Betrag gerechnet und gesperrt), Pauschale mit Betrag direkt. Fehler am Feld unter dem Feld, Fehler des
 * Servers als Banner oben.
 */
export function ProjectChargeDialog({
  project,
  charge,
  currency,
  settings,
  onClose,
  onSaved,
}: {
  project: FinanceProjectOption;
  charge: ProjectCharge | null;
  currency: string;
  settings: InvoiceSettings | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const quantityErrorId = useId();
  const vatEnabled = Boolean(settings?.vat?.enabled);
  const vatRates = settings?.vat?.current_rates ?? [];
  const [draft, setDraft] = useState<Draft>(() => charge
    ? {
        kind: charge.kind, charge_date: charge.charge_date, description: charge.description,
        quantity: (charge.quantity_hundredths / 100).toString(), unit: charge.unit, price: (charge.unit_rappen / 100).toFixed(2),
        vat_code: charge.vat_code, billable: charge.billable,
      }
    : { kind: "material", charge_date: swissTodayIso(new Date()), description: "", quantity: "1", unit: "piece", price: "", vat_code: null, billable: true });
  const [saving, setSaving] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);

  const direct = flatDirect(draft, charge);
  const quantity = direct ? 1 : parseAmountInput(draft.quantity);
  const price = parseAmountInput(draft.price);
  const quantityHundredths = quantity === null ? null : Math.round(quantity * 100);
  const priceRappen = price === null ? null : Math.round(price * 100);
  const amount = chargeAmountRappen(quantityHundredths, priceRappen);
  const quantityInvalid = !direct && draft.quantity.trim() !== "" && (quantityHundredths === null || quantityHundredths <= 0);
  const valid = Boolean(draft.description.trim() && draft.charge_date && quantityHundredths && quantityHundredths > 0 && priceRappen !== null && priceRappen >= 0);
  const money = (rp: number | null) => (rp === null ? "–" : formatMoney(rp / 100, currency, locale));

  function setKind(kind: ProjectChargeKind) {
    setDraft((cur) => ({ ...cur, kind, unit: kind === "flat" ? "flat" : cur.unit === "flat" ? "piece" : cur.unit }));
  }

  async function save() {
    if (!valid || saving) return;
    setSaving(true);
    setServerError(null);
    const body = {
      kind: draft.kind, charge_date: draft.charge_date, description: draft.description.trim(),
      quantity_hundredths: quantityHundredths, unit: direct ? "flat" : draft.unit, unit_rappen: priceRappen,
      vat_code: vatEnabled ? draft.vat_code : null, billable: draft.billable,
    };
    try {
      if (charge) {
        await browserApiFetch(`/api/projects/${project.id}/charges/${charge.id}`, { method: "PUT", body: JSON.stringify({ ...body, lock_version: charge.lock_version }) });
      } else {
        await browserApiFetch(`/api/projects/${project.id}/charges`, { method: "POST", body: JSON.stringify(body) });
      }
      onSaved();
    } catch (error) {
      setServerError(financeErrorMessage(error, t, "projectBilling.actionFailed"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal open size="m" className="billing-charge-dialog" title={charge ? t("projectBilling.chargeEditTitle") : t("projectBilling.chargeAddTitle")}
      description={`${projectNumberLabel(project.number)} · ${project.title}`} onClose={onClose}
      footer={
        <>
          <button type="button" className="button-ghost" onClick={onClose}>{t("projectBilling.cancel")}</button>
          <button type="button" className="button-primary" onClick={() => void save()} disabled={!valid || saving}>{t("projectBilling.chargeSave")}</button>
        </>
      }>
      <div className="field-stack">
        {serverError ? <StatusBanner tone="error" message={serverError} /> : null}
        <SegmentedControl
          aria-label={t("projectBilling.colKind")}
          options={KINDS.map((kind) => ({ value: kind, label: t(`projectBilling.kind.${kind}`) }))}
          value={draft.kind}
          onChange={setKind}
        />
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("projectBilling.colDate")}</span>
            <DateInput value={draft.charge_date} onChange={(value) => setDraft({ ...draft, charge_date: value })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("projectBilling.unitLabel")}</span>
            <Select value={direct ? "flat" : draft.unit} disabled={direct} onChange={(e) => setDraft({ ...draft, unit: e.target.value as ProjectChargeUnit })}>
              {UNITS.map((unit) => <option key={unit} value={unit}>{t(`projectBilling.unit.${unit}`)}</option>)}
            </Select>
          </label>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("projectBilling.colText")}</span>
          <input value={draft.description} maxLength={200} onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
        </label>
        {direct ? (
          <label className="field-stack">
            <span className="field-label">{t("projectBilling.amountLabel", { currency })}</span>
            <input className="num" inputMode="decimal" value={draft.price} placeholder="0.00" onChange={(e) => setDraft({ ...draft, price: e.target.value })} />
          </label>
        ) : (
          <div className="billing-charge-amounts">
            <div className="field-stack">
              <label className="field-label" htmlFor={`${quantityErrorId}-qty`}>{t("projectBilling.colQuantity")}</label>
              <input id={`${quantityErrorId}-qty`} className="num" inputMode="decimal" value={draft.quantity} aria-invalid={quantityInvalid ? true : undefined}
                aria-describedby={quantityInvalid ? quantityErrorId : undefined} onChange={(e) => setDraft({ ...draft, quantity: e.target.value })} />
              {quantityInvalid ? <span className="field-error" id={quantityErrorId}>{t("projectBilling.quantityInvalid")}</span> : null}
            </div>
            <label className="field-stack">
              <span className="field-label">{t("projectBilling.priceLabel", { currency })}</span>
              <input className="num" inputMode="decimal" value={draft.price} placeholder="0.00" onChange={(e) => setDraft({ ...draft, price: e.target.value })} />
            </label>
            <LockedField label={t("projectBilling.amountLabel", { currency })} value={money(amount)} reasonId={`${quantityErrorId}-calc`} />
            <span className="visually-hidden" id={`${quantityErrorId}-calc`}>{t("projectBilling.amountCalculated")}</span>
          </div>
        )}
        {vatEnabled ? (
          <label className="field-stack">
            <span className="field-label">{t("projectBilling.vatRate")}</span>
            <Select value={draft.vat_code ?? ""} onChange={(e) => setDraft({ ...draft, vat_code: e.target.value || null })}>
              <option value="">{t("projectBilling.vatFromBilling")}</option>
              {vatRates.map((rate) => <option key={rate.code} value={rate.code}>{rate.label}</option>)}
              <option value="none">{t("projectBilling.vatNone")}</option>
            </Select>
          </label>
        ) : null}
        <Switch checked={draft.billable} onChange={(billable) => setDraft({ ...draft, billable })} label={t("projectBilling.billable")} />
      </div>
    </Modal>
  );
}
