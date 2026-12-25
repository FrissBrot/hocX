"use client";

// Finanzbeschluss im Protokoll-Block «Finanzbeschluss» (1.18, Paket 2). Ein Beschluss budgetiert ein
// Ertrags-/Aufwandkonto im laufenden Geschäftsjahr des Standard-Buchs und schafft so ein Budget; der
// Block zeigt das Ist gegen den beschlossenen Betrag. Solange das Protokoll offen ist, lässt sich der
// Beschluss mit Recht «Finanzen verwalten» (finances.manage) anlegen/ändern; mit dem Abschluss friert
// er ein (wie andere Blöcke) und ist nur noch lesbar. Ohne Finanzrecht/-Feature (403) bleibt der Block
// leer. Zahlen rechnet das Backend (nie der Client): wir zeigen nur gelieferte Rappen-Werte an.
import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { categoryLabel } from "@/components/finances/ledger-labels";
import { PostingAccountsHint } from "@/components/finances/posting-accounts-hint";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { loadPostingAccounts } from "@/lib/finances/posting-accounts";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatMoney } from "@/lib/utils/format";
import type { FinanceDecisionRead, LedgerAccountChart, LedgerAccountNode } from "@/types/api";

type Props = {
  /** Public-ID des Protokoll-Elements (ein Beschluss je Element). */
  elementId: string;
  canManage?: boolean;
  canRead?: boolean;
  /** Block/Protokoll noch bearbeitbar (nicht abgeschlossen). */
  editable?: boolean;
};

function errorCode(error: unknown): string | null {
  if (error instanceof ApiError && error.detail && typeof error.detail === "object") {
    const code = (error.detail as { code?: unknown }).code;
    return typeof code === "string" ? code : null;
  }
  return null;
}

export function FinanceDecisionBlock({ elementId, canManage = false, canRead = true, editable = false }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();

  const [decision, setDecision] = useState<FinanceDecisionRead | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "hidden">("loading");
  const [modalOpen, setModalOpen] = useState(false);
  const [chart, setChart] = useState<LedgerAccountChart | null>(null);
  const [chartState, setChartState] = useState<"error" | "empty" | null>(null);
  const [draftAccount, setDraftAccount] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftAmount, setDraftAmount] = useState("");
  const [draftNote, setDraftNote] = useState("");
  const [fieldError, setFieldError] = useState("");
  const [busy, setBusy] = useState(false);

  const money = (rappen: number, currency: string) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  useEffect(() => {
    let cancelled = false;
    setState("loading");
    browserApiFetch<FinanceDecisionRead[]>(`/api/finance/decisions?element=${encodeURIComponent(elementId)}`)
      .then((rows) => {
        if (cancelled) return;
        setDecision(rows[0] ?? null);
        setState("ready");
      })
      .catch(() => {
        if (!cancelled) setState("hidden");
      });
    return () => {
      cancelled = true;
    };
  }, [elementId]);

  const ensureChart = useCallback(async () => {
    if (chart) return;
    try {
      // Ohne Buchhaltung (nur Kassenbuch) die Kategorien des Buchs (1.19: vorher 403 → «Keine Ergebnisse»)
      const accounts = await loadPostingAccounts();
      setChart({ accounts });
      setChartState(accounts.some((n) => (n.kind === "income" || n.kind === "expense") && !n.is_archived) ? null : "empty");
    } catch {
      setChart({ accounts: [] });
      setChartState("error");
    }
  }, [chart]);

  const budgetable = (chart?.accounts ?? []).filter(
    (node) => (node.kind === "income" || node.kind === "expense") && !node.is_archived,
  );
  // Kassenbuch-Kategorien ab Werk haben keinen eigenen Namen, nur die Vorlage (template_key)
  const accountLabel = (node: LedgerAccountNode) =>
    `${node.number ? `${node.number} ` : ""}${categoryLabel(node, t)}`.trim() || (node.number ?? "—");

  function openCreate() {
    setDraftAccount(null);
    setDraftTitle("");
    setDraftAmount("");
    setDraftNote("");
    setFieldError("");
    void ensureChart();
    setModalOpen(true);
  }

  function openEdit() {
    if (!decision) return;
    setDraftAccount(decision.account_id);
    setDraftTitle(decision.title);
    setDraftAmount(String(decision.amount_rappen / 100));
    setDraftNote(decision.note ?? "");
    setFieldError("");
    void ensureChart();
    setModalOpen(true);
  }

  async function save() {
    if (busy || !draftAccount || !draftTitle.trim()) return;
    const francs = parseAmountInput(draftAmount);
    if (francs === null || francs < 0) {
      setFieldError(t("decision.errors.invalid_amount"));
      return;
    }
    setBusy(true);
    setFieldError("");
    const amount_rappen = Math.round(francs * 100);
    const note = draftNote.trim() || null;
    try {
      const saved = decision
        ? await browserApiFetch<FinanceDecisionRead>(`/api/finance/decisions/${decision.id}`, {
            method: "PUT",
            body: JSON.stringify({
              account_id: draftAccount, title: draftTitle.trim(), amount_rappen, note,
              expected_lock_version: decision.lock_version,
            }),
          })
        : await browserApiFetch<FinanceDecisionRead>("/api/finance/decisions", {
            method: "POST",
            body: JSON.stringify({ element_id: elementId, account_id: draftAccount, title: draftTitle.trim(), amount_rappen, note }),
          });
      setDecision(saved);
      showToast(t("decision.saved"), "success");
      setModalOpen(false);
    } catch (error) {
      setFieldError(decisionErrorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!decision) return;
    const ok = await confirm({
      title: t("decision.removeTitle"),
      message: t("decision.removeConfirm", { title: decision.title }),
      confirmLabel: t("decision.remove"),
      tone: "danger",
    });
    if (!ok) return;
    try {
      await browserApiFetch<{ status: string }>(`/api/finance/decisions/${decision.id}`, { method: "DELETE" });
      setDecision(null);
      showToast(t("decision.removed"), "success");
    } catch (error) {
      showToast(decisionErrorMessage(error), "error");
    }
  }

  function decisionErrorMessage(error: unknown): string {
    const code = errorCode(error);
    const key = code ? `decision.errors.${code}` : null;
    return key && t.has(key) ? t(key) : t("decision.errors.generic");
  }

  if (state === "hidden" || (!canRead && !decision)) return null;
  if (state === "loading") return <div className="muted">{t("decision.loading")}</div>;

  const canEdit = canManage && editable;
  const hasSupplements = (decision?.supplements?.length ?? 0) > 1;

  const decisionIcon = (
    <svg
      className="finance-decision-label-icon"
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M7 3h7l5 5v13H7zM14 3v5h5" />
      <path d="M9.5 13h5M9.5 16.5h5" />
    </svg>
  );
  const blockLabel = (
    <span className="finance-decision-label">
      {decisionIcon}
      {t("decision.schliff.blockLabel")}
    </span>
  );

  return (
    <div className="finance-decision-block">
      {decision ? (
        <div
          className={`finance-decision-card${decision.status === "decided" ? " is-decided" : ""}`}
          role="group"
          aria-label={t("decision.schliff.blockLabel")}
        >
          <div className="finance-decision-head">
            <div className="finance-decision-headline">
              <span className="finance-decision-label-row">
                {blockLabel}
                <Badge variant={decision.status === "decided" ? "success" : "neutral"} dot={decision.status === "decided"}>
                  {t(decision.status === "decided" ? "decision.statusDecided" : "decision.statusDraft")}
                </Badge>
              </span>
              <span className="finance-decision-title">{decision.title}</span>
              <span className="muted finance-decision-account">
                {`${decision.account_number ? `${decision.account_number} ` : ""}${decision.account_name ?? ""}`.trim() || "—"}
                {decision.fiscal_year_label ? ` · ${decision.fiscal_year_label}` : ""}
              </span>
            </div>
            {canEdit && decision.editable ? (
              <div className="finance-decision-actions">
                <button type="button" className="button-secondary" onClick={openEdit}>{t("decision.edit")}</button>
                <button type="button" className="button-ghost" onClick={() => void remove()}>{t("decision.remove")}</button>
              </div>
            ) : null}
          </div>
          {decision.replaced_manual_budget ? (
            <StatusBanner tone="info" message={t("decision.replacedManual")} />
          ) : null}
          <div className="finance-decision-tiles">
            <StatTile
              label={hasSupplements ? t("decision.tileDecidedTotal") : t("decision.tileDecided")}
              value={money(decision.budget_total_rappen, decision.currency)}
              hint={hasSupplements ? t("decision.ownShare", { amount: money(decision.amount_rappen, decision.currency) }) : undefined}
            />
            <StatTile label={t("decision.tileActual")} value={money(decision.actual_rappen, decision.currency)} />
            <StatTile
              label={t("decision.tileRemaining")}
              value={money(decision.remaining_rappen, decision.currency)}
              hint={decision.usage_permille === null ? undefined : t("decision.usage", { percent: (decision.usage_permille / 10).toFixed(0) })}
            />
          </div>
          {decision.over_budget ? (
            <StatusBanner tone="warning" message={t("decision.overWarning")} />
          ) : null}
          {hasSupplements ? (
            <div className="finance-decision-supplements">
              <p className="field-label">{t("decision.supplementsTitle")}</p>
              <DataTable
                columns={[
                  { key: "title", label: t("decision.colTitle") },
                  { key: "amount", label: t("decision.colAmount"), numeric: true },
                  { key: "status", label: t("decision.colStatus") },
                ]}
              >
                {decision.supplements.map((s) => (
                  <tr key={s.id} className={s.is_current ? "finance-decision-supplement-current" : undefined}>
                    <td>
                      {s.title}
                      {s.is_current ? <> <Badge variant="info">{t("decision.supplementCurrent")}</Badge></> : null}
                    </td>
                    <td className="num num-end">{money(s.amount_rappen, decision.currency)}</td>
                    <td>
                      <Badge variant={s.status === "decided" ? "success" : "neutral"}>
                        {t(s.status === "decided" ? "decision.statusDecided" : "decision.statusDraft")}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </DataTable>
            </div>
          ) : null}
          {decision.note ? <p className="finance-decision-note">{decision.note}</p> : null}
        </div>
      ) : canEdit ? (
        <div className="finance-decision-empty">
          <span className="finance-decision-empty-text">
            {decisionIcon}
            {t("decision.none")}
          </span>
          <button type="button" className="button-primary" onClick={openCreate}>{t("decision.create")}</button>
        </div>
      ) : (
        <p className="muted">{t("decision.none")}</p>
      )}

      {modalOpen ? (
        <Modal open title={decision ? t("decision.editTitle") : t("decision.createTitle")} onClose={() => setModalOpen(false)}>
          <ModalSaveForm onSubmit={(e) => { e.preventDefault(); void save(); }}>
            <label className="field-stack">
              <span className="field-label">{t("decision.accountLabel")}</span>
              <SearchableSelect
                options={budgetable}
                getId={(node) => node.id}
                getLabel={accountLabel}
                value={draftAccount}
                onChange={(node) => setDraftAccount(node?.id ?? null)}
                placeholder={t("decision.accountPlaceholder")}
              />
            </label>
            <PostingAccountsHint state={chartState} kind="any" />
            <label className="field-stack">
              <span className="field-label">{t("decision.titleLabel")}</span>
              <input value={draftTitle} onChange={(e) => setDraftTitle(e.target.value)} maxLength={200} autoFocus />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("decision.amountLabel")}</span>
              <input inputMode="decimal" value={draftAmount} onChange={(e) => setDraftAmount(e.target.value)} placeholder={t("decision.amountPlaceholder")} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("decision.noteLabel")}</span>
              <input value={draftNote} onChange={(e) => setDraftNote(e.target.value)} maxLength={2000} />
            </label>
            {fieldError ? <p className="field-error" role="alert">{fieldError}</p> : null}
            <div className="modal-actions">
              <button type="button" className="button-secondary" onClick={() => setModalOpen(false)}>{t("decision.cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={busy || !draftAccount || !draftTitle.trim()}>
                {t("decision.save")}
              </button>
            </div>
          </ModalSaveForm>
        </Modal>
      ) : null}
    </div>
  );
}
