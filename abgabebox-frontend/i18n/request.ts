import path from "node:path";
import { cookies, headers } from "next/headers";
import { getRequestConfig } from "next-intl/server";

import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import { defaultLocale, isLocale, localeCookieName, type Locale } from "@/i18n/locale-config.generated";

// Oeffentliche, anonyme Upload-Seite: es gibt keine Benutzerpraeferenz zum Abgleichen (kein
// Login) - Prioritaet ist daher nur Cookie (gesetzt vom Language Selector, siehe
// components/language-select.tsx) > Browser-Sprache > Default. Namespace-Dateien werden wie im
// Hauptfrontend dynamisch aus messages/<locale>/*.json eingelesen (siehe dortiges
// i18n/request.ts fuer die ausfuehrliche Begruendung).
const MESSAGES_ROOT = path.join(process.cwd(), "messages");

function loadMessages(locale: Locale): Record<string, unknown> {
  // Namespace = Datei <namespace>.json oder Ordner <namespace>/<teil>.json (tief zusammengeführt)
  return loadCatalog(MESSAGES_ROOT, locale);
}

function resolveFromAcceptLanguage(header: string | null): Locale | null {
  if (!header) {
    return null;
  }
  const candidates = header
    .split(",")
    .map((part) => part.split(";")[0]?.trim().split("-")[0]?.toLowerCase())
    .filter((value): value is string => !!value);
  for (const candidate of candidates) {
    if (isLocale(candidate)) {
      return candidate;
    }
  }
  return null;
}

export default getRequestConfig(async () => {
  const cookieStore = await cookies();
  const cookieLocale = cookieStore.get(localeCookieName)?.value;

  let locale: Locale;
  if (isLocale(cookieLocale)) {
    locale = cookieLocale;
  } else {
    const headerList = await headers();
    locale = resolveFromAcceptLanguage(headerList.get("accept-language")) ?? defaultLocale;
  }

  return {
    locale,
    messages: loadMessages(locale),
  };
});
