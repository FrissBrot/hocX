import { WEBSITE_CONTACT_FALLBACK } from "@/lib/contact";
import { cleanStatusPageUrl } from "@/lib/status-page-url";
import { websiteHref } from "@/lib/website/paths";
import { ROADMAP } from "@/lib/website/roadmap";

import { WebsiteBrand } from "./website-brand";
import { WebsiteSwissCross } from "./website-swiss-cross";

// Fusszeile aller Website-Seiten (Startseite, Neuigkeiten und Rechtstexte). Bewusst synchron: die
// Seite übergibt die Übersetzungsfunktion des Namespaces website.footer (CLAUDE.md, i18n Regel 3).
export { WEBSITE_CONTACT_FALLBACK };

type FooterT = (key: string, values?: { year: number }) => string;

/** Öffentliche Prüfseite für PDFs (DOCUMENT_VERIFY_BASE_URL, wie im Backend), nur einfache
 *  https-Adressen (gleiche Regel wie die Statusseite); null, wenn nicht gesetzt. */
export function websiteVerifyUrl(): string | null {
  return cleanStatusPageUrl(process.env.DOCUMENT_VERIFY_BASE_URL);
}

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
  const verifyUrl = websiteVerifyUrl();
  const statusUrl = cleanStatusPageUrl(process.env.HOCX_STATUS_PAGE_URL);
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
              {/* Roadmap erst nach Freigabe verlinken (website/content/roadmap.json «published») */}
              {ROADMAP.published ? <a href={websiteHref(base, "roadmap")}>{t("roadmap")}</a> : null}
              <a href={websiteHref(base, "nonprofit")}>{t("nonprofit")}</a>
              {docsUrl ? <a href={docsUrl}>{t("docs")}</a> : null}
            </div>
            <div className="ws-footer-column">
              <strong>{t("trust")}</strong>
              {verifyUrl ? <a href={verifyUrl}>{t("verify")}</a> : null}
              <a href={websiteHref(base, "privacy")}>{t("privacy")}</a>
              <a href={websiteHref(base, "terms")}>{t("terms")}</a>
              <a href={websiteHref(base, "subprocessors")}>{t("subprocessors")}</a>
              <a href={websiteHref(base, "security")}>{t("security")}</a>
              {statusUrl ? <a href={statusUrl}>{t("status")}</a> : null}
            </div>
            <div className="ws-footer-column">
              <strong>{t("contactTitle")}</strong>
              <a href={contact}>{t("contact")}</a>
              <a href={appLoginUrl}>{t("login")}</a>
            </div>
          </nav>
        </div>
        <div className="ws-footer-bottom ws-muted">
          <span>{t("copyright", { year: new Date().getFullYear() })}</span>
          <span className="ws-footer-origin">
            <WebsiteSwissCross />
            {t("origin")}
          </span>
        </div>
      </div>
    </footer>
  );
}
