import type { MetadataRoute } from "next";
import { headers } from "next/headers";

import { NOINDEX_PUBLIC_PATHS } from "@/lib/public-link-paths";

export const dynamic = "force-dynamic";

export default async function robots(): Promise<MetadataRoute.Robots> {
  // Die oeffentliche Website (TRAEFIK_WEBSITE_DOMAIN, gleicher Frontend-Service) soll gefunden
  // werden; App- und Admin-Domain bleiben fuer Suchmaschinen gesperrt.
  const websiteDomain = process.env.TRAEFIK_WEBSITE_DOMAIN;
  const host = (await headers()).get("host")?.split(":")[0];
  if (websiteDomain && host === websiteDomain) {
    return { rules: { userAgent: "*", allow: "/" } };
  }
  return {
    rules: {
      userAgent: "*",
      // Ausnahme für die öffentlichen Link-Seiten: sie tragen «X-Robots-Tag: noindex, nofollow»
      // (next.config.mjs, backend public_share.py). Ein regelkonformer Crawler liest den Header
      // nur, wenn er die Seite abrufen darf - mit «Disallow» bliebe eine anderswo verlinkte URL
      // als nackte URL im Index (Datenschutz-Audit ABG-004, Security-Review 1.6.2 N3). Die längere
      // Regel gewinnt gegen «Disallow: /».
      allow: [...NOINDEX_PUBLIC_PATHS],
      disallow: "/",
    },
  };
}
