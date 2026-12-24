"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import {
  applySourceMark,
  clearSourceMark,
  markScope,
  peekSourceMark,
  SOURCE_MARK_EVENT,
  type MarkResult,
} from "@/lib/assistant/source-mark";

// Inhalte laden nach (Protokoll-Editor, Listen): so lange wird nach der Stelle gesucht
const POLL_MS = 200;
const QUOTE_WAIT_MS = 4_000;
const GIVE_UP_MS = 10_000;

/**
 * Markiert nach dem Klick auf eine Assistenten-Quelle die Fundstelle auf der Zielseite (1.19, siehe
 * `lib/assistant/source-mark.ts`). Unsichtbar bis auf eine Statusmeldung für Screenreader.
 */
export function SourceMarkLayer() {
  const t = useTranslations("assistant");
  const [status, setStatus] = useState<"" | "found" | "section" | "missing">("");
  const active = useRef<MarkResult | null>(null);

  useEffect(() => {
    let timer: number | undefined;
    let started = 0;

    function run() {
      window.clearTimeout(timer);
      started = Date.now();
      tick();
    }

    function tick() {
      const mark = peekSourceMark(window.location.pathname);
      if (!mark) {
        // Die Seite wechselt noch (Klick auf eine Quelle einer anderen Seite) - kurz weiter warten
        if (Date.now() - started < 1_500) timer = window.setTimeout(tick, POLL_MS);
        return;
      }
      const waited = Date.now() - started;
      // Block/Traktandum zuerst; fehlt er (Smartphone-Ansicht ohne Block-Kennungen), die ganze Seite
      const exact = markScope(document, mark);
      const precise = Boolean((mark.block || mark.element) && exact);
      const scope = exact ?? (waited >= QUOTE_WAIT_MS ? markScope(document, { block: null, element: null }) : null);
      if (scope) {
        const result = applySourceMark(scope, mark.quote, { allowSection: precise && (waited >= QUOTE_WAIT_MS || !mark.quote), preciseScope: precise });
        if (result.found !== "none" || waited >= GIVE_UP_MS) {
          clearSourceMark();
          active.current?.clear();
          active.current = result;
          setStatus(result.found === "quote" || result.found === "field" ? "found" : result.found === "section" ? "section" : "missing");
          return;
        }
      } else if (waited >= GIVE_UP_MS) {
        clearSourceMark();
        setStatus("missing");
        return;
      }
      timer = window.setTimeout(tick, POLL_MS);
    }

    run();
    window.addEventListener(SOURCE_MARK_EVENT, run);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener(SOURCE_MARK_EVENT, run);
      active.current?.clear();
      active.current = null;
    };
  }, []);

  return (
    <span className="visually-hidden" role="status" aria-live="polite">
      {status === "found" ? t("sourceMark.found") : status === "section" ? t("sourceMark.section") : status === "missing" ? t("sourceMark.missing") : ""}
    </span>
  );
}
