import { locales } from "@/i18n/locale-config.generated";
import { SECURITY_CLAIMS } from "@/lib/website/security-claims";

// Inhalt von /.well-known/security.txt (RFC 9116, Route app/.well-known/security.txt): Meldeweg ist
// GitHub «Private vulnerability reporting» (SECURITY.md), dazu Richtlinie und Sicherheitsseite.
// «Expires» hängt am Datum der letzten inhaltlichen Prüfung (security-claims.json, reviewed_at)
// plus knapp einem Jahr: wird die Seite nicht mehr geprüft, läuft auch die Datei ab (RFC 9116 §2.5.5).
// «Canonical» und der Verweis auf die Seite nur auf der Website-Domain (RFC 9116 §2.5.2).

const EXPIRES_DAYS = 330;
const HOSTNAME = /^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;

/** Website-Domain aus der Betreiber-Umgebung, nur als gültiger Hostname (keine Zeilenumbrüche o. Ä.). */
function websiteDomain(): string | null {
  const domain = process.env.TRAEFIK_WEBSITE_DOMAIN?.trim().toLowerCase();
  return domain && HOSTNAME.test(domain) ? domain : null;
}

export function securityTxt(requestHost: string | null, reviewedAt: string = SECURITY_CLAIMS.reviewed_at): string {
  const expires = new Date(`${reviewedAt}T00:00:00Z`);
  expires.setUTCDate(expires.getUTCDate() + EXPIRES_DAYS);
  const lines = [
    `Contact: ${SECURITY_CLAIMS.report_url}`,
    `Expires: ${expires.toISOString().replace(".000Z", "Z")}`,
    `Policy: ${SECURITY_CLAIMS.repository_url}/blob/main/SECURITY.md`,
    `Preferred-Languages: ${locales.join(", ")}`,
  ];
  const domain = websiteDomain();
  const host = requestHost?.split(":")[0]?.toLowerCase() ?? null;
  if (domain && host === domain) {
    lines.push(`Canonical: https://${domain}/.well-known/security.txt`);
    lines.push(`# Sicherheitsseite / security page: https://${domain}/security`);
  }
  return `${lines.join("\n")}\n`;
}
