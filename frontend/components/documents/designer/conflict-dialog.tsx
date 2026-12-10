"use client";

// Speicherkonflikt (Design 45feb388e3e2, Zustand 18, Studio P3): jemand anderes hat den Entwurf
// inzwischen gespeichert. Zeigt wer und wann («Anna Meier, vor 3 Minuten»), soweit das Backend den
// Namen nennt (nur Personen desselben Mandanten mit Studio-Zugriff), und die zwei Wege «Neuen Stand
// laden» / «Meinen Stand speichern». Schliessen lässt den Konflikt offen (Leiste unter der
// Werkzeugleiste und Status «Konflikt · nicht gespeichert»). Wird erst beim Konflikt geladen.

import { useLocale, useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { conflictWho } from "@/components/documents/designer/conflict-text";
import type { ConflictDetail } from "@/lib/documents/api";

type Props = { detail: ConflictDetail | null; onClose: () => void; onReload: () => void; onOverwrite: () => void };

export function ConflictDialog({ detail, onClose, onReload, onOverwrite }: Props) {
  const t = useTranslations("documentStudio");
  const locale = useLocale();
  return (
    <Modal className="studio-modal" open onClose={onClose} title={t("conflictDialog.title")} description={t("designer.conflict")}>
      <p className="u-m0">{conflictWho(t, locale, detail)}</p>
      <p className="field-help">{t("conflictDialog.help")}</p>
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onClose}>
          {t("conflictDialog.later")}
        </button>
        <button type="button" className="button-danger" onClick={onOverwrite}>
          {t("designer.conflictOverwrite")}
        </button>
        <button type="button" className="button-primary" onClick={onReload}>
          {t("designer.conflictReload")}
        </button>
      </div>
    </Modal>
  );
}
