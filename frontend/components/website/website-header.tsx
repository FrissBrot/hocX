import { WebsiteBrand } from "./website-brand";
import { WebsiteLanguageSwitcher } from "./website-language-switcher";

export type WebsiteHeaderLink = { href: string; label: string; current?: boolean };

// Kopfzeile der Startseite und der Neuigkeiten. Bewusst ohne eigene Übersetzungen: die Seite gibt
// fertige Texte und Links mit (Anker auf der Startseite, Seitenlinks anderswo).
export function WebsiteHeader({
  base,
  brandLabel,
  navLabel,
  links,
  loginHref,
  loginLabel,
  cta,
}: Readonly<{
  base: string;
  brandLabel: string;
  navLabel: string;
  links: WebsiteHeaderLink[];
  loginHref: string;
  loginLabel: string;
  cta: { href: string; label: string };
}>) {
  return (
    <header className="ws-header">
      <div className="ws-container ws-header-inner">
        <WebsiteBrand base={base} label={brandLabel} />
        <nav className="ws-nav" aria-label={navLabel}>
          {links.map((link) => (
            <a key={link.href} href={link.href} aria-current={link.current ? "page" : undefined}>
              {link.label}
            </a>
          ))}
        </nav>
        <div className="ws-header-actions">
          <WebsiteLanguageSwitcher />
          <a href={loginHref} className="ws-link-quiet">
            {loginLabel}
          </a>
          <a href={cta.href} className="ws-button ws-button-small">
            {cta.label}
          </a>
        </div>
      </div>
    </header>
  );
}
