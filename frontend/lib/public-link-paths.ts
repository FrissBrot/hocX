// Öffentliche Seiten und Antworten, deren Link selbst die Zugangsberechtigung ist. Sie tragen
// «X-Robots-Tag: noindex, nofollow» (next.config.mjs bzw. backend public_share.py) und sind in
// robots.txt (app/robots.ts) ausdrücklich erlaubt, damit Crawler den Header überhaupt lesen.
// «/termin» (An-/Abmelden per Link, 1.19 D1) ist eine einzelne Seite ohne Unterpfade.
export const NOINDEX_PUBLIC_PATHS = ["/share/", "/abgabe/", "/termin", "/auslage", "/api/public/share/"] as const;
