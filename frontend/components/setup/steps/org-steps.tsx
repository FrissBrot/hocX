"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { DpaSection, type DpaState } from "@/components/settings/dpa-section";
import { TenantGeneralSettings } from "@/components/settings/tenant-general-settings";
import { StatusBanner } from "@/components/ui/status-banner";

import { SetupPreview } from "../setup-preview";
import { SetupStepColumns, SetupStepForm, type SetupStepProps } from "../setup-step-form";

/** Organisation: das bestehende Profilformular (Name, Logo, Vereinssprache, Kanton) speichert selbst. */
export function ProfilStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.profil");
  return (
    <>
      <SetupStepColumns preview={<SetupPreview kind="sidebar" tenant={ctx.tenant} step={ctx.step.key} />}>
        <p className="muted setup-step-intro">{t("intro")}</p>
        <div className="setup-embedded">
          <TenantGeneralSettings initialTenant={ctx.tenant} />
        </div>
      </SetupStepColumns>
      <SetupStepForm ctx={ctx} />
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
