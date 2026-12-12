"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Popover } from "@/components/ui/popover";
import { useToast } from "@/contexts/toast-context";
import { requestSpotlight, type SpotlightRequest } from "@/lib/assistant/spotlight-store";
import { isHelpId } from "@/lib/help/help-map.generated";

const WAIT_MS = 4000;
const POLL_MS = 150;

/**
 * Hebt das Element mit `data-help-id` hervor und erklärt es in einem kleinen Hinweis (kein Overlay,
 * kein Klick: der Assistent führt nur). Fehlt das Element (z. B. ohne Recht oder noch nicht
 * geladen), bleibt nur die Seite offen und ein kurzer Hinweis erscheint.
 */
export function HelpSpotlight({ request }: { request: SpotlightRequest }) {
  const t = useTranslations("assistant.spotlight");
  const showToast = useToast();
  const anchorRef = useRef<HTMLElement | null>(null);
  const [found, setFound] = useState(false);

  useEffect(() => {
    if (!isHelpId(request.id)) {
      requestSpotlight(null);
      return;
    }
    let cancelled = false;
    const started = Date.now();
    let element: HTMLElement | null = null;
    const timer = window.setInterval(() => {
      if (cancelled) return;
      element = document.querySelector<HTMLElement>(`[data-help-id="${request.id}"]`);
      if (element && element.offsetParent !== null) {
        window.clearInterval(timer);
        anchorRef.current = element;
        element.scrollIntoView({ block: "center", behavior: "smooth" });
        element.classList.add("help-spotlight-target");
        setFound(true);
        return;
      }
      if (Date.now() - started > WAIT_MS) {
        window.clearInterval(timer);
        showToast(t("notFound"), "info");
        requestSpotlight(null);
      }
    }, POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      element?.classList.remove("help-spotlight-target");
    };
  }, [request.id, showToast, t]);

  function finish() {
    anchorRef.current?.classList.remove("help-spotlight-target");
    anchorRef.current?.focus({ preventScroll: true });
    requestSpotlight(null);
  }

  return (
    <Popover open={found} onOpenChange={(open) => { if (!open) finish(); }} anchorRef={anchorRef} role="dialog" label={request.title} className="help-spotlight-panel">
      <div className="help-spotlight-body">
        <strong>{request.title}</strong>
        <p className="muted">{request.hint}</p>
        <div className="help-spotlight-actions">
          <button type="button" className="button-primary" onClick={finish}>{t("done")}</button>
        </div>
      </div>
    </Popover>
  );
}
