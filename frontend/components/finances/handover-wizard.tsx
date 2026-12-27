"use client";

import { FormEvent, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { formatDate, formatDateTime, formatMoney } from "@/lib/utils/format";
import type { CashHandover } from "@/types/api";
import { swissDateToday } from "@/lib/utils/participant-membership";

const STEPS = ["setup", "review", "confirm"] as const;
type Step = (typeof STEPS)[number];

function todayISO(): string {
  return swissDateToday();
}

/**
 * Kassenübergabe-Assistent (Paket 6, 1.18): geführter Ablauf
 *   Starten (Stichtag, Parteien) → Stand prüfen (Saldo je Geldkonto, Abweichung, Bemerkung)
 *   → beide bestätigen → eingefrorener Übergabe-Beleg.
 * Der Snapshot wird beim Anlegen eingefroren; nach beidseitiger Bestätigung ist er unveränderlich.
 * Feste Dialoghöhe (nur der Inhalt scrollt), damit Reiter und Buttons nicht springen.
 */
export function HandoverWizard({
  bookId,
  currency,
  existingId,
  canManage,
  onClose,
  onChanged,
}: {
  bookId: string | null;
  currency: string;
  existingId: string | null;
  canManage: boolean;
  onClose: () => void;
  onChanged: () => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  const [step, setStep] = useState<Step>(existingId ? "review" : "setup");
  const [handover, setHandover] = useState<CashHandover | null>(null);
  const [asOf, setAsOf] = useState(todayISO);
  const [outgoing, setOutgoing] = useState("");
  const [incoming, setIncoming] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!existingId) return;
    browserApiFetch<CashHandover>(`/api/finance/handovers/${existingId}`)
      .then((data) => {
        setHandover(data);
        setNote(data.note ?? "");
        setStep(data.status === "open" ? "review" : "confirm");
      })
      .catch((error) => showToast(financeErrorMessage(error, t, "handover.loadFailed"), "error"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [existingId]);

  const setupValid = asOf !== "";
  const readOnly = !canManage || (handover?.status ?? "open") !== "open";

  async function createHandover() {
    if (!setupValid || busy) return;
    setBusy(true);
    try {
      const created = await browserApiFetch<CashHandover>(withBook("/api/finance/handovers", bookId), {
        method: "POST",
        body: JSON.stringify({
          as_of_date: asOf,
          outgoing_name: outgoing.trim() || null,
          incoming_name: incoming.trim() || null,
          note: note.trim() || null,
        }),
      });
      setHandover(created);
      setStep("review");
      onChanged();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "handover.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function saveNote() {
    if (!handover || readOnly) return;
    try {
      const updated = await browserApiFetch<CashHandover>(`/api/finance/handovers/${handover.id}`, {
        method: "PATCH",
        body: JSON.stringify({ note: note.trim() || null }),
      });
      if (updated) setHandover(updated);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "handover.saveFailed"), "error");
    }
  }

  async function refresh() {
    if (!handover || busy) return;
    setBusy(true);
    try {
      const updated = await browserApiFetch<CashHandover>(`/api/finance/handovers/${handover.id}/refresh`, { method: "POST" });
      setHandover(updated);
      showToast(t("handover.refreshed"), "success");
      onChanged();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "handover.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function confirmSide(side: "outgoing" | "incoming") {
    if (!handover || busy) return;
    setBusy(true);
    try {
      const updated = await browserApiFetch<CashHandover>(`/api/finance/handovers/${handover.id}/confirm`, {
        method: "POST",
        body: JSON.stringify({ side }),
      });
      setHandover(updated);
      onChanged();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "handover.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function cancelHandover() {
    if (!handover || busy) return;
    setBusy(true);
    try {
      const updated = await browserApiFetch<CashHandover>(`/api/finance/handovers/${handover.id}/cancel`, { method: "POST" });
      setHandover(updated);
      onChanged();
      onClose();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "handover.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (step === "setup") void createHandover();
    else if (step === "review") {
      void saveNote();
      setStep("confirm");
    }
  }

  const stepIndex = STEPS.indexOf(step);
  const visibleSteps = existingId ? STEPS.filter((s) => s !== "setup") : STEPS;
  const statusBadge = (status: CashHandover["status"]) => (
    <Badge variant={status === "confirmed" ? "success" : status === "cancelled" ? "neutral" : "info"}>
      {t(`handover.status.${status}`)}
    </Badge>
  );
  // Snapshot-Tabelle je Geldkonto (eingefrorener Stand; bei offener Übergabe zusätzlich aktueller
  // Stand und Abweichung). In «Stand prüfen» und «Bestätigen» gleich dargestellt.
  const renderBalances = (h: CashHandover) => {
    const showLive = h.status === "open";
    return (
      <table className="data-table handover-table">
        <thead>
          <tr>
            <th>{t("handover.colAccount")}</th>
            <th className="num num-end">{t("handover.colFrozen")}</th>
            {showLive ? <th className="num num-end">{t("handover.colLive")}</th> : null}
            {showLive ? <th className="num num-end">{t("handover.colDrift")}</th> : null}
          </tr>
        </thead>
        <tbody>
          {h.lines.length === 0 ? (
            <tr><td colSpan={showLive ? 4 : 2} className="muted">{t("handover.noAccounts")}</td></tr>
          ) : (
            h.lines.map((line) => (
              <tr key={line.line_id}>
                <td>{line.account_name}</td>
                <td className="num num-end">{money(line.balance_rappen)}</td>
                {showLive ? <td className="num num-end muted">{money(line.live_balance_rappen)}</td> : null}
                {showLive ? (
                  <td className={`num num-end${line.drift_rappen !== 0 ? " handover-drift" : ""}`}>
                    {line.drift_rappen === 0 ? "–" : money(line.drift_rappen)}
                  </td>
                ) : null}
              </tr>
            ))
          )}
        </tbody>
      </table>
    );
  };

  return (
    <Modal
      open
      size="l"
      title={t("handover.wizardTitle")}
      className="handover-wizard-modal"
      hideCloseButton
      onClose={onClose}
    >
      <ModalSaveForm className="handover-wizard-form" onSubmit={onSubmit}>
        <div className="handover-wizard-main">
          <ol className="handover-steps" aria-label={t("handover.steps")}>
            {visibleSteps.map((key) => {
              const index = STEPS.indexOf(key);
              return (
                <li key={key}>
                  <span className="handover-step" aria-current={index === stepIndex ? "step" : undefined} data-done={index < stepIndex ? "true" : undefined}>
                    {t(`handover.step.${key}`)}
                  </span>
                </li>
              );
            })}
          </ol>

          {step === "setup" ? (
            <div className="handover-wizard-body">
              <p className="muted">{t("handover.setupLead")}</p>
              <label className="field-stack">
                <span className="field-label">{t("handover.asOfDate")}</span>
                <DateInput value={asOf} onChange={setAsOf} />
              </label>
              <div className="handover-party-grid">
                <label className="field-stack">
                  <span className="field-label">{t("handover.outgoing")}</span>
                  <input value={outgoing} maxLength={200} onChange={(e) => setOutgoing(e.target.value)} placeholder={t("handover.outgoingPlaceholder")} autoFocus />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("handover.incoming")}</span>
                  <input value={incoming} maxLength={200} onChange={(e) => setIncoming(e.target.value)} placeholder={t("handover.incomingPlaceholder")} />
                </label>
              </div>
            </div>
          ) : null}

          {step === "review" && handover ? (
            <div className="handover-wizard-body">
              <div className="handover-meta">
                <div className="handover-preview">
                  <span>{t("handover.asOfDate")} <strong>{formatDate(handover.as_of_date)}</strong></span>
                  <span className="muted">{`${handover.outgoing_name ?? t("handover.unnamed")} → ${handover.incoming_name ?? t("handover.unnamed")}`}</span>
                </div>
                {statusBadge(handover.status)}
              </div>
              {handover.has_drift ? (
                <StatusBanner tone="warning" message={t("handover.driftWarning")} />
              ) : null}
              {renderBalances(handover)}
              {handover.totals.length > 0 ? (
                <dl className="handover-totals">
                  {handover.totals.map((total) => (
                    <div key={total.currency}>
                      <dt>{t("handover.total", { currency: total.currency })}</dt>
                      <dd className="num">{formatMoney(total.total_rappen / 100, total.currency, locale, { currencyFirst: true })}</dd>
                    </div>
                  ))}
                </dl>
              ) : null}
              {handover.status === "open" && canManage && handover.has_drift ? (
                <button type="button" className="button-secondary" onClick={() => void refresh()} disabled={busy}>
                  {t("handover.refresh")}
                </button>
              ) : null}
              <label className="field-stack">
                <span className="field-label">{t("handover.note")}</span>
                <textarea value={note} maxLength={2000} rows={3} disabled={readOnly} onChange={(e) => setNote(e.target.value)} placeholder={t("handover.notePlaceholder")} />
              </label>
            </div>
          ) : null}

          {step === "confirm" && handover ? (
            <div className="handover-wizard-body">
              {handover.status === "confirmed" ? (
                <StatusBanner tone="success" message={t("handover.confirmedBanner", { date: formatDateTime(handover.confirmed_at, locale) })} />
              ) : handover.status === "cancelled" ? (
                <StatusBanner tone="neutral" message={t("handover.cancelledBanner")} />
              ) : (
                <StatusBanner tone="info" message={t("handover.confirmLead")} />
              )}
              <div className="handover-confirm-grid">
                {(["outgoing", "incoming"] as const).map((side) => {
                  const c = handover[side];
                  return (
                    <div key={side} className="handover-confirm-card">
                      <span className="handover-confirm-role">{t(`handover.${side}`)}</span>
                      <h3>{handover[`${side}_name`] ?? t("handover.unnamed")}</h3>
                      {c.confirmed ? (
                        <p className="handover-confirmed">
                          <Badge variant="success" dot>{t("handover.confirmedBy", { name: c.confirmed_by_name ?? "", date: formatDateTime(c.confirmed_at, locale) })}</Badge>
                        </p>
                      ) : canManage && handover.status === "open" ? (
                        <button type="button" className="button-primary" onClick={() => void confirmSide(side)} disabled={busy} data-help-id="finances.handover.confirm">
                          {t("handover.confirmButton")}
                        </button>
                      ) : (
                        <p className="muted">{t("handover.notConfirmed")}</p>
                      )}
                    </div>
                  );
                })}
              </div>
              {renderBalances(handover)}
              {handover.status === "open" && canManage ? (
                <button type="button" className="button-danger handover-cancel" onClick={() => void cancelHandover()} disabled={busy}>
                  {t("handover.cancelHandover")}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>

        <div className="handover-wizard-footer">
          <button type="button" className="button-ghost" onClick={onClose}>{t("handover.close")}</button>
          {step === "setup" ? (
            <button type="submit" className="button-primary" disabled={busy || !setupValid} data-help-id="finances.handover.start">
              {t("handover.createNext")}
            </button>
          ) : step === "review" ? (
            <button type="submit" className="button-primary" disabled={busy || (canManage && (handover?.has_drift ?? false))}>{t("handover.toConfirm")}</button>
          ) : handover && handover.status === "open" && canManage ? (
            <button type="button" className="button-ghost" onClick={() => setStep("review")}>{t("handover.back")}</button>
          ) : null}
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
