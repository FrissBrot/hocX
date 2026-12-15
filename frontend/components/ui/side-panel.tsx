"use client";

import { ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslations } from "next-intl";

import { focusIsLost, restoreFocus, stableFocusTarget } from "@/lib/a11y/focus";
import { usePopupEscape } from "@/lib/hooks/use-popup-escape";
import { ActionIcon } from "@/components/ui/action-icons";

// Seitenbereich (1.17, Design «Popups im Editor»): Einstellungen rechts neben dem Inhalt, ohne
// Abdunkelung, damit das Protokoll sichtbar und bedienbar bleibt (nicht modal, keine Fokusfalle).
// Escape schliesst, der Fokus geht beim Öffnen in den Bereich und danach zurück auf den Auslöser.
// Unter 640 px Vollbild-Sheet. Stile in app/styles/editor-popups.css - die Komponente lädt nur mit
// Dialogen, die das CSS selbst importieren (Budget der Protokollseite).

type Props = {
  /** Zugänglicher Name des Bereichs (z. B. «Einstellungen · Text») */
  title: string;
  /** Kopf links vom Schliessen-Knopf (z. B. Art + Name des Blocks) */
  header?: ReactNode;
  /** Unter dem Kopf, scrollt nicht mit (z. B. Herkunft des Blocks) */
  notice?: ReactNode;
  /** Fuss (z. B. Speicherzustand) */
  footer?: ReactNode;
  children: ReactNode;
  onClose: () => void;
  className?: string;
};

export function SidePanel({ title, header, notice, footer, children, onClose, className = "" }: Props) {
  const t = useTranslations("common");
  const rootRef = useRef<HTMLElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const [mounted, setMounted] = useState(false);
  if (previousFocusRef.current === null && typeof document !== "undefined" && document.activeElement instanceof HTMLElement) {
    previousFocusRef.current = stableFocusTarget(document.activeElement);
  }

  useEffect(() => setMounted(true), []);
  useEffect(() => {
    if (!mounted) return;
    const root = rootRef.current;
    if (root && !root.contains(document.activeElement)) root.focus({ preventScroll: true });
    return () => {
      if (focusIsLost(root)) restoreFocus(previousFocusRef.current);
    };
  }, [mounted]);
  usePopupEscape(mounted, onClose, rootRef);

  if (!mounted) return null;
  return createPortal(
    <aside ref={rootRef} tabIndex={-1} className={`side-panel ${className}`} role="dialog" aria-modal="false" aria-label={title}>
      <div className="side-panel-head">
        <div className="side-panel-title">{header ?? <h2>{title}</h2>}</div>
        <button type="button" className="button-icon" onClick={onClose} aria-label={t("close")}>
          <ActionIcon name="close" />
        </button>
      </div>
      {notice}
      <div className="side-panel-body">{children}</div>
      {footer ? <div className="side-panel-foot">{footer}</div> : null}
    </aside>,
    document.body,
  );
}
