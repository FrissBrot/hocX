"use client";

import { useEffect, useRef } from "react";
import { useTranslations } from "next-intl";

import { useToast } from "@/contexts/toast-context";

import { isTabbable, TABBABLE_SELECTOR } from "@/lib/a11y/focus";
import { isAnchorKnown } from "@/lib/search/setting-entries";
import { requestSearchAnchor, splitAnchorHref, useAnchorRequest, type AnchorRequest } from "@/lib/search/anchor-request";

const WAIT_MS = 10000;
const POLL_MS = 120;
// Design Nr. 124: Hervorhebung verblasst nach 3 Sekunden (CSS-Animation search-anchor-fade)
const HIGHLIGHT_MS = 3400;
const HIGHLIGHT_CLASS = "search-anchor-highlight";
// Formulare sperren ihre Felder, bis die Daten geladen sind (z. B. Einstellungen › Organisation): ein
// gesperrtes Feld so lange abwarten, erst danach als «nur lesend» behandeln (Fokus auf die Feldzeile).
// Vorher sprang der Fokus auf die Feldzeile des noch gesperrten Felds und blieb dort (E2E global-search).
const DISABLED_GRACE_MS = 5000;

function disabledControl(element: HTMLElement): boolean {
  // :disabled gilt auch für Felder in einem gesperrten <fieldset>
  return element.matches(":disabled");
}

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function visible(element: HTMLElement): boolean {
  return element.getClientRects().length > 0 || /jsdom/i.test(navigator.userAgent);
}

function find(selector: string): HTMLElement | null {
  const all = Array.from(document.querySelectorAll<HTMLElement>(selector));
  const shown = all.find(visible);
  if (shown) return shown;
  // In zugeklappten <details> (Erscheinungsbild): die umgebenden Abschnitte aufklappen
  for (const element of all) {
    const closed: HTMLDetailsElement[] = [];
    for (let node = element.parentElement?.closest("details"); node; node = node.parentElement?.closest("details")) {
      if (!node.open) closed.push(node as HTMLDetailsElement);
    }
    const outermost = closed[closed.length - 1];
    if (outermost && visible(outermost.querySelector("summary") ?? outermost)) {
      closed.forEach((details) => { details.open = true; });
      if (visible(element)) return element;
    }
  }
  return null;
}

/** Knopf, der das Ziel sichtbar macht: eigener Öffner oder ein Reiter (Tabs: data-tab-id,
 * Datenschutz: data-tab) mit dieser Kennung. */
function openerSelector(opener: string): string {
  const value = CSS.escape(opener);
  return `[data-search-opener="${value}"], [role="tab"][data-tab-id="${value}"], [role="tab"][data-tab="${value}"]`;
}

/** Ziel des Fokus: das Element selbst, wenn per Tab erreichbar, sonst (ausser bei Abschnitten) das
 * erste erreichbare Bedienelement darin; ein Abschnitt oder ein gesperrtes Feld bekommt
 * tabindex=-1 und selbst den Fokus (Tab geht von dort aus weiter). */
function focusTarget(anchor: HTMLElement): HTMLElement {
  if (isTabbable(anchor as Element)) return anchor;
  if (anchor.tagName !== "SECTION") {
    const inner = Array.from(anchor.querySelectorAll(TABBABLE_SELECTOR)).find(isTabbable);
    if (inner) return inner;
  }
  // Gesperrtes Feld (nur lesend): die Feldzeile bekommt den Fokus, damit Screenreader sie vorlesen
  const target = anchor.matches("input, select, textarea, button") ? (anchor.closest<HTMLElement>("label, .field-stack") ?? anchor) : anchor;
  if (!target.hasAttribute("tabindex")) {
    // nur für diesen Sprung fokussierbar, danach wieder ohne tabindex (kein Fokus beim Klick in den Text)
    target.setAttribute("tabindex", "-1");
    target.addEventListener("blur", () => target.removeAttribute("tabindex"), { once: true });
  }
  return target;
}

/** Scrollt zum Ziel, setzt den Fokus und hebt es kurz hervor. Gibt die Aufräumfunktion zurück. */
export function revealAnchor(anchor: HTMLElement): () => void {
  if (anchor instanceof HTMLDetailsElement) anchor.open = true;
  const highlight = anchor.matches("input, select, textarea") ? (anchor.closest<HTMLElement>("label, .field-stack") ?? anchor) : anchor;
  anchor.scrollIntoView?.({ block: "center", behavior: prefersReducedMotion() ? "auto" : "smooth" });
  focusTarget(anchor).focus({ preventScroll: true });
  highlight.classList.add(HIGHLIGHT_CLASS);
  const timer = window.setTimeout(() => highlight.classList.remove(HIGHLIGHT_CLASS), HIGHLIGHT_MS);
  return () => {
    window.clearTimeout(timer);
    highlight.classList.remove(HIGHLIGHT_CLASS);
  };
}

/**
 * Führt Sprünge der globalen Suche zu einzelnen Einstellungen aus (lib/search/anchor-request.ts):
 * wartet, bis das Element `data-search-anchor` auf der Zielseite steht (Daten laden nach), öffnet
 * nötigenfalls den Dialog/Reiter über `data-search-opener`, scrollt hin, fokussiert und hebt hervor.
 * Ein Link mit Sprungmarke (#iban, auch neu geladen oder geteilt) wirkt genauso. Fehlt das Ziel
 * (ohne Recht, mobil anders aufgebaut), bleibt einfach die Seite offen.
 */
export function SearchAnchorTarget() {
  const request = useAnchorRequest();
  const t = useTranslations("search");
  const showToast = useToast();
  // Meldung «Feld gibt es nicht mehr» ohne die Abfrage bei jedem Rendern neu zu starten
  const notify = useRef(() => {});
  notify.current = () => showToast(t("anchorMissing"), "info");

  // Link mit Sprungmarke beim Öffnen der Seite (Neuladen, Lesezeichen)
  useEffect(() => {
    const { anchor } = splitAnchorHref(`${window.location.pathname}${window.location.hash}`);
    if (anchor && isAnchorKnown(anchor)) {
      requestSearchAnchor({ path: window.location.pathname, anchor, opener: isAnchorKnown(anchor)?.opener });
    }
  }, []);

  useEffect(() => {
    if (!request) return;
    const target: AnchorRequest = request;
    const started = Date.now();
    let opened = false;
    const timer = window.setInterval(() => {
      if (window.location.pathname !== target.path) {
        if (Date.now() - started > WAIT_MS) window.clearInterval(timer);
        return;
      }
      const anchor = find(`[data-search-anchor="${CSS.escape(target.anchor)}"]`);
      if (anchor && disabledControl(anchor) && Date.now() - started < DISABLED_GRACE_MS) return;
      if (anchor) {
        window.clearInterval(timer);
        requestSearchAnchor(null);
        revealAnchor(anchor);
        return;
      }
      if (target.opener && !opened) {
        const opener = find(openerSelector(target.opener));
        if (opener) {
          opened = true;
          opener.click();
        }
      }
      if (Date.now() - started > WAIT_MS) {
        window.clearInterval(timer);
        requestSearchAnchor(null);
        // Auf der Zielseite, aber das Feld fehlt (umgebaut, ohne Recht): ehrlich sagen statt still bleiben
        notify.current();
      }
    }, POLL_MS);
    // Die Hervorhebung endet über ihren eigenen Timer, auch wenn die Shell inzwischen neu montiert ist
    return () => window.clearInterval(timer);
  }, [request]);

  return null;
}
