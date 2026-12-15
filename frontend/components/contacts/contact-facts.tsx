"use client";

import "@/app/styles/contacts.css";
import { useLocale, useTranslations } from "next-intl";

import { addressLines, formatPhone, type PersonContact } from "@/lib/contacts/contact-format";
import { formatDate } from "@/lib/utils/format";

/** Kontaktdaten als Beschreibungsliste (Personenseite, «Mein Profil»). Leere Felder zeigen «–». */
export function ContactFacts({ contact, showNickname = true }: { contact: PersonContact; showNickname?: boolean }) {
  const t = useTranslations("contactDetails");
  const locale = useLocale();
  const empty = t("emptyValue");
  const address = addressLines(contact, locale);
  const rows: { key: string; label: string; value: React.ReactNode; num?: boolean }[] = [];
  if (showNickname) rows.push({ key: "nickname", label: t("fields.nickname"), value: contact.nickname || empty });
  rows.push({
    key: "address",
    label: t("labels.address"),
    value: address.length ? address.map((line) => <span key={line} className="contact-facts-line">{line}</span>) : empty,
  });
  rows.push({ key: "phone_mobile", label: t("fields.phone_mobile"), value: contact.phone_mobile ? formatPhone(contact.phone_mobile) : empty, num: true });
  rows.push({ key: "phone_other", label: t("fields.phone_other"), value: contact.phone_other ? formatPhone(contact.phone_other) : empty, num: true });
  rows.push({ key: "birthdate", label: t("fields.birthdate"), value: contact.birthdate ? formatDate(contact.birthdate) : empty, num: true });

  return (
    <dl className="contact-facts">
      {rows.map((row) => (
        <div key={row.key} className="contact-fact" data-testid={`contact-fact-${row.key}`}>
          <dt className="field-label">{row.label}</dt>
          <dd className={row.num ? "num" : undefined}>{row.value}</dd>
        </div>
      ))}
    </dl>
  );
}
