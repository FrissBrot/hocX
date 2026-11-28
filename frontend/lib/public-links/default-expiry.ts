// Standardfrist neuer öffentlicher Links (Freigabe- und Abgabe-Links). Der Wert ist derselbe wie im
// Backend (app/public_links/defaults.py): ohne Datum setzt der Server die Frist selbst, das Formular
// zeigt sie nur vorab an. «Unbefristet» ist eine bewusste Wahl (Feld `unlimited`).
export const DEFAULT_LINK_VALIDITY_DAYS = 90;

/** ISO-Datum (JJJJ-MM-TT, lokale Zeit) des Tages `DEFAULT_LINK_VALIDITY_DAYS` Tage nach `now`. */
export function defaultLinkExpiryDate(now: Date = new Date()): string {
  const day = new Date(now.getFullYear(), now.getMonth(), now.getDate() + DEFAULT_LINK_VALIDITY_DAYS);
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}
