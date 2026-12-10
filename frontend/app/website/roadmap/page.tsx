import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getLocale, getTranslations } from "next-intl/server";

import { WebsiteFooter } from "@/components/website/website-footer";
import { WebsiteHeader } from "@/components/website/website-header";
import { WebsiteIcon, type WebsiteIconName } from "@/components/website/website-icon";
import { WebsiteRoadmapBoard, type RoadmapBoardLabels } from "@/components/website/website-roadmap-board";
import { getServerVersion } from "@/lib/server-version";
import { getMainAppUrl } from "@/lib/site-config";
import { formatDate } from "@/lib/utils/format";
import { TRIAL_DAYS } from "@/lib/website/facts";
import { websiteBasePath, websiteHref } from "@/lib/website/paths";
import { featureVersionLabel, localized, WEBSITE_RELEASES } from "@/lib/website/releases";
import { localizeRoadmap, recentReleases, ROADMAP, roadmapVisible } from "@/lib/website/roadmap";

// Öffentliche Roadmap (https://<website-domain>/roadmap), Design «hocX Roadmap Seite» + Smartphone
// (audit-reports/plans/design-roadmap-sicherheit-2026-12-10). Inhalte nur aus website/content/roadmap.json
// (scripts/sync-roadmap.py, ohne Versionen/Termine/Sicherheitsdetails); «Kürzlich erschienen» aus den
// Release-Zusammenfassungen. Sicherheit erscheint hier nur als allgemeiner Satz mit Link auf /security.
// Bis zur Freigabe («published») ist die Seite nur ausserhalb der Produktion sichtbar.

const HOW_STEPS: readonly { key: string; icon: WebsiteIconName }[] = [
  { key: "wish", icon: "spark" },
  { key: "check", icon: "search" },
  { key: "design", icon: "doc" },
  { key: "build", icon: "check" },
  { key: "ship", icon: "cal" },
];
const FAQ_KEYS = ["dates", "say", "update", "keep"] as const;

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("website.roadmapPage.meta");
  return { title: t("title"), description: t("description"), ...(ROADMAP.published ? {} : { robots: { index: false, follow: false } }) };
}

export default async function WebsiteRoadmapPage() {
  if (!roadmapVisible(ROADMAP, getServerVersion().environment)) notFound();
  const t = await getTranslations("website");
  const tr = await getTranslations("website.roadmapPage");
  const locale = await getLocale();
  const base = await websiteBasePath();
  const appLoginUrl = `${getMainAppUrl() ?? ""}/login`;
  const contactEmail = process.env.WEBSITE_CONTACT_EMAIL?.trim() || null;
  const home = (anchor: string) => websiteHref(base, "home", anchor);
  const changesHref = websiteHref(base, "changes");
  const wishHref = `mailto:${ROADMAP.contact_email}?subject=${encodeURIComponent(tr("wishSubject"))}`;
  const columns = localizeRoadmap(ROADMAP, locale);
  const timeline = recentReleases(WEBSITE_RELEASES, 3, 3).reverse();
  const recent = recentReleases(WEBSITE_RELEASES, 3, 3);
  const updated = new Intl.DateTimeFormat(locale, { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${ROADMAP.updated}-01T00:00:00Z`));
  const releaseAnchor = (version: string) => websiteHref(base, "changes", `v${version.replaceAll(".", "-")}`);

  const labels: RoadmapBoardLabels = {
    section: tr("board.section"),
    filter: tr("board.filter"),
    all: tr("board.all"),
    updated: tr("board.updated", { date: updated }),
    areas: Object.fromEntries(ROADMAP.areas.map((area) => [area, tr(`board.areas.${area}`)])),
    columns: {
      now: { title: tr("board.now.title"), text: tr("board.now.text"), empty: tr("board.now.empty") },
      next: { title: tr("board.next.title"), text: tr("board.next.text"), empty: tr("board.next.empty") },
      later: { title: tr("board.later.title"), text: tr("board.later.text"), empty: tr("board.later.empty") },
    },
    progress: { design: tr("board.progress.design"), development: tr("board.progress.development"), testing: tr("board.progress.testing") },
    progressLabel: { design: tr("board.progressLabel.design"), development: tr("board.progressLabel.development"), testing: tr("board.progressLabel.testing") },
  };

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
        cta={{ href: home("preise"), label: t("nav.tryFree", { days: TRIAL_DAYS }) }}
      />

      <main className="ws-rm">
        <section className="ws-container ws-rm-hero">
          <div className="ws-rm-hero-copy">
            {ROADMAP.published ? null : (
              <p className="ws-rm-draft" role="note">
                {tr("draft")}
              </p>
            )}
            <div className="ws-eyebrow">{tr("eyebrow")}</div>
            <h1 className="ws-display ws-rm-h1">
              {tr("title")}
              <br />
              <em>{tr("titleEm")}</em>
            </h1>
            <p className="ws-lead">{tr("lead")}</p>
            <div className="ws-actions">
              <a className="ws-button" href={wishHref}>
                {tr("wish")}
              </a>
              <a className="ws-button ws-button-outline" href={changesHref}>
                {tr("released")}
              </a>
            </div>
          </div>
          <figure className="ws-rm-hero-vis">
            <ol className="ws-rm-tl" aria-label={tr("timeline.label")}>
              {timeline.map((release) => (
                <li key={release.version} className="ws-rm-tl-rel">
                  <span className="ws-rm-tl-dot" aria-hidden="true" />
                  <strong>{tr("timeline.version", { version: featureVersionLabel(release.version) })}</strong>
                  <span>{release.date ? formatDate(release.date) : null}</span>
                </li>
              ))}
              <li className="ws-rm-tl-now">
                <span className="ws-rm-tl-dot" aria-hidden="true" />
                <strong>{tr("timeline.today")}</strong>
                <span>{tr("timeline.todayText")}</span>
              </li>
              <li className="ws-rm-tl-fut">
                <span className="ws-rm-tl-dot" aria-hidden="true" />
                <strong>{tr("timeline.next")}</strong>
                <span>{tr("timeline.nextText")}</span>
              </li>
              <li className="ws-rm-tl-fut">
                <span className="ws-rm-tl-dot" aria-hidden="true" />
                <strong>{tr("timeline.later")}</strong>
                <span>{tr("timeline.laterText")}</span>
              </li>
            </ol>
            <figcaption className="ws-muted">
              {tr.rich("timeline.caption", {
                link: (chunks) => (
                  <a className="ws-text-link" href={changesHref}>
                    {chunks}
                  </a>
                ),
              })}
            </figcaption>
          </figure>
        </section>

        <WebsiteRoadmapBoard columns={columns} areas={ROADMAP.areas} labels={labels} />

        <section className="ws-container ws-section" aria-labelledby="rm-how">
          <div className="ws-rm-how">
            <div className="ws-rm-how-copy">
              <div className="ws-eyebrow">{tr("how.eyebrow")}</div>
              <h2 className="ws-h2" id="rm-how">
                {tr("how.title")}
              </h2>
              <p className="ws-lead">{tr("how.lead")}</p>
              <p className="ws-muted">
                {tr.rich("how.security", {
                  link: (chunks) => (
                    <a className="ws-text-link" href={websiteHref(base, "security")}>
                      {chunks}
                    </a>
                  ),
                })}
              </p>
            </div>
            <ol className="ws-rm-howl">
              {HOW_STEPS.map((step) => (
                <li key={step.key}>
                  <span className="ws-rm-how-ic" aria-hidden="true">
                    <WebsiteIcon name={step.icon} />
                  </span>
                  <strong>{tr(`how.steps.${step.key}.title`)}</strong>
                  <span>{tr(`how.steps.${step.key}.text`)}</span>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {recent.length > 0 ? (
          <section className="ws-container ws-section" aria-labelledby="rm-rec">
            <div className="ws-section-intro">
              <div className="ws-eyebrow">{tr("recent.eyebrow")}</div>
              <h2 className="ws-h2" id="rm-rec">
                {tr("recent.title")}
              </h2>
              <p className="ws-lead">{tr("recent.lead")}</p>
            </div>
            <div className="ws-rm-rels">
              {recent.map((release) => (
                <a key={release.version} className="ws-rm-rel" href={releaseAnchor(release.version)}>
                  <span className="ws-mono">{tr("recent.version", { version: featureVersionLabel(release.version) })}</span>
                  <ul>
                    {release.items.map((item, index) => (
                      <li key={index}>
                        <WebsiteIcon name="check" />
                        {localized(item.title, locale)}
                      </li>
                    ))}
                  </ul>
                  <span className="ws-rm-rel-more">
                    {tr("recent.more")}
                    <WebsiteIcon name="arrow" />
                  </span>
                </a>
              ))}
            </div>
          </section>
        ) : null}

        <section className="ws-container ws-section ws-faq-section" aria-labelledby="rm-faq">
          <div className="ws-faq-intro">
            <div className="ws-eyebrow">{tr("faq.eyebrow")}</div>
            <h2 className="ws-h2" id="rm-faq">
              {tr("faq.title")}
            </h2>
            <p className="ws-muted">{tr("faq.lead")}</p>
            <a href={`mailto:${ROADMAP.contact_email}`} className="ws-text-link">
              {ROADMAP.contact_email}
            </a>
          </div>
          <div className="ws-faq">
            {FAQ_KEYS.map((key, index) => (
              <details key={key} className="ws-faq-item" open={index === 0}>
                <summary className="ws-faq-question">
                  {tr(`faq.items.${key}.q`)}
                  <span className="ws-faq-icon" aria-hidden="true">
                    +
                  </span>
                </summary>
                <p className="ws-muted ws-faq-answer">{tr(`faq.items.${key}.a`)}</p>
              </details>
            ))}
          </div>
        </section>

        <section className="ws-container ws-section ws-final">
          <div className="ws-final-card">
            <h2 className="ws-display ws-display-final">
              {tr("final.title")} <em>{tr("final.titleEm")}</em>
            </h2>
            <div className="ws-final-side">
              <p className="ws-muted">{tr("final.text")}</p>
              <div className="ws-actions">
                <a href={wishHref} className="ws-button">
                  {tr("wish")}
                </a>
                <a href={changesHref} className="ws-button ws-button-outline">
                  {tr("final.news")}
                </a>
              </div>
            </div>
          </div>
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
