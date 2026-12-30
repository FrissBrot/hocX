"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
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

export function contactName(contact: PartnerContact): string {
  return [contact.first_name, contact.last_name].filter(Boolean).join(" ");
}

function initials(contact: PartnerContact): string {
  return [contact.first_name, contact.last_name].map((part) => (part ?? "").trim().charAt(0)).join("").toUpperCase();
}

function telHref(phone: string): string {
  return `tel:${phone.replace(/\s/g, "")}`;
}

function PhoneIcon() {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M6.5 3.5h3l1.5 4-2 1.5a11 11 0 006 6l1.5-2 4 1.5v3a2 2 0 01-2 2A16 16 0 014.5 5.5a2 2 0 012-2z" />
    </svg>
  );
}

function MailIcon() {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <rect x="3.5" y="5.5" width="17" height="13" rx="2" /><path d="M4 7l8 6 8-6" />
    </svg>
  );
}

function ContactIcon() {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" /><circle cx="9.5" cy="11" r="2.5" /><path d="M5.5 17c.6-2 2.1-3 4-3s3.4 1 4 3M15 10h3M15 13.5h3" />
    </svg>
  );
}

/** Direkte Aktionen «Anrufen» und «E-Mail schreiben» als Icon-Links (Mockup Nr. 71, Smartphone). */
export function ContactQuickActions({ contact }: { contact: PartnerContact }) {
  const t = useTranslations("partners");
  const name = contactName(contact);
  return (
    <span className="partner-contact-quick">
      {contact.phone ? (
        <a href={telHref(contact.phone)} className="button-icon" aria-label={t("contacts.call", { name })}><PhoneIcon /></a>
      ) : null}
      {contact.email ? (
        <a href={`mailto:${contact.email}`} className="button-icon" aria-label={t("contacts.writeMail", { name })}><MailIcon /></a>
      ) : null}
    </span>
  );
}

/** Karte «Hauptkontakt» der Übersicht (Mockup Nr. 71): Name, Funktion, Anrufen und E-Mail. */
export function PartnerPrimaryContactCard({ contact }: { contact: PartnerContact }) {
  const t = useTranslations("partners");
  return (
    <PartnerCard id="partner-primary-contact" icon={<ContactIcon />} title={t("contacts.primary")} testId="partner-primary-contact">
      <div className="partner-row">
        <span className="partner-contact-main">
          <strong>{contactName(contact)}</strong>
          {contact.function ? <span className="muted">{contact.function}</span> : null}
        </span>
        <ContactQuickActions contact={contact} />
      </div>
    </PartnerCard>
  );
}

/** Reiter «Ansprechpersonen» der Kundenakte (Mockup Nr. 71): Tabelle mit Name (Badge «Hauptkontakt»),
 * Funktion, E-Mail, Telefon und Menü (Bearbeiten, Auskunft exportieren, Archivieren, Anonymisieren);
 * Smartphone als Karten mit Anrufen/E-Mail. Nur bei Firmen. Die Liste lädt die Detailseite (Zähler im Reiter). */
export function PartnerContactsPanel({ partnerId, partnerName, items, failed, onReload, canWrite, canExport }: {
  partnerId: string;
  partnerName: string;
  items: PartnerContact[] | null;
  failed: boolean;
  onReload: () => void;
  canWrite: boolean;
  canExport: boolean;
}) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const confirm = useConfirm();
  const [showArchived, setShowArchived] = useState(false);
  const [editing, setEditing] = useState<PartnerContact | null | "new">(null);
  const [exporting, setExporting] = useState<PartnerContact | null>(null);
  const path = `/api/partners/${encodeURIComponent(partnerId)}/contacts`;

  async function act(contact: PartnerContact, action: "archive" | "restore" | "anonymize") {
    if (action === "anonymize" && !(await confirm({ message: t("contacts.anonymizeQuestion", { name: contactName(contact) }), tone: "danger", confirmLabel: t("contacts.anonymize") }))) return;
    try {
      if (action === "anonymize") await browserApiFetch(`${path}/${contact.id}/anonymize`, { method: "POST", stepUpDescription: t("anonymize.stepUp") });
      else await browserApiFetch(`${path}/${contact.id}/archive`, { method: "POST", body: JSON.stringify({ archived: action === "archive" }) });
      showToast(t(`contacts.done.${action}`), "success");
      onReload();
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  const active = (items ?? []).filter((c) => !c.archived_at && !c.anonymized_at);
  const visible = (items ?? []).filter((c) => showArchived || (!c.archived_at && !c.anonymized_at));
  const hiddenCount = (items ?? []).length - active.length;

  function menu(contact: PartnerContact) {
    return [
      ...(canWrite ? [{ label: t("actions.edit"), onClick: () => setEditing(contact) }] : []),
      ...(canExport ? [{ label: t("actions.export"), onClick: () => setExporting(contact) }] : []),
      ...(canWrite ? [
        contact.archived_at
          ? { label: t("actions.restore"), onClick: () => void act(contact, "restore") }
          : { label: t("actions.archive"), onClick: () => void act(contact, "archive") },
        { label: t("contacts.anonymize"), onClick: () => void act(contact, "anonymize"), danger: true, separatorBefore: true },
      ] : []),
    ];
  }

  const nameCell = (contact: PartnerContact) => contact.anonymized_at ? (
    <span className="partner-contact-name">
      <span className="partner-contact-main">
        <strong>{t("contacts.anonymizedName")}</strong>
        <span className="muted">{t("contacts.anonymizedOn", { date: formatDate(contact.anonymized_at) })}</span>
      </span>
    </span>
  ) : (
    <span className="partner-contact-name">
      <span className="partner-avatar" aria-hidden="true">{initials(contact)}</span>
      <span className="partner-row-main">
        <strong>{contactName(contact)}</strong>
        {contact.is_primary ? <Badge variant="info">{t("contacts.primary")}</Badge> : null}
        {contact.archived_at ? <Badge variant="neutral">{t("status.archived")}</Badge> : null}
      </span>
    </span>
  );
  const dash = <span className="muted">–</span>;

  return (
    <section className="partner-tab-panel" data-testid="partner-contacts" aria-labelledby="partner-contacts-title">
      <div className="partner-tab-head">
        <h2 id="partner-contacts-title" className="partner-tab-title">{t("contacts.title")}</h2>
        {canWrite ? (
          <button type="button" className="button-secondary" onClick={() => setEditing("new")} data-help-id="partners.contact_new">{t("contacts.add")}</button>
        ) : null}
      </div>
      {items === null || failed ? <LoadState failed={failed} onRetry={onReload} /> : (items ?? []).length === 0 ? (
        <EmptyState
          title={t("contacts.emptyTitle")}
          description={t("contacts.emptyDescription", { name: partnerName })}
          actions={canWrite ? <button type="button" className="button-secondary" onClick={() => setEditing("new")}>{t("contacts.add")}</button> : undefined}
        />
      ) : (
        <>
          <div className="partners-table">
            <DataTable
              columns={[t("columns.name"), t("contacts.function"), t("fields.email"), t("contacts.phone"),
                { key: "actions", label: t("columns.actions"), header: <span className="visually-hidden">{t("columns.actions")}</span> }]}
              emptyMessage={t("contacts.allArchived")}
            >
              {visible.map((contact) => (
                <tr key={contact.id} data-testid="partner-contact" className={contact.archived_at || contact.anonymized_at ? "partner-row-dim" : undefined}>
                  <td>{nameCell(contact)}</td>
                  <td>{contact.function ?? dash}</td>
                  <td>{contact.email ? <a href={`mailto:${contact.email}`} className="partner-link">{contact.email}</a> : dash}</td>
                  <td>{contact.phone ? <a href={telHref(contact.phone)} className="partner-link num">{contact.phone}</a> : dash}</td>
                  <td className="table-actions">
                    {(canWrite || canExport) && !contact.anonymized_at ? (
                      <ActionMenu ariaLabel={t("actions.menuFor", { name: contactName(contact) })} items={menu(contact)} />
                    ) : null}
                  </td>
                </tr>
              ))}
            </DataTable>
          </div>
          <ul className="partners-cards" aria-label={t("contacts.title")}>
            {visible.map((contact) => (
              <li key={contact.id} className={contact.archived_at || contact.anonymized_at ? "card partner-card partner-row-dim" : "card partner-card"} data-testid="partner-contact-card">
                <div className="partner-card-head">
                  {nameCell(contact)}
                  {(canWrite || canExport) && !contact.anonymized_at ? (
                    <ActionMenu ariaLabel={t("actions.menuFor", { name: contactName(contact) })} items={menu(contact)} />
                  ) : null}
                </div>
                {contact.function ? <span className="muted">{contact.function}</span> : null}
                {!contact.anonymized_at ? <ContactQuickActions contact={contact} /> : null}
              </li>
            ))}
          </ul>
        </>
      )}
      {hiddenCount > 0 ? (
        <Switch checked={showArchived} onChange={setShowArchived} label={t("contacts.showArchived", { count: hiddenCount })} />
      ) : null}
      <p className="field-help">{t("contacts.thirdPartyNote")}</p>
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
          onSaved={() => { setEditing(null); onReload(); }}
        />
      ) : null}
    </section>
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
      title={t("contacts.dialogTitle")}
      description={contact ? contactName(contact) : t("contacts.lead")}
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
          <span className="field-label">{t("contacts.noteLabel")}</span>
          <textarea value={draft.note} maxLength={2000} onChange={(e) => setDraft((d) => ({ ...d, note: e.target.value }))} />
          <span className="field-help">{t("contacts.noteHelp")}</span>
        </label>
      </form>
    </Modal>
  );
}
