"use client";

import { useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

import { decidePayer } from "./payer-actions";

import type { PartnerListResponse, PayerLink } from "./partner-types";
import { partnerErrorCode, usePartnerError } from "./partner-ui";

type Option = { id: string; label: string };

/** Dialog M «Zahler für {Mitglied}» bzw. «Zahlt für …» (Brief Nr. 55). Entweder ist das Mitglied fest
 * (Personenseite: Zahler wählen) oder der Partner (Detailseite: Mitglied wählen). Festlegen = bestätigt;
 * gilt für künftige Rechnungen. Hat das Mitglied schon einen Zahler, fragt der Dialog vor dem Ersetzen. */
export function PayerAssignDialog({ member, partner, current, onClose, onSaved }: {
  member?: { id: string; name: string };
  partner?: { id: string; name: string };
  /** Bestätigter Zahler des Mitglieds: «… zahlt wieder selbst» beendet ihn (Mockup Nr. 55) */
  current?: PayerLink | null;
  onClose: () => void;
  onSaved: (link: PayerLink) => void;
}) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const confirm = useConfirm();
  const [options, setOptions] = useState<Option[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [validFrom, setValidFrom] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pickLabelId = useId();

  useEffect(() => {
    if (member) {
      // Zahler: aktive Geschäftspartner mit Rolle Debitor
      browserApiFetch<PartnerListResponse>("/api/partners?role=debtor&status=active&limit=200")
        .then((list) => setOptions(list.items.filter((p) => p.member_id !== member.id).map((p) => ({ id: p.id, label: p.display_name }))))
        .catch(() => setOptions([]));
    } else {
      // Mitglied: wählbare Personen der Kasse (nur Namen, keine Kontaktdaten)
      browserApiFetch<{ id: string; display_name: string }[]>("/api/finance/invoices/recipients")
        .then((rows) => setOptions(rows.map((r) => ({ id: r.id, label: r.display_name }))))
        .catch(() => setOptions([]));
    }
  }, [member]);

  async function save(replace = false): Promise<void> {
    if (!selected) return;
    setBusy(true);
    setError(null);
    try {
      const body = {
        member_id: member?.id ?? selected,
        partner_id: partner?.id ?? selected,
        valid_from: validFrom || null,
        replace,
      };
      const link = await browserApiFetch<PayerLink>("/api/finance/payers", { method: "POST", body: JSON.stringify(body) });
      showToast(t("payer.saved"), "success");
      onSaved(link);
    } catch (err) {
      if (!replace && partnerErrorCode(err) === "payer_other_assigned") {
        setBusy(false);
        const ok = await confirm({ message: t("payer.replaceQuestion"), confirmLabel: t("payer.replaceConfirm") });
        if (ok) return save(true);
        return;
      }
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function paysSelf() {
    if (!current || !member) return;
    if (!(await confirm({ message: t("payer.endQuestion", { name: member.name }), confirmLabel: t("payer.end") }))) return;
    setBusy(true);
    try {
      const ended = await decidePayer(current, "end");
      showToast(t("payer.done.end"), "success");
      onSaved(ended);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const title = member ? t("payer.dialogTitleMember", { name: member.name }) : t("payer.dialogTitlePartner", { name: partner?.name ?? "" });
  return (
    <Modal
      open
      size="m"
      title={title}
      description={member ? t("payer.dialogLeadMember") : t("payer.dialogLead")}
      onClose={onClose}
      footerStart={current && member ? (
        <button type="button" className="button-ghost" disabled={busy} onClick={() => void paysSelf()} data-testid="payer-pays-self">
          {t("payer.paysSelf", { name: member.name })}
        </button>
      ) : undefined}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("form.cancel")}</button>
          <button type="submit" form="payer-assign-form" className="button-primary" disabled={busy || !selected} data-testid="payer-assign-submit">
            {t("payer.save")}
          </button>
        </div>
      }
    >
      <form id="payer-assign-form" className="partner-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="field-stack">
          <span className="field-label" id={pickLabelId}>{member ? t("payer.payerLabel") : t("payer.memberLabel")} <span aria-hidden="true">*</span></span>
          <SearchableSelect<Option, string>
            options={options ?? []}
            getId={(o) => o.id}
            getLabel={(o) => o.label}
            value={selected}
            onChange={(o) => setSelected(o?.id ?? null)}
            placeholder={options === null ? t("form.loading") : t("payer.choose")}
            emptyLabel={member ? t("payer.noDebtors") : t("payer.noMembers")}
            triggerProps={{ "aria-labelledby": pickLabelId }}
          />
          {member ? <span className="field-help">{t("payer.payerHelp")}</span> : null}
        </div>
        <label className="field-stack">
          <span className="field-label">{t("payer.validFrom")}</span>
          <DateInput value={validFrom} onChange={setValidFrom} />
          <span className="field-help">{t("payer.validFromHelp")}</span>
        </label>
        <StatusBanner tone="info" title={t("payer.futureTitle")} message={t("payer.futureBody")} />
      </form>
    </Modal>
  );
}
