"use client";

import { FormEvent, useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AdminCallout } from "@/components/admin/admin-callout";
import { SubprocessorNoticeBody, SubprocessorNoticeFooter, SubprocessorNoticeHeader, type SubprocessorChange } from "@/components/settings/subprocessor-notice";
import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateTime, formatInteger } from "@/lib/utils/format";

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
  /** Letzte ausdrückliche Information der Organisationen */
  notified_at: string | null;
  /** Liste seit der letzten Information geändert (oder Organisationen noch nie informiert) */
  notice_pending: boolean;
};

type NoticeCounts = { tenants: number; recipients: number };
/** Vorschau vor dem Versand: Empfängerkreis und Änderungen seit der letzten Mitteilung (1.11). */
type NoticePreview = NoticeCounts & { changes?: SubprocessorChange[]; changes_basis?: "snapshot" | "timestamps" | "initial" };
type NoticeResult = AdminSubprocessorList & NoticeCounts;

type Form = { id: string | null; name: string; purpose: string; country: string; dataCategories: string; sortOrder: string };

const API = "/api/admin/subprocessors";
const EMPTY: Form = { id: null, name: "", purpose: "", country: "", dataCategories: "", sortOrder: "0" };

/** Eintrag seit der letzten Information der Organisationen geändert oder neu (gelöschte Einträge
 * kennt die Liste nicht mehr, die zählt der Hinweis «geändert am» mit). */
export function changedSinceNotice(item: AdminSubprocessor, notifiedAt: string | null): boolean {
  return notifiedAt === null || item.updated_at > notifiedAt;
}

// Plattform-Admin › Rechtliches › Unterauftragsbearbeiter. Die Einträge erscheinen unverändert auf
// der öffentlichen Seite. Die Organisationen werden nicht automatisch benachrichtigt: «Organisationen
// informieren» löst die Mitteilung ausdrücklich aus (LEG-004, User-Entscheid 2026-11-28).
export function AdminSubprocessors({
  initialList,
  publicUrl = null,
  onChange,
}: {
  initialList: AdminSubprocessorList;
  /** Öffentliche Seite der Website (nur wenn sie von hier aus erreichbar ist) */
  publicUrl?: string | null;
  onChange?: (list: AdminSubprocessorList) => void;
}) {
  const t = useTranslations("admin.subprocessors");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const toast = useToast();
  const confirm = useConfirm();
  const [list, setList] = useState(initialList);
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  // «Organisationen informieren»: Dialog mit Vorschau des Empfängerkreises, optionalem Datum und Text
  const [noticeOpen, setNoticeOpen] = useState(false);
  const [preview, setPreview] = useState<NoticePreview | null>(null);
  const [effectiveDate, setEffectiveDate] = useState("");
  const [message, setMessage] = useState("");
  const order = form ? Number(form.sortOrder) : 0;
  // Ganze Zahl im Bereich 0 bis 100000 (wie das Backend)
  const orderValid = Number.isInteger(order) && Math.min(Math.max(order, 0), 100000) === order;
  const formValid = !!form && orderValid && [form.name, form.purpose, form.country, form.dataCategories].every((value) => value.trim() !== "");
  const pending = list.items.length > 0 && list.notice_pending;
  const changed = list.items.filter((item) => changedSinceNotice(item, list.notified_at));
  const previewId = useId();

  useEffect(() => {
    onChange?.(list);
  }, [list, onChange]);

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
    if (!(await confirm({ title: t("deleteTitle", { name: item.name }), message: t("deleteConfirm"), confirmLabel: t("delete"), tone: "danger" }))) return;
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

  const description = [
    t("publicHint"),
    list.changed_at ? t("changedAt", { date: formatDate(list.changed_at) }) : t("neverChanged"),
    !pending && list.notified_at ? t("notice.lastSent", { date: formatDateTime(list.notified_at, locale) }) : null,
  ].filter(Boolean).join(" ");

  return (
    <div className="grid">
      {pending ? (
        <AdminCallout
          tone="warning"
          title={t("notice.pendingTitle")}
          actions={<button type="button" className="button-primary" onClick={() => void openNotice()}>{t("notice.open")}</button>}
        >
          {list.notified_at
            ? t("notice.pendingSince", { changed: list.changed_at ? formatDate(list.changed_at) : "–", date: formatDate(list.notified_at) })
            : t("notice.pendingNever")}
        </AdminCallout>
      ) : null}
      {list.items.length === 0 ? <StatusBanner tone="warning" message={t("emptyWarning")} /> : null}

      <DataToolbar
        title={t("title")}
        description={description}
        actions={
          <>
            {publicUrl ? <a className="button-ghost" href={publicUrl} target="_blank" rel="noopener noreferrer">{t("publicPage")}</a> : null}
            {pending ? null : (
              <button type="button" className="button-secondary" disabled={list.items.length === 0} onClick={() => void openNotice()}>{t("notice.open")}</button>
            )}
            <button type="button" className={pending ? "button-secondary" : "button-primary"} onClick={() => setForm(EMPTY)}>{t("add")}</button>
          </>
        }
      />
      <DataTable density="compact"
        columns={[{ key: "order", label: t("columns.order"), numeric: true }, t("columns.name"), t("columns.purpose"), t("columns.country"), t("columns.dataCategories"), t("columns.actions")]}
        emptyMessage={t("empty")}
      >
        {list.items.map((item) => {
          const isChanged = pending && list.notified_at !== null && changedSinceNotice(item, list.notified_at);
          return (
            <tr key={item.id} className={isChanged ? "admin-legal-row-changed" : undefined}>
              <td className="num num-end"><code className="admin-legal-mono">{item.sort_order}</code></td>
              <td>
                <button type="button" className="table-row-link" onClick={() => edit(item)}>{item.name}</button>
                {isChanged ? <div><Badge variant="warning">{t("changedBadge", { date: formatDate(item.updated_at) })}</Badge></div> : null}
              </td>
              <td>{item.purpose}</td>
              <td>{item.country}</td>
              <td className="muted">{item.data_categories}</td>
              <td>
                <span className="admin-legal-row-actions">
                  <button type="button" className="button-icon-soft" aria-label={t("editFor", { name: item.name })} title={t("edit")} onClick={() => edit(item)}>
                    <ActionIcon name="edit" />
                  </button>
                  <button type="button" className="button-icon-soft button-icon-soft-danger" aria-label={t("deleteFor", { name: item.name })} title={t("delete")} onClick={() => void remove(item)}>
                    <ActionIcon name="delete" />
                  </button>
                </span>
              </td>
            </tr>
          );
        })}
      </DataTable>

      <AdminCallout title={t("guide.title")}>{t("guide.text")}</AdminCallout>

      <Modal open={!!form} onClose={() => setForm(null)} title={form?.id ? t("form.editTitle") : t("form.createTitle")} description={form?.id ? form.name : undefined}>
        {form ? (
          <ModalSaveForm className="grid" onSubmit={save}>
            <AdminCallout>{t("form.notifyHint")}</AdminCallout>
            <label className="field-stack">
              <span className="field-label">{t("columns.name")}</span>
              <input autoFocus value={form.name} maxLength={200} onChange={(event) => setForm({ ...form, name: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("columns.purpose")}</span>
              <textarea value={form.purpose} maxLength={500} rows={2} onChange={(event) => setForm({ ...form, purpose: event.target.value })} />
            </label>
            <div className="two-col">
              <label className="field-stack">
                <span className="field-label">{t("columns.country")}</span>
                <input value={form.country} maxLength={200} onChange={(event) => setForm({ ...form, country: event.target.value })} />
                <span className="field-help">{t("form.countryHelp")}</span>
              </label>
              <label className="field-stack">
                <span className="field-label">{t("columns.order")}</span>
                <input inputMode="numeric" value={form.sortOrder} maxLength={6} onChange={(event) => setForm({ ...form, sortOrder: event.target.value })} />
                <span className="field-help">{t("form.orderHelp")}</span>
              </label>
            </div>
            <label className="field-stack">
              <span className="field-label">{t("columns.dataCategories")}</span>
              <textarea value={form.dataCategories} maxLength={500} rows={2} onChange={(event) => setForm({ ...form, dataCategories: event.target.value })} />
            </label>
            <p className="field-help">{t("stepUpNote")}</p>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setForm(null)}>{tCommon("cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={busy || !formValid}>{t("form.save")}</button>
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>

      <Modal open={noticeOpen} onClose={() => setNoticeOpen(false)} title={t("notice.title")} description={t("notice.description")} size="wide">
        <ModalSaveForm className="grid" onSubmit={sendNotice}>
          {preview && preview.recipients > 0 ? (
            <section className="admin-kpi-row" aria-label={t("notice.kpis")}>
              <StatTile label={t("notice.recipients")} value={t("notice.recipientsValue", { count: preview.recipients })} hint={t("notice.recipientsHint", { count: preview.tenants })} />
              {preview.changes ? (
                <StatTile
                  label={list.notified_at ? t("notice.changesSince", { date: formatDate(list.notified_at) }) : t("notice.entries")}
                  value={formatInteger(preview.changes.length, locale)}
                  hint={preview.changes.map((item) => item.name).join(", ") || undefined}
                />
              ) : (
                <StatTile
                  label={list.notified_at ? t("notice.changesSince", { date: formatDate(list.notified_at) }) : t("notice.entries")}
                  value={formatInteger(list.notified_at ? changed.length : list.items.length, locale)}
                  hint={(list.notified_at ? changed : list.items).map((item) => item.name).join(", ") || undefined}
                />
              )}
            </section>
          ) : null}
          <StatusBanner
            tone={preview && preview.recipients === 0 ? "warning" : "neutral"}
            message={preview ? (preview.recipients === 0 ? t("notice.noRecipients") : t("notice.preview", { recipients: preview.recipients, tenants: preview.tenants })) : t("notice.previewLoading")}
          />
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("notice.effectiveDate")}</span>
              <DateInput value={effectiveDate} onChange={setEffectiveDate} />
              <span className="field-help">{t("notice.effectiveDateHelp")}</span>
            </label>
          </div>
          <label className="field-stack">
            <span className="field-label">{t("notice.message")}</span>
            <textarea value={message} maxLength={500} rows={3} onChange={(event) => setMessage(event.target.value)} />
            <span className="field-help">{t("notice.messageHelp")}</span>
          </label>
          {preview?.changes_basis === "timestamps" ? <StatusBanner tone="info" message={t("notice.removedUnknown")} /> : null}
          {preview ? (
            // Vorschau des Popups, wie es die Admins der Organisationen beim nächsten Öffnen sehen
            <section className="grid" aria-labelledby={`${previewId}-label`}>
              <span id={`${previewId}-label`} className="field-label">{t("notice.popupPreview")}</span>
              <div className="legal-notice-preview">
                <SubprocessorNoticeHeader notifiedAt={new Date().toISOString()} titleId={`${previewId}-title`} level={3} />
                <SubprocessorNoticeBody
                  notice={{ notified_at: new Date().toISOString(), effective_date: effectiveDate || null, message: message.trim() || null, url: publicUrl, changes: preview.changes ?? [] }}
                  tenantName={t("notice.previewTenant")}
                  leadId={`${previewId}-lead`}
                />
                <SubprocessorNoticeFooter url={publicUrl} noteId={`${previewId}-note`} />
              </div>
            </section>
          ) : null}
          <p className="field-help">{t("stepUpNote")}</p>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setNoticeOpen(false)}>{tCommon("cancel")}</button>
            <button type="submit" className="button-primary" data-modal-save disabled={busy || !preview || preview.recipients === 0}>{t("notice.send")}</button>
          </div>
        </ModalSaveForm>
      </Modal>
    </div>
  );
}
