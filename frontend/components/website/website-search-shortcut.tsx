"use client";

import { useTranslations } from "next-intl";

import { useShortcutLabel } from "@/lib/search/shortcuts";

// Text «Suche» der Funktionsliste: das Kürzel der globalen Suche heisst auf Apple-Geräten ⌘K,
// sonst Strg+K/Ctrl+K - nie fest im Text (design/DESIGN.md Abschnitt 9).
export function WebsiteSearchShortcutText() {
  const t = useTranslations("website.more.items.search");
  const shortcut = useShortcutLabel();
  return <>{t("text", { shortcut: shortcut("K") })}</>;
}
