// Öffentliche Seiten und Antworten, deren Link selbst die Zugangsberechtigung ist. Sie tragen
// «X-Robots-Tag: noindex, nofollow» (next.config.mjs bzw. backend public_share.py) und sind in
// robots.txt (app/robots.ts) ausdrücklich erlaubt, damit Crawler den Header überhaupt lesen.
export const NOINDEX_PUBLIC_PATHS = ["/share/", "/abgabe/", "/api/public/share/"] as const;
