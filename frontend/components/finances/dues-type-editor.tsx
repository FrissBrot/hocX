"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { categoryLabel } from "@/components/finances/ledger-labels";
import { PostingAccountsHint } from "@/components/finances/posting-accounts-hint";
import { browserApiFetch } from "@/lib/api/client";
import { loadPostingAccounts } from "@/lib/finances/posting-accounts";
import { parseAmountInput } from "@/lib/utils/amount";
import { roleName } from "@/lib/permissions";
import { useToast } from "@/contexts/toast-context";
import type { DuesType, LedgerAccountNode, RoleRead, StructuredListDefinition } from "@/types/api";

type AssignMode = "list" | "role";

type TFunc = (key: string, values?: Record<string, string | number>) => string;

function accountLabel(account: LedgerAccountNode, t: TFunc): string {
  // Kassenbuch-Kategorien ab Werk haben keinen eigenen Namen, nur die Vorlage (template_key)
  const name = categoryLabel(account, t);
  if (account.number && name) return `${account.number} ${name}`;
  return name || account.number || "";
}

/**
 * Beitragsart anlegen/bearbeiten (F5, 1.18): Name, Betrag (Rappen), Ertragskonto und die Zuordnung
 * über eine Liste ODER eine Funktion/Rolle (keine Personenfelder). Genau eine Zuordnung ist nötig.
 */
export function DuesTypeEditor({
  bk,
  currency,
  type,
  onClose,
  onSaved,
}: {
  bk: (path: string) => string;
  currency: string;
  type: DuesType | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("finances");
  const tNav = useTranslations("nav");
  const showToast = useToast();

  const [name, setName] = useState(type?.name ?? "");
  const [amount, setAmount] = useState(type ? (type.amount_rappen / 100).toFixed(2) : "");
  const [incomeId, setIncomeId] = useState<string | null>(type?.income_account_id ?? null);
  const [mode, setMode] = useState<AssignMode>(type?.assign_role_id ? "role" : "list");
  const [listId, setListId] = useState<string | null>(type?.assign_list_id ?? null);
  const [roleId, setRoleId] = useState<string | null>(type?.assign_role_id ?? null);
  const [priority, setPriority] = useState(String(type?.priority ?? 0));
  const [saving, setSaving] = useState(false);

  const [incomeAccounts, setIncomeAccounts] = useState<LedgerAccountNode[]>([]);
  const [accountsState, setAccountsState] = useState<"error" | "empty" | null>(null);
  const [lists, setLists] = useState<StructuredListDefinition[]>([]);
  const [roles, setRoles] = useState<RoleRead[]>([]);

  function loadIncomeAccounts() {
    // Ohne Buchhaltung (nur Kassenbuch) die Ertrags-Kategorien des Buchs (1.19: vorher 403 → «Keine Ergebnisse»).
    // «Neu laden» im Hinweis lädt nur die Konten neu, die Eingaben im Formular bleiben.
    loadPostingAccounts(bk)
      .then((accounts) => {
        const income = accounts.filter((a) => a.kind === "income" && !a.is_group && !a.is_archived);
        setIncomeAccounts(income);
        setAccountsState(income.length ? null : "empty");
      })
      .catch(() => {
        setIncomeAccounts([]);
        setAccountsState("error");
      });
  }

  useEffect(() => {
    loadIncomeAccounts();
    browserApiFetch<StructuredListDefinition[]>("/api/lists").then((data) => setLists(data ?? [])).catch(() => setLists([]));
    browserApiFetch<RoleRead[]>("/api/roles").then((data) => setRoles(data ?? [])).catch(() => setRoles([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const amountRappen = (() => {
    const value = parseAmountInput(amount);
    return value === null ? null : Math.round(value * 100);
  })();
  const priorityValue = Number(priority);
  const priorityInvalid = priority.trim() === "" || !Number.isInteger(priorityValue) || priorityValue < 0 || priorityValue > 1000;
  const assignValid = mode === "list" ? listId !== null : roleId !== null;
  const canSave =
    name.trim() !== "" && amountRappen !== null && amountRappen >= 0 && incomeId !== null && assignValid && !priorityInvalid && !saving;

  async function save() {
    if (!canSave) return;
    setSaving(true);
    try {
      const body = JSON.stringify({
        name: name.trim(),
        amount_rappen: amountRappen,
        income_account_id: incomeId,
        assign_list_id: mode === "list" ? listId : null,
        assign_role_id: mode === "role" ? roleId : null,
        priority: priorityValue,
      });
      if (type) {
        await browserApiFetch(`/api/finance/dues/types/${type.id}`, { method: "PATCH", body });
      } else {
        await browserApiFetch(bk("/api/finance/dues/types"), { method: "POST", body });
      }
      showToast(t("dues.typeSaved"), "success");
      onSaved();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "dues.saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal open title={type ? t("dues.editTypeTitle") : t("dues.newTypeTitle")} onClose={onClose}>
      <div className="dues-field-group">
        <label className="field-stack">
          <span className="field-label">{t("dues.typeName")}</span>
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("dues.typeAmount", { currency })}</span>
          <input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="0.00" />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("dues.typeIncomeAccount")}</span>
          <SearchableSelect
            options={incomeAccounts}
            getId={(account) => account.id}
            getLabel={(account) => accountLabel(account, t)}
            value={incomeId}
            onChange={(account) => setIncomeId(account?.id ?? null)}
            placeholder={t("dues.typeIncomeAccountPlaceholder")}
          />
        </label>
        <PostingAccountsHint state={accountsState} kind="income" onRetry={loadIncomeAccounts} />

        <fieldset className="dues-assign-fieldset">
          <legend className="field-label">{t("dues.assignment")}</legend>
          <FilterTabs
            options={[
              { value: "list", label: t("dues.assignList") },
              { value: "role", label: t("dues.assignRole") },
            ]}
            value={mode}
            onChange={(value) => setMode(value as AssignMode)}
            ariaLabel={t("dues.assignment")}
          />
          {mode === "list" ? (
            <label className="field-stack dues-field-spaced">
              <span className="field-label">{t("dues.list")}</span>
              <SearchableSelect
                options={lists}
                getId={(list) => list.id}
                getLabel={(list) => list.name}
                value={listId}
                onChange={(list) => setListId(list?.id ?? null)}
                placeholder={t("dues.listPlaceholder")}
              />
            </label>
          ) : (
            <label className="field-stack dues-field-spaced">
              <span className="field-label">{t("dues.role")}</span>
              <SearchableSelect
                options={roles}
                getId={(role) => role.id}
                getLabel={(role) => roleName(role, tNav)}
                value={roleId}
                onChange={(role) => setRoleId(role?.id ?? null)}
                placeholder={t("dues.rolePlaceholder")}
              />
            </label>
          )}
          <span className="field-help">{t("dues.assignmentHelp")}</span>
          <StatusBanner tone="info" message={t("dues.familyHint")} />
        </fieldset>

        <label className="field-stack">
          <span className="field-label">{t("dues.typePriority")}</span>
          <input inputMode="numeric" value={priority} onChange={(e) => setPriority(e.target.value)} aria-invalid={priorityInvalid || undefined} />
          <span className="field-help">{t("dues.typePriorityHelp")}</span>
        </label>
      </div>
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onClose}>
          {t("dues.cancel")}
        </button>
        <button type="button" className="button-primary" onClick={save} disabled={!canSave} data-help-id="finances.dues.new_type">
          {t("dues.save")}
        </button>
      </div>
    </Modal>
  );
}
