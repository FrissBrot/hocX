import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import type { FeatureAvailability } from "@/lib/website/facts";

import { WebsiteIcon } from "./website-icon";

// Landing Page v3, Abschnitt «Im Alltag»: drei Spotlights (Text mit Punkten links, stilisierte
// Oberfläche daneben, dekorativ und aria-hidden). Fakten:
// - Kalender: CalDAV-Konto je Gerät (Termine nur lesend, Pendenzen als Liste; Abhaken nur, wenn es je
//   Verbindung eingeschaltet ist, CHANGELOG 1.9.0/1.10.0), Apple per Profil/QR-Code in vier
//   Schritten, Android über DAVx⁵; Outlook/Google über das Kalender-Abo (ICS), das Pendenzen als
//   Ganztagestermine am Fälligkeitsdatum liefert (calendar_feed_service). Grundfunktion, kein Feature.
// - Kasse & Bussen: Feature finance, Bussen für liegengebliebene Pendenzen zusätzlich todo_fines.
// - Claude: Feature claude_access (nur lesend, Namen standardmässig maskiert, je Verbindung
//   eingegrenzt und widerrufbar, die Organisation schaltet frei, backend/app/claude_access).
// Ist ein Feature laut Katalog nicht buchbar, fällt das ganze Spotlight weg.

export const CASH_FEATURE = "finance";
export const TODO_FINES_FEATURE = "todo_fines";
export const CLAUDE_FEATURE = "claude_access";

const POINTS = ["point1", "point2", "point3"] as const;
const strong = (chunks: ReactNode) => <strong>{chunks}</strong>;

type T = ReturnType<typeof useTranslations<"website.everyday">>;

function Chip({ t, available }: { t: T; available: FeatureAvailability }) {
  if (available.kind === "plan") return <span className="ws-chip ws-chip-info">{t("availableFrom", { plan: available.plan })}</span>;
  if (available.kind === "addon") return <span className="ws-chip ws-chip-info">{t("addon")}</span>;
  return null;
}

function Spot({
  id,
  label,
  title,
  text,
  points,
  chip,
  reverse = false,
  children,
}: Readonly<{ id?: string; label: string; title: string; text: string; points: string[]; chip?: ReactNode; reverse?: boolean; children: ReactNode }>) {
  return (
    <div id={id} className={reverse ? "ws-spot ws-spot-reverse" : "ws-spot"}>
      <div className="ws-spot-copy">
        <span className="ws-num">{label}</span>
        <h3 className="ws-spot-title">{title}</h3>
        <p className="ws-lead">{text}</p>
        {chip}
        <ul className="ws-spot-points">
          {points.map((point) => (
            <li key={point}>
              <WebsiteIcon name="check" className="ws-spot-check" />
              <span>{point}</span>
            </li>
          ))}
        </ul>
      </div>
      <div className="ws-spot-visual" aria-hidden="true">
        {children}
      </div>
    </div>
  );
}

function CalendarVisual({ t }: { t: T }) {
  return (
    <div className="ws-phone-stage">
      <div className="ws-phone">
        <div className="ws-phone-status">
          <span>{t("calendar.mock.time")}</span>
          <span>●●●</span>{/* i18n-ok: Statusleiste im Mockup */}
        </div>
        <div className="ws-phone-day">
          <span className="ws-phone-weekday">{t("calendar.mock.weekday")}</span>
          <span className="ws-serif ws-phone-date">{t("calendar.mock.date")}</span>
        </div>
        {(["event1", "event2", "event3"] as const).map((key) => (
          <div key={key} className={key === "event3" ? "ws-phone-event ws-phone-event-private" : "ws-phone-event"}>
            <strong>{t(`calendar.mock.${key}`)}</strong>
            <span className="ws-muted">{t(`calendar.mock.${key}Meta`)}</span>
          </div>
        ))}
        <div className="ws-phone-list-title">{t("calendar.mock.reminders")}</div>
        {(["todo1", "todo2", "todo3"] as const).map((key) => (
          <div key={key} className={key === "todo3" ? "ws-phone-todo ws-phone-todo-done" : "ws-phone-todo"}>
            <span className="ws-phone-todo-box" />
            <span className="ws-ui-stack ws-phone-todo-text">
              <span>{t(`calendar.mock.${key}`)}</span>
              <span className={key === "todo2" ? "ws-phone-todo-due ws-phone-todo-due-today" : "ws-phone-todo-due"}>{t(`calendar.mock.${key}Due`)}</span>
            </span>
          </div>
        ))}
      </div>
      <div className="ws-ui ws-ui-pad ws-ui-stack ws-phone-setup">
        <strong>{t("calendar.mock.setupTitle")}</strong>
        {(["setup1", "setup2", "setup3", "setup4"] as const).map((key, index) => (
          <span key={key} className="ws-ui-row ws-small">
            <span className={index < 3 ? "ws-setup-step ws-setup-step-done" : "ws-setup-step"}>{index < 3 ? "✓" : index + 1}</span>
            <span className={index < 3 ? "ws-muted" : undefined}>{t(`calendar.mock.${key}`)}</span>
          </span>
        ))}
        <span className="ws-chip ws-chip-ok">{t("calendar.mock.connected")}</span>
      </div>
    </div>
  );
}

function CashVisual({ t }: { t: T }) {
  return (
    <div className="ws-tour-stack">
      <div className="ws-cash-stats">
        {(["balance", "delta", "fines"] as const).map((key) => (
          <div key={key} className={`ws-card ws-cash-stat ws-cash-stat-${key}`}>
            <span className="ws-muted ws-small">{t(`cash.mock.${key}`)}</span>
            <strong className="ws-cash-value">{t(`cash.mock.${key}Value`)}</strong>
            <span className="ws-muted ws-small">{t(`cash.mock.${key}Sub`)}</span>
          </div>
        ))}
      </div>
      <div className="ws-ui">
        <div className="ws-ui-head ws-ui-row ws-ui-row-between">
          <strong>{t("cash.mock.ledger")}</strong>
          <span className="ws-chip ws-chip-solid">{t("cash.mock.add")}</span>
        </div>
        {(["row1", "row2", "row3", "row4"] as const).map((key) => (
          <div key={key} className="ws-cash-row">
            <span className="ws-muted">{t(`cash.mock.${key}Date`)}</span>
            <span className="ws-ui-row">
              <span>{t(`cash.mock.${key}Text`)}</span>
              {key === "row4" ? <span className="ws-chip ws-chip-warn">{t("cash.mock.fineTag")}</span> : null}
            </span>
            <strong className={key === "row3" ? "ws-align-end" : "ws-align-end ws-positive"}>{t(`cash.mock.${key}Amount`)}</strong>
          </div>
        ))}
      </div>
    </div>
  );
}

function ClaudeVisual({ t }: { t: T }) {
  return (
    <div className="ws-tour-stack">
      <div className="ws-ui ws-ui-pad ws-claude-chat">
        <span className="ws-claude-question">{t("claude.mock.question")}</span>
        <span className="ws-claude-answer">
          <span className="ws-icon-tile ws-icon-tile-soft ws-claude-mark">
            <WebsiteIcon name="spark" />
          </span>
          <span className="ws-ui-text">{t.rich("claude.mock.answer", { strong })}</span>
        </span>
      </div>
      <div className="ws-card ws-claude-connection">
        <span className="ws-icon-tile ws-icon-tile-soft">
          <WebsiteIcon name="lock" />
        </span>
        <span className="ws-ui-stack ws-claude-connection-text">
          <strong>{t("claude.mock.connection")}</strong>
          <span className="ws-muted ws-small">{t("claude.mock.connectionMeta")}</span>
        </span>
        <span className="ws-chip ws-chip-ok">{t("claude.mock.revocable")}</span>
      </div>
    </div>
  );
}

export function WebsiteEveryday({
  cash,
  todoFines,
  claude,
}: Readonly<{ cash: FeatureAvailability; todoFines: FeatureAvailability; claude: FeatureAvailability }>) {
  const t = useTranslations("website.everyday");
  const points = (area: "calendar" | "cash" | "claude") => POINTS.map((point) => t(`${area}.${point}`));
  const cashPoints = points("cash");
  // Ohne buchbare Pendenzen-Bussen nur die Bussen aus der Anwesenheit nennen
  if (todoFines.kind === "unavailable") cashPoints[0] = t("cash.point1Attendance");
  return (
    <div className="ws-spots">
      <Spot label={t("calendar.label")} title={t("calendar.title")} text={t("calendar.text")} points={points("calendar")}>
        <CalendarVisual t={t} />
      </Spot>
      {cash.kind !== "unavailable" ? (
        <Spot label={t("cash.label")} title={t("cash.title")} text={t("cash.text")} points={cashPoints} chip={<Chip t={t} available={cash} />} reverse>
          <CashVisual t={t} />
        </Spot>
      ) : null}
      {claude.kind !== "unavailable" ? (
        <Spot id="claude" label={t("claude.label")} title={t("claude.title")} text={t("claude.text")} points={points("claude")} chip={<Chip t={t} available={claude} />}>
          <ClaudeVisual t={t} />
        </Spot>
      ) : null}
    </div>
  );
}
