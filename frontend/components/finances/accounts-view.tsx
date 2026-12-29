"use client";

import { useMemo, useState, type ReactElement } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { HelpPopover } from "@/components/ui/help-popover";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { formatMoney } from "@/lib/utils/format";
import type { AccountKind, FinanceBook, FiscalYear, LedgerAccountChart, LedgerAccountNode } from "@/types/api";

type Props = {
  books: FinanceBook[];
  initialChart: LedgerAccountChart | null;
  initialYears: FiscalYear[];
  currency: string;
  canWrite: boolean;
};

const KINDS: AccountKind[] = ["asset", "liability", "equity", "expense", "income", "clearing"];

const KIND_BADGE: Record<AccountKind, BadgeVariant> = {
  asset: "info",
  liability: "warning",
  equity: "violet",
  income: "success",
  expense: "neutral",
  clearing: "neutral",
};

type Draft = {
  kind: AccountKind;
  name: string;
  number: string;
  parent_id: string | null;
  description: string;
  is_group: boolean;
};

const EMPTY_DRAFT: Draft = { kind: "expense", name: "", number: "", parent_id: null, description: "", is_group: false };

const ACCOUNT_ERRORS = new Set([
  "number_taken", "invalid_number", "group_depth", "parent_kind_mismatch", "parent_not_group", "group_not_empty", "account_in_use",
  // 1.19 (Finanz-Review K6): Ertragskonto einer Tätigkeit (Einstellungen › Zeit)
  "activity_account_in_use",
]);

function accountErrorCode(error: unknown): string {
  const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail
    ? String((error.detail as { code: unknown }).code)
    : "";
  return ACCOUNT_ERRORS.has(code) ? code : "";
}

export function AccountsView({ books, initialChart, initialYears, currency, canWrite }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  const [chart, setChart] = useState<LedgerAccountChart | null>(initialChart);
  const [search, setSearch] = useState("");
  const [kindFilter, setKindFilter] = useState<AccountKind | "all">("all");
  const [showArchived, setShowArchived] = useState(false);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState<LedgerAccountNode | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [modalOpen, setModalOpen] = useState(false);
  const [fieldError, setFieldError] = useState("");
  const [busy, setBusy] = useState(false);
  const [showTemplate, setShowTemplate] = useState(false);
  const [templateKey, setTemplateKey] = useState<"jugendverein" | "verein">("jugendverein");

  const accounts = chart?.accounts ?? [];
  const currentYear = initialYears.find((y) => y.id === chart?.fiscal_year_id) ?? initialYears.find((y) => y.is_current) ?? null;
  const yearClosed = currentYear?.status === "closed";
  const groupOptions = accounts.filter((a) => a.is_group);

  async function reload(archived: boolean = showArchived) {
    const next = await browserApiFetch<LedgerAccountChart>(bk(`/api/finance/ledger-accounts${archived ? "?include_archived=true" : ""}`)).catch(() => null);
    if (next) setChart(next);
  }

  // Saldo eines Kontos in der Organisationswährung (sonst erste Zeile, sonst 0)
  const ownBalance = (node: LedgerAccountNode): number => {
    const list = node.balances ?? [];
    return (list.find((b) => b.currency === currency) ?? list[0])?.balance_rappen ?? 0;
  };

  const byParent = useMemo(() => {
    const map = new Map<string | null, LedgerAccountNode[]>();
    for (const account of accounts) {
      const key = account.parent_id ?? null;
      (map.get(key) ?? map.set(key, []).get(key)!).push(account);
    }
    for (const list of map.values()) list.sort((a, b) => (a.sort_index ?? 0) - (b.sort_index ?? 0) || (a.number ?? "").localeCompare(b.number ?? ""));
    return map;
  }, [accounts]);

  // Summe einer Gruppe = Summe aller darunterliegenden Konten (Gruppen tragen selbst keine Buchungen)
  const groupSum = (node: LedgerAccountNode): number => {
    const children = byParent.get(node.id) ?? [];
    return children.reduce((sum, child) => sum + (child.is_group ? groupSum(child) : ownBalance(child)), 0);
  };

  const term = search.trim().toLowerCase();
  const matches = (node: LedgerAccountNode): boolean => {
    if (kindFilter !== "all" && node.kind !== kindFilter) return false;
    if (!term) return true;
    return (node.number ?? "").toLowerCase().includes(term) || (node.name ?? "").toLowerCase().includes(term) || (node.template_key ?? "").toLowerCase().includes(term);
  };
  // Eine Gruppe bleibt sichtbar, wenn sie selbst passt oder ein Nachfahre passt
  const subtreeVisible = (node: LedgerAccountNode): boolean =>
    matches(node) || (byParent.get(node.id) ?? []).some(subtreeVisible);

  const filtering = term !== "" || kindFilter !== "all";

  function openCreate(isGroup: boolean) {
    setEditing(null);
    setDraft({ ...EMPTY_DRAFT, is_group: isGroup });
    setFieldError("");
    setModalOpen(true);
  }

  function openEdit(node: LedgerAccountNode) {
    setEditing(node);
    setDraft({
      kind: node.kind, name: node.name ?? "", number: node.number ?? "", parent_id: node.parent_id,
      description: node.description ?? "", is_group: node.is_group,
    });
    setFieldError("");
    setModalOpen(true);
  }

  async function save() {
    if (busy || !draft.name.trim()) return;
    setBusy(true);
    setFieldError("");
    try {
      if (editing) {
        await browserApiFetch(bk(`/api/finance/ledger-accounts/${editing.id}`), {
          method: "PATCH",
          body: JSON.stringify({ name: draft.name.trim(), number: draft.number.trim() || null, parent_id: draft.parent_id, description: draft.description.trim() || null }),
        });
      } else {
        await browserApiFetch(bk("/api/finance/ledger-accounts"), {
          method: "POST",
          body: JSON.stringify({ kind: draft.kind, name: draft.name.trim(), number: draft.number.trim() || undefined, parent_id: draft.parent_id, is_group: draft.is_group, description: draft.description.trim() || undefined }),
        });
      }
      showToast(t(editing ? "accounting.saved" : "accounting.created"), "success");
      setModalOpen(false);
      await reload();
    } catch (error) {
      const code = accountErrorCode(error);
      if (code) setFieldError(t(`accounting.errors.${code}`));
      else showToast(t("accounting.errors.generic"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function archive(node: LedgerAccountNode, archived: boolean) {
    try {
      await browserApiFetch(bk(`/api/finance/ledger-accounts/${node.id}`), { method: "PATCH", body: JSON.stringify({ is_archived: archived }) });
      showToast(t(archived ? "accounting.archived" : "accounting.unarchived"), "success");
      await reload();
    } catch {
      showToast(t("accounting.errors.generic"), "error");
    }
  }

  async function remove(node: LedgerAccountNode) {
    const ok = await confirm({ title: t("accounting.deleteTitle"), message: t("accounting.deleteConfirm", { name: node.name ?? node.number ?? "" }), confirmLabel: t("accounting.delete"), tone: "danger" });
    if (!ok) return;
    try {
      await browserApiFetch(bk(`/api/finance/ledger-accounts/${node.id}`), { method: "DELETE" });
      showToast(t("accounting.deleted"), "success");
      await reload();
    } catch (error) {
      const code = accountErrorCode(error);
      showToast(code ? t(`accounting.errors.${code}`) : t("accounting.errors.generic"), "error");
    }
  }

  async function applyTemplate() {
    if (busy) return;
    setBusy(true);
    try {
      const next = await browserApiFetch<LedgerAccountChart>(bk("/api/finance/ledger-accounts/apply-template"), { method: "POST", body: JSON.stringify({ template: templateKey }) });
      if (next) setChart(next);
      showToast(t("accounting.templateApplied"), "success");
      setShowTemplate(false);
      await reload();
    } catch {
      showToast(t("accounting.errors.generic"), "error");
    } finally {
      setBusy(false);
    }
  }

  function rowActions(node: LedgerAccountNode) {
    const items: { label: string; onClick: () => void; danger?: boolean }[] = [
      { label: t("accounting.edit"), onClick: () => openEdit(node) },
    ];
    if (!node.is_group) {
      items.push({ label: t("accounting.showEntries"), onClick: () => { window.location.href = bk(`/finances/journal?account=${node.id}`); } });
    }
    if (!node.is_system) {
      items.push({ label: node.is_archived ? t("accounting.unarchive") : t("accounting.archive"), onClick: () => void archive(node, !node.is_archived) });
      if ((node.usage_count ?? 0) === 0 && (byParent.get(node.id)?.length ?? 0) === 0) {
        items.push({ label: t("accounting.delete"), onClick: () => void remove(node), danger: true });
      }
    }
    return <ActionMenu items={items} ariaLabel={node.name ?? node.number ?? ""} />;
  }

  const rows: ReactElement[] = [];
  const renderNode = (node: LedgerAccountNode, depth: number) => {
    if (filtering ? !subtreeVisible(node) : false) return;
    if (!showArchived && node.is_archived && !filtering) return;
    const children = byParent.get(node.id) ?? [];
    const isCollapsed = collapsed.has(node.id) && !filtering;
    const balance = node.is_group ? groupSum(node) : ownBalance(node);
    rows.push(
      <tr key={node.id} className={node.is_group ? "finance-chart-group" : node.is_archived ? "finance-chart-archived" : undefined}>
        <td>
          <span className={`finance-chart-number num finance-chart-depth-${Math.min(depth, 4)}`}>
            {node.is_group ? (
              <button
                type="button"
                className="finance-chart-toggle"
                aria-expanded={!isCollapsed}
                aria-label={isCollapsed ? t("accounting.expand") : t("accounting.collapse")}
                onClick={() => setCollapsed((prev) => { const next = new Set(prev); if (next.has(node.id)) next.delete(node.id); else next.add(node.id); return next; })}
              >
                <ActionIcon name={isCollapsed ? "chevronRight" : "chevronDown"} />
              </button>
            ) : null}
            {node.number ?? ""}
          </span>
        </td>
        <td>
          <span className="finance-chart-name">{node.name ?? (node.template_key ? t(`categories.templates.${node.template_key}`) : "")}</span>
          {node.is_money_account ? (
            <Link className="finance-chart-money" href={bk("/finances") as Route} title={t("accounting.moneyAccountHint")}>
              {t("accounting.moneyAccount")}
            </Link>
          ) : null}
          {node.is_archived ? <Badge variant="neutral">{t("accounting.archivedBadge")}</Badge> : null}
          {node.is_system ? <span className="muted finance-chart-system">{t("accounting.systemAccount")}</span> : null}
        </td>
        <td>{node.is_group ? <Badge variant="neutral">{t("accounting.groupBadge")}</Badge> : <Badge variant={KIND_BADGE[node.kind]}>{t(`accounting.kinds.${node.kind}`)}</Badge>}</td>
        <td className="num num-end">{money(balance)}</td>
        <td className="finance-chart-actions-cell">{canWrite && !yearClosed ? rowActions(node) : null}</td>
      </tr>
    );
    if (!isCollapsed) for (const child of children) renderNode(child, depth + 1);
  };
  for (const root of byParent.get(null) ?? []) renderNode(root, 0);

  const header = <KasseHeader active="/finances/accounts" showAccountsTab openCount={null} lead={t("accounting.lead")} books={books} titleExtra={<HelpPopover topic={t("accounting.categoryVsAccountTopic")} docs={{ page: "finanzen", anchor: "kontenplan" }}>{t("accounting.categoryVsAccount")}</HelpPopover>} actions={canWrite && !yearClosed ? (
    <>
      <button type="button" className="button-secondary" onClick={() => setShowTemplate(true)}>{t("accounting.applyTemplate")}</button>
      <button type="button" className="button-secondary" onClick={() => openCreate(true)}>{t("accounting.addGroup")}</button>
      <button type="button" className="button-primary" onClick={() => openCreate(false)}>{t("accounting.addAccount")}</button>
    </>
  ) : null} />;

  return (
    <div className="finance-chart">
      {header}
      <div className="finance-chart-explainer" role="note">
        <p>{t("accounting.categoryVsAccountLong")}</p>
      </div>
      {yearClosed ? <p className="finance-report-note" role="status">{t("accounting.yearClosedBanner")}</p> : null}
      {(chart?.number_hints?.length ?? 0) > 0 ? <p className="finance-report-warning" role="status">{t("accounting.numberHints", { count: chart!.number_hints!.length })}</p> : null}
      <div className="finance-chart-toolbar">
        <input className="finance-chart-search" type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t("accounting.searchPlaceholder")} aria-label={t("accounting.searchPlaceholder")} />
        <FilterTabs<AccountKind | "all">
          options={[{ value: "all", label: t("accounting.filterAll") }, ...KINDS.map((k) => ({ value: k, label: t(`accounting.kinds.${k}`) }))]}
          value={kindFilter}
          onChange={setKindFilter}
          ariaLabel={t("accounting.filterKind")}
        />
        <Switch checked={showArchived} onChange={(next) => { setShowArchived(next); void reload(next); }} label={t("accounting.showArchived")} />
      </div>
      <DataTable
        columns={[t("accounting.colNumber"), t("accounting.colName"), t("accounting.colKind"), { key: "balance", label: t("accounting.colBalance", { year: currentYear?.label ?? "" }), numeric: true }, t("accounting.colActions")]}
        emptyMessage={accounts.length === 0 ? t("accounting.empty") : t("accounting.emptyFilter")}
      >
        {rows}
      </DataTable>

      <Modal open={modalOpen} size="m" title={editing ? t("accounting.editTitle") : draft.is_group ? t("accounting.newGroupTitle") : t("accounting.newAccountTitle")} onClose={() => setModalOpen(false)}>
        <ModalSaveForm className="grid" onSubmit={(e) => { e.preventDefault(); return save(); }}>
          {!editing ? (
            <div className="field-stack">
              <span className="field-label">{t("accounting.kindLabel")}</span>
              <SearchableSelect<AccountKind, AccountKind>
                options={KINDS}
                getId={(k) => k}
                getLabel={(k) => t(`accounting.kinds.${k}`)}
                value={draft.kind}
                onChange={(k) => k && setDraft((d) => ({ ...d, kind: k, parent_id: null }))}
              />
            </div>
          ) : null}
          <label className="field-stack">
            <span className="field-label">{t("accounting.numberLabel")}</span>
            <input value={draft.number} maxLength={9} onChange={(e) => setDraft((d) => ({ ...d, number: e.target.value }))} placeholder={t("accounting.numberPlaceholder")} inputMode="numeric" />
            <span className="field-help">{t("accounting.numberHelp")}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("accounting.nameLabel")}</span>
            <input value={draft.name} maxLength={120} onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))} required autoFocus />
          </label>
          {!draft.is_group ? (
            <div className="field-stack">
              <span className="field-label">{t("accounting.parentLabel")}</span>
              <SearchableSelect<LedgerAccountNode, string>
                options={groupOptions.filter((g) => g.kind === draft.kind)}
                getId={(g) => g.id}
                getLabel={(g) => `${g.number ? `${g.number} ` : ""}${g.name ?? ""}`}
                value={draft.parent_id}
                onChange={(g) => setDraft((d) => ({ ...d, parent_id: g?.id ?? null }))}
                nullLabel={t("accounting.parentNone")}
              />
            </div>
          ) : null}
          <label className="field-stack">
            <span className="field-label">{t("accounting.descriptionLabel")}</span>
            <textarea value={draft.description} maxLength={500} rows={2} onChange={(e) => setDraft((d) => ({ ...d, description: e.target.value }))} />
          </label>
          {fieldError ? <p className="field-error" role="alert">{fieldError}</p> : null}
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setModalOpen(false)}>{t("accounting.cancel")}</button>
            <button data-modal-save type="submit" className="button-primary" disabled={busy || !draft.name.trim()}>{busy ? t("accounting.saving") : t("accounting.save")}</button>
          </div>
        </ModalSaveForm>
      </Modal>

      <Modal open={showTemplate} size="m" title={t("accounting.applyTemplateTitle")} description={t("accounting.applyTemplateDescription")} onClose={() => setShowTemplate(false)}>
        <ModalSaveForm className="grid" onSubmit={(e) => { e.preventDefault(); return applyTemplate(); }}>
          <div className="field-stack">
            <span className="field-label">{t("accounting.templateLabel")}</span>
            <FilterTabs<"jugendverein" | "verein">
              options={[{ value: "jugendverein", label: t("accounting.charts.jugendverein") }, { value: "verein", label: t("accounting.charts.verein") }]}
              value={templateKey}
              onChange={setTemplateKey}
              ariaLabel={t("accounting.templateLabel")}
            />
          </div>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setShowTemplate(false)}>{t("accounting.cancel")}</button>
            <button data-modal-save type="submit" className="button-primary" disabled={busy}>{busy ? t("accounting.saving") : t("accounting.applyTemplateSubmit")}</button>
          </div>
        </ModalSaveForm>
      </Modal>
    </div>
  );
}
