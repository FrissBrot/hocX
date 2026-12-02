"use client";

import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { Tabs } from "@/components/ui/tabs";
import type { FeatureCode } from "@/lib/features.generated";
import type { FeatureAvailability } from "@/lib/website/facts";
import { TOUR_FEATURES, TOUR_POINT_FEATURES, TOUR_POINTS, TOUR_TABS, type TourTab } from "@/lib/website/tour";

// Produkt-Tour der Website (Landing Page v3): sechs Reiter (gemeinsamer Baustein Tabs, APG mit
// Pfeiltasten) mit Text und drei Punkten links und einer stilisierten Oberfläche rechts (dekorativ,
// aria-hidden). Texte: website.tour.*. Gehört ein Reiter oder Punkt zu einem buchbaren Feature,
// steht aus dem Preiskatalog (DB) dabei, ab welchem Abo er enthalten ist; nicht buchbare fallen weg
// (TOUR_FEATURES/TOUR_POINT_FEATURES in lib/website/tour.ts, Auswertung in page.tsx).
const strong = (chunks: ReactNode) => <strong>{chunks}</strong>;

// Gezeichnete Platzhalter statt Fotos (keine Bildrechte nötig): Landschaft als SVG, Farben aus
// Tokens je Variante (website.css, .ws-photo-1 … .ws-photo-7), in Light und Dark.
const PHOTOS = [
  { variant: 1, wide: true, tag: "bestOf", place: true },
  { variant: 2 },
  { variant: 3, tag: "similar" },
  { variant: 4, tag: "video" },
  { variant: 5 },
  { variant: 6 },
  { variant: 7 },
] as const;

function PhotoArt() {
  return (
    <svg className="ws-photo-art" viewBox="0 0 120 90" preserveAspectRatio="xMidYMid slice" focusable="false">
      <rect className="ws-art-sky" width="120" height="90" />
      <circle className="ws-art-sun" cx="88" cy="24" r="10" />
      <path className="ws-art-far" d="M0 62 L26 34 L44 50 L66 26 L94 54 L120 40 L120 90 L0 90 Z" />
      <path className="ws-art-near" d="M0 74 L30 56 L58 70 L86 52 L120 68 L120 90 L0 90 Z" />
    </svg>
  );
}

const SOURCES = [
  { key: "OneDrive", sub: "sourceOneDrive", logo: "On", active: true }, // i18n-ok: Produktname und Kürzel im Mockup
  { key: "SharePoint", sub: "sourceSharePoint", logo: "Sp" }, // i18n-ok: Produktname und Kürzel im Mockup
  { key: "Google Drive", sub: "sourceDrive", logo: "Gd" }, // i18n-ok: Produktname und Kürzel im Mockup
  { key: "Google Fotos", sub: "sourcePhotos", logo: "Gf" }, // i18n-ok: Produktname und Kürzel im Mockup
  { key: "Dropbox", sub: "sourceDropbox", logo: "Db" }, // i18n-ok: Produktname und Kürzel im Mockup
  { key: "kDrive / Nextcloud", sub: "sourceWebdav", logo: "Wd" }, // i18n-ok: Produktname und Kürzel im Mockup
  { key: "zip", sub: "sourceZip", logo: "Zip" }, // i18n-ok: Kürzel im Mockup
  { key: "word", sub: "sourceWord", logo: "W" }, // i18n-ok: Kürzel im Mockup
] as const;

type T = ReturnType<typeof useTranslations<"website.tour">>;

function ProtocolMock({ t }: { t: T }) {
  return (
    <div className="ws-tour-stack">
      <div className="ws-ui ws-ui-pad">
        <div className="ws-ui-row ws-ui-row-between">
          <strong className="ws-serif">{t("mock.protocolBlock")}</strong>
          <span className="ws-muted ws-small">{t("mock.protocolChanged")}</span>
        </div>
        <p className="ws-ui-text">{t.rich("mock.protocolText", { strong })}</p>
        <div className="ws-conflict">
          <div className="ws-ui-row">
            <span className="ws-chip ws-chip-warn">{t("mock.conflictChip")}</span>
            <strong>{t("mock.conflictTitle")}</strong>
          </div>
          <div className="ws-conflict-grid">
            <div className="ws-conflict-option">
              <div className="ws-muted ws-small">{t("mock.yours")}</div>
              {t("mock.yoursText")}
              <div className="ws-muted ws-small">{t("mock.yoursMeta")}</div>
            </div>
            <div className="ws-conflict-option ws-conflict-option-active">
              <div className="ws-muted ws-small">{t("mock.theirs")}</div>
              {t("mock.theirsText")}
              <div className="ws-muted ws-small">{t("mock.theirsMeta")}</div>
            </div>
          </div>
          <div className="ws-ui-row ws-ui-row-end">
            <span className="ws-chip ws-chip-mute">{t("mock.keepMine")}</span>
            <span className="ws-chip ws-chip-solid">{t("mock.keepTheirs")}</span>
          </div>
        </div>
      </div>
      <div className="ws-facts">
        {(["Blocks", "Auto", "Close"] as const).map((key) => (
          <div key={key} className="ws-fact">
            <div className="ws-muted ws-small">{t(`mock.fact${key}`)}</div>
            <strong>{t(`mock.fact${key}Value`)}</strong>
          </div>
        ))}
      </div>
    </div>
  );
}

const TODOS = [
  { key: "todo1", tone: "info" },
  { key: "todo2", tone: "mute", fine: true },
  { key: "todo3", tone: "warn" },
  { key: "todo4", tone: "mute" },
  { key: "todo5", tone: "ok", done: true },
] as const;

function TodosMock({ t }: { t: T }) {
  return (
    <div className="ws-ui">
      <div className="ws-ui-head ws-ui-row ws-ui-row-between">
        <strong>{t("mock.todosTitle")}</strong>
        <div className="ws-ui-row">
          <span className="ws-chip ws-chip-solid">{t("mock.todosOpen")}</span>
          <span className="ws-chip ws-chip-mute">{t("mock.todosWeek")}</span>
          <span className="ws-chip ws-chip-mute">{t("mock.todosDone")}</span>
        </div>
      </div>
      {TODOS.map((todo) => (
        <div key={todo.key} className={"done" in todo ? "ws-todo ws-todo-done" : "ws-todo"}>
          <span className="ws-todo-box" />
          <span className="ws-todo-body">
            <strong>{t(`mock.${todo.key}`)}</strong>
            <span className="ws-muted ws-small">{t(`mock.${todo.key}Meta`)}</span>
          </span>
          <span className="ws-todo-due">
            <span className={`ws-chip ws-chip-${todo.tone}`}>{t(`mock.${todo.key}Due`)}</span>
            {"fine" in todo ? <span className="ws-muted ws-small">{t("mock.todo2Fine")}</span> : null}
          </span>
        </div>
      ))}
      <div className="ws-ui-foot ws-ui-row">
        <span className="ws-chip ws-chip-info">{t("mock.packageChip")}</span>
        <span className="ws-small">{t("mock.packageText")}</span>
      </div>
    </div>
  );
}

function PhotosMock({ t }: { t: T }) {
  return (
    <div className="ws-ui">
      <div className="ws-ui-head ws-ui-row ws-ui-row-between">
        <span className="ws-ui-stack">
          <strong>{t("mock.albumTitle")}</strong>
          <span className="ws-muted ws-small">{t("mock.albumMeta")}</span>
        </span>
        <div className="ws-ui-row">
          <span className="ws-chip ws-chip-mute">{t("mock.bestOf")}</span>
          <span className="ws-chip ws-chip-mute">{t("mock.grouped")}</span>
          <span className="ws-chip ws-chip-info">{t("mock.share")}</span>
        </div>
      </div>
      <div className="ws-ui-pad ws-ui-row">
        <span className="ws-chip ws-chip-ok">{t("mock.activityChip")}</span>
        <strong>{t("mock.activityTitle")}</strong>
        <span className="ws-muted ws-small">{t("mock.activityMeta")}</span>
      </div>
      <div className="ws-photo-grid">
        {PHOTOS.map((photo, index) => (
          <div key={index} className={`ws-photo ws-photo-${photo.variant}${"wide" in photo ? " ws-photo-wide" : ""}`}>
            <PhotoArt />
            {"tag" in photo ? <span className="ws-chip ws-chip-solid ws-photo-tag">{t(`mock.${photo.tag}`)}</span> : null}
            {"place" in photo ? <span className="ws-photo-place">{t("mock.place")}</span> : null}
          </div>
        ))}
      </div>
    </div>
  );
}

function SubmissionsMock({ t }: { t: T }) {
  return (
    <div className="ws-tour-stack">
      <div className="ws-ui">
        <div className="ws-ui-head ws-mono ws-muted ws-small">{t("mock.submission.url")}</div>
        <div className="ws-ui-pad ws-ui-stack">
          <span className="ws-eyebrow-small">{t("mock.submission.org")}</span>
          <strong className="ws-serif ws-ui-title">{t("mock.submission.title")}</strong>
          <span className="ws-muted ws-small">{t("mock.submission.meta")}</span>
          <div className="ws-dropzone">{t("mock.submission.drop")}</div>
          {([["file1", "ok"], ["file2", "info"], ["file3", "ok"]] as const).map(([key, tone]) => (
            <div key={key} className="ws-ui-row ws-ui-row-between">
              <span className="ws-mono ws-small">{t(`mock.submission.${key}`)}</span>
              <span className={`ws-chip ws-chip-${tone}`}>{t(`mock.submission.${key}Status`)}</span>
            </div>
          ))}
        </div>
      </div>
      <div className="ws-facts ws-facts-two">
        <div className="ws-fact">
          <span className="ws-muted ws-small">{t("mock.submission.received")}</span>
          <strong className="ws-fact-big">{t("mock.submission.receivedValue")}</strong>
          <span className="ws-progress">
            <span className="ws-progress-bar ws-progress-78" />
          </span>
        </div>
        <div className="ws-fact">
          <span className="ws-chip ws-chip-ok">{t("mock.submission.todoDone")}</span>
          <span className="ws-small">{t("mock.submission.todoDoneText")}</span>
        </div>
      </div>
    </div>
  );
}

function DocumentsMock({ t }: { t: T }) {
  return (
    <div className="ws-docs">
      <div className="ws-papers">
        <div className="ws-paper ws-paper-cover">
          <span className="ws-paper-accent" />
          <span className="ws-serif ws-paper-title">{t("mock.docCover")}</span>
          <span className="ws-muted ws-small">{t("mock.docMeta")}</span>
          <span className="ws-paper-rule" />
          <span className="ws-small">{t("mock.docOrg")}</span>
        </div>
        <div className="ws-paper">
          <span className="ws-paper-header ws-muted">
            <span>{t("mock.docOrg")}</span>
            <span>{t("mock.docPage")}</span>
          </span>
          <span className="ws-paper-line" />
          <span className="ws-paper-line ws-paper-line-short" />
          <span className="ws-paper-line" />
          <span className="ws-paper-table" />
          <span className="ws-paper-line ws-paper-line-short" />
          <span className="ws-paper-verify ws-muted">{t("mock.docVerify")}</span>
        </div>
      </div>
      <div className="ws-ui ws-ui-pad ws-ui-stack">
        <span className="ws-mono ws-muted ws-small">{t("mock.verifyVersion")}</span>
        <strong className="ws-verify-ok">{t("mock.verifyTitle")}</strong>
        <span className="ws-small">
          {t.rich("mock.verifyIssuer", { strong })} <span className="ws-chip ws-chip-info">{t("mock.verifyBadge")}</span>
        </span>
        <span className="ws-rule" />
        <span className="ws-muted ws-small">{t("mock.verifyHint")}</span>
      </div>
    </div>
  );
}

function ImportMock({ t }: { t: T }) {
  return (
    <div className="ws-ui">
      <div className="ws-ui-head ws-ui-row">
        <span className="ws-chip ws-chip-solid">{t("mock.importStep1")}</span>
        <span className="ws-chip ws-chip-mute">{t("mock.importStep2")}</span>
        <span className="ws-chip ws-chip-mute">{t("mock.importStep3")}</span>
        <span className="ws-chip ws-chip-mute">{t("mock.importStep4")}</span>
      </div>
      <div className="ws-sources">
        {SOURCES.map((source) => (
          <div key={source.key} className={"active" in source ? "ws-source ws-source-active" : "ws-source"}>
            <span className="ws-source-logo">{source.logo}</span>
            <strong className="ws-small">
              {source.key === "zip" ? t("mock.sourceZipName") : source.key === "word" ? t("mock.sourceWordName") : source.key}
            </strong>
            <span className="ws-muted ws-small">{t(`mock.${source.sub}`)}</span>
          </div>
        ))}
      </div>
      <div className="ws-ui-foot ws-ui-stack">
        <div className="ws-ui-row ws-ui-row-between">
          <span className="ws-small">
            {t("mock.importProgress")} · <span className="ws-muted">{t("mock.importCount")}</span>
          </span>
          <strong className="ws-small">64 %</strong>{/* i18n-ok: Prozentzahl im Mockup */}
        </div>
        <span className="ws-progress">
          <span className="ws-progress-bar ws-progress-64" />
        </span>
        <div className="ws-ui-row">
          <span className="ws-mono ws-small">{t("mock.importFile1")}</span>
          <span className="ws-chip ws-chip-ok">{t("mock.importFile1Status")}</span>
          <span className="ws-mono ws-small">{t("mock.importFile2")}</span>
          <span className="ws-chip ws-chip-warn">{t("mock.importFile2Status")}</span>
        </div>
      </div>
    </div>
  );
}

const MOCKS: Record<TourTab, (props: { t: T }) => ReactNode> = {
  protocol: ProtocolMock,
  todos: TodosMock,
  photos: PhotosMock,
  submissions: SubmissionsMock,
  documents: DocumentsMock,
  import: ImportMock,
};

type Availability = Partial<Record<FeatureCode, FeatureAvailability>>;

function AvailabilityChip({ t, available }: { t: T; available: FeatureAvailability | undefined }) {
  if (available?.kind === "plan") return <span className="ws-chip ws-chip-info">{t("availableFrom", { plan: available.plan })}</span>;
  if (available?.kind === "addon") return <span className="ws-chip ws-chip-info">{t("addon")}</span>;
  return null;
}

export function WebsiteTour({ availability, verifyUrl = null }: Readonly<{ availability: Availability; verifyUrl?: string | null }>) {
  const t = useTranslations("website.tour");
  const of = (code: FeatureCode | undefined) => (code ? availability[code] : undefined);
  const tabs = TOUR_TABS.filter((id) => of(TOUR_FEATURES[id])?.kind !== "unavailable");
  return (
    <div className="ws-tour">
      <Tabs
        tabs={tabs.map((id) => {
          const Mock = MOCKS[id];
          const points = TOUR_POINTS.map((point) => ({ point, available: of(TOUR_POINT_FEATURES[id]?.[point]) })).filter(
            (item) => item.available?.kind !== "unavailable"
          );
          return {
            id,
            label: t(`tabs.${id}.label`),
            content: (
              <div className="ws-tour-panel">
                <div className="ws-tour-copy">
                  <h3 className="ws-h3">{t(`tabs.${id}.title`)}</h3>
                  <p className="ws-lead">{t(`tabs.${id}.text`)}</p>
                  <AvailabilityChip t={t} available={of(TOUR_FEATURES[id])} />
                  <ul className="ws-checklist">
                    {points.map(({ point, available }) => (
                      <li key={point}>
                        <span className="ws-check" aria-hidden="true">
                          ✓
                        </span>
                        <span>
                          {t(`tabs.${id}.${point}`)} <AvailabilityChip t={t} available={available} />
                        </span>
                      </li>
                    ))}
                  </ul>
                  {id === "documents" && verifyUrl ? (
                    <a href={verifyUrl} className="ws-text-link">
                      {t("verifyLink")}
                    </a>
                  ) : null}
                </div>
                <div className="ws-tour-visual" aria-hidden="true">
                  <Mock t={t} />
                </div>
              </div>
            ),
          };
        })}
      />
    </div>
  );
}
