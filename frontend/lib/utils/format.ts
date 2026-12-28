import { isLocale, type Locale } from "@/i18n/locale-config.generated";

const APP_TIME_ZONE = "Europe/Zurich";
const ISO_DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;
const DISPLAY_DATE_PATTERN = /^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$/;

// Mandatsgebiet ist/bleibt die Schweiz (CHF, Europe/Zurich) unabhaengig von der UI-Sprache -
// nur die Schreibweise von Wochentags-/Monatsnamen, Tausendertrennzeichen etc. soll der
// jeweiligen Sprache folgen, daher immer die "-CH"-Variante der Locale fuer Intl.
const INTL_LOCALE_BY_APP_LOCALE: Record<Locale, string> = {
  de: "de-CH",
  en: "en-CH",
  fr: "fr-CH",
  it: "it-CH",
};

// `locale` kommt oft direkt aus next-intl's useLocale() (Rueckgabetyp dort ist das generische
// `string`, nicht das engere Locale-Union-Type) - isLocale() validiert statt eines TS-Cast, der
// eine zur Laufzeit unbekannte/falsche Locale stillschweigend durchgereicht haette.
export function toIntlLocale(locale: string | undefined): string {
  return isLocale(locale) ? INTL_LOCALE_BY_APP_LOCALE[locale] : INTL_LOCALE_BY_APP_LOCALE.de;
}

function isValidIsoDateParts(year: number, month: number, day: number) {
  if (!Number.isInteger(year) || !Number.isInteger(month) || !Number.isInteger(day)) {
    return false;
  }
  if (month < 1 || month > 12 || day < 1 || day > 31) {
    return false;
  }
  const parsed = new Date(Date.UTC(year, month - 1, day));
  return (
    parsed.getUTCFullYear() === year &&
    parsed.getUTCMonth() === month - 1 &&
    parsed.getUTCDate() === day
  );
}

export function parseDateInputValue(input: string | null | undefined) {
  const trimmed = String(input ?? "").trim();
  if (!trimmed) {
    return "";
  }

  const isoMatch = trimmed.match(ISO_DATE_PATTERN);
  if (isoMatch) {
    const [, year, month, day] = isoMatch;
    return isValidIsoDateParts(Number(year), Number(month), Number(day)) ? trimmed : null;
  }

  const displayMatch = trimmed.match(DISPLAY_DATE_PATTERN);
  if (!displayMatch) {
    return null;
  }

  const [, day, month, year] = displayMatch;
  const normalizedDay = day.padStart(2, "0");
  const normalizedMonth = month.padStart(2, "0");
  const isoValue = `${year}-${normalizedMonth}-${normalizedDay}`;
  return isValidIsoDateParts(Number(year), Number(normalizedMonth), Number(normalizedDay)) ? isoValue : null;
}

export function formatDateInputValue(input: string | null | undefined) {
  const normalized = parseDateInputValue(input);
  return normalized ? formatDate(normalized) : "";
}

export function formatDate(input: string | null | undefined) {
  if (!input) {
    return "";
  }

  const [datePart] = input.split("T");
  const [year, month, day] = datePart.split("-");
  if (year && month && day) {
    return `${day}.${month}.${year}`;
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

export function formatDateRange(start: string | null | undefined, end?: string | null | undefined) {
  const formattedStart = formatDate(start);
  const formattedEnd = formatDate(end);
  if (!formattedStart) {
    return "";
  }
  if (!formattedEnd || formattedEnd === formattedStart) {
    return formattedStart;
  }
  return `${formattedStart} - ${formattedEnd}`;
}

/** Kalenderjahr eines Zeitpunkts in Schweizer Zeit (Kennzahlen «im Jahr X» wie die Buchungen im
 * Backend). Ein Zeitstempel aus der API ist UTC: «2025-12-31T23:30:00Z» ist in Zürich schon 2026.
 * Ein reines Datum (JJJJ-MM-TT) bleibt, wie es ist; ohne Wert: das laufende Jahr. */
export function swissYear(input?: string | Date | null): number | null {
  if (typeof input === "string" && ISO_DATE_PATTERN.test(input)) return Number(input.slice(0, 4));
  if (input === null || input === "") return null;
  const parsed = input instanceof Date ? input : input === undefined ? new Date() : new Date(input);
  if (Number.isNaN(parsed.getTime())) return null;
  return Number(new Intl.DateTimeFormat("en-CH", { year: "numeric", timeZone: APP_TIME_ZONE }).format(parsed));
}

// `locale` ist optional und faellt auf Deutsch/de-CH zurueck, damit noch nicht auf
// useLocale() umgestellte Aufrufstellen unveraendert funktionieren - siehe CLAUDE.md,
// Abschnitt i18n: neue/berührte Aufrufstellen sollen die aktuelle UI-Locale durchreichen.
export function formatDateTime(input: string | null | undefined, locale?: string) {
  if (!input) {
    return "";
  }

  const parsed = new Date(input);
  if (Number.isNaN(parsed.getTime())) {
    return formatDate(input);
  }

  return new Intl.DateTimeFormat(toIntlLocale(locale), {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone: APP_TIME_ZONE,
  }).format(parsed);
}

// Aufnahmezeiten sind schwebende Kamerazeit, als UTC gespeichert (die API liefert «+00:00»). Ein Wert
// ohne Zonenangabe («2026-07-12T16:27:00») las `new Date` als Ortszeit des Rechners, die Anzeige in UTC
// war dann um dessen Versatz verschoben (Test der Foto-Ansicht rot auf Rechnern ausserhalb UTC).
// Ohne Zone daher ebenfalls als UTC lesen.
function parseFloatingUtc(input: string): Date {
  const naive = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(input);
  return new Date(naive ? `${input}Z` : input);
}

// Aufnahmezeit aus EXIF: das Backend speichert die lokale Kamerazeit "schwebend" als UTC
// (siehe StoredFile.exif_taken_at) - deshalb in UTC formatieren, sonst verschöbe die
// App-Zeitzone die Uhrzeit. Ein bekannter Offset wird angehängt ("14.07.2023, 10:30 (+02:00)").
export function formatCaptureDateTime(input: string | null | undefined, offset?: string | null, locale?: string) {
  if (!input) {
    return "";
  }
  const parsed = parseFloatingUtc(input);
  if (Number.isNaN(parsed.getTime())) {
    return formatDate(input);
  }
  const formatted = new Intl.DateTimeFormat(toIntlLocale(locale), {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone: "UTC",
  }).format(parsed);
  return offset ? `${formatted} (${offset})` : formatted;
}

export function formatWeekdayDate(input: string | null | undefined, locale?: string) {
  if (!input) {
    return "";
  }
  const [datePart] = input.split("T");
  const [year, month, day] = datePart.split("-").map(Number);
  const parsed = year && month && day ? new Date(Date.UTC(year, month - 1, day)) : new Date(input);
  if (Number.isNaN(parsed.getTime())) {
    return formatDate(input);
  }
  return new Intl.DateTimeFormat(toIntlLocale(locale), {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: year && month && day ? "UTC" : APP_TIME_ZONE,
  }).format(parsed);
}

export function formatTime(input: string | null | undefined, locale?: string) {
  if (!input) {
    return "";
  }
  const parsed = new Date(input);
  if (Number.isNaN(parsed.getTime())) {
    return "";
  }
  return new Intl.DateTimeFormat(toIntlLocale(locale), {
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone: APP_TIME_ZONE,
  }).format(parsed);
}

// Lange Schreibweise mit ausgeschriebenem Monat ("14.–28. Juli 2026"), z. B. für den
// Aufnahmezeitraum auf der öffentlichen Freigabeseite. formatRange fasst gleiche Monate/Jahre
// sprachgerecht zusammen.
export function formatLongDateRange(start: string | null | undefined, end: string | null | undefined, locale?: string) {
  const from = start ? parseFloatingUtc(start) : null;
  const to = end ? parseFloatingUtc(end) : null;
  // Aufnahmezeiten sind schwebende Kamerazeit, als UTC gespeichert (wie formatCaptureDateTime):
  // in UTC formatieren, sonst rutscht ein Abendfoto in der App-Zeitzone auf den nächsten Tag.
  const formatter = new Intl.DateTimeFormat(toIntlLocale(locale), { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
  if (from && !Number.isNaN(from.getTime()) && to && !Number.isNaN(to.getTime())) {
    return formatter.formatRange(from, to);
  }
  const single = from ?? to;
  return single && !Number.isNaN(single.getTime()) ? formatter.format(single) : "";
}

// Kurzes Datum mit abgekürztem Monat ("31. Okt. 2026").
/** Kurzer Wochentag mit Tag und Monat («Sa., 28.11.»), z. B. für die Termin-Marke im Zeitfenster. */
export function formatShortWeekdayDate(input: string | null | undefined, locale?: string) {
  if (!input) return "";
  const [year, month, day] = input.split("T")[0].split("-").map(Number);
  if (!year || !month || !day) return formatDate(input);
  return new Intl.DateTimeFormat(toIntlLocale(locale), { weekday: "short", day: "2-digit", month: "2-digit", timeZone: "UTC" }).format(new Date(Date.UTC(year, month - 1, day)));
}

export function formatShortMonthDate(input: string | null | undefined, locale?: string) {
  const parsed = input ? new Date(input) : null;
  if (!parsed || Number.isNaN(parsed.getTime())) return "";
  return new Intl.DateTimeFormat(toIntlLocale(locale), { day: "numeric", month: "short", year: "numeric", timeZone: APP_TIME_ZONE }).format(parsed);
}

// Tag und abgekürzter Monat ohne Jahr ("12. Sept."), z. B. «Geändert 12. Sept.» in Listen.
export function formatDayMonth(input: string | null | undefined, locale?: string) {
  const parsed = input ? new Date(input) : null;
  if (!parsed || Number.isNaN(parsed.getTime())) return "";
  return new Intl.DateTimeFormat(toIntlLocale(locale), { day: "numeric", month: "short", timeZone: APP_TIME_ZONE }).format(parsed);
}

// Kalendertag eines Zeitpunkts in der App-Zeitzone als ISO-Datum ("2026-11-20"), für
// Tagesdifferenzen wie «vor 3 Tagen» unabhängig von der Zeitzone des Geräts.
export function appCalendarDate(input: Date | string): string {
  const parsed = typeof input === "string" ? new Date(input) : input;
  if (Number.isNaN(parsed.getTime())) return "";
  return new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: APP_TIME_ZONE }).format(parsed);
}

// Datum (TT.MM.JJJJ) eines Zeitstempels aus der API (UTC, z. B. verified_at, created_at) als
// Schweizer Kalendertag. formatDate allein schneidet den UTC-Tag ab: 00:30 Uhr wäre der Vortag.
export function formatTimestampDate(input: string | null | undefined): string {
  return input ? formatDate(appCalendarDate(input)) : "";
}

// Monat und Jahr ("November 2026"), z. B. für den Termin eines Anliegens. `input` ist ein
// ISO-Datum (Monatserster); gerechnet wird ohne Zeitzone, damit der Monat nie kippt.
export function formatMonthYear(input: string | null | undefined, locale?: string) {
  const match = /^(\d{4})-(\d{2})/.exec(String(input ?? ""));
  if (!match) return "";
  const parsed = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, 15));
  return new Intl.DateTimeFormat(toIntlLocale(locale), { month: "long", year: "numeric", timeZone: "UTC" }).format(parsed);
}

// Abgekürzter Monat und Jahr ("Okt. 2026") eines ISO-Datums, ohne Zeitzone gerechnet - Cursor des
// Foto-Zeitstrahls.
export function formatShortMonthYear(input: string | null | undefined, locale?: string) {
  const match = /^(\d{4})-(\d{2})/.exec(String(input ?? ""));
  if (!match) return "";
  const parsed = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, 15));
  return new Intl.DateTimeFormat(toIntlLocale(locale), { month: "short", year: "numeric", timeZone: "UTC" }).format(parsed);
}

// Kurzer Wochentag, Tag und abgekürzter Monat ohne Jahr ("Fr., 9. Okt.") eines ISO-Datums, ohne
// Zeitzone gerechnet - Ortsangabe der Foto-Zeitleiste.
export function formatWeekdayDayMonth(input: string | null | undefined, locale?: string) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(input ?? ""));
  if (!match) return "";
  const parsed = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  return new Intl.DateTimeFormat(toIntlLocale(locale), { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }).format(parsed);
}

// Teile einer Datums-Kachel ("18" / "Mi" / "Nov.") für ein ISO-Datum, ohne Zeitzone gerechnet.
export function formatDateTileParts(input: string | null | undefined, locale?: string): { day: string; weekday: string; month: string } {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(input ?? ""));
  if (!match) return { day: "", weekday: "", month: "" };
  const parsed = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  const intlLocale = toIntlLocale(locale);
  return {
    day: match[3],
    weekday: new Intl.DateTimeFormat(intlLocale, { weekday: "short", timeZone: "UTC" }).format(parsed),
    month: new Intl.DateTimeFormat(intlLocale, { month: "short", timeZone: "UTC" }).format(parsed),
  };
}

/** Dateigrösse; mit `locale` das Dezimalzeichen der UI-Sprache (z. B. «1,5 MB» auf Französisch). */
export function formatFileSize(bytes: number | null | undefined, locale?: string) {
  if (bytes === null || bytes === undefined || Number.isNaN(bytes)) {
    return "";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  const digits = value < 10 ? 1 : 0;
  const number = locale
    ? new Intl.NumberFormat(toIntlLocale(locale), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value)
    : value.toFixed(digits);
  return `${number} ${units[unitIndex]}`;
}

// Preise werden als Rappen (Integer) gespeichert, nie als Franken/Float (Rundungsfehler) -
// siehe design/DESIGN.md-Nachbarschaft in tokens.css gibt es dafuer keinen Token, das ist reine
// Zahlendarstellung. null = kein Preis hinterlegt.
export function formatRappen(rp: number | null | undefined, locale?: string): string {
  if (rp === null || rp === undefined || Number.isNaN(rp)) {
    return "–";
  }
  return new Intl.NumberFormat(toIntlLocale(locale), { style: "currency", currency: "CHF" }).format(rp / 100);
}

/** Ganze Zahl mit Tausendertrennung der UI-Sprache (Schweiz: 1’553). */
export function formatInteger(value: number, locale?: string): string {
  return new Intl.NumberFormat(toIntlLocale(locale), { maximumFractionDigits: 0 }).format(value);
}

/** Prozentzahl (z.B. Rabatt) mit höchstens zwei Nachkommastellen, ohne Prozentzeichen. */
export function formatPercentNumber(value: number, locale?: string): string {
  return new Intl.NumberFormat(toIntlLocale(locale), { maximumFractionDigits: 2 }).format(value);
}

/**
 * Geldbetrag in Franken/Konto-Währung mit zwei Nachkommastellen und Schweizer Tausendertrennung
 * (1’234.50). `currency` ist die freie Währungsbezeichnung des Kontos (CHF, EUR, «Fr.» …), daher
 * kein Intl-Currency-Stil. Negativ mit echtem Minuszeichen; `sign` zeigt bei positiven Beträgen «+».
 */
export function formatMoney(
  amount: number | null | undefined,
  currency = "",
  locale?: string,
  { currencyFirst = false, sign = false }: { currencyFirst?: boolean; sign?: boolean } = {}
): string {
  const value = Number(amount ?? 0);
  const formatted = new Intl.NumberFormat(toIntlLocale(locale), { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Math.abs(value));
  const prefix = value < 0 ? "−" : sign && value > 0 ? "+" : "";
  const number = `${prefix}${formatted}`;
  if (!currency) return number;
  return currencyFirst ? `${currency} ${number}` : `${number} ${currency}`;
}
