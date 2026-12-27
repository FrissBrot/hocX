"use client";

import type { ReactNode } from "react";
import { useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";

import { BookSwitcher } from "@/components/finances/book-switcher";
import { RouteTabs } from "@/components/ui/route-tabs";
import { financeTabs } from "@/components/ui/section-tabs";
import { DocsLink } from "@/components/ui/help-popover";
import { resolveActiveBook } from "@/lib/finances/book";
import { useAccountingEnabled } from "@/lib/accounting";
import { useFinesEnabled } from "@/lib/fines";
import { useInvoicingEnabled, useProjectBillingEnabled, useSupplierInvoicesEnabled } from "@/lib/invoicing";
import type { FinanceBook } from "@/types/api";

type Props = {
  /** Aktiver Reiter: /finances = «Konten», /fines = «Bussen», /finances/years = «Jahre» (1.13),
   * /finances/reports = «Berichte» (F3, 1.18), /finances/invoices = «Rechnungen» (F4, 1.18). */
  active: "/finances" | "/fines" | "/finances/years" | "/finances/reports" | "/finances/budget" | "/finances/project-budget" | "/finances/task-package-budget" | "/finances/invoices" | "/finances/dues" | "/finances/bank" | "/finances/accounts" | "/finances/journal" | "/finances/assets" | "/finances/handover" | "/finances/payment-orders" | "/finances/supplier-invoices" | "/finances/archive" | "/finances/project-billing";
  /** Reiter «Konten» nur mit finances.read (die Route /finances prüft es selbst). */
  showAccountsTab: boolean;
  /** Zähler am Reiter «Bussen»: Anzahl offener Bussen (null = unbekannt, kein Abzeichen). */
  openCount: number | null;
  lead: ReactNode;
  /** Zusatz hinter dem Titel, z. B. Hilfe-Popover. */
  titleExtra?: ReactNode;
  /** Aktionen rechts im Kopf, z. B. «+ Busse». */
  actions?: ReactNode;
  /** Finanzbücher der Organisation (FB, 1.18): Umschalter + Buchname ab dem zweiten Buch. */
  books?: FinanceBook[];
};

/**
 * Gemeinsamer Kopf der Seite «Kasse» (Design «Kasse und Bussen v2»): Titel, Lead je Reiter mit
 * Link zur Hilfe und die Reiter «Konten» / «Bussen». Die Reiter sind weiterhin eigene Routen
 * (RouteTabs), damit bestehende Links, Suche, Seitenleiste und Rechteprüfung unverändert bleiben.
 */
export function KasseHeader({ active, showAccountsTab, openCount, lead, titleExtra, actions, books }: Props) {
  const t = useTranslations("finances");
  const tNav = useTranslations("nav");
  const searchParams = useSearchParams() ?? new URLSearchParams();
  // Buch-Umschalter und Buchname erst ab dem zweiten (nicht archivierten) Buch (FB, 1.18); das aktive
  // Buch (auch beim einzigen) steuert die doppischen Reiter.
  const activeBooks = (books ?? []).filter((book) => !book.is_archived);
  const hasSwitcher = activeBooks.length > 1;
  const activeBook = resolveActiveBook(activeBooks, searchParams.get("book"));
  const currentBook = hasSwitcher ? activeBook : null;
  const accountingEnabled = useAccountingEnabled();
  // Doppische Reiter (Kontenplan, Journal, Berichte) nur mit eingeschalteter Buchhaltung UND aktivem
  // Buch «method=double» (F-Journal, 1.18). Ohne Buch-Angabe (Seiten, die keine Bücher laden) genügt
  // der Buchhaltungs-Schalter wie bisher.
  // Nach einem Rückweg aufs Kassenbuch (1.19, cashbook_since) bleiben Journal und Berichte der früheren, doppelt
  // geführten Jahre lesbar; Journalbuchungen ab dem Stichtag lehnt der Server ab (HX030).
  const showDouble = accountingEnabled && (activeBook ? activeBook.method === "double" || Boolean(activeBook.cashbook_since) : true);
  // Reiter «Bussen» nur mit eingeschaltetem Bussen-System (1.15); «Rechnungen» nur mit Feature
  // «invoicing» (F4); Bankabgleich (F6) mit Buchhaltung.
  const tabs = financeTabs(tNav, useFinesEnabled(), showDouble, useInvoicingEnabled(), accountingEnabled, useSupplierInvoicesEnabled(), useProjectBillingEnabled())
    // Alle Reiter ausser «Bussen» brauchen finances.read (die Routen prüfen es selbst)
    .filter((tab) => showAccountsTab || tab.href === "/fines")
    .map((tab) => (tab.href === "/fines" ? { ...tab, count: openCount } : tab));
  return (
    <div className="kasse-head">
      <div className="page-header">
        <div>
          <h1 className="page-title">
            {t("kasse.title")}
            {currentBook ? <span className="muted"> · {currentBook.name}</span> : null}
            {titleExtra ? <> {titleExtra}</> : null}
          </h1>
          <p className="muted kasse-lead">
            {lead} <DocsLink page="finanzen">{t("kasse.helpLink")}</DocsLink>
          </p>
        </div>
        {hasSwitcher || actions ? (
          <div className="kasse-head-actions">
            {hasSwitcher ? <BookSwitcher books={activeBooks} /> : null}
            {actions}
          </div>
        ) : null}
      </div>
      <RouteTabs tabs={tabs} activeHref={active} />
    </div>
  );
}
