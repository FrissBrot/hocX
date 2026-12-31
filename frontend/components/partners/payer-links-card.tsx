"use client";

import "@/app/styles/partners.css";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { LoadState } from "@/components/ui/load-state";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";

import { decidePayer, payerBadgeVariant, type PayerDecision } from "./payer-actions";
import { PayerAssignDialog } from "./payer-assign-dialog";
import type { PayerLink, PayerLinkList } from "./partner-types";
import { PartnerCard, usePartnerError } from "./partner-ui";

const SHOWN = 3;

function PayerIcon() {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M4 7h11l-3-3M20 17H9l3 3" />
    </svg>
  );
}

/** Zahler-Zuordnung als Karte (Brief Nr. 55). Am Mitglied: «Rechnungen gehen an» mit «Zahler ändern».
 * Am Geschäftspartner: «Zahlt für» (nur Rolle Debitor) mit «Mitglied hinzufügen». Lesen braucht
 * finances.read + partners.read, Ändern finances.manage (die Seite reicht canWrite durch). */
export function PayerLinksCard({ member, partner, canWrite, onChanged, title, children }: {
  member?: { id: string; name: string };
  partner?: { id: string; name: string; archived: boolean };
  canWrite: boolean;
  onChanged?: () => void;
  /** Eigener Kartentitel (Personenseite: «Beiträge und Rechnungen», Mockup Nr. 96) */
  title?: string;
  /** Weitere Inhalte unter der Zahler-Zeile (Personenseite: Beiträge und offene Summe) */
  children?: React.ReactNode;
}) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const confirm = useConfirm();
  const [items, setItems] = useState<PayerLink[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [dialog, setDialog] = useState(false);
  const [all, setAll] = useState(false);
  const query = member ? `member_id=${encodeURIComponent(member.id)}` : `partner_id=${encodeURIComponent(partner?.id ?? "")}`;

  const load = useCallback(async () => {
    setFailed(false);
    try {
      setItems((await browserApiFetch<PayerLinkList>(`/api/finance/payers?${query}`)).items);
    } catch {
      setFailed(true);
    }
  }, [query]);

  useEffect(() => { void load(); }, [load]);

  async function decide(link: PayerLink, action: PayerDecision) {
    if (action === "end" && !(await confirm({ message: t("payer.endQuestion", { name: link.member_name }), confirmLabel: t("payer.end") }))) return;
    try {
      await decidePayer(link, action);
      showToast(t(`payer.done.${action}`, { count: 1 }), "success");
      void load();
      onChanged?.();
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  const open = (items ?? []).filter((link) => link.status === "confirmed" || link.status === "suggested");
  const history = (items ?? []).filter((link) => link.status === "ended");
  const confirmed = open.find((link) => link.status === "confirmed") ?? null;
  // Personenseite: der bestätigte Zahler steht in der Zeile oben, darunter nur offene Vorschläge
  const listed = member ? open.filter((link) => link.status === "suggested") : open;
  const visible = all ? listed : listed.slice(0, SHOWN);
  const id = member ? "person-payer" : "partner-pays-for";

  const actions = canWrite && !partner?.archived ? (
    member ? (
      <button type="button" className="button-secondary button-ghost" onClick={() => setDialog(true)} data-help-id="participants.payer">{t("payer.change")}</button>
    ) : (
      <button type="button" className="button-secondary button-ghost" onClick={() => setDialog(true)}>{t("payer.addMember")}</button>
    )
  ) : null;

  return (
    <PartnerCard id={id} icon={<PayerIcon />} title={title ?? (member ? t("payer.memberCardTitle") : t("payer.partnerCardTitle"))} actions={actions} testId={id}>
      {items === null || failed ? (
        <LoadState failed={failed} onRetry={() => void load()} />
      ) : (
        <>
          {member ? (
            <div className="payer-line" data-testid="person-payer-line">
              <span className="partner-contact-main">
                <span>
                  {t("payer.goesToLabel")}{" "}
                  {confirmed ? (
                    <Link href={`/partners/${confirmed.partner_id}`} className="partner-link"><strong>{confirmed.partner_name}</strong></Link>
                  ) : <strong>{t("payer.selfName", { name: member.name })}</strong>}
                </span>
                <span className="partner-name-sub">
                  {confirmed ? t("payer.confirmedSince", { date: formatDate(confirmed.valid_from) }) : t("payer.withoutPayer")}
                </span>
              </span>
              {confirmed ? <Badge variant="success">{t("payer.status.confirmed")}</Badge> : null}
            </div>
          ) : open.length === 0 ? (
            <p className="muted">{t("payer.nobody")}</p>
          ) : null}
          {listed.length > 0 ? (
            <ul className="partner-rows">
              {visible.map((link) => (
                <li key={link.id} className="partner-row">
                  <span className="partner-row-main">
                    {member ? (
                      <Link href={`/partners/${link.partner_id}`} className="partner-link">{link.partner_name}</Link>
                    ) : link.member_id ? (
                      <Link href={`/participants/${link.member_id}`} className="partner-link">{link.member_name}</Link>
                    ) : link.member_name}
                    <Badge variant={payerBadgeVariant(link.status)}>{t(`payer.status.${link.status}`)}</Badge>
                    <span className="muted num">{t("payer.validFromShort", { date: formatDate(link.valid_from) })}</span>
                  </span>
                  {canWrite ? (
                    <span className="table-actions">
                      {link.status === "suggested" ? (
                        <>
                          <button type="button" className="button-secondary" onClick={() => void decide(link, "confirm")}>{t("payer.confirm")}</button>
                          <button type="button" className="button-ghost" onClick={() => void decide(link, "reject")}>{t("payer.reject")}</button>
                        </>
                      ) : (
                        <button type="button" className="button-ghost" onClick={() => void decide(link, "end")}>{t("payer.end")}</button>
                      )}
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          {!all && listed.length > SHOWN ? (
            <button type="button" className="button-ghost" onClick={() => setAll(true)}>{t("payer.showAll", { count: listed.length })}</button>
          ) : null}
          {history.length > 0 ? <p className="muted">{t("payer.endedCount", { count: history.length })}</p> : null}
          {partner ? <p className="field-help">{t("payer.perChild")}</p> : null}
          {children}
          {member ? null : <p className="pp-foot"><span>{t("payer.futureOnly")}</span></p>}
        </>
      )}
      {dialog ? (
        <PayerAssignDialog
          member={member}
          current={member ? confirmed : null}
          partner={partner ? { id: partner.id, name: partner.name } : undefined}
          onClose={() => setDialog(false)}
          onSaved={() => { setDialog(false); void load(); onChanged?.(); }}
        />
      ) : null}
    </PartnerCard>
  );
}
