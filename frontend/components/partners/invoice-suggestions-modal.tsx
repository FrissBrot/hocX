"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";

import type { InvoiceSuggestion, InvoiceSuggestionList, PartnerKind } from "./partner-types";
import { ProtectedAddress, usePartnerError } from "./partner-ui";

/** Einfache Vermutung für die Vorauswahl «Firma / Person»: Rechtsform im Namen. */
const ORG_HINT = /\b(ag|gmbh|sa|sàrl|sarl|sagl|genossenschaft|verein|stiftung|kg|klg)\b/i;

/** Dialog L «Aus bisherigen Rechnungen übernehmen» (Brief Nr. 62, Entscheid E6 b): eingetippte Empfänger
 * zum Anhaken, nichts automatisch. Alte Rechnungen bleiben unverändert und werden nicht verknüpft. Was einem
 * bestehenden Partner ähnelt, ist nicht vorgewählt. Übernehmen braucht das Kontaktdaten-Recht. */
export function InvoiceSuggestionsModal({ onClose, onAdopted }: { onClose: () => void; onAdopted: (count: number) => void }) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const [list, setList] = useState<InvoiceSuggestionList | null>(null);
  const [failed, setFailed] = useState(false);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [kinds, setKinds] = useState<Record<string, PartnerKind>>({});
  const [busy, setBusy] = useState(false);

  async function load() {
    setFailed(false);
    try {
      const result = await browserApiFetch<InvoiceSuggestionList>("/api/partners/invoice-suggestions");
      setList(result);
      setChosen(new Set(result.can_adopt ? result.items.filter((s) => !s.similar_id).map((s) => s.key) : []));
      setKinds(Object.fromEntries(result.items.map((s) => [s.key, ORG_HINT.test(s.name) ? "organization" : "person"])));
    } catch {
      setFailed(true);
    }
  }
  useEffect(() => { void load(); }, []);

  function toggle(key: string, on: boolean) {
    setChosen((current) => {
      const next = new Set(current);
      if (on) next.add(key); else next.delete(key);
      return next;
    });
  }

  async function adopt() {
    setBusy(true);
    try {
      const items = [...chosen].map((key) => ({ key, kind: kinds[key] ?? "person" }));
      const result = await browserApiFetch<{ created: number }>("/api/partners/invoice-suggestions/adopt", { method: "POST", body: JSON.stringify({ items }) });
      showToast(t("suggestions.adopted", { count: result.created }), "success");
      onAdopted(result.created);
    } catch (err) {
      showToast(errorText(err), "error");
    } finally {
      setBusy(false);
    }
  }

  async function dismiss(item: InvoiceSuggestion) {
    try {
      await browserApiFetch("/api/partners/invoice-suggestions/dismiss", { method: "POST", body: JSON.stringify({ keys: [item.key] }) });
      setList((current) => (current ? { ...current, items: current.items.filter((s) => s.key !== item.key) } : current));
      toggle(item.key, false);
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  const items = list?.items ?? [];
  const canAdopt = Boolean(list?.can_adopt);
  return (
    <Modal
      open
      size="l"
      title={t("suggestions.title")}
      description={t("suggestions.lead")}
      onClose={onClose}
      footerStart={<span className="muted">{t("suggestions.selected", { count: chosen.size })}</span>}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("suggestions.later")}</button>
          {canAdopt ? (
            <button type="button" className="button-primary" disabled={busy || chosen.size === 0} onClick={() => void adopt()} data-testid="suggestions-adopt">
              {t("suggestions.adopt", { count: chosen.size })}
            </button>
          ) : null}
        </div>
      }
    >
      <div className="partner-form">
        <StatusBanner tone="info" message={t("suggestions.unchanged")} />
        {list && !canAdopt ? <StatusBanner tone="info" message={t("suggestions.needsRight")} /> : null}
        {list === null || failed ? <LoadState failed={failed} onRetry={() => void load()} /> : items.length === 0 ? (
          <p className="muted">{t("suggestions.empty")}</p>
        ) : (
          <ul className="partner-rows">
            {items.map((item) => (
              <li key={item.key} className="partner-row partner-suggestion" data-testid="partner-suggestion">
                <label className="checkbox-row partner-role-option">
                  <input type="checkbox" checked={chosen.has(item.key)} disabled={!canAdopt} onChange={(e) => toggle(item.key, e.target.checked)} />
                  <span>
                    <strong>{item.name}</strong>
                    <span className="muted">
                      {item.address_hidden ? (item.has_address ? <ProtectedAddress /> : t("protected.absent"))
                        : [item.street, [item.postal_code, item.town].filter(Boolean).join(" ")].filter(Boolean).join(", ") || t("protected.absent")}
                    </span>
                    <span className="field-help">
                      {t("suggestions.count", { count: item.count, date: item.last_issue_date ? formatDate(item.last_issue_date) : "–" })}
                    </span>
                    {item.variants.length ? (
                      <details>
                        <summary>{t("suggestions.variants", { count: item.variants.length })}</summary>
                        <ul>{item.variants.map((v) => <li key={v}>{v}</li>)}</ul>
                      </details>
                    ) : null}
                    {item.similar_id ? (
                      <span className="field-help">
                        {t("suggestions.similar")}{" "}
                        <Link href={`/partners/${item.similar_id}`} className="partner-link">{item.similar_name}</Link>
                      </span>
                    ) : null}
                  </span>
                </label>
                <span className="partner-row-main">
                  <SegmentedControl<PartnerKind>
                    options={[{ value: "organization", label: t("kind.organization") }, { value: "person", label: t("kind.person") }]}
                    value={kinds[item.key] ?? "person"}
                    onChange={(kind) => setKinds((k) => ({ ...k, [item.key]: kind }))}
                    aria-label={t("form.kindLabel")}
                  />
                  <button type="button" className="button-ghost" onClick={() => void dismiss(item)}>{t("suggestions.dismiss")}</button>
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Modal>
  );
}
