"use client";

import { FormEvent, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";

export type AdminSubprocessor = {
  id: string;
  name: string;
  purpose: string;
  country: string;
  data_categories: string;
  sort_order: number;
  updated_at: string;
};

export type AdminSubprocessorList = {
  items: AdminSubprocessor[];
  changed_at: string | null;
  /** Letzte ausdrückliche Information der Vereine */
  notified_at: string | null;
  /** Liste seit der letzten Information geändert (oder Vereine noch nie informiert) */
  notice_pending: boolean;
};

type NoticePreview = { tenants: number; recipients: number };
type NoticeResult = AdminSubprocessorList & NoticePreview;

type Form = { id: string | null; name: string; purpose: string; country: string; dataCategories: string; sortOrder: string };

const API = "/api/admin/subprocessors";
const EMPTY: Form = { id: null, name: "", purpose: "", country: "", dataCategories: "", sortOrder: "0" };

// Plattform-Admin › Rechtliches: Liste der Unterauftragsbearbeiter. Die Einträge erscheinen
// unverändert auf der öffentlichen Seite. Die Vereine werden nicht automatisch benachrichtigt:
// «Vereine informieren» löst die Mitteilung ausdrücklich aus (LEG-004, User-Entscheid 2026-11-28).
export function AdminSubprocessors({ initialList }: { initialList: AdminSubprocessorList }) {
  const t = useTranslations("admin.subprocessors");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const toast = useToast();
  const confirm = useConfirm();
  const [list, setList] = useState(initialList);
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  // «Vereine informieren»: Dialog mit Vorschau des Empfängerkreises, optionalem Datum und Text
  const [noticeOpen, setNoticeOpen] = useState(false);
  const [preview, setPreview] = useState<NoticePreview | null>(null);
  const [effectiveDate, setEffectiveDate] = useState("");
  const [message, setMessage] = useState("");
  const order = form ? Number(form.sortOrder) : 0;
  // Ganze Zahl im Bereich 0 bis 100000 (wie das Backend)
  const orderValid = Number.isInteger(order) && Math.min(Math.max(order, 0), 100000) === order;
  const formValid = !!form && orderValid && [form.name, form.purpose, form.country, form.dataCategories].every((value) => value.trim() !== "");

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form || !formValid || busy) return;
    setBusy(true);
    try {
      const body = JSON.stringify({
        name: form.name.trim(), purpose: form.purpose.trim(), country: form.country.trim(), data_categories: form.dataCategories.trim(),
        sort_order: order,
      });
      setList(await stepUpFetch<AdminSubprocessorList>("platform-settings", form.id ? `${API}/${form.id}` : API, { method: form.id ? "PATCH" : "POST", body }));
      setForm(null);
      toast(t("saved"), "success");
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function remove(item: AdminSubprocessor) {
    if (!(await confirm({ message: t("deleteConfirm", { name: item.name }), confirmLabel: t("delete"), tone: "danger" }))) return;
    try {
      setList(await stepUpFetch<AdminSubprocessorList>("platform-settings", `${API}/${item.id}`, { method: "DELETE", body: "" }));
      toast(t("deleted"), "success");
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    }
  }

  async function openNotice() {
    setPreview(null);
    setEffectiveDate("");
    setMessage("");
    setNoticeOpen(true);
    try {
      setPreview(await browserApiFetch<NoticePreview>(`${API}/notify-preview`));
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("notice.previewFailed"), "error");
    }
  }

  async function sendNotice(event: FormEvent) {
    event.preventDefault();
    if (busy || !preview || preview.recipients === 0) return;
    setBusy(true);
    try {
      const result = await stepUpFetch<NoticeResult>("platform-settings", `${API}/notify`, {
        method: "POST", body: JSON.stringify({ effective_date: effectiveDate || null, message: message.trim() || null }),
      });
      setList({ items: result.items, changed_at: result.changed_at, notified_at: result.notified_at, notice_pending: result.notice_pending });
      setNoticeOpen(false);
      toast(t("notice.sent", { recipients: result.recipients, tenants: result.tenants }), "success");
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("notice.sendFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function edit(item: AdminSubprocessor) {
    setForm({ id: item.id, name: item.name, purpose: item.purpose, country: item.country, dataCategories: item.data_categories, sortOrder: String(item.sort_order) });
  }

  return (
    <div className="grid">
      <DataToolbar
        title={t("title")}
        description={list.changed_at ? t("changedAt", { date: formatDateTime(list.changed_at, locale) }) : t("neverChanged")}
        actions={
          <>
            <button type="button" className="button-secondary" onClick={() => setForm(EMPTY)}>{t("add")}</button>
            <button type="button" className="button-secondary" disabled={list.items.length === 0} onClick={() => void openNotice()}>{t("notice.open")}</button>
          </>
        }
      />
      <StatusBanner tone={list.items.length === 0 ? "warning" : "neutral"} message={list.items.length === 0 ? t("emptyWarning") : t("publicHint")} />
      {list.items.length > 0 && list.notice_pending ? (
        <StatusBanner tone="warning" message={list.notified_at ? t("notice.pendingSince", { date: formatDateTime(list.notified_at, locale) }) : t("notice.pendingNever")} />
      ) : null}
      {list.items.length > 0 && !list.notice_pending && list.notified_at ? (
        <p className="muted">{t("notice.lastSent", { date: formatDateTime(list.notified_at, locale) })}</p>
      ) : null}
      <DataTable
        columns={[t("columns.name"), t("columns.purpose"), t("columns.country"), t("columns.dataCategories"), t("columns.order"), t("columns.actions")]}
        emptyMessage={t("empty")}
      >
        {list.items.map((item) => (
          <tr key={item.id}>
            <td><button type="button" className="table-row-link" onClick={() => edit(item)}>{item.name}</button></td>
            <td>{item.purpose}</td>
            <td>{item.country}</td>
            <td>{item.data_categories}</td>
            <td>{item.sort_order}</td>
            <td>
              <ActionMenu
                ariaLabel={t("actionsFor", { name: item.name })}
                items={[
                  { label: t("edit"), onClick: () => edit(item) },
                  { label: t("delete"), onClick: () => void remove(item), danger: true },
                ]}
              />
            </td>
          </tr>
        ))}
      </DataTable>

      <Modal open={!!form} onClose={() => setForm(null)} title={form?.id ? t("form.editTitle") : t("form.createTitle")}>
        {form ? (
          <ModalSaveForm className="grid" onSubmit={save}>
            <StatusBanner tone="neutral" message={t("form.notifyHint")} />
            <label className="field-stack">
              <span className="field-label">{t("columns.name")}</span>
              <input autoFocus value={form.name} maxLength={200} onChange={(event) => setForm({ ...form, name: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("columns.purpose")}</span>
              <textarea value={form.purpose} maxLength={500} rows={2} onChange={(event) => setForm({ ...form, purpose: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("columns.country")}</span>
              <input value={form.country} maxLength={200} onChange={(event) => setForm({ ...form, country: event.target.value })} />
              <span className="field-help">{t("form.countryHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("columns.dataCategories")}</span>
              <textarea value={form.dataCategories} maxLength={500} rows={2} onChange={(event) => setForm({ ...form, dataCategories: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("columns.order")}</span>
              <input inputMode="numeric" value={form.sortOrder} maxLength={6} onChange={(event) => setForm({ ...form, sortOrder: event.target.value })} />
              <span className="field-help">{t("form.orderHelp")}</span>
            </label>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setForm(null)}>{tCommon("cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={busy || !formValid}>{t("form.save")}</button>
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>

      <Modal open={noticeOpen} onClose={() => setNoticeOpen(false)} title={t("notice.title")} description={t("notice.description")}>
        <ModalSaveForm className="grid" onSubmit={sendNotice}>
          <StatusBanner
            tone={preview && preview.recipients === 0 ? "warning" : "neutral"}
            message={preview ? (preview.recipients === 0 ? t("notice.noRecipients") : t("notice.preview", { recipients: preview.recipients, tenants: preview.tenants })) : t("notice.previewLoading")}
          />
          <label className="field-stack">
            <span className="field-label">{t("notice.effectiveDate")}</span>
            <DateInput value={effectiveDate} onChange={setEffectiveDate} />
            <span className="field-help">{t("notice.effectiveDateHelp")}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("notice.message")}</span>
            <textarea value={message} maxLength={500} rows={3} onChange={(event) => setMessage(event.target.value)} />
            <span className="field-help">{t("notice.messageHelp")}</span>
          </label>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setNoticeOpen(false)}>{tCommon("cancel")}</button>
            <button type="submit" className="button-primary" data-modal-save disabled={busy || !preview || preview.recipients === 0}>{t("notice.send")}</button>
          </div>
        </ModalSaveForm>
      </Modal>
    </div>
  );
}
