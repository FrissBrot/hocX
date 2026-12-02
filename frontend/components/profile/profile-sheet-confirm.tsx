"use client";

import { type ReactNode, useCallback, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import type { ConfirmOptions } from "@/contexts/confirm-context";
import { LocalConfirmContext, type LocalConfirmFn } from "@/contexts/local-confirm-context";

type Request = ConfirmOptions & { id: number };

/**
 * Rückfragen in «Mein Profil» auf dem Smartphone als Blatt von unten (Design «hocX Profil Mobile»,
 * Bildschirm 8): Titel, Erklärung, die (gefährliche) Aktion über die ganze Breite und «Abbrechen»
 * direkt darunter. Nur für diesen Bereich (LocalConfirmContext); die gemeinsame Rückfrage
 * `useConfirm` bleibt überall sonst unverändert. Escape, Schliessen und Hintergrund = Abbrechen.
 */
export function ProfileSheetConfirmProvider({ children }: { children: ReactNode }) {
  const t = useTranslations("common.confirm");
  const [request, setRequest] = useState<Request | null>(null);
  const resolver = useRef<((value: boolean) => void) | null>(null);
  const counter = useRef(0);

  const confirm = useCallback<LocalConfirmFn>((options) => {
    resolver.current?.(false);
    counter.current += 1;
    return new Promise<boolean>((resolve) => {
      resolver.current = resolve;
      setRequest({ ...options, id: counter.current });
    });
  }, []);

  function settle(value: boolean) {
    resolver.current?.(value);
    resolver.current = null;
    setRequest(null);
  }

  const danger = request?.tone === "danger";
  return (
    <LocalConfirmContext.Provider value={confirm}>
      {children}
      {request ? (
        <Modal
          key={request.id}
          open
          size="sheet"
          className="pm-sheet"
          title={request.title ?? (danger ? t("deleteTitle") : t("defaultTitle"))}
          onClose={() => settle(false)}
        >
          <div className="pm-sheet-body">
            <p className="pm-sheet-message">{request.message}</p>
            <button type="button" className={danger ? "button-danger pm-block-button" : "button-primary pm-block-button"} onClick={() => settle(true)}>
              {request.confirmLabel ?? (danger ? t("deleteConfirmLabel") : t("confirmLabel"))}
            </button>
            <button type="button" className="button-secondary pm-block-button" onClick={() => settle(false)}>
              {request.cancelLabel ?? t("cancelLabel")}
            </button>
          </div>
        </Modal>
      ) : null}
    </LocalConfirmContext.Provider>
  );
}
