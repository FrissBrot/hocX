"use client";

import "@/app/styles/contacts.css";
import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import {
  CONTACT_FIELDS, contactErrorMessage, formatContactValue,
  type ContactEraseResult, type ContactField, type PersonContact, type PersonContactChange,
} from "@/lib/contacts/contact-format";
import { formatDateTime } from "@/lib/utils/format";

type Props = {
  /** Basis: `/api/participants/{id}/contact` oder `/api/users/me/contact` (Verlauf unter `/history`, Löschen unter `/erase`) */
  path: string;
  title: string;
  description?: string;
  contact: PersonContact;
  onClose: () => void;
  /** Nach «Wert samt Verlauf entfernen»: Karte neu laden */
  onErased: () => void;
};

/**
 * Verlauf der Kontaktdaten (1.17) mit alten und neuen Werten, wer und über welchen Weg. Darunter
 * «Wert samt Verlauf entfernen» für ein Löschbegehren: leert das Feld und löscht alle seine
 * Verlaufszeilen (Bestätigung, nicht rückgängig zu machen). Per import() nachgeladen.
 */
export function ContactHistoryDialog({ path, title, description, contact, onClose, onErased }: Props) {
  const t = useTranslations("contactDetails");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [rows, setRows] = useState<PersonContactChange[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [current, setCurrent] = useState(contact);
  const [eraseField, setEraseField] = useState<ContactField | null>(null);

  async function load() {
    setFailed(false);
    try {
      setRows(await browserApiFetch<PersonContactChange[]>(`${path}/history`));
    } catch {
      setFailed(true);
    }
  }

  useEffect(() => {
    void load();
    // Nur beim Öffnen laden
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path]);

  // Felder mit Wert oder Verlauf (nur diese lassen sich entfernen)
  const erasable = useMemo(
    () => CONTACT_FIELDS.filter((field) => Boolean(current[field]) || (rows ?? []).some((row) => row.field === field)),
    [current, rows],
  );

  const by = (row: PersonContactChange) => {
    const source = t(`history.source.${row.source}`);
    return row.actor_name ? t("history.byActor", { name: row.actor_name, source }) : source;
  };
  const show = (field: ContactField, value: string | null) => formatContactValue(field, value, locale) || t("history.emptyValue");

  async function erase() {
    if (!eraseField) return;
    const label = t(`fields.${eraseField}`);
    const count = (rows ?? []).filter((row) => row.field === eraseField).length;
    const ok = await confirm({
      title: t("erase.confirmTitle", { field: label }),
      message: t("erase.confirmMessage", { field: label, count }),
      tone: "danger",
      confirmLabel: t("erase.confirmLabel"),
    });
    if (!ok) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<ContactEraseResult>(`${path}/erase`, { method: "POST", body: JSON.stringify({ field: eraseField }) });
      showToast(t("erase.doneToast", { field: label, count: result.history_removed }), "success");
      setCurrent((value) => ({ ...value, [eraseField]: null }));
      setEraseField(null);
      onErased();
      await load();
    } catch (error) {
      showToast(contactErrorMessage(error, t, t("erase.failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open onClose={onClose} title={title} description={description} size="wide" className="contact-history-dialog">
      <div className="contact-history-body">
        {rows === null ? (
          <LoadState failed={failed} onRetry={() => void load()} />
        ) : (
          <DataTable
            density="compact"
            className="contact-history-table"
            columns={[t("history.columns.when"), t("history.columns.field"), t("history.columns.old"), t("history.columns.new"), t("history.columns.by")]}
            emptyMessage={t("history.empty")}
          >
            {rows.map((row, index) => (
              <tr key={`${row.changed_at}-${row.field}-${index}`}>
                <td className="num">{formatDateTime(row.changed_at, locale)}</td>
                <td>{t(`fields.${row.field}`)}</td>
                <td className="contact-history-old">{show(row.field, row.old_value)}</td>
                <td>{show(row.field, row.new_value)}</td>
                <td className="muted">{by(row)}</td>
              </tr>
            ))}
          </DataTable>
        )}
        <p className="field-help">{t("history.retentionNote")}</p>

        <section className="contact-erase" aria-labelledby="contact-erase-title">
          <h3 id="contact-erase-title" className="contact-erase-title">{t("erase.title")}</h3>
          <p className="field-help" id="contact-erase-help">{t("erase.help")}</p>
          {erasable.length ? (
            <div className="contact-erase-row">
              <SearchableSelect
                options={erasable}
                getId={(field) => field}
                getLabel={(field) => {
                  const value = formatContactValue(field, current[field], locale);
                  return value ? `${t(`fields.${field}`)}: ${value}` : t(`fields.${field}`);
                }}
                value={eraseField}
                onChange={(field) => setEraseField(field)}
                placeholder={t("erase.choose")}
                searchPlaceholder={t("erase.search")}
                emptyLabel={t("erase.none")}
                className="contact-erase-select"
                triggerProps={{ "aria-label": t("erase.choose"), "aria-describedby": "contact-erase-help" }}
              />
              <button type="button" className="button-danger" disabled={busy || !eraseField} onClick={() => void erase()}>
                {t("erase.action")}
              </button>
            </div>
          ) : (
            <p className="muted">{t("erase.none")}</p>
          )}
        </section>
      </div>
    </Modal>
  );
}
