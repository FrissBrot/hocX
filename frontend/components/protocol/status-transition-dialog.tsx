"use client";

import { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";

type Props = {
  open: boolean;
  title: string;
  message: string;
  confirmLabel: string;
  /** Namen weiterer Personen, die das Protokoll gerade offen haben */
  otherEditors: string[];
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  /** Zusatz vor den Knöpfen, z. B. Traktanden-Änderungen für die Vorlage */
  children?: ReactNode;
};

/**
 * Rückfrage vor jedem Statuswechsel (Design «Protokoll-Editor 1a»; 1.17 «Popups im Editor»: M mit
 * Symbol, Hinweis auf Mitarbeitende zuoberst, fester Fuss): Folgen des Wechsels und im selben Dialog
 * der Hinweis, wer gerade mitarbeitet - der Wechsel gilt für alle sofort.
 */
export function StatusTransitionDialog({ open, title, message, confirmLabel, otherEditors, busy, onCancel, onConfirm, children }: Props) {
  const t = useTranslations("protocols.editor.transition");
  const tCommon = useTranslations("common");
  return (
    <Modal
      open={open}
      title={title}
      onClose={onCancel}
      size="m"
      icon="protocol"
      footer={
        <div className="modal-footer-actions">
          <button type="button" className="button-secondary" onClick={onCancel}>
            {tCommon("cancel")}
          </button>
          <button type="button" className="button-primary" disabled={busy} onClick={onConfirm}>
            {busy ? "…" : confirmLabel}
          </button>
        </div>
      }
    >
      <div className="protocol-transition">
        {otherEditors.length > 0 ? (
          <div className="protocol-transition-others" role="note">
            <strong>{t("othersTitle", { count: otherEditors.length })}</strong>
            <span>{t("othersText", { names: otherEditors.join(", "), count: otherEditors.length })}</span>
          </div>
        ) : null}
        <p className="protocol-transition-message">{message}</p>
        {children}
      </div>
    </Modal>
  );
}
