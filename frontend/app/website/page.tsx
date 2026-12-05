import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";

import { WebsiteCustomers } from "@/components/website/website-customers";
import { CASH_FEATURE, CLAUDE_FEATURE, WebsiteEveryday } from "@/components/website/website-everyday";
import { WebsiteFooter, websiteVerifyUrl } from "@/components/website/website-footer";
import { WebsiteHeader } from "@/components/website/website-header";
import { WebsiteIcon, type WebsiteIconName } from "@/components/website/website-icon";
import { WebsiteSwissCross } from "@/components/website/website-swiss-cross";
import { WebsitePlanComparison } from "@/components/website/website-plan-comparison";
import { WebsitePricing } from "@/components/website/website-pricing";
import { WebsiteTour } from "@/components/website/website-tour";
import { WebsiteFacts, WebsiteWhy } from "@/components/website/website-why";
import { localeConfig, locales } from "@/i18n/locale-config.generated";
import { backendFetch } from "@/lib/api/client";
import { getMainAppUrl } from "@/lib/site-config";
import { toIntlLocale } from "@/lib/utils/format";
import { featureAvailability, languageSentence, TRIAL_DAYS, type FeatureAvailability } from "@/lib/website/facts";
import { websiteLegalFacts } from "@/lib/website/legal-facts";
import { websiteCustomerCount, websiteCustomers } from "@/lib/website/public-data";
import { websiteBasePath, websiteHref } from "@/lib/website/paths";
import { tourFeatureCodes } from "@/lib/website/tour";
import type { PublicPlanComparison } from "@/types/api";

// Öffentliche Landing Page (Hauptdomain, siehe TRAEFIK_WEBSITE_DOMAIN in proxy.ts), Design «hocX
// Landing Page v3» (seit 1.11): Hero → Kundenleiste → Fakten → Ablauf → Warum hocX → Preise →
// Produkt-Tour → Im Alltag → Weitere Funktionen → Für wen → Engagement (hocX Nonprofit) → Sicherheit → Vergleich → Fragen.
// Positionierung für Geschäftskunden (KMU, Geschäftsleitungen, Verbände): Beispieldaten im Hero und in
// den Mockups sind fiktive Geschäftsbeispiele; Förderangebot und Jugend-Themen (Lager, eCamp, Bussen,
// Kinderfotos) stehen auf «hocX Nonprofit» (/nonprofit), die Funktionen selbst bleiben unverändert.
// Die Kundenleiste «Im Einsatz bei» bleibt auf Wunsch des Betreibers (im Mockup entfallen).
// Datenquellen:
// - Texte: messages/<locale>/website.json; in den Fragen Hosting, Kündigung und Preisänderung
//   wörtlich aus legal.json (lib/website/legal-facts.ts). Die Kurzform «Schweizer Anbieter, Server
//   (und Backups) in der EU» in Hero, Faktenleiste und Sicherheit steht in website.json und muss zu
//   legal.json privacy.recipients passen - bei einem Standortwechsel beide anpassen.
//   Sprachen aus i18n/locales.json.
// - Link zur Prüfseite (Echtheitsprüfung): DOCUMENT_VERIFY_BASE_URL, nur wenn gesetzt.
// - Preise, Abos, Pakete und Funktionsvergleich: bei jedem Request aus dem Preiskatalog der DB
//   (GET /api/public/plan-comparison); «enthalten ab» je Bereich ebenfalls daraus, nicht buchbare
//   Funktionen verspricht die Seite nicht.
// - Kunden: im Adminportal freigegebene Mandanten (GET /api/public/customers) und die abgerundete
//   Anzahl (GET /api/public/customers/count).
// Neuigkeiten je Version stehen nur auf /changes (website/content, Fusszeile «Neuigkeiten»), nicht im Hero.

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("website.meta");
  // Testdauer aus lib/website/facts.ts (keine Zahl in website.json); Open Graph mit denselben Texten
  const description = t("description", { days: TRIAL_DAYS });
  return { title: t("title"), description, openGraph: { type: "website", title: t("title"), description } };
}

// «Und vieles mehr, in jedem Abo»: nur Grundfunktionen ohne Abo-Bindung (CLAUDE.md, Abo-Features)
const MORE_ITEMS: readonly { key: string; icon: WebsiteIconName }[] = [
  { key: "events", icon: "cal" },
  { key: "attendance", icon: "users" },
  { key: "lists", icon: "list" },
  { key: "search", icon: "search" },
  { key: "roles", icon: "key" },
  { key: "mobile", icon: "phone" },
  { key: "languages", icon: "lang" },
  { key: "export", icon: "download" },
];
// Reihenfolge nach Zielgruppe: Unternehmen zuerst, nicht gewinnorientierte Organisationen («youth», Schlüssel
// historisch) zuletzt mit Link auf /nonprofit
const AUDIENCES = ["companies", "boards", "committees", "youth"] as const;
const SECURITY_ITEMS = ["provider", "backup", "login", "roles", "viruses", "noAds"] as const;
// Nach Kaufrelevanz: Einrichtung, Import, Microsoft 365, Benutzerlimit, Test, Preise, Daten, Rechte,
// AVV, Kündigung, Handy, Claude. Kinderfotos stehen auf hocX Nonprofit.
const FAQ_ITEMS = ["notTechnical", "word", "m365", "members", "accounts", "trial", "prices", "data", "rights", "avv", "termination", "mobile", "claude"] as const;
const OUTLINE = ["agendaWelcome", "agendaAttendance", "agendaFinances", "agendaAnniversary", "agendaTodos", "agendaEvents", "agendaMisc"] as const;
const OUTLINE_EDITORS = {
  agendaFinances: { initials: "AM", className: "ws-avatar-1" }, // i18n-ok: Initialen im Mockup
  agendaAnniversary: { initials: "LK", className: "ws-avatar-2" }, // i18n-ok: Initialen im Mockup
} as const;
const TRANSACTIONS = ["tx1", "tx2", "tx3"] as const;

export default async function WebsitePage() {
  const t = await getTranslations("website");
  const legalFacts = await websiteLegalFacts();
  const locale = await getLocale();
  const [comparison, customers, customerCount] = await Promise.all([
    backendFetch<PublicPlanComparison>("/api/public/plan-comparison").then((result) => result ?? { plans: [], features: [] }),
    websiteCustomers().then((result) => result ?? []),
    websiteCustomerCount(),
  ]);
  // hocX Nonprofit: Nonprofit-Abos (Katalogkennzeichnung) stehen getrennt auf /nonprofit, hier nur
  // die kommerziellen Abos; Vergleich und «enthalten ab» rechnen ebenfalls nur mit diesen.
  const nonprofitPlanCount = comparison.plans.filter((plan) => plan.nonprofit_only).length;
  const plans = comparison.plans.filter((plan) => !plan.nonprofit_only);
  const commercial: PublicPlanComparison = {
    ...comparison,
    plans,
    // Funktionen, die nur in einem Nonprofit-Abo stecken, gehören nicht in diesen Vergleich
    features: comparison.features.filter(
      (feature) => feature.standalone_price_monthly_rp !== null || plans.some((plan) => plan.features.some((own) => own.code === feature.code)),
    ),
  };
  const base = await websiteBasePath();
  const appUrl = getMainAppUrl() ?? "";
  const appLoginUrl = `${appUrl}/login`;
  const contactEmail = process.env.WEBSITE_CONTACT_EMAIL?.trim() || null;
  const contactHref = contactEmail ? `mailto:${contactEmail}` : null;
  const strong = (chunks: React.ReactNode) => <strong>{chunks}</strong>;
  const days = TRIAL_DAYS;
  const languages = languageSentence(locales, toIntlLocale(locale));
  // Wie im Design: die Sprachen in ihrer eigenen Schreibweise (Deutsch, English, Français …)
  const nativeLanguages = locales.map((code) => localeConfig[code].nativeLabel).join(", ");
  const availability = (feature: string): FeatureAvailability => featureAvailability(feature, commercial);
  const tourAvailability = Object.fromEntries(tourFeatureCodes().map((code) => [code, availability(code)]));
  const claudeAvailability = availability(CLAUDE_FEATURE);
  const verifyUrl = websiteVerifyUrl();

  const navLinks = [
    { href: "#produkt", label: t("nav.product") },
    { href: "#mehr", label: t("nav.features") },
    { href: "#fuer-wen", label: t("nav.audiences") },
    { href: "#sicherheit", label: t("nav.security") },
    { href: "#preise", label: t("nav.pricing") },
  ];

  return (
    <div className="ws-page" id="top">
      <WebsiteHeader
        base={base}
        brandLabel={t("brand.home")}
        navLabel={t("nav.label")}
        links={navLinks}
        loginHref={appLoginUrl}
        loginLabel={t("nav.login")}
        cta={{ href: "#preise", label: t("nav.tryFree", { days }) }}
      />

      <main>
        <section className="ws-container ws-hero">
          <div className="ws-hero-copy">
            <p className="ws-eyebrow ws-hero-eyebrow">
              <WebsiteSwissCross />
              {t("hero.eyebrow")}
            </p>
            <h1 className="ws-display">
              {t("hero.titleLead")} <em>{t("hero.titleEmphasis")}</em>
            </h1>
            <p className="ws-lead ws-hero-lead">{t("hero.lead")}</p>
            <div className="ws-actions">
              <a href="#preise" className="ws-button">
                {t("hero.ctaPrimary", { days })}
              </a>
              {/* Demo nur mit Kontaktadresse (WEBSITE_CONTACT_EMAIL), sonst die Produktvorstellung */}
              {contactHref ? (
                <a href={contactHref} className="ws-button ws-button-outline">
                  {t("hero.ctaDemo")}
                </a>
              ) : (
                <a href="#produkt" className="ws-button ws-button-outline">
                  {t("hero.ctaSecondary")}
                </a>
              )}
            </div>
            <ul className="ws-hero-bullets" aria-label={t("hero.bulletsLabel")}>
              {[t("hero.bulletNoCard"), t("hero.bulletProvider"), t("hero.bulletServer")].map((text) => (
                <li key={text}>
                  <WebsiteIcon name="check" className="ws-hero-check" />
                  {text}
                </li>
              ))}
            </ul>
          </div>

          <div className="ws-hero-visual" aria-hidden="true">
            <div className="ws-ui ws-editor">
              <div className="ws-ui-bar">
                <span className="ws-dot" />
                <span className="ws-dot" />
                <span className="ws-dot" />
                <span className="ws-mono ws-muted">{t("mock.url")}</span>
              </div>
              <div className="ws-editor-head">
                <div className="ws-ui-stack">
                  <strong>{t("mock.title")}</strong>
                  <span className="ws-muted ws-small">{t("mock.meta")}</span>
                </div>
                <div className="ws-ui-row ws-editor-steps">
                  <span className="ws-chip ws-chip-mute">✓ {t("mock.stepPlanned")}</span>
                  <span className="ws-chip ws-chip-mute">✓ {t("mock.stepPrepared")}</span>
                  <span className="ws-chip ws-chip-info">
                    <span className="ws-dot ws-dot-live" />
                    {t("mock.stepRunning")}
                  </span>
                  <span className="ws-chip ws-chip-outline">{t("mock.stepClose")}</span>
                </div>
                <div className="ws-avatars">
                  <span className="ws-avatar ws-avatar-1">AM</span>{/* i18n-ok: Initialen im Mockup */}
                  <span className="ws-avatar ws-avatar-2">LK</span>{/* i18n-ok: Initialen im Mockup */}
                  <span className="ws-avatar ws-avatar-3">RB</span>{/* i18n-ok: Initialen im Mockup */}
                </div>
              </div>
              <div className="ws-editor-body">
                <div className="ws-editor-outline">
                  <span className="ws-eyebrow-small">{t("mock.outline")}</span>
                  {OUTLINE.map((key, index) => (
                    <span key={key} className={key === "agendaFinances" ? "ws-outline-item ws-outline-item-active" : "ws-outline-item"}>
                      {t("mock.agendaItem", { number: index + 1, title: t(`mock.${key}`) })}
                      {key in OUTLINE_EDITORS ? (
                        <span className={`ws-avatar ws-avatar-mini ${OUTLINE_EDITORS[key as keyof typeof OUTLINE_EDITORS].className}`}>
                          {OUTLINE_EDITORS[key as keyof typeof OUTLINE_EDITORS].initials}
                        </span>
                      ) : null}
                    </span>
                  ))}
                  <span className="ws-muted ws-small ws-ui-row">
                    <span className="ws-dot ws-dot-ok" />
                    {t("mock.saved")}
                  </span>
                </div>
                <div className="ws-editor-main">
                  <div className="ws-ui-stack">
                    <strong className="ws-serif ws-ui-title">{t("mock.agendaItem", { number: 3, title: t("mock.agendaFinances") })}</strong>
                    <span className="ws-muted ws-small">{t("mock.lastChanged")}</span>
                  </div>
                  <div className="ws-stats">
                    <div className="ws-stat">
                      <div className="ws-muted ws-small">{t("mock.balanceLabel")}</div>
                      <div className="ws-stat-value">{t("mock.balanceValue")}</div>
                    </div>
                    <div className="ws-stat">
                      <div className="ws-muted ws-small">{t("mock.deltaLabel")}</div>
                      <div className="ws-stat-value ws-positive">{t("mock.deltaValue")}</div>
                    </div>
                  </div>
                  <div className="ws-mini-table">
                    <div className="ws-mini-row ws-mini-head">
                      <span>{t("mock.colDate")}</span>
                      <span>{t("mock.colDescription")}</span>
                      <span className="ws-align-end">{t("mock.colAmount")}</span>
                    </div>
                    {TRANSACTIONS.map((key) => (
                      <div key={key} className="ws-mini-row">
                        <span className="ws-muted">{t(`mock.${key}Date`)}</span>
                        <span>{t(`mock.${key}Text`)}</span>
                        <strong className="ws-align-end">{t(`mock.${key}Amount`)}</strong>
                      </div>
                    ))}
                  </div>
                  <p className="ws-ui-text">
                    {t.rich("mock.note", { strong })}
                    <span className="ws-caret" />
                  </p>
                  <div className="ws-ui-row ws-decision">
                    <span className="ws-chip ws-chip-info">{t("mock.decision")}</span>
                    <span className="ws-small">{t("mock.decisionText")}</span>
                  </div>
                </div>
                <div className="ws-editor-side">
                  <div className="ws-ui-stack">
                    <span className="ws-eyebrow-small">{t("mock.attendance")}</span>
                    <div className="ws-ui-row">
                      <span className="ws-chip ws-chip-ok">{t("mock.present", { count: 6 })}</span>
                      <span className="ws-chip ws-chip-warn">{t("mock.excused", { count: 1 })}</span>
                    </div>
                  </div>
                  <div className="ws-ui-stack">
                    <span className="ws-eyebrow-small">{t("mock.newTodos")}</span>
                    {(["todo1", "todo2"] as const).map((key) => (
                      <div key={key} className="ws-side-card">
                        <div className="ws-small ws-strong">{t(`mock.${key}Title`)}</div>
                        <div className="ws-muted ws-small">{t(`mock.${key}Meta`)}</div>
                      </div>
                    ))}
                  </div>
                  <div className="ws-ui-stack">
                    <span className="ws-eyebrow-small">{t("mock.nextEvents")}</span>
                    <div className="ws-ui-row">
                      <span className="ws-date-badge">
                        <span>{t("mock.eventMonth")}</span>
                        <strong>{t("mock.eventDay")}</strong>
                      </span>
                      <span className="ws-small">
                        {t("mock.eventTitle")}
                        <br />
                        <span className="ws-muted">{t("mock.eventPlace")}</span>
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            </div>
            <p className="ws-mock-caption">{t("hero.mockLabel")}</p>
          </div>
        </section>

        <WebsiteCustomers customers={customers} organizationsAtLeast={customerCount?.organizations_at_least ?? null} />

        <WebsiteFacts days={days} languageCount={locales.length} languageNames={nativeLanguages} />

        <section id="ablauf" className="ws-container ws-section">
          <div className="ws-section-intro">
            <h2 className="ws-h2">{t("steps.title")}</h2>
          </div>
          <div className="ws-steps">
            <article className="ws-card ws-step">
              <span className="ws-num">{t("steps.step1Label")}</span>
              <h3 className="ws-h3">{t("steps.step1Title")}</h3>
              <p className="ws-muted">{t("steps.step1Text")}</p>
              <div className="ws-step-visual" aria-hidden="true">
                <div className="ws-ui-row ws-ui-row-between">
                  <strong className="ws-small">{t("steps.step1Template")}</strong>
                  <span className="ws-chip ws-chip-mute">{t("steps.step1Blocks")}</span>
                </div>
                <div className="ws-ui-row ws-ui-row-between">
                  <span className="ws-small">{t("steps.step1Todos")}</span>
                  <span className="ws-chip ws-chip-warn">{t("steps.step1TodosValue")}</span>
                </div>
                <div className="ws-ui-row ws-ui-row-between">
                  <span className="ws-small">{t("steps.step1Events")}</span>
                  <span className="ws-chip ws-chip-info">3</span>{/* i18n-ok: Zahl im Mockup */}
                </div>
                <div className="ws-ui-row ws-ui-row-between">
                  <span className="ws-small">{t("steps.step1Balance")}</span>
                  <span className="ws-mono ws-small">{t("mock.balanceValue")}</span>
                </div>
              </div>
            </article>
            <article className="ws-card ws-step ws-step-highlight">
              <span className="ws-num">{t("steps.step2Label")}</span>
              <h3 className="ws-h3">{t("steps.step2Title")}</h3>
              <p>{t("steps.step2Text")}</p>
              <div className="ws-step-visual" aria-hidden="true">
                {(["step2Live1", "step2Live2", "step2Live3"] as const).map((key, index) => (
                  <div key={key} className="ws-ui-row">
                    <span className={`ws-avatar ws-avatar-${index + 1}`}>{["AM", "LK", "RB"][index]}</span>{/* i18n-ok: Initialen im Mockup */}
                    <span className="ws-small">{t.rich(`steps.${key}`, { strong })}</span>
                  </div>
                ))}
              </div>
            </article>
            <article className="ws-card ws-step">
              <span className="ws-num">{t("steps.step3Label")}</span>
              <h3 className="ws-h3">{t("steps.step3Title")}</h3>
              <p className="ws-muted">{t("steps.step3Text")}</p>
              <div className="ws-step-visual ws-step-pdf" aria-hidden="true">
                <div className="ws-mini-paper">
                  <span className="ws-paper-accent" />
                  <span className="ws-serif ws-small">{t("steps.step3Cover")}</span>
                  <span className="ws-paper-rule" />
                  <span className="ws-muted ws-small">{t("steps.step3Org")}</span>
                </div>
                <div className="ws-ui-stack">
                  <span className="ws-ui-row ws-small">
                    <span className="ws-chip ws-chip-ok">{t("steps.step3Pdf")}</span>
                    {t("steps.step3Pages")}
                  </span>
                  <span className="ws-ui-row ws-small">
                    <span className="ws-chip ws-chip-info">{t("steps.step3Todos")}</span>
                    {t("steps.step3Sent")}
                  </span>
                  <span className="ws-muted ws-small">{t("steps.step3Version")}</span>
                </div>
              </div>
            </article>
          </div>
        </section>

        <section id="warum" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("why.eyebrow")}</div>
            <h2 className="ws-h2">{t("why.title")}</h2>
          </div>
          <WebsiteWhy />
        </section>

        <section id="preise" className="ws-container ws-section">
          <WebsitePricing
            plans={plans}
            contactEmail={contactEmail}
            appLoginUrl={appLoginUrl}
            trialDays={days}
            heading={
              <div className="ws-pricing-intro">
                <div className="ws-eyebrow">{t("pricing.eyebrow")}</div>
                <h2 className="ws-h2">{t("pricing.title")}</h2>
                <p className="ws-pricing-note">{t("pricing.note", { days })}</p>
              </div>
            }
          />
          {plans.length > 0 ? (
            <p className="ws-pricing-foot ws-muted">
              <span>{t("pricing.loginsOnly")} </span>
              {comparison.storage_packages_available ? <span>{t("pricing.storagePackages")} </span> : null}
              <a href="#vergleich" className="ws-text-link">
                {t("pricing.compareLink")}
              </a>
            </p>
          ) : null}
          {nonprofitPlanCount > 0 ? (
            <div className="ws-card ws-engagement-teaser">
              <div className="ws-ui-stack">
                <div className="ws-eyebrow">{t("nonprofitTeaser.eyebrow")}</div>
                <h3 className="ws-h3">{t("nonprofitTeaser.title")}</h3>
                <p className="ws-muted">{t("nonprofitTeaser.text")}</p>
              </div>
              <a href={websiteHref(base, "nonprofit", "abos")} className="ws-button ws-button-outline">
                {t("nonprofitTeaser.cta")}
              </a>
            </div>
          ) : null}
        </section>

        <section id="produkt" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("tour.eyebrow")}</div>
            <h2 className="ws-h2">{t("tour.title")}</h2>
          </div>
          <WebsiteTour availability={tourAvailability} verifyUrl={verifyUrl} />
        </section>

        <section id="mehr" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("everyday.eyebrow")}</div>
            <h2 className="ws-h2">{t("everyday.title")}</h2>
          </div>
          <WebsiteEveryday cash={availability(CASH_FEATURE)} claude={claudeAvailability} />
        </section>

        <section className="ws-container ws-section" aria-labelledby="ws-more-title">
          <h2 id="ws-more-title" className="ws-h2">
            {t("more.title")}
          </h2>
          <ul className="ws-more-grid">
            {MORE_ITEMS.map((item) => (
              <li key={item.key} className="ws-card ws-more-item">
                <span className="ws-icon-tile ws-icon-tile-soft">
                  <WebsiteIcon name={item.icon} />
                </span>
                <span className="ws-ui-stack ws-more-text">
                  <strong>{t(`more.items.${item.key}.title`)}</strong>
                  <span className="ws-muted">{item.key === "languages" ? languages : t(`more.items.${item.key}.text`)}</span>
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section id="fuer-wen" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("audiences.eyebrow")}</div>
            <h2 className="ws-h2">{t("audiences.title")}</h2>
          </div>
          <div className="ws-audiences">
            {AUDIENCES.map((key, index) => (
              <article key={key} className="ws-audience">
                <span className="ws-num">{String(index + 1).padStart(2, "0")}</span>
                <h3 className="ws-h3">{t(`audiences.items.${key}.title`)}</h3>
                <p className="ws-muted">{t(`audiences.items.${key}.text`)}</p>
                {key === "youth" ? (
                  <a href={websiteHref(base, "nonprofit")} className="ws-text-link">
                    {t("audiences.youthLink")} →
                  </a>
                ) : null}
              </article>
            ))}
          </div>
        </section>

        <section id="engagement" className="ws-container ws-section" aria-labelledby="ws-engagement-title">
          <div className="ws-card ws-engagement-teaser">
            <div className="ws-ui-stack">
              <div className="ws-eyebrow">{t("engagementTeaser.eyebrow")}</div>
              <h2 id="ws-engagement-title" className="ws-h2">
                {t("engagementTeaser.title")}
              </h2>
              <p className="ws-muted">{t("engagementTeaser.text")}</p>
            </div>
            <a href={websiteHref(base, "nonprofit")} className="ws-button ws-button-outline">
              {t("engagementTeaser.link")}
            </a>
          </div>
        </section>

        <section id="sicherheit" className="ws-section">
          <div className="ws-security">
            <div className="ws-container ws-security-inner">
              <div className="ws-security-copy">
                <div className="ws-eyebrow">{t("security.eyebrow")}</div>
                <h2 className="ws-h2">{t("security.title")}</h2>
                <p>{t("security.text")}</p>
                <div className="ws-actions">
                  <a href={websiteHref(base, "privacy")} className="ws-text-link">
                    {t("security.privacy")}
                  </a>
                  <a href={websiteHref(base, "subprocessors")} className="ws-text-link">
                    {t("security.subprocessors")}
                  </a>
                  <a href={websiteHref(base, "security")} className="ws-text-link">
                    {t("security.more")}
                  </a>
                </div>
              </div>
              <ul className="ws-security-grid">
                {SECURITY_ITEMS.map((key) => (
                  <li key={key} className="ws-security-item">
                    <strong>{t(`security.items.${key}.title`)}</strong>
                    <span>{t(`security.items.${key}.text`)}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </section>

        {plans.length > 0 ? (
          <section id="vergleich" className="ws-container ws-section ws-compare-section">
            <div className="ws-section-intro">
              <div className="ws-eyebrow">{t("comparison.eyebrow")}</div>
              <h2 className="ws-h2">{t("comparison.title")}</h2>
              <p className="ws-lead">{t("comparison.lead")}</p>
            </div>
            <WebsitePlanComparison plans={plans} features={commercial.features} />
          </section>
        ) : null}

        <section className="ws-container ws-section ws-faq-section">
          <div className="ws-faq-intro">
            <div className="ws-eyebrow">{t("faq.eyebrow")}</div>
            <h2 className="ws-h2">{t("faq.title")}</h2>
            <p className="ws-muted">{t("faq.lead")}</p>
            {contactEmail ? (
              <a href={contactHref ?? undefined} className="ws-text-link">
                {contactEmail}
              </a>
            ) : null}
          </div>
          <div className="ws-faq">
            {FAQ_ITEMS.map((key, index) => (
              <details key={key} className="ws-faq-item" open={index === 0}>
                <summary className="ws-faq-question">
                  {t(`faq.items.${key}.q`, { days })}
                  <span className="ws-faq-icon" aria-hidden="true">
                    +
                  </span>
                </summary>
                <p className="ws-muted ws-faq-answer">
                  {key === "data"
                    ? t("faq.items.data.a", { hosting: legalFacts.hosting })
                    : key === "trial"
                      ? `${t("faq.trialSetup")} ${legalFacts.trial}`.trim()
                      : key === "termination" || key === "prices"
                        ? legalFacts[key]
                        : t(`faq.items.${key}.a`, { days })}
                  {key === "termination" || key === "prices" || key === "trial" ? (
                    <>
                      {" "}
                      <a href={websiteHref(base, "terms")} className="ws-text-link">
                        {t("faq.termsLink")}
                      </a>
                    </>
                  ) : null}
                </p>
              </details>
            ))}
          </div>
        </section>

        <section className="ws-container ws-section ws-final">
          <div className="ws-final-card">
            <h2 className="ws-display ws-display-final">
              {t("cta.titleLead")} <em>{t("cta.titleEmphasis")}</em>
            </h2>
            <div className="ws-final-side">
              <p className="ws-muted">{t("cta.text", { days })}</p>
              <div className="ws-actions">
                <a href="#preise" className="ws-button">
                  {t("cta.start", { days })}
                </a>
                {contactHref ? (
                  <a href={contactHref} className="ws-button ws-button-outline">
                    {t("cta.demo")}
                  </a>
                ) : null}
              </div>
            </div>
          </div>
        </section>
      </main>

      <WebsiteFooter t={(key, values) => t(`footer.${key}`, values)} base={base} appLoginUrl={appLoginUrl} contactHref={contactHref} />
    </div>
  );
}
