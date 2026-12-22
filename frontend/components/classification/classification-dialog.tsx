"use client";

import "@/app/styles/classification-dialog.css";

import { ReactNode, useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon, type ActionIconKey } from "@/components/ui/action-icons";
import { ClassificationBadge, LEVEL_KEYS } from "@/components/ui/classification-badge";
import { Modal } from "@/components/ui/modal";
import { useToast } from "@/contexts/toast-context";
import { ApiError } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";

// Wählbar an Dateien, Bildern, Alben, Abgaben, Protokollen, Terminen und Listen (1 intern, 2 vertraulich);
// «öffentlich» folgt mit «veröffentlichen» (wie backend/app/services/file_classification.SELECTABLE_LEVELS)
export const SELECTABLE_LEVELS = [1, 2] as const;
const INTERNAL = 1;
// Wie im Backend (classification_change.MIN_REASON_LENGTH, reason-dialog)
const MIN_REASON_LENGTH = 3;

// Folgen je Stufe auf der Karte (Keys unter files.classification.card.<stufe>.points.*); `yes` = erlaubt
const POINTS: Record<number, { key: string; yes: boolean }[]> = {
  1: [{ key: "visible", yes: true }, { key: "links", yes: true }, { key: "ai", yes: true }],
  2: [{ key: "visible", yes: true }, { key: "links", yes: false }, { key: "ai", yes: false }],
};
const CARD_ICON: Record<number, ActionIconKey> = { 1: "people", 2: "lock" };

/** Bindung aus einer 409-Antwort (z. B. list_classification.bindings: Quelle einer Abgabe, Matrix …). */
type Binding = { kind: string; name: string | null };

function bindingsOf(error: unknown): Binding[] | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail as { bindings?: unknown } | null;
  if (!detail || typeof detail !== "object" || !Array.isArray(detail.bindings)) return null;
  return detail.bindings
    .filter((entry): entry is { kind: string; name?: unknown } => Boolean(entry) && typeof (entry as { kind?: unknown }).kind === "string")
    .map((entry) => ({ kind: entry.kind, name: typeof entry.name === "string" ? entry.name : null }));
}

type Props = {
  open: boolean;
  onClose: () => void;
  /** Standard «Stufe ändern»; eigener Titel nur, wo er mehr sagt (Mehrfachauswahl) */
  title?: string;
  /** Name des Objekts im Kopf (mit der aktuellen Stufe als Badge) */
  objectName?: string;
  /** Geltungsbereich (Hinweis unter den Karten), z. B. «gilt in Ablage, Galerie, Alben …» */
  description?: string;
  /** Bisherige gewählte Stufe; `null` bei einer Mehrfachauswahl mit gemischten Stufen */
  current: number | null;
  /** Wirksame Stufe im Kopf, falls sie von der gewählten abweicht (Protokoll: Mindeststufe aus dem Inhalt) */
  effectiveLevel?: number;
  /** Zusatz unter der Auswahl (z. B. «auch die Bilder im Album») */
  children?: ReactNode;
  /** Hinweise über den Karten (z. B. Mindeststufe aus dem Inhalt) */
  notices?: ReactNode;
  /** Eigene Erklärung je Stufe (z. B. Termine, Listen): erscheint unter den Karten zur gewählten Stufe */
  levelHelp?: (levelKey: string) => string;
  /** Fussnote, wer heben und wer senken darf */
  rulesHelp?: string;
  /** Senken erlaubt (Protokoll/Liste melden es vorab); sonst ist die tiefere Karte gesperrt */
  canLower?: boolean;
  /** Grund in der gesperrten Karte */
  lowerLockedReason?: string;
  /** Nur ansehen (kein Recht zum Ändern): Karten gesperrt, nur «Schliessen» */
  readOnly?: boolean;
  /** Stand wird noch geladen bzw. Laden fehlgeschlagen (Text) */
  loading?: boolean;
  loadError?: string | null;
  /** Speichern; `reason` nur beim Herabstufen. Fehler mit Code zeigt der Dialog an. */
  onSubmit: (level: number, reason: string | null) => Promise<void>;
};

/**
 * «Stufe ändern» (1.16 K5, 1.19 Design Nr. 102) - EIN Dialog für Dateien, Bilder (einzeln und
 * Mehrfachauswahl), Alben, Abgaben, Belege, Protokolle, Termine und Listen: zwei Auswahlkarten mit den
 * Folgen je Stufe. Heben ist einfach; Senken verlangt eine Begründung (Feld erscheint im Dialog), die
 * Bestätigung mit dem zweiten Faktor zeigt der API-Client (Step-up), sobald das Backend sie verlangt.
 * Verhindern Bindungen das Speichern (409 mit `bindings`), bleibt der Dialog offen und nennt sie.
 */
export function ClassificationDialog({
  open,
  onClose,
  title,
  objectName,
  description,
  current,
  effectiveLevel,
  children,
  notices,
  levelHelp,
  rulesHelp,
  canLower = true,
  lowerLockedReason,
  readOnly = false,
  loading = false,
  loadError = null,
  onSubmit,
}: Props) {
  const t = useTranslations("files.classification");
  const tLevel = useTranslations("common.classification");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const ids = useId();
  const [level, setLevel] = useState<number>(current ?? INTERNAL);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState<{ message: string; bindings: Binding[] } | null>(null);
  // Gemischte Auswahl auf «intern»: kann Dateien senken - Begründung wie beim Einzelnen
  const lowering = current === null ? level === INTERNAL : level < current;
  const reasonMissing = lowering && reason.trim().length < MIN_REASON_LENGTH;
  const ready = !loading && !loadError;
  const shownLevel = effectiveLevel ?? current;

  useEffect(() => {
    if (!open) return;
    setLevel(current ?? INTERNAL);
    setReason("");
    setBlocked(null);
  }, [open, current]);

  async function save() {
    if (busy || reasonMissing || readOnly || !ready) return;
    setBusy(true);
    setBlocked(null);
    try {
      await onSubmit(level, lowering ? reason.trim() : null);
      onClose();
    } catch (error) {
      const message = apiErrorMessage(error, t, "apiErrors", t("saveFailed"));
      const bindings = bindingsOf(error);
      if (bindings) setBlocked({ message, bindings });
      else showToast(message, "error");
    } finally {
      setBusy(false);
    }
  }

  function locked(value: number): boolean {
    if (readOnly) return true;
    return !canLower && current !== null && value < current;
  }

  const header = (
    <div className="modal-head">
      <span className="modal-head-icon" aria-hidden="true"><ActionIcon name="lock" width={18} height={18} /></span>
      <div>
        <h2 id={`${ids}-title`}>{title ?? t("title")}</h2>
        {objectName || shownLevel !== null ? (
          <p className="classification-dialog-object">
            {objectName ? <span>{objectName}</span> : null}
            {shownLevel !== null && shownLevel !== undefined ? <ClassificationBadge level={shownLevel} /> : null}
          </p>
        ) : null}
      </div>
    </div>
  );

  const footer = readOnly || !ready ? (
    <div className="modal-footer-actions">
      <button type="button" className="button-secondary" onClick={onClose}>{tCommon("close")}</button>
    </div>
  ) : (
    <div className="modal-footer-actions">
      <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
      <button
        type="button"
        className="button-primary"
        onClick={() => void save()}
        disabled={busy || level === current || reasonMissing}
      >
        {t("saveLevel")}
      </button>
    </div>
  );

  const selectedKey = LEVEL_KEYS[level] ?? "internal";

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title ?? t("title")}
      labelledBy={`${ids}-title`}
      size="m"
      className="classification-dialog"
      header={header}
      footer={footer}
      footerStart={rulesHelp ?? t("rulesHelp")}
    >
      <div className="classification-dialog-body">
        {loading ? <p className="field-help">{t("loading")}</p> : null}
        {loadError ? <p className="field-help">{loadError}</p> : null}
        {ready ? (
          <>
            {notices}
            <fieldset className="classification-cards" disabled={busy}>
              <legend className="visually-hidden">{t("levelLabel")}</legend>
              {SELECTABLE_LEVELS.map((value) => {
                const key = LEVEL_KEYS[value];
                const isLocked = locked(value);
                const lockedReason = isLocked && !readOnly ? lowerLockedReason ?? t("lowerLocked") : null;
                return (
                  <label
                    key={value}
                    className={`classification-card${isLocked && !readOnly ? " classification-card-locked" : ""}${readOnly ? " classification-card-readonly" : ""}`}
                  >
                    <input
                      type="radio"
                      className="visually-hidden"
                      name={`${ids}-level`}
                      value={value}
                      checked={level === value}
                      disabled={isLocked}
                      aria-label={tLevel(key)}
                      aria-describedby={`${ids}-card-${value}`}
                      onChange={() => { setLevel(value); setBlocked(null); }}
                    />
                    <span className="classification-card-top">
                      <span className={`classification-card-icon${value >= 2 ? " classification-card-icon-confidential" : ""}`} aria-hidden="true">
                        <ActionIcon name={isLocked && !readOnly ? "lock" : CARD_ICON[value]} width={18} height={18} />
                      </span>
                      <span className="classification-card-state">
                        {value === current ? <span className="classification-card-current">{t("currentTag")}</span> : null}
                        <span className="classification-card-radio" aria-hidden="true" />
                      </span>
                    </span>
                    <strong className="classification-card-title">{tLevel(key)}</strong>
                    <span id={`${ids}-card-${value}`} className="classification-card-body">
                      <span className="classification-card-text">{t(`card.${key}.text`)}</span>
                      <ul className="classification-card-points">
                        {POINTS[value].map((point) => (
                          <li key={point.key} className={point.yes ? "classification-card-point-yes" : "classification-card-point-no"}>
                            <ActionIcon name={point.yes ? "check" : "close"} />
                            <span>{t(`card.${key}.points.${point.key}`)}</span>
                          </li>
                        ))}
                      </ul>
                      {lockedReason ? (
                        <span className="classification-card-lock"><ActionIcon name="lock" /><span>{lockedReason}</span></span>
                      ) : null}
                    </span>
                  </label>
                );
              })}
            </fieldset>
            {levelHelp ? <p className="field-help">{levelHelp(selectedKey)}</p> : null}
            {description ? <p className="field-help">{description}</p> : null}
            {lowering && !readOnly ? (
              <>
                <label className="field-stack">
                  <span className="field-label">{t("reasonLabel")} *</span>
                  <textarea
                    value={reason}
                    maxLength={1000}
                    rows={3}
                    required
                    aria-required="true"
                    placeholder={t("reasonPlaceholder")}
                    aria-describedby={`${ids}-reason-help`}
                    onChange={(event) => setReason(event.target.value)}
                  />
                  <span className="field-help" id={`${ids}-reason-help`}>{t("reasonHelp")}</span>
                </label>
                <p className="classification-mfa">
                  <span className="classification-mfa-icon" aria-hidden="true"><ActionIcon name="lock" /></span>
                  <span>
                    <strong>{t("mfaTitle")}</strong>
                    <small>{t("mfaText")}</small>
                  </span>
                </p>
              </>
            ) : null}
            {blocked ? (
              <div className="classification-bindings" role="alert">
                <p><strong>{t("blockedTitle")}</strong></p>
                <p>{blocked.message}</p>
                {blocked.bindings.length > 0 ? (
                  <ul>
                    {blocked.bindings.map((binding, index) => (
                      <li key={`${binding.kind}-${index}`}>
                        <strong>{t.has(`bindingKind.${binding.kind}`) ? t(`bindingKind.${binding.kind}`) : binding.kind}</strong>
                        {binding.name ? <span>{t("bindingName", { name: binding.name })}</span> : null}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}
            {children}
          </>
        ) : null}
      </div>
    </Modal>
  );
}
