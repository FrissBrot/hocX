import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";

import { AUTOMATION_ITEMS, WebsiteAutomation } from "@/components/website/website-automation";
import { WebsiteBeforeAfter } from "@/components/website/website-before-after";
import { WebsiteBoard } from "@/components/website/website-board";
import { CLAUDE_FEATURE, WebsiteClaude } from "@/components/website/website-claude";
import { WebsiteCustomers } from "@/components/website/website-customers";
import { WebsiteFooter, websiteVerifyUrl } from "@/components/website/website-footer";
import { WebsiteHeader } from "@/components/website/website-header";
import { WebsiteNewsList } from "@/components/website/website-news";
import { WebsitePlanComparison } from "@/components/website/website-plan-comparison";
import { WebsitePricing } from "@/components/website/website-pricing";
import { WebsiteSearchShortcutText } from "@/components/website/website-search-shortcut";
import { SUBMISSIONS_FEATURE, WebsiteSubmissions } from "@/components/website/website-submissions";
import { WebsiteTour } from "@/components/website/website-tour";
import { VERIFY_DOMAIN_FEATURE, WebsiteVerify } from "@/components/website/website-verify";
import { WebsiteYear } from "@/components/website/website-year";
import { locales } from "@/i18n/locale-config.generated";
import type { FeatureCode } from "@/lib/features.generated";
import { backendFetch } from "@/lib/api/client";
import { getMainAppUrl } from "@/lib/site-config";
import { toIntlLocale } from "@/lib/utils/format";
import { featureAvailability, languageSentence, TRIAL_DAYS, type FeatureAvailability } from "@/lib/website/facts";
import { websiteLegalFacts } from "@/lib/website/legal-facts";
import { websiteCustomerCount, websiteCustomers } from "@/lib/website/public-data";
import { TOUR_FEATURES, TOUR_TABS, type TourTab } from "@/lib/website/tour";
import { websiteBasePath, websiteHref } from "@/lib/website/paths";
import { featureVersionLabel, latestNews, localized, WEBSITE_RELEASES } from "@/lib/website/releases";
import type { PublicPlanComparison } from "@/types/api";

// Öffentliche Landing Page (Hauptdomain, siehe TRAEFIK_WEBSITE_DOMAIN in proxy.ts), Design «hocX
// Landing Page v2», seit 1.9.1 als Verkaufsseite für Vereine, Jugendorganisationen, Vorstände und
// Kommissionen (Nutzen vor Funktion, Alltagssprache ohne Werkzeugnamen; Analyse:
// audit-reports/plans/2026-11-30-website-marketing-analyse.md). Datenquellen:
// - Texte: messages/<locale>/website.json (Serverstandort, Kündigung und Preisänderung wörtlich aus
//   legal.json, eine Quelle mit den Rechtstexten; die Datensicherung in Alltagssprache, inhaltlich
//   wie legal.json privacy.recipients.backup, ohne Werkzeugnamen), Sprachen aus i18n/locales.json.
// - Link zur Prüfseite (Echtheitsprüfung): DOCUMENT_VERIFY_BASE_URL, nur wenn gesetzt.
// - Preise, Abos, Pakete und Funktionsvergleich: bei jedem Request aus dem Preiskatalog der DB
//   (GET /api/public/plan-comparison); «enthalten ab» je Bereich ebenfalls daraus.
// - Kunden: im Adminportal freigegebene Mandanten (GET /api/public/customers) und die abgerundete
//   Anzahl (GET /api/public/customers/count).
// - «Neu in hocX x.y» und Ankündigung: website/content/<x.y.0>.json (gehört zum Release,
//   lib/website/releases.ts).

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("website.meta");
  return { title: t("title"), description: t("description") };
}

const MORE_ITEMS: readonly { key: string; feature?: FeatureCode }[] = [
  { key: "events" },
  { key: "attendance" },
  { key: "finance", feature: "finance" },
  { key: "lists" },
  { key: "search" },
  { key: "roles", feature: "custom_roles" },
  { key: "mobile" },
  { key: "accessibility" },
  { key: "languages" },
  { key: "domain", feature: "custom_domain" },
  { key: "export" },
];
const AUDIENCES = ["boards", "youth", "committees", "companies"] as const;
const AUDIENCE_USES = ["use1", "use2", "use3"] as const;
const SECURITY_ITEMS = ["hosting", "backup", "photos", "viruses", "login", "noAds", "contracts", "export"] as const;
const FAQ_ITEMS = [
  "notTechnical",
  "word",
  "costs",
  "members",
  "handover",
  "children",
  "verify",
  "data",
  "accounts",
  "mobile",
  "claude",
  "languages",
  "trial",
  "termination",
  "prices",
] as const;
const OUTLINE = ["agendaWelcome", "agendaAttendance", "agendaFinances", "agendaAnniversary", "agendaTodos", "agendaEvents", "agendaMisc"] as const;
const TRANSACTIONS = ["tx1", "tx2", "tx3"] as const;
const NEWS_LIMIT = 5;

export default async function WebsitePage() {
  const t = await getTranslations("website");
  const legalFacts = await websiteLegalFacts();
  const locale = await getLocale();
  const [comparison, customers, customerCount] = await Promise.all([
    backendFetch<PublicPlanComparison>("/api/public/plan-comparison").then((result) => result ?? { plans: [], features: [] }),
    websiteCustomers().then((result) => result ?? []),
    websiteCustomerCount(),
  ]);
  const plans = comparison.plans;
  const base = await websiteBasePath();
  const appUrl = getMainAppUrl() ?? "";
  const appLoginUrl = `${appUrl}/login`;
  const contactEmail = process.env.WEBSITE_CONTACT_EMAIL?.trim() || null;
  const contactHref = contactEmail ? `mailto:${contactEmail}` : null;
  const strong = (chunks: React.ReactNode) => <strong>{chunks}</strong>;
  const days = TRIAL_DAYS;
  const languages = languageSentence(locales, toIntlLocale(locale));
  const latest = WEBSITE_RELEASES[0] ?? null;
  const latestLabel = latest ? featureVersionLabel(latest.version) : null;
  const news = latestNews(WEBSITE_RELEASES, NEWS_LIMIT);
  const availability = (feature: string): FeatureAvailability => featureAvailability(feature, comparison);
  const tourAvailability = Object.fromEntries(
    TOUR_TABS.filter((tab) => TOUR_FEATURES[tab]).map((tab) => [tab, availability(TOUR_FEATURES[tab] as string)])
  ) as Partial<Record<TourTab, FeatureAvailability>>;
  // Funktionen, die laut Katalog gar nicht buchbar sind, verspricht die Seite nicht
  const moreItems = MORE_ITEMS.map((item) => ({ ...item, available: item.feature ? availability(item.feature) : ({ kind: "all" } as const) })).filter(
    (item) => item.available.kind !== "unavailable"
  );
  const automationAvailability = Object.fromEntries(
    AUTOMATION_ITEMS.filter((item) => item.feature).map((item) => [item.key, availability(item.feature as string)])
  ) as Record<string, FeatureAvailability>;
  const submissionsAvailability = availability(SUBMISSIONS_FEATURE);
  const verifyUrl = websiteVerifyUrl();

  const navLinks = [
    { href: "#produkt", label: t("nav.product") },
    { href: "#echtheit", label: t("nav.verify") },
    { href: "#fuer-wen", label: t("nav.audiences") },
    { href: "#sicherheit", label: t("nav.security") },
    { href: "#preise", label: t("nav.pricing") },
    ...(latestLabel ? [{ href: "#neu", label: t("nav.news", { version: latestLabel }) }] : []),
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
            {latest && latestLabel ? (
              <a href="#neu" className="ws-announce">
                <span className="ws-chip ws-chip-solid">{latestLabel}</span>
                <span>{localized(latest.title, locale)}</span>
                <span aria-hidden="true">→</span>
              </a>
            ) : null}
            <h1 className="ws-display">
              {t("hero.titleLead")} <em>{t("hero.titleEmphasis")}</em>
            </h1>
            <p className="ws-lead ws-hero-lead">{t("hero.lead")}</p>
            <div className="ws-actions">
              <a href="#preise" className="ws-button">
                {t("hero.ctaPrimary", { days })}
              </a>
              <a href="#produkt" className="ws-button ws-button-outline">
                {t("hero.ctaSecondary")}
              </a>
            </div>
            <ul className="ws-hero-bullets" aria-label={t("hero.bulletsLabel")}>
              {[t("hero.bulletNoCard"), languages, t("hero.bulletEurope")].map((text) => (
                <li key={text}>
                  <span className="ws-check" aria-hidden="true">
                    ✓
                  </span>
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
            <div className="ws-toast">
              <span className="ws-toast-icon">!</span>{/* i18n-ok: Symbol im Mockup */}
              <span className="ws-small">
                <strong>{t("mock.conflictTitle")}</strong>
                <br />
                <span className="ws-muted">{t("mock.conflictText")}</span>
              </span>
            </div>
          </div>
        </section>

        <WebsiteCustomers customers={customers} organizationsAtLeast={customerCount?.organizations_at_least ?? null} />

        <section id="vorher-nachher" className="ws-container ws-section">
          <div className="ws-section-intro-split">
            <div className="ws-ui-stack">
              <div className="ws-eyebrow">{t("beforeAfter.eyebrow")}</div>
              <h2 className="ws-h2">{t("beforeAfter.title")}</h2>
            </div>
            <p className="ws-lead">{t("beforeAfter.lead")}</p>
          </div>
          <WebsiteBeforeAfter />
        </section>

        <section id="ablauf" className="ws-container ws-section">
          <div className="ws-section-intro-split">
            <h2 className="ws-h2">{t("steps.title")}</h2>
            <p className="ws-lead">{t("steps.lead")}</p>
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

        <section id="produkt" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("tour.eyebrow")}</div>
            <h2 className="ws-h2">{t("tour.title")}</h2>
          </div>
          <WebsiteTour availability={tourAvailability} />
        </section>

        <section id="pendenzen" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("board.eyebrow")}</div>
            <h2 className="ws-h2">{t("board.title")}</h2>
          </div>
          <WebsiteBoard />
        </section>

        <section id="automatisch" className="ws-container ws-section">
          <div className="ws-section-intro-split">
            <div className="ws-ui-stack">
              <div className="ws-eyebrow">{t("automation.eyebrow")}</div>
              <h2 className="ws-h2">{t("automation.title")}</h2>
            </div>
            <p className="ws-lead">{t("automation.lead")}</p>
          </div>
          <WebsiteAutomation availability={automationAvailability} />
        </section>

        <section id="jahr" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("year.eyebrow")}</div>
            <h2 className="ws-h2">{t("year.title")}</h2>
            <p className="ws-lead">{t("year.lead")}</p>
          </div>
          <WebsiteYear />
        </section>

        {submissionsAvailability.kind !== "unavailable" ? (
          <section id="abgabebox" className="ws-container ws-section">
            <div className="ws-section-intro">
              <div className="ws-eyebrow">{t("submissions.eyebrow")}</div>
              <h2 className="ws-h2">{t("submissions.title")}</h2>
            </div>
            <WebsiteSubmissions availability={submissionsAvailability} />
          </section>
        ) : null}

        <section id="echtheit" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("verify.eyebrow")}</div>
            <h2 className="ws-h2">{t("verify.title")}</h2>
          </div>
          <WebsiteVerify verifyUrl={verifyUrl} domainAvailability={availability(VERIFY_DOMAIN_FEATURE)} />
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
                <ul className="ws-audience-uses">
                  {AUDIENCE_USES.map((use) => (
                    <li key={use}>
                      <span className="ws-check" aria-hidden="true">
                        ✓
                      </span>
                      <span>{t(`audiences.items.${key}.${use}`)}</span>
                    </li>
                  ))}
                </ul>
                <span className="ws-small">
                  <span className="ws-muted">{t("audiences.typical")} </span>
                  {t(`audiences.items.${key}.example`)}
                </span>
              </article>
            ))}
          </div>
        </section>

        <section className="ws-container ws-section">
          <div className="ws-section-intro-split">
            <h2 className="ws-h2">{t("more.title")}</h2>
            <p className="ws-lead">{t("more.lead")}</p>
          </div>
          <ul className="ws-more-grid">
            {moreItems.map((item) => (
              <li key={item.key} className="ws-more-item">
                <strong>{t(`more.items.${item.key}.title`)}</strong>
                <span className="ws-muted">
                  {item.key === "search" ? (
                    <WebsiteSearchShortcutText />
                  ) : item.key === "languages" ? (
                    t("more.items.languages.text", { languages })
                  ) : (
                    t(`more.items.${item.key}.text`)
                  )}
                </span>
                {item.available.kind === "plan" ? <span className="ws-chip ws-chip-info">{t("tour.availableFrom", { plan: item.available.plan })}</span> : null}
                {item.available.kind === "addon" ? <span className="ws-chip ws-chip-info">{t("tour.addon")}</span> : null}
              </li>
            ))}
          </ul>
        </section>

        <section id="claude" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("claude.eyebrow")}</div>
            <h2 className="ws-h2">{t("claude.title")}</h2>
          </div>
          <WebsiteClaude availability={availability(CLAUDE_FEATURE)} />
        </section>

        {latest && latestLabel && news.length > 0 ? (
          <section id="neu" className="ws-container ws-section">
            <div className="ws-card ws-news">
              <div className="ws-news-intro">
                <div className="ws-eyebrow">{t("news.eyebrow", { version: latestLabel })}</div>
                <h2 className="ws-h3 ws-news-title">{t("news.title")}</h2>
                <p className="ws-muted">{t("news.lead")}</p>
                <a href={websiteHref(base, "changes")} className="ws-text-link">
                  {t("news.all")}
                </a>
              </div>
              <WebsiteNewsList entries={news} locale={locale} versionLabel={(version) => t("news.version", { version })} listLabel={t("news.listLabel")} />
            </div>
          </section>
        ) : null}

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
                </div>
              </div>
              <ul className="ws-security-grid">
                {SECURITY_ITEMS.map((key) => (
                  <li key={key} className="ws-security-item">
                    <strong>{t(`security.items.${key}.title`)}</strong>
                    <span>
                      {key === "hosting" ? legalFacts.hosting : t(`security.items.${key}.text`)}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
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
        </section>

        {plans.length > 0 ? (
          <section id="vergleich" className="ws-container ws-section ws-compare-section">
            <div className="ws-section-intro">
              <div className="ws-eyebrow">{t("comparison.eyebrow")}</div>
              <h2 className="ws-h2">{t("comparison.title")}</h2>
              <p className="ws-lead">{t("comparison.lead")}</p>
            </div>
            <WebsitePlanComparison plans={plans} features={comparison.features} />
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
                    : key === "languages"
                      ? t("faq.items.languages.a", { languages })
                      : key === "termination" || key === "prices"
                        ? legalFacts[key]
                        : t(`faq.items.${key}.a`, { days })}
                  {key === "termination" || key === "prices" ? (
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
