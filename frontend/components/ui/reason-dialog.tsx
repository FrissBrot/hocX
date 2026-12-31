"use client";

import { FormEvent, ReactNode, useCallback, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";

/** Mindestlänge einer Begründung (wie im Backend: Storno, Geschäftsjahr, Protokoll, Listen-Verlauf). */
export const MIN_REASON_LENGTH = 3;

export type ReasonRequest = {
  title: string;
  /** Warnung/Erklärung über dem Feld (was passiert, wer es sieht). */
  description?: string;
  confirmLabel: string;
  /** «danger» für Aktionen, die abgeschlossene Daten öffnen. */
  tone?: "danger" | "primary";
  /** Hilfetext unter dem Feld; Standard: «Wird im Protokoll der Organisation gespeichert». */
  help?: string;
  /** Hinweis über dem Feld als Info-Banner, z. B. «Braucht den zweiten Faktor» (1.19). */
  notice?: { title?: string; message: string };
  /** Text über dem Feld (z. B. was die Aktion bewirkt), wenn `description` schon den Gegenstand nennt. */
  intro?: string;
  /** Feldbeschriftung statt «Begründung» und Beispiel im leeren Feld. */
  label?: string;
  placeholder?: string;
  /** Beschriftung von «Abbrechen» (z. B. «Zurück», wenn die Aktion selbst «abbrechen» heisst). */
  cancelLabel?: string;
};

/**
 * Rückfrage mit Pflicht-Begründung (1.13, «Abgeschlossene Daten ändern», Storno): wie `useConfirm`,
 * aber mit Textfeld. `requestReason` liefert die Begründung (getrimmt) oder `null` bei Abbruch.
 * Tastatur: Fokus im Feld, Tab zu «Abbrechen»/Bestätigen, Speichern-Kürzel des Modals (data-modal-save),
 * Escape bricht ab (Modal).
 */
export function useReasonDialog(): { requestReason: (request: ReasonRequest) => Promise<string | null>; dialog: ReactNode } {
  const t = useTranslations("common");
  const [request, setRequest] = useState<ReasonRequest | null>(null);
  const [reason, setReason] = useState("");
  const resolveRef = useRef<((value: string | null) => void) | null>(null);

  const finish = useCallback((value: string | null) => {
    resolveRef.current?.(value);
    resolveRef.current = null;
    setRequest(null);
    setReason("");
  }, []);

  const requestReason = useCallback((next: ReasonRequest) => {
    resolveRef.current?.(null);
    return new Promise<string | null>((resolve) => {
      resolveRef.current = resolve;
      setReason("");
      setRequest(next);
    });
  }, []);

  const valid = reason.trim().length >= MIN_REASON_LENGTH;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!valid) return;
    finish(reason.trim());
  }

  const dialog = (
    // Escape bricht ab (nicht «speichern» wie in Formular-Dialogen): hier wird etwas Abgeschlossenes geöffnet
    <Modal open={request !== null} onClose={() => finish(null)} onEscape={() => finish(null)} title={request?.title ?? ""} description={request?.description}>
      <ModalSaveForm className="grid" onSubmit={submit}>
        {request?.notice ? <StatusBanner tone="info" title={request.notice.title} message={request.notice.message} /> : null}
        {request?.intro ? <p className="muted">{request.intro}</p> : null}
        <label className="field-stack">
          <span className="field-label">{request?.label ?? t("reasonDialog.label")}</span>
          <textarea
            value={reason}
            maxLength={1000}
            rows={3}
            autoFocus
            required
            minLength={MIN_REASON_LENGTH}
            placeholder={request?.placeholder}
            onChange={(event) => setReason(event.target.value)}
          />
          <span className="field-help">{request?.help ?? t("reasonDialog.help")}</span>
        </label>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => finish(null)}>{request?.cancelLabel ?? t("cancel")}</button>
          <button
            data-modal-save
            type="submit"
            className={request?.tone === "danger" ? "button-danger" : "button-primary"}
            disabled={!valid}
          >
            {request?.confirmLabel ?? t("confirm.confirmLabel")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );

  return { requestReason, dialog };
}
