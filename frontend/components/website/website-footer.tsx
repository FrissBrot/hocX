import { websiteHref } from "@/lib/website/paths";

import { WebsiteBrand } from "./website-brand";

// Fusszeile aller Website-Seiten (Startseite, Neuigkeiten und Rechtstexte). Bewusst synchron: die
// Seite übergibt die Übersetzungsfunktion des Namespaces website.footer (CLAUDE.md, i18n Regel 3).
export const WEBSITE_CONTACT_FALLBACK = "info@hocx.ch"; // i18n-ok: E-Mail-Adresse des Betreibers, kein UI-Text

type FooterT = (key: string, values?: { year: number }) => string;

/** Benutzer-Doku (TRAEFIK_DOCS_DOMAIN), null ohne Doku-Domain. */
export function websiteDocsUrl(): string | null {
  const domain = process.env.TRAEFIK_DOCS_DOMAIN?.trim();
  return domain ? `https://${domain}` : null;
}

export function WebsiteFooter({
  t,
  base,
  appLoginUrl,
  contactHref,
}: Readonly<{ t: FooterT; base: string; appLoginUrl: string; contactHref?: string | null }>) {
  const contact = contactHref ?? `mailto:${WEBSITE_CONTACT_FALLBACK}`;
  const docsUrl = websiteDocsUrl();
  return (
    <footer className="ws-footer">
      <div className="ws-container">
        <div className="ws-footer-main">
          <div className="ws-footer-brand">
            <WebsiteBrand base={base} small />
            <span className="ws-muted">{t("tagline")}</span>
          </div>
          <nav className="ws-footer-columns" aria-label={t("navLabel")}>
            <div className="ws-footer-column">
              <strong>{t("product")}</strong>
              <a href={websiteHref(base, "home", "produkt")}>{t("features")}</a>
              <a href={websiteHref(base, "home", "preise")}>{t("pricing")}</a>
              <a href={websiteHref(base, "changes")}>{t("news")}</a>
              {docsUrl ? <a href={docsUrl}>{t("docs")}</a> : null}
            </div>
            <div className="ws-footer-column">
              <strong>{t("trust")}</strong>
              <a href={websiteHref(base, "privacy")}>{t("privacy")}</a>
              <a href={websiteHref(base, "terms")}>{t("terms")}</a>
              <a href={websiteHref(base, "subprocessors")}>{t("subprocessors")}</a>
            </div>
            <div className="ws-footer-column">
              <strong>{t("contactTitle")}</strong>
              <a href={contact}>{t("contact")}</a>
              <a href={appLoginUrl}>{t("login")}</a>
            </div>
          </nav>
        </div>
        <div className="ws-footer-bottom ws-muted">{t("copyright", { year: new Date().getFullYear() })}</div>
      </div>
    </footer>
  );
}
