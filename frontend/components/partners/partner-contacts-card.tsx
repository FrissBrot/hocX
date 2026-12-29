"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { ProtectedExportModal } from "@/components/ui/protected-export-modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";

import type { PartnerContact } from "./partner-types";
import { PartnerCard, usePartnerError } from "./partner-ui";

const FIELDS = ["first_name", "last_name", "function", "email", "phone", "note"] as const;
type Field = (typeof FIELDS)[number];
type Draft = Record<Field, string> & { is_primary: boolean };

function draftOf(contact: PartnerContact | null): Draft {
  return {
    first_name: contact?.first_name ?? "", last_name: contact?.last_name ?? "", function: contact?.function ?? "",
    email: contact?.email ?? "", phone: contact?.phone ?? "", note: contact?.note ?? "", is_primary: contact?.is_primary ?? false,
  };
}

function contactName(contact: PartnerContact): string {
  return [contact.first_name, contact.last_name].filter(Boolean).join(" ");
}

function ContactIcon() {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" /><circle cx="9.5" cy="11" r="2.5" /><path d="M5.5 17c.6-2 2.1-3 4-3s3.4 1 4 3M15 10h3M15 13.5h3" />
    </svg>
  );
}

/** Karte «Ansprechpersonen» der Kundenakte (Brief Nr. 71): Liste mit Funktion, E-Mail, Telefon, Badge
 * «Hauptkontakt», Dialog M zum Anlegen/Bearbeiten, Archivieren, Anonymisieren und Datenauskunft. Nur bei Firmen. */
export function PartnerContactsCard({ partnerId, canWrite, canExport }: { partnerId: string; canWrite: boolean; canExport: boolean }) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const confirm = useConfirm();
  const [items, setItems] = useState<PartnerContact[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const [editing, setEditing] = useState<PartnerContact | null | "new">(null);
  const [exporting, setExporting] = useState<PartnerContact | null>(null);
  const path = `/api/partners/${encodeURIComponent(partnerId)}/contacts`;

  const load = useCallback(async () => {
    setFailed(false);
    try { setItems(await browserApiFetch<PartnerContact[]>(path)); } catch { setFailed(true); }
  }, [path]);
  useEffect(() => { void load(); }, [load]);

  async function act(contact: PartnerContact, action: "archive" | "restore" | "anonymize") {
    if (action === "anonymize" && !(await confirm({ message: t("contacts.anonymizeQuestion", { name: contactName(contact) }), tone: "danger", confirmLabel: t("contacts.anonymize") }))) return;
    try {
      if (action === "anonymize") await browserApiFetch(`${path}/${contact.id}/anonymize`, { method: "POST", stepUpDescription: t("anonymize.stepUp") });
      else await browserApiFetch(`${path}/${contact.id}/archive`, { method: "POST", body: JSON.stringify({ archived: action === "archive" }) });
      showToast(t(`contacts.done.${action}`), "success");
      void load();
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  const visible = (items ?? []).filter((c) => showArchived || (!c.archived_at && !c.anonymized_at));
  const hiddenCount = (items ?? []).length - (items ?? []).filter((c) => !c.archived_at && !c.anonymized_at).length;

  return (
    <PartnerCard
      id="partner-contacts"
      icon={<ContactIcon />}
      title={t("contacts.title")}
      testId="partner-contacts"
      actions={canWrite ? <button type="button" className="button-secondary button-ghost" onClick={() => setEditing("new")} data-help-id="partners.contact_new">{t("contacts.add")}</button> : null}
    >
      {items === null || failed ? <LoadState failed={failed} onRetry={() => void load()} /> : visible.length === 0 ? (
        <p className="muted">{t("contacts.empty")}</p>
      ) : (
        <ul className="partner-rows">
          {visible.map((contact) => (
            <li key={contact.id} className="partner-row partner-contact-row" data-testid="partner-contact">
              <span className="partner-contact-main">
                <span className="partner-row-main">
                  <strong>{contact.anonymized_at ? t("contacts.anonymized", { date: formatDate(contact.anonymized_at) }) : contactName(contact)}</strong>
                  {contact.is_primary ? <Badge variant="info">{t("contacts.primary")}</Badge> : null}
                  {contact.archived_at && !contact.anonymized_at ? <Badge variant="neutral">{t("status.archived")}</Badge> : null}
                </span>
                {contact.function ? <span className="muted">{contact.function}</span> : null}
                <span className="partner-row-main">
                  {contact.email ? <a href={`mailto:${contact.email}`} className="partner-link">{contact.email}</a> : null}
                  {contact.phone ? <a href={`tel:${contact.phone.replace(/\s/g, "")}`} className="partner-link">{contact.phone}</a> : null}
                </span>
              </span>
              {(canWrite || canExport) && !contact.anonymized_at ? (
                <ActionMenu
                  ariaLabel={t("actions.menuFor", { name: contactName(contact) })}
                  items={[
                    ...(canWrite ? [
                      { label: t("actions.edit"), onClick: () => setEditing(contact) },
                      contact.archived_at
                        ? { label: t("actions.restore"), onClick: () => void act(contact, "restore") }
                        : { label: t("actions.archive"), onClick: () => void act(contact, "archive") },
                    ] : []),
                    ...(canExport ? [{ label: t("actions.export"), onClick: () => setExporting(contact) }] : []),
                    ...(canWrite ? [{ label: t("contacts.anonymize"), onClick: () => void act(contact, "anonymize"), danger: true, separatorBefore: true }] : []),
                  ]}
                />
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {hiddenCount > 0 ? (
        <Switch checked={showArchived} onChange={setShowArchived} label={t("contacts.showArchived", { count: hiddenCount })} />
      ) : null}
      {exporting ? (
        <ProtectedExportModal
          open
          title={t("contacts.exportTitle", { name: contactName(exporting) })}
          description={t("contacts.exportDescription")}
          path={`${path}/${exporting.id}/personal-data`}
          fallbackFilename="hocx-ansprechperson.zip"
          onClose={() => setExporting(null)}
        />
      ) : null}
      {editing !== null ? (
        <ContactDialog
          path={path}
          contact={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); void load(); }}
        />
      ) : null}
    </PartnerCard>
  );
}

function ContactDialog({ path, contact, onClose, onSaved }: { path: string; contact: PartnerContact | null; onClose: () => void; onSaved: () => void }) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const [draft, setDraft] = useState<Draft>(() => draftOf(contact));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const nameMissing = !draft.first_name.trim() && !draft.last_name.trim();

  async function save() {
    if (nameMissing) return;
    setBusy(true);
    setError(null);
    const body: Record<string, string | boolean | null | number> = { is_primary: draft.is_primary };
    for (const key of FIELDS) body[key] = draft[key].trim() || null;
    try {
      if (contact) await browserApiFetch(`${path}/${contact.id}`, { method: "PUT", body: JSON.stringify({ ...body, lock_version: contact.lock_version }) });
      else await browserApiFetch(path, { method: "POST", body: JSON.stringify(body) });
      showToast(t("contacts.saved"), "success");
      onSaved();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const input = (key: Field, label: string, type = "text", autoComplete = "off") => (
    <label className="field-stack">
      <span className="field-label">{label}</span>
      <input type={type} value={draft[key]} autoComplete={autoComplete} onChange={(e) => setDraft((d) => ({ ...d, [key]: e.target.value }))} />
    </label>
  );

  return (
    <Modal
      open
      size="m"
      title={contact ? t("contacts.editTitle", { name: contactName(contact) }) : t("contacts.newTitle")}
      description={t("contacts.lead")}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("form.cancel")}</button>
          <button type="submit" form="partner-contact-form" className="button-primary" disabled={busy || nameMissing} data-testid="partner-contact-submit">
            {busy ? t("form.saving") : t("form.save")}
          </button>
        </div>
      }
    >
      <form id="partner-contact-form" className="partner-form" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="two-col">
          {input("first_name", t("fields.firstName"))}
          {input("last_name", t("fields.lastName"))}
        </div>
        {input("function", t("contacts.function"))}
        <div className="two-col">
          {input("email", t("fields.email"), "email")}
          {input("phone", t("contacts.phone"), "tel")}
        </div>
        <Switch checked={draft.is_primary} onChange={(on) => setDraft((d) => ({ ...d, is_primary: on }))} label={t("contacts.primary")} help={t("contacts.primaryHelp")} />
        <label className="field-stack">
          <span className="field-label">{t("fields.note")}</span>
          <textarea value={draft.note} maxLength={2000} onChange={(e) => setDraft((d) => ({ ...d, note: e.target.value }))} />
        </label>
      </form>
    </Modal>
  );
}
