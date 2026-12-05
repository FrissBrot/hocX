import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { WEBSITE_CONTACT_FALLBACK, WebsiteFooter } from "@/components/website/website-footer";
import { WebsiteHeader } from "@/components/website/website-header";
import { WebsiteIcon, type WebsiteIconName } from "@/components/website/website-icon";
import type { FeatureCode } from "@/lib/features.generated";
import { backendFetch } from "@/lib/api/client";
import { getMainAppUrl } from "@/lib/site-config";
import { featureAvailability, TRIAL_DAYS, type FeatureAvailability } from "@/lib/website/facts";
import { websiteBasePath, websiteHref } from "@/lib/website/paths";
import type { PublicPlanComparison } from "@/types/api";

// «hocX Nonprofit», öffentlich unter https://<website-domain>/nonprofit (proxy.ts schreibt auf
// /website/nonprofit um, ohne Sitzungsprüfung): Förderangebot für nicht gewinnorientierte
// Organisationen mit gesellschaftlichem Nutzen, unabhängig von Grösse und Tätigkeitsbereich (das Alter
// der Mitglieder wird bewusst nicht betont). Allgemeine Funktionen und Beispiele zuerst, danach ein
// eigener Abschnitt für Jugendorganisationen (Jubla, Pfadi, Cevi …: Lager, eCamp, Bussen, Schutz von
// Kinderfotos).
// Bewusst ohne Preise, Tarife oder Konditionen: Anspruch, Nachweis, Umfang und Ablauf legt der
// Betreiber noch fest (nonprofit.ctaNote). Buchbare Funktionen erscheinen wie auf der Startseite nur,
// wenn sie laut Preiskatalog (GET /api/public/plan-comparison) buchbar sind, mit «enthalten ab».

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("website.nonprofit.meta");
  // Vorschau beim Teilen (Open Graph) mit denselben Texten wie Titel und Beschreibung
  return { title: t("title"), description: t("description"), openGraph: { type: "website", title: t("title"), description: t("description") } };
}

type Item = { key: string; icon: WebsiteIconName; feature?: FeatureCode };

const AREAS: readonly { key: string; icon: WebsiteIconName }[] = [
  { key: "youth", icon: "tent" },
  { key: "social", icon: "heart" },
  { key: "sport", icon: "pulse" },
  { key: "culture", icon: "music" },
  { key: "nature", icon: "leaf" },
  { key: "neighbourhood", icon: "users" },
];

const FEATURES: readonly Item[] = [
  { key: "meetings", icon: "doc" },
  { key: "members", icon: "list" },
  { key: "events", icon: "cal" },
  { key: "todos", icon: "todo" },
  { key: "submissions", icon: "download", feature: "abgabebox" },
  { key: "cash", icon: "cash", feature: "finance" },
];

const EXAMPLES = ["sport", "culture", "social"] as const;

const YOUTH: readonly Item[] = [
  { key: "meetings", icon: "doc" },
  { key: "camps", icon: "tent" },
  { key: "photos", icon: "photo" },
  { key: "fines", icon: "cash", feature: "finance" },
];

export default async function WebsiteNonprofitPage() {
  const t = await getTranslations("website");
  const base = await websiteBasePath();
  const appLoginUrl = `${getMainAppUrl() ?? ""}/login`;
  const contactEmail = process.env.WEBSITE_CONTACT_EMAIL?.trim() || null;
  const requestHref = `mailto:${contactEmail ?? WEBSITE_CONTACT_FALLBACK}?subject=${encodeURIComponent(t("nonprofit.mailSubject"))}`;
  const comparison = (await backendFetch<PublicPlanComparison>("/api/public/plan-comparison")) ?? { plans: [], features: [] };
  const availability = (feature: FeatureCode): FeatureAvailability => featureAvailability(feature, comparison);
  const home = (anchor: string) => websiteHref(base, "home", anchor);
  const bookable = (items: readonly Item[]) =>
    items.map((item) => ({ ...item, available: item.feature ? availability(item.feature) : null })).filter((item) => item.available?.kind !== "unavailable");

  const chip = (available: FeatureAvailability | null) =>
    available?.kind === "plan" ? (
      <span className="ws-chip ws-chip-info">{t("nonprofit.availableFrom", { plan: available.plan })}</span>
    ) : available?.kind === "addon" ? (
      <span className="ws-chip ws-chip-info">{t("nonprofit.addon")}</span>
    ) : null;

  const finesText = availability("todo_fines").kind === "unavailable" ? t("nonprofit.youth.items.fines.textAttendance") : t("nonprofit.youth.items.fines.text");
  const photoSharing = availability("photo_sharing").kind !== "unavailable";
  const youthText = (key: string) =>
    key === "fines"
      ? finesText
      : key === "photos" && photoSharing
        ? `${t("nonprofit.youth.items.photos.text")} ${t("nonprofit.youth.items.photosShare")}`
        : t(`nonprofit.youth.items.${key}.text`);

  return (
    <div className="ws-page" id="top">
      <WebsiteHeader
        base={base}
        brandLabel={t("brand.home")}
        navLabel={t("nav.label")}
        links={[
          { href: home("produkt"), label: t("nav.product") },
          { href: home("mehr"), label: t("nav.features") },
          { href: home("fuer-wen"), label: t("nav.audiences") },
          { href: home("sicherheit"), label: t("nav.security") },
          { href: home("preise"), label: t("nav.pricing") },
        ]}
        loginHref={appLoginUrl}
        loginLabel={t("nav.login")}
        cta={{ href: home("preise"), label: t("nav.tryFree", { days: TRIAL_DAYS }) }}
      />
      <main>
        <section className="ws-container ws-section ws-engagement-hero">
          <div className="ws-eyebrow">{t("nonprofit.eyebrow")}</div>
          <h1 className="ws-display">
            {t("nonprofit.titleLead")} <em>{t("nonprofit.titleEmphasis")}</em>
          </h1>
          <p className="ws-lead">{t("nonprofit.p1")}</p>
          <p className="ws-lead">{t("nonprofit.p2")}</p>
          <ul className="ws-nonprofit-areas" aria-label={t("nonprofit.areasLabel")}>
            {AREAS.map((area) => (
              <li key={area.key}>
                <WebsiteIcon name={area.icon} className="ws-nonprofit-area-icon" />
                {t(`nonprofit.areas.${area.key}`)}
              </li>
            ))}
          </ul>
          <div className="ws-actions">
            <a href={requestHref} className="ws-button">
              {t("nonprofit.cta")}
            </a>
          </div>
          <p className="ws-muted ws-engagement-note">{t("nonprofit.ctaNote")}</p>
          <p className="ws-muted ws-engagement-note">{t("nonprofit.origin")}</p>
        </section>

        <section className="ws-container ws-section" aria-labelledby="ws-nonprofit-features">
          <h2 id="ws-nonprofit-features" className="ws-h2">
            {t("nonprofit.featuresTitle")}
          </h2>
          <ul className="ws-more-grid ws-engagement-grid">
            {bookable(FEATURES).map((item) => (
              <li key={item.key} className="ws-card ws-more-item">
                <span className="ws-icon-tile ws-icon-tile-soft">
                  <WebsiteIcon name={item.icon} />
                </span>
                <span className="ws-ui-stack ws-more-text">
                  <strong>{t(`nonprofit.features.${item.key}.title`)}</strong>
                  <span className="ws-muted">{t(`nonprofit.features.${item.key}.text`)}</span>
                  {chip(item.available)}
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section className="ws-container ws-section" aria-labelledby="ws-nonprofit-examples">
          <div className="ws-section-intro">
            <h2 id="ws-nonprofit-examples" className="ws-h2">
              {t("nonprofit.examplesTitle")}
            </h2>
          </div>
          <div className="ws-audiences">
            {EXAMPLES.map((key, index) => (
              <article key={key} className="ws-audience">
                <span className="ws-num">{String(index + 1).padStart(2, "0")}</span>
                <h3 className="ws-h3">{t(`nonprofit.examples.${key}.title`)}</h3>
                <p className="ws-muted">{t(`nonprofit.examples.${key}.text`)}</p>
              </article>
            ))}
          </div>
        </section>

        <section id="jugend" className="ws-container ws-section" aria-labelledby="ws-nonprofit-youth">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{t("nonprofit.youth.eyebrow")}</div>
            <h2 id="ws-nonprofit-youth" className="ws-h2">
              {t("nonprofit.youth.title")}
            </h2>
            <p className="ws-lead">{t("nonprofit.youth.text")}</p>
          </div>
          <ul className="ws-more-grid ws-engagement-grid">
            {bookable(YOUTH).map((item) => (
              <li key={item.key} className="ws-card ws-more-item">
                <span className="ws-icon-tile ws-icon-tile-soft">
                  <WebsiteIcon name={item.icon} />
                </span>
                <span className="ws-ui-stack ws-more-text">
                  <strong>{t(`nonprofit.youth.items.${item.key}.title`)}</strong>
                  <span className="ws-muted">{youthText(item.key)}</span>
                  {chip(item.available)}
                </span>
              </li>
            ))}
          </ul>
          <p className="ws-muted ws-engagement-note">{t("nonprofit.youth.names")}</p>
        </section>

        <section className="ws-section" aria-labelledby="ws-nonprofit-privacy">
          <div className="ws-security">
            <div className="ws-container ws-security-inner">
              <div className="ws-security-copy">
                <div className="ws-eyebrow">{t("nonprofit.privacy.eyebrow")}</div>
                <h2 id="ws-nonprofit-privacy" className="ws-h2">
                  {t("nonprofit.privacy.title")}
                </h2>
                <p>{t("nonprofit.privacy.text")}</p>
                <div className="ws-actions">
                  <a href={websiteHref(base, "privacy")} className="ws-text-link">
                    {t("security.privacy")}
                  </a>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section className="ws-container ws-section">
          <p>
            <a href={websiteHref(base, "home")} className="ws-text-link">
              {t("nonprofit.back")}
            </a>
          </p>
        </section>
      </main>
      <WebsiteFooter
        t={(key, values) => t(`footer.${key}`, values)}
        base={base}
        appLoginUrl={appLoginUrl}
        contactHref={contactEmail ? `mailto:${contactEmail}` : null}
      />
    </div>
  );
}
