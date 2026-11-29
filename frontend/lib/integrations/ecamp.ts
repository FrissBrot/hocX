// eCamp-Hilfen der Oberfläche «Externe Quellen» (Anleitung Programmdatei, Design 2026-11-29).
// Das Backend prüft die Lager-Adresse selbst streng (providers/ecamp3.py::parse_source_url); hier
// geht es nur darum, aus einer eingefügten Adresse die Export-Links für den Browser zu bauen.
// Es entstehen nur Links auf den konfigurierten eCamp-Host (aus /api/integrations/providers).

const CAMP_ID = /^[0-9a-f]{12}$/;
const CAMP_PATH = /^\/camps\/([0-9a-f]{12})(?:\/|$)/;

/** Lager-ID (12 Zeichen) aus einer Lager-Adresse auf `host` oder aus der nackten ID; sonst null.
 * Fremde Hosts, http, Ports, Zugangsdaten in der Adresse und andere Pfade ergeben null. */
export function parseCampId(input: string, host: string): string | null {
  const raw = input.trim();
  if (!raw) return null;
  if (CAMP_ID.test(raw)) return raw;
  const expectedHost = host.trim().toLowerCase();
  if (!expectedHost) return null;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.protocol !== "https:" || url.hostname.toLowerCase() !== expectedHost || (url.port !== "" && url.port !== "443")) return null;
  if (url.username || url.password) return null;
  const match = CAMP_PATH.exec(url.pathname);
  return match ? match[1] : null;
}

/** Export-Links der Programmdaten eines Lagers (Pflicht: Aktivitäten; optional: Lager mit Name
 * und Perioden), wie sie die Programmdatei-Erkennung im Backend erwartet. */
export function campExportLinks(host: string, campId: string): { activities: string; camp: string } {
  const base = `https://${host.trim().toLowerCase()}/api/camps/${campId}`;
  return { activities: `${base}/activities.jsonhal`, camp: `${base}.jsonhal` };
}
