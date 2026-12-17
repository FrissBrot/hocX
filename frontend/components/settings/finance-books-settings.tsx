"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ProfileSection } from "@/components/settings/profile-section";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { reloadForSession } from "@/lib/session-caches";
import type { FinanceBook } from "@/types/api";

type Method = "cashbook" | "double";
type Chart = "jugendverein" | "verein";

const CHARTS: Chart[] = ["jugendverein", "verein"];

/**
 * Einstellungen › Finanzen › Finanzbücher (FB, 1.18): mehrere unabhängige Bücher (Kassen) je
 * Organisation verwalten (anlegen mit Methode cashbook/double und Kontenrahmen, umbenennen, Standard
 * setzen, archivieren). Rechte mandantenweit (finances.manage). Spiegelt den Server-Fetch-/
 * `browserApiFetch`-/`reloadForSession`-Pfad der übrigen Finanzeinstellungen.
 */
export function FinanceBooksSettings({ initialBooks, readOnly = false }: { initialBooks: FinanceBook[]; readOnly?: boolean }) {
  const t = useTranslations("finances");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const confirm = useConfirm();
  const [books, setBooks] = useState(initialBooks);
  const [showCreate, setShowCreate] = useState(false);
  const [renaming, setRenaming] = useState<FinanceBook | null>(null);
  const [draft, setDraft] = useState<{ name: string; method: Method; chart: Chart; currency: string }>({
    name: "", method: "cashbook", chart: "verein", currency: "",
  });
  const [renameName, setRenameName] = useState("");
  const [busy, setBusy] = useState(false);

  function bookError(error: unknown): string {
    const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail
      ? String((error.detail as { code: unknown }).code)
      : "";
    const known = new Set([
      "name_invalid", "method_invalid", "chart_required", "chart_invalid", "not_found",
      "default_archived", "archived", "default_missing",
    ]);
    return known.has(code) ? t(`books.errors.${code}`) : t("books.errors.generic");
  }

  async function reload() {
    const data = await browserApiFetch<FinanceBook[]>("/api/finance/books").catch(() => null);
    if (data) setBooks(data);
  }

  async function createBook() {
    if (busy || !draft.name.trim()) return;
    setBusy(true);
    try {
      const body: Record<string, string> = { name: draft.name.trim(), method: draft.method };
      if (draft.method === "double") body.chart = draft.chart;
      if (draft.currency.trim()) body.currency = draft.currency.trim();
      await browserApiFetch<FinanceBook>("/api/finance/books", { method: "POST", body: JSON.stringify(body) });
      showToast(t("books.created"), "success");
      setShowCreate(false);
      setDraft({ name: "", method: "cashbook", chart: "verein", currency: "" });
      await reload();
      // Features/Navigation sehen das zusätzliche Buch (Umschalter erscheint ab dem zweiten Buch)
      reloadForSession("/tenant-settings/finance");
    } catch (error) {
      showToast(bookError(error), "error");
    } finally {
      setBusy(false);
    }
  }

  async function doRename() {
    if (busy || !renaming || !renameName.trim()) return;
    setBusy(true);
    try {
      await browserApiFetch<FinanceBook>(`/api/finance/books/${renaming.id}`, {
        method: "PATCH", body: JSON.stringify({ name: renameName.trim() }),
      });
      showToast(t("books.renamed"), "success");
      setRenaming(null);
      await reload();
    } catch (error) {
      showToast(bookError(error), "error");
    } finally {
      setBusy(false);
    }
  }

  async function setDefault(book: FinanceBook) {
    const ok = await confirm({
      title: t("books.setDefaultConfirmTitle"), message: t("books.setDefaultConfirmMessage"),
      confirmLabel: t("books.setDefaultConfirmLabel"),
    });
    if (!ok) return;
    try {
      await browserApiFetch<FinanceBook>(`/api/finance/books/${book.id}/default`, { method: "POST" });
      showToast(t("books.defaultSet"), "success");
      await reload();
      reloadForSession("/tenant-settings/finance");
    } catch (error) {
      showToast(bookError(error), "error");
    }
  }

  async function toggleArchive(book: FinanceBook) {
    if (!book.is_archived) {
      const ok = await confirm({
        title: t("books.archiveConfirmTitle"), message: t("books.archiveConfirmMessage"),
        confirmLabel: t("books.archiveConfirmLabel"),
      });
      if (!ok) return;
    }
    try {
      const path = book.is_archived ? "unarchive" : "archive";
      await browserApiFetch<FinanceBook>(`/api/finance/books/${book.id}/${path}`, { method: "POST" });
      showToast(t(book.is_archived ? "books.unarchived" : "books.archived"), "success");
      await reload();
      reloadForSession("/tenant-settings/finance");
    } catch (error) {
      showToast(bookError(error), "error");
    }
  }

  const canWrite = !readOnly;

  const createModal = canWrite ? (
    <Modal open={showCreate} title={t("books.createTitle")} description={t("books.createDescription")} onClose={() => setShowCreate(false)}>
      <ModalSaveForm className="grid" onSubmit={(event) => { event.preventDefault(); return createBook(); }}>
        <label className="field-stack">
          <span className="field-label">{t("books.nameLabel")}</span>
          <input value={draft.name} onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))} placeholder={t("books.namePlaceholder")} required autoFocus />
        </label>
        <div className="field-stack">
          <span className="field-label">{t("books.methodLabel")}</span>
          <FilterTabs<Method>
            options={[
              { value: "cashbook", label: t("books.methodCashbook") },
              { value: "double", label: t("books.methodDouble") },
            ]}
            value={draft.method}
            onChange={(method) => setDraft((d) => ({ ...d, method }))}
            ariaLabel={t("books.methodLabel")}
          />
          <span className="field-help">{t("books.methodHelp")}</span>
        </div>
        {draft.method === "double" ? (
          <div className="field-stack">
            <span className="field-label">{t("books.chartLabel")}</span>
            <SearchableSelect<Chart, Chart>
              options={CHARTS}
              getId={(chart) => chart}
              getLabel={(chart) => t(`accounting.charts.${chart}`)}
              value={draft.chart}
              onChange={(chart) => chart && setDraft((d) => ({ ...d, chart }))}
              placeholder={t("books.chartPlaceholder")}
            />
          </div>
        ) : null}
        <label className="field-stack">
          <span className="field-label">{t("books.currencyLabel")}</span>
          <input value={draft.currency} maxLength={20} onChange={(e) => setDraft((d) => ({ ...d, currency: e.target.value }))} placeholder={t("books.currencyPlaceholder")} />
          <span className="field-help">{t("books.currencyHelp")}</span>
        </label>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setShowCreate(false)}>{tCommon("cancel")}</button>
          <button data-modal-save type="submit" className="button-primary" disabled={busy || !draft.name.trim()}>
            {busy ? t("books.saving") : t("books.createSubmit")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  ) : null;

  const renameModal = canWrite ? (
    <Modal open={renaming !== null} title={t("books.renameTitle")} onClose={() => setRenaming(null)}>
      <ModalSaveForm className="grid" onSubmit={(event) => { event.preventDefault(); return doRename(); }}>
        <label className="field-stack">
          <span className="field-label">{t("books.nameLabel")}</span>
          <input value={renameName} onChange={(e) => setRenameName(e.target.value)} required autoFocus />
        </label>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setRenaming(null)}>{tCommon("cancel")}</button>
          <button data-modal-save type="submit" className="button-primary" disabled={busy || !renameName.trim()}>
            {busy ? t("books.saving") : t("books.renameSubmit")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  ) : null;

  function rowActions(book: FinanceBook) {
    const items = [
      { label: t("books.rename"), onClick: () => { setRenaming(book); setRenameName(book.name); } },
      ...(book.is_default || book.is_archived ? [] : [{ label: t("books.setDefault"), onClick: () => void setDefault(book) }]),
      ...(book.is_default
        ? []
        : [{ label: book.is_archived ? t("books.unarchive") : t("books.archive"), onClick: () => void toggleArchive(book), danger: !book.is_archived }]),
    ];
    return <ActionMenu items={items} ariaLabel={book.name} />;
  }

  return (
    <ProfileSection id="books" title={t("books.title")} description={t("books.lead")}>
      {canWrite ? (
        <div className="finance-books-actions">
          <button type="button" className="button-primary" onClick={() => setShowCreate(true)}>{t("books.create")}</button>
        </div>
      ) : null}
      <DataTable
        columns={[t("books.colName"), t("books.colMethod"), t("books.colChart"), t("books.colCurrency"), t("books.colStatus"), t("books.colActions")]}
        emptyMessage={t("books.empty")}
      >
        {books.map((book) => (
          <tr key={book.id}>
            <td>{book.name}</td>
            <td>{t(book.method === "double" ? "books.methodDouble" : "books.methodCashbook")}</td>
            <td>{book.chart ? t(`accounting.charts.${book.chart}`) : <span className="muted">–</span>}</td>
            <td>{book.currency}</td>
            <td>
              {book.is_default ? <Badge variant="info">{t("books.defaultBadge")}</Badge> : null}
              {book.is_archived ? <Badge variant="neutral">{t("books.archivedBadge")}</Badge> : null}
            </td>
            <td>{canWrite ? rowActions(book) : null}</td>
          </tr>
        ))}
      </DataTable>
      {createModal}
      {renameModal}
    </ProfileSection>
  );
}
