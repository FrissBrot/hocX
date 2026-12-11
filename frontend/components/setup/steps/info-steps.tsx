"use client";

import type { Route } from "next";
import Link from "next/link";
import { useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { TAG_COLORS } from "@/components/ui/tag-input";
import { browserApiFetch } from "@/lib/api/client";
import { featureAccess } from "@/lib/permissions";
import { finesEnabled } from "@/lib/fines-access";
import { setupStepDescKey } from "../setup-flow";

import { SetupCheckList, SetupLinkCard, SetupNumberedList } from "../setup-parts";
import { SetupPreview } from "../setup-preview";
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

function LinkStep({ ctx, step, href }: SetupStepProps & { step: "abgabebox" | "domain" | "claude" | "mprofile" | "notify"; href: string }) {
  const t = useTranslations(`setup.content.${step}`);
  const tStep = useTranslations(`setup.steps.${step}`);
  return (
    <SetupStepForm ctx={ctx}>
      <p className="muted setup-step-intro">{t("intro")}</p>
      <SetupLinkCard title={tStep("title")} description={tStep("desc")} href={href} label={t("open")} />
    </SetupStepForm>
  );
}

/** Kasse: Bussen-Konfiguration nur mit eingeschaltetem Bussen-System (1.15, sonst toter Link). */
export function FinanceStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.finance");
  const tSetup = useTranslations("setup");
  const showsFines = finesEnabled(ctx.session);
  return (
    <SetupStepForm ctx={ctx}>
      <p className="muted setup-step-intro">{t(showsFines ? "intro" : "introNoFines")}</p>
      <SetupLinkCard title={tSetup("steps.finance.title")} description={tSetup(setupStepDescKey("finance", showsFines))} href="/finances" label={t("open")} />
      {showsFines ? <SetupLinkCard title={t("fines")} href="/fine-settings" label={t("fines")} /> : null}
    </SetupStepForm>
  );
}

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
    <SetupStepForm
      ctx={ctx}
      mode={ctx.step.required ? "advance" : "complete"}
      preview={ctx.mobile ? undefined : <SetupPreview kind="qr" tenant={ctx.tenant} step={ctx.step.key} />}
    >
      <p className="muted setup-step-intro">{ctx.step.required ? t("introRequired") : t("intro")}</p>
      <SetupLinkCard title={tStep("title")} description={tStep("desc")} href="/profile/security" label={t("open")} />
    </SetupStepForm>
  );
}

type Device = "iphone" | "android" | "computer";
const DEVICES: Device[] = ["iphone", "android", "computer"];
const CALENDAR_APPS = ["apple", "google", "outlook", "link"] as const;

/** Startwert aus dem Browser (nur Vorschlag): iPhone/iPad, Android, sonst Computer. */
export function guessDevice(userAgent: string, mobile: boolean): Device {
  if (/iPhone|iPad|iPod/i.test(userAgent)) return "iphone";
  if (/Android/i.test(userAgent)) return "android";
  return mobile ? "iphone" : "computer";
}

/**
 * hocX aufs Handy (Design «hocX Einrichtung» / «… Mobile»): Gerät wählen, drei Schritte (App auf
 * den Startbildschirm, Termine im Kalender, Pendenzen in den Erinnerungen). Eingerichtet wird unter
 * Mein Profil › Verbindungen (dort Abo-Link bzw. CalDAV-Profil mit Bestätigung). Am Computer zeigt
 * die Vorschau einen QR-Code, der diesen Schritt auf dem Handy öffnet; am Handy öffnet «Termine im
 * Kalender» ein Blatt mit den Kalender-Apps.
 */
export function MobileStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.mobile");
  const tMobile = useTranslations("setup.mobile");
  const deviceName = useId();
  const [device, setDevice] = useState<Device>(ctx.mobile ? "iphone" : "computer");
  // Vorschlag erst im Browser (sonst unterscheidet sich die Server-Ausgabe)
  useEffect(() => {
    setDevice(guessDevice(navigator.userAgent, ctx.mobile));
  }, [ctx.mobile]);
  const [sheet, setSheet] = useState(false);
  const ios = device === "iphone";
  const items = [
    { key: "app", title: t("appTitle"), description: t(`app.${device}`) },
    { key: "calendar", title: t("calendarTitle"), description: t(ios ? "calendar.ios" : "calendar.other") },
    { key: "reminders", title: t(ios ? "remindersTitleIos" : "remindersTitle"), description: t(ios ? "reminders.ios" : "reminders.other") },
  ];
  return (
    <SetupStepForm
      ctx={ctx}
      nextLabel={t("next")}
      preview={ctx.mobile ? undefined : <SetupPreview kind={device === "computer" ? "qr" : "phone"} tenant={ctx.tenant} step={ctx.step.key} />}
    >
      <p className="muted setup-step-intro">{t("intro")}</p>
      <fieldset className="setup-brand-fieldset">
        <legend className="field-label">{t("device")}</legend>
        <div className="setup-segmented">
          {DEVICES.map((entry) => (
            <label key={entry} className={`setup-segment-option${device === entry ? " setup-segment-option-active" : ""}`}>
              <input type="radio" name={deviceName} checked={device === entry} onChange={() => setDevice(entry)} />
              <span>{t(`devices.${entry}`)}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <ol className="setup-numbered setup-numbered-actions">
        {items.map((item) => (
          <li key={item.key}>
            <span className="setup-numbered-text">
              <strong>{item.title}</strong>
              <span className="muted">{item.description}</span>
            </span>
            {item.key === "calendar" && ctx.mobile ? (
              <button type="button" className="button-secondary" onClick={() => setSheet(true)}>
                {tMobile("calendarSheetTitle")}
              </button>
            ) : item.key !== "app" ? (
              <Link className="button-secondary" href={"/profile/connections" as Route}>
                {item.key === "calendar" ? t("calendarOpen") : t("remindersOpen")}
              </Link>
            ) : null}
          </li>
        ))}
      </ol>
      {ctx.mobile ? (
        <Modal open={sheet} size="sheet" className="mobile-sheet setup-calendar-sheet" onClose={() => setSheet(false)} title={tMobile("calendarSheetTitle")}>
          <p className="muted">{tMobile("calendarSheetText")}</p>
          <ul className="setup-sheet-list">
            {CALENDAR_APPS.filter((app) => app !== "apple" || ios).map((app) => (
              <li key={app}>
                <Link className={`setup-sheet-row setup-sheet-row-${app}`} href={"/profile/connections" as Route}>
                  <strong>{tMobile(`calendarApps.${app}.title`)}</strong>
                  <span className="muted">{tMobile(`calendarApps.${app}.desc`)}</span>
                </Link>
              </li>
            ))}
          </ul>
        </Modal>
      ) : null}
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
  // Bussen-System aus (1.15): kein Punkt «Bussen»
  const showsFines = finesEnabled(ctx.session);
  return (
    <SetupStepForm ctx={ctx} nextLabel={t("next")}>
      <p className="muted setup-step-intro">{t("intro")}</p>
      <SetupNumberedList
        items={[
          { title: t("accountsTitle"), description: t("accountsDesc") },
          ...(showsFines ? [{ title: t("finesTitle"), description: t("finesDesc") }] : []),
          { title: t("reportTitle"), description: t("reportDesc") },
        ]}
      />
    </SetupStepForm>
  );
}
