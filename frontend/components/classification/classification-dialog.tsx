"use client";

import { ReactNode, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ClassificationBadge, LEVEL_KEYS } from "@/components/ui/classification-badge";
import { Modal } from "@/components/ui/modal";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage } from "@/lib/api/error-message";

// Wählbar an Dateien, Bildern, Alben und Abgaben (1 intern, 2 vertraulich); «öffentlich» folgt mit
// «veröffentlichen» (wie backend/app/services/file_classification.SELECTABLE_LEVELS)
export const SELECTABLE_LEVELS = [1, 2] as const;
const INTERNAL = 1;
// Wie im Backend (file_classification.MIN_REASON_LENGTH, reason-dialog)
const MIN_REASON_LENGTH = 3;

type Props = {
  open: boolean;
  onClose: () => void;
  title: string;
  /** Was eingestuft wird (Hinweis unter dem Titel) */
  description?: string;
  /** Bisherige gewählte Stufe; `null` bei einer Mehrfachauswahl mit gemischten Stufen */
  current: number | null;
  /** Zusatz unter der Auswahl (z. B. «auch die Bilder im Album») */
  children?: ReactNode;
  /** Eigene Erklärung je Stufe und Regeltext (z. B. Termine, K6); sonst die Texte der Dateien */
  levelHelp?: (levelKey: string) => string;
  rulesHelp?: string;
  /** Speichern; `reason` nur beim Herabstufen. Fehler mit Code zeigt der Dialog an. */
  onSubmit: (level: number, reason: string | null) => Promise<void>;
};

/**
 * Stufe ändern (1.16, K5) für Dateien, Bilder (einzeln und Mehrfachauswahl), Alben und Abgaben.
 * Herabstufen verlangt eine Begründung (Feld erscheint im Dialog); die Bestätigung mit dem zweiten
 * Faktor zeigt der API-Client (Step-up), sobald das Backend sie verlangt.
 */
export function ClassificationDialog({ open, onClose, title, description, current, children, levelHelp, rulesHelp, onSubmit }: Props) {
  const t = useTranslations("files.classification");
  const tLevel = useTranslations("common.classification");
  const showToast = useToast();
  const [level, setLevel] = useState<number>(current ?? INTERNAL);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  // Gemischte Auswahl auf «intern»: kann Dateien senken - Begründung wie beim Einzelnen
  const lowering = current === null ? level === INTERNAL : level < current;
  const reasonMissing = lowering && reason.trim().length < MIN_REASON_LENGTH;

  useEffect(() => {
    if (!open) return;
    setLevel(current ?? INTERNAL);
    setReason("");
  }, [open, current]);

  async function save() {
    if (busy || reasonMissing) return;
    setBusy(true);
    try {
      await onSubmit(level, lowering ? reason.trim() : null);
      onClose();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} onClose={onClose} title={title} description={description}>
      <div className="section-stack">
        {current !== null ? (
          <p className="classification-current">
            <ClassificationBadge level={current} />
            <span>{t("currentLabel")}</span>
          </p>
        ) : null}
        {/* Zwei Optionen als Radiogruppe (leichter als die Auswahlliste, Bundle-Budget) */}
        <fieldset className="field-stack fieldset-plain" disabled={busy}>
          <legend className="field-label">{t("levelLabel")}</legend>
          {SELECTABLE_LEVELS.map((value) => (
            <label key={value} className="checkbox-row">
              <input type="radio" name="classification-level" checked={level === value} onChange={() => setLevel(value)} />
              <span>{tLevel(LEVEL_KEYS[value])}</span>
            </label>
          ))}
          <span className="field-help">{levelHelp ? levelHelp(LEVEL_KEYS[level] ?? "internal") : t(`levelHelp.${LEVEL_KEYS[level] ?? "internal"}`)}</span>
        </fieldset>
        {lowering ? (
          <label className="field-stack">
            <span className="field-label">{t("reasonLabel")}</span>
            <textarea value={reason} maxLength={1000} rows={3} required onChange={(event) => setReason(event.target.value)} />
            <span className="field-help">{t("lowerDescription")}</span>
          </label>
        ) : null}
        {children}
        <p className="field-help">{rulesHelp ?? t("rulesHelp")}</p>
      </div>
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
        <button
          type="button"
          className={lowering ? "button-danger" : "button-primary"}
          onClick={() => void save()}
          disabled={busy || level === current || reasonMissing}
        >
          {lowering ? t("lowerConfirm") : t("save")}
        </button>
      </div>
    </Modal>
  );
}
