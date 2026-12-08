import { getLocale, getTranslations } from "next-intl/server";

import { LEGAL_CONTACT_EMAIL, LegalHeader, legalHeaderLabels } from "@/components/website/legal-page";
import { WebsiteFooter } from "@/components/website/website-footer";
import { defaultLocale } from "@/i18n/locale-config.generated";
import { backendFetch } from "@/lib/api/client";
import { getMainAppUrl } from "@/lib/site-config";
import { formatLongDateRange } from "@/lib/utils/format";
import { websiteBasePath, websiteHref } from "@/lib/website/paths";

export type PublicSubprocessors = {
  items: { name: string; purpose: string; country: string; data_categories: string }[];
  changed_at: string | null;
};

// Oeffentliche Seite «Unterauftragsbearbeiter» (LEG-004). Die Eintraege pflegt der Betreiber im
// Adminportal (kein Text im Image): Anbieter, Zweck, Staat, Datenkategorien. Leere Liste = «wird
// ergaenzt»; ist die Liste nicht abrufbar, steht das ehrlich da (nicht «leer»).
export async function SubprocessorsPage() {
  const t = await getTranslations("legal");
  const tw = await getTranslations("website");
  const tf = await getTranslations("website.footer");
  const locale = await getLocale();
  const base = await websiteBasePath();
  const appUrl = getMainAppUrl() ?? "";
  const list = await backendFetch<PublicSubprocessors>("/api/public/subprocessors", { next: { revalidate: 300 } });
  const updated = list?.changed_at ? formatLongDateRange(list.changed_at.slice(0, 10), null, locale) : null;

  return (
    <div className="ws-page">
      <LegalHeader current="subprocessors" base={base} appUrl={appUrl} labels={legalHeaderLabels(t, tw)} />

      <main id="top" className="ws-container ws-legal">
        <div className="ws-legal-head">
          <div className="ws-eyebrow">{t("common.eyebrow")}</div>
          <h1 className="ws-h2">{t("subprocessors.title")}</h1>
          <p className="ws-legal-lead">{t("subprocessors.lead")}</p>
          <p className="ws-legal-meta">
            {updated ? <span>{t("common.updated", { date: updated })}</span> : null}
            <span>
              {t("common.contactLabel")} <a href={`mailto:${LEGAL_CONTACT_EMAIL}`}>{LEGAL_CONTACT_EMAIL}</a>
            </span>
          </p>
          {locale !== defaultLocale ? <p className="ws-legal-authoritative">{t("subprocessors.languageNote")}</p> : null}
        </div>

        <article className="ws-legal-body prose">
          {list === null ? (
            <p className="ws-legal-empty" role="status">{t("subprocessors.unavailable")}</p>
          ) : list.items.length === 0 ? (
            <p className="ws-legal-empty" role="status">{t("subprocessors.empty")}</p>
          ) : (
            <div className="ws-legal-table-wrap" tabIndex={0} role="region" aria-label={t("subprocessors.title")}>
              <table className="ws-legal-table">
                <thead>
                  <tr>
                    <th scope="col">{t("subprocessors.columns.name")}</th>
                    <th scope="col">{t("subprocessors.columns.purpose")}</th>
                    <th scope="col">{t("subprocessors.columns.country")}</th>
                    <th scope="col">{t("subprocessors.columns.dataCategories")}</th>
                  </tr>
                </thead>
                <tbody>
                  {list.items.map((item, index) => (
                    <tr key={index}>
                      <th scope="row">{item.name}</th>
                      <td>{item.purpose}</td>
                      <td>{item.country}</td>
                      <td>{item.data_categories}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p>{t("subprocessors.changeNote")}</p>
          <p className="ws-legal-see-also">
            {t("common.seeAlso")} <a href={websiteHref(base, "privacy", "recipients")}>{t("common.privacy")}</a>
            {" · "}
            <a href={websiteHref(base, "terms")}>{t("common.terms")}</a>
            {" · "}
            <a href={websiteHref(base, "security")}>{t("common.security")}</a>
            {" · "}
            <a href="#top">{t("common.backToTop")}</a>
          </p>
        </article>
      </main>

      <WebsiteFooter t={tf} base={base} appLoginUrl={`${appUrl}/login`} />
    </div>
  );
}
