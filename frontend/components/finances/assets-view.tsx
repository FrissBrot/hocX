"use client";

import "@/app/styles/assets.css";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { useConfirm } from "@/contexts/confirm-context";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { FinanceAsset, FinanceAssetFirstYearMode, FinanceAssetPlan, FinanceBook, LedgerAccountNode } from "@/types/api";
import { swissDateToday } from "@/lib/utils/participant-membership";

type Props = {
  books: FinanceBook[];
  initialAccounts: LedgerAccountNode[];
  initialAssets: FinanceAsset[];
  currency: string;
  canWrite: boolean;
};

function assetStatus(asset: FinanceAsset): { variant: BadgeVariant; key: string } {
  if (asset.is_archived) return { variant: "neutral", key: "archived" };
  if (asset.fully_depreciated) return { variant: "success", key: "done" };
  return { variant: "info", key: "active" };
}

export function AssetsView({ books, initialAccounts, initialAssets, currency, canWrite }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = useCallback((path: string) => withBook(path, bookQ), [bookQ]);
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  const [assets, setAssets] = useState<FinanceAsset[]>(initialAssets);
  const [showArchived, setShowArchived] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<FinanceAsset | null>(null);
  const [plan, setPlan] = useState<FinanceAssetPlan | null>(null);

  const assetAccounts = useMemo(
    () => initialAccounts.filter((a) => a.kind === "asset" && !a.is_group && !a.is_archived && !a.is_money_account),
    [initialAccounts],
  );
  const expenseAccounts = useMemo(
    () => initialAccounts.filter((a) => a.kind === "expense" && !a.is_group && !a.is_archived),
    [initialAccounts],
  );

  const reload = useCallback(async () => {
    const params = showArchived ? bk("/api/finance/assets?include_archived=true") : bk("/api/finance/assets");
    try {
      const data = await browserApiFetch<FinanceAsset[]>(params);
      setAssets(data ?? []);
    } catch {
      showToast(t("assets.loadFailed"), "error");
    }
  }, [bk, showArchived, showToast, t]);

  // Nur beim Umschalten des Archiv-Filters neu laden. Über einen Ref auf die aktuelle `reload`-Funktion,
  // damit der Effekt nicht an deren Identität hängt (sonst liefe er bei jedem Render erneut).
  const reloadRef = useRef(reload);
  reloadRef.current = reload;
  const firstRender = useRef(true);
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    void reloadRef.current();
  }, [showArchived]);

  async function openPlan(asset: FinanceAsset) {
    try {
      const data = await browserApiFetch<FinanceAssetPlan>(bk(`/api/finance/assets/${asset.id}`));
      if (data) setPlan(data);
    } catch {
      showToast(t("assets.loadFailed"), "error");
    }
  }

  async function archive(asset: FinanceAsset, archived: boolean) {
    try {
      await browserApiFetch(bk(`/api/finance/assets/${asset.id}`), { method: "PATCH", body: JSON.stringify({ is_archived: archived }) });
      showToast(archived ? t("assets.archived") : t("assets.unarchived"), "success");
      await reload();
    } catch {
      showToast(t("assets.saveFailed"), "error");
    }
  }

  async function remove(asset: FinanceAsset) {
    const confirmed = await confirm({ message: t("assets.deleteConfirm", { name: asset.name }), tone: "danger", confirmLabel: t("assets.delete") });
    if (!confirmed) return;
    try {
      await browserApiFetch(bk(`/api/finance/assets/${asset.id}`), { method: "DELETE" });
      showToast(t("assets.deleted"), "success");
      await reload();
    } catch (error) {
      const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail ? String((error.detail as { code: unknown }).code) : "";
      showToast(code === "asset_has_bookings" ? t("assets.errors.asset_has_bookings") : t("assets.saveFailed"), "error");
    }
  }

  const visible = assets;
  const rows = visible.map((asset) => {
    const status = assetStatus(asset);
    return (
      <tr key={asset.id}>
        <td>
          <button type="button" className="asset-name-link" onClick={() => void openPlan(asset)}>{asset.name}</button>
          <span className="asset-account-sub">{asset.asset_account.number ? `${asset.asset_account.number} ` : ""}{asset.asset_account.name ?? ""}</span>
        </td>
        <td>{formatDate(asset.acquisition_date)}</td>
        <td className="num num-end">{money(asset.acquisition_value_rappen)}</td>
        <td className="num num-end">{money(asset.booked_total_rappen)}</td>
        <td className="num num-end">{money(asset.residual_rappen)}</td>
        <td><Badge variant={status.variant} dot={status.key === "active"}>{t(`assets.status.${status.key}`)}</Badge></td>
        <td className="finance-chart-actions-cell">
          <ActionMenu
            ariaLabel={t("assets.actionsFor", { name: asset.name })}
            items={[
              { label: t("assets.openPlan"), onClick: () => void openPlan(asset) },
              ...(canWrite && !asset.is_archived ? [{ label: t("assets.edit"), onClick: () => { setEditing(asset); setEditorOpen(true); } }] : []),
              ...(canWrite ? [{ label: asset.is_archived ? t("assets.unarchive") : t("assets.archive"), onClick: () => void archive(asset, !asset.is_archived) }] : []),
              ...(canWrite ? [{ label: t("assets.delete"), onClick: () => void remove(asset), danger: true }] : []),
            ]}
          />
        </td>
      </tr>
    );
  });

  const actions = canWrite ? (
    <button type="button" className="button-primary" onClick={() => { setEditing(null); setEditorOpen(true); }} data-help-id="finances.assets.new">{t("assets.newAsset")}</button>
  ) : null;

  const activeAssets = visible.filter((a) => !a.is_archived);
  const totalResidual = activeAssets.reduce((sum, a) => sum + a.residual_rappen, 0);
  const totalValue = activeAssets.reduce((sum, a) => sum + a.acquisition_value_rappen, 0);
  const totalBooked = activeAssets.reduce((sum, a) => sum + a.booked_total_rappen, 0);
  const doneCount = activeAssets.filter((a) => a.fully_depreciated).length;

  return (
    <div className="finance-assets">
      <KasseHeader active="/finances/assets" showAccountsTab openCount={null} lead={t("assets.lead")} books={books} actions={actions} />
      <div className="finance-stat-row">
        <StatTile
          label={t("assets.statCount")}
          value={<span className="num">{activeAssets.length}</span>}
          hint={doneCount > 0 ? t("assets.statCountDone", { count: doneCount }) : undefined}
        />
        <StatTile label={t("assets.statValue")} value={<span className="num">{money(totalValue)}</span>} />
        <StatTile label={t("assets.statBooked")} value={<span className="num">{money(totalBooked)}</span>} />
        <StatTile label={t("assets.statResidual")} value={<span className="num">{money(totalResidual)}</span>} />
      </div>
      <label className="finance-assets-archived-toggle">
        <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
        <span>{t("assets.showArchived")}</span>
      </label>
      <DataTable
        columns={[
          t("assets.colName"),
          t("assets.colAcquisitionDate"),
          { key: "value", label: t("assets.colValue"), numeric: true },
          { key: "booked", label: t("assets.colBooked"), numeric: true },
          { key: "residual", label: t("assets.colResidual"), numeric: true },
          t("assets.colStatus"),
          t("assets.colActions"),
        ]}
        emptyMessage={t("assets.empty")}
      >
        {rows}
      </DataTable>

      {editorOpen ? (
        <AssetEditor
          asset={editing}
          assetAccounts={assetAccounts}
          expenseAccounts={expenseAccounts}
          currency={currency}
          bk={bk}
          onClose={() => { setEditorOpen(false); setEditing(null); }}
          onSaved={() => { setEditorOpen(false); setEditing(null); void reload(); }}
        />
      ) : null}

      {plan ? (
        <AssetPlanModal
          plan={plan}
          currency={currency}
          canWrite={canWrite}
          bk={bk}
          requestReason={requestReason}
          confirm={confirm}
          onClose={() => setPlan(null)}
          onChanged={(next) => { setPlan(next); setAssets((prev) => prev.map((a) => (a.id === next.asset.id ? next.asset : a))); }}
        />
      ) : null}
      {reasonDialog}
    </div>
  );
}

// ── Anlage anlegen/bearbeiten ─────────────────────────────────────────────────

const EDIT_ERRORS = new Set(["asset_in_use", "asset_account_invalid", "depreciation_account_invalid", "account_not_found", "not_double_book"]);

function AssetEditor({
  asset, assetAccounts, expenseAccounts, currency, bk, onClose, onSaved,
}: {
  asset: FinanceAsset | null;
  assetAccounts: LedgerAccountNode[];
  expenseAccounts: LedgerAccountNode[];
  currency: string;
  bk: (path: string) => string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const editingBooked = asset !== null && asset.booked_total_rappen > 0;
  const [name, setName] = useState(asset?.name ?? "");
  const [value, setValue] = useState(asset ? String(asset.acquisition_value_rappen / 100) : "");
  const [acqDate, setAcqDate] = useState<string>(asset?.acquisition_date ?? swissDateToday());
  const [years, setYears] = useState(asset ? String(asset.useful_life_years) : "");
  const [mode, setMode] = useState<FinanceAssetFirstYearMode>(asset?.first_year_mode ?? "full");
  const [assetAccount, setAssetAccount] = useState<string | null>(asset?.asset_account.id ?? null);
  const [deprAccount, setDeprAccount] = useState<string | null>(asset?.depreciation_account.id ?? null);
  const [description, setDescription] = useState(asset?.description ?? "");
  const [saving, setSaving] = useState(false);

  const accountLabel = (a: LedgerAccountNode) => `${a.number ? `${a.number} ` : ""}${a.name ?? ""}`;
  const valueRappen = (() => {
    const amount = parseAmountInput(value);
    return amount === null ? null : Math.round(amount * 100);
  })();
  const yearsNum = Number.parseInt(years, 10);
  const yearsValid = Number.isInteger(yearsNum) && yearsNum <= 100 && yearsNum >= 1; // i18n-ok: reiner Zahlenvergleich, kein UI-Text
  const valid = name.trim() !== "" && valueRappen !== null && acqDate !== "" && yearsValid && assetAccount !== null && deprAccount !== null;

  async function save() {
    if (!valid || valueRappen === null) return;
    setSaving(true);
    const body = asset
      ? {
          name: name.trim(), description: description.trim() || null,
          ...(editingBooked ? {} : {
            acquisition_value_rappen: valueRappen, acquisition_date: acqDate, useful_life_years: yearsNum,
            first_year_mode: mode, asset_account_id: assetAccount, depreciation_account_id: deprAccount,
          }),
        }
      : {
          name: name.trim(), acquisition_value_rappen: valueRappen, acquisition_date: acqDate, useful_life_years: yearsNum,
          first_year_mode: mode, asset_account_id: assetAccount, depreciation_account_id: deprAccount,
          description: description.trim() || null,
        };
    try {
      await browserApiFetch(asset ? bk(`/api/finance/assets/${asset.id}`) : bk("/api/finance/assets"), {
        method: asset ? "PATCH" : "POST", body: JSON.stringify(body),
      });
      showToast(asset ? t("assets.saved") : t("assets.created"), "success");
      onSaved();
    } catch (error) {
      const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail ? String((error.detail as { code: unknown }).code) : "";
      showToast(EDIT_ERRORS.has(code) ? t(`assets.errors.${code}`) : t("assets.saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal open title={asset ? t("assets.editTitle") : t("assets.newTitle")} onClose={onClose}>
      <div className="asset-form">
        {editingBooked ? <StatusBanner tone="neutral" message={t("assets.editBookedNote")} /> : null}
        <label className="field">
          <span className="field-label">{t("assets.fieldName")}</span>
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} autoFocus />
        </label>
        <div className="asset-form-grid">
          <label className="field">
            <span className="field-label">{t("assets.fieldValue", { currency })}</span>
            <input className="num" inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} disabled={editingBooked} />
          </label>
          <label className="field">
            <span className="field-label">{t("assets.fieldDate")}</span>
            <DateInput value={acqDate} onChange={setAcqDate} disabled={editingBooked} />
          </label>
          <label className="field">
            <span className="field-label">{t("assets.fieldYears")}</span>
            <input className="num" inputMode="numeric" value={years} onChange={(e) => setYears(e.target.value.replace(/[^0-9]/g, ""))} disabled={editingBooked} />
          </label>
        </div>
        <fieldset className="asset-mode" disabled={editingBooked}>
          <legend className="field-label">{t("assets.fieldFirstYear")}</legend>
          <div className="asset-mode-grid">
            <label className={`asset-mode-option${mode === "full" ? " asset-mode-option-on" : ""}`}>
              <input type="radio" name="first-year" checked={mode === "full"} onChange={() => setMode("full")} />
              <span>{t("assets.firstYearFull")}</span>
            </label>
            <label className={`asset-mode-option${mode === "prorata" ? " asset-mode-option-on" : ""}`}>
              <input type="radio" name="first-year" checked={mode === "prorata"} onChange={() => setMode("prorata")} />
              <span>{t("assets.firstYearProrata")}</span>
            </label>
          </div>
          <span className="asset-mode-hint muted">{t("assets.firstYearHint")}</span>
        </fieldset>
        <label className="field">
          <span className="field-label">{t("assets.fieldAssetAccount")}</span>
          <SearchableSelect options={assetAccounts} getId={(a) => a.id} getLabel={accountLabel} value={assetAccount} onChange={(a) => setAssetAccount(a?.id ?? null)} placeholder={t("assets.selectAccount")} disabled={editingBooked} />
        </label>
        <label className="field">
          <span className="field-label">{t("assets.fieldDeprAccount")}</span>
          <SearchableSelect options={expenseAccounts} getId={(a) => a.id} getLabel={accountLabel} value={deprAccount} onChange={(a) => setDeprAccount(a?.id ?? null)} placeholder={t("assets.selectAccount")} disabled={editingBooked} />
        </label>
        <label className="field">
          <span className="field-label">{t("assets.fieldDescription")}</span>
          <textarea value={description} onChange={(e) => setDescription(e.target.value)} maxLength={1000} rows={2} />
        </label>
      </div>
      <div className="modal-actions">
        <button type="button" className="button-secondary" onClick={onClose}>{t("assets.cancel")}</button>
        <button type="button" className="button-primary" disabled={!valid || saving} onClick={() => void save()}>{asset ? t("assets.save") : t("assets.create")}</button>
      </div>
    </Modal>
  );
}

// ── Abschreibungsplan ──────────────────────────────────────────────────────────

const BOOK_ERRORS = new Set(["fiscal_year_closed", "already_booked", "future_year", "nothing_to_book", "year_not_in_plan", "asset_archived"]);

function AssetPlanModal({
  plan, currency, canWrite, bk, requestReason, confirm, onClose, onChanged,
}: {
  plan: FinanceAssetPlan;
  currency: string;
  canWrite: boolean;
  bk: (path: string) => string;
  requestReason: ReturnType<typeof useReasonDialog>["requestReason"];
  confirm: ReturnType<typeof useConfirm>;
  onClose: () => void;
  onChanged: (next: FinanceAssetPlan) => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const [busy, setBusy] = useState(false);
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });
  const asset = plan.asset;
  const hasDue = plan.periods.some((p) => p.can_book);

  async function run(path: string, body?: unknown) {
    setBusy(true);
    try {
      const next = await browserApiFetch<FinanceAssetPlan>(bk(path), { method: "POST", body: body ? JSON.stringify(body) : undefined });
      if (next) onChanged(next);
      return true;
    } catch (error) {
      const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail ? String((error.detail as { code: unknown }).code) : "";
      showToast(BOOK_ERRORS.has(code) ? t(`assets.errors.${code}`) : t("assets.bookFailed"), "error");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function bookYear(year: number, amount: number) {
    if (!(await confirm({ message: t("assets.bookConfirm", { year, amount: money(amount) }), confirmLabel: t("assets.book") }))) return;
    if (await run(`/api/finance/assets/${asset.id}/book`, { year })) showToast(t("assets.booked"), "success");
  }

  async function bookDue() {
    if (!(await confirm({ message: t("assets.bookDueConfirm"), confirmLabel: t("assets.bookDue") }))) return;
    if (await run(`/api/finance/assets/${asset.id}/book-due`)) showToast(t("assets.booked"), "success");
  }

  async function reverse(year: number) {
    const reason = await requestReason({ title: t("assets.reverseTitle"), description: t("assets.reverseDescription", { year }), confirmLabel: t("assets.reverse") });
    if (!reason) return;
    if (await run(`/api/finance/assets/${asset.id}/depreciation/${year}/reverse`, { reason })) showToast(t("assets.reversed"), "success");
  }

  const rows = plan.periods.map((p) => {
    const statusKey = p.booked ? "booked" : p.year_closed ? "closed" : p.can_book ? "due" : "future";
    const variant: BadgeVariant = p.booked ? "success" : p.year_closed ? "neutral" : p.can_book ? "warning" : "neutral";
    return (
      <tr key={p.year}>
        <td className="num">{p.year}</td>
        <td className="num num-end">{money(p.depreciation_rappen)}</td>
        <td className="num num-end">{money(p.closing_rappen)}</td>
        <td>
          <Badge variant={variant} dot={statusKey === "due"}>{t(`assets.periodStatus.${statusKey}`)}</Badge>
          {p.booked && p.booked_entry_number != null ? <span className="muted asset-entry-ref"> {t("assets.entryRef", { number: p.booked_entry_number })}</span> : null}
        </td>
        <td className="finance-chart-actions-cell">
          {canWrite && p.can_book ? (
            <button type="button" className="button-secondary" disabled={busy} onClick={() => void bookYear(p.year, p.depreciation_rappen)} data-help-id="finances.assets.book">{t("assets.book")}</button>
          ) : canWrite && p.booked && !p.year_closed ? (
            <ActionMenu ariaLabel={t("assets.actionsFor", { name: String(p.year) })} items={[{ label: t("assets.reverse"), onClick: () => void reverse(p.year), danger: true }]} />
          ) : null}
        </td>
      </tr>
    );
  });

  return (
    <Modal open title={t("assets.planTitle", { name: asset.name })} onClose={onClose} size="wide">
      <p className="muted asset-plan-meta">
        {t("assets.planMeta", {
          account: `${asset.depreciation_account.number ? `${asset.depreciation_account.number} ` : ""}${asset.depreciation_account.name ?? ""}`,
          years: asset.useful_life_years,
          mode: t(asset.first_year_mode === "prorata" ? "assets.firstYearProrata" : "assets.firstYearFull"),
        })}
      </p>
      <DataTable
        columns={[
          { key: "year", label: t("assets.colYear"), numeric: true },
          { key: "depr", label: t("assets.colDepreciation"), numeric: true },
          { key: "residual", label: t("assets.colResidual"), numeric: true },
          t("assets.colStatus"),
          t("assets.colActions"),
        ]}
        emptyMessage={t("assets.planEmpty")}
      >
        {rows}
      </DataTable>
      <div className="modal-actions">
        <button type="button" className="button-secondary" onClick={onClose}>{t("assets.close")}</button>
        {canWrite && hasDue ? <button type="button" className="button-primary" disabled={busy} onClick={() => void bookDue()}>{t("assets.bookDue")}</button> : null}
      </div>
    </Modal>
  );
}
