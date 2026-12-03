"use client";

import { applyHtmlLang } from "@/components/ui/html-lang-sync";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { useRadioGroupKeys } from "@/components/ui/segmented-control";
import { useToast } from "@/contexts/toast-context";
import { locales, localeConfig, type Locale } from "@/i18n/locale-config.generated";
import { browserApiFetch } from "@/lib/api/client";

/** Name einer Sprache in der Sprache `inLocale` (Intl), sonst der Eigenname aus der Konfiguration. */
export function languageDisplayName(code: Locale, inLocale: string): string {
  try {
    return new Intl.DisplayNames([inLocale], { type: "language" }).of(code) ?? localeConfig[code].nativeLabel;
  } catch {
    return localeConfig[code].nativeLabel;
  }
}

/** Trifft eine Sprache die Suche? Code, Eigenname, Name in der UI-Sprache und auf Englisch. */
export function languageMatches(code: Locale, query: string, uiLocale: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  const haystack = [code, localeConfig[code].nativeLabel, languageDisplayName(code, uiLocale), languageDisplayName(code, "en")].join(" ").toLowerCase();
  return haystack.includes(needle);
}

type Props = {
  current: Locale;
  onClose: () => void;
  onSaved: () => void;
};

/**
 * «Sprache wählen» (Design «hocX Benutzerprofil»): Suche und Liste aller registrierten Sprachen
 * (i18n/locales.json, nie eine feste Liste). Die Wahl gilt erst mit «übernehmen»: gespeichert in
 * app_user.preferred_language (PATCH /api/users/me), das Backend setzt dabei den Sprach-Cookie.
 */
export function ProfileLanguageModal({ current, onClose, onSaved }: Props) {
  const t = useTranslations("settings.profilePage.language");
  const uiLocale = useLocale();
  const router = useRouter();
  const showToast = useToast();
  const [pick, setPick] = useState<Locale>(current);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const visible = locales.filter((code) => languageMatches(code, query, uiLocale));
  const itemProps = useRadioGroupKeys(visible.length, visible.indexOf(pick), (index) => setPick(visible[index]));

  async function apply() {
    if (pick === current) {
      onClose();
      return;
    }
    setBusy(true);
    try {
      await browserApiFetch("/api/users/me", { method: "PATCH", body: JSON.stringify({ preferred_language: pick }) });
      // Neu rendern mit der neuen Sprache (Cookie hocx_locale ist gesetzt), die Shell übernimmt die Sitzung
      applyHtmlLang(pick);
      router.refresh();
      onSaved();
    } catch {
      showToast(t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      title={t("title")}
      description={t("description")}
      onClose={onClose}
      footer={
        <div className="modal-footer-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>
            {t("cancel")}
          </button>
          <button type="button" className="button-primary" onClick={() => void apply()} disabled={busy}>
            {pick === current ? t("done") : t("apply", { language: localeConfig[pick].nativeLabel })}
          </button>
        </div>
      }
    >
      <div className="grid">
        <SearchInput value={query} onChange={setQuery} placeholder={t("search")} clearLabel={t("clearSearch")} />
        <div className="profile-language-heading field-label" id="profile-language-list">
          {query.trim() ? t("hits", { count: visible.length }) : t("all", { count: locales.length })}
        </div>
        {visible.length === 0 ? (
          <p className="muted">{t("empty")}</p>
        ) : (
          <div className="profile-language-list" role="radiogroup" aria-labelledby="profile-language-list">
            {visible.map((code, index) => {
              const selected = code === pick;
              const { ref, ...keys } = itemProps(index);
              return (
                <button
                  key={code}
                  ref={ref}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  className={selected ? "profile-language-option profile-language-option-selected" : "profile-language-option"}
                  onClick={() => setPick(code)}
                  {...keys}
                >
                  <span className="profile-row-mark" aria-hidden="true">{code.toUpperCase()}</span>
                  <span className="profile-row-text">
                    <strong lang={code}>{localeConfig[code].nativeLabel}</strong>
                    <span className="field-help">
                      {code === current ? t("currentSub", { name: languageDisplayName(code, uiLocale) }) : languageDisplayName(code, uiLocale)}
                    </span>
                  </span>
                  <Badge variant="success">{t("complete")}</Badge>
                </button>
              );
            })}
          </div>
        )}
        <p className="field-help">{t("formatNote")}</p>
      </div>
    </Modal>
  );
}
