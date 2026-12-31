"use client";

import Link from "next/link";
import { useEffect, useId, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { LockedField } from "@/components/ui/locked-field";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

import { IBAN_ROLES, PARTNER_ROLES, type PartnerKind, type PartnerRead, type PartnerRole, type PartnerSimilar } from "./partner-types";
import { partnerErrorCode, usePartnerError } from "./partner-ui";

type Mode = PartnerKind | "member";
type Member = { id: string; display_name: string };

const TEXT_FIELDS = ["name", "first_name", "last_name", "address_extra", "street", "building_number", "postal_code", "town",
  "country", "email", "language", "iban", "note"] as const;
type TextField = (typeof TEXT_FIELDS)[number];
type Draft = Record<TextField, string>;
const PRIVATE_FIELDS: TextField[] = ["address_extra", "street", "building_number", "postal_code", "town", "country", "email", "iban"];
const LANGUAGES = ["de", "fr", "it", "en"];
const SIMILAR_DELAY_MS = 400;

function emptyDraft(): Draft {
  return { name: "", first_name: "", last_name: "", address_extra: "", street: "", building_number: "", postal_code: "",
    town: "", country: "CH", email: "", language: "", iban: "", note: "" };
}

function draftOf(partner: PartnerRead): Draft {
  const draft = emptyDraft();
  for (const key of TEXT_FIELDS) draft[key] = (partner[key] as string | null) ?? "";
  return draft;
}

type Props = {
  open: boolean;
  /** Bearbeiten (sonst Neu) */
  partner?: PartnerRead | null;
  /** participants.contact_details (zusätzlich MFA, das Backend sagt es mit private_hidden bzw. 403) */
  contactDetails: boolean;
  /** Variante «Ist bereits Mitglied» anbieten (participants.read) */
  allowMember: boolean;
  /** Schnellanlage aus anderen Dialogen: Rolle vorwählen */
  presetRole?: PartnerRole;
  onClose: () => void;
  onSaved: (partner: PartnerRead) => void;
};

/** Dialog «Neuer Geschäftspartner» / «Bearbeiten» (Brief Nr. 53). Firma oder Person, Adresse, Rollen
 * (IBAN nur bei Kreditor/Lieferant), Dubletten-Hinweis über Name + PLZ. Privatadressen nur mit
 * Kontaktdaten-Recht und zweitem Faktor - sonst bleiben die Felder gesperrt und gehen nicht mit. */
export function PartnerFormModal({ open, partner, contactDetails, allowMember, presetRole, onClose, onSaved }: Props) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const editing = Boolean(partner);
  const [mode, setMode] = useState<Mode>(partner?.member_id ? "member" : partner?.kind ?? "organization");
  const [draft, setDraft] = useState<Draft>(() => (partner ? draftOf(partner) : emptyDraft()));
  const [roles, setRoles] = useState<PartnerRole[]>(partner?.roles ?? (presetRole ? [presetRole] : ["debtor"]));
  const [members, setMembers] = useState<Member[] | null>(null);
  const memberLabelId = useId();
  const [memberId, setMemberId] = useState<string | null>(null);
  const [similar, setSimilar] = useState<PartnerSimilar[]>([]);
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [nameTouched, setNameTouched] = useState(false);
  const [ibanError, setIbanError] = useState(false);

  useEffect(() => {
    if (!open) return;
    setMode(partner?.member_id ? "member" : partner?.kind ?? "organization");
    setDraft(partner ? draftOf(partner) : emptyDraft());
    setRoles(partner?.roles ?? (presetRole ? [presetRole] : ["debtor"]));
    setMemberId(null);
    setSimilar([]);
    setAcknowledged(false);
    setError(null);
    setConflict(false);
    setNameTouched(false);
    setIbanError(false);
  }, [open, partner, presetRole]);

  useEffect(() => {
    if (!open || mode !== "member" || members !== null) return;
    browserApiFetch<Member[]>("/api/participants?limit=2000")
      .then((rows) => setMembers(rows.map((row) => ({ id: row.id, display_name: row.display_name }))))
      .catch(() => setMembers([]));
  }, [open, mode, members]);

  const kind: PartnerKind = mode === "organization" ? "organization" : "person";
  const isMemberPartner = mode === "member" || Boolean(partner?.member_id);
  // Privatfelder: bei Firmen frei; bei Personen nur mit Recht (Bearbeiten: und sichtbar geliefert)
  const privateEditable = kind === "organization" || (contactDetails && !(partner?.private_hidden ?? false));
  const needsIban = roles.some((role) => IBAN_ROLES.includes(role));
  const fullName = kind === "organization" ? draft.name.trim() : `${draft.first_name} ${draft.last_name}`.trim();

  // Dubletten-Hinweis (nur beim Anlegen): Name + PLZ, verzögert
  useEffect(() => {
    if (!open || editing || isMemberPartner || fullName.length < 2) {
      setSimilar([]);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      // POST: Name und PLZ gehören nicht in die URL (Zugriffsprotokolle)
      const body = { name: fullName, postal_code: draft.postal_code.trim() || null };
      browserApiFetch<{ items: PartnerSimilar[] }>("/api/partners/similar", { method: "POST", body: JSON.stringify(body), signal: controller.signal })
        .then((result) => { setSimilar(result.items); setAcknowledged(false); })
        .catch(() => setSimilar([]));
    }, SIMILAR_DELAY_MS);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [open, editing, isMemberPartner, fullName, draft.postal_code]);

  function set(field: TextField, value: string) {
    setDraft((current) => ({ ...current, [field]: value }));
  }

  function toggleRole(role: PartnerRole, on: boolean) {
    setRoles((current) => (on ? [...current, role] : current.filter((r) => r !== role)).sort(
      (a, b) => PARTNER_ROLES.indexOf(a) - PARTNER_ROLES.indexOf(b)));
  }

  const nameMissing = !isMemberPartner && (kind === "organization" ? !draft.name.trim() : !draft.first_name.trim() && !draft.last_name.trim());
  const memberMissing = mode === "member" && !editing && !memberId;
  // Der Dubletten-Hinweis sperrt nicht (Mockup Nr. 53): «Trotzdem anlegen» speichert direkt
  const canSubmit = !busy && !nameMissing && !memberMissing;

  function payloadFields(): Record<string, string | null> {
    const out: Record<string, string | null> = {};
    if (isMemberPartner) {
      // Mitglieds-Partner: Name und Adresse kommen aus der Person; nur IBAN (mit Recht) und Notiz
      if (privateEditable && needsIban) out.iban = draft.iban.trim() || null;
      out.note = draft.note.trim() || null;
      return out;
    }
    for (const key of TEXT_FIELDS) {
      if (key === "name" && kind !== "organization") continue;
      if ((key === "first_name" || key === "last_name") && kind === "organization") continue;
      if (PRIVATE_FIELDS.includes(key) && !privateEditable) continue;
      if (key === "iban" && !needsIban) {
        if (privateEditable) out.iban = null;
        continue;
      }
      out[key] = draft[key].trim() || null;
    }
    return out;
  }

  async function create() {
    const body = mode === "member"
      ? { kind: "person", member_id: memberId, roles, ...payloadFields() }
      : { kind, roles, ...payloadFields() };
    return browserApiFetch<PartnerRead>("/api/partners", { method: "POST", body: JSON.stringify(body) });
  }

  async function update(current: PartnerRead) {
    const path = `/api/partners/${encodeURIComponent(current.id)}`;
    const fields = payloadFields();
    const before = draftOf(current);
    const changed: Record<string, string | null> = {};
    for (const [key, value] of Object.entries(fields)) {
      if ((before[key as TextField] || null) !== value) changed[key] = value;
    }
    const rolesChanged = [...roles].sort().join() !== [...current.roles].sort().join();
    const gainsIbanRole = roles.some((r) => IBAN_ROLES.includes(r)) && !current.roles.some((r) => IBAN_ROLES.includes(r));
    let latest = current;
    const putRoles = async () => {
      latest = await browserApiFetch<PartnerRead>(`${path}/roles`, { method: "PUT", body: JSON.stringify({ roles }) });
    };
    const putFields = async () => {
      const kindChanged = !current.member_id && kind !== current.kind;
      if (!Object.keys(changed).length && !kindChanged) return;
      latest = await browserApiFetch<PartnerRead>(path, {
        method: "PUT",
        body: JSON.stringify({ ...changed, ...(kindChanged ? { kind } : {}), lock_version: latest.lock_version }),
      });
    };
    // IBAN-Regel der Datenbank: Rolle vor der IBAN setzen bzw. IBAN vor dem Entfernen der Rolle leeren
    if (rolesChanged && gainsIbanRole) {
      await putRoles();
      await putFields();
    } else {
      await putFields();
      if (rolesChanged) await putRoles();
    }
    return latest;
  }

  async function submit() {
    if (!canSubmit) return;
    setBusy(true);
    setError(null);
    setIbanError(false);
    try {
      const saved = partner ? await update(partner) : await create();
      showToast(t("form.savedName", { name: saved.display_name }), "success");
      onSaved(saved);
    } catch (err) {
      const code = partnerErrorCode(err);
      if (code === "partner_conflict") setConflict(true);
      else if (code === "partner_iban_invalid") setIbanError(true);
      else setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const managed = partner?.source === "hitobito";
  const nameInvalid = nameMissing && nameTouched;
  const field = (key: TextField, label: string, opts: { type?: string; autoComplete?: string; required?: boolean; placeholder?: string } = {}) => {
    const nameField = key === "name" || key === "first_name" || key === "last_name";
    return (
      <label className="field-stack">
        <span className="field-label">{label}{opts.required ? <span aria-hidden="true"> *</span> : null}</span>
        <input type={opts.type ?? "text"} value={draft[key]} autoComplete={opts.autoComplete ?? "off"} placeholder={opts.placeholder}
          required={opts.required || undefined}
          aria-invalid={nameField && nameInvalid ? "true" : undefined}
          aria-describedby={nameField && nameInvalid ? "partner-form-name-error" : undefined}
          onBlur={nameField ? () => setNameTouched(true) : undefined}
          onChange={(event) => set(key, event.target.value)} />
      </label>
    );
  };
  const privateLocked = kind === "person" && !privateEditable;

  const modeOptions = useMemo(() => [
    { value: "organization" as Mode, label: t("kind.organization") },
    { value: "person" as Mode, label: t("kind.person") },
    ...(allowMember && !editing ? [{ value: "member" as Mode, label: t("form.isMember") }] : []),
  ], [allowMember, editing, t]);

  return (
    <Modal
      open={open}
      size="m"
      title={partner ? t("form.editTitle") : t("form.newTitle")}
      description={partner
        ? `${t("numberLabel", { number: String(partner.number).padStart(4, "0") })} · ${partner.display_name}`
        : t("form.lead")}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("form.cancel")}</button>
          <button type="submit" form="partner-form" className="button-primary" disabled={!canSubmit} data-testid="partner-form-submit">
            {busy ? t("form.saving") : t("form.save")}
          </button>
        </div>
      }
    >
      <form id="partner-form" className="partner-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        {conflict ? (
          <StatusBanner
            tone="warning"
            title={t("form.conflictTitle")}
            message={t("form.conflictBody")}
            actions={<button type="button" className="button-secondary" onClick={() => window.location.reload()}>{t("form.reload")}</button>}
          />
        ) : null}
        {error ? <StatusBanner tone="error" message={error} /> : null}
        {!partner?.member_id ? (
          <SegmentedControl<Mode> options={modeOptions} value={mode} onChange={setMode} aria-label={t("form.kindLabel")} />
        ) : null}

        {isMemberPartner ? (
          <section className="partner-form-section">
            {mode === "member" && !editing ? (
              <div className="field-stack">
                <span className="field-label" id={memberLabelId}>{t("form.member")} <span aria-hidden="true">*</span></span>
                <SearchableSelect<Member, string>
                  options={members ?? []}
                  getId={(m) => m.id}
                  getLabel={(m) => m.display_name}
                  value={memberId}
                  onChange={(m) => setMemberId(m?.id ?? null)}
                  placeholder={members === null ? t("form.loading") : t("form.memberPlaceholder")}
                  triggerProps={{ "aria-labelledby": memberLabelId }}
                />
                <span className="field-help">{t("form.memberSearchHelp")}</span>
              </div>
            ) : null}
            <StatusBanner tone="info" title={t("form.memberHint")} message={t("form.memberHintBody")} />
          </section>
        ) : (
          <>
            <section className="partner-form-section" aria-labelledby="partner-form-name">
              <h3 id="partner-form-name" className="partner-form-heading">{t("form.sectionName")}</h3>
              {managed ? <p className="field-help">{t("form.managedHint")}</p> : null}
              {kind === "organization" ? field("name", t("fields.name"), { autoComplete: "organization", required: true }) : (
                <div className="two-col">
                  {field("first_name", t("fields.firstName"), { autoComplete: "given-name" })}
                  {field("last_name", t("fields.lastName"), { autoComplete: "family-name" })}
                </div>
              )}
              {nameInvalid ? (
                <span className="field-error" id="partner-form-name-error">{t(kind === "organization" ? "form.nameRequiredOrg" : "form.nameRequiredPerson")}</span>
              ) : null}
            </section>

            <section className="partner-form-section" aria-labelledby="partner-form-address">
              <h3 id="partner-form-address" className="partner-form-heading">{t("form.sectionAddress")}</h3>
              {privateLocked ? (
                <>
                  <StatusBanner tone="info" title={t("form.lockedTitle")} message={t(contactDetails ? "protected.mfaHint" : "form.lockedBody")} />
                  <LockedField label={t("fields.address")} value={partner?.has_address ? t("protected.present") : t("protected.absent")} reasonId="partner-form-private-reason" />
                  <span className="visually-hidden" id="partner-form-private-reason">{t(contactDetails ? "protected.mfaHint" : "form.lockedBody")}</span>
                </>
              ) : (
                <>
                  {field("address_extra", t("fields.addressExtra"), { placeholder: t("fields.addressExtraPlaceholder") })}
                  <div className="partner-form-street">
                    {field("street", t("fields.street"), { autoComplete: "address-line1" })}
                    {field("building_number", t("fields.buildingNumber"))}
                  </div>
                  <div className="partner-form-town">
                    {field("postal_code", t("fields.postalCode"), { autoComplete: "postal-code" })}
                    {field("town", t("fields.town"), { autoComplete: "address-level2" })}
                    {field("country", t("fields.country"), { autoComplete: "country" })}
                  </div>
                </>
              )}
            </section>

            <section className="partner-form-section" aria-labelledby="partner-form-contact">
              <h3 id="partner-form-contact" className="partner-form-heading">{t("form.sectionContact")}</h3>
              <div className="two-col">
                {privateLocked ? (
                  <LockedField label={t("fields.email")} value={t("protected.listShort")} reasonId="partner-form-private-reason" />
                ) : field("email", t("fields.email"), { type: "email", autoComplete: "email" })}
                <label className="field-stack">
                  <span className="field-label">{t("fields.language")}</span>
                  <Select value={draft.language} onChange={(event) => set("language", event.target.value)}>
                    <option value="">{t("fields.languageNone")}</option>
                    {LANGUAGES.map((code) => <option key={code} value={code}>{t(`languages.${code}`)}</option>)}
                  </Select>
                </label>
              </div>
            </section>
          </>
        )}

        <fieldset className="partner-form-section partner-form-roles">
          <legend className="partner-form-heading">{t("form.sectionRoles")}</legend>
          {PARTNER_ROLES.map((role) => (
            <label key={role} className="checkbox-row partner-role-option">
              <input type="checkbox" checked={roles.includes(role)} onChange={(event) => toggleRole(role, event.target.checked)} />
              <span>
                <strong>{t(`roles.${role}`)}</strong>
                <span className="field-help">{t(`roles.${role}Short`)}</span>
              </span>
            </label>
          ))}
          {needsIban ? (
            privateLocked ? (
              <LockedField label={t("fields.iban")} value={t("protected.present")} reasonId="partner-form-private-reason" />
            ) : (
              <label className="field-stack">
                <span className="field-label">{t("fields.iban")}</span>
                <input value={draft.iban} autoComplete="off" spellCheck={false}
                  aria-invalid={ibanError ? "true" : undefined} aria-describedby={ibanError ? "partner-form-iban-error" : undefined}
                  onChange={(event) => { set("iban", event.target.value); setIbanError(false); }} />
                {ibanError ? <span className="field-error" id="partner-form-iban-error">{t("errors.partner_iban_invalid_field")}</span>
                  : <span className="field-help">{t("fields.ibanHelp")}</span>}
              </label>
            )
          ) : null}
        </fieldset>

        <section className="partner-form-section" aria-labelledby="partner-form-note">
          <h3 id="partner-form-note" className="partner-form-heading">{t("fields.note")}</h3>
          <label className="field-stack">
            <span className="field-label">{t("fields.note")}</span>
            <textarea value={draft.note} maxLength={2000} onChange={(event) => set("note", event.target.value)} />
            <span className="field-help">{t("fields.noteHelp")}</span>
          </label>
        </section>

        {similar.length > 0 && !acknowledged ? (
          <div data-testid="partner-similar">
            {similar.map((item) => (
              <StatusBanner
                key={item.id}
                tone="warning"
                title={t("form.similarTitle")}
                message={item.town
                  ? t("form.similarItemTown", { name: item.display_name, town: item.town, number: t("numberLabel", { number: String(item.number).padStart(4, "0") }) })
                  : t("form.similarItem", { name: item.display_name, number: t("numberLabel", { number: String(item.number).padStart(4, "0") }) })}
                actions={(
                  <>
                    <Link href={`/partners/${item.id}`} className="button-ghost">{t("form.similarOpen")}</Link>
                    <button type="button" className="button-secondary" disabled={!canSubmit} onClick={() => { setAcknowledged(true); void submit(); }}>
                      {t("form.similarCreateAnyway")}
                    </button>
                  </>
                )}
              />
            ))}
          </div>
        ) : null}
      </form>
    </Modal>
  );
}
