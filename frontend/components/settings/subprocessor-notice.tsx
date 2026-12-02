"use client";

import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { formatDate, formatWeekdayDate, toIntlLocale } from "@/lib/utils/format";

export type SubprocessorChangeStatus = "new" | "changed" | "removed";

export type SubprocessorChange = {
  status: SubprocessorChangeStatus;
  name: string;
  purpose: string;
  country: string;
  data_categories: string;
  previous_name?: string | null;
};

export type SubprocessorNoticeData = {
  notified_at: string;
  effective_date: string | null;
  message: string | null;
  url: string | null;
  /** Seit der vorherigen Mitteilung neu, geändert oder entfallen (1.11); leer = nur Mitteilung */
  changes?: SubprocessorChange[];
};

const STATUSES: SubprocessorChangeStatus[] = ["new", "changed", "removed"];
const BADGE: Record<SubprocessorChangeStatus, "info" | "neutral"> = { new: "info", changed: "neutral", removed: "neutral" };

// Mitteilung des Betreibers zur Liste der Unterauftragsbearbeiter (Design 2026-12-02). Kopf, Inhalt
// und Fuss sind getrennt: das Popup (legal-notice-prompt.tsx) setzt sie in den Modal-Kopf/-Fuss,
// das Adminportal zeigt dieselben Teile als Vorschau vor dem Versand (admin-subprocessors.tsx).

/** Symbol, Kicker «Mitteilung des Betreibers · Datum» und Titel. */
export function SubprocessorNoticeHeader({ notifiedAt, titleId, level = 2 }: { notifiedAt: string; titleId: string; level?: 2 | 3 }) {
  const t = useTranslations("settings.legalNotice.subprocessors");
  const Heading = level === 2 ? "h2" : "h3";
  return (
    <div className="legal-notice-head">
      <span className="legal-notice-icon" aria-hidden="true">
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z" />
          <path d="M9 11h6M9 14.5h4" />
        </svg>
      </span>
      <div className="legal-notice-heading">
        <p className="legal-notice-kicker">{t("kicker", { date: formatDate(notifiedAt) })}</p>
        <Heading id={titleId} className="legal-notice-title">{t("title")}</Heading>
      </div>
    </div>
  );
}

/** Einleitung, Fakten, Änderungen, Text des Betreibers und Hinweis zum Widerspruch. */
export function SubprocessorNoticeBody({ notice, tenantName, leadId, scrollLabelledBy }: {
  notice: SubprocessorNoticeData;
  tenantName: string;
  leadId: string;
  /** Im Popup: der Inhalt ist der Scrollbereich und per Tastatur erreichbar (Pfeile/Bild-Tasten) */
  scrollLabelledBy?: string;
}) {
  const t = useTranslations("settings.legalNotice.subprocessors");
  const tNav = useTranslations("nav");
  const locale = useLocale();
  const changes = notice.changes ?? [];
  const counts = STATUSES.map((status) => [status, changes.filter((change) => change.status === status).length] as const)
    .filter(([, count]) => count > 0)
    .map(([status, count]) => t(`count.${status}`, { count }));
  // «1 neu, 1 geändert, 1 entfällt» - Aufzählung nach den Regeln der Sprache
  const countText = new Intl.ListFormat(toIntlLocale(locale), { style: "short", type: "unit" }).format(counts);
  // Pfad wie in der Navigation: Einstellungen › Datenschutz › Vertrag & Hinweise. Der Reitername
  // steht als Kopie in settings (tenantSettings lädt das Root-Layout nicht, lib/i18n/message-scopes.ts)
  const path = [tNav("groups.settings"), tNav("privacy"), t("contractTab")].join(" › ");

  return (
    <div
      className={scrollLabelledBy ? "legal-notice-body legal-notice-body-scroll" : "legal-notice-body"}
      {...(scrollLabelledBy ? { role: "region", "aria-labelledby": scrollLabelledBy, tabIndex: 0 } : {})}
    >
      <p id={leadId} className="legal-notice-lead">
        {t.rich("lead", { tenant: tenantName, strong: (chunks) => <strong>{chunks}</strong> })}
      </p>

      {notice.effective_date ? (
        <dl className="legal-notice-facts">
          <div className="legal-notice-fact">
            <dt>{t("factEffective")}</dt>
            <dd>{formatWeekdayDate(notice.effective_date, locale)}</dd>
          </div>
          <div className="legal-notice-fact">
            <dt>{t("factAffects")}</dt>
            <dd>{t("affectsAll")}</dd>
          </div>
        </dl>
      ) : null}

      {changes.length > 0 ? (
        <section className="legal-notice-changes" aria-labelledby={`${leadId}-changes`}>
          <h3 id={`${leadId}-changes`} className="legal-notice-changes-title">
            {t("changesTitle")} <span className="legal-notice-changes-count">· {countText}</span>
          </h3>
          <ul className="legal-notice-change-list">
            {changes.map((change, index) => (
              <li key={`${change.status}-${change.name}-${index}`} className={`legal-notice-change legal-notice-change-${change.status}`}>
                <span className="legal-notice-change-badge">
                  <Badge variant={BADGE[change.status]}>{t(`status.${change.status}`)}</Badge>
                </span>
                <span className="legal-notice-change-main">
                  {change.status === "removed" ? (
                    <del className="legal-notice-change-name">{change.name}</del>
                  ) : (
                    <span className="legal-notice-change-name">{change.name}</span>
                  )}
                  {change.previous_name ? <span className="legal-notice-change-purpose">{t("previousName", { name: change.previous_name })}</span> : null}
                  <span className="legal-notice-change-purpose">{change.purpose}</span>
                  <span className="legal-notice-change-meta">
                    <span className="legal-notice-change-meta-item">
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                        <circle cx="12" cy="12" r="9" />
                        <path d="M3 12h18M12 3c2.5 2.7 3.8 5.7 3.8 9s-1.3 6.3-3.8 9c-2.5-2.7-3.8-5.7-3.8-9S9.5 5.7 12 3z" />
                      </svg>
                      <span className="visually-hidden">{t("countryLabel")}</span>
                      {change.country}
                    </span>
                    {change.data_categories ? (
                      <span className="legal-notice-change-meta-item">
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                          <path d="M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3v12c0 1.7-3.6 3-8 3s-8-1.3-8-3zM4 6c0 1.7 3.6 3 8 3s8-1.3 8-3" />
                        </svg>
                        <span className="visually-hidden">{t("dataLabel")}</span>
                        {change.data_categories}
                      </span>
                    ) : null}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {notice.message ? (
        <figure className="legal-notice-quote">
          <figcaption>{t("messageLabel")}</figcaption>
          <blockquote className="legal-notice-message">{notice.message}</blockquote>
        </figure>
      ) : null}

      <p className="legal-notice-hint">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" aria-hidden="true">
          <circle cx="12" cy="12" r="9" />
          <path d="M12 11v5M12 8h.01" />
        </svg>
        <span>{notice.effective_date ? t("objection", { path }) : t("objectionNoDate", { path })}</span>
      </p>
    </div>
  );
}

/** Fuss: einmaliger Hinweis, «Ganze Liste ansehen» (neuer Tab) und «Verstanden». In der Vorschau
 * des Adminportals ist «Verstanden» ohne Funktion (deaktiviert). */
export function SubprocessorNoticeFooter({ url, noteId, onAcknowledge }: { url: string | null; noteId: string; onAcknowledge?: () => void }) {
  const t = useTranslations("settings.legalNotice.subprocessors");
  return (
    <div className="legal-notice-footer">
      <span id={noteId} className="legal-notice-footnote">{t("footNote")}</span>
      <span className="legal-notice-actions">
        {url ? (
          <a className="button-secondary" href={url} target="_blank" rel="noopener noreferrer">
            {t("view")}
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M14 4h6v6M20 4l-9 9M18 14v5H5V6h5" />
            </svg>
            <span className="visually-hidden">{t("newTab")}</span>
          </a>
        ) : null}
        <button type="button" className="button-primary" disabled={!onAcknowledge} onClick={onAcknowledge}>{t("acknowledge")}</button>
      </span>
    </div>
  );
}
