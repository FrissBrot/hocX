"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { useToast } from "@/contexts/toast-context";

import {
  applySourceMark,
  clearSourceMark,
  markScope,
  peekSourceMark,
  restoreSourceMark,
  SOURCE_MARK_EVENT,
  type MarkResult,
  type SourceMark,
} from "@/lib/assistant/source-mark";

// Inhalte laden nach (Protokoll-Editor, Listen): so lange wird nach der Stelle gesucht
const POLL_MS = 200;
const QUOTE_WAIT_MS = 4_000;
const GIVE_UP_MS = 10_000;
// Nach dem Klick auf eine Quelle wechselt die Seite erst noch: so lange auf die Stelle der neuen Seite warten
const NAVIGATION_WAIT_MS = 5_000;
// Wird die Seite kurz nach dem Markieren neu eingehängt (Hydration, Wechsel der Ansicht), gilt die Stelle wieder
const REMOUNT_GRACE_MS = 5_000;
// Sichtbare Meldung nur einmal je Stelle (eine neu eingehängte Ebene markiert dieselbe Stelle nochmals)
let lastNoticeAt = 0;

/**
 * Markiert nach dem Klick auf eine Assistenten-Quelle die Fundstelle auf der Zielseite (1.19, siehe
 * `lib/assistant/source-mark.ts`). Design Nr. 117: sichtbare Meldung «Fundstelle markiert» mit
 * «Entfernen», bzw. «nicht sichtbar» mit Grund; dazu eine Statusmeldung für Screenreader.
 */
export function SourceMarkLayer() {
  const t = useTranslations("assistant");
  const showToast = useToast();
  const [status, setStatus] = useState<"" | "found" | "section" | "missing">("");
  const active = useRef<MarkResult | null>(null);
  const notify = useRef(showToast);
  notify.current = showToast;
  const tRef = useRef(t);
  tRef.current = t;

  useEffect(() => {
    if (!status || Date.now() - lastNoticeAt < REMOUNT_GRACE_MS) return;
    lastNoticeAt = Date.now();
    const tr = tRef.current;
    if (status === "missing") {
      notify.current(`${tr("sourceMark.missing")} ${tr("sourceMark.missingHint")}`, "info");
      return;
    }
    notify.current(tr(status === "found" ? "sourceMark.found" : "sourceMark.section"), "info", {
      action: { label: tr("sourceMark.remove"), onClick: () => { active.current?.clear(); active.current = null; } },
    });
  }, [status]);

  useEffect(() => {
    let timer: number | undefined;
    let started = 0;
    let waitForNavigation = false;
    // Zuletzt verbrauchte Stelle: wird die Ebene gleich wieder ausgehängt, kommt sie zurück (sonst wäre die
    // Markierung weg und die neu eingehängte Ebene fände nichts mehr)
    let consumed: { mark: SourceMark; at: number } | null = null;

    function run(fromEvent: boolean) {
      window.clearTimeout(timer);
      started = Date.now();
      waitForNavigation = fromEvent;
      tick();
    }

    function tick() {
      const mark = peekSourceMark(window.location.pathname);
      if (!mark) {
        // Ohne anstehende Stelle bleibt die Ebene untätig; nur nach dem Klick auf eine Quelle kurz auf die neue Seite
        // warten (der Klick legt die Stelle ab, bevor die Adresse wechselt)
        if (waitForNavigation && Date.now() - started < NAVIGATION_WAIT_MS) timer = window.setTimeout(tick, POLL_MS);
        return;
      }
      waitForNavigation = false;
      const waited = Date.now() - started;
      // Block/Traktandum zuerst; fehlt er (Smartphone-Ansicht ohne Block-Kennungen), die ganze Seite
      const exact = markScope(document, mark);
      const precise = Boolean((mark.block || mark.element) && exact);
      const scope = exact ?? (waited >= QUOTE_WAIT_MS ? markScope(document, { block: null, element: null }) : null);
      if (scope) {
        const result = applySourceMark(scope, mark.quote, { allowSection: precise && (waited >= QUOTE_WAIT_MS || !mark.quote), preciseScope: precise });
        if (result.found !== "none" || waited >= GIVE_UP_MS) {
          clearSourceMark();
          consumed = { mark, at: Date.now() };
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

    const onEvent = () => run(true);
    run(false);
    window.addEventListener(SOURCE_MARK_EVENT, onEvent);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener(SOURCE_MARK_EVENT, onEvent);
      active.current?.clear();
      active.current = null;
      if (consumed && Date.now() - consumed.at < REMOUNT_GRACE_MS) {
        restoreSourceMark(consumed.mark);
      }
    };
  }, []);

  return (
    <span className="visually-hidden" role="status" aria-live="polite">
      {status === "found" ? t("sourceMark.found") : status === "section" ? t("sourceMark.section") : status === "missing" ? t("sourceMark.missing") : ""}
    </span>
  );
}
