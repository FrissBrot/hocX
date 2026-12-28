import createNextIntlPlugin from "next-intl/plugin";

// Die Content-Security-Policy setzt proxy.ts pro Request mit Nonce (lib/csp.ts, Audit
// MAIN-FE-013) - eine statische CSP hier könnte keine Nonce tragen und würde zusätzlich
// erzwungen. Die übrigen Sicherheitsheader bleiben statisch.
const securityHeaders = [
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  // Kein Strict-Transport-Security hier: einzige Quelle ist Traefik (infra/traefik/dynamic/
  // security.yml, Security-Audit 2026-11-28 E-08) - zwei Quellen mit verschiedenen Angaben.
];

// Öffentliche Seiten ohne Anmeldung, deren Link selbst die Zugangsberechtigung ist (Freigabelink
// /share/<token>, «Meine Abgabe» /abgabe/verwalten#token=…) bzw. zu einem Konto gehört (Passwort
// setzen, Domain-Wechsel): nie in einen Suchindex. robots.txt (app/robots.ts) verhindert nur das
// Crawlen - eine anderswo verlinkte URL kann trotzdem indexiert werden (Datenschutz-Audit
// 2026-11-28, ABG-004). Spätere Einträge überschreiben gleichnamige Header aus securityHeaders.
const noIndexHeader = { key: "X-Robots-Tag", value: "noindex, nofollow" };
const noReferrerHeader = { key: "Referrer-Policy", value: "no-referrer" };
const publicLinkHeaderRules = [
  { source: "/share/:path*", headers: [noIndexHeader, noReferrerHeader] },
  { source: "/abgabe/:path*", headers: [noIndexHeader, noReferrerHeader] },
  // An-/Abmelden per Link (1.19 D1): /termin#token=…
  { source: "/termin", headers: [noIndexHeader, noReferrerHeader] },
  // Auslagen ohne Login (1.20 K13 FU5): /auslage#token=…
  { source: "/auslage", headers: [noIndexHeader, noReferrerHeader] },
  { source: "/auth/:path*", headers: [noIndexHeader] },
  // Ziel des QR-Codes «Pendenzen in Apple Erinnerungen» (Einmal-Ticket im Fragment, das nie im
  // Referer steht). Bewusst nicht no-referrer: dann sendet der Browser beim Formular-POST
  // «Origin: null», und die Origin-Prüfung des Backends lehnt den Profil-Download ab.
  { source: "/connections/apple-profile", headers: [noIndexHeader, { key: "Referrer-Policy", value: "same-origin" }] },
];

const apiProxyTarget = process.env.FRONTEND_API_PROXY_TARGET?.replace(/\/$/, "");

// Kein [locale]-Routing (next-intl ohne i18n-Routing): die Sprache ist eine Benutzer-/
// Cookie-Praeferenz, keine URL-Segmentierung - siehe i18n/request.ts fuer die Herleitung.
const withNextIntl = createNextIntlPlugin("./i18n/request.ts");

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  // Komprimieren übernimmt Traefik (compress@file, auch Brotli/zstd) - nicht zusätzlich im
  // selben Node-Prozess wie das Server-Rendering.
  compress: false,
  // Kein "X-Powered-By: Next.js" (Security-Audit SEC-012).
  poweredByHeader: false,
  typedRoutes: true,
  // next dev's cross-origin protection auto-allows "localhost" and the --hostname
  // value (0.0.0.0 here) but not "127.0.0.1" - dev/test tooling (this repo's e2e
  // stack included, see scripts/e2e.sh / playwright.config.ts) hits the dev server
  // via 127.0.0.1, which without this got its HMR websocket silently rejected
  // (403/handshake failure), breaking client-side hydration for the whole page:
  // markup rendered, but nothing was interactive - inputs still worked natively,
  // but anything needing JS (onClick, contenteditable) looked dead. Has no effect
  // outside dev (only read when `next dev` is running).
  // Dazu die eigene Picker-Origin (CLOUD_IMPORT_PICKER_DOMAIN, im E2E-Stack picker.localhost):
  // die Picker-Seite lädt ihre Dev-Ressourcen von dort.
  allowedDevOrigins: ["127.0.0.1", ...[(process.env.CLOUD_IMPORT_PICKER_DOMAIN ?? "").trim().toLowerCase().split(":")[0]].filter(Boolean)],
  experimental: {
    // 10 GiB Fotos + 1 MiB Multipart-Overhead, wie der Release-Router.
    proxyClientMaxBodySize: 10738466816,
    staleTimes: {
      dynamic: 0,
    },
  },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: securityHeaders,
      },
      ...publicLinkHeaderRules,
    ];
  },
  // CalDAV-Erkennung (RFC 6764): Kalender-Apps fragen /.well-known/caldav (auch per PROPFIND) und
  // folgen der Weiterleitung auf den Kontext-Pfad des Backends (routes/caldav.py).
  // /connections («Verknüpfungen» bis 1.9.0) ist seit 1.9.1 «Mein Profil › Verbindungen»: dauerhaft
  // weiterleiten (Lesezeichen, alte Hilfe-Links; der Anker #… bleibt im Browser erhalten). Nur der
  // genaue Pfad - /connections/apple-profile (QR-Code-Ziel, ohne Sitzung) bleibt, wo es ist.
  async redirects() {
    return [
      { source: "/.well-known/caldav", destination: "/api/caldav/", statusCode: 301 },
      { source: "/connections", destination: "/profile/connections", permanent: true },
    ];
  },
  async rewrites() {
    if (!apiProxyTarget) {
      return [];
    }
    return [
      {
        source: "/api/:path*",
        destination: `${apiProxyTarget}/api/:path*`,
      },
    ];
  },
};

export default withNextIntl(nextConfig);
