"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { EmptyState } from "@/components/ui/empty-state";
import { LoadState } from "@/components/ui/load-state";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";

import { decidePayer, payerBadgeVariant, type PayerDecision } from "./payer-actions";
import type { PayerLink, PayerLinkList } from "./partner-types";
import { partnerErrorCode, usePartnerError } from "./partner-ui";

type Filter = "suggested" | "confirmed" | "open";

/** Sammelansicht «Zahler» (Brief Nr. 55): offene Vorschläge und bestätigte Zuordnungen aller Mitglieder.
 * Vorschläge wirken erst nach Bestätigung durch die Kasse; Mehrfachauswahl für «Bestätigen»/«Ablehnen». */
export function PayerOverview({ canWrite }: { canWrite: boolean }) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const confirm = useConfirm();
  const [filter, setFilter] = useState<Filter>("suggested");
  const [items, setItems] = useState<PayerLink[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setFailed(false);
    try {
      const list = await browserApiFetch<PayerLinkList>(`/api/finance/payers?status=${filter}`);
      setItems(list.items);
      setSelected(new Set());
    } catch {
      setFailed(true);
    }
  }, [filter]);

  useEffect(() => { setItems(null); void load(); }, [load]);

  async function decide(links: PayerLink[], action: PayerDecision) {
    if (action === "end" && !(await confirm({ message: t("payer.endQuestion", { name: links[0]?.member_name ?? "" }), confirmLabel: t("payer.end") }))) return;
    setBusy(true);
    let done = 0;
    for (const link of links) {
      try {
        await decidePayer(link, action);
        done += 1;
      } catch (err) {
        if (action === "confirm" && partnerErrorCode(err) === "payer_other_assigned") {
          showToast(t("payer.otherAssigned", { name: link.member_name }), "error");
        } else {
          showToast(errorText(err), "error");
        }
      }
    }
    setBusy(false);
    if (done) showToast(t(`payer.done.${action}`, { count: done }), "success");
    void load();
  }

  const rows = items ?? [];
  let emptyMessage: React.ReactNode = filter === "suggested" ? t("payer.empty.suggested") : (
    <EmptyState title={t("payer.emptyAllSelfTitle")} description={t("payer.emptyAllSelfDescription")} />
  );
  if (failed) emptyMessage = <LoadState failed onRetry={() => void load()} />;
  else if (items === null) emptyMessage = <LoadState failed={false} onRetry={() => void load()} />;
  const suggestions = rows.filter((link) => link.status === "suggested");
  const chosen = rows.filter((link) => selected.has(link.id));
  const allChosen = suggestions.length > 0 && suggestions.every((link) => selected.has(link.id));

  function toggle(id: string, on: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (on) next.add(id); else next.delete(id);
      return next;
    });
  }

  return (
    <section className="panel" aria-labelledby="payer-overview-title">
      <h2 id="payer-overview-title" className="partners-section-title">{t("payer.overviewTitle")}</h2>
      <p className="muted">{t("payer.overviewLead")}</p>
      <FilterTabs<Filter>
        options={[
          { value: "suggested", label: t("payer.filter.suggested") },
          { value: "confirmed", label: t("payer.filter.confirmed") },
          { value: "open", label: t("payer.filter.open") },
        ]}
        value={filter}
        onChange={setFilter}
        variant="chips"
        ariaLabel={t("payer.filter.label")}
      />
      {canWrite && chosen.length > 0 ? (
        <div className="partners-bulk" role="region" aria-label={t("payer.bulkLabel")}>
          <span>{t("payer.selected", { count: chosen.length })}</span>
          <button type="button" className="button-secondary" disabled={busy} onClick={() => void decide(chosen, "reject")}>{t("payer.reject")}</button>
          <button type="button" className="button-primary" disabled={busy} onClick={() => void decide(chosen, "confirm")}>{t("payer.confirm")}</button>
        </div>
      ) : null}
      <DataTable
        columns={[
          ...(canWrite ? [{
            key: "select", label: t("payer.selectAll"),
            header: suggestions.length ? (
              <input type="checkbox" aria-label={t("payer.selectAll")} checked={allChosen}
                onChange={(event) => setSelected(event.target.checked ? new Set(suggestions.map((l) => l.id)) : new Set())} />
            ) : <span className="visually-hidden">{t("payer.selectAll")}</span>,
          }] : []),
          t("payer.columns.member"),
          t("payer.columns.payer"),
          t("payer.columns.status"),
          t("payer.columns.source"),
          t("payer.columns.validFrom"),
          ...(canWrite ? [{ key: "actions", label: t("columns.actions"), header: <span className="visually-hidden">{t("columns.actions")}</span> }] : []),
        ]}
        emptyMessage={emptyMessage}
      >
        {rows.map((link) => (
          <tr key={link.id} data-testid="payer-row">
            {canWrite ? (
              <td>
                {link.status === "suggested" ? (
                  <input type="checkbox" checked={selected.has(link.id)} aria-label={t("payer.selectRow", { name: link.member_name })}
                    onChange={(event) => toggle(link.id, event.target.checked)} />
                ) : null}
              </td>
            ) : null}
            <td>{link.member_id ? <Link href={`/participants/${link.member_id}`} className="partner-link">{link.member_name}</Link> : link.member_name}</td>
            <td><Link href={`/partners/${link.partner_id}`} className="partner-link">{link.partner_name}</Link></td>
            <td><Badge variant={payerBadgeVariant(link.status)}>{t(`payer.status.${link.status}`)}</Badge></td>
            <td>{t(`payer.source.${link.source === "hitobito" ? "hitobito" : "manual"}`)}</td>
            <td className="num">{formatDate(link.valid_from)}</td>
            {canWrite ? (
              <td className="table-actions">
                {link.status === "suggested" ? (
                  <>
                    <button type="button" className="button-secondary" disabled={busy} onClick={() => void decide([link], "confirm")}>{t("payer.confirm")}</button>
                    <button type="button" className="button-ghost" disabled={busy} onClick={() => void decide([link], "reject")}>{t("payer.reject")}</button>
                  </>
                ) : link.status === "confirmed" ? (
                  <button type="button" className="button-ghost" disabled={busy} onClick={() => void decide([link], "end")}>{t("payer.end")}</button>
                ) : null}
              </td>
            ) : null}
          </tr>
        ))}
      </DataTable>
    </section>
  );
}
