import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";

import { WebsiteFooter } from "@/components/website/website-footer";
import { WebsiteHeader } from "@/components/website/website-header";
import { getMainAppUrl } from "@/lib/site-config";
import { formatDate } from "@/lib/utils/format";
import { TRIAL_DAYS } from "@/lib/website/facts";
import { websiteBasePath, websiteHref } from "@/lib/website/paths";
import { featureVersionLabel, localized, WEBSITE_RELEASES } from "@/lib/website/releases";

// Öffentlich unter https://<website-domain>/changes (proxy.ts schreibt auf /website/changes um, ohne
// Sitzungsprüfung): neue Funktionen je Feature-Version aus website/content (in allen Sprachen,
// lib/website/releases.ts). Patch-Versionen und der rohe CHANGELOG erscheinen hier bewusst nicht.

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("website.changes");
  return { title: t("metaTitle"), description: t("metaDescription") };
}

export default async function WebsiteChangesPage() {
  const t = await getTranslations("website");
  const locale = await getLocale();
  const base = await websiteBasePath();
  const appLoginUrl = `${getMainAppUrl() ?? ""}/login`;
  const contactEmail = process.env.WEBSITE_CONTACT_EMAIL?.trim() || null;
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
          { href: home("sicherheit"), label: t("nav.security") },
          { href: home("preise"), label: t("nav.pricing") },
          { href: websiteHref(base, "changes"), label: t("footer.news"), current: true },
        ]}
        loginHref={appLoginUrl}
        loginLabel={t("nav.login")}
        cta={{ href: home("preise"), label: t("nav.tryFree", { days: TRIAL_DAYS }) }}
      />
      <main className="ws-container ws-changes">
        <div className="ws-section-intro">
          <div className="ws-eyebrow">{t("changes.eyebrow")}</div>
          <h1 className="ws-h2">{t("changes.title")}</h1>
          <p className="ws-lead">{t("changes.lead")}</p>
        </div>
        {WEBSITE_RELEASES.length === 0 ? <p className="ws-muted">{t("changes.empty")}</p> : null}
        {WEBSITE_RELEASES.map((release) => {
          const id = `v${release.version.replaceAll(".", "-")}`;
          return (
            <section key={release.version} id={id} className="ws-card ws-release" aria-labelledby={`${id}-title`}>
              <div className="ws-release-head">
                <span className="ws-mono">{t("changes.version", { version: featureVersionLabel(release.version) })}</span>
                {release.date ? <span className="ws-muted">{formatDate(release.date)}</span> : null}
              </div>
              <h2 id={`${id}-title`} className="ws-h3">
                {localized(release.title, locale)}
              </h2>
              <ul className="ws-release-items prose">
                {release.items.map((item, index) => (
                  <li key={index}>
                    <strong>{localized(item.title, locale)}</strong>
                    <span className="ws-muted">{localized(item.text, locale)}</span>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
        <p>
          <a href={websiteHref(base, "home")} className="ws-text-link">
            {t("changes.back")}
          </a>
        </p>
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
