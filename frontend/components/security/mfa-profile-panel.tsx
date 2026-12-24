"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ProfileCallout, ProfileCard } from "@/components/profile/profile-blocks";
import { ProfileIcon } from "@/components/profile/profile-icons";
import { PmButtonRow, PmCallout, PmGroup, PmInfoRow } from "@/components/profile/profile-mobile-ui";
import { MobileActionSheet } from "@/components/mobile/mobile-ui";
import { TotpQrCode } from "@/components/security/totp-qr-code";
import { Badge } from "@/components/ui/badge";
import { CopyField } from "@/components/ui/copy-field";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useRadioGroupKeys } from "@/components/ui/segmented-control";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { useMfaEnrollment, formatMfaDate, mfaFactorTypeLabel, useMfaFactorName } from "@/lib/hooks/use-mfa-enrollment";
import { formatDateTime } from "@/lib/utils/format";
import { browserSupportsPasskeys } from "@/lib/webauthn";
import type { Locale } from "@/i18n/locale-config.generated";
import type { MfaFactor, MfaFactorType, UserMfaOverview } from "@/types/api";

type Props = {
  open: boolean;
  /** Smartphone (1.11): Liste statt Statusstreifen und Karten */
  variant?: "cards" | "mobile";
  /** Anzahl angemeldeter Geräte für den Statusstreifen (aus SessionsPanel), null = unbekannt */
  sessionCount?: number | null;
};

function sanitizeTotpCode(value: string) {
  return value.replace(/\D/g, "").slice(0, 6);
}

/**
 * Profil › Sicherheit, zweiter Faktor (Design «hocX Benutzerprofil»): Statusstreifen, Liste der
 * Faktoren mit «Passkey hinzufügen»/«TOTP einrichten» (je ein Dialog, TOTP in drei Schritten),
 * Standardmethode fürs Login als Auswahlkarten.
 */
export function MfaProfilePanel({ open, sessionCount = null, variant = "cards" }: Props) {
  const factorName = useMfaFactorName();
  const t = useTranslations("security.mfaProfile");
  // Passkey-Zustand (1.15, B-03/B-04): gesperrt (Zähler lief zurück), synchronisiert oder nur auf einem Gerät
  const passkeyBadge = (factor: MfaFactor): { variant: "danger" | "info" | "neutral"; label: string } | null => {
    if (factor.locked) return { variant: "danger", label: t("passkeyLocked") };
    if (factor.factor_type !== "webauthn" || factor.backup_eligible == null) return null;
    return factor.backup_eligible ? { variant: "info", label: t("passkeySynced") } : { variant: "neutral", label: t("passkeyDeviceBound") };
  };
  const tSecurity = useTranslations("security");
  const locale = useLocale() as Locale;
  const showToast = useToast();
  const [overview, setOverview] = useState<UserMfaOverview | null>(null);
  const [loading, setLoading] = useState(false);
  const [dialog, setDialog] = useState<"passkey" | "totp" | null>(null);
  const [totpStep, setTotpStep] = useState<1 | 2 | 3>(1);
  const [totpMakeDefault, setTotpMakeDefault] = useState(false);
  // Erst nach dem Mounten prüfen: /profile/security rendert das Panel serverseitig, dort gibt es kein
  // window - ein Aufruf im Render ergäbe auf dem Server «nicht verfügbar», im Browser «verfügbar»
  // und damit React-Hydration-Fehler 418 (Abnahme 1.14.0). Muster wie admin-mfa-settings.tsx.
  const [passkeysHere, setPasskeysHere] = useState(false);
  const [actionsFor, setActionsFor] = useState<string | null>(null);
  const {
    totpSetup,
    setTotpSetup,
    totpCode,
    setTotpCode,
    totpLabel,
    setTotpLabel,
    passkeyLabel,
    setPasskeyLabel,
    busy,
    setBusy,
    startTotp,
    completeTotp,
    startPasskey,
    deleteFactor,
    hasTotpFactor,
    hasPasskeyFactor,
  } = useMfaEnrollment("/api/users/me/mfa", overview, setOverview);

  useEffect(() => {
    setPasskeysHere(browserSupportsPasskeys());
  }, []);

  useEffect(() => {
    if (!open) {
      return;
    }
    setLoading(true);
    browserApiFetch<UserMfaOverview>("/api/users/me/mfa")
      .then((result) => setOverview(result))
      .catch((error) => {
        showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("loadFailed")), "error");
      })
      .finally(() => setLoading(false));
    // Nur beim Öffnen laden: ein erneuter Abruf nach jeder Änderung überschriebe den Stand, den die
    // Aktionen selbst zurückgeben (Übersetzungsfunktionen sind nicht überall referenzstabil)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  async function setPreferredMethod(factorType: MfaFactorType) {
    setBusy(true);
    try {
      const next = await browserApiFetch<UserMfaOverview>("/api/users/me/mfa/preferred-method", {
        method: "PATCH",
        body: JSON.stringify({ factor_type: factorType }),
      });
      setOverview(next);
      showToast(t("setDefaultSuccess", { method: mfaFactorTypeLabel(factorType) }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("setDefaultFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  // Notweg (1.15): geplante Rücksetzung durch den hocX-Support selbst abbrechen
  async function cancelSupportReset() {
    setBusy(true);
    try {
      setOverview(await browserApiFetch<UserMfaOverview>("/api/users/me/mfa/support-reset/cancel", { method: "POST" }));
      showToast(t("supportResetCancelled"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("setDefaultFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  function openTotp() {
    setTotpStep(1);
    setTotpMakeDefault(false);
    setDialog("totp");
    void startTotp();
  }

  function closeDialog() {
    setDialog(null);
    setTotpSetup(null);
  }

  async function confirmTotp() {
    const ok = await completeTotp();
    if (!ok) return;
    if (totpMakeDefault) await setPreferredMethod("totp");
    setTotpStep(3);
  }

  async function addPasskey() {
    if (await startPasskey()) setDialog(null);
  }

  const factors = overview?.factors ?? [];
  const required = Boolean(overview?.required);
  const hasFactors = factors.length > 0;
  const preferred = overview?.preferred_factor_type ?? null;
  const bandTone = hasFactors ? "success" : required ? "warning" : "neutral";
  const statusLabel = loading && !overview
    ? t("loading")
    : hasFactors
      ? t("activeStatus")
      : required
        ? t("missingStatus")
        : t("optionalStatus");

  const methods: { type: MfaFactorType; label: string; description: string; meta: string; available: boolean }[] = [
    { type: "webauthn", label: mfaFactorTypeLabel("webauthn"), description: t("passkeyShort"), meta: t("comfortablePill"), available: hasPasskeyFactor },
    { type: "totp", label: mfaFactorTypeLabel("totp"), description: t("totpShort"), meta: t("universalPill"), available: hasTotpFactor },
  ];
  const methodKeys = useRadioGroupKeys(
    methods.length,
    methods.findIndex((method) => method.type === preferred),
    (index) => { if (methods[index].type !== preferred) void setPreferredMethod(methods[index].type); },
    (index) => !methods[index].available || busy,
  );

  const dialogs = (
    <>
      {dialog === "passkey" ? (
        <Modal
          open
          title={t("addPasskey")}
          description={t("passkeyDescription")}
          onClose={closeDialog}
          footer={
            <div className="modal-footer-actions">
              <button type="button" className="button-ghost" onClick={closeDialog} disabled={busy}>{t("cancel")}</button>
              <button type="button" className="button-primary" onClick={() => void addPasskey()} disabled={busy}>
                {busy ? t("preparingPasskey") : t("addPasskey")}
              </button>
            </div>
          }
        >
          <div className="grid">
            <label className="field-stack">
              <span className="field-label">{t("designationLabel")}</span>
              <input value={passkeyLabel} onChange={(event) => setPasskeyLabel(event.target.value)} placeholder={t("passkeyLabelPlaceholder")} autoFocus />
            </label>
            <ProfileCallout>{t("passkeyMainDomainOnlyNote")}</ProfileCallout>
          </div>
        </Modal>
      ) : null}

      {dialog === "totp" ? (
        <Modal
          open
          title={t("totpDialogTitle")}
          onClose={closeDialog}
          footer={
            <div className="modal-footer-actions">
              {totpStep === 1 ? (
                <>
                  <button type="button" className="button-ghost" onClick={closeDialog}>{t("cancel")}</button>
                  <button type="button" className="button-primary" disabled={!totpSetup} onClick={() => setTotpStep(2)}>{t("next")}</button>
                </>
              ) : totpStep === 2 ? (
                <>
                  <button type="button" className="button-ghost" onClick={() => setTotpStep(1)} disabled={busy}>{t("back")}</button>
                  <button type="button" className="button-primary" disabled={totpCode.length !== 6 || busy} onClick={() => void confirmTotp()}>
                    {busy ? t("confirming") : t("confirm")}
                  </button>
                </>
              ) : (
                <button type="button" className="button-primary" onClick={closeDialog}>{t("stepDone")}</button>
              )}
            </div>
          }
        >
          <div className="grid">
            <ol className="profile-steps" aria-label={t("stepsLabel")}>
              {[t("stepConnect"), t("stepConfirm"), t("stepDone")].map((label, index) => (
                <li
                  key={label}
                  className={index + 1 <= totpStep ? "profile-step profile-step-reached" : "profile-step"}
                  aria-current={index + 1 === totpStep ? "step" : undefined}
                >
                  <span className="profile-step-bar" aria-hidden="true" />
                  <span>{t("stepLabel", { number: index + 1, label })}</span>
                </li>
              ))}
            </ol>
            {totpStep === 1 ? (
              totpSetup ? (
                <>
                  <ProfileCallout>{t("scanHint")}</ProfileCallout>
                  <div className="profile-qr">
                    <TotpQrCode value={totpSetup.provisioning_uri} />
                  </div>
                  <CopyField label={t("setupKeyLabel")} value={totpSetup.manual_entry_key} />
                </>
              ) : (
                <p className="muted">{t("preparingTotp")}</p>
              )
            ) : null}
            {totpStep === 2 ? (
              <>
                <label className="field-stack">
                  <span className="field-label">{t("codeLabel")}</span>
                  <input
                    value={totpCode}
                    onChange={(event) => setTotpCode(sanitizeTotpCode(event.target.value))}
                    inputMode="numeric"
                    placeholder="123456" // i18n-ok: Beispielcode, Ziffern
                    autoComplete="one-time-code"
                    className="profile-code-input"
                    autoFocus
                  />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("designationLabel")}</span>
                  <input value={totpLabel} onChange={(event) => setTotpLabel(event.target.value)} placeholder={t("totpLabelPlaceholder")} />
                </label>
                <label className="checkbox-row">
                  <input type="checkbox" checked={totpMakeDefault} onChange={(event) => setTotpMakeDefault(event.target.checked)} />
                  <span>{t("setAsDefault")}</span>
                </label>
              </>
            ) : null}
            {totpStep === 3 ? (
              <ProfileCallout tone="success" title={t("totpDoneTitle")} role="status">{t("totpDoneText")}</ProfileCallout>
            ) : null}
          </div>
        </Modal>
      ) : null}
    </>
  );

  // Smartphone (1.11, Design «hocX Profil Mobile»): Status als Hinweis, Faktoren als Liste; Antippen
  // öffnet die Aktionen (Login-Standard, Entfernen) als Blatt von unten.
  // Neuer Faktor in der Abkühlzeit (1.13, TM-14): bis dann keine anderen Faktoren entfernen, keine
  // Login-Adresse ändern
  const cooldownUntil = factors
    .map((factor) => factor.cooldown_until)
    .filter((value): value is string => Boolean(value))
    .sort()
    .at(-1);
  // Zweiter Passkey (1.15): Pflicht-Konto mit nur einem nutzbaren Passkey; nur auf einem Gerät = deutlicher
  const usablePasskeys = factors.filter((factor) => factor.factor_type === "webauthn" && !factor.locked);
  const secondPasskeyTone: "info" | "warning" | null = overview?.passkey_required && usablePasskeys.length === 1
    ? (usablePasskeys[0].backup_eligible === false ? "warning" : "info")
    : null;
  const supportResetText = overview?.support_reset_due_at
    ? t("supportResetPending", { date: formatDateTime(overview.support_reset_due_at, locale) })
    : null;
  const supportResetBlock = supportResetText ? (
    <>
      <StatusBanner tone="warning" message={supportResetText} />
      <button type="button" className="button-secondary" disabled={busy} onClick={() => void cancelSupportReset()}>
        {t("supportResetCancel")}
      </button>
    </>
  ) : null;
  const cooldownText = cooldownUntil ? t("cooldownNotice", { until: formatDateTime(cooldownUntil, locale) }) : null;

  if (variant === "mobile") {
    const actionFactor = factors.find((factor) => factor.id === actionsFor) ?? null;
    return (
      <>
        <PmCallout tone={bandTone === "neutral" ? "neutral" : bandTone} icon="shield" title={statusLabel} role="status">
          {required ? t("requiredHint") : hasFactors ? t("activeHint") : t("optionalHint")}
          {preferred ? ` ${t("defaultMethod", { method: mfaFactorTypeLabel(preferred) })}` : ""}
        </PmCallout>
        {cooldownText ? <PmCallout tone="warning" icon="shield" title={t("cooldownTitle")}>{cooldownText}</PmCallout> : null}
        {supportResetBlock}
        {secondPasskeyTone ? <PmCallout tone={secondPasskeyTone} icon="shield" title={t("secondPasskeyTitle")}>{t("secondPasskeyText")}</PmCallout> : null}
        <PmGroup
          label={t("factorsTitle")}
          foot={overview && !overview.can_add_passkey_here ? t("passkeyMainDomainOnlyNote") : required ? t("factorsDescriptionRequired") : t("factorsDescription")}
        >
          {!factors.length ? <PmInfoRow title={loading ? t("loading") : t("noFactorsYet")} /> : null}
          {factors.map((factor) => (
            <PmButtonRow
              key={factor.id}
              icon={factor.factor_type === "totp" ? "key" : "phone"}
              title={factorName(factor)}
              sub={t("factorMeta", {
                type: mfaFactorTypeLabel(factor.factor_type),
                created: formatMfaDate(factor.created_at, locale, t("never")),
                used: formatMfaDate(factor.last_used_at, locale, t("never")),
              })}
              badge={factor.locked ? passkeyBadge(factor) : preferred === factor.factor_type ? { variant: "info", label: t("loginDefaultPill") } : passkeyBadge(factor)}
              disabled={busy}
              onClick={() => setActionsFor(factor.id)}
            />
          ))}
          <PmButtonRow icon="plus" iconTone="accent" title={t("setUpTotp")} sub={t("totpShort")} disabled={busy || !overview} onClick={openTotp} />
        </PmGroup>
        {overview?.can_add_passkey_here ? (
          <button type="button" className="button-secondary pm-block-button" disabled={busy || !overview} onClick={() => setDialog("passkey")}>
            {t("addPasskey")}
          </button>
        ) : null}
        {actionFactor ? (
          <MobileActionSheet
            title={factorName(actionFactor)}
            onClose={() => setActionsFor(null)}
            actions={[
              ...(preferred !== actionFactor.factor_type
                ? [{ label: t("makeDefault", { method: mfaFactorTypeLabel(actionFactor.factor_type) }), onClick: () => void setPreferredMethod(actionFactor.factor_type) }]
                : []),
              {
                label: t("remove"),
                danger: true,
                disabled: required && factors.length <= 1,
                onClick: () => void deleteFactor(actionFactor.id, factorName(actionFactor)),
              },
            ]}
          />
        ) : null}
        {dialogs}
      </>
    );
  }

  return (
    <>
      <section className={`profile-band profile-band-${bandTone} profile-card-full`} aria-label={t("statusEyebrow")}>
        <div className="profile-band-main">
          <span className="profile-band-eyebrow">{t("statusEyebrow")}</span>
          <strong className="profile-band-label">{statusLabel}</strong>
          <span className="profile-band-text">{required ? t("requiredHint") : hasFactors ? t("activeHint") : t("optionalHint")}</span>
          {preferred ? <span className="profile-band-text">{t("defaultMethod", { method: mfaFactorTypeLabel(preferred) })}</span> : null}
        </div>
        <dl className="profile-band-stats">
          <div>
            <dt>{t("statFactors")}</dt>
            <dd><Badge variant={hasFactors ? "success" : required ? "warning" : "neutral"}>{t("factorCount", { count: factors.length })}</Badge></dd>
          </div>
          {sessionCount !== null ? (
            <div>
              <dt>{t("statDevices")}</dt>
              <dd><Badge variant="neutral">{t("devicesSignedIn", { count: sessionCount })}</Badge></dd>
            </div>
          ) : null}
          <div>
            <dt>{t("statPasskeys")}</dt>
            <dd><Badge variant={passkeysHere ? "success" : "neutral"}>{passkeysHere ? t("passkeysAvailable") : t("passkeysUnavailable")}</Badge></dd>
          </div>
        </dl>
      </section>

      {cooldownText ? <StatusBanner tone="warning" message={cooldownText} /> : null}
      {supportResetBlock}
      {secondPasskeyTone ? <StatusBanner tone={secondPasskeyTone} message={t("secondPasskeyText")} /> : null}
      <ProfileCard
        width={hasFactors ? "wide" : "full"}
        searchAnchor="profile-mfa"
        title={t("factorsTitle")}
        description={required ? t("factorsDescriptionRequired") : t("factorsDescription")}
        actions={
          <>
            {overview?.can_add_passkey_here ? (
              <button type="button" className="button-primary" disabled={busy || !overview} onClick={() => setDialog("passkey")} data-search-anchor="profile-passkey">
                {t("addPasskey")}
              </button>
            ) : null}
            <button type="button" className="button-secondary" disabled={busy || !overview} onClick={openTotp} data-search-anchor="profile-totp">
              {t("setUpTotp")}
            </button>
          </>
        }
      >
        {overview && !overview.can_add_passkey_here ? <div className="info-note">{t("passkeyMainDomainOnlyNote")}</div> : null}
        <ul className="profile-list" aria-label={t("activeFactorsLabel")}>
          {!factors.length ? <li className="profile-list-empty muted">{loading ? t("loading") : t("noFactorsYet")}</li> : null}
          {factors.map((factor) => {
            // Das Backend lehnt das mit 409 ab (delete_self_factor), der Knopf zeigt es vorher
            const isLastRequiredFactor = required && factors.length <= 1;
            return (
              <li key={factor.id} className="profile-row">
                <span className="profile-row-icon" aria-hidden="true">
                  <ProfileIcon name={factor.factor_type === "totp" ? "key" : "laptop"} size={18} />
                </span>
                <span className="profile-row-text">
                  <span className="profile-row-title">
                    <strong>{factorName(factor)}</strong>
                    {preferred === factor.factor_type ? <Badge variant="success">{t("loginDefaultPill")}</Badge> : null}
                    {passkeyBadge(factor) ? <Badge variant={passkeyBadge(factor)!.variant}>{passkeyBadge(factor)!.label}</Badge> : null}
                  </span>
                  <span className="field-help">
                    {t("factorMeta", {
                      type: mfaFactorTypeLabel(factor.factor_type),
                      created: formatMfaDate(factor.created_at, locale, t("never")),
                      used: formatMfaDate(factor.last_used_at, locale, t("never")),
                    })}
                  </span>
                  {isLastRequiredFactor ? <span className="field-help">{t("lastRequiredFactorNote")}</span> : null}
                </span>
                <button
                  type="button"
                  className="button-secondary button-danger"
                  disabled={isLastRequiredFactor}
                  title={isLastRequiredFactor ? t("lastRequiredFactorTitle") : undefined}
                  aria-label={t("removeNamed", { name: factorName(factor) })}
                  onClick={() => void deleteFactor(factor.id, factorName(factor))}
                >
                  {t("remove")}
                </button>
              </li>
            );
          })}
        </ul>
      </ProfileCard>

      {hasFactors ? (
        <ProfileCard width="narrow" title={t("defaultTitle")} searchAnchor="profile-mfa-default">
          <div className="profile-choice-list" role="radiogroup" aria-label={t("defaultTitle")}>
            {methods.map((method, index) => {
              const { ref, ...keys } = methodKeys(index);
              const selected = method.type === preferred;
              return (
                <button
                  key={method.type}
                  ref={ref}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  disabled={!method.available || busy}
                  className={selected ? "profile-choice profile-choice-selected" : "profile-choice"}
                  onClick={() => { if (!selected) void setPreferredMethod(method.type); }}
                  {...keys}
                >
                  <span className="profile-choice-dot" aria-hidden="true" />
                  <span className="profile-row-text">
                    <span className="profile-row-title">
                      <strong>{method.label}</strong>
                      <span className="field-help">{method.meta}</span>
                    </span>
                    <span className="field-help">{method.available ? method.description : t("methodMissing")}</span>
                  </span>
                </button>
              );
            })}
          </div>
        </ProfileCard>
      ) : null}

      {dialogs}
    </>
  );
}
