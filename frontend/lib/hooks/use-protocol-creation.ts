"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";

/** Antwort von GET /api/protocols/preview: Namen nach dem Muster der Vorlage und (1.17) ein lesbares
 * Protokoll dieser Vorlage am selben Datum, falls es schon eines gibt. */
export type ProtocolPreviewNames = {
  protocol_number: string | null;
  title: string | null;
  existing_protocol_id?: string | null;
};

export type ProtocolPreviewState = "loading" | "ready" | "error";

export function useProtocolCreation(open: boolean, templateId: string, protocolDate: string) {
  const t = useTranslations("protocols.builder");
  const showToast = useToast();
  const [result, setResult] = useState<{ key: string; names?: ProtocolPreviewNames; error?: string } | null>(null);
  const key = `${templateId}:${protocolDate}`;
  const previewFailed = t("previewFailed");
  const saves = useRef<Promise<unknown>>(Promise.resolve());

  useEffect(() => {
    if (!open || !templateId || !protocolDate) return;
    const controller = new AbortController();
    setResult(null);
    const timer = setTimeout(() => {
      const query = new URLSearchParams({ template_id: templateId, protocol_date: protocolDate });
      void browserApiFetch<ProtocolPreviewNames>(`/api/protocols/preview?${query}`, { signal: controller.signal })
        .then((names) => { if (!controller.signal.aborted) setResult({ key, names }); })
        .catch((error) => {
          if (!controller.signal.aborted) setResult({ key, error: error instanceof Error ? error.message : previewFailed });
        });
    }, 150);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [open, templateId, protocolDate, key, previewFailed]);

  function rememberTemplate(id: string) {
    // Die Reihenfolge bleibt auch bei schnellem Wechsel der Auswahl erhalten.
    saves.current = saves.current.then(() => browserApiFetch("/api/protocols/template-preference", {
      method: "PUT", body: JSON.stringify({ template_id: id || null }),
    })).catch((error) => {
      showToast(error instanceof Error ? error.message : t("templateSaveFailed"), "error");
    });
  }

  const current = open && result?.key === key ? result : null;
  const previewState: ProtocolPreviewState = current?.names ? "ready" : current?.error ? "error" : "loading";
  return { preview: current?.names ?? null, previewState, previewMessage: current?.error ?? t("previewLoading"), rememberTemplate };
}
