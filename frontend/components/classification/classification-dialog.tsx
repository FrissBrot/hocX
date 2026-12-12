"use client";

import { ReactNode, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ClassificationBadge, LEVEL_KEYS } from "@/components/ui/classification-badge";
import { Modal } from "@/components/ui/modal";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage } from "@/lib/api/error-message";

// Wählbar an Dateien, Bildern, Alben und Abgaben (1 intern, 2 vertraulich); «öffentlich» folgt mit
// «veröffentlichen» (wie backend/app/services/file_classification.SELECTABLE_LEVELS)
export const SELECTABLE_LEVELS = [1, 2] as const;
const INTERNAL = 1;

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
  /** Speichern; `reason` nur beim Herabstufen. Fehler mit Code zeigt der Dialog an. */
  onSubmit: (level: number, reason: string | null) => Promise<void>;
};

/**
 * Stufe ändern (1.16, K5) für Dateien, Bilder (einzeln und Mehrfachauswahl), Alben und Abgaben.
 * Herabstufen fragt eine Begründung ab; die Bestätigung mit dem zweiten Faktor zeigt der API-Client
 * (Step-up), sobald das Backend sie verlangt.
 */
export function ClassificationDialog({ open, onClose, title, description, current, children, onSubmit }: Props) {
  const t = useTranslations("files.classification");
  const tLevel = useTranslations("common.classification");
  const showToast = useToast();
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const [level, setLevel] = useState<number>(current ?? INTERNAL);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) setLevel(current ?? INTERNAL);
  }, [open, current]);

  async function save() {
    if (busy) return;
    let reason: string | null = null;
    // Gemischte Auswahl auf «intern»: kann Dateien senken - Begründung wie beim Einzelnen
    const lowering = current === null ? level === INTERNAL : level < current;
    if (lowering) {
      reason = await requestReason({
        title: t("lowerTitle"),
        description: t("lowerDescription"),
        confirmLabel: t("lowerConfirm"),
        tone: "danger",
      });
      if (reason === null) return;
    }
    setBusy(true);
    try {
      await onSubmit(level, reason);
      onClose();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Modal open={open} onClose={onClose} title={title} description={description}>
        <div className="section-stack">
          {current !== null ? (
            <p className="classification-current">
              <ClassificationBadge level={current} />
              <span>{t("currentLabel")}</span>
            </p>
          ) : null}
          <label className="field-stack">
            <span className="field-label">{t("levelLabel")}</span>
            <Select value={String(level)} disabled={busy} onChange={(event) => setLevel(Number(event.target.value))}>
              {SELECTABLE_LEVELS.map((value) => (
                <option key={value} value={String(value)}>{tLevel(LEVEL_KEYS[value])}</option>
              ))}
            </Select>
            <span className="field-help">{t(`levelHelp.${LEVEL_KEYS[level] ?? "internal"}`)}</span>
          </label>
          {children}
          <p className="field-help">{t("rulesHelp")}</p>
        </div>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="button" className="button-primary" onClick={() => void save()} disabled={busy || level === current}>
            {t("save")}
          </button>
        </div>
      </Modal>
      {reasonDialog}
    </>
  );
}
