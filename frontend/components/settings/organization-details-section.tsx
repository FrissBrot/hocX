"use client";

// Einstellungen › Organisation › Profil, Abschnitt «Kontakt- und Rechnungsangaben» (1.15), und
// eingebettet im Einrichtungs-Assistenten (Schritt «Organisation»). Nur Daten erfassen, keine
// Anzeige-Schalter: was davon in der A4-Fusszeile erscheint, entscheidet das Erscheinungsbild.
// Alle Felder optional; Prüfung (IBAN-Prüfziffer, UID, E-Mail, Website) im Backend.

import { MutableRefObject, useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ProfileSection } from "@/components/settings/profile-section";
import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import {
  COUNTRY_CHOICES,
  countryName,
  EMPTY_ORGANIZATION_DETAILS,
  loadOrganizationDetails,
  ORGANIZATION_DETAILS_MAX,
  organizationDetailsError,
  sameDetails,
  saveOrganizationDetails,
  type OrganizationDetails,
} from "@/lib/organization-details";

/** Sprungmarke (Einstellungssuche, Link aus dem Erscheinungsbild) */
export const ORGANIZATION_DETAILS_ANCHOR = "kontakt";
export const ORGANIZATION_DETAILS_HREF = `/tenant-settings#${ORGANIZATION_DETAILS_ANCHOR}`;

type TextField = Exclude<keyof OrganizationDetails, "country">;

/** Sprungmarken einzelner Felder für die Einstellungssuche (lib/search/setting-entries.ts) */
const SEARCH_ANCHORS: Partial<Record<TextField, string>> = {
  street: "org-address",
  phone: "org-phone",
  email: "org-email",
  website: "org-website",
  bank_name: "org-bank",
  iban: "org-iban",
  uid: "org-uid",
  footer_note: "org-footer-note",
};

/** Felder in Gruppen: Adresse, Kontakt, Rechnung/Dokumente */
const GROUPS: { key: "address" | "contact" | "billing"; rows: TextField[][] }[] = [
  { key: "address", rows: [["street", "house_number"], ["address_extra"], ["postal_code", "city"]] },
  { key: "contact", rows: [["phone", "email"], ["website"]] },
  { key: "billing", rows: [["bank_name", "iban"], ["uid"], ["footer_note"]] },
];

const INPUT_MODE: Partial<Record<TextField, "tel" | "email" | "url" | "numeric">> = { phone: "tel", email: "email", website: "url" };
const AUTOCOMPLETE: Partial<Record<TextField, string>> = {
  street: "address-line1",
  address_extra: "address-line2",
  postal_code: "postal-code",
  city: "address-level2",
  phone: "tel",
  email: "email",
  website: "url",
};

type FieldsProps = {
  value: OrganizationDetails;
  onChange: (next: OrganizationDetails) => void;
  disabled?: boolean;
  /** Feld mit Fehler aus dem Backend (rot markiert, Meldung darunter) */
  error?: { field: string; code: string } | null;
};

/** Die Eingabefelder (gemeinsam für Einstellungen und Assistent). */
export function OrganizationDetailsFields({ value, onChange, disabled = false, error }: FieldsProps) {
  const t = useTranslations("tenantSettings.organizationDetails");
  const locale = useLocale();
  const ids = useId();
  const countries = Array.from(new Set<string>([...COUNTRY_CHOICES, value.country || "CH"]));

  function field(name: TextField) {
    const id = `${ids}-${name}`;
    const invalid = error?.field === name;
    return (
      <label key={name} className={`field-stack org-details-field org-details-field-${name}`} htmlFor={id}>
        <span className="field-label">{t(`field.${name}`)}</span>
        <input
          id={id}
          data-search-anchor={SEARCH_ANCHORS[name]}
          value={value[name]}
          maxLength={ORGANIZATION_DETAILS_MAX[name]}
          disabled={disabled}
          inputMode={INPUT_MODE[name]}
          autoComplete={AUTOCOMPLETE[name] ?? "off"}
          aria-invalid={invalid || undefined}
          aria-describedby={invalid ? `${id}-error` : undefined}
          placeholder={name === "iban" ? t("placeholder.iban") : name === "uid" ? t("placeholder.uid") : undefined}
          onChange={(event) => onChange({ ...value, [name]: event.target.value })}
        />
        {invalid ? (
          <span className="field-error" id={`${id}-error`}>{t(`errors.${error!.code}`)}</span>
        ) : name === "uid" || name === "footer_note" || name === "address_extra" ? (
          <span className="field-help">{t(`help.${name}`)}</span>
        ) : null}
      </label>
    );
  }

  return (
    <div className="org-details">
      {GROUPS.map((group) => (
        <fieldset key={group.key} className="org-details-group" disabled={disabled}>
          <legend className="org-details-legend">{t(`group.${group.key}`)}</legend>
          {group.rows.map((row) => (
            <div key={row.join("-")} className={`org-details-row org-details-row-${row.length}`}>
              {row.map(field)}
            </div>
          ))}
          {group.key === "address" ? (
            <label className="field-stack org-details-field" htmlFor={`${ids}-country`}>
              <span className="field-label">{t("field.country")}</span>
              <Select id={`${ids}-country`} value={value.country || "CH"} disabled={disabled} onChange={(event) => onChange({ ...value, country: event.target.value })}>
                {countries.map((code) => (
                  <option key={code} value={code}>{countryName(code, locale)}</option>
                ))}
              </Select>
            </label>
          ) : null}
        </fieldset>
      ))}
    </div>
  );
}

/** Laden, Speichern und Fehler (geteilt zwischen Einstellungen und Assistent). */
export function useOrganizationDetails() {
  const t = useTranslations("tenantSettings.organizationDetails");
  const toast = useToast();
  const [saved, setSaved] = useState<OrganizationDetails | null>(null);
  const [draft, setDraft] = useState<OrganizationDetails>(EMPTY_ORGANIZATION_DETAILS);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<{ field: string; code: string } | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    let active = true;
    loadOrganizationDetails({ fresh: true })
      .then((details) => {
        if (!active) return;
        setSaved(details);
        setDraft(details);
      })
      .catch(() => {
        if (active) setLoadFailed(true);
      });
    return () => {
      active = false;
    };
  }, []);

  const dirty = saved !== null && !sameDetails(saved, draft);

  /** true = gespeichert oder nichts zu speichern */
  async function save(): Promise<boolean> {
    if (!dirty) return true;
    if (saving) return false;
    setSaving(true);
    setError(null);
    try {
      const next = await saveOrganizationDetails(draft);
      setSaved(next);
      setDraft(next);
      toast(t("saved"), "success");
      return true;
    } catch (caught) {
      const problem = organizationDetailsError(caught);
      setError(problem);
      toast(problem ? t(`errors.${problem.code}`) : t("saveFailed"), "error");
      return false;
    } finally {
      setSaving(false);
    }
  }

  function change(next: OrganizationDetails) {
    setDraft(next);
    if (error) setError(null);
  }

  function reset() {
    if (saved) setDraft(saved);
    setError(null);
  }

  return { draft, change, save, saving, dirty, error, reset, loaded: saved !== null, loadFailed };
}

/** Einstellungen: eigener Abschnitt mit Speicherleiste, solange etwas ungespeichert ist. */
export function OrganizationDetailsSection() {
  const t = useTranslations("tenantSettings.organizationDetails");
  const tCommon = useTranslations("common");
  const state = useOrganizationDetails();
  return (
    <ProfileSection id={ORGANIZATION_DETAILS_ANCHOR} title={t("title")} description={t("description")}>
      {state.loadFailed ? <p className="muted">{t("loadFailed")}</p> : null}
      <form
        className="org-details-form"
        onSubmit={(event) => {
          event.preventDefault();
          void state.save();
        }}
      >
        <OrganizationDetailsFields value={state.draft} onChange={state.change} disabled={!state.loaded || state.saving} error={state.error} />
        <p className="field-help">{t("documentsHint")}</p>
        {state.dirty ? (
          <div className="tenant-save-bar" role="region" aria-label={t("unsaved")}>
            <span className="tenant-save-bar-text" role="status">{t("unsaved")}</span>
            <button type="button" className="button-ghost" disabled={state.saving} onClick={state.reset}>{t("discard")}</button>
            <button type="submit" className="button-primary" disabled={state.saving}>{tCommon("save")}</button>
          </div>
        ) : null}
      </form>
    </ProfileSection>
  );
}

/** Einrichtungs-Assistent: ohne eigenen Knopf, gespeichert über «Speichern und weiter» des Schritts. */
export function EmbeddedOrganizationDetails({ saveRef, onSubmitRequest }: { saveRef: MutableRefObject<(() => Promise<boolean>) | null>; onSubmitRequest: () => void }) {
  const t = useTranslations("tenantSettings.organizationDetails");
  const state = useOrganizationDetails();
  useEffect(() => {
    saveRef.current = state.save;
  });
  return (
    <ProfileSection id={ORGANIZATION_DETAILS_ANCHOR} title={t("title")} description={t("setupDescription")}>
      <form
        className="org-details-form"
        onSubmit={(event) => {
          event.preventDefault();
          onSubmitRequest();
        }}
      >
        <OrganizationDetailsFields value={state.draft} onChange={state.change} disabled={!state.loaded || state.saving} error={state.error} />
        <p className="field-help">{t("laterHint")}</p>
      </form>
    </ProfileSection>
  );
}
