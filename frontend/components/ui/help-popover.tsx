"use client";

import { ReactNode, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslations } from "next-intl";

import { DocsPage } from "@/lib/docs";
import { useDocsUrl } from "./docs-link";
import { usePopoverDismiss, usePopoverFocus, usePopoverPosition } from "./popover";

// DocsLink/useDocsUrl liegen in docs-link.tsx (eigenes Modul: Seiten ohne HelpPopover laden dessen
// Code nicht mit); Re-Export für bestehende Importe.
export { DocsLink, useDocsUrl } from "./docs-link";

type HelpPopoverProps = {
  /** Wofür die Hilfe ist, für Screenreader («Hilfe zu …»). */
  topic: string;
  /** Kurze Erklärung, 1–3 Sätze. */
  children: ReactNode;
  /** Optional: Abschnitt der Benutzer-Doku. Ohne Doku-Domain erscheint kein Link. */
  docs?: { page: DocsPage; anchor?: string };
};

/**
 * Kleiner «?»-Knopf neben einem Feldlabel. Öffnet eine kurze Erklärung und, falls konfiguriert,
 * einen Link in die Benutzer-Doku. Für Hilfe, die nicht dauernd sichtbar sein muss; dauernde
 * Hinweise bleiben `field-help`.
 */
export function HelpPopover({ topic, children, docs }: HelpPopoverProps) {
  const t = useTranslations("common.help");
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const style = usePopoverPosition(open, anchorRef, "start", 6, { minWidth: 260, estimatedHeight: 180 });
  usePopoverDismiss(open, () => setOpen(false), [anchorRef, panelRef]);
  // Nicht-modaler Dialog: Fokus aufs Panel (Screenreader liest die Erklärung), Tab erreicht den
  // Doku-Link und führt danach hinter dem «?» weiter, Escape zurück auf das «?».
  const focus = usePopoverFocus({ open, panelRef, anchorRef, onClose: () => setOpen(false), mode: "dialog", initialFocus: "panel" });
  const panelId = useId();
  const href = useDocsUrl(docs?.page, docs?.anchor);

  return (
    <>
      <button
        ref={anchorRef}
        type="button"
        className="help-popover-trigger"
        aria-label={t("about", { topic })}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => setOpen((value) => !value)}
      >
        ?
      </button>
      {open && typeof document !== "undefined"
        ? createPortal(
            <div
              ref={panelRef}
              id={panelId}
              role="dialog"
              aria-label={t("about", { topic })}
              className="popover-panel help-popover-panel"
              style={style}
              tabIndex={-1}
              onKeyDown={focus.onKeyDown}
              onFocus={focus.onFocus}
            >
              <div className="help-popover-text">{children}</div>
              {href ? (
                <a className="help-popover-link" href={href} target="_blank" rel="noopener noreferrer">
                  {t("moreInDocs")}
                </a>
              ) : null}
            </div>,
            document.body
          )
        : null}
    </>
  );
}
