const APP_TIME_ZONE = "Europe/Zurich";

// Minimal, eigenständige Portierung von formatDate() aus dem Haupt-hocX-Frontend
// (frontend/lib/utils/format.ts). Bewusst ohne Abhängigkeit zum Hauptfrontend,
// da abgabebox-frontend ein separates Deployment ist. Formatiert reine ISO-Datumsangaben
// (YYYY-MM-DD, wie sie das Abgabebox-Backend für window_start/window_end liefert) sowie
// volle ISO-Zeitstempel auf das im Rest von hocX übliche Format DD.MM.YYYY.
// Zeitstempel mit Zeitzone (z. B. created_at der Prüfseite, kommt als UTC) zählen nach dem
// Schweizer Kalendertag - ein Dokument von 00:30 gehört nicht zum Vortag.
const TIMESTAMP_WITH_ZONE = /T.*(Z|[+-]\d{2}:?\d{2})$/i;

export function formatDate(input: string | null | undefined): string {
  if (!input) {
    return "";
  }

  if (!TIMESTAMP_WITH_ZONE.test(input)) {
    const [datePart] = input.split("T");
    const [year, month, day] = datePart.split("-");
    if (year && month && day) {
      return `${day}.${month}.${year}`;
    }
  }

  const parsed = new Date(input);
  if (Number.isNaN(parsed.getTime())) {
    return input;
  }

  return new Intl.DateTimeFormat("de-CH", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    timeZone: APP_TIME_ZONE,
  }).format(parsed);
}

type WindowTranslate = (key: "windowFrom" | "windowUntil" | "windowOn", values: { date: string }) => string;

/** Zeitfenster eines Dokuments für Auswahl und Upload-Seite. Beginnt und endet es am selben Tag
 * (Termin ohne Vor- und Nachlauf), steht das Datum einmal statt «01.12.2026 – 01.12.2026». */
export function formatWindow(t: WindowTranslate, start: string | null | undefined, end: string | null | undefined): string | null {
  if (start && end) {
    const from = formatDate(start);
    const to = formatDate(end);
    return from === to ? t("windowOn", { date: from }) : `${from} – ${to}`;
  }
  if (start) return t("windowFrom", { date: formatDate(start) });
  if (end) return t("windowUntil", { date: formatDate(end) });
  return null;
}
