"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { TAG_COLORS } from "@/components/ui/tag-input";
import { browserApiFetch } from "@/lib/api/client";
import { featureAccess } from "@/lib/permissions";

import { SetupCheckList, SetupLinkCard, SetupNumberedList } from "../setup-parts";
import { SetupStepForm, type SetupStepProps } from "../setup-step-form";

const FILE_TAGS = ["tagProtocols", "tagCamp", "tagMaterial", "tagCash", "tagForms", "tagTraining"] as const;
type FileTag = (typeof FILE_TAGS)[number];

/** Ablage: Standard-Tags statt Ordner (Entscheid E7) über PATCH /api/tag-config, Datei-Import verlinkt. */
export function FilesStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.files");
  const [selected, setSelected] = useState<FileTag[]>(["tagProtocols", "tagCamp", "tagMaterial", "tagCash"]);
  return (
    <SetupStepForm
      ctx={ctx}
      nextLabel={selected.length ? t("create") : undefined}
      onSubmit={async () => {
        if (!selected.length) return true;
        const patch = Object.fromEntries(selected.map((key, index) => [t(key), { color: TAG_COLORS[index % TAG_COLORS.length] }]));
        await browserApiFetch("/api/tag-config", { method: "PATCH", body: JSON.stringify(patch) });
        return true;
      }}
    >
      <p className="muted setup-step-intro">{t("intro")}</p>
      <SetupCheckList<FileTag> legend={t("label")} values={selected} onChange={setSelected} options={FILE_TAGS.map((key) => ({ value: key, title: t(key) }))} />
      <SetupLinkCard title={t("importTitle")} description={t("importDesc")} href="/files/import" label={t("importOpen")} />
    </SetupStepForm>
  );
}

/** Fotos: Hinweis auf die automatische Termin-Zuordnung (Entscheid E1), Teilen nur mit photo_sharing (E8). */
export function PhotosStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.photos");
  const tStep = useTranslations("setup.steps.photos");
  const sharing = featureAccess(ctx.session, "photo_sharing") === "full";
  return (
    <SetupStepForm ctx={ctx}>
      <p className="muted setup-step-intro">{t("intro")}</p>
      <SetupLinkCard title={tStep("title")} description={sharing ? t("sharing") : t("noSharing")} href="/photos" label={t("open")} />
      <StatusBanner tone="warning" message={t("consent")} />
    </SetupStepForm>
  );
}

function LinkStep({ ctx, step, href, extraHref }: SetupStepProps & { step: "finance" | "abgabebox" | "domain" | "claude" | "mprofile" | "notify"; href: string; extraHref?: string }) {
  const t = useTranslations(`setup.content.${step}`);
  const tStep = useTranslations(`setup.steps.${step}`);
  return (
    <SetupStepForm ctx={ctx}>
      <p className="muted setup-step-intro">{t("intro")}</p>
      <SetupLinkCard title={tStep("title")} description={tStep("desc")} href={href} label={t("open")} />
      {extraHref ? <SetupLinkCard title={t("fines")} href={extraHref} label={t("fines")} /> : null}
    </SetupStepForm>
  );
}

export const FinanceStep = ({ ctx }: SetupStepProps) => <LinkStep ctx={ctx} step="finance" href="/finances" extraHref="/fine-settings" />;
export const AbgabeboxStep = ({ ctx }: SetupStepProps) => <LinkStep ctx={ctx} step="abgabebox" href="/submission-assignments" />;
export const DomainStep = ({ ctx }: SetupStepProps) => <LinkStep ctx={ctx} step="domain" href="/tenant-settings/domains" />;
export const ClaudeStep = ({ ctx }: SetupStepProps) => <LinkStep ctx={ctx} step="claude" href="/tenant-settings/claude" />;
export const MprofileStep = ({ ctx }: SetupStepProps) => <LinkStep ctx={ctx} step="mprofile" href="/profile" />;
export const NotifyStep = ({ ctx }: SetupStepProps) => <LinkStep ctx={ctx} step="notify" href="/profile/notifications" />;

/** Zweiter Faktor: Einrichtung im Profil (Passkey/TOTP); bei MFA-Pflicht nicht überspringbar. */
export function SecurityStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.security");
  const tStep = useTranslations("setup.steps.security");
  return (
    <SetupStepForm ctx={ctx} mode={ctx.step.required ? "advance" : "complete"}>
      <p className="muted setup-step-intro">{ctx.step.required ? t("introRequired") : t("intro")}</p>
      <SetupLinkCard title={tStep("title")} description={tStep("desc")} href="/profile/security" label={t("open")} />
    </SetupStepForm>
  );
}

/** Kalender aufs Handy: CalDAV-Assistent unter Verknüpfungen; mobil als Blatt «Kalender verbinden». */
export function MobileStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.mobile");
  const tMobile = useTranslations("setup.mobile");
  const tStep = useTranslations("setup.steps.mobile");
  const [sheet, setSheet] = useState(false);
  return (
    <SetupStepForm ctx={ctx}>
      <p className="muted setup-step-intro">{t("intro")}</p>
      {ctx.mobile ? (
        <>
          <button type="button" className="button-secondary" onClick={() => setSheet(true)}>
            {tMobile("calendarSheetTitle")}
          </button>
          <Modal open={sheet} onClose={() => setSheet(false)} title={tMobile("calendarSheetTitle")}>
            <p>{tMobile("calendarSheetText")}</p>
            <div className="modal-actions">
              <a className="button-primary" href="/profile/connections">
                {tMobile("calendarOpen")}
              </a>
            </div>
          </Modal>
        </>
      ) : (
        <SetupLinkCard title={tStep("title")} description={tStep("desc")} href="/profile/connections" label={t("open")} />
      )}
      <p className="muted">{t("app")}</p>
    </SetupStepForm>
  );
}

export function WorkStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.work");
  return (
    <SetupStepForm ctx={ctx} nextLabel={t("next")}>
      <p className="muted setup-step-intro">{t("intro")}</p>
      <SetupNumberedList
        items={[
          { title: t("protocolTitle"), description: t("protocolDesc") },
          { title: t("todosTitle"), description: t("todosDesc") },
          { title: t("eventsTitle"), description: t("eventsDesc") },
        ]}
      />
    </SetupStepForm>
  );
}

export function KasseStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.kasse");
  return (
    <SetupStepForm ctx={ctx} nextLabel={t("next")}>
      <p className="muted setup-step-intro">{t("intro")}</p>
      <SetupNumberedList
        items={[
          { title: t("accountsTitle"), description: t("accountsDesc") },
          { title: t("finesTitle"), description: t("finesDesc") },
          { title: t("reportTitle"), description: t("reportDesc") },
        ]}
      />
    </SetupStepForm>
  );
}
