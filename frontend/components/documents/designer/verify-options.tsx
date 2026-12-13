"use client";

// Optionen des Prüfvermerks (Link, ID, QR-Code) - gemeinsam für den Baustein «Prüfvermerk» und den
// automatischen Prüfvermerk am Dokumentende. Link oder QR-Code bleibt immer an: ohne beides liesse
// sich die Echtheit nicht prüfen (backend layout.VerifyAutoOptions).

import { useTranslations } from "next-intl";

import { useDesigner } from "@/components/documents/designer/designer-context";
import { CheckField } from "@/components/documents/designer/fields";
import { autoVerifyOptions, type VerifyAutoOptions, type VerifyOptions } from "@/lib/documents/layout";

export function VerifyOptionsFields({ value, onChange, disabled = false }: { value: VerifyOptions; onChange: (patch: Partial<VerifyOptions>) => void; disabled?: boolean }) {
  const t = useTranslations("documentStudio");
  const urlLocked = value.show_url && !value.show_qr;
  const qrLocked = value.show_qr && !value.show_url;
  return (
    <>
      <CheckField label={t("props.verifyUrl")} checked={value.show_url} disabled={disabled || urlLocked} help={urlLocked ? t("props.verifyNeedsLinkOrQr") : undefined} onChange={(show_url) => onChange({ show_url })} />
      <CheckField label={t("props.verifyId")} checked={value.show_id} disabled={disabled} onChange={(show_id) => onChange({ show_id })} />
      <CheckField label={t("props.verifyQr")} checked={value.show_qr} disabled={disabled || qrLocked} help={qrLocked ? t("props.verifyNeedsLinkOrQr") : undefined} onChange={(show_qr) => onChange({ show_qr })} />
    </>
  );
}

/** Optionen des automatischen Prüfvermerks dieser Vorlage (settings.verify_auto, sonst Erscheinungsbild). */
export function AutoVerifyOptions() {
  const t = useTranslations("documentStudio");
  const { content, setContent, brand, editable } = useDesigner();
  const settings = content.settings;
  const own = settings.verify_auto ?? null;
  const customized = !!own && Object.values(own).some((value) => value !== null && value !== undefined);
  const value = autoVerifyOptions(brand.tokens.verify, own);
  const update = (verify_auto: VerifyAutoOptions | null) => setContent({ ...content, settings: { ...settings, verify_auto } }, "settings:verifyAuto");
  return (
    <div className="studio-verify-options" role="group" aria-label={t("autoVerify.options")}>
      <VerifyOptionsFields value={value} disabled={!editable} onChange={(patch) => update({ ...(own ?? {}), ...patch })} />
      <div className="studio-verify-source">
        <span className="field-help">{customized ? t("autoVerify.customized") : t("autoVerify.fromBrand")}</span>
        {customized && editable && (
          <button type="button" className="button-ghost" onClick={() => update(null)}>
            {t("autoVerify.reset")}
          </button>
        )}
      </div>
    </div>
  );
}
