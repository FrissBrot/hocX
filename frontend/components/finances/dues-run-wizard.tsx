"use client";

import { FormEvent, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import Link from "next/link";

import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { browserApiFetch } from "@/lib/api/client";
import { parseAmountInput } from "@/lib/utils/amount";
import { useToast } from "@/contexts/toast-context";
import { formatMoney } from "@/lib/utils/format";
import type { DuesRunRead, DuesType, FiscalYear } from "@/types/api";

const STEPS = ["what", "who", "review", "issue"] as const;
type Step = (typeof STEPS)[number];

/**
 * Lauf-Assistent (F5, 1.18): Was (Beitragsarten, Geschäftsjahr, Titel, Nachlauf) → Wer (Vorschau,
 * Personen ausschliessen / Betrag anpassen) → Prüfen → Ausstellen und senden. Ausstellen nur mit dem
 * aktuellen preview_hash; bei veralteter Vorschau (409) zurück zu «Wer». Feste Dialoghöhe.
 */
export function DuesRunWizard({
  bk,
  currency,
  types,
  onClose,
  onFinished,
  onPrint,
}: {
  bk: (path: string) => string;
  currency: string;
  types: DuesType[];
  onClose: () => void;
  onFinished: () => void;
  onPrint: (runId: string) => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const money = (rp: number) => formatMoney(rp / 100, currency, locale, { currencyFirst: true });

  const [step, setStep] = useState<Step>("what");
  const [years, setYears] = useState<FiscalYear[]>([]);
  const [title, setTitle] = useState("");
  const [fiscalYearId, setFiscalYearId] = useState<string | null>(null);
  const [selectedTypes, setSelectedTypes] = useState<string[]>([]);
  const [isFollowup, setIsFollowup] = useState(false);
  const [run, setRun] = useState<DuesRunRead | null>(null);
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState(false);
  // Prüfen (Mockup Nr. 56): Pflicht-Häkchen bei Umleitungen, Filter «Nur umgeleitete», offene Zahler-Vorschläge
  const [routedChecked, setRoutedChecked] = useState(false);
  const [onlyRouted, setOnlyRouted] = useState(false);
  const [openSuggestions, setOpenSuggestions] = useState(0);

  useEffect(() => {
    if (step !== "review") return;
    const controller = new AbortController();
    browserApiFetch<{ items: unknown[] }>("/api/finance/payers?status=suggested", { signal: controller.signal })
      .then((result) => setOpenSuggestions(result.items.length))
      .catch(() => setOpenSuggestions(0));
    return () => controller.abort();
  }, [step]);

  async function reloadRun() {
    if (!run) return;
    const fresh = await browserApiFetch<DuesRunRead>(`/api/finance/dues/runs/${run.id}`).catch(() => null);
    if (fresh) {
      setRun(fresh);
      setStale(false);
      setRoutedChecked(false);
    }
  }

  useEffect(() => {
    browserApiFetch<FiscalYear[]>(bk("/api/finance/fiscal-years"))
      .then((data) => {
        const open = (data ?? []).filter((year) => year.status === "open");
        setYears(open);
        setFiscalYearId((current) => current ?? open.find((y) => y.is_current)?.id ?? open[0]?.id ?? null);
      })
      .catch(() => setYears([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Fortschritt im Ausstellen: Lauf alle 1,5 s neu laden, bis «issued».
  useEffect(() => {
    if (step !== "issue" || !run || run.status !== "issuing") return;
    const timer = setInterval(async () => {
      try {
        const fresh = await browserApiFetch<DuesRunRead>(`/api/finance/dues/runs/${run.id}`);
        if (fresh) setRun(fresh);
      } catch {
        /* nächster Tick */
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [step, run]);

  const whatValid = title.trim() !== "" && fiscalYearId !== null && selectedTypes.length > 0;

  async function createRun() {
    if (!whatValid || busy) return;
    setBusy(true);
    try {
      const created = await browserApiFetch<DuesRunRead>(bk("/api/finance/dues/runs"), {
        method: "POST",
        body: JSON.stringify({
          title: title.trim(),
          fiscal_year_id: fiscalYearId,
          dues_type_ids: selectedTypes,
          is_followup: isFollowup,
        }),
      });
      setRun(created);
      setStep("who");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "dues.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function patchItem(itemId: string, patch: { excluded?: boolean; amount_rappen?: number }) {
    if (!run) return;
    try {
      const updated = await browserApiFetch<DuesRunRead>(`/api/finance/dues/runs/${run.id}/items/${itemId}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      if (updated) {
        setRun(updated);
        setStale(false);
      }
    } catch (error) {
      showToast(financeErrorMessage(error, t, "dues.saveFailed"), "error");
    }
  }

  async function issue() {
    if (!run || busy) return;
    setBusy(true);
    try {
      const updated = await browserApiFetch<DuesRunRead>(`/api/finance/dues/runs/${run.id}/issue`, {
        method: "POST",
        body: JSON.stringify({ preview_hash: run.preview_hash }),
      });
      if (updated) setRun(updated);
    } catch (error) {
      const { status, detail } = (error ?? {}) as { status?: number; detail?: { code?: string } };
      if (status === 409 && detail?.code === "preview_stale") {
        // Daten haben sich geändert: frischen Lauf laden und zurück zu «Wer».
        const fresh = await browserApiFetch<DuesRunRead>(`/api/finance/dues/runs/${run.id}`).catch(() => null);
        if (fresh) setRun(fresh);
        setStale(true);
        setStep("who");
      } else {
        showToast(financeErrorMessage(error, t, "dues.saveFailed"), "error");
      }
    } finally {
      setBusy(false);
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (step === "what") void createRun();
    else if (step === "who") { setRoutedChecked(false); setStep("review"); }
    else if (step === "review" && (routedCount === 0 || routedChecked)) setStep("issue");
  }

  const stepIndex = STEPS.indexOf(step);
  const preview = run?.preview ?? null;
  const items = run?.items ?? [];
  const issuingDone = run?.status === "issued";
  const included = items.filter((item) => !item.excluded);
  const routedCount = included.filter((item) => item.bill_to_payer).length;
  const reviewRows = onlyRouted ? included.filter((item) => item.bill_to_payer) : included;

  return (
    <Modal open title={t("dues.wizardTitle")} className="dues-wizard-modal dues-wizard-modal-wizard" hideCloseButton onClose={onClose}>
      <ModalSaveForm className="dues-wizard-form" onSubmit={onSubmit}>
        <div className="dues-wizard-main">
          <ol className="dues-wizard-steps" aria-label={t("dues.wizardSteps")}>
            {STEPS.map((key, index) => (
              <li key={key}>
                <span className="dues-wizard-step" aria-current={index === stepIndex ? "step" : undefined} data-done={index < stepIndex ? "true" : undefined}>
                  <span>{t(`dues.step.${key}`)}</span>
                  <span className="dues-wizard-step-bar" aria-hidden="true" />
                </span>
              </li>
            ))}
          </ol>

          {stale ? (
            <StatusBanner
              tone="warning"
              title={t("dues.staleTitle")}
              message={t("dues.stale")}
              actions={<button type="button" className="button-secondary" onClick={() => void reloadRun()}>{t("dues.staleReload")}</button>}
            />
          ) : null}

          {step === "what" ? (
            <div className="dues-wizard-body">
              <label className="field-stack">
                <span className="field-label">{t("dues.runTitleLabel")}</span>
                <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={160} autoFocus />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("dues.fiscalYear")}</span>
                <SearchableSelect
                  options={years}
                  getId={(year) => year.id}
                  getLabel={(year) => year.label}
                  value={fiscalYearId}
                  onChange={(year) => setFiscalYearId(year?.id ?? null)}
                  placeholder={t("dues.fiscalYearPlaceholder")}
                />
              </label>
              <fieldset className="dues-assign-fieldset">
                <legend className="field-label">{t("dues.chooseTypes")}</legend>
                {types.length === 0 ? (
                  <p className="muted">{t("dues.noTypes")}</p>
                ) : (
                  <div className="dues-type-choices">
                    {types.map((type) => (
                      <label key={type.id} className="dues-type-choice">
                        <input
                          type="checkbox"
                          checked={selectedTypes.includes(type.id)}
                          onChange={(e) =>
                            setSelectedTypes((current) => (e.target.checked ? [...current, type.id] : current.filter((id) => id !== type.id)))
                          }
                        />
                        <span>{type.name}</span>
                        <span className="num num-end muted">{money(type.amount_rappen)}</span>
                      </label>
                    ))}
                  </div>
                )}
              </fieldset>
              <label className="dues-followup-toggle">
                <input type="checkbox" checked={isFollowup} onChange={(e) => setIsFollowup(e.target.checked)} />
                <span>{t("dues.followup")}</span>
                <span className="field-help">{t("dues.followupHelp")}</span>
              </label>
            </div>
          ) : null}

          {step === "who" ? (
            <div className="dues-wizard-body">
              <p className="muted">{t("dues.whoLead")}</p>
              <table className="data-table dues-member-table">
                <thead>
                  <tr>
                    <th>{t("dues.colMember")}</th>
                    <th>{t("dues.colBillTo")}</th>
                    <th>{t("dues.colType")}</th>
                    <th className="num num-end">{t("dues.colMemberAmount", { currency })}</th>
                    <th>{t("dues.colDelivery")}</th>
                    <th>{t("dues.colInclude")}</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => (
                    <tr key={item.id} className={item.excluded ? "dues-row-archived" : undefined}>
                      <td>{item.member_name}</td>
                      <td>
                        {item.bill_to_payer && item.bill_to_name ? (
                          <>
                            {item.bill_to_name}
                            <span className="muted"> · {t("dues.billToPayer")}</span>
                          </>
                        ) : item.bill_to_payer ? (
                          t("dues.billToPayer")
                        ) : (
                          <span className="muted">{t("dues.billToSelf")}</span>
                        )}
                      </td>
                      <td>{item.dues_type_name}</td>
                      <td className="num num-end">
                        <input
                          className="dues-amount-input num num-end"
                          inputMode="decimal"
                          defaultValue={(item.amount_rappen / 100).toFixed(2)}
                          disabled={item.excluded}
                          aria-label={t("dues.colMemberAmount", { currency })}
                          onBlur={(e) => {
                            const value = parseAmountInput(e.target.value);
                            const rappen = value === null ? null : Math.round(value * 100);
                            if (rappen !== null && rappen !== item.amount_rappen) void patchItem(item.id, { amount_rappen: rappen });
                          }}
                        />
                      </td>
                      <td>
                        {item.delivery ? t(`dues.delivery.${item.delivery}`) : "–"}
                        {!item.has_email && !item.has_address ? <span className="muted"> · {t("dues.noContact")}</span> : null}
                      </td>
                      <td>
                        <label className="dues-include-toggle">
                          <input type="checkbox" checked={!item.excluded} onChange={(e) => void patchItem(item.id, { excluded: !e.target.checked })} />
                          <span className="visually-hidden">{t("dues.includeMember", { name: item.member_name })}</span>
                        </label>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}

          {step === "review" && preview ? (
            <div className="dues-wizard-body">
              {openSuggestions > 0 ? (
                <StatusBanner
                  tone="warning"
                  title={t("dues.reviewSuggestionsTitle", { count: openSuggestions })}
                  message={t("dues.reviewSuggestionsBody")}
                  actions={<Link href="/partners?view=payers" className="button-secondary">{t("dues.reviewSuggestionsOpen")}</Link>}
                  testId="dues-review-suggestions"
                />
              ) : null}
              <section className="dues-review-kpis" aria-label={t("dues.step.review")}>
                <StatTile label={t("dues.reviewCount")} value={<span className="num">{preview.count}</span>}
                  hint={t("dues.reviewRoutedHint", { count: preview.payer_routed ?? 0 })} />
                <StatTile label={t("dues.reviewSum")} value={<span className="num">{money(preview.sum_rappen)}</span>} />
                <StatTile label={t("dues.reviewDelivery")} value={<span className="num">{`${preview.email} · ${preview.print}`}</span>}
                  hint={t("dues.reviewDeliveryHint")} />
              </section>
              {preview.without_address_email || preview.excluded ? (
                <p className="muted">{t("dues.reviewRest", { noContact: preview.without_address_email, excluded: preview.excluded })}</p>
              ) : null}
              <div className="dues-review-head">
                <h3 className="dues-review-title">{t("dues.reviewRoutedTitle", { routed: routedCount, count: included.length })}</h3>
                {routedCount > 0 ? <Switch checked={onlyRouted} onChange={setOnlyRouted} label={t("dues.reviewOnlyRouted")} /> : null}
              </div>
              <table className="data-table dues-member-table" data-testid="dues-review-table">
                <thead>
                  <tr>
                    <th>{t("dues.colMember")}</th>
                    <th>{t("dues.colBillTo")}</th>
                    <th>{t("dues.colDelivery")}</th>
                    <th className="num num-end">{t("dues.colMemberAmount", { currency })}</th>
                  </tr>
                </thead>
                <tbody>
                  {reviewRows.map((item) => (
                    <tr key={item.id}>
                      <td>{item.member_name}</td>
                      <td>
                        {item.bill_to_payer ? (
                          <strong className="dues-bill-to-payer">
                            <span aria-hidden="true">↪ </span>{item.bill_to_name ?? t("dues.billToPayer")}
                          </strong>
                        ) : <span className="muted">{t("dues.billToSelfShort")}</span>}
                      </td>
                      <td>
                        {item.delivery ? t(`dues.delivery.${item.delivery}`) : "–"}
                        {item.bill_to_payer && !item.has_email ? <span className="field-help dues-delivery-note">{t("dues.reviewNoPayerEmail")}</span> : null}
                      </td>
                      <td className="num num-end">{money(item.amount_rappen)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {routedCount > 0 ? (
                <label className="checkbox-row dues-routed-check">
                  <input type="checkbox" checked={routedChecked} onChange={(e) => setRoutedChecked(e.target.checked)} data-testid="dues-routed-check" />
                  <span>
                    <strong>{t("dues.reviewRoutedCheck", { count: routedCount })}</strong>
                    <span className="field-help">{t("dues.reviewRoutedCheckHelp")}</span>
                  </span>
                </label>
              ) : null}
              <p className="muted">{t("dues.reviewHint")}</p>
            </div>
          ) : null}

          {step === "issue" ? (
            <div className="dues-wizard-body">
              {issuingDone ? (
                <>
                  <StatusBanner tone="success" message={t("dues.issuedDone", { count: run?.issued_count ?? 0 })} />
                  <p className="muted">{t("dues.issuedPrintHint")}</p>
                </>
              ) : run?.status === "issuing" ? (
                <>
                  <StatusBanner tone="info" message={t("dues.issuing")} />
                  <p className="num">{t("dues.progress", { done: run.issued_count, total: run.total_count })}</p>
                </>
              ) : (
                <>
                  <p>{t("dues.issueConfirm", { count: preview?.count ?? 0, sum: money(preview?.sum_rappen ?? 0) })}</p>
                  <p className="muted">{t("dues.issueConfirmHint")}</p>
                </>
              )}
            </div>
          ) : null}
        </div>

        <div className="dues-wizard-footer">
          {step !== "what" && !issuingDone && run?.status !== "issuing" ? (
            <button type="button" className="button-ghost" onClick={() => setStep(STEPS[Math.max(0, stepIndex - 1)])}>
              {t("dues.back")}
            </button>
          ) : (
            <button type="button" className="button-ghost" onClick={onClose}>
              {t("dues.cancel")}
            </button>
          )}
          {step === "issue" ? (
            issuingDone ? (
              <>
                <button type="button" className="button-secondary" onClick={() => run && onPrint(run.id)}>
                  {t("dues.print")}
                </button>
                <button type="button" className="button-primary" onClick={onFinished}>
                  {t("dues.finish")}
                </button>
              </>
            ) : run?.status === "issuing" ? (
              <button type="button" className="button-primary" onClick={onFinished}>
                {t("dues.closeProgress")}
              </button>
            ) : (
              <button type="button" className="button-primary" onClick={() => void issue()} disabled={busy} data-help-id="finances.dues.new_run">
                {t("dues.issueNow")}
              </button>
            )
          ) : (
            <button type="submit" className="button-primary" disabled={busy || (step === "what" && !whatValid) || (step === "review" && routedCount > 0 && !routedChecked)}>
              {step === "review" ? t("dues.toIssue") : t("dues.continue")}
            </button>
          )}
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
