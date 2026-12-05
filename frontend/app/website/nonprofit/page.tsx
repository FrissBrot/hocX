import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";

import { WebsiteFooter } from "@/components/website/website-footer";
import { WebsiteHeader } from "@/components/website/website-header";
import { WebsiteIcon, type WebsiteIconName } from "@/components/website/website-icon";
import { formatPlanPrice, planFeatureLines } from "@/components/website/website-plan-features";
import type { FeatureCode } from "@/lib/features.generated";
import { backendFetch } from "@/lib/api/client";
import { getMainAppUrl } from "@/lib/site-config";
import { featureAvailability, TRIAL_DAYS, type FeatureAvailability } from "@/lib/website/facts";
import { websiteBasePath, websiteHref } from "@/lib/website/paths";
import type { PublicPlan, PublicPlanComparison } from "@/types/api";

// Öffentliche Seite «hocX Nonprofit» (https://<website-domain>/nonprofit), Design «hocX Nonprofit
// Seite» (Artboard 25011f564452, Kopie unter audit-reports/plans/design-landing-nonprofit-2026-12-04).
// - Abos: nur Pläne mit Katalogkennzeichnung nonprofit_only (GET /api/public/plan-comparison) -
//   Preise, Intervalle, Benutzer, Speicher und Module live aus dem Preiskatalog, keine Zahl im Code.
//   Die Kennzeichnung ist keine Buchungsberechtigung: buchbar erst nach Prüfung (nonprofit_service).
// - Ablauf (Nutzer-Entscheid 3.12.2026): regulär starten, danach in den Einstellungen unter
//   Abo & Nutzung › Nonprofit beantragen; zugelassene Organisationen kommen über denselben Link zur
//   Abo-Auswahl. «Enthalten in …» je Funktion bezieht sich auf die Nonprofit-Abos.
// - Texte: messages/<locale>/website.json, Abschnitt «nonprofit». Gestaltung, Bereiche und Abschnitt
//   Jugendorganisationen nach PR 249 (1.13.1): Funktionen, die laut Katalog in keinem Nonprofit-Abo
//   buchbar sind, entfallen; Bussen/Fotos-Teilen beschreiben nur, was buchbar ist.

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("website.nonprofit.meta");
  // Vorschau beim Teilen (Open Graph) mit denselben Texten wie Titel und Beschreibung
  return { title: t("title"), description: t("description"), openGraph: { type: "website", title: t("title"), description: t("description") } };
}

const AREAS: readonly { key: string; icon: WebsiteIconName }[] = [
  { key: "youth", icon: "tent" },
  { key: "social", icon: "heart" },
  { key: "sport", icon: "pulse" },
  { key: "culture", icon: "music" },
  { key: "nature", icon: "leaf" },
  { key: "neighbourhood", icon: "users" },
];
const CRITERIA_NONPROFIT = ["purpose", "noDistribution", "volunteers", "income"] as const;
const CRITERIA_AREAS = ["youth", "sport", "culture", "social", "health", "nature", "education", "neighbourhood", "humanitarian"] as const;
const CRITERIA_EXCLUDED = ["companies", "associations", "public", "paidManagement", "politics"] as const;
const STEPS = ["start", "apply", "review"] as const;
// Funktionen mit Feature-Code: «Enthalten in …» kommt aus den Nonprofit-Abos des Katalogs
type Item = { key: string; icon: WebsiteIconName; feature?: FeatureCode };
const USES: readonly Item[] = [
  { key: "meetings", icon: "doc" },
  { key: "members", icon: "list" },
  { key: "events", icon: "cal" },
  { key: "todos", icon: "todo" },
  { key: "abgabebox", icon: "download", feature: "abgabebox" },
  { key: "cash", icon: "cash", feature: "finance" },
];
const EXAMPLES = ["sport", "culture", "projects"] as const;
const YOUTH: readonly Item[] = [
  { key: "meetings", icon: "doc" },
  { key: "camps", icon: "tent" },
  { key: "photos", icon: "photo" },
  { key: "fines", icon: "cash", feature: "finance" },
];
const FAQ_ITEMS = ["taxExempt", "js", "group", "statusChange", "children", "booking", "renewal"] as const;

function AvailabilityChip({ available, label, addon }: { available: FeatureAvailability; label: (plan: string) => string; addon: string }) {
  if (available.kind === "plan") return <span className="ws-chip ws-chip-info">{label(available.plan)}</span>;
  if (available.kind === "addon") return <span className="ws-chip ws-chip-info">{addon}</span>;
  return null;
}

type Translate = (key: string, values?: Record<string, string>) => string;

/** Jahrespreis zuerst (wie im Design), Monatspreis als Hinweis - beides aus dem Katalog. */
function planPriceLines(plan: PublicPlan, locale: string, tPricing: Translate, tNp: Translate) {
  if (plan.price_yearly_rp !== null) {
    return {
      amount: formatPlanPrice(plan.price_yearly_rp, locale),
      unit: tPricing("perYear"),
      note: plan.price_monthly_rp !== null ? tNp("plans.orMonthly", { price: formatPlanPrice(plan.price_monthly_rp, locale) }) : null,
    };
  }
  if (plan.price_monthly_rp !== null) return { amount: formatPlanPrice(plan.price_monthly_rp, locale), unit: tPricing("perMonth"), note: null };
  return { amount: tPricing("onRequest"), unit: null, note: null };
}

export default async function WebsiteNonprofitPage() {
  const t = await getTranslations("website");
  const tNp = await getTranslations("website.nonprofit");
  const tPricing = await getTranslations("website.pricing");
  const locale = await getLocale();
  const base = await websiteBasePath();
  const comparison = (await backendFetch<PublicPlanComparison>("/api/public/plan-comparison")) ?? { plans: [], features: [] };
  const nonprofitPlans = comparison.plans.filter((plan) => plan.nonprofit_only);
  const commercialPlans = comparison.plans.filter((plan) => !plan.nonprofit_only);
  const appUrl = getMainAppUrl() ?? "";
  const appLoginUrl = `${appUrl}/login`;
  // Antrag bzw. (für zugelassene Organisationen) Abo-Auswahl: Einstellungen › Abo & Nutzung › Nonprofit
  const applyUrl = `${appUrl}/tenant-settings/abo?tab=nonprofit`;
  const contactEmail = process.env.WEBSITE_CONTACT_EMAIL?.trim() || null;
  const contactHref = contactEmail ? `mailto:${contactEmail}` : null;
  // Start wie auf der Startseite (Kontakt bzw. Anmeldung), «kostenlos» nur, wenn der Katalog ein
  // kommerzielles Abo ohne Preis führt
  const freeStart = commercialPlans.some((plan) => plan.price_monthly_rp === 0 || plan.price_yearly_rp === 0);
  const startHref = contactEmail ? `mailto:${contactEmail}?subject=${encodeURIComponent(tNp("startMailSubject"))}` : appLoginUrl;
  const startLabel = freeStart ? tNp("hero.ctaStartFree") : tNp("hero.ctaStart", { days: TRIAL_DAYS });
  const npComparison: PublicPlanComparison = { ...comparison, plans: nonprofitPlans };
  const availability = (feature?: FeatureCode): FeatureAvailability => (feature ? featureAvailability(feature, npComparison) : { kind: "all" });
  const includedIn = (plan: string) => tNp("includedIn", { plan });
  const addonLabel = tNp("addon");
  // Ohne Nonprofit-Abos im Katalog liefert featureAvailability «all»: dann bleibt alles sichtbar
  const bookable = (items: readonly Item[]) =>
    items.map((item) => ({ ...item, available: availability(item.feature) })).filter((item) => item.available.kind !== "unavailable");
  const finesText = availability("todo_fines").kind === "unavailable" ? tNp("youth.items.fines.textAttendance") : tNp("youth.items.fines.text");
  const photoSharing = availability("photo_sharing").kind !== "unavailable";
  const youthText = (key: string) =>
    key === "fines" ? finesText : key === "photos" && photoSharing ? `${tNp("youth.items.photos.text")} ${tNp("youth.items.photosShare")}` : tNp(`youth.items.${key}.text`);
  const home = (anchor: string) => websiteHref(base, "home", anchor);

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
          { href: websiteHref(base, "security"), label: t("nav.security") },
          { href: home("preise"), label: t("nav.pricing") },
        ]}
        loginHref={appLoginUrl}
        loginLabel={t("nav.login")}
        cta={{ href: "#abos", label: tNp("nav.cta") }}
      />

      <main>
        <section className="ws-container ws-section ws-engagement-hero">
          <div className="ws-eyebrow">{tNp("hero.eyebrow")}</div>
          <h1 className="ws-display">
            {tNp("hero.titleLead")} <em>{tNp("hero.titleEmphasis")}</em>
          </h1>
          <p className="ws-lead">{tNp("hero.lead1")}</p>
          <p className="ws-lead">{tNp("hero.lead2")}</p>
          <ul className="ws-nonprofit-areas" aria-label={tNp("hero.areasLabel")}>
            {AREAS.map((area) => (
              <li key={area.key}>
                <WebsiteIcon name={area.icon} className="ws-nonprofit-area-icon" />
                <span>{tNp(`hero.areas.${area.key}`)}</span>
              </li>
            ))}
          </ul>
          <div className="ws-actions">
            <a href={startHref} className="ws-button">
              {startLabel}
            </a>
            <a href={applyUrl} className="ws-button ws-button-outline">
              {tNp("hero.ctaApply")}
            </a>
          </div>
          <p className="ws-muted ws-engagement-note">{tNp("hero.note")}</p>
          <p className="ws-muted ws-engagement-note">{tNp("hero.origin")}</p>
        </section>

        <section id="wer" className="ws-container ws-section">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{tNp("criteria.eyebrow")}</div>
            <h2 className="ws-h2">{tNp("criteria.title")}</h2>
            <p className="ws-lead">{tNp("criteria.lead")}</p>
          </div>
          <div className="ws-np-crit">
            <article className="ws-card ws-np-crit-card">
              <h3 className="ws-np-crit-title">{tNp("criteria.nonprofit.title")}</h3>
              <ul className="ws-np-list">
                {CRITERIA_NONPROFIT.map((key) => (
                  <li key={key}>
                    <WebsiteIcon name="check" className="ws-np-check" />
                    <span>{tNp(`criteria.nonprofit.items.${key}`)}</span>
                  </li>
                ))}
              </ul>
            </article>
            <article className="ws-card ws-np-crit-card">
              <h3 className="ws-np-crit-title">{tNp("criteria.benefit.title")}</h3>
              <p className="ws-muted ws-np-small">{tNp("criteria.benefit.lead")}</p>
              <ul className="ws-np-tags">
                {CRITERIA_AREAS.map((key) => (
                  <li key={key}>{tNp(`criteria.benefit.items.${key}`)}</li>
                ))}
              </ul>
            </article>
            <article className="ws-card ws-np-crit-card ws-np-crit-card-muted">
              <h3 className="ws-np-crit-title">{tNp("criteria.excluded.title")}</h3>
              <ul className="ws-np-list">
                {CRITERIA_EXCLUDED.map((key) => (
                  <li key={key}>
                    <WebsiteIcon name="cross" className="ws-np-cross" />
                    <span>{tNp(`criteria.excluded.items.${key}`)}</span>
                  </li>
                ))}
              </ul>
              <p className="ws-muted ws-np-small">
                {tNp("criteria.excluded.regular")}{" "}
                <a href={home("preise")} className="ws-text-link">
                  {tNp("criteria.excluded.regularLink")}
                </a>
              </p>
            </article>
          </div>
          <div className="ws-np-steps-wrap">
            <h3 className="ws-h3">{tNp("steps.title")}</h3>
            <ol className="ws-np-steps">
              {STEPS.map((key, index) => (
                <li key={key}>
                  <span className="ws-num">{String(index + 1).padStart(2, "0")}</span>
                  <strong>{tNp(`steps.items.${key}.title`)}</strong>
                  <span className="ws-muted">{tNp(`steps.items.${key}.text`)}</span>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section id="abos" className="ws-container ws-section">
          <div className="ws-pricing-head">
            <div className="ws-pricing-intro">
              <div className="ws-eyebrow">{tNp("plans.eyebrow")}</div>
              <h2 className="ws-h2">{tNp("plans.title")}</h2>
              <p className="ws-pricing-note">{tNp("plans.note")}</p>
            </div>
          </div>
          {nonprofitPlans.length === 0 ? (
            <p className="ws-pricing-empty">{tNp("plans.empty")}</p>
          ) : (
            <div className="ws-plan-grid ws-np-plan-grid">
              {nonprofitPlans.map((plan, index) => {
                const price = planPriceLines(plan, locale, (key, values) => tPricing(key, values), (key, values) => tNp(key, values));
                const lines = planFeatureLines(plan, index > 0 ? nonprofitPlans[index - 1] : null, (key, values) => tPricing(key, values));
                return (
                  <article key={plan.code} className="ws-plan">
                    <div>
                      <h3 className="ws-plan-name">{plan.name}</h3>
                      {plan.description ? <p className="ws-plan-desc">{plan.description}</p> : null}
                    </div>
                    <div className="ws-plan-price">
                      <span className="ws-plan-amount">{price.amount}</span>
                      {price.unit ? <span className="ws-plan-unit">{price.unit}</span> : null}
                    </div>
                    {price.note ? <span className="ws-plan-note">{price.note}</span> : null}
                    <ul className="ws-plan-features">
                      {lines.map((line) => (
                        <li key={line}>
                          <span className="ws-plan-check" aria-hidden="true">
                            ✓
                          </span>
                          <span>{line}</span>
                        </li>
                      ))}
                    </ul>
                    <a className="ws-plan-cta" href={applyUrl}>
                      {tNp("plans.cta")}
                    </a>
                  </article>
                );
              })}
            </div>
          )}
          <p className="ws-pricing-foot ws-muted">
            <span>{tNp("plans.foot")} </span>
            <span>{tPricing("loginsOnly")} </span>
            <a href={home("vergleich")} className="ws-text-link">
              {tNp("plans.compareLink")}
            </a>
          </p>
        </section>

        <section className="ws-container ws-section" aria-labelledby="ws-np-uses-title">
          <h2 id="ws-np-uses-title" className="ws-h2">
            {tNp("uses.title")}
          </h2>
          <ul className="ws-more-grid ws-engagement-grid">
            {bookable(USES).map((item) => (
              <li key={item.key} className="ws-card ws-more-item">
                <span className="ws-icon-tile ws-icon-tile-soft">
                  <WebsiteIcon name={item.icon} />
                </span>
                <span className="ws-ui-stack ws-more-text">
                  <strong>{tNp(`uses.items.${item.key}.title`)}</strong>
                  <span className="ws-muted">{tNp(`uses.items.${item.key}.text`)}</span>
                  <AvailabilityChip available={item.available} label={includedIn} addon={addonLabel} />
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section className="ws-container ws-section">
          <div className="ws-section-intro">
            <h2 className="ws-h2">{tNp("examples.title")}</h2>
          </div>
          <div className="ws-audiences">
            {EXAMPLES.map((key, index) => (
              <article key={key} className="ws-audience">
                <span className="ws-num">{String(index + 1).padStart(2, "0")}</span>
                <h3 className="ws-h3">{tNp(`examples.items.${key}.title`)}</h3>
                <p className="ws-muted">{tNp(`examples.items.${key}.text`)}</p>
              </article>
            ))}
          </div>
        </section>

        <section id="jugend" className="ws-container ws-section" aria-labelledby="ws-np-youth-title">
          <div className="ws-section-intro">
            <div className="ws-eyebrow">{tNp("youth.eyebrow")}</div>
            <h2 id="ws-np-youth-title" className="ws-h2">
              {tNp("youth.title")}
            </h2>
            <p className="ws-lead">{tNp("youth.lead")}</p>
          </div>
          <ul className="ws-more-grid ws-engagement-grid">
            {bookable(YOUTH).map((item) => (
              <li key={item.key} className="ws-card ws-more-item">
                <span className="ws-icon-tile ws-icon-tile-soft">
                  <WebsiteIcon name={item.icon} />
                </span>
                <span className="ws-ui-stack ws-more-text">
                  <strong>{tNp(`youth.items.${item.key}.title`)}</strong>
                  <span className="ws-muted">{youthText(item.key)}</span>
                  <AvailabilityChip available={item.available} label={includedIn} addon={addonLabel} />
                </span>
              </li>
            ))}
          </ul>
          <p className="ws-muted ws-np-small ws-engagement-note">{tNp("youth.disclaimer")}</p>
        </section>

        <section className="ws-section">
          <div className="ws-security">
            <div className="ws-container ws-security-inner">
              <div className="ws-security-copy">
                <div className="ws-eyebrow">{tNp("privacy.eyebrow")}</div>
                <h2 className="ws-h2">{tNp("privacy.title")}</h2>
                <p>{tNp("privacy.text")}</p>
                <div className="ws-actions">
                  <a href={websiteHref(base, "privacy")} className="ws-text-link">
                    {t("security.privacy")}
                  </a>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section className="ws-container ws-section ws-faq-section">
          <div className="ws-faq-intro">
            <div className="ws-eyebrow">{tNp("faq.eyebrow")}</div>
            <h2 className="ws-h2">{tNp("faq.title")}</h2>
            <p className="ws-muted">{tNp("faq.lead")}</p>
            {contactHref ? (
              <a href={contactHref} className="ws-text-link">
                {contactEmail}
              </a>
            ) : null}
          </div>
          <div className="ws-faq">
            {FAQ_ITEMS.map((key, index) => (
              <details key={key} className="ws-faq-item" open={index === 0}>
                <summary className="ws-faq-question">
                  {tNp(`faq.items.${key}.q`)}
                  <span className="ws-faq-icon" aria-hidden="true">
                    +
                  </span>
                </summary>
                <p className="ws-muted ws-faq-answer">{tNp(`faq.items.${key}.a`)}</p>
              </details>
            ))}
          </div>
        </section>

        <section className="ws-container ws-section">
          <p>
            <a href={websiteHref(base, "home")} className="ws-text-link">
              {tNp("back")}
            </a>
          </p>
        </section>
      </main>

      <WebsiteFooter t={(key, values) => t(`footer.${key}`, values)} base={base} appLoginUrl={appLoginUrl} contactHref={contactHref} />
    </div>
  );
}
