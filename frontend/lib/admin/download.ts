import { ApiError, browserApiBaseUrl } from "@/lib/api/client";

/** Datei-Download (GET) aus der Admin-API: Antwort als Blob, Dateiname aus Content-Disposition.
 * Für Exporte ohne Passkey-Bestätigung (CSV ohne Personendaten); mit Bestätigung: stepUpDownload. */
export async function adminDownload(path: string, fallbackName: string): Promise<void> {
  const response = await fetch(`${browserApiBaseUrl}${path}`, { credentials: "include" });
  if (!response.ok) {
    const text = await response.text();
    let message = `HTTP ${response.status}`; // i18n-ok: technischer Rückfall, Backend-Meldung hat Vorrang
    try {
      const detail = JSON.parse(text)?.detail;
      message = typeof detail === "string" ? detail : typeof detail?.message === "string" ? detail.message : message;
    } catch {
      // kein JSON: Statuscode genügt
    }
    throw new ApiError(message, response.status === 403 || response.status === 401 ? "auth" : "backend", response.status);
  }
  const blob = await response.blob();
  const match = /filename="?([^";]+)"?/i.exec(response.headers.get("content-disposition") ?? "");
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = match?.[1] ?? fallbackName;
  anchor.click();
  URL.revokeObjectURL(url);
}
