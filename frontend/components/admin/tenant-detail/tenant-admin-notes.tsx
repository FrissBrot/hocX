"use client";

import { FormEvent, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Modal } from "@/components/ui/modal";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";
import type { TenantAdminNote } from "@/types/api";

const MAX_LENGTH = 2000;

/**
 * Interne Notizen der Plattform-Admins zu einem Mandanten (1.10, Plan Admin-Panel §6.2). Nur im
 * Adminportal sichtbar, nie für den Verein. Lesen jeder Admin, schreiben Owner.
 */
export function TenantAdminNotes({ tenantId, initialNotes, canWrite }: { tenantId: string; initialNotes: TenantAdminNote[]; canWrite: boolean }) {
  const t = useTranslations("adminTenantDetail.notes");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [notes, setNotes] = useState(initialNotes);
  // null = geschlossen, "new" = neue Notiz, sonst die Notiz, die bearbeitet wird
  const [editing, setEditing] = useState<TenantAdminNote | "new" | null>(null);
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const base = `/api/admin/tenants/${encodeURIComponent(tenantId)}/notes`;

  async function reload() {
    setNotes(await browserApiFetch<TenantAdminNote[]>(base));
  }

  function open(note: TenantAdminNote | "new") {
    setEditing(note);
    setBody(note === "new" ? "" : note.body);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!editing) return;
    setBusy(true);
    try {
      if (editing === "new") {
        await browserApiFetch(base, { method: "POST", body: JSON.stringify({ body }) });
      } else {
        await browserApiFetch(`${base}/${encodeURIComponent(editing.id)}`, { method: "PATCH", body: JSON.stringify({ body }) });
      }
      await reload();
      setEditing(null);
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function remove(note: TenantAdminNote) {
    const ok = await confirm({ title: t("deleteTitle"), message: t("deleteConfirm"), confirmLabel: t("delete"), tone: "danger" });
    if (!ok) return;
    try {
      await browserApiFetch(`${base}/${encodeURIComponent(note.id)}`, { method: "DELETE" });
      await reload();
      showToast(t("deleted"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    }
  }

  return (
    <section className="panel admin-tenant-detail-panel" aria-labelledby="tenant-admin-notes-title">
      <div className="admin-tenant-detail-section-head">
        <h2 id="tenant-admin-notes-title">{t("title")}</h2>
        {canWrite ? (
          <button type="button" className="button-secondary" onClick={() => open("new")}>{t("add")}</button>
        ) : null}
      </div>
      <p className="muted">{t("hint")}</p>
      {notes.length === 0 ? (
        <p className="muted">{t("empty")}</p>
      ) : (
        <ul className="admin-tenant-notes">
          {notes.map((note) => (
            <li key={note.id} className="admin-tenant-note">
              <div className="admin-tenant-note-head">
                <span className="muted">
                  {t("meta", { author: note.author_name ?? t("unknownAuthor"), date: formatDateTime(note.created_at, locale) })}
                  {note.edited_by_name ? ` · ${t("edited", { name: note.edited_by_name, date: formatDateTime(note.updated_at, locale) })}` : ""}
                </span>
                {canWrite ? (
                  <ActionMenu
                    ariaLabel={t("actionsFor", { date: formatDateTime(note.created_at, locale) })}
                    items={[
                      { label: t("edit"), onClick: () => open(note) },
                      { label: t("delete"), onClick: () => void remove(note), danger: true },
                    ]}
                  />
                ) : null}
              </div>
              <p className="admin-tenant-note-body">{note.body}</p>
            </li>
          ))}
        </ul>
      )}

      <Modal open={editing !== null} onClose={() => !busy && setEditing(null)} title={editing === "new" ? t("add") : t("edit")}>
        <form className="grid" onSubmit={save}>
          <label className="field-stack">
            <span className="field-label">{t("bodyLabel")}</span>
            <textarea value={body} rows={6} maxLength={MAX_LENGTH} onChange={(event) => setBody(event.target.value)} disabled={busy} required />
            <span className="field-help">{t("bodyHelp", { count: MAX_LENGTH - body.length })}</span>
          </label>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setEditing(null)} disabled={busy}>{t("cancel")}</button>
            <button type="submit" className="button-primary" disabled={busy || body.trim().length === 0}>{t("save")}</button>
          </div>
        </form>
      </Modal>
    </section>
  );
}
