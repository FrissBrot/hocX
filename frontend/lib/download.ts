"use client";

import { browserApiBaseUrl, detailCode, requestStepUp } from "@/lib/api/client";

/**
 * GET auf einen Endpunkt, der eine Datei liefert (z. B. ein PDF), und als Download speichern. Die
 * Antwort kommt mit dem Session-Cookie (credentials: include). Wirft bei einem Fehler die Meldung
 * des Backends (detail). Für Rechnungs-PDFs (F4): GET /api/finance/invoices/{id}/pdf bzw.
 * /api/me/invoices/{id}/pdf.
 */
export async function getAndDownload(path: string, fallbackFilename: string): Promise<void> {
  const res = await fetch(`${browserApiBaseUrl}${path}`, { method: "GET", credentials: "include" });
  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    try {
      const data = (await res.json()) as { detail?: unknown };
      if (typeof data.detail === "string") message = data.detail;
      else if (data.detail && typeof data.detail === "object" && typeof (data.detail as { message?: unknown }).message === "string") {
        message = (data.detail as { message: string }).message;
      }
    } catch {
      // keine JSON-Antwort
    }
    throw new Error(message);
  }
  const blob = await res.blob();
  const disposition = res.headers.get("content-disposition") ?? "";
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
  const plain = /filename="?([^";]+)"?/i.exec(disposition)?.[1];
  const filename = encoded ? decodeURIComponent(encoded) : plain ?? fallbackFilename;
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

/**
 * POST mit JSON-Body und Download der Antwort als Datei (Exporte mit Passwort im Body statt in der
 * URL). Wirft bei einem Fehler die Meldung des Backends (detail).
 */
export async function postAndDownload(path: string, body: unknown, fallbackFilename: string, retried = false): Promise<void> {
  const res = await fetch(`${browserApiBaseUrl}${path}`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (res.status === 403 && !retried) {
    // Exporte verlangen eine frische Anmeldung (Step-up, SEC-AUTH-010)
    const text = await res.clone().text();
    if (detailCode(text) === "step_up_required" && (await requestStepUp())) {
      return postAndDownload(path, body, fallbackFilename, true);
    }
  }
  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    try {
      const data = (await res.json()) as { detail?: unknown };
      if (typeof data.detail === "string") message = data.detail;
    } catch {
      // keine JSON-Antwort
    }
    throw new Error(message);
  }
  const blob = await res.blob();
  const disposition = res.headers.get("content-disposition") ?? "";
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
  const plain = /filename="?([^";]+)"?/i.exec(disposition)?.[1];
  const filename = encoded ? decodeURIComponent(encoded) : plain ?? fallbackFilename;
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}
