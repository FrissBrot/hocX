"use client";

import { type ReactNode, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import type { PublicPlan } from "@/types/api";

import { formatPlanPrice, planFeatureLines, yearlySavings } from "./website-plan-features";

type Interval = "month" | "year";

type Props = {
  /** Serverseitig gerenderte Abschnittsueberschrift, links neben dem Monat/Jahr-Umschalter. */
  heading: ReactNode;
  plans: PublicPlan[];
  /** Ziel der Karten-Buttons: mailto mit Plan im Betreff und vorbereitetem Text, sonst der Login der
   *  App. Einen Self-Service-Test gibt es nicht (Mandanten legt die Plattform-Administration an),
   *  deshalb sagt die Seite, dass der Testzugang persönlich eingerichtet wird (pricing.trialHint). */
  contactEmail: string | null;
  appLoginUrl: string;
  /** Testphase in Tagen (lib/website/facts.ts) für den Knopf des empfohlenen Abos */
  trialDays: number;
};

export function WebsitePricing({ heading, plans, contactEmail, appLoginUrl, trialDays }: Props) {
  const t = useTranslations("website.pricing");
  const locale = useLocale();
  const hasYearly = plans.some((p) => p.price_yearly_rp !== null);
  // Wie im Design zuerst jährlich, sofern ein Abo einen Jahrespreis hat
  const [interval, setBillingInterval] = useState<Interval>(hasYearly ? "year" : "month");
  const savings = yearlySavings(plans);

  if (plans.length === 0) {
    return (
      <>
        <div className="ws-pricing-head">{heading}</div>
        <p className="ws-pricing-empty">{t("empty")}</p>
      </>
    );
  }

  return (
    <>
      <div className="ws-pricing-head">
      {heading}
      {hasYearly ? (
        <div className="ws-interval" role="group" aria-label={t("intervalLabel")}>
          <button
            type="button"
            className={interval === "month" ? "ws-interval-option ws-interval-option-active" : "ws-interval-option"}
            aria-pressed={interval === "month"}
            onClick={() => setBillingInterval("month")}
          >
            {t("monthly")}
          </button>
          <button
            type="button"
            className={interval === "year" ? "ws-interval-option ws-interval-option-active" : "ws-interval-option"}
            aria-pressed={interval === "year"}
            onClick={() => setBillingInterval("year")}
          >
            {t("yearly")}
            {savings ? (
              <span className="ws-interval-savings">
                {"months" in savings ? t("monthsFree", { count: savings.months }) : t("savePercent", { percent: savings.percent })}
              </span>
            ) : null}
          </button>
        </div>
      ) : null}
      </div>

      {/* data-count: vier Abos stehen am Desktop in einer Reihe, darunter 2 × 2 statt 3 + 1 */}
      <div className="ws-plan-grid" data-count={plans.length}>
        {plans.map((plan, index) => {
          const yearlyPrice = interval === "year" && plan.price_yearly_rp !== null;
          const priceRp = yearlyPrice ? plan.price_yearly_rp : plan.price_monthly_rp ?? plan.price_yearly_rp;
          // Kostenloses Abo (0 Rappen): «Kostenlos» ohne Einheit und ohne Umrechnung
          const free = priceRp === 0;
          const unit = priceRp === null || free ? null : yearlyPrice || plan.price_monthly_rp === null ? t("perYear") : t("perMonth");
          const lines = planFeatureLines(plan, index > 0 ? plans[index - 1] : null, t);
          const ctaHref = contactEmail
            ? `mailto:${contactEmail}?subject=${encodeURIComponent(t("mailSubject", { plan: plan.name }))}&body=${encodeURIComponent(t("mailBody", { plan: plan.name }))}`
            : appLoginUrl;
          return (
            <article key={plan.code} className={plan.is_featured ? "ws-plan ws-plan-featured" : "ws-plan"}>
              {/* Keine Beliebtheitsangabe ohne belastbare Nutzungsdaten; is_featured hebt die Karte nur optisch hervor */}
              <div>
                <h3 className="ws-plan-name">{plan.name}</h3>
                {plan.description ? <p className="ws-plan-desc">{plan.description}</p> : null}
              </div>
              <div className="ws-plan-price">
                <span className="ws-plan-amount">{priceRp === null ? t("onRequest") : free ? t("free") : formatPlanPrice(priceRp, locale)}</span>
                {unit ? <span className="ws-plan-unit">{unit}</span> : null}
              </div>
              {free ? null : yearlyPrice && plan.price_yearly_rp !== null ? (
                <span className="ws-plan-note">{t("perMonthEquivalent", { price: formatPlanPrice(Math.round(plan.price_yearly_rp / 12), locale) })}</span>
              ) : interval === "month" && plan.price_monthly_rp !== null && plan.price_yearly_rp !== null ? (
                <span className="ws-plan-note">{t("orYearly", { price: formatPlanPrice(plan.price_yearly_rp, locale) })}</span>
              ) : null}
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
              <a className="ws-plan-cta" href={ctaHref}>
                {free ? t("ctaFree") : plan.is_featured ? t("ctaFeatured", { days: trialDays }) : t("ctaDefault", { plan: plan.name })}
              </a>
            </article>
          );
        })}
      </div>
      {contactEmail ? <p className="ws-pricing-trial">{t("trialHint")}</p> : null}
    </>
  );
}
