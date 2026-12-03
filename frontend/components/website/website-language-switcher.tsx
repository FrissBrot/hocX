"use client";

import { applyHtmlLang } from "@/components/ui/html-lang-sync";
import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { isLocale, localeCookieName, localeConfig, locales } from "@/i18n/locale-config.generated";
import { Menu, MenuItem, menuButtonKeyDown, Popover } from "@/components/ui/popover";

import { WebsiteIcon } from "./website-icon";

const ONE_YEAR_SECONDS = 60 * 60 * 24 * 365;

// Sprachwahl der oeffentlichen Website: Besucher haben keine Session/Benutzerpraeferenz, deshalb
// wird direkt der Locale-Cookie gesetzt, den i18n/request.ts serverseitig auswertet (Stufe 2 der
// Prioritaet), und die Seite neu gerendert. Kompakt wie im Design («Globus DE»): Menüknopf mit
// Sprachkürzel, Menü mit den Sprachnamen (Tastatur: Enter/Leertaste/Pfeil öffnet, Pfeile wählen,
// Escape schliesst und gibt den Fokus zurück - Bausteinvertrag Popover/Menu).
export function WebsiteLanguageSwitcher() {
  const t = useTranslations("website.nav");
  const locale = useLocale();
  const router = useRouter();
  const anchorRef = useRef<HTMLButtonElement | null>(null);
  const [open, setOpen] = useState(false);
  const current = isLocale(locale) ? locale : locales[0];

  function choose(value: string) {
    setOpen(false);
    if (!isLocale(value) || value === locale) {
      return;
    }
    const secure = window.location.protocol === "https:" ? "; secure" : "";
    document.cookie = `${localeCookieName}=${value}; path=/; max-age=${ONE_YEAR_SECONDS}; samesite=lax${secure}`;
    applyHtmlLang(value);
    router.refresh();
  }

  return (
    <span className="ws-language">
      <button
        ref={anchorRef}
        type="button"
        className="ws-language-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("languageCurrent", { language: localeConfig[current].nativeLabel })}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={menuButtonKeyDown(open, setOpen)}
      >
        <WebsiteIcon name="lang" />
        <span aria-hidden="true">{current.toUpperCase()}</span>
      </button>
      <Popover open={open} onOpenChange={setOpen} anchorRef={anchorRef} align="end" label={t("language")} className="ws-language-menu">
        <Menu>
          {locales.map((code) => (
            <MenuItem key={code} selected={code === current} onSelect={() => choose(code)}>
              <span lang={code}>{localeConfig[code].nativeLabel}</span>
            </MenuItem>
          ))}
        </Menu>
      </Popover>
    </span>
  );
}
