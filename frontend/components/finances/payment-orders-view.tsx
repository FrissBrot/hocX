"use client";

import "@/app/styles/payment-orders.css";

import { useState } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { financeErrorMessage, needsNotExecutedConfirm } from "@/components/finances/finance-errors";
import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { parseAmountToRappen } from "@/lib/utils/amount";
import { formatDate, formatMoney, formatTime } from "@/lib/utils/format";
import type {
  FinanceAccount,
  FinanceBook,
  PaymentOrderLineWrite,
  PaymentOrderListResponse,
  PaymentOrderRead,
  PaymentReferenceType,
} from "@/types/api";

type View = { kind: "list" } | { kind: "editor"; order: PaymentOrderRead };

const REFERENCE_TYPES: PaymentReferenceType[] = ["QRR", "SCOR", "NON"];

/** pain.001-Datei vom Server holen und im Browser speichern (gemeinsam für Liste und Editor).
 *  hocX sendet nichts an die Bank - die Datei lädt der Nutzer selbst ins E-Banking hoch. */
async function savePain001File(id: string): Promise<boolean> {
  const res = await fetch(`${browserApiBaseUrl}/api/finance/payment-orders/${id}/pain001`, {
    method: "POST",
    credentials: "include",
  });
  if (!res.ok) return false;
  const blob = await res.blob();
  const disposition = res.headers.get("content-disposition") ?? "";
  const name = /filename="?([^";]+)"?/i.exec(disposition)?.[1];
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name ?? `pain001-${id}.xml`;
  link.click();
  URL.revokeObjectURL(url);
  return true;
}

/**
 * Kasse › Zahlungsaufträge (Paket 9, 1.18): Liste der Aufträge, Editor mit Zahlungszeilen und der
 * Download der pain.001-Datei. Alle Abrufe laufen im aktiven Buch (`bk`). hocX sendet nichts an die
 * Bank - die erzeugte Datei lädt der Nutzer selbst ins E-Banking hoch.
 */
export function PaymentOrdersView({
  books,
  initialList,
  accounts,
  currency,
  canWrite,
}: {
  books: FinanceBook[];
  initialList: PaymentOrderListResponse;
  accounts: FinanceAccount[];
  currency: string;
  canWrite: boolean;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rp: number) => formatMoney(rp / 100, currency, locale, { currencyFirst: true });

  const [list, setList] = useState<PaymentOrderListResponse>(initialList);
  const [view, setView] = useState<View>({ kind: "list" });
  const [orderForm, setOrderForm] = useState<{ open: boolean }>({ open: false });
  const [busy, setBusy] = useState(false);

  async function reload() {
    try {
      const next = await browserApiFetch<PaymentOrderListResponse>(bk("/api/finance/payment-orders"));
      setList(next);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "paymentOrders.saveFailed"), "error");
    }
  }

  async function openOrder(id: string) {
    try {
      const order = await browserApiFetch<PaymentOrderRead>(`/api/finance/payment-orders/${id}`);
      setView({ kind: "editor", order });
    } catch (error) {
      showToast(financeErrorMessage(error, t, "paymentOrders.saveFailed"), "error");
    }
  }

  async function deleteOrder(id: string) {
    const ok = await confirm({ message: t("paymentOrders.deleteOrderConfirm"), confirmLabel: t("paymentOrders.deleteLabel"), tone: "danger" });
    if (!ok) return;
    try {
      try {
        await browserApiFetch(`/api/finance/payment-orders/${id}`, { method: "DELETE" });
      } catch (error) {
        if (!needsNotExecutedConfirm(error)) throw error;
        // Heruntergeladen mit Lieferanten-/Rückzahlungszeilen: nur löschen, wenn die Datei nicht ausgeführt wurde
        const sure = await confirm({ message: t("paymentOrders.confirmNotExecuted"), confirmLabel: t("paymentOrders.deleteLabel"), tone: "danger" });
        if (!sure) return;
        await browserApiFetch(`/api/finance/payment-orders/${id}?confirm_not_executed=true`, { method: "DELETE" });
      }
      showToast(t("paymentOrders.deleted"), "success");
      await reload();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "paymentOrders.deleteFailed"), "error");
    }
  }

  async function downloadPain001(id: string) {
    setBusy(true);
    try {
      if (await savePain001File(id)) {
        showToast(t("paymentOrders.downloadStarted"), "success");
        await reload();
      } else {
        showToast(t("paymentOrders.downloadFailed"), "error");
      }
    } catch {
      showToast(t("paymentOrders.downloadFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  if (view.kind === "editor") {
    return (
      <OrderEditor
        order={view.order}
        accounts={accounts}
        currency={currency}
        canWrite={canWrite}
        onBack={() => { setView({ kind: "list" }); void reload(); }}
        onChange={(order) => setView({ kind: "editor", order })}
      />
    );
  }

  return (
    <div className="po-page">
      <KasseHeader
        active="/finances/payment-orders"
        showAccountsTab
        openCount={null}
        books={books}
        lead={t("paymentOrders.pageDescription")}
        actions={canWrite ? (
          <button type="button" className="button-primary" onClick={() => setOrderForm({ open: true })}>
            {t("paymentOrders.newOrder")}
          </button>
        ) : undefined}
      />

      <section className="panel">
        <StatusBanner tone="info" message={t("paymentOrders.infoBanner")} />
        <DataToolbar title={t("paymentOrders.pageTitle")} />
        <DataTable
          columns={[
            t("paymentOrders.colTitle"),
            t("paymentOrders.colStatus"),
            { key: "lines", label: t("paymentOrders.colLines"), numeric: true },
            { key: "total", label: t("paymentOrders.colTotal"), numeric: true },
            t("paymentOrders.colExecution"),
            { key: "actions", label: "" },
          ]}
          emptyMessage={t("paymentOrders.empty")}
        >
          {list.orders.map((order) => (
            <tr key={order.id}>
              <td>
                <button type="button" className="po-link" onClick={() => void openOrder(order.id)}>{order.title}</button>
              </td>
              <td>
                <Badge variant={order.status === "exported" ? "info" : "neutral"} dot={order.status === "exported"}>
                  {order.status === "exported" ? t("paymentOrders.statusExported") : t("paymentOrders.statusDraft")}
                </Badge>
              </td>
              <td className="num num-end">{order.line_count}</td>
              <td className="num num-end">{money(order.total_rappen)}</td>
              <td className="num">{order.execution_date ? formatDate(order.execution_date) : "–"}</td>
              <td className="po-row-actions">
                <ActionMenu
                  ariaLabel={t("paymentOrders.rowActions", { title: order.title })}
                  data-help-id="finances.payment_orders.download"
                  items={[
                    {
                      label: order.status === "exported" ? t("paymentOrders.redownload") : t("paymentOrders.download"),
                      onClick: () => void downloadPain001(order.id),
                      disabled: busy || order.line_count === 0,
                    },
                    // Heruntergeladene Aufträge sind gesperrt: nur noch «Erneut herunterladen».
                    ...(order.status === "exported"
                      ? []
                      : [{ label: t("paymentOrders.editOrder"), onClick: () => void openOrder(order.id) }]),
                    ...(canWrite && order.status !== "exported"
                      ? [{ label: t("paymentOrders.deleteLabel"), onClick: () => void deleteOrder(order.id), danger: true, separatorBefore: true }]
                      : []),
                  ]}
                />
              </td>
            </tr>
          ))}
        </DataTable>
      </section>

      {orderForm.open ? (
        <OrderHeaderModal
          accounts={accounts}
          title={t("paymentOrders.newOrder")}
          initial={null}
          onClose={() => setOrderForm({ open: false })}
          onSubmit={async (payload) => {
            try {
              const order = await browserApiFetch<PaymentOrderRead>(bk("/api/finance/payment-orders"), {
                method: "POST",
                body: JSON.stringify(payload),
              });
              setOrderForm({ open: false });
              setView({ kind: "editor", order });
            } catch (error) {
              showToast(financeErrorMessage(error, t, "paymentOrders.saveFailed"), "error");
            }
          }}
        />
      ) : null}
    </div>
  );
}

// --- Auftrag-Editor (Kopf + Zeilen) -------------------------------------------------------------

function OrderEditor({
  order, accounts, currency, canWrite, onBack, onChange,
}: {
  order: PaymentOrderRead;
  accounts: FinanceAccount[];
  currency: string;
  canWrite: boolean;
  onBack: () => void;
  onChange: (order: PaymentOrderRead) => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const money = (rp: number) => formatMoney(rp / 100, currency, locale, { currencyFirst: true });
  const amount = (rp: number) => formatMoney(rp / 100, "", locale);

  const [headerOpen, setHeaderOpen] = useState(false);
  const [lineEditor, setLineEditor] = useState<{ line: PaymentOrderRead["lines"][number] | null } | null>(null);
  const [downloading, setDownloading] = useState(false);
  const exported = order.status === "exported";

  async function refresh() {
    const next = await browserApiFetch<PaymentOrderRead>(`/api/finance/payment-orders/${order.id}`);
    onChange(next);
  }

  async function download() {
    setDownloading(true);
    try {
      if (await savePain001File(order.id)) {
        showToast(t("paymentOrders.downloadStarted"), "success");
        await refresh();
      } else {
        showToast(t("paymentOrders.downloadFailed"), "error");
      }
    } catch {
      showToast(t("paymentOrders.downloadFailed"), "error");
    } finally {
      setDownloading(false);
    }
  }

  async function removeLine(lineId: string) {
    const ok = await confirm({ message: t("paymentOrders.deleteLineConfirm"), confirmLabel: t("paymentOrders.deleteLabel"), tone: "danger" });
    if (!ok) return;
    try {
      const url = `/api/finance/payment-orders/${order.id}/lines/${lineId}`;
      let next: PaymentOrderRead;
      try {
        next = await browserApiFetch<PaymentOrderRead>(url, { method: "DELETE" });
      } catch (error) {
        if (!needsNotExecutedConfirm(error)) throw error;
        const sure = await confirm({ message: t("paymentOrders.confirmNotExecuted"), confirmLabel: t("paymentOrders.deleteLabel"), tone: "danger" });
        if (!sure) return;
        next = await browserApiFetch<PaymentOrderRead>(`${url}?confirm_not_executed=true`, { method: "DELETE" });
      }
      onChange(next);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "paymentOrders.deleteFailed"), "error");
    }
  }

  const editable = canWrite && !exported;
  const accountName = accounts.find((a) => a.id === order.account_id)?.name ?? null;
  const subtitle = order.execution_date
    ? accountName
      ? t("paymentOrders.orderSubtitleAccount", { date: formatDate(order.execution_date), account: accountName })
      : t("paymentOrders.orderSubtitle", { date: formatDate(order.execution_date) })
    : accountName;

  return (
    <div className="po-page">
      <div className="po-editor-head">
        <button type="button" className="button-secondary button-ghost" onClick={onBack} aria-label={t("paymentOrders.back")}>←</button>
        <div className="po-editor-heading">
          <h1 className="po-editor-title">
            {order.title}{" "}
            <Badge variant={exported ? "info" : "neutral"} dot={exported}>
              {exported ? t("paymentOrders.statusExported") : t("paymentOrders.statusDraft")}
            </Badge>
          </h1>
          {subtitle ? <p className="muted po-editor-sub">{subtitle}</p> : null}
        </div>
        <div className="po-editor-actions">
          {editable ? (
            <button type="button" className="button-secondary" onClick={() => setHeaderOpen(true)}>{t("paymentOrders.editOrder")}</button>
          ) : null}
          <button
            type="button"
            className={exported ? "button-secondary" : "button-primary"}
            disabled={downloading || order.line_count === 0}
            onClick={() => void download()}
            data-help-id="finances.payment_orders.download"
          >
            {exported ? t("paymentOrders.redownload") : t("paymentOrders.download")}
          </button>
        </div>
      </div>

      {exported && order.exported_at ? (
        <StatusBanner tone="info" message={t("paymentOrders.lockedHint", { date: formatDate(order.exported_at), time: formatTime(order.exported_at, locale) })} />
      ) : null}

      <section className="panel">
        <dl className="po-summary">
          <div><dt>{t("paymentOrders.debtorNameLabel")}</dt><dd>{order.debtor_name}</dd></div>
          <div><dt>{t("paymentOrders.debtorIbanLabel")}</dt><dd>{order.debtor_iban}</dd></div>
        </dl>
      </section>

      <section className="panel">
        <DataToolbar title={t("paymentOrders.linesTitle")} />
        <DataTable
          columns={[
            t("paymentOrders.creditorNameLabel"),
            t("paymentOrders.colOrigin"),
            t("paymentOrders.colIban"),
            { key: "amount", label: t("paymentOrders.amountLabel"), numeric: true },
            { key: "actions", label: t("paymentOrders.rowActions", { title: order.title }), header: <span className="sr-only">{t("paymentOrders.rowActions", { title: order.title })}</span> },
          ]}
          emptyMessage={t("paymentOrders.noLines")}
        >
          {order.lines.map((line) => (
            <tr key={line.id}>
              <td>
                <span className="po-cell-main">{line.creditor_name}</span>
                <span className="po-cell-sub muted">
                  {line.supplier_invoice_id
                    ? t("paymentOrders.lineInvoice", { number: line.supplier_invoice_number ?? "" })
                    : line.reference_type === "NON" ? (line.message || "–") : `${line.reference_type} ${line.reference ?? ""}`}
                  {line.supplier_discount_rappen ? <> · {t("paymentOrders.supplierDiscount", { amount: money(line.supplier_discount_rappen) })}</> : null}
                </span>
              </td>
              <td>
                {line.supplier_invoice_id
                  ? <Badge variant="neutral">{t("paymentOrders.originSupplier")}</Badge>
                  : <span className="muted">{t("paymentOrders.originManual")}</span>}
              </td>
              <td className="po-iban">{line.address_hidden ? t("paymentOrders.protectedValue") : line.creditor_iban}</td>
              <td className="num num-end">{amount(line.amount_rappen)}</td>
              <td className="po-row-actions">
                {/* Zeilen aus Lieferantenrechnungen sind gesperrt und verlinkt (1.19 GP6): nur öffnen oder entfernen, nie ändern */}
                {line.supplier_invoice_id ? (
                  <>
                    <Link className="button-icon-soft" href={withBook(`/finances/supplier-invoices?invoice=${line.supplier_invoice_id}`, order.book_id) as Route}
                          aria-label={t("paymentOrders.openInvoice")} title={t("paymentOrders.openInvoice")}>
                      <ActionIcon name="link" aria-hidden="true" />
                    </Link>
                    {editable ? (
                      <button type="button" className="button-icon-soft button-icon-soft-danger" onClick={() => void removeLine(line.id)}
                              aria-label={t("paymentOrders.deleteLabel")}>
                        <ActionIcon name="delete" aria-hidden="true" />
                      </button>
                    ) : null}
                  </>
                ) : editable ? (
                  <ActionMenu ariaLabel={t("paymentOrders.lineActions", { name: line.creditor_name })} items={[
                    { label: t("paymentOrders.editLine"), onClick: () => setLineEditor({ line }) },
                    { label: t("paymentOrders.deleteLabel"), onClick: () => void removeLine(line.id), danger: true, separatorBefore: true },
                  ]} />
                ) : null}
              </td>
            </tr>
          ))}
        </DataTable>
        {order.lines.length > 0 ? (
          <p className="po-sum-row num">
            <span>{t("paymentOrders.footerCount", { count: order.lines.length })}</span>
            <span>{money(order.total_rappen)}</span>
          </p>
        ) : null}
        {editable ? (
          <div className="po-add-row">
            <Link className="button-secondary" href={withBook("/finances/supplier-invoices", order.book_id) as Route}>{t("paymentOrders.addFromSupplier")}</Link>
            <button type="button" className="button-secondary" onClick={() => setLineEditor({ line: null })}>{t("paymentOrders.addLine")}</button>
          </div>
        ) : null}
      </section>

      {headerOpen ? (
        <OrderHeaderModal
          accounts={accounts}
          title={t("paymentOrders.editOrder")}
          initial={order}
          onClose={() => setHeaderOpen(false)}
          onSubmit={async (payload) => {
            try {
              const next = await browserApiFetch<PaymentOrderRead>(`/api/finance/payment-orders/${order.id}`, {
                method: "PUT",
                body: JSON.stringify(payload),
              });
              onChange(next);
              setHeaderOpen(false);
            } catch (error) {
              showToast(financeErrorMessage(error, t, "paymentOrders.saveFailed"), "error");
            }
          }}
        />
      ) : null}

      {lineEditor ? (
        <LineEditorModal
          line={lineEditor.line}
          currency={currency}
          onClose={() => setLineEditor(null)}
          onSubmit={async (payload) => {
            try {
              const path = lineEditor.line
                ? `/api/finance/payment-orders/${order.id}/lines/${lineEditor.line.id}`
                : `/api/finance/payment-orders/${order.id}/lines`;
              const next = await browserApiFetch<PaymentOrderRead>(path, {
                method: lineEditor.line ? "PUT" : "POST",
                body: JSON.stringify(payload),
              });
              onChange(next);
              setLineEditor(null);
              showToast(t("paymentOrders.lineSaved"), "success");
            } catch (error) {
              showToast(financeErrorMessage(error, t, "paymentOrders.saveFailed"), "error");
            }
          }}
        />
      ) : null}
    </div>
  );
}

// --- Modal: Auftrag-Kopf ------------------------------------------------------------------------

function OrderHeaderModal({
  accounts, title, initial, onClose, onSubmit,
}: {
  accounts: FinanceAccount[];
  title: string;
  initial: PaymentOrderRead | null;
  onClose: () => void;
  onSubmit: (payload: Record<string, unknown>) => Promise<void>;
}) {
  const t = useTranslations("finances");
  const [form, setForm] = useState({
    title: initial?.title ?? "",
    debtor_name: initial?.debtor_name ?? "",
    debtor_iban: initial?.debtor_iban ?? "",
    account_id: initial?.account_id ?? null as string | null,
    execution_date: initial?.execution_date ?? "" as string,
  });
  const [saving, setSaving] = useState(false);
  const accountOptions = [{ id: "", name: t("paymentOrders.accountNone") }, ...accounts.map((a) => ({ id: a.id, name: a.name }))];

  return (
    <Modal open title={title} onClose={onClose}>
      <ModalSaveForm
        onSubmit={async (e) => {
          e.preventDefault();
          setSaving(true);
          await onSubmit({
            title: form.title.trim(),
            debtor_name: form.debtor_name.trim(),
            debtor_iban: form.debtor_iban.trim(),
            account_id: form.account_id || null,
            execution_date: form.execution_date || null,
          });
          setSaving(false);
        }}
      >
        <label className="field-stack">
          <span className="field-label">{t("paymentOrders.orderTitleLabel")}</span>
          <input value={form.title} maxLength={140} required placeholder={t("paymentOrders.orderTitlePlaceholder")}
                 onChange={(e) => setForm((v) => ({ ...v, title: e.target.value }))} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("paymentOrders.debtorNameLabel")}</span>
          <input value={form.debtor_name} maxLength={70} required onChange={(e) => setForm((v) => ({ ...v, debtor_name: e.target.value }))} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("paymentOrders.debtorIbanLabel")}</span>
          <input value={form.debtor_iban} maxLength={34} required inputMode="text" autoComplete="off"
                 onChange={(e) => setForm((v) => ({ ...v, debtor_iban: e.target.value }))} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("paymentOrders.accountLabel")}</span>
          <SearchableSelect
            options={accountOptions}
            getId={(a) => a.id}
            getLabel={(a) => a.name}
            value={form.account_id ?? ""}
            onChange={(a) => setForm((v) => ({ ...v, account_id: a && a.id ? a.id : null }))}
          />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("paymentOrders.executionDateLabel")}</span>
          <DateInput value={form.execution_date} onChange={(value) => setForm((v) => ({ ...v, execution_date: value }))} />
        </label>
        <div className="modal-actions">
          <button type="button" className="button-secondary" onClick={onClose}>{t("paymentOrders.cancel")}</button>
          <button type="submit" className="button-primary" disabled={saving}>
            {saving ? t("paymentOrders.saving") : t("paymentOrders.save")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}

// --- Modal: Zahlungszeile -----------------------------------------------------------------------

function LineEditorModal({
  line, currency, onClose, onSubmit,
}: {
  line: PaymentOrderRead["lines"][number] | null;
  currency: string;
  onClose: () => void;
  onSubmit: (payload: PaymentOrderLineWrite) => Promise<void>;
}) {
  const t = useTranslations("finances");
  const [form, setForm] = useState({
    creditor_name: line?.creditor_name ?? "",
    creditor_street: line?.creditor_street ?? "",
    creditor_building: line?.creditor_building ?? "",
    creditor_postal_code: line?.creditor_postal_code ?? "",
    creditor_town: line?.creditor_town ?? "",
    creditor_country: line?.creditor_country ?? "CH",
    creditor_iban: line?.creditor_iban ?? "",
    amount: line ? (line.amount_rappen / 100).toFixed(2) : "",
    reference_type: (line?.reference_type ?? "NON") as PaymentReferenceType,
    reference: line?.reference ?? "",
    message: line?.message ?? "",
  });
  const [saving, setSaving] = useState(false);

  return (
    <Modal open title={line ? t("paymentOrders.editLine") : t("paymentOrders.addLine")} onClose={onClose} size="wide">
      <ModalSaveForm
        onSubmit={async (e) => {
          e.preventDefault();
          const rappen = parseAmountToRappen(form.amount);
          if (rappen === null) return;
          setSaving(true);
          await onSubmit({
            creditor_name: form.creditor_name.trim(),
            creditor_street: form.creditor_street.trim(),
            creditor_building: form.creditor_building.trim(),
            creditor_postal_code: form.creditor_postal_code.trim(),
            creditor_town: form.creditor_town.trim(),
            creditor_country: form.creditor_country.trim().toUpperCase(),
            creditor_iban: form.creditor_iban.trim(),
            amount_rappen: rappen,
            reference_type: form.reference_type,
            reference: form.reference_type === "NON" ? null : form.reference.trim(),
            message: form.reference_type === "NON" ? (form.message.trim() || null) : null,
          });
          setSaving(false);
        }}
      >
        <div className="po-address-grid">
          <label className="field-stack po-col-full">
            <span className="field-label">{t("paymentOrders.creditorNameLabel")}</span>
            <input value={form.creditor_name} maxLength={70} required onChange={(e) => setForm((v) => ({ ...v, creditor_name: e.target.value }))} />
          </label>
          <label className="field-stack po-col-street">
            <span className="field-label">{t("paymentOrders.creditorStreetLabel")}</span>
            <input value={form.creditor_street} maxLength={70} onChange={(e) => setForm((v) => ({ ...v, creditor_street: e.target.value }))} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("paymentOrders.creditorBuildingLabel")}</span>
            <input value={form.creditor_building} maxLength={16} onChange={(e) => setForm((v) => ({ ...v, creditor_building: e.target.value }))} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("paymentOrders.creditorPostalLabel")}</span>
            <input value={form.creditor_postal_code} maxLength={16} required onChange={(e) => setForm((v) => ({ ...v, creditor_postal_code: e.target.value }))} />
          </label>
          <label className="field-stack po-col-town">
            <span className="field-label">{t("paymentOrders.creditorTownLabel")}</span>
            <input value={form.creditor_town} maxLength={35} required onChange={(e) => setForm((v) => ({ ...v, creditor_town: e.target.value }))} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("paymentOrders.creditorCountryLabel")}</span>
            <input value={form.creditor_country} maxLength={2} required onChange={(e) => setForm((v) => ({ ...v, creditor_country: e.target.value }))} />
          </label>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("paymentOrders.creditorIbanLabel")}</span>
          <input value={form.creditor_iban} maxLength={34} required autoComplete="off" onChange={(e) => setForm((v) => ({ ...v, creditor_iban: e.target.value }))} />
        </label>
        <label className="field-stack">
          <span className="field-label">{`${t("paymentOrders.amountLabel")} (${currency})`}</span>
          <input value={form.amount} inputMode="decimal" required placeholder="0.00" onChange={(e) => setForm((v) => ({ ...v, amount: e.target.value }))} />
        </label>
        <div className="field-stack">
          <span className="field-label" id="po-reference-type">{t("paymentOrders.referenceTypeLabel")}</span>
          <SegmentedControl<PaymentReferenceType>
            aria-labelledby="po-reference-type"
            options={REFERENCE_TYPES.map((value) => ({ value, label: t(`paymentOrders.ref${value}`) }))}
            value={form.reference_type}
            onChange={(value) => setForm((v) => ({ ...v, reference_type: value }))}
          />
        </div>
        {form.reference_type === "NON" ? (
          <label className="field-stack">
            <span className="field-label">{t("paymentOrders.messageLabel")}</span>
            <input value={form.message} maxLength={140} onChange={(e) => setForm((v) => ({ ...v, message: e.target.value }))} />
            <span className="field-help">{t("paymentOrders.messageHelp")}</span>
          </label>
        ) : (
          <label className="field-stack">
            <span className="field-label">{t("paymentOrders.referenceLabel")}</span>
            <input value={form.reference} maxLength={35} required autoComplete="off" onChange={(e) => setForm((v) => ({ ...v, reference: e.target.value }))} />
            <span className="field-help">{form.reference_type === "QRR" ? t("paymentOrders.refHelpQRR") : t("paymentOrders.refHelpSCOR")}</span>
          </label>
        )}
        <div className="modal-actions">
          <button type="button" className="button-secondary" onClick={onClose}>{t("paymentOrders.cancel")}</button>
          <button type="submit" className="button-primary" disabled={saving}>
            {saving ? t("paymentOrders.saving") : t("paymentOrders.save")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
