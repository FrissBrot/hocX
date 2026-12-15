"use client";

import "@/app/styles/contacts.css";
import { FormEvent, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import {
  CONTACT_MAX_LENGTH, DEFAULT_COUNTRY, contactErrorField, contactErrorMessage, countryName, formatPhone,
  type ContactField, type PersonContact,
} from "@/lib/contacts/contact-format";
import { COUNTRY_CODES, COUNTRY_FIRST } from "@/lib/contacts/countries";
import { swissDateToday } from "@/lib/utils/participant-membership";

type Props = {
  /** PATCH-Ziel: `/api/participants/{id}/contact` oder `/api/users/me/contact` */
  path: string;
  title: string;
  description?: string;
  contact: PersonContact;
  /** Eigene Angaben: Browser darf Adresse/Telefon vorschlagen (autocomplete) */
  self?: boolean;
  onClose: () => void;
  onSaved: (contact: PersonContact) => void;
};

type TextField = Exclude<ContactField, "birthdate" | "country">;
type Draft = Record<ContactField, string>;

const BIRTHDATE_MIN = "1900-01-01";

function draftOf(contact: PersonContact): Draft {
  return {
    nickname: contact.nickname ?? "",
    birthdate: contact.birthdate ?? "",
    phone_mobile: contact.phone_mobile ? formatPhone(contact.phone_mobile) : "",
    phone_other: contact.phone_other ? formatPhone(contact.phone_other) : "",
    address_extra: contact.address_extra ?? "",
    street: contact.street ?? "",
    zip: contact.zip ?? "",
    town: contact.town ?? "",
    country: contact.country ?? "",
  };
}

/**
 * Kontaktdaten bearbeiten (1.17): Übername, Adresse (Zusatz, Strasse und Nr., PLZ, Ort, Land),
 * Telefon (Mobile, weitere Nummer), Geburtsdatum. Schickt nur geänderte Felder; leer = entfernen
 * (der alte Wert bleibt im Verlauf). Prüfen und Normalisieren macht das Backend, Fehler erscheinen
 * am betroffenen Feld. Wird per import() nachgeladen (Bundle der Personenseite und des Profils).
 */
export function ContactEditDialog({ path, title, description, contact, self = false, onClose, onSaved }: Props) {
  const t = useTranslations("contactDetails");
  const locale = useLocale();
  const showToast = useToast();
  const initial = useMemo(() => draftOf(contact), [contact]);
  const [draft, setDraft] = useState<Draft>(initial);
  const [busy, setBusy] = useState(false);
  const [fieldError, setFieldError] = useState<{ field: ContactField; message: string } | null>(null);
  const today = swissDateToday();

  const countries = useMemo(() => {
    const rest = COUNTRY_CODES.filter((code) => !COUNTRY_FIRST.includes(code))
      .map((code) => ({ code, name: countryName(code, locale) }))
      .sort((a, b) => a.name.localeCompare(b.name, locale));
    return [...COUNTRY_FIRST.map((code) => ({ code, name: countryName(code, locale) })), ...rest];
  }, [locale]);

  const changed = (Object.keys(draft) as ContactField[]).filter((field) => draft[field].trim() !== initial[field].trim());

  const set = (field: ContactField, value: string) => {
    setDraft((current) => ({ ...current, [field]: value }));
    if (fieldError?.field === field) setFieldError(null);
  };

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!changed.length || busy) return;
    setBusy(true);
    try {
      const body = Object.fromEntries(changed.map((field) => [field, draft[field].trim() || null]));
      const saved = await browserApiFetch<PersonContact>(path, { method: "PATCH", body: JSON.stringify(body) });
      showToast(t("edit.savedToast"), "success");
      onSaved(saved);
    } catch (error) {
      const message = contactErrorMessage(error, t, t("edit.failed"));
      const field = contactErrorField(error);
      // Fehler mit Feld (detail.params.field) erscheinen am Feld, sonst als Meldung
      if (field) setFieldError({ field, message });
      else showToast(message, "error");
    } finally {
      setBusy(false);
    }
  }

  const errorFor = (field: ContactField) => (fieldError?.field === field ? fieldError.message : null);
  const describedBy = (field: ContactField, help?: string) => [errorFor(field) ? `contact-edit-${field}-error` : null, help].filter(Boolean).join(" ") || undefined;

  const textInput = (field: TextField, options: { autoComplete?: string; type?: string; inputMode?: "tel" | "text" | "numeric"; help?: string } = {}) => (
    <div className="field-stack">
      <label className="field-label" htmlFor={`contact-edit-${field}`}>{t(`fields.${field}`)}</label>
      <input
        id={`contact-edit-${field}`}
        type={options.type ?? "text"}
        inputMode={options.inputMode}
        autoComplete={self ? options.autoComplete : "off"}
        maxLength={CONTACT_MAX_LENGTH[field]}
        value={draft[field]}
        aria-invalid={errorFor(field) ? true : undefined}
        aria-describedby={describedBy(field, options.help ? `contact-edit-${field}-help` : undefined)}
        onChange={(event) => set(field, event.target.value)}
      />
      {options.help ? <span className="field-help" id={`contact-edit-${field}-help`}>{options.help}</span> : null}
      {errorFor(field) ? <span className="field-error" id={`contact-edit-${field}-error`}>{errorFor(field)}</span> : null}
    </div>
  );

  return (
    <Modal open onClose={onClose} title={title} description={description} size="wide">
      <ModalSaveForm className="grid contact-edit-form" onSubmit={submit}>
        <fieldset className="contact-edit-group">
          <legend className="contact-edit-legend">{t("edit.nameGroup")}</legend>
          <div className="two-col">
            {textInput("nickname", { autoComplete: "nickname", help: t("edit.nicknameHelp") })}
            <div className="field-stack contact-edit-birthdate">
              <label className="field-label" htmlFor="contact-edit-birthdate">{t("fields.birthdate")}</label>
              <DateInput
                id="contact-edit-birthdate"
                value={draft.birthdate}
                min={BIRTHDATE_MIN}
                max={today}
                aria-invalid={errorFor("birthdate") ? true : undefined}
                aria-describedby={describedBy("birthdate")}
                onChange={(value) => set("birthdate", value)}
              />
              {errorFor("birthdate") ? <span className="field-error" id="contact-edit-birthdate-error">{errorFor("birthdate")}</span> : null}
            </div>
          </div>
        </fieldset>

        <fieldset className="contact-edit-group">
          <legend className="contact-edit-legend">{t("labels.address")}</legend>
          {textInput("address_extra", { autoComplete: "address-line2", help: t("edit.addressExtraHelp") })}
          {textInput("street", { autoComplete: "address-line1" })}
          <div className="contact-edit-zip-town">
            {textInput("zip", { autoComplete: "postal-code", inputMode: draft.country && !["CH", "LI", ""].includes(draft.country) ? "text" : "numeric" })}
            {textInput("town", { autoComplete: "address-level2" })}
          </div>
          <div className="field-stack">
            <span className="field-label" id="contact-edit-country-label">{t("fields.country")}</span>
            <SearchableSelect
              options={countries}
              getId={(option) => option.code}
              getLabel={(option) => option.name}
              value={draft.country || null}
              onChange={(option) => set("country", option?.code ?? "")}
              nullLabel={t("edit.countryNone")}
              placeholder={t("edit.countryPlaceholder", { country: countryName(DEFAULT_COUNTRY, locale) })}
              searchPlaceholder={t("edit.countrySearch")}
              emptyLabel={t("edit.countryEmpty")}
              triggerProps={{ "aria-labelledby": "contact-edit-country-label", "aria-describedby": "contact-edit-country-help" }}
            />
            <span className="field-help" id="contact-edit-country-help">{t("edit.countryHelp", { country: countryName(DEFAULT_COUNTRY, locale) })}</span>
            {errorFor("country") ? <span className="field-error">{errorFor("country")}</span> : null}
          </div>
        </fieldset>

        <fieldset className="contact-edit-group">
          <legend className="contact-edit-legend">{t("labels.phone")}</legend>
          <div className="two-col">
            {textInput("phone_mobile", { type: "tel", inputMode: "tel", autoComplete: "tel" })}
            {textInput("phone_other", { type: "tel", inputMode: "tel", autoComplete: "tel" })}
          </div>
          <span className="field-help">{t("edit.phoneHelp")}</span>
        </fieldset>

        <p className="field-help">{t("edit.historyNote")}</p>

        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("edit.cancel")}</button>
          <button data-modal-save type="submit" className="button-primary" disabled={busy || !changed.length}>{t("edit.save")}</button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
