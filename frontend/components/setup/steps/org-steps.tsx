"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { DpaSection, type DpaState } from "@/components/settings/dpa-section";
import { EmbeddedOrganizationDetails } from "@/components/settings/organization-details-section";
import { TenantGeneralSettings } from "@/components/settings/tenant-general-settings";
import { StatusBanner } from "@/components/ui/status-banner";

import { SetupPreview } from "../setup-preview";
import { SETUP_STEP_FORM_ID, SetupStepColumns, SetupStepForm, type SetupStepProps } from "../setup-step-form";

/** Organisation: das bestehende Profilformular (Name, Logo, Sprache der Organisation; verifizierter Name nur lesend) und
 *  darunter die Kontakt- und Rechnungsangaben (1.15, alle optional), ohne
 *  eigenen «Speichern»-Knopf. «Speichern und weiter» speichert die Änderungen und schliesst den
 *  Schritt ab (eine Hauptaktion, Design «hocX Einrichtung»); Enter in einem Feld ebenso. */
export function ProfilStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.profil");
  const saveRef = useRef<(() => Promise<boolean>) | null>(null);
  // Kontakt- und Rechnungsangaben (1.15): alle optional, «später ergänzen» = einfach leer lassen
  const detailsSaveRef = useRef<(() => Promise<boolean>) | null>(null);
  const [valid, setValid] = useState(true);
  const submitStep = () => (document.getElementById(SETUP_STEP_FORM_ID) as HTMLFormElement | null)?.requestSubmit();
  return (
    <>
      <SetupStepColumns preview={<SetupPreview kind="sidebar" tenant={ctx.tenant} step={ctx.step.key} />}>
        <p className="muted setup-step-intro">{t("intro")}</p>
        <div className="setup-embedded">
          <TenantGeneralSettings
            initialTenant={ctx.tenant}
            embedded={{
              saveRef,
              onValidChange: setValid,
              onSubmitRequest: submitStep,
            }}
          />
          <EmbeddedOrganizationDetails saveRef={detailsSaveRef} onSubmitRequest={submitStep} />
        </div>
      </SetupStepColumns>
      <SetupStepForm
        ctx={ctx}
        submitDisabled={!valid}
        onSubmit={async () => {
          const saved = saveRef.current ? await saveRef.current() : true;
          const detailsSaved = saved && detailsSaveRef.current ? await detailsSaveRef.current() : saved;
          return detailsSaved ? undefined : false;
        }}
      />
    </>
  );
}

export { BrandStep } from "./brand-step";

/** Vertrag & Datenschutz: AVV ansehen und annehmen (Step-up im bestehenden Baustein). Erledigt nur
 *  aus den Daten (echte Annahme), daher nur «weiter» und kein «erledigt» von Hand; ohne Annahme
 *  bleibt der Schritt offen (Import und Einladen bleiben im Assistenten-Modus gesperrt). */
export function AvvStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.avv");
  const [dpa, setDpa] = useState<DpaState | null>(ctx.dpa);
  const accepted = Boolean(dpa && (!dpa.current || dpa.accepted_current)) || ctx.step.status === "done";
  return (
    <SetupStepForm
      ctx={ctx}
      mode="advance"
      onSubmit={async () => {
        await ctx.refresh();
      }}
    >
      <p className="muted setup-step-intro">{t("intro")}</p>
      {dpa ? (
        <DpaSection
          initialState={dpa}
          onChange={(next) => {
            setDpa(next);
            void ctx.refresh();
          }}
        />
      ) : null}
      <StatusBanner tone={accepted ? "success" : "warning"} message={accepted ? t("accepted") : t("pending")} />
    </SetupStepForm>
  );
}
