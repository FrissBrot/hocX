"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { BookMethodPreview, FinanceBook } from "@/types/api";

type Chart = "jugendverein" | "verein";
const CHARTS: Chart[] = ["jugendverein", "verein"];
const KNOWN_ERRORS = new Set(["already_double", "book_archived", "accounting_disabled", "open_items_inconsistent", "chart_required"]);

function errorCode(error: unknown): string {
  return error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail
    ? String((error.detail as { code: unknown }).code)
    : "";
}

/**
 * Vorschau der Eröffnungsbuchungen beim Wechsel Kassenbuch -> doppelte Buchhaltung (1.19 C3, Mockup Nr. 91).
 * Der Server führt die Umstellung zur Probe aus und verwirft sie (POST /finance/books/{id}/method-preview), so dass
 * hier genau die Buchungen stehen, die «Umstellen» danach schreibt. Auch im Einschalten-Dialog des Standard-Buchs.
 */
export function MethodSwitchPreview({ bookId, chart, currency }: { bookId: string; chart: Chart; currency: string }) {
  const t = useTranslations("finances.books.methodSwitch");
  const locale = useLocale();
  const [preview, setPreview] = useState<BookMethodPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  useEffect(() => {
    let active = true;
    setPreview(null);
    setError(null);
    browserApiFetch<BookMethodPreview>(`/api/finance/books/${bookId}/method-preview`, { method: "POST", body: JSON.stringify({ chart }) })
      .then((data) => { if (active) setPreview(data); })
      .catch((err: unknown) => {
        if (!active) return;
        const code = errorCode(err);
        setError(KNOWN_ERRORS.has(code) ? t(`errors.${code}`) : t("errors.generic"));
      });
    return () => { active = false; };
  }, [bookId, chart, t]);

  if (error) return <StatusBanner tone="error" message={error} />;
  if (!preview) return <p className="muted" role="status">{t("loading")}</p>;
  // Design 1.19 Nr. 91: eigener Abschnitt «Eröffnungsbuchungen»; keine offenen Rechnungen = Auskunft, widersprüchliche = Warnung
  return (
    <div className="grid">
      {preview.skipped.length > 0 ? (
        <StatusBanner tone="warning" title={t("skippedTitle", { numbers: preview.skipped.join(", ") })} message={t("skippedHint")} />
      ) : null}
      {preview.entries.length === 0 ? (
        <StatusBanner tone="info" title={t("noEntriesTitle")} message={t("noEntriesHint")} />
      ) : (
        <section className="grid">
          <h3 className="section-title">{t("sectionOpening")}</h3>
          <p className="field-help">
            {t("summary", {
              receivables: preview.receivables, receivablesAmount: money(preview.receivables_rappen),
              payables: preview.payables, payablesAmount: money(preview.payables_rappen),
            })}
          </p>
          <DataTable
            columns={[
              t("colDate"), t("colDocument"), t("colAccount"),
              { key: "debit", label: t("colDebit"), numeric: true },
              { key: "credit", label: t("colCredit"), numeric: true },
            ]}
          >
            {preview.entries.flatMap((entry, entryIndex) =>
              entry.lines.map((line, lineIndex) => (
                <tr key={`${entryIndex}-${lineIndex}`}>
                  <td className="num">{lineIndex === 0 ? formatDate(entry.entry_date) : ""}</td>
                  <td>{lineIndex === 0 ? `${t(`kind.${entry.kind}`)} ${entry.document_number ?? ""}` : ""}</td>
                  <td>{line.account_number ? `${line.account_number} ${line.account_name}` : line.account_name}</td>
                  <td className="num num-end">{line.debit_rappen ? money(line.debit_rappen) : ""}</td>
                  <td className="num num-end">{line.credit_rappen ? money(line.credit_rappen) : ""}</td>
                </tr>
              )),
            )}
          </DataTable>
          <p className="field-help">{t("rules")}</p>
        </section>
      )}
    </div>
  );
}

/** Dialog «Auf doppelte Buchhaltung umstellen» für ein weiteres Buch (Kassenbuch): Kontenrahmen, Vorschau, Umstellen. */
export function MethodSwitchModal({ book, onClose, onDone }: { book: FinanceBook | null; onClose: () => void; onDone: () => void }) {
  const t = useTranslations("finances.books.methodSwitch");
  const tBooks = useTranslations("finances");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const [chart, setChart] = useState<Chart>("verein");
  const [busy, setBusy] = useState(false);

  async function submit() {
    if (!book || busy) return;
    setBusy(true);
    try {
      await browserApiFetch<FinanceBook>(`/api/finance/books/${book.id}/method`, { method: "POST", body: JSON.stringify({ chart }) });
      showToast(t("doneBook", { book: book.name }), "success");
      onDone();
    } catch (error) {
      const code = errorCode(error);
      showToast(KNOWN_ERRORS.has(code) ? t(`errors.${code}`) : t("errors.generic"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={book !== null}
      size="l"
      title={t("titleShort")}
      description={book?.name}
      onClose={onClose}
      footerStart={<span className="muted">{t("closedYearsStay")}</span>}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{tCommon("cancel")}</button>
          <button type="button" className="button-primary" disabled={busy} onClick={() => void submit()}>
            {busy ? tBooks("books.saving") : t("submit")}
          </button>
        </div>
      }
    >
      {book ? (
        <div className="grid">
          <div className="field-stack">
            <span className="field-label">{tBooks("books.chartLabel")}</span>
            <SearchableSelect<Chart, Chart>
              options={CHARTS}
              getId={(item) => item}
              getLabel={(item) => tBooks(`accounting.charts.${item}`)}
              value={chart}
              onChange={(item) => item && setChart(item)}
              placeholder={tBooks("books.chartPlaceholder")}
            />
          </div>
          <MethodSwitchPreview bookId={book.id} chart={chart} currency={book.currency} />
        </div>
      ) : null}
    </Modal>
  );
}
