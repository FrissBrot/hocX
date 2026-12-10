import type { Metadata } from "next";
import type { CSSProperties } from "react";
import { getLocale, getTranslations } from "next-intl/server";

import { WebsiteCopyLink } from "@/components/website/website-copy-link";
import { WebsiteFooter } from "@/components/website/website-footer";
import { WebsiteHeader } from "@/components/website/website-header";
import { WebsiteIcon, type WebsiteIconName } from "@/components/website/website-icon";
import { getServerVersion } from "@/lib/server-version";
import { getMainAppUrl } from "@/lib/site-config";
import { TRIAL_DAYS } from "@/lib/website/facts";
import { websiteBasePath, websiteHref, type WebsitePage } from "@/lib/website/paths";
import {
  SECURITY_CLAIMS,
  claimsFor,
  pick,
  repositoryHref,
  sectionEvidence,
  sourceRef,
  type SourceRef,
  type ClaimEvidence,
  type SecurityClaim,
  type SecurityClaims,
} from "@/lib/website/security-claims";

// Öffentliche Seite «Sicherheit» (https://<website-domain>/security), Design «hocX Sicherheit Seite»
// (Artboard f1a069b3fa61, Kopie und Prüfung unter audit-reports/plans/design-sicherheit-…).
// Jede Aussage kommt aus website/content/security-claims.json (Status und Belege, geprüft von
// scripts/check-security-claims.py in der CI) - hier stehen nur Aufbau und Beschriftungen
// (messages/<locale>/website.json, Abschnitt «securityPage»). Nie eine Sicherheitsaussage fest in
// diese Datei oder in die Übersetzungen schreiben.

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("website.securityPage.meta");
  return { title: t("title"), description: t("description") };
}

const SECTIONS = ["transparenz", "ki", "releases", "konten", "mandanten", "infrastruktur", "daten", "meldungen", "ressourcen", "fragen"] as const;
const CARD_ICONS: Record<string, WebsiteIconName> = {
  "KI-C-RULES": "search",
  "KI-C-SEPARATE": "list",
  "KI-C-EXISTING": "doc",
  "KI-C-REGISTER": "check",
  "ACC-C-PASSKEY": "key",
  "ACC-C-VETO": "cross",
  "ACC-C-MAILBOX": "lock",
  "ACC-C-COOLDOWN": "cal",
  "ACC-C-LOCATION": "lang",
  "ACC-C-BINDING": "lock",
  "INF-C-PRIVATE": "lock",
  "INF-C-PASSKEY": "key",
  "INF-C-ALERT": "spark",
  "INF-C-DELETE": "cal",
};
// Symbol je Schritt der Abläufe (Design 2026-12-10); unbekannte Schritte bekommen «check»
const STEP_ICONS: Record<string, WebsiteIconName> = {
  "REL-S1": "doc",
  "REL-S2": "check",
  "REL-S3": "lock",
  "REL-S4": "key",
  "REL-S5": "pulse",
  "ACC-S1": "key",
  "ACC-S2": "search",
  "ACC-S3": "cal",
  "ACC-S4": "lock",
  "DAT-U1": "lock",
  "DAT-U2": "search",
  "DAT-U3": "check",
  "DAT-U4": "users",
  "DAT-U5": "server",
  "DAT-B1": "doc",
  "DAT-B2": "lock",
  "DAT-B3": "download",
  "DAT-B4": "server",
  "REP-P1": "search",
  "REP-P2": "list",
  "REP-P3": "doc",
  "REP-P4": "todo",
  "REP-P5": "check",
  "REP-R1": "lock",
  "REP-R2": "cal",
  "REP-R3": "search",
  "REP-R4": "download",
  "REP-R5": "spark",
};
const RESOURCE_ICONS: Record<string, WebsiteIconName> = {
  source: "doc",
  register: "list",
  rules: "check",
  changelog: "cal",
  claims: "search",
  privacy: "lock",
  subprocessors: "server",
  contact: "key",
};
const LOOP: readonly { key: string; icon: WebsiteIconName }[] = [
  { key: "analyze", icon: "search" },
  { key: "assess", icon: "list" },
  { key: "document", icon: "doc" },
  { key: "secure", icon: "lock" },
];
const REGISTER_KEYS = ["umgesetzt", "teilweise", "geplant", "offen", "akzeptiert"] as const;
// Farbklassen des Designs je Registerstatus
const REGISTER_CLASS: Record<(typeof REGISTER_KEYS)[number], string> = { umgesetzt: "ws-sec-s-done", teilweise: "ws-sec-s-part", geplant: "ws-sec-s-plan", offen: "ws-sec-s-open", akzeptiert: "ws-sec-s-acc" };

type T = (key: string, values?: Record<string, string | number>) => string;

function evidenceHref(data: SecurityClaims, item: ClaimEvidence, source: SourceRef): string {
  // Fester Stand (Release-Tag bzw. Build-Commit): Zeile aus dem Image-Bau; Markdown-Belege verlinken
  // die Überschrift; ohne festen Stand nur die Datei (Plan 1.14 D)
  if (item.type === "register") return repositoryHref(data, item.path, { source });
  return repositoryHref(data, item.path, { anchor: item.anchor, line: item.line, source });
}

function Evidence({ data, section, t, source }: Readonly<{ data: SecurityClaims; section: string; t: T; source: SourceRef }>) {
  const items = sectionEvidence(data, section);
  if (items.length === 0) return null;
  return (
    <details className="ws-sec-tech ws-sec-evidence">
      <summary>
        <span>{t("common.evidenceTitle", { count: items.length })}</span>
        <span className="ws-faq-icon" aria-hidden="true">
          +
        </span>
      </summary>
      <div className="ws-sec-tech-body">
        <p className="ws-muted ws-sec-small">{t("common.evidenceLead")}</p>
        <ul className="ws-sec-evidence-list">
          {items.map((item) => (
            <li key={`${item.type}:${item.path}:${item.label}`}>
              <span className="ws-sec-tag">{t(`common.evidenceTypes.${item.type}`)}</span>
              <a className="ws-sec-code" href={evidenceHref(data, item, source)}>
                {item.type === "register" ? `${item.label} · ${item.path}` : item.path}
              </a>
              {item.type === "register" || item.label === item.path ? null : <code className="ws-sec-evidence-label">{item.label}</code>}
            </li>
          ))}
        </ul>
      </div>
    </details>
  );
}

function Limits({ claims, locale, title }: Readonly<{ claims: SecurityClaim[]; locale: string; title: string }>) {
  if (claims.length === 0) return null;
  return (
    <details className="ws-sec-tech ws-sec-scope">
      <summary>
        <span>{title}</span>
        <span className="ws-faq-icon" aria-hidden="true">
          +
        </span>
      </summary>
      <div className="ws-sec-tech-body">
        <ul>
          {claims.map((claim) => (
            <li key={claim.id}>{pick(claim.text, locale)}</li>
          ))}
        </ul>
      </div>
    </details>
  );
}

function Details({ claims, locale, title }: Readonly<{ claims: SecurityClaim[]; locale: string; title: string }>) {
  if (claims.length === 0) return null;
  return (
    <details className="ws-sec-tech">
      <summary>
        <span>{title}</span>
        <span className="ws-faq-icon" aria-hidden="true">
          +
        </span>
      </summary>
      <div className="ws-sec-tech-body">
        <ul>
          {claims.map((claim) => (
            <li key={claim.id}>{pick(claim.text, locale)}</li>
          ))}
        </ul>
      </div>
    </details>
  );
}

function Flow({ claims, locale, label }: Readonly<{ claims: SecurityClaim[]; locale: string; label: string }>) {
  return (
    <figure className="ws-sec-g">
      <ol className="ws-sec-gflow" aria-label={label} style={{ "--n": claims.length } as CSSProperties}>
        {claims.map((claim) => {
          const kind = claim.tone === "stop" ? " is-gate" : claim.tone === "ok" ? " is-ok" : "";
          return (
            <li key={claim.id} className={`ws-sec-gstep${kind}`}>
              <div className="ws-sec-gcard">
                <span className="ws-sec-gic">
                  <WebsiteIcon name={STEP_ICONS[claim.id] ?? "check"} />
                </span>
                <strong>{pick(claim.title, locale)}</strong>
                <span className="ws-sec-gd">{pick(claim.text, locale)}</span>
              </div>
              {claim.outcome ? (
                <p className={`ws-sec-gbr ws-sec-gbr-${claim.tone ?? "info"}`}>
                  <span>{pick(claim.outcome, locale)}</span>
                </p>
              ) : null}
            </li>
          );
        })}
      </ol>
    </figure>
  );
}

// Bild zur Gerätebindung (Aussage ACC-C-BINDING): eigenes Gerät gilt, kopiertes Cookie nicht
function DeviceBinding({ t }: Readonly<{ t: T }>) {
  return (
    <div className="ws-sec-bind" aria-hidden="true">
      <span className="ws-sec-bind-dev">
        {t("konten.bind.own")}
        <em>{t("konten.bind.ownState")}</em>
      </span>
      <span className="ws-sec-bind-arrow">{t("konten.bind.copied")}</span>
      <span className="ws-sec-bind-dev is-off">
        {t("konten.bind.foreign")}
        <em>{t("konten.bind.foreignState")}</em>
      </span>
    </div>
  );
}

function Cards({ claims, locale, columns, t }: Readonly<{ claims: SecurityClaim[]; locale: string; columns: 3 | 4; t?: T }>) {
  return (
    <div className={columns === 4 ? "ws-sec-grid4" : "ws-sec-grid3"}>
      {claims.map((claim) => (
        <div key={claim.id} className="ws-sec-card">
          <span className="ws-sec-card-ic">
            <WebsiteIcon name={CARD_ICONS[claim.id] ?? "check"} />
          </span>
          <h3>{pick(claim.title, locale)}</h3>
          <p className="ws-muted">{pick(claim.text, locale)}</p>
          {claim.id === "ACC-C-BINDING" && t ? <DeviceBinding t={t} /> : null}
        </div>
      ))}
    </div>
  );
}

function Planned({ claims, locale, t }: Readonly<{ claims: SecurityClaim[]; locale: string; t: T }>) {
  return (
    <>
      {claims.map((claim) => (
        <div key={claim.id} className="ws-sec-planned">
          <span className="ws-sec-badge">{t("common.planned", { version: claim.planned_version ?? "" })}</span>
          <div className="ws-sec-planned-body">
            <strong>{pick(claim.title, locale)}</strong>
            <p className="ws-muted">{pick(claim.text, locale)}</p>
          </div>
        </div>
      ))}
    </>
  );
}

function Intro({ id, t, lead, locale }: Readonly<{ id: string; t: T; lead: SecurityClaim[]; locale: string }>) {
  return (
    <div className="ws-section-intro ws-sec-intro">
      <div className="ws-eyebrow">{t(`sections.${id}.eyebrow`)}</div>
      <h2 className="ws-h2" id={`${id}-t`}>
        {t(`sections.${id}.title`)}
      </h2>
      {lead.map((claim) => (
        <p key={claim.id} className="ws-lead">
          {pick(claim.text, locale)}
        </p>
      ))}
    </div>
  );
}

export default async function WebsiteSecurityPage() {
  const t = await getTranslations("website");
  const tSec = (await getTranslations("website.securityPage")) as unknown as T;
  const locale = await getLocale();
  const base = await websiteBasePath();
  const data = SECURITY_CLAIMS;
  const source = sourceRef(data, getServerVersion().version);
  const appUrl = getMainAppUrl() ?? "";
  const appLoginUrl = `${appUrl}/login`;
  const contactEmail = process.env.WEBSITE_CONTACT_EMAIL?.trim() || null;
  const contactHref = contactEmail ? `mailto:${contactEmail}` : null;
  const home = (anchor: string) => websiteHref(base, "home", anchor);
  const c = (section: string, slot: string, group?: string) => claimsFor(data, section, slot, group);
  const text = (claim: SecurityClaim | undefined) => (claim ? pick(claim.text, locale) : "");
  const title = (claim: SecurityClaim | undefined) => (claim ? pick(claim.title, locale) : "");
  const reviewed = new Intl.DateTimeFormat(locale, { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${data.reviewed_at}T00:00:00Z`));
  const versionLabel = data.version.replace(/\.0$/, "");
  const limitsTitle = tSec("common.limitsTitle");
  const detailsTitle = tSec("common.detailsTitle");

  const times = c("konten", "times")[0];
  const idleHours = times?.values?.idle_hours ?? 0;
  const maxHours = times?.values?.max_hours ?? 1;
  const idleShare = Math.max(1, Math.round((idleHours / maxHours) * 1000) / 10);
  const confirm = c("konten", "confirm")[0];
  const stackCaption = c("ki", "stack-caption")[0];
  const separation = c("ki", "separation")[0];
  const reportCta = c("meldungen", "report")[0];
  const register = data.register;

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
          { href: websiteHref(base, "security"), label: t("nav.security"), current: true },
          { href: home("preise"), label: t("nav.pricing") },
        ]}
        loginHref={appLoginUrl}
        loginLabel={t("nav.login")}
        cta={{ href: home("preise"), label: t("nav.tryFree", { days: TRIAL_DAYS }) }}
      />

      <main>
        <section className="ws-container ws-hero ws-sec-hero">
          <div className="ws-hero-copy">
            <p className="ws-eyebrow">{tSec("hero.eyebrow")}</p>
            <h1 className="ws-display">
              {tSec("hero.titleLead")} <em>{tSec("hero.titleEmphasis")}</em>
            </h1>
            {c("hero", "lead").map((claim) => (
              <p key={claim.id} className="ws-lead ws-hero-lead">
                {text(claim)}
              </p>
            ))}
            <div className="ws-actions">
              <a href={data.repository_url} className="ws-button">
                {tSec("hero.ctaSource")}
              </a>
              <a href="#ressourcen" className="ws-button ws-button-outline">
                {tSec("hero.ctaIt")}
              </a>
            </div>
            <ul className="ws-hero-bullets" aria-label={tSec("hero.bulletsLabel")}>
              {c("hero", "bullet").map((claim) => (
                <li key={claim.id}>
                  <WebsiteIcon name="check" className="ws-hero-check" />
                  {text(claim)}
                </li>
              ))}
            </ul>
          </div>
          <div className="ws-hero-visual">
            <div className="ws-ui ws-sec-ui" aria-hidden="true">
              <div className="ws-ui-bar">
                <span className="ws-dot" />
                <span className="ws-dot" />
                <span className="ws-dot" />
                <span className="ws-mono ws-muted">{tSec("mock.path")}</span>
              </div>
              <div className="ws-ui-head ws-ui-stack">
                <strong className="ws-ui-title">{tSec("mock.title")}</strong>
                <span className="ws-muted ws-small">{tSec("mock.subtitle")}</span>
              </div>
              <div className="ws-sec-ui-sec">
                <span className="ws-eyebrow-small">{tSec("mock.signIn")}</span>
                <MockRow title={tSec("mock.passkeys")} text={tSec("mock.passkeysDevices")} chip={tSec("mock.passkeysCount")} tone="ok" />
                <MockRow title={tSec("mock.codeApp")} text={tSec("mock.codeAppText")} chip={tSec("mock.configured")} tone="mute" />
                <MockRow title={tSec("mock.password")} text={tSec("mock.passwordText")} chip={tSec("mock.change")} tone="outline" />
              </div>
              <div className="ws-sec-ui-sec">
                <span className="ws-eyebrow-small">{tSec("mock.devices")}</span>
                <MockRow title={tSec("mock.device1")} text={tSec("mock.thisDevice")} chip={tSec("mock.current")} tone="info" />
                <MockRow title={tSec("mock.device2")} text={tSec("mock.device2Text")} chip={tSec("mock.signOut")} tone="outline" />
                <MockRow title={tSec("mock.device3")} text={tSec("mock.device3Text")} chip={tSec("mock.signOut")} tone="outline" />
              </div>
              <div className="ws-ui-foot ws-ui-row ws-ui-row-end">
                <span className="ws-chip ws-chip-solid">{tSec("mock.signOutOthers")}</span>
              </div>
            </div>
            <p className="ws-sec-fict">{tSec("common.fictional")}</p>
          </div>
        </section>

        <section className="ws-container ws-sec-facts" aria-label={tSec("facts.label")}>
          <div className="ws-audiences">
            {c("hero", "fact").map((claim) => (
              <article key={claim.id} className="ws-audience">
                <span className="ws-num">{pick(claim.label, locale)}</span>
                <h3 className="ws-h3">{title(claim)}</h3>
                <p className="ws-muted">{text(claim)}</p>
              </article>
            ))}
          </div>
          <p className="ws-sec-stand">{tSec("facts.stand", { date: reviewed, version: versionLabel })}</p>
          <p className="ws-sec-stand">{tSec("facts.standNote")}</p>
        </section>

        <nav className="ws-container ws-sec-nav" aria-label={tSec("sectionNav.label")}>
          {SECTIONS.map((id) => (
            <a key={id} href={`#${id}`}>
              {tSec(`sectionNav.${id}`)}
            </a>
          ))}
        </nav>

        <section id="transparenz" className="ws-container ws-section ws-sec-section" aria-labelledby="transparenz-t">
          <Intro id="transparenz" t={tSec} lead={c("transparenz", "lead")} locale={locale} />
          <div className="ws-sec-repo-wrap">
            <figure className="ws-sec-repo" aria-labelledby="repo-cap">
              <div className="ws-sec-repo-bar">
                <span className="ws-sec-dots" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
                <span className="ws-sec-repo-url">{data.repository_url.replace(/^https:\/\//, "")}</span>
                <span className="ws-sec-tag ws-sec-tag-ok">{tSec("transparenz.public")}</span>
              </div>
              <ul className="ws-sec-repo-tree">
                {data.repository.map((item) => (
                  <li key={item.path}>
                    <a href={repositoryHref(data, item.path, { dir: item.is_dir, source })}>
                      <code>{item.is_dir ? `${item.path}/` : item.path}</code>
                      <span>{pick(item.text, locale)}</span>
                    </a>
                  </li>
                ))}
              </ul>
              <figcaption id="repo-cap" className="ws-muted">
                {tSec("transparenz.caption")}
              </figcaption>
            </figure>
            <div className="ws-sec-vault">
              <span className="ws-sec-vault-ic">
                <WebsiteIcon name="lock" />
              </span>
              <h3 className="ws-sec-h3">{tSec("transparenz.vaultTitle")}</h3>
              <ul className="ws-sec-list ws-sec-list-no">
                {c("transparenz", "vault").map((claim) => (
                  <li key={claim.id}>{text(claim)}</li>
                ))}
              </ul>
            </div>
          </div>
          <Limits claims={c("transparenz", "limit")} locale={locale} title={limitsTitle} />
          <Evidence data={data} section="transparenz" t={tSec} source={source} />
        </section>

        <section id="ki" className="ws-container ws-section ws-sec-section" aria-labelledby="ki-t">
          <Intro id="ki" t={tSec} lead={c("ki", "lead")} locale={locale} />
          <Cards claims={c("ki", "card")} locale={locale} columns={4} />
          <div className="ws-sec-cont">
            <div className="ws-sec-cont-copy">
              <div className="ws-eyebrow">{tSec("ki.contEyebrow")}</div>
              <h3 className="ws-sec-cont-h">{tSec("ki.contTitle")}</h3>
              {c("ki", "text").map((claim) => (
                <p key={claim.id} className="ws-muted">
                  {text(claim)}
                </p>
              ))}
            </div>
            <ol className="ws-sec-cont-loop" aria-label={tSec("ki.loopLabel")}>
              {LOOP.map(({ key, icon }) => (
                <li key={key}>
                  <span aria-hidden="true">
                    <WebsiteIcon name={icon} />
                  </span>
                  <strong>{tSec(`ki.loop.${key}.title`)}</strong>
                  <small>{tSec(`ki.loop.${key}.text`)}</small>
                </li>
              ))}
            </ol>
          </div>
          <div className="ws-sec-split ws-sec-split-ki">
            <figure className="ws-sec-stack" aria-labelledby="stack-cap">
              <ol className="ws-sec-stack-l">
                {c("ki", "stack").map((claim, index) => (
                  <li key={claim.id} className={index === 0 ? "is-ai" : undefined}>
                    <strong>{title(claim)}</strong>
                    <span>{text(claim)}</span>
                  </li>
                ))}
              </ol>
              <figcaption id="stack-cap">
                <strong>{title(stackCaption)}</strong>
                <span className="ws-muted">{text(stackCaption)}</span>
              </figcaption>
            </figure>
            <figure className="ws-sec-sep" aria-labelledby="sep-cap">
              <div className="ws-sec-zone">
                <span className="ws-sec-zone-h">{tSec("ki.zones.dev")}</span>
                <ul>
                  {(["source", "test", "ai"] as const).map((key) => (
                    <li key={key}>{tSec(`ki.zones.devItems.${key}`)}</li>
                  ))}
                </ul>
              </div>
              <div className="ws-sec-wall">
                <span aria-hidden="true">
                  <WebsiteIcon name="cross" />
                </span>
                <small>{tSec("ki.zones.wall")}</small>
              </div>
              <div className="ws-sec-zone ws-sec-zone-data">
                <span className="ws-sec-zone-h">{tSec("ki.zones.ops")}</span>
                <ul>
                  {(["data", "files", "backups"] as const).map((key) => (
                    <li key={key}>{tSec(`ki.zones.opsItems.${key}`)}</li>
                  ))}
                </ul>
              </div>
              <figcaption id="sep-cap">
                <strong>{title(separation)}</strong>
                <span className="ws-muted">{text(separation)}</span>
              </figcaption>
            </figure>
          </div>
          <Limits claims={c("ki", "limit")} locale={locale} title={limitsTitle} />
          <Evidence data={data} section="ki" t={tSec} source={source} />
        </section>

        <section id="releases" className="ws-container ws-section ws-sec-section" aria-labelledby="releases-t">
          <Intro id="releases" t={tSec} lead={c("releases", "lead")} locale={locale} />
          <Flow claims={c("releases", "step")} locale={locale} label={tSec("releases.flowLabel")} />
          <Details claims={c("releases", "detail")} locale={locale} title={tSec("releases.detailsTitle")} />
          <Limits claims={c("releases", "limit")} locale={locale} title={limitsTitle} />
          <Evidence data={data} section="releases" t={tSec} source={source} />
        </section>

        <section id="konten" className="ws-container ws-section ws-sec-section" aria-labelledby="konten-t">
          <Intro id="konten" t={tSec} lead={c("konten", "lead")} locale={locale} />
          <Flow claims={c("konten", "step")} locale={locale} label={tSec("konten.flowLabel")} />
          <div className="ws-sec-split">
            <figure className="ws-sec-box ws-sec-time" aria-labelledby="time-cap">
              <h3 className="ws-sec-h3">{title(times)}</h3>
              <div className="ws-sec-bars">
                <div>
                  <span>{tSec("konten.idle")}</span>
                  {/* Breite massstabsgetreu aus den Werten der Aussage (dynamischer Wert) */}
                  <i style={{ "--w": `${idleShare}%` } as CSSProperties} />
                  <b>{tSec("konten.idleValue", { hours: idleHours })}</b>
                </div>
                <div>
                  <span>{tSec("konten.max")}</span>
                  <i />
                  <b>{tSec("konten.maxValue", { days: Math.round(maxHours / 24) })}</b>
                </div>
              </div>
              <figcaption id="time-cap" className="ws-muted ws-sec-small">
                {text(times)}
              </figcaption>
            </figure>
            <figure className="ws-sec-box ws-sec-devices" aria-labelledby="confirm-cap">
              <h3 className="ws-sec-h3">{title(confirm)}</h3>
              <div className="ws-ui ws-sec-dialog" aria-hidden="true">
                <div className="ws-ui-head ws-ui-stack">
                  <strong>{tSec("konten.dialog.title")}</strong>
                  <span className="ws-muted ws-small">{tSec("konten.dialog.action")}</span>
                </div>
                <div className="ws-ui-pad">
                  <p className="ws-ui-text">{tSec("konten.dialog.text")}</p>
                </div>
                <div className="ws-ui-foot ws-ui-row ws-ui-row-end">
                  <span className="ws-chip ws-chip-outline">{tSec("konten.dialog.cancel")}</span>
                  <span className="ws-chip ws-chip-solid">{tSec("konten.dialog.confirm")}</span>
                </div>
              </div>
              <figcaption id="confirm-cap" className="ws-muted ws-sec-small">
                {text(confirm)} {tSec("common.fictional")}
              </figcaption>
            </figure>
          </div>
          <Cards claims={c("konten", "card")} locale={locale} columns={3} t={tSec} />
          <Details claims={c("konten", "detail")} locale={locale} title={detailsTitle} />
          <Limits claims={c("konten", "limit")} locale={locale} title={limitsTitle} />
          <Planned claims={c("konten", "planned")} locale={locale} t={tSec} />
          <Evidence data={data} section="konten" t={tSec} source={source} />
        </section>

        <section id="mandanten" className="ws-container ws-section ws-sec-section" aria-labelledby="mandanten-t">
          <Intro id="mandanten" t={tSec} lead={c("mandanten", "lead")} locale={locale} />
          <figure className="ws-sec-diagram" aria-labelledby="mt-cap">
            <div className="ws-sec-tenants" aria-hidden="true">
              <span className="ws-sec-org ws-sec-org-a">{tSec("mandanten.orgA")}</span>
              <span className="ws-sec-block">
                <i />
                <i />
                <small>{tSec("mandanten.blocked")}</small>
              </span>
              <span className="ws-sec-org ws-sec-org-b">{tSec("mandanten.orgB")}</span>
            </div>
            <ol className="ws-sec-layers">
              {c("mandanten", "layer").map((claim) => (
                <li key={claim.id}>
                  <strong>{title(claim)}</strong>
                  <span>{text(claim)}</span>
                </li>
              ))}
            </ol>
            <figcaption id="mt-cap" className="ws-muted">
              {c("mandanten", "caption").map(text).join(" ")}
            </figcaption>
          </figure>
          <Planned claims={c("mandanten", "planned")} locale={locale} t={tSec} />
          <Details claims={c("mandanten", "detail")} locale={locale} title={tSec("mandanten.detailsTitle")} />
          <Limits claims={c("mandanten", "limit")} locale={locale} title={limitsTitle} />
          <Evidence data={data} section="mandanten" t={tSec} source={source} />
        </section>

        <section id="infrastruktur" className="ws-container ws-section ws-sec-section" aria-labelledby="infrastruktur-t">
          <Intro id="infrastruktur" t={tSec} lead={c("infrastruktur", "lead")} locale={locale} />
          <figure className="ws-sec-diagram" aria-labelledby="inf-cap">
            <div className="ws-sec-infra">
              <div className="ws-sec-infra-col">
                <span className="ws-sec-infra-h">{tSec("infrastruktur.colOrgs")}</span>
                <span className="ws-sec-node">
                  <span>{tSec("infrastruktur.internet")}</span>
                </span>
                <span className="ws-sec-arrow">{tSec("infrastruktur.https")}</span>
                <span className="ws-sec-node ws-sec-node-strong">
                  <span>
                    {tSec("infrastruktur.app")}
                    <small>{tSec("infrastruktur.appSub")}</small>
                  </span>
                </span>
                <span className="ws-sec-arrow">{tSec("infrastruktur.internal")}</span>
                <span className="ws-sec-node">
                  <span>
                    {tSec("infrastruktur.services")}
                    <small>{tSec("infrastruktur.servicesSub")}</small>
                  </span>
                </span>
              </div>
              <div className="ws-sec-infra-col ws-sec-infra-admin">
                <span className="ws-sec-infra-h">{tSec("infrastruktur.colAdmin")}</span>
                <span className="ws-sec-node">
                  <span>{tSec("infrastruktur.admin")}</span>
                </span>
                <span className="ws-sec-arrow">{tSec("infrastruktur.tunnel")}</span>
                <span className="ws-sec-node ws-sec-node-strong">
                  <span>
                    {tSec("infrastruktur.portal")}
                    <small>{tSec("infrastruktur.portalSub")}</small>
                  </span>
                </span>
                <span className="ws-sec-arrow">{tSec("infrastruktur.confirm")}</span>
                <span className="ws-sec-node">
                  <span>
                    {tSec("infrastruktur.management")}
                    <small>{tSec("infrastruktur.managementSub")}</small>
                  </span>
                </span>
              </div>
            </div>
            <figcaption id="inf-cap" className="ws-muted">
              {tSec("infrastruktur.caption")}
            </figcaption>
          </figure>
          <Cards claims={c("infrastruktur", "card")} locale={locale} columns={4} />
          {c("infrastruktur", "note").map((claim) => (
            <p key={claim.id} className="ws-sec-limit">
              <span>{text(claim)}</span>
            </p>
          ))}
          <Details claims={c("infrastruktur", "detail")} locale={locale} title={detailsTitle} />
          <Evidence data={data} section="infrastruktur" t={tSec} source={source} />
        </section>

        <section id="daten" className="ws-container ws-section ws-sec-section" aria-labelledby="daten-t">
          <Intro id="daten" t={tSec} lead={c("daten", "lead")} locale={locale} />
          <h3 className="ws-sec-h3 ws-sec-sub">{tSec("daten.uploadsTitle")}</h3>
          <Flow claims={c("daten", "step", "upload")} locale={locale} label={tSec("daten.uploadsLabel")} />
          <h3 className="ws-sec-h3 ws-sec-sub">{tSec("daten.backupsTitle")}</h3>
          <Flow claims={c("daten", "step", "backup")} locale={locale} label={tSec("daten.backupsLabel")} />
          <div className="ws-sec-keep" role="group" aria-label={tSec("daten.keepLabel")}>
            {c("daten", "stat").map((claim) => (
              <div key={claim.id}>
                <strong>{title(claim)}</strong>
                <span>{text(claim)}</span>
              </div>
            ))}
          </div>
          <Planned claims={c("daten", "planned")} locale={locale} t={tSec} />
          {c("daten", "note").map((claim) => (
            <p key={claim.id} className="ws-sec-limit">
              <span>{text(claim)}</span>
            </p>
          ))}
          <Details claims={c("daten", "detail")} locale={locale} title={detailsTitle} />
          <Limits claims={c("daten", "limit")} locale={locale} title={limitsTitle} />
          <Evidence data={data} section="daten" t={tSec} source={source} />
          <div className="ws-actions">
            <a href={websiteHref(base, "privacy")} className="ws-text-link">
              {t("security.privacy")}
            </a>
            <a href={websiteHref(base, "subprocessors")} className="ws-text-link">
              {t("security.subprocessors")}
            </a>
          </div>
        </section>

        <section id="meldungen" className="ws-container ws-section ws-sec-section" aria-labelledby="meldungen-t">
          <Intro id="meldungen" t={tSec} lead={c("meldungen", "lead")} locale={locale} />
          <Flow claims={c("meldungen", "step", "process")} locale={locale} label={tSec("meldungen.processLabel")} />
          <div className="ws-actions">
            <a href={repositoryHref(data, "security-audit/REGISTER.md", { source })} className="ws-button ws-button-outline">
              {tSec("meldungen.registerButton")}
            </a>
          </div>
          <details className="ws-sec-tech ws-sec-regd">
            <summary>
              <span>{tSec("meldungen.registerTitle")}</span>
              <span className="ws-faq-icon" aria-hidden="true">
                +
              </span>
            </summary>
            <div className="ws-sec-tech-body">
              <p className="ws-muted">{tSec("meldungen.registerText")}</p>
              <div
                className="ws-sec-regbar"
                role="img"
                aria-label={tSec("meldungen.registerAria", {
                  total: register.total,
                  done: register.umgesetzt,
                  partial: register.teilweise,
                  planned: register.geplant,
                  open: register.offen,
                  accepted: register.akzeptiert,
                })}
              >
                {REGISTER_KEYS.map((key) => (
                  // Anteil je Status als dynamische Breite
                  <span key={key} className={REGISTER_CLASS[key]} style={{ flexGrow: register[key] }} />
                ))}
              </div>
              <ul className="ws-sec-reglegend">
                {REGISTER_KEYS.map((key) => (
                  <li key={key}>
                    <i className={REGISTER_CLASS[key]} aria-hidden="true" />
                    <strong>{register[key]}</strong>
                    <span>{tSec(`meldungen.registerStatus.${key}`)}</span>
                  </li>
                ))}
              </ul>
              <p className="ws-sec-stand">{tSec("meldungen.registerNote", { total: register.total, version: versionLabel })}</p>
            </div>
          </details>
          <h3 className="ws-sec-h3 ws-sec-sub">{tSec("meldungen.reportTitle")}</h3>
          <Flow claims={c("meldungen", "step", "report")} locale={locale} label={tSec("meldungen.reportLabel")} />
          <div className="ws-sec-box ws-sec-report ws-sec-report-wide">
            <div>
              <h3 className="ws-sec-h3">{title(reportCta)}</h3>
              <p className="ws-muted">{text(reportCta)}</p>
            </div>
            <a href={data.report_url} className="ws-button">
              {tSec("meldungen.reportButton")}
            </a>
          </div>
          <Limits claims={c("meldungen", "limit")} locale={locale} title={limitsTitle} />
          <Evidence data={data} section="meldungen" t={tSec} source={source} />
        </section>

        <section id="ressourcen" className="ws-container ws-section ws-sec-section" aria-labelledby="ressourcen-t">
          <div className="ws-section-intro ws-sec-intro">
            <div className="ws-eyebrow">{tSec("sections.ressourcen.eyebrow")}</div>
            <h2 className="ws-h2" id="ressourcen-t">
              {tSec("sections.ressourcen.title")}
            </h2>
            <p className="ws-lead">{tSec("ressourcen.lead")}</p>
          </div>
          <div className="ws-sec-resgrid">
            {data.resources.map((item) => {
              const href = item.page
                ? websiteHref(base, item.page as WebsitePage)
                : item.anchor
                  ? `#${item.anchor}`
                  : repositoryHref(data, item.repo_path ?? "", { source });
              return (
                <a key={item.id} className="ws-sec-res" href={href}>
                  <span className="ws-sec-card-ic">
                    <WebsiteIcon name={RESOURCE_ICONS[item.id] ?? "doc"} />
                  </span>
                  <span>
                    <strong>{pick(item.title, locale)}</strong>
                    <span>{pick(item.text, locale)}</span>
                  </span>
                  <WebsiteIcon name="arrow" className="ws-sec-res-arrow" />
                </a>
              );
            })}
          </div>
          <div className="ws-sec-share">
            <p>
              <strong>{tSec("ressourcen.shareTitle")}</strong>
              <span className="ws-muted">{tSec("ressourcen.shareText")}</span>
            </p>
            <WebsiteCopyLink label={tSec("ressourcen.copy")} copiedLabel={tSec("ressourcen.copied")} failedLabel={tSec("ressourcen.copyFailed")} />
          </div>
        </section>

        <section id="fragen" className="ws-container ws-section ws-faq-section">
          <div className="ws-faq-intro">
            <div className="ws-eyebrow">{tSec("sections.fragen.eyebrow")}</div>
            <h2 className="ws-h2">{tSec("sections.fragen.title")}</h2>
            <p className="ws-muted">{tSec("fragen.lead")}</p>
            {contactHref ? (
              <a href={contactHref} className="ws-text-link">
                {contactEmail}
              </a>
            ) : null}
          </div>
          <div className="ws-faq">
            {c("fragen", "faq").map((claim, index) => (
              <details key={claim.id} className="ws-faq-item" open={index === 0}>
                <summary className="ws-faq-question">
                  {title(claim)}
                  <span className="ws-faq-icon" aria-hidden="true">
                    +
                  </span>
                </summary>
                <p className="ws-muted ws-faq-answer">{text(claim)}</p>
              </details>
            ))}
          </div>
        </section>

        <section className="ws-container ws-section ws-sec-final">
          <div>
            <h2 className="ws-h2">{tSec("final.title")}</h2>
            <p className="ws-muted">{tSec("final.text", { days: TRIAL_DAYS })}</p>
          </div>
          <div className="ws-actions">
            <a href={home("preise")} className="ws-button">
              {tSec("final.start")}
            </a>
            <a href={websiteHref(base, "home")} className="ws-button ws-button-outline">
              {tSec("final.back")}
            </a>
          </div>
        </section>
      </main>

      <WebsiteFooter t={(key, values) => t(`footer.${key}`, values)} base={base} appLoginUrl={appLoginUrl} contactHref={contactHref} />
    </div>
  );
}

function MockRow({ title, text, chip, tone }: Readonly<{ title: string; text: string; chip: string; tone: "ok" | "mute" | "outline" | "info" }>) {
  return (
    <div className="ws-sec-ui-row">
      <span className="ws-ui-stack">
        <strong>{title}</strong>
        <span className="ws-muted ws-small">{text}</span>
      </span>
      <span className={`ws-chip ws-chip-${tone}`}>{chip}</span>
    </div>
  );
}
