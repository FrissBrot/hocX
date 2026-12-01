import { useTranslations } from "next-intl";

// Abschnitt «Pendenzen-Board»: Text mit Checkliste links, stilisiertes Board rechts (dekorativ,
// aria-hidden), Aufbau wie ein Reiter der Produkt-Tour. Fakten: Pendenzen-Ansicht «Board»
// (messages/*/todos.json, v2.board*): eine Spalte je Person mit Anzahl offener Pendenzen, Karte auf
// eine andere Person ziehen weist neu zu, Fristen als «heute fällig», «überfällig», «nächste
// Sitzung», «mit Abgabe». Namen im Mockup sind erfunden.

const POINTS = ["point1", "point2", "point3", "point4"] as const;

const COLUMNS = [
  {
    key: "col1",
    initials: "AM", // i18n-ok: Initialen im Mockup
    cards: [
      { key: "card1", tone: "mute" },
      { key: "card2", tone: "warn" },
    ],
  },
  {
    key: "col2",
    initials: "LK", // i18n-ok: Initialen im Mockup
    cards: [
      { key: "card3", tone: "info" },
      { key: "card4", tone: "bad" },
    ],
  },
  {
    key: "col3",
    initials: "RB", // i18n-ok: Initialen im Mockup
    cards: [
      { key: "card5", tone: "ok" },
      { key: "card6", tone: "mute" },
    ],
  },
] as const;

export function WebsiteBoard() {
  const t = useTranslations("website.board");
  return (
    <div className="ws-tour-panel">
      <div className="ws-tour-copy">
        <p className="ws-lead">{t("text")}</p>
        <ul className="ws-checklist">
          {POINTS.map((point) => (
            <li key={point}>
              <span className="ws-check" aria-hidden="true">
                ✓
              </span>
              <span>{t(point)}</span>
            </li>
          ))}
        </ul>
      </div>
      <div className="ws-tour-visual" aria-hidden="true">
        <div className="ws-ui">
          <div className="ws-ui-head ws-ui-row ws-ui-row-between">
            <strong>{t("mock.title")}</strong>
            <span className="ws-ui-row">
              <span className="ws-chip ws-chip-mute">{t("mock.viewList")}</span>
              <span className="ws-chip ws-chip-solid">{t("mock.viewBoard")}</span>
            </span>
          </div>
          <div className="ws-board">
            {COLUMNS.map((column, index) => (
              <div key={column.key} className="ws-board-col">
                <div className="ws-ui-row ws-ui-row-between">
                  <span className="ws-ui-row">
                    <span className={`ws-avatar ws-avatar-${index + 1}`}>{column.initials}</span>
                    <strong className="ws-small">{t(`mock.${column.key}`)}</strong>
                  </span>
                  <span className="ws-muted ws-small">{t("mock.open", { count: column.cards.length })}</span>
                </div>
                {column.cards.map((card) => (
                  <div key={card.key} className="ws-board-card">
                    <strong className="ws-small">{t(`mock.${card.key}`)}</strong>
                    <span className="ws-muted ws-small">{t(`mock.${card.key}Meta`)}</span>
                    <span className={`ws-chip ws-chip-${card.tone}`}>{t(`mock.${card.key}Due`)}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
          <div className="ws-ui-foot ws-muted ws-small">{t("mock.hint")}</div>
        </div>
      </div>
    </div>
  );
}
