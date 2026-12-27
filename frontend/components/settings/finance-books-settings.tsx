"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { MethodBackModal } from "@/components/settings/finance-method-back";
import { MethodSwitchModal } from "@/components/settings/finance-method-switch";
import { ProfileSection } from "@/components/settings/profile-section";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useRadioGroupKeys } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { reloadForSession } from "@/lib/session-caches";
import { formatDate } from "@/lib/utils/format";
import type { FinanceBook } from "@/types/api";

type Method = "cashbook" | "double";
type Chart = "jugendverein" | "verein";

const CHARTS: Chart[] = ["jugendverein", "verein"];
const METHODS: Method[] = ["cashbook", "double"];

/**
 * Einstellungen › Finanzen › Finanzbücher (FB, 1.18): mehrere unabhängige Bücher (Kassen) je
 * Organisation verwalten (anlegen mit Methode cashbook/double und Kontenrahmen, umbenennen, Standard
 * setzen, archivieren). Rechte mandantenweit (finances.manage). Spiegelt den Server-Fetch-/
 * `browserApiFetch`-/`reloadForSession`-Pfad der übrigen Finanzeinstellungen.
 */
export function FinanceBooksSettings({ initialBooks, readOnly = false, accountingEnabled = false }: { initialBooks: FinanceBook[]; readOnly?: boolean; accountingEnabled?: boolean }) {
  const t = useTranslations("finances");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const confirm = useConfirm();
  const [books, setBooks] = useState(initialBooks);
  const [showCreate, setShowCreate] = useState(false);
  const [renaming, setRenaming] = useState<FinanceBook | null>(null);
  // Methode umstellen (1.19 C3): weiteres Buch Kassenbuch -> doppelt, nur bei eingeschalteter Buchhaltung
  const [switching, setSwitching] = useState<FinanceBook | null>(null);
  // Rückweg doppelt -> Kassenbuch (1.19): Prüfliste, Stichtag, Pflicht-Häkchen
  const [switchingBack, setSwitchingBack] = useState<FinanceBook | null>(null);
  const [draft, setDraft] = useState<{ name: string; method: Method; chart: Chart; currency: string }>({
    name: "", method: "cashbook", chart: "verein", currency: "",
  });
  const [renameName, setRenameName] = useState("");
  const [busy, setBusy] = useState(false);
  // Methode als Radio-Kartengruppe (Pfeiltasten, Pos1/Ende; FB-Mockup «Methode als zwei Karten»).
  const methodItemProps = useRadioGroupKeys(
    METHODS.length,
    METHODS.indexOf(draft.method),
    (index) => setDraft((d) => ({ ...d, method: METHODS[index] })),
  );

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
    <Modal open={showCreate} title={t("books.createTitle")} onClose={() => setShowCreate(false)}>
      <ModalSaveForm className="grid" onSubmit={(event) => { event.preventDefault(); return createBook(); }}>
        <label className="field-stack">
          <span className="field-label">{t("books.nameLabel")}</span>
          <input value={draft.name} onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))} placeholder={t("books.namePlaceholder")} required autoFocus />
        </label>
        <div className="field-stack">
          <span className="field-label">{t("books.methodLabel")}</span>
          <div className="finance-book-methods" role="radiogroup" aria-label={t("books.methodLabel")}>
            {METHODS.map((method, index) => {
              const { ref, ...keys } = methodItemProps(index);
              const active = draft.method === method;
              const isDouble = method === "double";
              return (
                <button
                  key={method}
                  ref={ref}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  className={`finance-book-method${active ? " finance-book-method-active" : ""}`}
                  onClick={() => setDraft((d) => ({ ...d, method }))}
                  {...keys}
                >
                  <span className="finance-book-method-name">{t(isDouble ? "books.methodDouble" : "books.methodCashbook")}</span>
                  <span className="muted finance-book-method-desc">{t(isDouble ? "books.methodDoubleDesc" : "books.methodCashbookDesc")}</span>
                </button>
              );
            })}
          </div>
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
            <span className="field-help">{t("books.chartHelp")}</span>
          </div>
        ) : null}
        <label className="field-stack">
          <span className="field-label">{t("books.currencyLabel")}</span>
          <input value={draft.currency} maxLength={20} onChange={(e) => setDraft((d) => ({ ...d, currency: e.target.value }))} placeholder={t("books.currencyPlaceholder")} />
          <span className="field-help">{t("books.currencyHelp")}</span>
        </label>
        <StatusBanner tone="info" message={t("books.createDescription")} />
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
      ...(accountingEnabled && !book.is_default && !book.is_archived && book.method === "cashbook"
        ? [{ label: t("books.methodSwitch.menu"), onClick: () => setSwitching(book) }]
        : []),
      ...(!book.is_archived && book.method === "double"
        ? [{ label: book.cashbook_planned_from ? t("books.methodBack.menuPlanned") : t("books.methodBack.menu"), onClick: () => setSwitchingBack(book) }]
        : []),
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
              {book.cashbook_planned_from ? <Badge variant="warning">{t("books.methodBack.plannedBadge", { date: formatDate(book.cashbook_planned_from) })}</Badge> : null}
              {book.method === "cashbook" && book.cashbook_since ? <Badge variant="neutral">{t("books.methodBack.sinceBadge", { date: formatDate(book.cashbook_since) })}</Badge> : null}
            </td>
            <td>{canWrite ? rowActions(book) : null}</td>
          </tr>
        ))}
      </DataTable>
      <p className="muted finance-books-help">{t("books.tableHelp")}</p>
      {createModal}
      {renameModal}
      {canWrite ? (
        <>
        <MethodBackModal
          book={switchingBack}
          onClose={() => setSwitchingBack(null)}
          onDone={() => { setSwitchingBack(null); void reload(); reloadForSession("/tenant-settings/finance"); }}
        />
        <MethodSwitchModal
          book={switching}
          onClose={() => setSwitching(null)}
          onDone={() => { setSwitching(null); void reload(); reloadForSession("/tenant-settings/finance"); }}
        />
        </>
      ) : null}
    </ProfileSection>
  );
}
