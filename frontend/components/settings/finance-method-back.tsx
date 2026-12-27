"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { FinanceBook, MethodBackCheck } from "@/types/api";

const KNOWN_ERRORS = new Set(["blocked", "not_understood", "already_cashbook", "already_planned", "not_planned", "book_archived"]);

function errorCode(error: unknown): string {
  return error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail
    ? String((error.detail as { code: unknown }).code)
    : "";
}

/**
 * «Doppelte Buchhaltung → Kassenbuch» (1.19, Mockup Nr. 91 Fassung 2): nur auf einen Jahresbeginn (sofort, wenn das
 * laufende Jahr noch keine Buchung der doppelten Buchhaltung hat, sonst geplant auf das nächste Geschäftsjahr), Prüfliste
 * was entgegensteht (blockiert bis erledigt), Folgen in zwei Sätzen, Pflicht-Häkchen «Ich habe verstanden». Der Server
 * prüft alles erneut; nichts wird umgebucht.
 */
export function MethodBackModal({ book, onClose, onDone }: { book: FinanceBook | null; onClose: () => void; onDone: () => void }) {
  const t = useTranslations("finances.books.methodBack");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const showToast = useToast();
  const [check, setCheck] = useState<MethodBackCheck | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [understood, setUnderstood] = useState(false);
  const [busy, setBusy] = useState(false);
  const money = (rappen: number) => formatMoney(rappen / 100, book?.currency ?? "CHF", locale, { currencyFirst: true });

  useEffect(() => {
    if (!book) return;
    let active = true;
    setCheck(null);
    setFailed(null);
    setUnderstood(false);
    browserApiFetch<MethodBackCheck>(`/api/finance/books/${book.id}/method-back`)
      .then((data) => { if (active) setCheck(data); })
      .catch((error: unknown) => {
        if (!active) return;
        const code = errorCode(error);
        setFailed(KNOWN_ERRORS.has(code) ? t(`errors.${code}`) : t("errors.generic"));
      });
    return () => { active = false; };
    // Nur bei einem anderen Buch neu prüfen (t ändert die Identität nicht den Inhalt)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [book?.id]);

  async function submit() {
    if (!book || busy) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<MethodBackCheck>(`/api/finance/books/${book.id}/method-back`, {
        method: "POST", body: JSON.stringify({ understood }),
      });
      showToast(result.planned ? t("planned", { date: formatDate(result.effective_from) }) : t("done"), "success");
      onDone();
    } catch (error) {
      const code = errorCode(error);
      showToast(KNOWN_ERRORS.has(code) ? t(`errors.${code}`) : t("errors.generic"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function cancelPlan() {
    if (!book || busy) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/finance/books/${book.id}/method-back`, { method: "DELETE" });
      showToast(t("cancelled"), "success");
      onDone();
    } catch (error) {
      const code = errorCode(error);
      showToast(KNOWN_ERRORS.has(code) ? t(`errors.${code}`) : t("errors.generic"), "error");
    } finally {
      setBusy(false);
    }
  }

  const planned = check?.planned ?? false;
  return (
    <Modal
      open={book !== null}
      size="l"
      title={t("title", { book: book?.name ?? "" })}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{tCommon("cancel")}</button>
          {planned ? (
            <button type="button" className="button-danger" disabled={busy} onClick={() => void cancelPlan()}>{t("cancelPlan")}</button>
          ) : (
            <button type="button" className="button-primary" disabled={busy || !check || !check.allowed || !understood} onClick={() => void submit()}>
              {check && !check.immediate ? t("submitPlan") : t("submit")}
            </button>
          )}
        </div>
      }
    >
      {failed ? <StatusBanner tone="error" message={failed} /> : null}
      {!failed && !check ? <p className="muted">{t("loading")}</p> : null}
      {check ? (
        <div className="grid method-back">
          {planned ? (
            <StatusBanner tone={check.allowed ? "info" : "warning"} message={t("plannedState", { date: formatDate(check.effective_from) })} />
          ) : check.immediate ? (
            <StatusBanner tone="info" message={t("effectiveNow", { date: formatDate(check.effective_from), year: check.effective_label })} />
          ) : (
            <StatusBanner tone="warning" message={t("effectiveNext", { date: formatDate(check.effective_from), year: check.effective_label })} />
          )}
          <section aria-labelledby="method-back-checks">
            <h3 id="method-back-checks" className="field-label">{t("checksTitle")}</h3>
            <ul className="method-back-checks">
              {check.blockers.map((blocker) => (
                <li key={blocker.code} className="method-back-check method-back-check-blocked">
                  <strong>{t(`blockers.${blocker.code}`, { count: blocker.count, amount: money(blocker.amount_rappen) })}</strong>
                  {blocker.details.length ? <span className="muted"> {blocker.details.join(", ")}</span> : null}
                </li>
              ))}
              {check.blockers.length === 0 ? <li className="method-back-check method-back-check-ok">{t("nothingBlocks")}</li> : null}
              <li className="method-back-check">{t("closedYears", { count: check.closed_years })}</li>
              {check.open_years_before > 0 ? <li className="method-back-check">{t("openYearsBefore", { count: check.open_years_before })}</li> : null}
            </ul>
          </section>
          {!check.allowed ? <StatusBanner tone="warning" message={t("blockedHint")} /> : null}
          <p>{t("consequences", { date: formatDate(check.effective_from) })}</p>
          {!planned ? (
            <label className="checkbox-row">
              <input type="checkbox" checked={understood} disabled={!check.allowed} onChange={(event) => setUnderstood(event.target.checked)} />
              <span>{t("understood")}</span>
            </label>
          ) : null}
        </div>
      ) : null}
    </Modal>
  );
}
