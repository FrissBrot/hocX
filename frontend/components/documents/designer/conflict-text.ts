// Texte zum Speicherkonflikt (Studio P3): wer/wann aus dem 409-Detail. Reine Hilfsfunktionen, sie
// bekommen ``t`` (Namespace documentStudio) übergeben; genutzt von der Konfliktleiste (designer.tsx)
// und vom Dialog (conflict-dialog.tsx).

import type { useTranslations } from "next-intl";

import type { ConflictDetail } from "@/lib/documents/api";
import { formatDateTime } from "@/lib/utils/format";

type Translator = ReturnType<typeof useTranslations>;

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** «gerade eben», «vor 3 Minuten», «vor 2 Stunden», danach Datum und Uhrzeit. */
export function conflictAge(t: Translator, locale: string, updatedAt: string | null | undefined, now: number = Date.now()): string | null {
  if (!updatedAt) return null;
  const at = new Date(updatedAt).getTime();
  if (Number.isNaN(at)) return null;
  const age = Math.max(0, now - at);
  if (age < MINUTE) return t("conflictDialog.justNow");
  if (age < HOUR) return t("conflictDialog.minutesAgo", { count: Math.floor(age / MINUTE) });
  if (age < DAY) return t("conflictDialog.hoursAgo", { count: Math.floor(age / HOUR) });
  return t("conflictDialog.at", { date: formatDateTime(updatedAt, locale) });
}

/** Wer/wann als ein Satz; ohne Angaben nur der Hinweis, dass die eigenen Änderungen noch da sind. */
export function conflictWho(t: Translator, locale: string, detail: ConflictDetail | null): string {
  const age = conflictAge(t, locale, detail?.updated_at);
  const name = detail?.updated_by_name?.trim();
  if (name && age) return t("conflictDialog.byNameAt", { name, age });
  if (name) return t("conflictDialog.byName", { name });
  if (age) return t("conflictDialog.byAge", { age });
  return t("conflictDialog.unknown");
}

