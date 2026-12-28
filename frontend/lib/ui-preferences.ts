"use client";

// Persönliche UI-Einstellungen im Backend (1.14, /api/users/me/ui-preferences): kleine Bedienzustände,
// die einer Person auf jedem Gerät folgen. Nur Schlüssel, die das Backend kennt
// (services/ui_preference_service.py). Fehler sind nie ein Problem für die Bedienung: der Aufrufer
// behält seinen lokalen Wert (localStorage) als Sofortwert und Rückfall.

import { browserApiFetch } from "@/lib/api/client";

export type UiPreferenceKey = "document_studio.panels" | "close_check.muted" | "files.list_import_hint";

type Values = { values: Partial<Record<UiPreferenceKey, unknown>> };

let pending: Promise<Values> | null = null;

/** Alle eigenen Einstellungen (eine Anfrage je Seitenaufruf, mehrere Aufrufer teilen sie). */
export function loadUiPreferences(): Promise<Values> {
  if (!pending) {
    pending = browserApiFetch<Values>("/api/users/me/ui-preferences").catch((error) => {
      pending = null;
      throw error;
    });
  }
  return pending;
}

export async function loadUiPreference(key: UiPreferenceKey): Promise<unknown> {
  return (await loadUiPreferences()).values?.[key];
}

/** ``keepalive``: auch beim Verlassen der Seite noch senden (pagehide). */
export function saveUiPreference(key: UiPreferenceKey, value: unknown, options: { keepalive?: boolean } = {}): Promise<void> {
  pending = null;
  return browserApiFetch<Values>(`/api/users/me/ui-preferences/${key}`, {
    method: "PUT",
    body: JSON.stringify({ value }),
    keepalive: options.keepalive,
  }).then(() => undefined);
}
